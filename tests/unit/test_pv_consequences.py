"""Unit tests for the 7l.3 PV-consequence extractor."""
from __future__ import annotations

import chess

from leela_chat.extractors.pv_consequences import extract_pv_consequences

_WALK = "1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1"


def test_exchange_sequence_swing():
    # Rxd4 (takes N, +3) Rxd4 (takes R, -5) Qxd4 (takes R? no — takes the
    # white rook on d4: +5) → mechanical from the board.
    pc = extract_pv_consequences(
        chess.Board(_WALK), ["Rxd4", "Rxd4", "Qxd4+"], source_field="stockfish",
    )
    assert pc is not None and pc.plies_walked == 3
    assert pc.material_swing == 3 - 5 + 5  # N, then own R lost, then R back
    assert pc.captures[0] == "Rxd4 takes knight"
    assert pc.ends_in_check is True


def test_quiet_line_zero_swing():
    pc = extract_pv_consequences(
        chess.Board(), ["e4", "e5", "Nf3", "Nc6"], source_field="mcts",
    )
    assert pc is not None and pc.material_swing == 0 and pc.captures == []


def test_promotion_counted():
    b = chess.Board("8/P7/8/3k4/8/8/8/7K w - - 0 1")
    pc = extract_pv_consequences(b, ["a8=Q+"], source_field="test")
    assert pc is not None and pc.promotions == 1 and pc.material_swing == 8


def test_illegal_ply_returns_none():
    pc = extract_pv_consequences(chess.Board(), ["e4", "Ke7"], source_field="x")
    assert pc is None


def test_empty_returns_none():
    assert extract_pv_consequences(chess.Board(), [], source_field="x") is None
