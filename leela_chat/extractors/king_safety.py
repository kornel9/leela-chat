"""Board-fact king-safety extractor (Chunk 7k.2).

Pure python-chess geometry — no engine calls, no evaluation. Per side:
pawn-shield count, enemy attackers in the king's 2-ring, open/semi-open
files adjacent to the king, and whether the ENEMY queen is on the board.
The prose gets grounded vocabulary ("the king's cover is wrecked on the
g-file; three attackers sit inside the two-square ring") without ever
claiming an attack WORKS — that judgment stays with the engine signals.
"""
from __future__ import annotations

import chess
from pydantic import BaseModel, ConfigDict, Field


class KingSafetySide(BaseModel):
    """One king's mechanical safety facts."""

    king_square: str
    shield_pawns: int = Field(
        ...,
        description=(
            "Friendly pawns on the king's file ±1, at most two ranks ahead "
            "of the king (toward the enemy)."
        ),
    )
    ring2_attackers: int = Field(
        ...,
        description=(
            "Enemy pieces (deduplicated) attacking at least one square "
            "within Chebyshev distance ≤ 2 of the king."
        ),
    )
    open_files_adjacent: list[str] = Field(
        default_factory=list,
        description='Files among king-file ±1 with NO pawns at all, e.g. ["g"].',
    )
    semi_open_files_adjacent: list[str] = Field(
        default_factory=list,
        description="Files among king-file ±1 with no FRIENDLY pawns (but enemy pawns present).",
    )
    enemy_queen_on_board: bool

    model_config = ConfigDict(frozen=True)


class KingSafety(BaseModel):
    white: KingSafetySide
    black: KingSafetySide

    model_config = ConfigDict(frozen=True)


def _side(board: chess.Board, color: chess.Color) -> KingSafetySide:
    ksq = board.king(color)
    kf, kr = chess.square_file(ksq), chess.square_rank(ksq)
    ahead = 1 if color == chess.WHITE else -1

    shield = 0
    for df in (-1, 0, 1):
        f = kf + df
        if not 0 <= f <= 7:
            continue
        for dr in (1, 2):
            r = kr + dr * ahead
            if 0 <= r <= 7:
                p = board.piece_at(chess.square(f, r))
                if p is not None and p.piece_type == chess.PAWN and p.color == color:
                    shield += 1

    ring = [
        sq for sq in chess.SQUARES
        if max(abs(chess.square_file(sq) - kf), abs(chess.square_rank(sq) - kr)) <= 2
    ]
    attackers: set[int] = set()
    for sq in ring:
        attackers |= set(board.attackers(not color, sq))

    open_files: list[str] = []
    semi_open: list[str] = []
    for df in (-1, 0, 1):
        f = kf + df
        if not 0 <= f <= 7:
            continue
        own = enemy = 0
        for r in range(8):
            p = board.piece_at(chess.square(f, r))
            if p is not None and p.piece_type == chess.PAWN:
                if p.color == color:
                    own += 1
                else:
                    enemy += 1
        name = chess.FILE_NAMES[f]
        if own == 0 and enemy == 0:
            open_files.append(name)
        elif own == 0:
            semi_open.append(name)

    return KingSafetySide(
        king_square=chess.square_name(ksq),
        shield_pawns=shield,
        ring2_attackers=len(attackers),
        open_files_adjacent=open_files,
        semi_open_files_adjacent=semi_open,
        enemy_queen_on_board=bool(board.pieces(chess.QUEEN, not color)),
    )


def extract_king_safety(board: chess.Board) -> KingSafety:
    """Mechanical king-safety facts for both sides."""
    return KingSafety(
        white=_side(board, chess.WHITE),
        black=_side(board, chess.BLACK),
    )
