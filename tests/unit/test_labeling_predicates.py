"""Unit tests for the [P] calibration labeling predicates (Phase 3 Wave-2 spine).

Edge-case FENs with hand-verified expected `present`/`square`, mirroring the
`test_threats.py` pattern. The knight-outpost tests also pin that the
deliberately-WRONG variant diverges from the CORRECT one exactly on the
enemy-pawn-challengeable case (the audit positive control).
"""
from __future__ import annotations

import chess

from leela_chat.labeling.in_check import detect_in_check
from leela_chat.labeling.knight_outpost import (
    detect_knight_outpost,
    detect_knight_outpost_WRONG,
)
from leela_chat.labeling.passed_pawn import detect_passed_pawn


# === in_check (T0 anchor) ===================================================

def test_in_check_true_and_square():
    # Black queen on e-file giving check to the white Ke1.
    b = chess.Board("4k3/8/8/8/8/8/8/4K2q w - - 0 1")
    lab = detect_in_check(b)
    assert lab.present is True
    assert lab.square == chess.E1
    assert lab.detail["checkers"] == 1


def test_in_check_false_startpos():
    lab = detect_in_check(chess.Board())
    assert lab.present is False and lab.square is None


def test_in_check_black_to_move():
    # White rook checks the black Ke8 down the e-file; black to move.
    b = chess.Board("4k3/8/8/8/8/8/8/4R1K1 b - - 0 1")
    lab = detect_in_check(b)
    assert lab.present is True and lab.square == chess.E8


# === knight_outpost (CORRECT) + the planted WRONG ==========================

# Edge set (hand-verified): see test_audit for the audit-gate use.
TRUE_OUTPOST = "4k3/8/8/4N3/3P4/8/8/4K3 w - - 0 1"          # Ne5, d4 defends, no enemy pawns
CHALLENGEABLE = "4k3/5p2/8/4N3/3P4/8/8/4K3 w - - 0 1"       # + black f7 can play f6 → hits e5
NOT_ADVANCED = "4k3/8/8/8/8/4N3/3P4/4K3 w - - 0 1"          # Ne3 (rel-rank 2)
NOT_DEFENDED = "4k3/8/8/4N3/8/8/8/4K3 w - - 0 1"            # Ne5, no pawn support
BLACK_OUTPOST = "4k3/8/8/3p4/4n3/8/8/4K3 b - - 0 1"         # black Ne4, d5 defends, no white pawns


def test_correct_outpost_true():
    lab = detect_knight_outpost(chess.Board(TRUE_OUTPOST))
    assert lab.present is True and lab.square == chess.E5


def test_correct_outpost_challengeable_is_false():
    # Enemy pawn can still attack e5 → NOT an outpost (clause c).
    assert detect_knight_outpost(chess.Board(CHALLENGEABLE)).present is False


def test_correct_outpost_not_advanced_false():
    assert detect_knight_outpost(chess.Board(NOT_ADVANCED)).present is False


def test_correct_outpost_not_defended_false():
    assert detect_knight_outpost(chess.Board(NOT_DEFENDED)).present is False


def test_correct_outpost_side_relative_black():
    lab = detect_knight_outpost(chess.Board(BLACK_OUTPOST))
    assert lab.present is True and lab.square == chess.E4


def test_planted_wrong_diverges_only_on_challengeable():
    """The WRONG variant must agree with CORRECT everywhere EXCEPT the
    challengeable case, where it (wrongly) reports an outpost."""
    for fen in (TRUE_OUTPOST, NOT_ADVANCED, NOT_DEFENDED, BLACK_OUTPOST):
        assert detect_knight_outpost_WRONG(chess.Board(fen)).present == \
            detect_knight_outpost(chess.Board(fen)).present, fen
    # The divergence: WRONG=True, CORRECT=False on the challengeable knight.
    assert detect_knight_outpost_WRONG(chess.Board(CHALLENGEABLE)).present is True
    assert detect_knight_outpost(chess.Board(CHALLENGEABLE)).present is False


# === passed_pawn ============================================================

def test_passed_pawn_present():
    # White e5 pawn, no black pawns on d/e/f ahead → passed.
    b = chess.Board("4k3/8/8/4P3/8/8/8/4K3 w - - 0 1")
    lab = detect_passed_pawn(b)
    assert lab.present is True and lab.square == chess.E5


def test_passed_pawn_blocked_by_adjacent_file_enemy():
    # Black f7 pawn sits ahead on an adjacent file → white e5 not passed.
    b = chess.Board("4k3/5p2/8/4P3/8/8/8/4K3 w - - 0 1")
    assert detect_passed_pawn(b).present is False


def test_passed_pawn_none():
    assert detect_passed_pawn(chess.Board()).present is False


# === Atlas known-concept battery predicates ================================
# All FENs hand-verified with python-chess (board.attacks / board.pieces /
# board.is_checkmate) before committing — see the predicate-builder run.

from leela_chat.labeling.back_rank import detect_back_rank
from leela_chat.labeling.iqp import detect_iqp
from leela_chat.labeling.knight_fork import detect_knight_fork


# --- knight_fork ------------------------------------------------------------
# POSITIVES (static: STM knight attacks >= 2 enemy pieces each >= a rook).
FORK_TWO_ROOKS = "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1"        # Ne6 forks Rc7 + Rg7
FORK_QUEEN_ROOK = "8/2q1r3/8/3N4/8/8/8/k6K w - - 0 1"       # Nd5 forks Qc7 + Re7
FORK_BLACK_TWO_ROOKS = "K6k/8/8/8/8/4n3/2R3R1/8 b - - 0 1"  # black Ne3 forks Rc2 + Rg2
# NEGATIVES.
FORK_ONE_TARGET = "8/2r5/4N3/8/6r1/8/8/k6K w - - 0 1"       # Ne6 hits only Rc7 (Rg4 off the fork)
FORK_DEFENDED_GEOM = "8/2r3r1/4N3/8/8/2b5/8/k6K w - - 0 1"  # both rooks defended (Bc3 guards g7)
# MOVE-only fork (NOT a static fork — used to document the static-vs-move gap).
FORK_MOVE_KING = "8/2k3q1/8/8/5N2/8/8/7K w - - 0 1"         # Nf4-e6 would fork Kc7 + Qg7


def test_knight_fork_two_rooks_true():
    lab = detect_knight_fork(chess.Board(FORK_TWO_ROOKS))
    assert lab.present is True and lab.square == chess.E6
    assert lab.detail["n_targets"] == 2


def test_knight_fork_queen_rook_true():
    lab = detect_knight_fork(chess.Board(FORK_QUEEN_ROOK))
    assert lab.present is True and lab.square == chess.D5


def test_knight_fork_side_relative_black():
    lab = detect_knight_fork(chess.Board(FORK_BLACK_TWO_ROOKS))
    assert lab.present is True and lab.square == chess.E3


def test_knight_fork_one_target_false():
    # Matched material; the knight attacks only ONE heavy piece.
    assert detect_knight_fork(chess.Board(FORK_ONE_TARGET)).present is False


def test_knight_fork_defended_geometry_still_fires():
    # Static label is GEOMETRY, not 'wins material': a fork of two defended
    # rooks still fires. Documents the static-vs-tactical gap on purpose.
    assert detect_knight_fork(chess.Board(FORK_DEFENDED_GEOM)).present is True


def test_knight_fork_move_only_is_not_static():
    # A royal fork that only EXISTS after a move is NOT a static fork; the
    # registered predicate is static-only and must report absent.
    assert detect_knight_fork(chess.Board(FORK_MOVE_KING)).present is False


# --- iqp (isolated queen's pawn) -------------------------------------------
# POSITIVES.
IQP_WHITE = "rnbqkbnr/pp3ppp/8/8/3P4/8/PP3PPP/RNBQKBNR w KQkq - 0 1"   # d4, no white c/e pawn
IQP_BLACK = "rnbqkbnr/pp3ppp/8/3p4/8/8/PP3PPP/RNBQKBNR b KQkq - 0 1"   # d5, no black c/e pawn
IQP_DOUBLED = "4k3/8/8/3P4/3P4/8/PP3PPP/4K3 w - - 0 1"                 # doubled d-pawns, both isolated
# NEGATIVES.
IQP_C_NEIGHBOR = "rnbqkbnr/pp3ppp/8/8/3P4/2P5/P4PPP/RNBQKBNR w KQkq - 0 1"  # d4 + c3 support
IQP_E_NEIGHBOR = "rnbqkbnr/pp3ppp/8/8/3P4/4P3/PP4PP/RNBQKBNR w KQkq - 0 1"  # d4 + e3 support


def test_iqp_white_true():
    lab = detect_iqp(chess.Board(IQP_WHITE))
    assert lab.present is True and lab.square == chess.D4 and lab.detail["n_iqp"] == 1


def test_iqp_side_relative_black():
    lab = detect_iqp(chess.Board(IQP_BLACK))
    assert lab.present is True and lab.square == chess.D5


def test_iqp_doubled_both_isolated():
    lab = detect_iqp(chess.Board(IQP_DOUBLED))
    assert lab.present is True and lab.detail["n_iqp"] == 2
    assert lab.square == chess.D5  # most advanced reported as primary


def test_iqp_c_neighbor_false():
    assert detect_iqp(chess.Board(IQP_C_NEIGHBOR)).present is False


def test_iqp_e_neighbor_false():
    assert detect_iqp(chess.Board(IQP_E_NEIGHBOR)).present is False


def test_iqp_startpos_false():
    # d2 has c2 and e2 neighbours.
    assert detect_iqp(chess.Board()).present is False


# --- back_rank (delivered back-rank mate, OPTION A) -------------------------
# POSITIVES (verified is_checkmate()).
BR_BLACK_MATE = "R5k1/5ppp/8/8/8/8/8/6K1 b - - 1 1"   # Ra8#, Kg8 trapped by f7/g7/h7
BR_WHITE_MATE = "6k1/8/8/8/8/8/5PPP/r5K1 w - - 1 1"   # Ra1#, Kg1 trapped by f2/g2/h2
# NEGATIVES.
BR_LUFT = "R5k1/5pp1/7p/8/8/8/8/6K1 b - - 1 1"        # h6 luft -> Kh7 escape, not mate
BR_NOT_YET = "6k1/5ppp/8/8/8/8/8/R5K1 b - - 0 1"      # rook on a1, no check yet
BR_SMOTHERED = "6rk/5Npp/8/8/8/8/8/6K1 b - - 0 1"     # checkmate, but KNIGHT checker
BR_QUEEN_ADJ = "7k/7Q/6K1/8/8/8/8/8 b - - 0 1"        # checkmate, queen from rank 7 (not the king's rank)


def test_back_rank_black_mate_true():
    lab = detect_back_rank(chess.Board(BR_BLACK_MATE))
    assert lab.present is True and lab.square == chess.G8


def test_back_rank_side_relative_white_mate():
    lab = detect_back_rank(chess.Board(BR_WHITE_MATE))
    assert lab.present is True and lab.square == chess.G1


def test_back_rank_luft_false():
    b = chess.Board(BR_LUFT)
    assert b.is_checkmate() is False
    assert detect_back_rank(b).present is False


def test_back_rank_not_yet_mate_false():
    b = chess.Board(BR_NOT_YET)
    assert b.is_checkmate() is False
    assert detect_back_rank(b).present is False


def test_back_rank_smothered_mate_false():
    # Genuine checkmate, but the checker is a knight (not a rook/queen along the
    # back rank) -> not a back-rank mate. Sharpens against 'any back-rank mate'.
    b = chess.Board(BR_SMOTHERED)
    assert b.is_checkmate() is True
    assert detect_back_rank(b).present is False


def test_back_rank_queen_adjacent_rank_false():
    # Genuine checkmate on the back rank, but the queen checks from rank 7 (not
    # ALONG the king's back rank) -> not a back-rank mate.
    b = chess.Board(BR_QUEEN_ADJ)
    assert b.is_checkmate() is True
    assert detect_back_rank(b).present is False
