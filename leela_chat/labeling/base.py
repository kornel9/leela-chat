"""Base contract for Phase-3 concept labeling functions (ADR-0027 / brief §4b).

A labeling function maps a position to ONE binary, side-to-move-relative
``Label`` (the probe's training target). Concepts that can occur multiple times
(passed pawns) return the primary instance's square; the binary ``present`` is
"the concept holds anywhere for the side to move".
"""
from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

import chess
from pydantic import BaseModel, ConfigDict, Field

ConceptTier = Literal["T0", "T1", "T2"]
LabelSource = Literal["P", "T", "E"]  # predicate / puzzle theme / engine signal


class Label(BaseModel):
    """One concept's label on ONE position, side-to-move-relative."""

    concept: str = Field(..., description="Canonical concept key, e.g. 'knight_outpost'.")
    present: bool = Field(..., description="The binary target the probe trains against.")
    square: int | None = Field(
        default=None,
        description="0..63 python-chess index of the concept's own square "
        "(outpost/passer/checked-king); None for positionless concepts.",
    )
    squares: tuple[int, ...] = Field(
        default_factory=tuple,
        description="All instance squares for multi-square concepts (audit/inspection).",
    )
    side_relative: bool = Field(
        default=True, description="Always True in Phase 3; recorded for honesty.",
    )
    label_source: LabelSource = "P"
    detail: dict[str, float | int | str | bool] = Field(
        default_factory=dict,
        description="Signals/counts that produced `present`; the audit reads these.",
    )

    model_config = ConfigDict(frozen=True)


@runtime_checkable
class LabelingFunction(Protocol):
    """Registry contract. Each concrete LF declares its own signature
    (``[P]`` take just ``board``; ``[E]``/``[T]`` take engine/theme context via
    keyword) — the Protocol pins the metadata + that it returns a Label."""

    concept: str
    tier: ConceptTier
    label_source: LabelSource

    def __call__(self, board: chess.Board, /, **ctx: object) -> Label: ...


def relative_rank(color: chess.Color, square: int) -> int:
    """Rank 0..7 from ``color``'s own perspective (own back rank = 0)."""
    r = chess.square_rank(square)
    return r if color == chess.WHITE else 7 - r
