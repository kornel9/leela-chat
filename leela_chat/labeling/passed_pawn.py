"""[P] T1 — `passed_pawn`: the side to move has a passed pawn.

A pawn is passed if no enemy pawn can stop it — no enemy pawn on its own file
or either adjacent file, on any rank ahead of it (toward promotion). The binary
``present`` is "any passer exists for the side to move"; ``square`` is the most
advanced passer (the natural per-square probe target). Multi-square concept →
``squares`` carries all passers.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "passed_pawn"
tier = "T1"
label_source = "P"


def _is_passed(board: chess.Board, color: chess.Color, square: int) -> bool:
    f, r = chess.square_file(square), chess.square_rank(square)
    enemy = not color
    for ep in board.pieces(chess.PAWN, enemy):
        ef, er = chess.square_file(ep), chess.square_rank(ep)
        if abs(ef - f) > 1:
            continue
        # Enemy pawn "ahead" of ours (toward our promotion square) can stop it.
        ahead = (er > r) if color == chess.WHITE else (er < r)
        if ahead:
            return False
    return True


def detect_passed_pawn(board: chess.Board, /, **_ctx: object) -> Label:
    color = board.turn
    passers = [sq for sq in board.pieces(chess.PAWN, color) if _is_passed(board, color, sq)]
    primary = max(passers, key=lambda s: relative_rank(color, s)) if passers else None
    return Label(
        concept=concept,
        present=bool(passers),
        square=primary,
        squares=tuple(passers),
        label_source="P",
        detail={"n_passers": len(passers)},
    )
