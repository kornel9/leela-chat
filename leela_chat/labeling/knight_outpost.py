"""[P] T1 — `knight_outpost`: side-to-move knight on a protected, unchallengeable
advanced square.

⚠️ THIS FILE CONTAINS A DELIBERATELY-WRONG VARIANT (the calibration-thread
audit positive control — ADR-0027 / plan calibration set). DO NOT "fix"
``detect_knight_outpost_WRONG`` — it is wrong ON PURPOSE so the label-audit
harness can prove (deterministically, not via AUC) that it catches a bad
predicate before the dataset is trusted (risk #1). The registry maps the
``knight_outpost`` concept to the CORRECT function; the WRONG one is only ever
fed to the audit test.

Correct definition (side-to-move-relative): the side to move has a knight on a
square that is (a) advanced (own-rank >= 4), (b) defended by a friendly pawn,
and (c) cannot be attacked by any enemy pawn now or after enemy pawn advances
(no enemy pawn on an adjacent file that could push to the attacking diagonal).

The planted bug: ``detect_knight_outpost_WRONG`` OMITS clause (c) — it flags any
pawn-supported advanced knight as an outpost, mislabelling knights that an enemy
pawn can still challenge.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "knight_outpost"
tier = "T1"
label_source = "P"


def _pawn_defends(board: chess.Board, color: chess.Color, square: int) -> bool:
    """Is ``square`` defended by a friendly (``color``) pawn?"""
    return any(
        board.piece_type_at(a) == chess.PAWN
        for a in board.attackers(color, square)
    )


def _no_enemy_pawn_can_attack(board: chess.Board, color: chess.Color, square: int) -> bool:
    """Clause (c): no enemy pawn on an adjacent file can ever attack ``square``.

    For a white knight (color=WHITE), an enemy (black) pawn attacks the square
    from one rank ABOVE it on an adjacent file, so any black pawn on an adjacent
    file at rank >= r+1 can advance to challenge. Mirror for black. (Static
    file/rank rule; the audit's oracle re-derives this by move simulation —
    independent code path.)
    """
    f, r = chess.square_file(square), chess.square_rank(square)
    enemy = not color
    for df in (-1, 1):
        af = f + df
        if not 0 <= af <= 7:
            continue
        for ep in board.pieces(chess.PAWN, enemy):
            if chess.square_file(ep) != af:
                continue
            er = chess.square_rank(ep)
            # White knight: black pawn challenges from above (er >= r+1).
            # Black knight: white pawn challenges from below (er <= r-1).
            if color == chess.WHITE and er >= r + 1:
                return False
            if color == chess.BLACK and er <= r - 1:
                return False
    return True


def _advanced_supported_knight_squares(board: chess.Board, color: chess.Color) -> list[int]:
    """Side-to-move knights that are advanced (own-rank >= 4) AND pawn-defended."""
    out: list[int] = []
    for sq in board.pieces(chess.KNIGHT, color):
        if relative_rank(color, sq) >= 4 and _pawn_defends(board, color, sq):
            out.append(sq)
    return out


def detect_knight_outpost(board: chess.Board, /, **_ctx: object) -> Label:
    """CORRECT: advanced + pawn-defended + unchallengeable by enemy pawns."""
    color = board.turn
    outposts = [
        sq for sq in _advanced_supported_knight_squares(board, color)
        if _no_enemy_pawn_can_attack(board, color, sq)
    ]
    primary = max(outposts, key=lambda s: relative_rank(color, s)) if outposts else None
    return Label(
        concept=concept,
        present=bool(outposts),
        square=primary,
        squares=tuple(outposts),
        label_source="P",
        detail={"n_outposts": len(outposts)},
    )


def detect_knight_outpost_WRONG(board: chess.Board, /, **_ctx: object) -> Label:
    """PLANTED-WRONG (audit positive control): omits the enemy-pawn-safety
    clause (c). Flags pawn-supported advanced knights even when an enemy pawn
    can still challenge the square. DO NOT FIX — see module docstring."""
    color = board.turn
    candidates = _advanced_supported_knight_squares(board, color)
    primary = max(candidates, key=lambda s: relative_rank(color, s)) if candidates else None
    return Label(
        concept=concept,
        present=bool(candidates),
        square=primary,
        squares=tuple(candidates),
        label_source="P",
        detail={"n_outposts": len(candidates), "PLANTED_WRONG": True},
    )
