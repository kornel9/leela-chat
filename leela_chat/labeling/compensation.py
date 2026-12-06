"""[E] T2 — `compensation`: the side to move is materially down but the eval
is near/above parity (positional/dynamic factors offset the deficit).

Pure function of (board, EngineSignals). Provisional thresholds in detail{}.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label
from leela_chat.labeling.engine_signals import EngineSignals

concept = "compensation"
tier = "T2"
label_source = "E"

COMP_MIN_DEFICIT = 1          # STM must be down at least this many material points
COMP_PARITY_CP = -60          # ...yet eval (STM POV) is at least this (≈ parity)


def detect_compensation(board: chess.Board, *, signals: EngineSignals, **_ctx: object) -> Label:
    down = signals.material_balance <= -COMP_MIN_DEFICIT
    holds = signals.sf_eval_cp is not None and signals.sf_eval_cp >= COMP_PARITY_CP
    present = bool(down and holds)
    return Label(
        concept=concept, present=present, square=None, label_source="E",
        detail={
            "material_balance": signals.material_balance,
            "sf_eval_cp": signals.sf_eval_cp if signals.sf_eval_cp is not None else 0,
            "min_deficit": COMP_MIN_DEFICIT, "parity_cp": COMP_PARITY_CP,
        },
    )
