"""Board-fact threats extractor (Chunk 7k.1).

Pure python-chess board analysis — no engine calls, no evaluation, no
opinions. The chess-content vocabulary KF's coach-sentence needs ("it
just loses the exchange" / "the d5-bishop is hanging"): which pieces are
hanging, loose, or pinned, for BOTH sides, mechanically derived.

Definitions (each checkable by replaying the rules):
- **hanging**: a non-king piece attacked by the side to move's opponent?
  No — side-relative: attacked by the enemy and NOT defended by any
  friendly piece.
- **loose**: attacked by the enemy and defended, but by fewer defenders
  than attackers (a simple count comparison — NOT a static-exchange
  evaluation; the prose must not claim the piece is winnable, only that
  attackers outnumber defenders).
- **pinned**: python-chess ``Board.is_pinned`` (absolute pins to the
  king only — that is the library's semantics; relative pins are NOT
  detected and the prose must not claim them).
"""
from __future__ import annotations

import chess
from pydantic import BaseModel, ConfigDict, Field

_PIECE_NAMES = {
    chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
    chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king",
}


class ThreatenedPiece(BaseModel):
    """One piece under mechanical threat. ``square`` is algebraic ("d5")."""

    square: str
    piece: str = Field(..., description='Piece name, e.g. "bishop".')
    color: str = Field(..., description='"white" or "black" (the owner).')
    attackers: int = Field(..., description="Enemy pieces attacking the square.")
    defenders: int = Field(..., description="Friendly pieces defending the square.")

    model_config = ConfigDict(frozen=True)


class Threats(BaseModel):
    """Mechanical threat inventory for the root position (both sides)."""

    hanging: list[ThreatenedPiece] = Field(default_factory=list)
    loose: list[ThreatenedPiece] = Field(
        default_factory=list,
        description="Defended but attackers > defenders (count only; NOT SEE).",
    )
    pinned: list[ThreatenedPiece] = Field(
        default_factory=list,
        description="Absolutely pinned to the king (python-chess semantics).",
    )

    model_config = ConfigDict(frozen=True)


def extract_threats(board: chess.Board) -> Threats:
    """Inventory hanging / loose / pinned pieces on ``board`` (both sides)."""
    hanging: list[ThreatenedPiece] = []
    loose: list[ThreatenedPiece] = []
    pinned: list[ThreatenedPiece] = []
    for square, piece in board.piece_map().items():
        if piece.piece_type == chess.KING:
            continue
        color = piece.color
        n_att = len(board.attackers(not color, square))
        n_def = len(board.attackers(color, square))
        entry = ThreatenedPiece(
            square=chess.square_name(square),
            piece=_PIECE_NAMES[piece.piece_type],
            color="white" if color else "black",
            attackers=n_att, defenders=n_def,
        )
        if board.is_pinned(color, square):
            pinned.append(entry)
        if n_att > 0 and n_def == 0:
            hanging.append(entry)
        elif n_att > n_def > 0:
            loose.append(entry)
    return Threats(hanging=hanging, loose=loose, pinned=pinned)
