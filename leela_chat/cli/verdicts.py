"""Owner-verdict capture for REPL answers (ADR-0025 eval mechanism).

Per ADR-0025, the project's subjective-quality signal is the owner's
one-keystroke verdict on real answers, logged as JSONL. This module is
deliberately tiny: ``prompt_verdict`` maps a single keystroke to a verdict
string (or ``None`` = skipped); ``record_verdict`` appends one structured
line to the log.

The REPL is the ONLY caller of ``prompt_verdict`` — ``_answer_one`` and the
batch callers (smoke battery, capture scripts) must never block on input.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from loguru import logger

VERDICT_LOG_PATH = Path("logs/verdicts.jsonl")

VERDICT_PROMPT = "verdict? [u]seful / [n]ot useful / [w]rong / Enter=skip > "

_KEY_TO_VERDICT = {
    "u": "useful",
    "n": "not_useful",
    "w": "wrong",
}


def prompt_verdict(input_fn: Callable[[str], str] = input) -> str | None:
    """Ask for a one-keystroke verdict; ``None`` means skipped.

    Never raises: EOF / interrupt (non-interactive stdin, Ctrl-C) and
    unrecognized keys all map to "skipped" so verdict capture can never
    block or crash the REPL flow.
    """
    try:
        raw = input_fn(VERDICT_PROMPT).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None
    if not raw:
        return None
    return _KEY_TO_VERDICT.get(raw[0])


def record_verdict(
    *,
    verdict: str,
    fen: str,
    question: str,
    handler_name: str,
    prompt_version: int,
    source: str,
    validation_ok: bool,
    mode: str,
    note: str | None = None,
    log_path: Path = VERDICT_LOG_PATH,
) -> None:
    """Append one verdict line to the JSONL log (creates parent dirs).

    ``note`` carries free-text owner commentary (e.g. a nuanced verdict
    like "grounded but telemetry-grade — deferred to 7m, not a rollback").
    Omitted from the line when None to keep the common REPL path compact.
    """
    line = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict,
        "fen": fen,
        "question": question,
        "handler": handler_name,
        "prompt_version": prompt_version,
        "source": source,
        "validation_ok": validation_ok,
        "mode": mode,
    }
    if note is not None:
        line["note"] = note
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")
    logger.debug("Verdict recorded: {} ({})", verdict, handler_name)
