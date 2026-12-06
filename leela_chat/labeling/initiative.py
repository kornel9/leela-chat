"""[E] T2 — `initiative`: the side to move has a forcing-move asymmetry (many
more checks/captures/threats available than the opponent) and is not worse —
the opponent must react rather than execute their own plan.

Pure function of (board, EngineSignals). Provisional thresholds in detail{}.
The forcing-move proxy (checks+captures) is a known simplification; threats
proper are deferred to a later refinement (recorded in detail for calibration).
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label
from leela_chat.labeling.engine_signals import EngineSignals

concept = "initiative"
tier = "T2"
label_source = "E"

INIT_RATIO = 2.0       # STM forcing moves >= this * opponent's
INIT_MIN = 3           # ...and at least this many in absolute terms
INIT_NOT_WORSE_CP = -80  # ...and STM eval is not clearly worse


def detect_initiative(board: chess.Board, *, signals: EngineSignals, **_ctx: object) -> Label:
    s, o = signals.side_forcing_count, signals.opp_forcing_count
    ratio_ok = s >= INIT_RATIO * max(1, o)
    enough = s >= INIT_MIN
    not_worse = signals.sf_eval_cp is None or signals.sf_eval_cp >= INIT_NOT_WORSE_CP
    present = bool(ratio_ok and enough and not_worse)
    return Label(
        concept=concept, present=present, square=None, label_source="E",
        detail={
            "side_forcing": s, "opp_forcing": o,
            "ratio": round(s / max(1, o), 2),
            "sf_eval_cp": signals.sf_eval_cp if signals.sf_eval_cp is not None else 0,
            "min_ratio": INIT_RATIO, "min_count": INIT_MIN, "not_worse_cp": INIT_NOT_WORSE_CP,
        },
    )
