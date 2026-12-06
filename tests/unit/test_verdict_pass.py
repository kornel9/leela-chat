"""Unit tests for the Chunk 7d verdict-pass extractor (5.D)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import chess

from leela_chat.engine.lc0_engine import Lc0SearchResult
from leela_chat.extractors.verdict_pass import (
    VERDICT_PASS_NODES,
    VerdictPass,
    extract_verdict_pass,
)

FIXTURES_DIR = Path(__file__).parent.parent / "unit" / "fixtures" / "lc0"


def _fake_engine() -> MagicMock:
    text = (FIXTURES_DIR / "starting_position.txt").read_text().splitlines()
    info_lines = [line for line in text if line and not line.startswith("#")]
    eng = MagicMock()
    eng.analyse_verbose.return_value = Lc0SearchResult(
        info_string_lines=info_lines,
        bestmove_uci="d2d4",
        nodes_requested=VERDICT_PASS_NODES,
        wall_seconds=12.0,
        search_complete=True,
    )
    return eng


def test_verdict_pass_reduces_to_compact_model() -> None:
    eng = _fake_engine()
    vp = extract_verdict_pass(chess.Board(), engine=eng, top_n=3)
    assert isinstance(vp, VerdictPass)
    assert vp.bestmove_uci == "d2d4"
    assert vp.bestmove_san == "d4"
    assert vp.search_complete is True
    assert 1 <= len(vp.children) <= 3
    # Children sorted by visits descending (inherited from extract_mcts).
    visits = [c.visits for c in vp.children]
    assert visits == sorted(visits, reverse=True)


def test_verdict_pass_constructs_own_bare_cold_sentinel() -> None:
    """ADR-0016 7d amendment: the verdict pass makes its OWN fresh bare
    object() sentinel internally — deterministic cold, order-independent,
    impossible for callers to accidentally warm."""
    eng = _fake_engine()
    extract_verdict_pass(chess.Board(), engine=eng)
    kwargs = eng.analyse_verbose.call_args.kwargs
    assert type(kwargs["game"]) is object
    assert kwargs["multipv"] == 1
    assert kwargs["nodes"] == VERDICT_PASS_NODES


def test_verdict_pass_two_calls_use_distinct_sentinels() -> None:
    eng = _fake_engine()
    extract_verdict_pass(chess.Board(), engine=eng)
    extract_verdict_pass(chess.Board(), engine=eng)
    games = [c.kwargs["game"] for c in eng.analyse_verbose.call_args_list]
    assert games[0] is not games[1]
