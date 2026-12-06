"""Unit tests for the complexity / sharpness extractor (Track A, MCTS-only).

Synthetic ``MCTSFindings`` + ``StockfishResult`` fixtures — no engine/GPU. Exercises
the four signal groups (decisiveness, sharpness, search-difficulty, Leela↔SF) plus the
None-fallback paths (no Stockfish, quick-mode = no trajectory).
"""
from __future__ import annotations

from leela_chat.extractors.complexity import extract_complexity
from leela_chat.extractors.mcts_parser import (
    MCTSChild,
    MCTSFindings,
    MCTSTrajectorySummary,
)
from leela_chat.extractors.stockfish import StockfishMoveCandidate, StockfishResult


def _child(
    uci: str,
    san: str,
    *,
    visits: int,
    q: float,
    prior_pct: float = 10.0,
    trajectory_summary: MCTSTrajectorySummary | None = None,
) -> MCTSChild:
    """Minimal MCTSChild with the fields complexity reads; rest set to neutral defaults."""
    return MCTSChild(
        uci=uci, san=san, visits=visits, visits_in_flight=0, prior_pct=prior_pct,
        q=q, v=q, wl=q, draw=0.3, moves_left=20.0, u=0.0, s=0.0,
        trajectory_summary=trajectory_summary,
    )


def _findings(children: list[MCTSChild], *, best_uci: str, total: int) -> MCTSFindings:
    return MCTSFindings(
        total_nodes_searched=total,
        bestmove_uci=best_uci,
        bestmove_san=best_uci,
        children=children,
        root_stats=None,
        search_complete=True,
    )


def _sf(top: list[tuple[str, int]], *, root_cp: int) -> StockfishResult:
    """top = [(uci, eval_cp), ...] best first."""
    return StockfishResult(
        depth=15, nodes=100000, root_eval_cp=root_cp, root_mate_in=None,
        top_moves=[
            StockfishMoveCandidate(uci=u, san=u, eval_cp=cp, mate_in=None, pv_san=[u])
            for u, cp in top
        ],
    )


def test_sharp_position_one_clear_move() -> None:
    """One move dominates visits + Q, Stockfish eval swings hard ⇒ decisive + sharp."""
    mcts = _findings(
        [
            _child("g1f3", "Nf3", visits=900, q=0.40),
            _child("e2e4", "e4", visits=60, q=0.05),
            _child("d2d4", "d4", visits=40, q=0.02),
        ],
        best_uci="g1f3", total=1000,
    )
    sf = _sf([("g1f3", 40), ("e2e4", -120), ("d2d4", -150)], root_cp=40)
    c = extract_complexity(mcts, sf)

    assert c.n_candidates == 3
    assert c.best_move_uci == "g1f3"
    assert c.best_move_q == 0.40
    assert c.best_alt_q == 0.05  # best of the OTHER candidates
    assert abs(c.q_gap_to_alt - 0.35) < 1e-9  # decisive
    assert abs(c.best_visit_share - 0.90) < 1e-9  # MCTS confident
    assert c.sf_root_eval_cp == 40
    assert c.sf_eval_spread_cp == 190  # 40 - (-150); a wrong move is punished
    assert c.leela_sf_agree is True


def test_forgiving_position_many_equal_moves() -> None:
    """Several moves with near-equal Q + tight Stockfish spread ⇒ contested / simple."""
    mcts = _findings(
        [
            _child("a2a3", "a3", visits=280, q=0.11),
            _child("h2h3", "h3", visits=260, q=0.10),
            _child("b2b3", "b3", visits=240, q=0.09),
        ],
        best_uci="a2a3", total=800,
    )
    sf = _sf([("a2a3", 12), ("h2h3", 10), ("b2b3", 8)], root_cp=12)
    c = extract_complexity(mcts, sf)

    assert abs(c.q_gap_to_alt - 0.01) < 1e-9  # barely ahead — contested
    assert c.best_visit_share < 0.4  # no dominant move
    assert c.sf_eval_spread_cp == 4  # tight — many roads hold


def test_no_stockfish_leaves_sf_fields_none() -> None:
    mcts = _findings([_child("g1f3", "Nf3", visits=500, q=0.3)], best_uci="g1f3", total=500)
    c = extract_complexity(mcts, None)
    assert c.sf_root_eval_cp is None
    assert c.sf_eval_spread_cp is None
    assert c.leela_sf_agree is None
    # single candidate ⇒ no alternative, no gap
    assert c.best_alt_q is None
    assert c.q_gap_to_alt is None
    assert abs(c.best_visit_share - 1.0) < 1e-9


def test_trajectory_summary_populates_search_difficulty() -> None:
    """Deep-mode best move carries a trajectory ⇒ q_range / crossed-zero / stabilization surface."""
    traj = MCTSTrajectorySummary(
        q_first=-0.10, q_last=0.30, q_peak=0.35, q_peak_at_visits=700,
        q_trough=-0.20, q_trough_at_visits=50, q_stabilized_at_visits=600,
        visit_growth_rate=5.0, q_crossed_zero=True, inflection_points=[], block_count=20,
    )
    mcts = _findings(
        [_child("e2e4", "e4", visits=900, q=0.30, trajectory_summary=traj)],
        best_uci="e2e4", total=900,
    )
    c = extract_complexity(mcts, None)
    assert abs(c.best_move_q_range - 0.55) < 1e-9  # 0.35 - (-0.20)
    assert c.best_move_q_crossed_zero is True
    assert c.best_move_q_stabilized_at_visits == 600


def test_quick_mode_no_trajectory_leaves_difficulty_none() -> None:
    mcts = _findings([_child("e2e4", "e4", visits=900, q=0.30)], best_uci="e2e4", total=900)
    c = extract_complexity(mcts, None)
    assert c.best_move_q_range is None
    assert c.best_move_q_crossed_zero is None
    assert c.best_move_q_stabilized_at_visits is None


def test_leela_sf_disagree() -> None:
    mcts = _findings(
        [_child("g1f3", "Nf3", visits=500, q=0.2), _child("e2e4", "e4", visits=300, q=0.18)],
        best_uci="g1f3", total=800,
    )
    sf = _sf([("e2e4", 30), ("g1f3", 25)], root_cp=30)  # SF prefers e4, Leela prefers Nf3
    c = extract_complexity(mcts, sf)
    assert c.leela_sf_agree is False
