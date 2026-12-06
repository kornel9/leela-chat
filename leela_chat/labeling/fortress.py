"""[E] T2 — `fortress`: the side to move is materially down a piece+, yet the
eval stays far above the deficit (eval ≪ material) AND is STABLE under deeper
search (no breakthrough) — the canonical "engine sees the hold".

Pure function of (board, EngineSignals). Provisional thresholds in detail{}.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label
from leela_chat.labeling.engine_signals import EngineSignals

concept = "fortress"
tier = "T2"
label_source = "E"

FORTRESS_MIN_DEFICIT = 3      # down a minor piece or more
FORTRESS_HOLD_CP = -120       # ...yet eval (STM POV) no worse than this (eval ≪ material)
FORTRESS_HOLD_HIGH_CP = 150   # ...AND no BETTER than this — a fortress holds NEAR A DRAW.
# Without the upper bound the predicate fired on down-material-but-WINNING
# positions (e.g. material=-3, eval=+643): that is COMPENSATION / a winning sac,
# NOT a fortress. Caught by the Stage-2 prose-usefulness check (the LLM produced
# incoherent "fortress... opponent holds +6.79" prose) — a real risk-#1
# mislabel that scored AUC 0.949 ("PASS"); AUC cannot see a consistent-but-wrong
# label. See PHASE_NOTES 2026-06-13 calibration retro.
FORTRESS_STABLE_CP = 60       # deep eval moves by at most this (no breakthrough)


def detect_fortress(board: chess.Board, *, signals: EngineSignals, **_ctx: object) -> Label:
    down = signals.material_balance <= -FORTRESS_MIN_DEFICIT
    holds = (signals.sf_eval_cp is not None
             and FORTRESS_HOLD_CP <= signals.sf_eval_cp <= FORTRESS_HOLD_HIGH_CP)
    stable = (
        signals.sf_eval_cp is not None
        and signals.sf_eval_deep_cp is not None
        and abs(signals.sf_eval_deep_cp - signals.sf_eval_cp) <= FORTRESS_STABLE_CP
    )
    present = bool(down and holds and stable)
    return Label(
        concept=concept, present=present, square=None, label_source="E",
        detail={
            "material_balance": signals.material_balance,
            "sf_eval_cp": signals.sf_eval_cp if signals.sf_eval_cp is not None else 0,
            "sf_eval_deep_cp": signals.sf_eval_deep_cp if signals.sf_eval_deep_cp is not None else 0,
            "min_deficit": FORTRESS_MIN_DEFICIT, "hold_cp": FORTRESS_HOLD_CP,
            "hold_high_cp": FORTRESS_HOLD_HIGH_CP, "stable_cp": FORTRESS_STABLE_CP,
        },
    )
