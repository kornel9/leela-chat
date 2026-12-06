"""Unit tests for the differential handler (Track A2, MCTS-only).

Monkeypatches the three extractors (network / Stockfish / MCTS) with synthetic findings so the
test exercises the handler's ASSEMBLY + differential logic (agree flag, eval_gap/q_gap signing,
refutation, complexity wiring) with no engines/GPU/LLM.
"""
from __future__ import annotations

import chess
import pytest

import leela_chat.handlers.why_is_my_move_wrong as H
from leela_chat.extractors.mcts_parser import MCTSChild, MCTSFindings
from leela_chat.extractors.network_inference import MoveCandidate, NetworkInferenceResult, WDL
from leela_chat.extractors.stockfish import StockfishMoveCandidate, StockfishResult


def _child(uci, san, *, visits, q):
    return MCTSChild(uci=uci, san=san, visits=visits, visits_in_flight=0, prior_pct=10.0,
                     q=q, v=q, wl=q, draw=0.3, moves_left=30.0, u=0.0, s=0.0)


def _leela():
    return NetworkInferenceResult(
        fen=chess.STARTING_FEN, side_to_move="white",
        top_moves=[MoveCandidate(uci="g1f3", san="Nf3", policy_pct=40.0),
                   MoveCandidate(uci="e2e4", san="e4", policy_pct=30.0)],
        wdl=WDL(white_wins=0.5, draw=0.3, black_wins=0.2),
        moves_left_estimate=30.0, moves_left_plies=60.0, eval_cp=30,
    )


def _sf():
    return StockfishResult(
        depth=15, nodes=100000, root_eval_cp=35, root_mate_in=None,
        top_moves=[
            StockfishMoveCandidate(uci="g1f3", san="Nf3", eval_cp=35, mate_in=None, pv_san=["Nf3", "d5"]),
            StockfishMoveCandidate(uci="e2e4", san="e4", eval_cp=10, mate_in=None, pv_san=["e4", "c5", "Nf3"]),
        ],
    )


def _mcts():
    return MCTSFindings(
        total_nodes_searched=1000, bestmove_uci="g1f3", bestmove_san="Nf3",
        children=[_child("g1f3", "Nf3", visits=800, q=0.30), _child("e2e4", "e4", visits=200, q=0.10)],
        root_stats=None, search_complete=True,
    )


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(H, "extract_network_inference", lambda *a, **k: _leela())
    monkeypatch.setattr(H, "extract_stockfish_eval", lambda *a, **k: _sf())
    monkeypatch.setattr(H, "extract_mcts", lambda *a, **k: _mcts())


def test_disagreement_user_move_is_worse(patched) -> None:
    board = chess.Board()
    f = H.handle_why_is_my_move_wrong(
        board, chess.Move.from_uci("e2e4"),
        model=None, stockfish_engine=None, lc0_engine=object(),  # truthy => MCTS branch runs
    )
    assert f.agree is False
    assert f.leela_best.uci == "g1f3" and f.user_move.uci == "e2e4"
    # White to move: g1f3 eval 35 vs e2e4 eval 10 => user worse by 25 cp.
    assert f.eval_gap_cp == 25
    # Leela Q 0.30 vs user Q 0.10 => user worse by 0.20.
    assert abs(f.q_gap - 0.20) < 1e-9
    # Refutation = Stockfish PV after the user's move.
    assert f.refutation_pv_san == ["e4", "c5", "Nf3"]
    # Per-move ranks resolved.
    assert f.user_move.policy_rank == 2 and f.leela_best.policy_rank == 1
    assert f.user_move.mcts_rank_by_visits == 2 and f.leela_best.mcts_rank_by_visits == 1
    # Complexity wired in.
    assert f.complexity.best_move_uci == "g1f3"
    assert f.complexity.sf_eval_spread_cp == 25  # 35 - 10


def test_agreement_when_user_plays_leelas_move(patched) -> None:
    board = chess.Board()
    f = H.handle_why_is_my_move_wrong(
        board, chess.Move.from_uci("g1f3"),
        model=None, stockfish_engine=None, lc0_engine=object(),
    )
    assert f.agree is True
    assert f.eval_gap_cp == 0   # same move
    assert abs(f.q_gap) < 1e-9


def test_no_mcts_falls_back_to_policy_stockfish(patched, monkeypatch) -> None:
    board = chess.Board()
    f = H.handle_why_is_my_move_wrong(
        board, chess.Move.from_uci("e2e4"),
        model=None, stockfish_engine=None, lc0_engine=None,  # no MCTS
    )
    assert f.mcts is None
    assert f.q_gap is None              # needs MCTS
    assert f.eval_gap_cp == 25          # Stockfish still gives the gap
    # Leela's pick falls back to policy top-1 (g1f3).
    assert f.leela_best.uci == "g1f3"
    assert f.complexity is not None     # minimal complexity from Stockfish alone
    assert f.user_move.mcts_child is None


def test_black_to_move_eval_gap_sign(patched, monkeypatch) -> None:
    """For Black to move, lower White-POV eval is better — the gap must still be >=0 when worse."""
    board = chess.Board("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1")
    # Black: best move g8f6 eval -35 (good for Black), user e7e5 eval -10 (less good) => worse by 25.
    monkeypatch.setattr(H, "extract_network_inference", lambda *a, **k: NetworkInferenceResult(
        fen=board.fen(), side_to_move="black",
        top_moves=[MoveCandidate(uci="g8f6", san="Nf6", policy_pct=40.0),
                   MoveCandidate(uci="e7e5", san="e5", policy_pct=30.0)],
        wdl=WDL(white_wins=0.2, draw=0.3, black_wins=0.5),
        moves_left_estimate=30.0, moves_left_plies=60.0, eval_cp=-30))
    monkeypatch.setattr(H, "extract_stockfish_eval", lambda *a, **k: StockfishResult(
        depth=15, nodes=100000, root_eval_cp=-35, root_mate_in=None,
        top_moves=[StockfishMoveCandidate(uci="g8f6", san="Nf6", eval_cp=-35, mate_in=None, pv_san=["Nf6"]),
                   StockfishMoveCandidate(uci="e7e5", san="e5", eval_cp=-10, mate_in=None, pv_san=["e5"])]))
    monkeypatch.setattr(H, "extract_mcts", lambda *a, **k: MCTSFindings(
        total_nodes_searched=1000, bestmove_uci="g8f6", bestmove_san="Nf6",
        children=[_child("g8f6", "Nf6", visits=800, q=0.30), _child("e7e5", "e5", visits=200, q=0.10)],
        root_stats=None, search_complete=True))
    f = H.handle_why_is_my_move_wrong(board, chess.Move.from_uci("e7e5"),
                                      model=None, stockfish_engine=None, lc0_engine=object())
    assert f.eval_gap_cp == 25  # (user -10) - (best -35) = 25, Black's move is worse


def test_translate_and_validate_grounded_prose_passes(patched) -> None:
    """Wiring check: the differential prompt loads, grounded prose validates (source='llm', not fallback).

    Verifies the CLI's translate+validate path end-to-end for the new handler — the prompt cites only
    literal findings fields + the already-supported visit-share, so no validator extension is needed.
    (The gold-standard real-LLM+Stockfish pod smoke is the follow-up; this guards the wiring.)
    """
    from leela_chat.llm.client import LLMResponse
    from leela_chat.llm.translate import translate_and_validate

    f = H.handle_why_is_my_move_wrong(chess.Board(), chess.Move.from_uci("e2e4"),
                                      model=None, stockfish_engine=None, lc0_engine=object())
    grounded = ("Leela prefers Nf3 over your e4, a gap of 25 cp. Both keep the balance, "
                "so e4 is not a mistake — just a touch less precise than Nf3.")

    class _Client:
        def translate(self, *, system_prompt, findings_json, question, **kw):
            assert "leela_best" in system_prompt and "e4" in question
            return LLMResponse(text=grounded, model="mock", input_tokens=10, output_tokens=20)

    result = translate_and_validate(
        findings=f, question="why is e4 wrong?", handler_name=H.HANDLER_NAME,
        templated_fallback=H.templated_fallback, prompt_version=H.PROMPT_VERSION, client=_Client())
    assert result.source == "llm", f"grounded prose should validate, got {result.source}: {result.validation}"
    assert result.validation.ok is True


def test_deep_mode_trajectory_pass_runs_cold_with_fresh_sentinel(monkeypatch):
    """7d Step 5.B (ADR-0016): H4's deep-mode trajectory pass passes a
    fresh bare object() sentinel (complexity reads trajectory data)."""
    import leela_chat.handlers.why_is_my_move_wrong as H
    monkeypatch.setattr(H, "extract_network_inference", lambda *a, **k: _leela())
    monkeypatch.setattr(H, "extract_stockfish_eval", lambda *a, **k: _sf())
    seen: dict[str, object] = {}

    def _rec_traj(board, *, engine, max_nodes=10000, multipv=1, game=None):
        seen["game"] = game
        return _mcts()

    monkeypatch.setattr(H, "extract_mcts_trajectory", _rec_traj)

    H.handle_why_is_my_move_wrong(
        chess.Board(), chess.Move.from_uci("e2e4"),
        model=object(), stockfish_engine=object(), lc0_engine=object(),
        mode="deep",
    )

    assert type(seen["game"]) is object
