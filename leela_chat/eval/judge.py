"""LLM-as-judge for the eval grader (A2).

Scores a handler's prose for SEMANTIC accuracy + GROUNDEDNESS against the
findings JSON the prose was generated from. This is the only place semantic
quality is judged; mechanical legality/grounding is the validator's job
(``leela_chat/validator``), and ``must_mention``/``must_not_mention`` are
lexical signals in the grader.

Two trust properties, both from the gate-the-gate critiques:

1. **Anti-confabulation = Rule 1 applied to the judge.** The judge is NOT a
   chess engine and has no opinion on the position. It scores the prose ONLY
   against the provided findings JSON + ground_truth; any prose claim it cannot
   trace to a findings field is a confabulation — *even if it is a true chess
   fact* — because the live system cannot guarantee ungrounded claims. The
   rubric lives in the versioned prompt ``prompts/_eval_judge/vN.md``.
2. **Cross-family recommended.** A same-provider judge (Anthropic judging the
   Anthropic translator) shares blind spots, so :func:`resolve_judge` warns when
   the judge is Anthropic and a cross-family ``openai:<model>`` judge is
   available. The hard trust gate is calibration (``calibrate_judge.py``), which
   measures whichever judge against human labels before any baseline is trusted.

The judge **fails closed**: an empty / API-errored / unparseable response yields
a not-grounded, zero-score verdict — never a silent pass.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from loguru import logger

from leela_chat.eval.types import GroundTruth, JudgeVerdict
from leela_chat.llm.client import MODE_MODEL, LLMClient, LLMMode

JUDGE_PROMPT_VERSION = 2  # v2 adds the insight axis (product bar); v1 retained

_PROMPTS_DIR = Path(__file__).resolve().parents[1] / "llm" / "prompts" / "_eval_judge"

# Friendly aliases for --judge-model.
_JUDGE_ALIASES: dict[str, tuple[str, str]] = {
    "opus": ("anthropic", "claude-opus-4-8"),
    "haiku": ("anthropic", "claude-haiku-4-5"),
    "sonnet": ("anthropic", "claude-sonnet-4-6"),
}

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


def _load_judge_prompt(version: int) -> str:
    return (_PROMPTS_DIR / f"v{version}.md").read_text()


class JudgeBackend:
    """Provider-agnostic judge: ``complete(system, user) -> text`` at temp 0."""

    def __init__(self, provider: str, model: str) -> None:
        if provider not in ("anthropic", "openai"):
            raise ValueError(f"unknown judge provider {provider!r}")
        self.provider = provider
        self.model = model
        # The translator (MODE_MODEL[PROD]) is always Anthropic; an Anthropic
        # judge therefore shares family blind spots with it.
        self.same_provider_as_translator = provider == "anthropic"
        self._anthropic = (
            LLMClient(model=model, temperature=0.0, max_tokens=800)
            if provider == "anthropic" else None
        )

    def complete(self, *, system: str, user: str) -> str:
        if self.provider == "anthropic":
            assert self._anthropic is not None
            return self._anthropic.complete(system=system, user=user).text
        # Cross-family (OpenAI), lazily imported so the package isn't required
        # unless a cross-family judge is actually used.
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - environment-dependent
            raise RuntimeError(
                "judge provider 'openai' requires the `openai` package (uv add openai)"
            ) from exc
        try:
            client = openai.OpenAI()  # reads OPENAI_API_KEY
            resp = client.chat.completions.create(
                model=self.model,
                temperature=0,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            return resp.choices[0].message.content or ""
        except Exception as exc:  # noqa: BLE001 - judge must fail closed
            logger.warning(f"OpenAI judge error ({type(exc).__name__}): {exc}; failing closed")
            return ""


def resolve_judge(spec: str) -> JudgeBackend:
    """Map a ``--judge-model`` spec to a :class:`JudgeBackend`.

    Specs: ``opus`` / ``haiku`` / ``sonnet`` (aliases), ``anthropic:<model>``,
    ``openai:<model>``, a bare ``gpt*`` / ``o[1-4]*`` (→ openai), or a raw model
    id (→ anthropic).
    """
    spec = spec.strip()
    if spec in _JUDGE_ALIASES:
        provider, model = _JUDGE_ALIASES[spec]
    elif spec.startswith("openai:"):
        provider, model = "openai", spec.split(":", 1)[1]
    elif spec.startswith("anthropic:"):
        provider, model = "anthropic", spec.split(":", 1)[1]
    elif spec.startswith(("gpt", "o1", "o3", "o4")):
        provider, model = "openai", spec
    else:
        provider, model = "anthropic", spec

    backend = JudgeBackend(provider, model)
    if backend.same_provider_as_translator:
        logger.warning(
            f"Eval judge ({model}) is the SAME provider as the translator "
            f"({MODE_MODEL[LLMMode.PROD]}) — shared family blind spots. A cross-family "
            f"judge (--judge-model openai:<model>) is recommended for the trusted "
            f"baseline; calibration must catch shared-blind-spot misses."
        )
    return backend


def _build_judge_payload(
    question: str, findings_json: str, gt: GroundTruth, prose: str,
) -> str:
    gt_lines: list[str] = []
    if gt.best_move_san:
        gt_lines.append(f"- engine best move (reference): {gt.best_move_san}")
    if gt.reasoning_tags:
        gt_lines.append(f"- themes a good answer covers: {', '.join(gt.reasoning_tags)}")
    if gt.judge_rubric:
        gt_lines.append(f"- rubric: {gt.judge_rubric}")
    return "\n\n".join([
        f"## Question asked\n{question}",
        f"## Findings JSON (the ONLY source of truth for chess facts)\n"
        f"```json\n{findings_json}\n```",
        "## Ground-truth rubric (guides semantic_score; NOT a source of new chess facts)\n"
        + ("\n".join(gt_lines) or "- (none)"),
        f"## Prose under evaluation\n{prose}",
        "## Your task\nReturn ONLY the JSON object specified in the system prompt.",
    ])


def _fail_closed(reason: str, judge: JudgeBackend) -> JudgeVerdict:
    return JudgeVerdict(
        semantic_score=0.0,
        grounded=False,
        confabulation_flags=[reason],
        notes=f"judge failed closed: {reason}",
        judge_model=judge.model,
        judge_prompt_version=JUDGE_PROMPT_VERSION,
    )


def _parse_verdict(text: str, judge: JudgeBackend) -> JudgeVerdict:
    match = _JSON_RE.search(text)
    if not match:
        return _fail_closed("judge_unparseable_no_json", judge)
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return _fail_closed("judge_unparseable_json", judge)
    try:
        return JudgeVerdict(
            semantic_score=max(0.0, min(1.0, float(data.get("semantic_score", 0.0)))),
            insight_score=max(0.0, min(1.0, float(data.get("insight_score", 0.0)))),
            grounded=bool(data.get("grounded", False)),
            confabulation_flags=[str(x) for x in (data.get("confabulation_flags") or [])],
            notes=str(data.get("notes", "")),
            judge_model=judge.model,
            judge_prompt_version=JUDGE_PROMPT_VERSION,
        )
    except (ValueError, TypeError):
        return _fail_closed("judge_bad_fields", judge)


def judge_prose(
    *,
    prose: str,
    findings_json: str,
    ground_truth: GroundTruth,
    question: str,
    judge: JudgeBackend,
) -> JudgeVerdict:
    """Score one position's prose. Fails closed on any judge failure."""
    system = _load_judge_prompt(JUDGE_PROMPT_VERSION)
    user = _build_judge_payload(question, findings_json, ground_truth, prose)
    text = judge.complete(system=system, user=user)
    if not text.strip():
        return _fail_closed("judge_empty_or_api_error", judge)
    return _parse_verdict(text, judge)
