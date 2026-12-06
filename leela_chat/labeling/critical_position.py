"""[E] T2 — `critical_position`: one move is decisively better than the rest
(a wide gap between best and 2nd-best) — the "critical moment / only move".

Pure function of (board, EngineSignals). Reads the Stockfish multipv gap.
Provisional threshold in detail{}.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label
from leela_chat.labeling.engine_signals import EngineSignals

concept = "critical_position"
tier = "T2"
label_source = "E"

CRITICAL_GAP_CP = 200  # best minus 2nd-best (STM POV) at least this wide


def detect_critical_position(board: chess.Board, *, signals: EngineSignals, **_ctx: object) -> Label:
    lines = signals.sf_multipv_cp
    gap = None
    if len(lines) >= 2:
        gap = lines[0][1] - lines[1][1]  # best - 2nd-best, STM POV (lines best-first)
    present = bool(gap is not None and gap >= CRITICAL_GAP_CP)
    return Label(
        concept=concept, present=present, square=None, label_source="E",
        detail={
            "best_minus_second_cp": gap if gap is not None else 0,
            "n_lines": len(lines), "gap_cp": CRITICAL_GAP_CP,
        },
    )
