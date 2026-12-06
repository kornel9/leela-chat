"""Label-audit harness tests — the calibration-thread integration gate.

The canonical proof (plan / ADR-0027): the deliberately-WRONG knight-outpost
predicate is caught DETERMINISTICALLY by cross-checking against an independent
reference oracle — NOT by AUC. The oracle below re-derives outpost-ness by
SIMULATING enemy pawn advances (a different code path from the production
static file/rank rule), so agreement is meaningful.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.audit import (
    audit_against_oracle,
    build_review_sample,
    classify_stratum,
    stratified_sample,
)
from leela_chat.labeling.knight_outpost import (
    detect_knight_outpost,
    detect_knight_outpost_WRONG,
)

# Same edge set as test_labeling_predicates (hand-verified).
TRUE_OUTPOST = "4k3/8/8/4N3/3P4/8/8/4K3 w - - 0 1"
CHALLENGEABLE = "4k3/5p2/8/4N3/3P4/8/8/4K3 w - - 0 1"
NOT_ADVANCED = "4k3/8/8/8/8/4N3/3P4/4K3 w - - 0 1"
NOT_DEFENDED = "4k3/8/8/4N3/8/8/8/4K3 w - - 0 1"
BLACK_OUTPOST = "4k3/8/8/3p4/4n3/8/8/4K3 b - - 0 1"
EDGE_FENS = [TRUE_OUTPOST, CHALLENGEABLE, NOT_ADVANCED, NOT_DEFENDED, BLACK_OUTPOST]


def _knight_outpost_oracle(board: chess.Board) -> bool:
    """INDEPENDENT reference: outpost-ness via enemy-pawn-advance simulation.

    Different code path from the production predicate (which uses a static
    'adjacent file, rank ahead' comparison). A side-to-move knight is on an
    outpost iff it is advanced (own-rank >= 4), pawn-defended, and NO enemy
    pawn — walking straight forward from its current square — ever attacks it.
    """
    color = board.turn
    enemy = not color
    fwd = 1 if color == chess.WHITE else -1          # friendly pawns sit one rank behind
    efwd = -1 if color == chess.WHITE else 1         # enemy pawns advance this way
    for ksq in board.pieces(chess.KNIGHT, color):
        f, r = chess.square_file(ksq), chess.square_rank(ksq)
        rel = r if color == chess.WHITE else 7 - r
        if rel < 4:
            continue
        def_rank = r - fwd
        defended = any(
            0 <= f + d <= 7 and 0 <= def_rank <= 7
            and (pc := board.piece_at(chess.square(f + d, def_rank))) is not None
            and pc.piece_type == chess.PAWN and pc.color == color
            for d in (-1, 1)
        )
        if not defended:
            continue
        challengeable = False
        for ep in board.pieces(chess.PAWN, enemy):
            pf, pr = chess.square_file(ep), chess.square_rank(ep)
            k = pr
            while 0 <= k <= 7:
                ar = k + efwd
                if 0 <= ar <= 7 and ar == r and (pf - 1 == f or pf + 1 == f):
                    challengeable = True
                    break
                k += efwd
        if not challengeable:
            return True
    return False


def test_oracle_matches_correct_predicate_on_edge_set():
    """Sanity: the independent oracle agrees with the CORRECT predicate
    (so any later disagreement is a real predicate bug, not oracle drift)."""
    for fen in EDGE_FENS:
        assert _knight_outpost_oracle(chess.Board(fen)) == \
            detect_knight_outpost(chess.Board(fen)).present, fen


def test_correct_predicate_passes_audit():
    report = audit_against_oracle(
        detect_knight_outpost, _knight_outpost_oracle, EDGE_FENS,
        concept="knight_outpost",
    )
    assert report.verdict == "clean"
    assert report.failures == []
    assert report.agreement_rate == 1.0


def test_planted_wrong_predicate_caught_by_audit_not_auc():
    """THE PROOF: the deliberately-wrong predicate is routed to FIX by the
    oracle cross-check (a consistent-but-wrong label would sail through AUC)."""
    report = audit_against_oracle(
        detect_knight_outpost_WRONG, _knight_outpost_oracle, EDGE_FENS,
        concept="knight_outpost",
    )
    assert report.verdict == "needs_fix"
    assert len(report.failures) == 1
    f = report.failures[0]
    assert f.fen == CHALLENGEABLE
    assert f.lf_present is True and f.oracle_present is False
    assert f.routing == "FIX"  # never "drop"


# === stratifier ============================================================

def test_classify_stratum():
    assert classify_stratum(chess.Board()) == "castling"  # startpos has castling rights
    assert classify_stratum(chess.Board(TRUE_OUTPOST)) == "baseline"
    assert classify_stratum(chess.Board(BLACK_OUTPOST)) == "black_to_move"
    ep = chess.Board("rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3")
    assert classify_stratum(ep) == "en_passant"


def test_stratified_sample_draws_per_stratum_and_is_deterministic():
    fens = [TRUE_OUTPOST, CHALLENGEABLE, NOT_DEFENDED,  # baseline
            BLACK_OUTPOST,                               # black_to_move
            chess.Board().fen()]                         # castling
    s1 = stratified_sample(fens, per_stratum=2, seed=0)
    s2 = stratified_sample(fens, per_stratum=2, seed=0)
    assert s1 == s2  # deterministic
    assert chess.Board().fen() in s1 and BLACK_OUTPOST in s1


def test_build_review_sample_shape():
    rows = build_review_sample(detect_knight_outpost, EDGE_FENS, per_stratum=5, seed=0)
    assert rows and all({"fen", "stratum", "present", "square"} <= set(r) for r in rows)


# === Atlas battery predicates: audit gate against INDEPENDENT oracles ======
# Each predicate is cross-checked against a different-code-path oracle on an
# edge-stratified FEN set (mirrors the knight-outpost audit-gate proof above).

from leela_chat.labeling.back_rank import back_rank_oracle, detect_back_rank
from leela_chat.labeling.iqp import detect_iqp, iqp_oracle
from leela_chat.labeling.knight_fork import (
    detect_knight_fork,
    knight_fork_static_oracle,
)

# knight_fork: STATIC concept. The static oracle uses board.attackers (inverse
# query); the move-only-fork FEN is out of the static predicate's scope.
KNIGHT_FORK_FENS = [
    "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1",        # POS two rooks (baseline)
    "8/2q1r3/8/3N4/8/8/8/k6K w - - 0 1",        # POS queen + rook (baseline)
    "K6k/8/8/8/8/4n3/2R3R1/8 b - - 0 1",        # POS black to move
    "8/2r5/4N3/8/6r1/8/8/k6K w - - 0 1",        # NEG one heavy target
    "8/2r3r1/4N3/8/8/2b5/8/k6K w - - 0 1",      # static fork, defended targets
    chess.Board().fen(),                         # NEG startpos (castling stratum)
    "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3",  # en-passant stratum
]

# iqp.
IQP_FENS = [
    "rnbqkbnr/pp3ppp/8/8/3P4/8/PP3PPP/RNBQKBNR w KQkq - 0 1",       # POS white IQP
    "rnbqkbnr/pp3ppp/8/3p4/8/8/PP3PPP/RNBQKBNR b KQkq - 0 1",       # POS black IQP (black to move)
    "rnbqkbnr/pp3ppp/8/8/3P4/2P5/P4PPP/RNBQKBNR w KQkq - 0 1",      # NEG c-neighbor
    "rnbqkbnr/pp3ppp/8/8/3P4/4P3/PP4PP/RNBQKBNR w KQkq - 0 1",      # NEG e-neighbor
    chess.Board().fen(),                                             # NEG startpos
    "4k3/8/8/3P4/3P4/8/PP3PPP/4K3 w - - 0 1",                       # doubled-d, both isolated (baseline)
    "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3",# en-passant stratum
]

# back_rank.
BACK_RANK_FENS = [
    "R5k1/5ppp/8/8/8/8/8/6K1 b - - 1 1",       # POS black mated (black to move)
    "6k1/8/8/8/8/8/5PPP/r5K1 w - - 1 1",       # POS white mated (baseline)
    "R5k1/5pp1/7p/8/8/8/8/6K1 b - - 1 1",      # NEG luft escape
    "6k1/5ppp/8/8/8/8/8/R5K1 b - - 0 1",       # NEG not yet mate
    "6rk/5Npp/8/8/8/8/8/6K1 b - - 0 1",        # NEG smothered mate (knight checker)
    "7k/7Q/6K1/8/8/8/8/8 b - - 0 1",           # NEG queen mate from adjacent rank
    chess.Board().fen(),                        # NEG startpos
]


def test_knight_fork_passes_audit():
    report = audit_against_oracle(
        detect_knight_fork, knight_fork_static_oracle, KNIGHT_FORK_FENS,
        concept="knight_fork",
    )
    assert report.verdict == "clean"
    assert report.failures == []
    assert report.agreement_rate == 1.0


def test_iqp_passes_audit():
    report = audit_against_oracle(
        detect_iqp, iqp_oracle, IQP_FENS, concept="iqp",
    )
    assert report.verdict == "clean"
    assert report.failures == []
    assert report.agreement_rate == 1.0


def test_back_rank_passes_audit():
    report = audit_against_oracle(
        detect_back_rank, back_rank_oracle, BACK_RANK_FENS, concept="back_rank",
    )
    assert report.verdict == "clean"
    assert report.failures == []
    assert report.agreement_rate == 1.0


# === Atlas Wave-1 motif pairs: audit gate against INDEPENDENT oracles =======
# Each static + threatened predicate is cross-checked against a different-code-
# path oracle on an edge-stratified FEN set (en-passant + castling + black-to-
# move + baseline). The THREATENED predicates are the soundness-critical ones;
# their oracle uses the INVERSE attack query (and check-based king detection for
# fork) so agreement is meaningful rather than tautological. All FENs are
# legal (status() == STATUS_VALID), hand-verified in the predicate-builder run.

from leela_chat.labeling.discovered import (
    detect_discovered,
    detect_discovered_threatened,
    discovered_static_oracle,
    discovered_threatened_oracle,
)
from leela_chat.labeling.fork import (
    detect_fork,
    detect_fork_threatened,
    fork_static_oracle,
    fork_threatened_oracle,
)
from leela_chat.labeling.pin import (
    detect_pin,
    detect_pin_threatened,
    pin_oracle,
    pin_threatened_oracle,
)
from leela_chat.labeling.skewer import (
    detect_skewer,
    detect_skewer_threatened,
    skewer_oracle,
    skewer_threatened_oracle,
)

_EP = "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3"
_START = chess.Board().fen()

# --- fork ---
FORK_FENS = [
    "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1",            # POS two rooks (baseline)
    "K6k/8/8/8/8/4n3/2R3R1/8 b - - 0 1",            # POS black to move
    "8/2r3r1/4N3/8/8/2b5/8/k6K w - - 0 1",          # POS defended geometry
    "7k/2r2pr1/4N3/3P4/8/8/8/6K1 w - - 0 1",        # POS pawn-attacked but defended
    "7k/2r2pr1/4N3/8/8/8/8/6K1 w - - 0 1",          # NEG free gift (pawn, undefended)
    _START, _EP,
]
FORK_THR_FENS = [
    "8/2k3q1/8/8/5N2/8/8/7K w - - 0 1",             # POS Nf4-e6 royal fork
    "8/2r3r1/8/8/3N4/8/8/k6K w - - 0 1",            # POS Nd4-e6 two rooks
    "8/2r3r1/4N3/8/8/8/8/k6K w - - 0 1",            # NEG static fork pre-exists
    _START, _EP,
]

# --- pin (absolute) ---
PIN_FENS = [
    "4k3/8/8/8/4n3/8/8/4R1K1 w - - 0 1",            # POS Re1 pins Ne4 (baseline)
    "4k3/8/2n5/1B6/8/8/8/6K1 w - - 0 1",            # POS Bb5 pins Nc6
    "4r1k1/8/8/8/4N3/8/8/4K3 b - - 0 1",            # POS black-to-move pin
    _START, _EP,
]
PIN_THR_FENS = [
    "4k3/8/8/8/4n3/8/8/R5K1 w - - 0 1",             # POS Ra1-e1 creates the pin
    "4k3/8/8/8/4n3/8/8/4R1K1 w - - 0 1",            # NEG pin pre-exists
    _START, _EP,
]

# --- skewer ---
SKEWER_FENS = [
    "k7/8/n7/r7/8/8/8/R5K1 w - - 0 1",              # POS R-front > N-behind (baseline)
    "7k/8/8/8/3r4/2q5/1B6/6K1 w - - 0 1",           # POS Q-front > R-behind
    "6k1/1b6/2Q5/3R4/8/8/8/K7 b - - 0 1",           # POS black skewer
    "k7/8/r7/n7/8/8/8/R5K1 w - - 0 1",              # NEG pin-geometry (less-valuable front)
    "7k/8/8/8/3n4/2b5/1B6/6K1 w - - 0 1",           # NEG equal value (B==N)
    _START, _EP,
]
SKEWER_THR_FENS = [
    "8/8/r7/k7/8/8/8/1R5K w - - 0 1",               # POS Rb1-a1 king-front skewer
    _START, _EP,
]

# --- discovered ---
DISC_FENS = [
    "4r2k/8/8/8/8/8/8/4R1K1 w - - 0 1",             # POS Re1 attacks Re8 open file (baseline)
    "b6k/8/8/8/8/8/8/6KR b - - 0 1",                # POS black Ba8 attacks Rh1
    "7k/8/8/8/8/8/8/4R1K1 w - - 0 1",               # NEG nothing of value attacked
    _START, _EP,
]
DISC_THR_FENS = [
    "7k/6r1/8/8/3N4/8/1B6/K7 w - - 0 1",            # POS Nd4 uncovers Bb2 onto Rg7
    "8/6k1/8/8/8/2N5/1B6/6K1 w - - 0 1",            # POS discovered check
    "7k/6r1/8/8/3N4/8/8/K7 w - - 0 1",              # NEG no slider behind
    _START, _EP,
]


def _assert_clean(lf, oracle, fens, concept):
    # All FENs must be legal positions (predicate-builder guarantee).
    for f in fens:
        assert chess.Board(f).status() == chess.STATUS_VALID, f
    report = audit_against_oracle(lf, oracle, fens, concept=concept)
    assert report.verdict == "clean", report.failures
    assert report.failures == []
    assert report.agreement_rate == 1.0


def test_fork_passes_audit():
    _assert_clean(detect_fork, fork_static_oracle, FORK_FENS, "fork")


def test_fork_threatened_passes_audit():
    _assert_clean(detect_fork_threatened, fork_threatened_oracle, FORK_THR_FENS,
                  "fork_threatened")


def test_pin_passes_audit():
    _assert_clean(detect_pin, pin_oracle, PIN_FENS, "pin")


def test_pin_threatened_passes_audit():
    _assert_clean(detect_pin_threatened, pin_threatened_oracle, PIN_THR_FENS,
                  "pin_threatened")


def test_skewer_passes_audit():
    _assert_clean(detect_skewer, skewer_oracle, SKEWER_FENS, "skewer")


def test_skewer_threatened_passes_audit():
    _assert_clean(detect_skewer_threatened, skewer_threatened_oracle, SKEWER_THR_FENS,
                  "skewer_threatened")


def test_discovered_passes_audit():
    _assert_clean(detect_discovered, discovered_static_oracle, DISC_FENS, "discovered")


def test_discovered_threatened_passes_audit():
    _assert_clean(detect_discovered_threatened, discovered_threatened_oracle,
                  DISC_THR_FENS, "discovered_threatened")
