"""[P] T1 — `iqp`: the side to move has an isolated queen's pawn.

Definition (side-to-move-relative): the side to move has a pawn on the d-file
with NO friendly pawn on either adjacent file (the c-file or the e-file) — the
classic isolani. The "queen's pawn" specialisation is the d-file case
specifically (a general isolated pawn can be on any file; the IQP is the d-file
instance, the one with named strategic content).

``present`` is "any isolated d-pawn exists for the side to move"; ``square`` is
the (most advanced) IQP square. Doubled d-pawns with both adjacent files empty
are both isolated and both reported in ``squares``.

This labels the property for the side that OWNS the isolated d-pawn (the IQP
holder). A matched "STM faces an enemy IQP" variant is a separate concept — left
for a future battery entry per the recon hand-off; this file is the holder-side
label only.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "iqp"
tier = "T1"
label_source = "P"

_D_FILE = 3  # files a..h == 0..7; d == 3
_C_FILE = 2
_E_FILE = 4


def _isolated_d_pawns(board: chess.Board, color: chess.Color) -> list[int]:
    """Side ``color`` d-file pawns with no friendly pawn on the c- or e-file."""
    pawns = board.pieces(chess.PAWN, color)
    has_c = any(chess.square_file(s) == _C_FILE for s in pawns)
    has_e = any(chess.square_file(s) == _E_FILE for s in pawns)
    if has_c or has_e:
        return []
    return [s for s in pawns if chess.square_file(s) == _D_FILE]


def detect_iqp(board: chess.Board, /, **_ctx: object) -> Label:
    """Side-to-move isolated queen's (d-file) pawn."""
    color = board.turn
    iqps = _isolated_d_pawns(board, color)
    primary = max(iqps, key=lambda s: relative_rank(color, s)) if iqps else None
    return Label(
        concept=concept,
        present=bool(iqps),
        square=primary,
        squares=tuple(iqps),
        label_source="P",
        detail={"n_iqp": len(iqps)},
    )


def iqp_oracle(board: chess.Board) -> bool:
    """INDEPENDENT file-scan oracle (different code path from the predicate).

    The predicate filters ``board.pieces(PAWN, color)`` by file. This oracle
    instead builds a per-file friendly-pawn-occupancy bitmask over all 64
    squares and reads c/d/e occupancy off it — a structurally different scan of
    the same fact. Returns True iff the d-file bit is set AND both the c- and
    e-file bits are clear.
    """
    color = board.turn
    file_occupied = [False] * 8
    for sq in chess.SQUARES:
        pc = board.piece_at(sq)
        if pc is not None and pc.color == color and pc.piece_type == chess.PAWN:
            file_occupied[chess.square_file(sq)] = True
    return file_occupied[_D_FILE] and not file_occupied[_C_FILE] and not file_occupied[_E_FILE]
