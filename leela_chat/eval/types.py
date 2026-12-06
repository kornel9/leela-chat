"""Pydantic models for the eval grader (A2, the Phase-D gate).

The grader runs the protected eval set (``tests/eval/eval_positions.yaml``)
through the three handlers, scores each handler's prose, records a per-handler
baseline, and detects regressions. These are the structured types it passes
around. See ADR-0010 (the grader gates Phase D) and the plan at
`the private planning notes`.

Design invariants (folded in from the user's gate-the-gate critiques):

- ``must_mention`` is a **SOFT** signal — substring matching false-fails
  rephrasings ("well-placed on d5" vs "outpost"), so it is a diagnostic only;
  the LLM judge owns semantic coverage. ``must_not_mention`` is the only
  **hard** lexical gate (forbidden-term hits are reliable). Both are normalised
  to OR-groups (``list[list[str]]``) at load time by ``positions.py``.
- A ``templated`` source is a **FAIL**, never a silent pass: it means the LLM
  translation failed validation twice and fell back to mechanical rendering —
  the one thing this project exists to prevent. ``templated_fraction`` is a
  headline aggregate, not a footnote.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HandlerName = Literal["what_is_leela_seeing", "why_this_move", "did_you_consider"]
Source = Literal["llm", "llm_retry", "templated"]


class GroundTruth(BaseModel):
    """What a correct answer to a position must convey / must avoid."""

    best_move_san: str | None = None
    reasoning_tags: list[str] = Field(default_factory=list)
    # OR-groups: each inner list is a synonym set; ANY member satisfies the
    # group. SOFT signal (diagnostic) — the judge owns semantic coverage.
    must_mention: list[list[str]] = Field(default_factory=list)
    # OR-groups; ANY hit on ANY group = a hard-fail violation (hallucination guard).
    must_not_mention: list[list[str]] = Field(default_factory=list)
    # Optional one-line rubric handed to the LLM judge.
    judge_rubric: str | None = None

    model_config = ConfigDict(frozen=True, extra="allow")


class EvalPosition(BaseModel):
    """One eval-set entry, parsed + validated from eval_positions.yaml."""

    id: str
    fen: str
    handler: HandlerName
    question: str
    # SAN focal move — REQUIRED for why_this_move + did_you_consider, ``None``
    # for what_is_leela_seeing. Validated legal-on-FEN at load (positions.py).
    move_san: str | None = None
    ground_truth: GroundTruth = Field(default_factory=GroundTruth)
    tags: list[str] = Field(default_factory=list)
    added: str = ""
    author: str | None = None
    notes: str | None = None

    model_config = ConfigDict(frozen=True, extra="allow")


class JudgeVerdict(BaseModel):
    """Structured output of the LLM-as-judge for one position's prose."""

    semantic_score: float = Field(..., ge=0.0, le=1.0)
    # Beyond grounded+accurate: does the prose give a STRONG player (2200+)
    # something they couldn't trivially read off the engine themselves? A pure
    # read-out (eval, top move, visit counts, "Stockfish agrees") is LOW; a real
    # plan / mechanism / why-it-works is HIGH. This is the product bar — see
    # grader.INSIGHT_T. Default 0.0 so a fail-closed verdict is also low-insight.
    insight_score: float = Field(0.0, ge=0.0, le=1.0)
    grounded: bool
    # Each entry: a prose claim NOT traceable to the findings JSON — a
    # confabulation, *even if it happens to be a true chess fact*.
    confabulation_flags: list[str] = Field(default_factory=list)
    notes: str = ""
    judge_model: str = ""
    judge_prompt_version: int = 0

    model_config = ConfigDict(frozen=True)


class PositionScore(BaseModel):
    """Full per-position grading result."""

    id: str
    handler: HandlerName
    passed: bool
    validation_ok: bool
    source: Source
    must_mention_coverage: float = Field(..., ge=0.0, le=1.0)  # soft diagnostic
    must_not_mention_violations: list[str] = Field(default_factory=list)
    semantic_score: float = Field(..., ge=0.0, le=1.0)
    insight_score: float = Field(0.0, ge=0.0, le=1.0)  # product bar (grader.INSIGHT_T)
    grounded: bool
    confabulation_flags: list[str] = Field(default_factory=list)
    prose: str = ""
    fail_reasons: list[str] = Field(default_factory=list)

    model_config = ConfigDict(frozen=True)


class HandlerAggregate(BaseModel):
    """Per-handler aggregate across its eval positions."""

    handler: HandlerName
    n: int = Field(..., ge=0)
    pass_rate: float = Field(..., ge=0.0, le=1.0)            # headline regression metric
    templated_fraction: float = Field(..., ge=0.0, le=1.0)  # headline: LLM-translation failures
    mean_semantic: float = Field(..., ge=0.0, le=1.0)
    mean_insight: float = Field(0.0, ge=0.0, le=1.0)        # headline: product bar (read-out vs insight)
    mean_must_mention_cov: float = Field(..., ge=0.0, le=1.0)  # soft
    validation_ok_rate: float = Field(..., ge=0.0, le=1.0)

    model_config = ConfigDict(frozen=True)


class EvalRun(BaseModel):
    """A full eval run — serialised to ``logs/eval/baseline.json``.

    Self-describing: the provenance fields let ``regression.py`` warn loudly
    when a comparison is apples-to-oranges (different prod model, prompt
    version, or judge), and record the judge-calibration κ the run was gated
    on so a green baseline can never be trusted without it.
    """

    handlers: dict[str, HandlerAggregate]
    positions: list[PositionScore]
    prod_model: str
    prompt_versions: dict[str, int] = Field(default_factory=dict)
    judge_model: str = ""
    judge_prompt_version: int = 0
    judge_calibration_kappa: float | None = None
    # Insight-gate provenance (ADR-0021). insight_gated=False → insight was a
    # reported metric only; True → it gated `passed` at insight_t, validated by
    # the recorded calibration AUC/κ.
    insight_gated: bool = False
    insight_t: float | None = None
    insight_calibration_auc: float | None = None
    insight_calibration_kappa: float | None = None
    temperature: float | None = 0.0
    git_sha: str = ""
    timestamp: str = ""

    model_config = ConfigDict(frozen=True)
