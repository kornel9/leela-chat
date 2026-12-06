"""Per-position grader for the eval set (A2).

Two layers:

- **Pure scoring** (:func:`score_prose` + helpers) — given already-computed
  ``(prose, source, validation_ok, JudgeVerdict)`` and the position's
  ``GroundTruth``, returns a :class:`PositionScore`. No engines, no LLM, no
  torch — so the unit tests (``tests/eval/test_grader.py``) import this without
  a GPU.
- **Orchestration** (:func:`grade_position`) — runs the right handler, the
  reuse-pipeline ``translate_and_validate`` (at the client's temperature, 0 for
  eval), and the LLM judge, then calls :func:`score_prose`. Handler imports are
  lazy so importing this module for the pure functions stays torch-free.

Pass predicate (folds in the gate-the-gate critiques):

    source in {"llm","llm_retry"}   # templated == FAIL (LLM translation failed)
    AND validation_ok
    AND no must_not_mention violations   # the only HARD lexical gate
    AND semantic_score >= SEMANTIC_T     # the judge owns semantic quality
    AND grounded

``must_mention`` is recorded as a SOFT coverage diagnostic only — it never vetoes
a semantically-correct response (substring matching false-fails rephrasings).
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from leela_chat.eval.types import EvalPosition, GroundTruth, JudgeVerdict, PositionScore

if TYPE_CHECKING:  # avoid importing torch/handler/LLM modules at module load
    import chess

    from leela_chat.eval.judge import JudgeBackend
    from leela_chat.llm.client import LLMClient

# The judge's semantic_score floor for a pass. Tunable.
SEMANTIC_T = 0.6

# The judge's insight_score floor — THE PRODUCT BAR. A grounded engine read-out
# scores ~0.2 and, WHEN GATED, fails: the product exists to give insight a strong
# player can't get from the engine. Per ADR-0020 this is a REPORTED METRIC by
# default (score_prose gate_insight=False) and gates `passed` only after insight
# has its OWN calibration (calibrate_judge --score) — gating an uncalibrated
# dimension is the very thing the gate-the-gate rule forbids. The re-arm sets this
# to the labeled INSIGHT_T* (~0.55-0.65 if the judge's offset is lenient, as
# Sample 1 — judge 0.45 vs human ~0.2 — suggested). See judge prompt v2.
INSIGHT_T = 0.4


# ---------------------------------------------------------------------------
# Pure text matching + scoring (no engines / no LLM — unit-tested directly)
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    """Lowercase + collapse whitespace runs to a single space + strip."""
    return re.sub(r"\s+", " ", s.lower()).strip()


def must_mention_coverage(groups: list[list[str]], prose: str) -> float:
    """Fraction of must_mention OR-groups satisfied (SOFT signal).

    Substring matching (lowercased) so "develop" satisfies a group via
    "development". Returns 1.0 when there are no groups (nothing required).
    """
    if not groups:
        return 1.0
    pnorm = _norm(prose)
    satisfied = sum(1 for g in groups if any(_norm(m) in pnorm for m in g if m.strip()))
    return satisfied / len(groups)


def must_not_mention_violations(groups: list[list[str]], prose: str) -> list[str]:
    """Forbidden phrases that appear in the prose (HARD gate).

    Word-boundary matching (lowercased) so "mate" matches the *word* "mate" but
    not "material"/"checkmate" — precision matters for a hard gate. Returns the
    matched phrases (one per violated group).
    """
    pnorm = _norm(prose)
    hits: list[str] = []
    for group in groups:
        for member in group:
            m = _norm(member)
            if m and re.search(rf"\b{re.escape(m)}\b", pnorm):
                hits.append(member)
                break  # one hit per group is enough
    return hits


def score_prose(
    *,
    position_id: str,
    handler: str,
    prose: str,
    source: str,
    validation_ok: bool,
    ground_truth: GroundTruth,
    verdict: JudgeVerdict,
    gate_insight: bool = False,
) -> PositionScore:
    """Combine mechanical + judge signals into a :class:`PositionScore` (pure).

    ``gate_insight`` (default False, per ADR-0020): insight is a **reported metric**
    until its own calibration passes — it does NOT gate ``passed`` unless this is
    True (the re-arm path, with ``INSIGHT_T`` set from a labeled cutoff).
    """
    coverage = must_mention_coverage(ground_truth.must_mention, prose)
    violations = must_not_mention_violations(ground_truth.must_not_mention, prose)

    fail_reasons: list[str] = []
    if source not in ("llm", "llm_retry"):
        # Templated fallback: the LLM translation failed validation twice. A
        # templated answer is grounded by construction, so it would otherwise
        # pass silently while masking the exact failure this project prevents.
        fail_reasons.append(f"source={source} (LLM translation failed -> templated fallback)")
    if not validation_ok:
        fail_reasons.append("validation_failed")
    if violations:
        fail_reasons.append(f"must_not_mention hit: {violations}")
    if verdict.semantic_score < SEMANTIC_T:
        fail_reasons.append(f"semantic_score {verdict.semantic_score:.2f} < {SEMANTIC_T}")
    if gate_insight and verdict.insight_score < INSIGHT_T:
        fail_reasons.append(
            f"low insight (engine read-out) {verdict.insight_score:.2f} < {INSIGHT_T}"
        )
    if not verdict.grounded:
        fail_reasons.append(f"judge: ungrounded {verdict.confabulation_flags}")

    passed = (
        source in ("llm", "llm_retry")
        and validation_ok
        and not violations
        and verdict.semantic_score >= SEMANTIC_T
        and verdict.grounded
        and (not gate_insight or verdict.insight_score >= INSIGHT_T)
    )

    return PositionScore(
        id=position_id,
        handler=handler,  # type: ignore[arg-type]
        passed=passed,
        validation_ok=validation_ok,
        source=source,  # type: ignore[arg-type]
        must_mention_coverage=coverage,
        must_not_mention_violations=violations,
        semantic_score=verdict.semantic_score,
        insight_score=verdict.insight_score,
        grounded=verdict.grounded,
        confabulation_flags=list(verdict.confabulation_flags),
        prose=prose,
        fail_reasons=fail_reasons,
    )


# ---------------------------------------------------------------------------
# Orchestration (lazy handler/LLM imports — needs engines at call time)
# ---------------------------------------------------------------------------
def _run_handler(
    position: EvalPosition,
    board: "chess.Board",
    *,
    model: object,
    stockfish_engine: object,
    lc0_engine: object | None,
    mode: str,
):
    """Dispatch to the right handler; return (findings, fallback, name, prompt_version)."""
    h = position.handler
    if h == "what_is_leela_seeing":
        from leela_chat.handlers.what_is_leela_seeing import (
            PROMPT_VERSION,
            PROMPT_VERSION_DETAILED,
            handle_what_is_leela_seeing,
            templated_fallback,
        )
        findings = handle_what_is_leela_seeing(
            board, model=model, stockfish_engine=stockfish_engine,
            lc0_engine=lc0_engine, mode=mode,
        )
        pv = PROMPT_VERSION_DETAILED if mode == "deep" else PROMPT_VERSION
        return findings, templated_fallback, h, pv

    if h == "why_this_move":
        from leela_chat.handlers.why_this_move import (
            PROMPT_VERSION,
            PROMPT_VERSION_DETAILED,
            handle_why_this_move,
            templated_fallback,
        )
        move = board.parse_san(position.move_san)  # validated at load
        findings = handle_why_this_move(
            board, move, model=model, stockfish_engine=stockfish_engine,
            lc0_engine=lc0_engine, mode=mode,
        )
        pv = PROMPT_VERSION_DETAILED if mode == "deep" else PROMPT_VERSION
        return findings, templated_fallback, h, pv

    if h == "did_you_consider":
        from leela_chat.handlers.did_you_consider import (
            PROMPT_VERSION,
            handle_did_you_consider,
            templated_fallback,
        )
        move = board.parse_san(position.move_san)
        findings = handle_did_you_consider(
            board, move, model=model, stockfish_engine=stockfish_engine,
            lc0_engine=lc0_engine,
        )
        return findings, templated_fallback, h, PROMPT_VERSION  # always-deep

    raise ValueError(f"unknown handler {h!r}")


def grade_position(
    position: EvalPosition,
    *,
    model: object,
    stockfish_engine: object,
    lc0_engine: object | None = None,
    judge: "JudgeBackend | None" = None,
    prod_client: "LLMClient | None" = None,
    mode: str = "quick",
    no_llm: bool = False,
    gate_insight: bool = False,
) -> PositionScore:
    """Run one eval position end-to-end and score it.

    ``no_llm=True`` skips the LLM translation + judge (renders the templated
    fallback and runs the mechanical validator only) — a fast plumbing-iteration
    path that is **explicitly not** a pass (source=templated) and not a
    substitute for a real run.
    """
    import chess

    board = chess.Board(position.fen)
    findings, fallback, handler_name, prompt_version = _run_handler(
        position, board, model=model, stockfish_engine=stockfish_engine,
        lc0_engine=lc0_engine, mode=mode,
    )

    if no_llm:
        from leela_chat.validator import validate_response
        prose = fallback(findings)
        vr = validate_response(prose, fen=findings.fen, findings=findings.model_dump())
        return score_prose(
            position_id=position.id, handler=position.handler, prose=prose,
            source="templated", validation_ok=vr.ok, ground_truth=position.ground_truth,
            verdict=JudgeVerdict(
                semantic_score=0.0, grounded=False, notes="judge disabled (--no-llm)",
            ),
            gate_insight=gate_insight,
        )

    from leela_chat.eval.judge import judge_prose

    prose, findings_json, source, validation_ok = produce_prose(
        position, model=model, stockfish_engine=stockfish_engine,
        lc0_engine=lc0_engine, prod_client=prod_client, mode=mode,
    )
    verdict = judge_prose(
        prose=prose,
        findings_json=findings_json,
        ground_truth=position.ground_truth,
        question=position.question,
        judge=judge,
    )
    return score_prose(
        position_id=position.id, handler=position.handler, prose=prose,
        source=source, validation_ok=validation_ok,
        ground_truth=position.ground_truth, verdict=verdict,
        gate_insight=gate_insight,
    )


def produce_prose(
    position: EvalPosition,
    *,
    model: object,
    stockfish_engine: object,
    lc0_engine: object | None = None,
    prod_client: "LLMClient | None" = None,
    mode: str = "quick",
) -> tuple[str, str, str, bool]:
    """Run handler + ``translate_and_validate`` (NO judge).

    Returns ``(prose, findings_json, source, validation_ok)``. Used by
    :func:`grade_position` and by the calibration harness (which needs prose to
    label, not a verdict).
    """
    import chess

    from leela_chat.llm.translate import translate_and_validate

    board = chess.Board(position.fen)
    findings, fallback, handler_name, prompt_version = _run_handler(
        position, board, model=model, stockfish_engine=stockfish_engine,
        lc0_engine=lc0_engine, mode=mode,
    )
    vt = translate_and_validate(
        findings, position.question, handler_name=handler_name,
        templated_fallback=fallback, prompt_version=prompt_version, client=prod_client,
    )
    return vt.text, findings.model_dump_json(indent=2), vt.source, vt.validation.ok
