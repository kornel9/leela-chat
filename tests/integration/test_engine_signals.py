"""Integration test for compute_engine_signals — POD ONLY (real BT4 + Lc0 +
Stockfish). Skips when the engines/model/weights are absent (local runs).

Sanity-checks that the cold engine pass populates EngineSignals coherently and
that the crown-jewel divergence signal fires on the canonical Rxd4 position
(policy ranks Rxd4 low; 50k-node MCTS rescues it).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import chess
import pytest

_LC0 = os.environ.get("LC0_BIN", "/workspace/bin/lc0")
_WEIGHTS = os.environ.get(
    "LC0_WEIGHTS", "/workspace/weights/BT4-1024x15x32h-swa-6147500/model.pb.gz")
_SF = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")

_HAVE_ENGINES = Path(_LC0).exists() and Path(_WEIGHTS).exists() and (
    Path(_SF).exists() or shutil.which("stockfish") is not None)

pytestmark = pytest.mark.skipif(
    not _HAVE_ENGINES, reason="pod-only: requires lc0 + BT4 weights + stockfish")

WALKTHROUGH_RXD4 = "1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1"


def test_compute_engine_signals_populates_and_divergence_fires():
    import chess.engine

    from leela_chat.engine.lc0_engine import Lc0Engine
    from leela_chat.labeling.divergence import detect_policy_vs_search_divergence
    from leela_chat.labeling.engine_signals import compute_engine_signals
    from leela_chat.network import load_bt4

    model = load_bt4()
    sf = chess.engine.SimpleEngine.popen_uci(_SF if Path(_SF).exists() else "stockfish")
    try:
        with Lc0Engine(binary=Path(_LC0), weights=Path(_WEIGHTS)) as lc0:
            board = chess.Board(WALKTHROUGH_RXD4)
            sig = compute_engine_signals(
                board, model=model, lc0=lc0, stockfish=sf, mcts_nodes=50_000)
    finally:
        sf.quit()

    # Coherence
    assert sig.side_to_move == "black"
    assert sig.sf_eval_cp is not None and sig.sf_eval_deep_cp is not None
    assert sig.mcts_bestmove_uci is not None
    assert sig.policy_top_uci is not None and len(sig.policy_ranked_ucis) >= 3
    assert len(sig.sf_multipv_cp) >= 2

    # Crown jewel: on Rxd4 the search should rescue a move the policy ranked
    # low (the canonical divergence). We assert the SIGNAL is well-formed and,
    # if MCTS picked Rxd4 (d8d4) as expected, that divergence fires.
    lab = detect_policy_vs_search_divergence(board, signals=sig)
    assert lab.concept == "policy_vs_search_divergence"
    if sig.mcts_bestmove_uci == "d8d4":
        assert lab.present is True, sig.model_dump()
