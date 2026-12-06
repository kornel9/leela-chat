"""Unit tests for the 7k.3 material-delta extractor."""
from __future__ import annotations

import chess

from leela_chat.extractors.material_delta import extract_material_delta


def test_quiet_move():
    b = chess.Board()
    md = extract_material_delta(b, chess.Move.from_uci("g1f3"))
    assert md.san == "Nf3" and not md.is_capture and md.captured_value == 0
    assert md.moving_piece == "knight" and md.moving_piece_value == 3


def test_capture_with_retake_count():
    # Walkthrough Rxd4: rook takes knight; d4 defended by Rd2+Qa3? — assert
    # mechanically from the board.
    b = chess.Board("1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1")
    md = extract_material_delta(b, chess.Move.from_uci("d8d4"))
    assert md.san == "Rxd4" and md.is_capture
    assert md.captured_piece == "knight" and md.captured_value == 3
    assert md.moving_piece == "rook" and md.moving_piece_value == 5
    assert md.enemy_defenders_of_target >= 1  # Rd2 defends d4


def test_en_passant_counts_pawn():
    b = chess.Board("rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3")
    md = extract_material_delta(b, chess.Move.from_uci("e5f6"))
    assert md.is_capture and md.captured_piece == "pawn" and md.captured_value == 1


def test_promotion_flag():
    b = chess.Board("8/P7/8/3k4/8/8/8/7K w - - 0 1")
    md = extract_material_delta(b, chess.Move.from_uci("a7a8q"))
    assert md.is_promotion and md.san.startswith("a8=Q")
