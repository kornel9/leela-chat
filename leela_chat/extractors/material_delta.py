"""Board-fact material-delta extractor (Chunk 7k.3).

What a single move mechanically does to material: what it captures (name
+ standard value), whether it promotes, and whether the moved piece can
be retaken (enemy defenders of the destination, by COUNT — not an
exchange evaluation; the prose must not claim the exchange is good or
bad from this alone).
"""
from __future__ import annotations

import chess
from pydantic import BaseModel, ConfigDict, Field

_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
           chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
_NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
          chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}


class MaterialDelta(BaseModel):
    """Mechanical material facts of ONE move on the root board."""

    san: str
    uci: str
    is_capture: bool
    captured_piece: str | None = Field(default=None)
    captured_value: int = Field(default=0, description="Standard value (P=1,N/B=3,R=5,Q=9).")
    moving_piece: str
    moving_piece_value: int
    is_promotion: bool = False
    enemy_defenders_of_target: int = Field(
        ...,
        description=(
            "Enemy pieces defending the destination square AFTER the move "
            "(can the moved piece be retaken — count only, not evaluation)."
        ),
    )

    model_config = ConfigDict(frozen=True)


def extract_material_delta(board: chess.Board, move: chess.Move) -> MaterialDelta:
    """Mechanical material facts for ``move`` on ``board`` (not mutated)."""
    san = board.san(move)
    mover = board.piece_at(move.from_square)
    captured = board.piece_at(move.to_square)
    if captured is None and board.is_en_passant(move):
        captured = chess.Piece(chess.PAWN, not board.turn)
    after = board.copy(stack=False)
    after.push(move)
    defenders = len(after.attackers(not mover.color, move.to_square))
    return MaterialDelta(
        san=san, uci=move.uci(),
        is_capture=captured is not None,
        captured_piece=_NAMES[captured.piece_type] if captured else None,
        captured_value=_VALUES[captured.piece_type] if captured else 0,
        moving_piece=_NAMES[mover.piece_type],
        moving_piece_value=_VALUES[mover.piece_type],
        is_promotion=move.promotion is not None,
        enemy_defenders_of_target=defenders,
    )
