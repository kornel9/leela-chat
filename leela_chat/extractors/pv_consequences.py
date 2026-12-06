"""PV-consequence extractor (Chunk 7l.3 — away Part 6).

Walks a principal variation from the root and reports what the line
mechanically ACCOMPLISHES — the grounded substrate for the coach clause
"the point of the line is …": net material swing, the capture sequence,
what is left hanging when the line ends, promotions, terminal check.
Facts only; the engine's evals carry the judgment.
"""
from __future__ import annotations

import chess
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.threats import extract_threats

_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
           chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
_NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
          chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}


class PVConsequences(BaseModel):
    """What one PV mechanically does, from the ROOT side-to-move's view."""

    source_field: str = Field(
        ..., description="The findings field this PV came from (attribution).",
    )
    pv_san: list[str] = Field(..., description="The walked line (validator-trusted).")
    plies_walked: int
    material_swing: int = Field(
        ...,
        description=(
            "Net material over the line in standard values, SIGNED to the "
            "root side-to-move (>0 = the mover comes out ahead in raw "
            "material; promotions counted as gained-queen-minus-pawn)."
        ),
    )
    captures: list[str] = Field(
        default_factory=list,
        description='Capture sequence, e.g. ["Rxd4 takes knight", "Rxd4 takes rook"].',
    )
    final_hanging: list[str] = Field(
        default_factory=list,
        description='Pieces hanging when the line ends, e.g. ["white rook@d4"].',
    )
    promotions: int = 0
    ends_in_check: bool = False

    model_config = ConfigDict(frozen=True)


def extract_pv_consequences(
    board: chess.Board, pv_san: list[str], *, source_field: str,
) -> PVConsequences | None:
    """Walk ``pv_san`` from ``board`` (not mutated); None on empty/illegal."""
    if not pv_san:
        return None
    b = board.copy(stack=False)
    root_color = b.turn
    swing = 0
    captures: list[str] = []
    promotions = 0
    for san in pv_san:
        try:
            move = b.parse_san(san)
        except ValueError:
            logger.warning("pv_consequences: unparseable ply {!r} in {}", san, source_field)
            return None
        captured = b.piece_at(move.to_square)
        if captured is None and b.is_en_passant(move):
            captured = chess.Piece(chess.PAWN, not b.turn)
        if captured is not None:
            v = _VALUES[captured.piece_type]
            swing += v if b.turn == root_color else -v
            captures.append(f"{san} takes {_NAMES[captured.piece_type]}")
        if move.promotion is not None:
            promotions += 1
            v = _VALUES[move.promotion] - 1
            swing += v if b.turn == root_color else -v
        b.push(move)
    threats = extract_threats(b)
    final_hanging = [
        f"{e.color} {e.piece}@{e.square}" for e in threats.hanging
    ]
    return PVConsequences(
        source_field=source_field,
        pv_san=list(pv_san),
        plies_walked=len(pv_san),
        material_swing=swing,
        captures=captures,
        final_hanging=final_hanging,
        promotions=promotions,
        ends_in_check=b.is_check(),
    )
