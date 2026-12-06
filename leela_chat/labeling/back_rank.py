"""[P] T1 — `back_rank`: a delivered back-rank mate (ground_truth §2 OPTION A).

Definition (side-to-move-relative; the side to move is the MATED side):
``board.is_checkmate()`` AND the mated king sits on its OWN back rank
(``relative_rank(loser, king_sq) == 0``) AND the single checking piece is a
rook or queen attacking ALONG that back rank (same rank as the king) AND the
king's forward-escape squares are all blocked by its OWN pieces (the classic
"trapped behind its own pawns" signature).

``square`` is the mated king's square. ``present`` is the full conjunction.

This is the cleanest, fully deterministic back-rank label (it matches the
Lichess ``backRankMate`` theme). It deliberately fires only on DELIVERED mate,
not on "vulnerable geometry" (a separate, fuzzier concept the recon flagged for
a KF threshold decision — out of scope here).

Hard negatives the conjunction must reject (all are checkmates):
- a smothered mate on the back rank (checker is a KNIGHT, not a rook/queen);
- a queen mate from an adjacent rank (checker not ALONG the king's back rank).
And non-mate negatives: a luft escape (king has an empty forward square), and a
back-rank rook not yet delivering check.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "back_rank"
tier = "T1"
label_source = "P"

_BACK_RANK_CHECKERS = (chess.ROOK, chess.QUEEN)


def _front_squares(king_sq: int, loser: chess.Color) -> list[int]:
    """The (up to three) squares one rank in front of the king (toward the
    board, away from the back rank)."""
    fwd = 1 if loser == chess.WHITE else -1
    kf, kr = chess.square_file(king_sq), chess.square_rank(king_sq)
    out: list[int] = []
    nr = kr + fwd
    if 0 <= nr <= 7:
        for df in (-1, 0, 1):
            nf = kf + df
            if 0 <= nf <= 7:
                out.append(chess.square(nf, nr))
    return out


def _is_back_rank_mate(board: chess.Board) -> tuple[bool, int | None]:
    """Core conjunction. Returns ``(present, king_square)``."""
    if not board.is_checkmate():
        return False, None
    loser = board.turn  # side to move is mated
    king_sq = board.king(loser)
    if king_sq is None or relative_rank(loser, king_sq) != 0:
        return False, None

    checkers = list(board.checkers())
    if len(checkers) != 1:
        return False, None
    checker_sq = checkers[0]
    checker = board.piece_at(checker_sq)
    if checker is None or checker.piece_type not in _BACK_RANK_CHECKERS:
        return False, None
    # Checker must attack ALONG the back rank == be on the king's rank.
    if chess.square_rank(checker_sq) != chess.square_rank(king_sq):
        return False, None

    front = _front_squares(king_sq, loser)
    if not front:
        return False, None
    # Every forward-escape square blocked by the king's OWN pieces.
    for sq in front:
        pc = board.piece_at(sq)
        if pc is None or pc.color != loser:
            return False, None
    return True, king_sq


def detect_back_rank(board: chess.Board, /, **_ctx: object) -> Label:
    """Delivered back-rank mate (OPTION A)."""
    present, king_sq = _is_back_rank_mate(board)
    return Label(
        concept=concept,
        present=present,
        square=king_sq if present else None,
        squares=(king_sq,) if present else (),
        label_source="P",
        detail={"is_mate": board.is_checkmate()},
    )


def back_rank_oracle(board: chess.Board) -> bool:
    """INDEPENDENT oracle (different code path from the predicate).

    Re-derives the label as: ``is_checkmate()`` AND every king MOVE-escape
    square is occupied by a FRIENDLY piece AND the king is on its own back rank
    AND a rook/queen on the king's rank gives the check. Where the predicate
    computes the three forward squares geometrically, this oracle scans ALL
    eight king-adjacent squares and requires the off-back-rank ones to be
    friendly-occupied (king-escape blocked), independently confirming the
    "trapped by own pieces" clause. Same concept, structurally different scan.
    """
    if not board.is_checkmate():
        return False
    loser = board.turn
    king_sq = board.king(loser)
    if king_sq is None or relative_rank(loser, king_sq) != 0:
        return False

    # A single rook/queen on the king's rank delivers the check.
    checkers = list(board.checkers())
    if len(checkers) != 1:
        return False
    csq = checkers[0]
    cpc = board.piece_at(csq)
    if (
        cpc is None
        or cpc.piece_type not in _BACK_RANK_CHECKERS
        or chess.square_rank(csq) != chess.square_rank(king_sq)
    ):
        return False

    # Scan all king-adjacent squares; the forward (off-back-rank) ones must be
    # occupied by friendly pieces (the king cannot step forward to escape).
    fwd = 1 if loser == chess.WHITE else -1
    kf, kr = chess.square_file(king_sq), chess.square_rank(king_sq)
    forward_seen = False
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if df == 0 and dr == 0:
                continue
            nf, nr = kf + df, kr + dr
            if not (0 <= nf <= 7 and 0 <= nr <= 7):
                continue
            if dr != fwd:
                continue  # only the forward rank matters for back-rank blocking
            forward_seen = True
            pc = board.piece_at(chess.square(nf, nr))
            if pc is None or pc.color != loser:
                return False
    return forward_seen
