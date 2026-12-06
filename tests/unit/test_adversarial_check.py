"""Unit tests for the Chunk 7f adversarial Stockfish cross-check."""
from __future__ import annotations

import chess

from leela_chat.extractors.adversarial_check import (
    AdversarialCheck,
    extract_adversarial_check,
)
from leela_chat.extractors.mcts_parser import (
    MCTSChild,
    MCTSFindings,
    MCTSRootStats,
)
from leela_chat.extractors.stockfish import (
    StockfishMoveCandidate,
    StockfishResult,
)

_FEN = "1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1"


def _child(uci, san, visits, q=0.5):
    return MCTSChild(uci=uci, san=san, visits=visits, visits_in_flight=0,
                     prior_pct=5.0, q=q, v=q, wl=q, draw=0.01,
                     moves_left=70.0, u=0.004, s=0.97, pv_san=[])


def _mcts(children):
    total = sum(c.visits for c in children) + 100
    return MCTSFindings(
        total_nodes_searched=total, bestmove_uci=children[0].uci,
        bestmove_san=children[0].san, children=children,
        root_stats=MCTSRootStats(visits=total, visits_in_flight=0,
                                 prior_pct=80.0, q=0.5, v=0.5, wl=0.5,
                                 draw=0.04, moves_left=75.0),
        search_complete=True,
    )


def _sf(cands):
    return StockfishResult(depth=30, nodes=10_000, root_eval_cp=-100,
                           root_mate_in=None, top_moves=cands)


class _RecordingEngine:
    """Stands in for Lc0Engine; records the focused-pass call."""
    def __init__(self, focused_findings):
        self._focused = focused_findings
        self.calls = []

    def analyse_verbose(self, board, *, nodes, log_live_stats=False,
                        multipv=1, root_moves=None, game=None):
        raise AssertionError("extractor must use the focused wrapper")


def test_no_disagreement_returns_none(monkeypatch):
    mcts = _mcts([_child("d8d4", "Rxd4", 4000), _child("b8b1", "Rxb1+", 900)])
    sf = _sf([
        StockfishMoveCandidate(uci="d8d4", san="Rxd4", eval_cp=-310,
                               mate_in=None, pv_san=["Rxd4"]),
        StockfishMoveCandidate(uci="b8b1", san="Rxb1+", eval_cp=-120,
                               mate_in=None, pv_san=["Rxb1+"]),
    ])
    out = extract_adversarial_check(
        chess.Board(_FEN), engine=object(), stockfish_result=sf, mcts=mcts,
    )
    assert out is None


def test_none_without_mcts():
    sf = _sf([StockfishMoveCandidate(uci="d8d4", san="Rxd4", eval_cp=-310,
                                     mate_in=None, pv_san=["Rxd4"])])
    assert extract_adversarial_check(
        chess.Board(_FEN), engine=object(), stockfish_result=sf, mcts=None,
    ) is None


def test_neglected_sf_move_triggers_focused_pass(monkeypatch):
    """SF's #2 move has 3 exploration visits → focused pass runs COLD on
    that move and the finding carries its verdict."""
    import leela_chat.extractors.adversarial_check as mod
    mcts = _mcts([_child("d8d4", "Rxd4", 4000), _child("e5g5", "Qg5", 3)])
    sf = _sf([
        StockfishMoveCandidate(uci="d8d4", san="Rxd4", eval_cp=-310,
                               mate_in=None, pv_san=["Rxd4"]),
        StockfishMoveCandidate(uci="e5g5", san="Qg5", eval_cp=-150,
                               mate_in=None, pv_san=["Qg5"]),
    ])
    seen = {}

    def _fake_focused(board, *, engine, focal_move, max_nodes=10_000,
                      target_selected_n=6, game=None):
        seen["focal"] = focal_move.uci()
        seen["game"] = game
        seen["max_nodes"] = max_nodes
        return _mcts([_child("e5g5", "Qg5", 9500, q=-0.31)])

    monkeypatch.setattr(mod, "extract_mcts_trajectory_focused", _fake_focused)
    out = extract_adversarial_check(
        chess.Board(_FEN), engine=object(), stockfish_result=sf, mcts=mcts,
    )
    assert isinstance(out, AdversarialCheck)
    assert out.san == "Qg5" and out.sf_rank == 2
    assert out.exploration_visits == 3
    assert out.focused_q == -0.31
    assert seen["focal"] == "e5g5"
    assert type(seen["game"]) is object  # cold sentinel, ADR-0016
    assert seen["max_nodes"] == 10_000


def test_unexpanded_sf_move_counts_as_zero_visits(monkeypatch):
    import leela_chat.extractors.adversarial_check as mod
    mcts = _mcts([_child("d8d4", "Rxd4", 4000)])
    sf = _sf([
        StockfishMoveCandidate(uci="d8d4", san="Rxd4", eval_cp=-310,
                               mate_in=None, pv_san=["Rxd4"]),
        StockfishMoveCandidate(uci="h7h6", san="h6", eval_cp=-90,
                               mate_in=None, pv_san=["h6"]),
    ])
    monkeypatch.setattr(
        mod, "extract_mcts_trajectory_focused",
        lambda board, *, engine, focal_move, max_nodes=10_000,
        target_selected_n=6, game=None: _mcts([_child("h7h6", "h6", 8000, q=0.1)]),
    )
    out = extract_adversarial_check(
        chess.Board(_FEN), engine=object(), stockfish_result=sf, mcts=mcts,
    )
    assert out is not None and out.exploration_visits == 0
