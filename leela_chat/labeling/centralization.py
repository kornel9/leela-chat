"""[P] T1 — `centralization`: the side to move's minor/major pieces are
well-centralized.

Pure board signal (no engine). Continuous centrality score → binarized at a
PROVISIONAL threshold (recalibrated to the corpus median during dataset
assembly — brief §4b open item). The square-reduction stress test: the
relevant squares move position-to-position, so this is the discriminating
concept for the reduction experiment.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label

concept = "centralization"
tier = "T1"
label_source = "P"

# Provisional — recalibrate to the natural-negative median in dataset assembly.
CENTRALIZATION_THRESHOLD = 6.0
_CENTER_PIECES = (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)


def _centrality_weight(square: int) -> float:
    """0 (corner) .. 3 (the four central squares)."""
    f, r = chess.square_file(square), chess.square_rank(square)
    return 3.5 - max(abs(f - 3.5), abs(r - 3.5))


def detect_centralization(board: chess.Board, /, **_ctx: object) -> Label:
    color = board.turn
    squares = [
        sq for pt in _CENTER_PIECES for sq in board.pieces(pt, color)
    ]
    score = round(sum(_centrality_weight(sq) for sq in squares), 3)
    present = score >= CENTRALIZATION_THRESHOLD
    most_central = max(squares, key=_centrality_weight) if squares else None
    return Label(
        concept=concept,
        present=present,
        square=most_central if present else None,
        squares=tuple(squares),
        label_source="P",
        detail={"score": score, "threshold": CENTRALIZATION_THRESHOLD},
    )
