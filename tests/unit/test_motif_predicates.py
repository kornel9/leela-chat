"""Unit tests for the Atlas Wave-1 motif predicates (fork / pin / skewer /
discovered), each in a STATIC and a THREATENED (~1-ply) form.

Every FEN below was hand-verified with python-chess (``board.status()`` legal,
``board.attacks`` / ``board.is_pinned`` / ``board.push`` traced) before
committing — see the predicate-builder run. The THREATENED predicates are the
soundness-critical detectors (a false fire fakes a deep moat), so their tests
pin BOTH the positive creating-move case and the pre-existing-motif exclusion
(a static motif that already exists must NOT register as a *created* threat).

Edge strata covered across the file: black-to-move (side-relativity),
castling-rights (startpos), en-passant (handled by the audit FEN sets in
test_audit.py). All positions assert ``status() == STATUS_VALID``.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.discovered import (
    detect_discovered,
    detect_discovered_threatened,
)
from leela_chat.labeling.fork import detect_fork, detect_fork_threatened
from leela_chat.labeling.pin import detect_pin, detect_pin_threatened
from leela_chat.labeling.skewer import detect_skewer, detect_skewer_threatened


def _valid(fen: str) -> chess.Board:
    b = chess.Board(fen)
    assert b.status() == chess.STATUS_VALID, fen
    return b


# === fork (static) ==========================================================
FORK_TWO_ROOKS = "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1"            # Ne6 forks Rc7 + Rg7
FORK_BLACK = "K6k/8/8/8/8/4n3/2R3R1/8 b - - 0 1"               # black Ne3 forks Rc2 + Rg2
FORK_DEFENDED = "8/2r3r1/4N3/8/8/2b5/8/k6K w - - 0 1"          # both rooks defended; geometry still fires
FORK_PAWN_BUT_DEFENDED = "7k/2r2pr1/4N3/3P4/8/8/8/6K1 w - - 0 1"  # f7 hits Ne6 but d5 defends → fires
FORK_FREE_GIFT = "7k/2r2pr1/4N3/8/8/8/8/6K1 w - - 0 1"         # f7 hits undefended Ne6 → gift, no fire


def test_fork_two_rooks_true():
    lab = detect_fork(_valid(FORK_TWO_ROOKS))
    assert lab.present is True and lab.square == chess.E6
    assert lab.detail["n_targets"] == 2


def test_fork_side_relative_black():
    lab = detect_fork(_valid(FORK_BLACK))
    assert lab.present is True and lab.square == chess.E3


def test_fork_defended_geometry_still_fires():
    # STATIC label is geometry, not "wins material" — a fork of defended pieces fires.
    assert detect_fork(_valid(FORK_DEFENDED)).present is True


def test_fork_pawn_attacked_but_defended_fires():
    # The forker is en-prise to a pawn BUT defended → not a free gift → fires.
    assert detect_fork(_valid(FORK_PAWN_BUT_DEFENDED)).present is True


def test_fork_free_gift_undefended_is_false():
    # The forker is pawn-takeable AND undefended → trivial give-away → no fork.
    assert detect_fork(_valid(FORK_FREE_GIFT)).present is False


def test_fork_startpos_false():
    assert detect_fork(chess.Board()).present is False


# === fork_threatened (~1-ply, SOUNDNESS-CRITICAL) ===========================
FORK_THR_ROYAL = "8/2k3q1/8/8/5N2/8/8/7K w - - 0 1"            # Nf4-e6 forks Kc7 + Qg7
FORK_THR_TWO_ROOKS = "8/2r3r1/8/8/3N4/8/8/k6K w - - 0 1"       # Nd4-e6 forks Rc7 + Rg7
FORK_THR_PREEXISTING = "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1"     # fork ALREADY static → not "created"


def test_fork_threatened_royal_true():
    lab = detect_fork_threatened(_valid(FORK_THR_ROYAL))
    assert lab.present is True and lab.square == chess.E6
    assert lab.detail["creating_move"] == "f4e6"


def test_fork_threatened_two_rooks_true():
    lab = detect_fork_threatened(_valid(FORK_THR_TWO_ROOKS))
    assert lab.present is True and lab.square == chess.E6


def test_fork_threatened_preexisting_static_is_false():
    # A static fork already exists → the THREATENED (created) form must NOT fire;
    # this is the guard against double-counting an already-present motif.
    lab = detect_fork_threatened(_valid(FORK_THR_PREEXISTING))
    assert lab.present is False
    assert lab.detail["static_fork_already_present"] is True


def test_fork_threatened_startpos_false():
    assert detect_fork_threatened(chess.Board()).present is False


# === pin (static, absolute pins only) =======================================
PIN_ROOK = "4k3/8/8/8/4n3/8/8/4R1K1 w - - 0 1"                 # Re1 pins Ne4 to Ke8
PIN_BISHOP = "4k3/8/2n5/1B6/8/8/8/6K1 w - - 0 1"               # Bb5 pins Nc6 to Ke8
PIN_BLACK = "4r1k1/8/8/8/4N3/8/8/4K3 b - - 0 1"                # black Re8 pins Ne4 to Ke1


def test_pin_rook_true():
    lab = detect_pin(_valid(PIN_ROOK))
    assert lab.present is True and lab.square == chess.E4


def test_pin_bishop_true():
    lab = detect_pin(_valid(PIN_BISHOP))
    assert lab.present is True and lab.square == chess.C6


def test_pin_side_relative_black():
    lab = detect_pin(_valid(PIN_BLACK))
    assert lab.present is True and lab.square == chess.E4


def test_pin_startpos_false():
    assert detect_pin(chess.Board()).present is False


# === pin_threatened (~1-ply, SOUNDNESS-CRITICAL) ============================
PIN_THR_CREATES = "4k3/8/8/8/4n3/8/8/R5K1 w - - 0 1"           # Ra1-e1 creates the pin
PIN_THR_PREEXISTING = "4k3/8/8/8/4n3/8/8/4R1K1 w - - 0 1"      # pin already static → not "created"


def test_pin_threatened_creates_true():
    lab = detect_pin_threatened(_valid(PIN_THR_CREATES))
    assert lab.present is True and lab.square == chess.E4
    assert lab.detail["creating_move"] == "a1e1"


def test_pin_threatened_preexisting_is_false():
    lab = detect_pin_threatened(_valid(PIN_THR_PREEXISTING))
    assert lab.present is False
    assert lab.detail["absolute_pin_already_present"] is True


def test_pin_threatened_startpos_false():
    assert detect_pin_threatened(chess.Board()).present is False


# === skewer (static) ========================================================
# more-valuable piece in FRONT, less-valuable directly BEHIND on the ray.
SKEWER_ROOK = "k7/8/n7/r7/8/8/8/R5K1 w - - 0 1"                # Ra1: R(a5) front > N(a6) behind
SKEWER_BISHOP = "7k/8/8/8/3r4/2q5/1B6/6K1 w - - 0 1"          # Bb2: Q(c3) front > R(d4) behind
SKEWER_BLACK = "6k1/1b6/2Q5/3R4/8/8/8/K7 b - - 0 1"           # black Bb7: Q(c6) front > R(d5) behind
SKEWER_NEG_PIN_GEOM = "k7/8/r7/n7/8/8/8/R5K1 w - - 0 1"       # N(a5) front < R(a6) behind → PIN geom, not skewer
SKEWER_NEG_EQUAL = "7k/8/8/8/3n4/2b5/1B6/6K1 w - - 0 1"       # B(c3) front == N(d4) behind → neither


def test_skewer_rook_true():
    lab = detect_skewer(_valid(SKEWER_ROOK))
    assert lab.present is True and lab.square == chess.A5


def test_skewer_bishop_true():
    lab = detect_skewer(_valid(SKEWER_BISHOP))
    assert lab.present is True and lab.square == chess.C3


def test_skewer_side_relative_black():
    lab = detect_skewer(_valid(SKEWER_BLACK))
    assert lab.present is True and lab.square == chess.C6


def test_skewer_pin_geometry_is_false():
    # Less-valuable in front = PIN geometry, the mirror image → NOT a skewer.
    assert detect_skewer(_valid(SKEWER_NEG_PIN_GEOM)).present is False


def test_skewer_equal_value_is_false():
    # bishop == knight (value 3): strict front>back fails → neither pin nor skewer.
    assert detect_skewer(_valid(SKEWER_NEG_EQUAL)).present is False


def test_skewer_startpos_false():
    assert detect_skewer(chess.Board()).present is False


# === skewer_threatened (~1-ply, SOUNDNESS-CRITICAL) =========================
# Rb1-a1 lands a king-front skewer: Ka5 (front) shielding Ra6 (behind).
SKEWER_THR_CREATES = "8/8/r7/k7/8/8/8/1R5K w - - 0 1"


def test_skewer_threatened_creates_true():
    lab = detect_skewer_threatened(_valid(SKEWER_THR_CREATES))
    assert lab.present is True and lab.square == chess.A5
    assert lab.detail["creating_move"] == "b1a1"


def test_skewer_threatened_startpos_false():
    assert detect_skewer_threatened(chess.Board()).present is False


# === discovered (static residue form) =======================================
DISC_OPEN_LINE = "4r2k/8/8/8/8/8/8/4R1K1 w - - 0 1"           # Re1 attacks Re8 on the open e-file
DISC_BLACK = "b6k/8/8/8/8/8/8/6KR b - - 0 1"                  # black Ba8 attacks Rh1 (long diag)
DISC_NEG = "7k/8/8/8/8/8/8/4R1K1 w - - 0 1"                   # rook hits nothing of value


def test_discovered_static_open_line_true():
    lab = detect_discovered(_valid(DISC_OPEN_LINE))
    assert lab.present is True and lab.square == chess.E8


def test_discovered_static_side_relative_black():
    lab = detect_discovered(_valid(DISC_BLACK))
    assert lab.present is True and lab.square == chess.H1


def test_discovered_static_nothing_false():
    assert detect_discovered(_valid(DISC_NEG)).present is False


# === discovered_threatened (PRIMARY, ~1-ply, SOUNDNESS-CRITICAL) ============
DISC_THR_UNCOVER = "7k/6r1/8/8/3N4/8/1B6/K7 w - - 0 1"        # Nd4 moves → uncovers Bb2 onto Rg7
DISC_THR_CHECK = "8/6k1/8/8/8/2N5/1B6/6K1 w - - 0 1"          # Nc3 moves → discovered CHECK by Bb2
DISC_THR_NO_SLIDER = "7k/6r1/8/8/3N4/8/8/K7 w - - 0 1"        # no slider behind the knight → no discovery


def test_discovered_threatened_uncover_true():
    lab = detect_discovered_threatened(_valid(DISC_THR_UNCOVER))
    assert lab.present is True and lab.square == chess.G7
    assert lab.detail["creating_move"] == "d4e6"


def test_discovered_threatened_discovered_check_true():
    # The uncovered attack hits the enemy KING (discovered check) → fires; target = king.
    lab = detect_discovered_threatened(_valid(DISC_THR_CHECK))
    assert lab.present is True and lab.square == chess.G7  # the king square


def test_discovered_threatened_no_slider_false():
    assert detect_discovered_threatened(_valid(DISC_THR_NO_SLIDER)).present is False


def test_discovered_threatened_startpos_false():
    assert detect_discovered_threatened(chess.Board()).present is False
