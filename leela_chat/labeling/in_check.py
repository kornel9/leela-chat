"""[P] T0 — `in_check`: the side to move's king is in check.

The trivial-detector sanity floor of the calibration set: a probe on this
concept is purely a naming aid (a script already knows it). Its value is the
calibration anchor — if a probe can't decode "in check", the cache/probe spine
is broken.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label

concept = "in_check"
tier = "T0"
label_source = "P"


def detect_in_check(board: chess.Board, /, **_ctx: object) -> Label:
    """Side-to-move king in check?"""
    present = board.is_check()
    king_sq = board.king(board.turn)
    return Label(
        concept=concept,
        present=present,
        square=king_sq if present else None,
        label_source="P",
        detail={"checkers": len(board.checkers())},
    )
