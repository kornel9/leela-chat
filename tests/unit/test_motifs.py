"""Unit tests for the 7l.1 motifs extractor (canonical geometry)."""
from __future__ import annotations

import chess

from leela_chat.extractors.motifs import extract_motifs


def test_royal_knight_fork():
    # White knight c7 forks Ke8 and Ra8.
    b = chess.Board("r3k3/2N5/8/8/8/8/8/4K3 b - - 0 1")
    m = extract_motifs(b)
    fk = [f for f in m.forks if f.square == "c7" and f.color == "white"]
    assert fk and "king@e8" in fk[0].targets and "rook@a8" in fk[0].targets


def test_skewer_shape():
    # White rook a1; black queen a5 in front of black rook a8: skewer.
    b = chess.Board("r3k3/8/8/q7/8/8/8/R3K3 w - - 0 1")
    m = extract_motifs(b)
    sk = [lm for lm in m.line_motifs
          if lm.attacker_square == "a1" and lm.front_square == "a5"]
    assert sk and sk[0].front_more_valuable is True
    assert sk[0].back_square == "a8"


def test_relative_pin_shape():
    # White bishop b5; black knight c6 in front of black queen d7... ray
    # b5-c6-d7: front knight (3) < back queen (9) → pin-shaped.
    b = chess.Board("4k3/3q4/2n5/1B6/8/8/8/4K3 w - - 0 1")
    m = extract_motifs(b)
    pin = [lm for lm in m.line_motifs
           if lm.attacker_square == "b5" and lm.front_square == "c6"]
    assert pin and pin[0].front_more_valuable is False
    assert pin[0].back_piece == "queen"


def test_discovered_check_available():
    # White Ke1, Re2... discovered check: white bishop e4 moving exposes
    # Re1->e8 check? Construct: Re1 white, Be4 white, black Ke8. Bishop
    # moves off the e-file give discovered check.
    b = chess.Board("4k3/8/8/8/4B3/8/8/4RK2 w - - 0 1")
    m = extract_motifs(b)
    assert any(san.startswith("B") for san in m.discovered_checks_available)


def test_no_motifs_clean_position():
    m = extract_motifs(chess.Board())
    assert m.forks == [] and m.discovered_checks_available == []
