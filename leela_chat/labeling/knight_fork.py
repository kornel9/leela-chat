"""[P] T1 — `knight_fork`: a side-to-move knight forks heavy enemy material.

Definition (side-to-move-relative, STATIC form — the registered predicate):
the side to move has a knight that, AS-IS on the board, attacks >= 2 enemy
pieces each worth >= a rook (the king is EXCLUDED from this count — see below).
This is the unambiguous "knight forks two rooks / queen + rook" case. ``square``
is the forking knight; ``squares`` carries every forking knight.

Why the king is excluded from the static count: a static position in which the
side-to-move knight attacks the enemy KING is illegal (the not-to-move side
would be in check — python-chess rejects it as ``STATUS_OPPOSITE_CHECK``). So a
royal fork (king + a piece) is only realisable as a MOVE, never as a static
board. The king + piece case therefore lives in the independent move-based
oracle (``knight_fork_move_oracle`` below), which is also the audit's
different-code-path reference for the static present value.

The STATIC predicate deliberately labels the GEOMETRY of a fork (knight attacks
two heavies), NOT whether the fork wins material — a knight forking two defended
rooks still fires. That static-vs-tactical gap is intentional and documented in
the tests (a probe trained on this learns "is there fork geometry", which is the
clean, deterministic signal; "does the fork win" is a Phase-6 causal question).
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "knight_fork"
tier = "T1"
label_source = "P"

# Static "heavy" target = a non-king enemy piece worth >= a rook.
_HEAVY = (chess.ROOK, chess.QUEEN)
# Move-based "king + piece" fork: the second target is any enemy piece worth
# >= a knight (knight, bishop, rook, queen).
_KNIGHT_PLUS = (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)


def _heavy_targets(board: chess.Board, knight_sq: int, enemy: chess.Color) -> list[int]:
    """Enemy pieces worth >= a rook (king EXCLUDED) attacked by the knight on
    ``knight_sq``. Uses ``board.attacks`` (the static attack set)."""
    out: list[int] = []
    for t in board.attacks(knight_sq):
        pc = board.piece_at(t)
        if pc is not None and pc.color == enemy and pc.piece_type in _HEAVY:
            out.append(t)
    return out


def _forking_knight_squares(board: chess.Board, color: chess.Color) -> list[int]:
    """Side-to-move knights that statically attack >= 2 heavy enemy pieces."""
    enemy = not color
    return [
        nsq
        for nsq in board.pieces(chess.KNIGHT, color)
        if len(_heavy_targets(board, nsq, enemy)) >= 2
    ]


def detect_knight_fork(board: chess.Board, /, **_ctx: object) -> Label:
    """STATIC: a side-to-move knight attacks >= 2 enemy pieces each >= a rook."""
    color = board.turn
    forkers = _forking_knight_squares(board, color)
    primary = (
        max(forkers, key=lambda s: relative_rank(color, s)) if forkers else None
    )
    n_targets = (
        len(_heavy_targets(board, primary, not color)) if primary is not None else 0
    )
    return Label(
        concept=concept,
        present=bool(forkers),
        square=primary,
        squares=tuple(forkers),
        label_source="P",
        detail={"n_forking_knights": len(forkers), "n_targets": n_targets},
    )


def knight_fork_static_oracle(board: chess.Board) -> bool:
    """INDEPENDENT static oracle (the audit's different-code-path reference).

    Re-derives the registered predicate's present value WITHOUT calling
    ``board.attacks`` from the knight: instead it iterates the enemy heavy
    pieces and asks ``board.attackers(color, sq)`` (the inverse-direction
    query), tallying how many heavies each STM knight square attacks. A static
    knight fork exists iff some knight square attacks >= 2 heavies. Same concept
    as ``detect_knight_fork``, opposite-direction attack query — so agreement is
    a meaningful cross-check, not a tautology.
    """
    color = board.turn
    enemy = not color
    knight_hits: dict[int, int] = {}
    for piece_type in _HEAVY:
        for psq in board.pieces(piece_type, enemy):
            for a in board.attackers(color, psq):
                if board.piece_type_at(a) == chess.KNIGHT:
                    knight_hits[a] = knight_hits.get(a, 0) + 1
    return any(count >= 2 for count in knight_hits.values())


def knight_fork_move_oracle(board: chess.Board) -> bool:
    """Broader MOVE-based check (the brief's "a legal knight move that lands
    attacking >= 2 such"). Returns True iff the static fork already exists OR a
    legal side-to-move knight move LANDS a fork (>= 2 heavies, OR the enemy king
    + a piece worth >= a knight — the royal fork that cannot exist statically).

    NOT the audit oracle: it intentionally covers a SUPERSET of the static
    predicate (it fires on createable forks too), so it diverges from the static
    label on move-only-fork positions by design. Exposed for callers that want
    the tactical "a fork is available" signal; the audit uses
    ``knight_fork_static_oracle`` instead.
    """
    color = board.turn
    enemy = not color

    if knight_fork_static_oracle(board):
        return True

    # Move branch: any legal knight move that lands a fork.
    for mv in board.legal_moves:
        if board.piece_type_at(mv.from_square) != chess.KNIGHT:
            continue
        board.push(mv)
        landed = mv.to_square
        heavy = 0
        king_hit = False
        knight_plus = 0
        for t in board.attacks(landed):
            pc = board.piece_at(t)
            if pc is None or pc.color != enemy:
                continue
            if pc.piece_type == chess.KING:
                king_hit = True
            elif pc.piece_type in _HEAVY:
                heavy += 1
                knight_plus += 1
            elif pc.piece_type in _KNIGHT_PLUS:
                knight_plus += 1
        board.pop()
        if heavy >= 2:
            return True
        if king_hit and knight_plus >= 1:
            return True
    return False
