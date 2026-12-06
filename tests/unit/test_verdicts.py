"""Unit tests for the ADR-0025 owner-verdict capture (REPL eval mechanism)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from leela_chat.cli.verdicts import prompt_verdict, record_verdict


# ---- prompt_verdict keystroke mapping --------------------------------------
@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("u", "useful"),
        ("U", "useful"),
        ("useful", "useful"),
        ("n", "not_useful"),
        ("w", "wrong"),
        ("", None),
        ("   ", None),
        ("x", None),
    ],
)
def test_prompt_verdict_maps_keystrokes(typed: str, expected: str | None) -> None:
    assert prompt_verdict(input_fn=lambda _prompt: typed) == expected


def test_prompt_verdict_eof_skips() -> None:
    def _raise(_prompt: str) -> str:
        raise EOFError

    assert prompt_verdict(input_fn=_raise) is None


def test_prompt_verdict_interrupt_skips() -> None:
    def _raise(_prompt: str) -> str:
        raise KeyboardInterrupt

    assert prompt_verdict(input_fn=_raise) is None


# ---- record_verdict JSONL output --------------------------------------------
def test_record_verdict_appends_parseable_jsonl(tmp_path: Path) -> None:
    log = tmp_path / "nested" / "verdicts.jsonl"
    for verdict in ("useful", "wrong"):
        record_verdict(
            verdict=verdict,
            fen="6k1/5ppp/8/8/8/8/5PPP/6K1 w - - 0 1",
            question="what is leela seeing?",
            handler_name="what_is_leela_seeing",
            prompt_version=9,
            source="llm",
            validation_ok=True,
            mode="deep",
            log_path=log,
        )

    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["verdict"] == "useful"
    assert first["handler"] == "what_is_leela_seeing"
    assert first["prompt_version"] == 9
    assert first["source"] == "llm"
    assert first["validation_ok"] is True
    assert first["mode"] == "deep"
    assert first["fen"].endswith(" w - - 0 1")
    assert "ts" in first
    assert json.loads(lines[1])["verdict"] == "wrong"
