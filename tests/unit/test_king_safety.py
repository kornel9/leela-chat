"""Unit tests for the 7k.2 king-safety extractor (pure board facts)."""
from __future__ import annotations

import chess

from leela_chat.extractors.king_safety import extract_king_safety


def test_starting_position():
    ks = extract_king_safety(chess.Board())
    assert ks.white.king_square == "e1" and ks.black.king_square == "e8"
    # d2/e2/f2 pawns = 3 shield pawns (rank+1 only at start).
    assert ks.white.shield_pawns == 3 and ks.black.shield_pawns == 3
    assert ks.white.ring2_attackers == 0
    assert ks.white.open_files_adjacent == []
    assert ks.white.enemy_queen_on_board is True


def test_castled_king_with_fianchetto_shield():
    # White: Kg1, pawns f2 g3 h2 → shield counts f2(+1), g3(+1... g-file
    # rank+2? kr=0, dr=1 → rank1: f2,h2; dr=2 → rank2: g3) = 3.
    b = chess.Board("6k1/5ppp/8/8/8/6P1/5P1P/6K1 w - - 0 1")
    ks = extract_king_safety(b)
    assert ks.white.shield_pawns == 3
    assert ks.white.enemy_queen_on_board is False


def test_wrecked_shield_open_file_and_attackers():
    # Black king g8 with NO pawns anywhere near; white queen h6 + rook g1.
    b = chess.Board("6k1/8/7Q/8/8/8/8/4K1R1 b - - 0 1")
    ks = extract_king_safety(b)
    assert ks.black.shield_pawns == 0
    assert ks.black.ring2_attackers >= 2  # queen + rook both hit the ring
    assert "g" in ks.black.open_files_adjacent
    assert ks.black.enemy_queen_on_board is True


def test_semi_open_vs_open_files():
    # Black king g8; black pawn f7 present, white pawn g2 (g-file = semi-open
    # for BLACK? semi-open = no FRIENDLY pawns but enemy pawns present →
    # g-file has white pawn only → semi-open for black; h-file empty → open).
    b = chess.Board("6k1/5p2/8/8/8/8/6P1/4K3 b - - 0 1")
    ks = extract_king_safety(b)
    assert "g" in ks.black.semi_open_files_adjacent
    assert "h" in ks.black.open_files_adjacent
    assert "f" not in ks.black.open_files_adjacent
