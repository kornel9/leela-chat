"""[E/T] T2 — `zugzwang`: the side to move would prefer to pass — passing (a
null move) evaluates meaningfully better than its best legal move.

Dual-source bridge case (ADR-0027 calibration set): the [E] arm compares the
null-move eval to the best-legal eval; the [T] arm trusts a Lichess `zugzwang`
puzzle theme. Proves the harness handles a concept with two label sources.
Pure function of (board, EngineSignals).
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, LabelSource
from leela_chat.labeling.engine_signals import EngineSignals

concept = "zugzwang"
tier = "T2"
label_source = "T"  # [E] arm DEPRECATED (ADR-0030 predicate triage, 2026-06-14) — [T]-theme only

ZUGZWANG_CP = 100        # passing beats the best legal move by at least this (STM POV)
ZUGZWANG_MAX_BASE_CP = 500  # ...and the position is NOT already decisive: in a
# trivially-won position the depth-18 to-move eval under-sees the win while the
# null position resolves it faster, so the margin is a DEPTH ARTIFACT, not
# zugzwang (caught by the Stage-1b sanity run on K+3P-vs-K). Real zugzwang lives
# near the assessment boundary. Provisional bound — tuned in the calibration thread.


def detect_zugzwang(board: chess.Board, *, signals: EngineSignals, **_ctx: object) -> Label:
    # [T] arm: a Lichess zugzwang puzzle tag is ground truth (fires regardless).
    theme_says = "zugzwang" in signals.puzzle_themes
    # [E] arm DEPRECATED (ADR-0030 predicate triage, 2026-06-14): on the 416-position
    # calibration corpus the engine arm fired 0 real positives, and the null-move
    # proxy demonstrably cannot separate true (mutual) zugzwang from a depth artifact
    # — the not-decisive guard was a patch, not a fix. The margin is still recorded as
    # a diagnostic but NEVER gates `present`. zugzwang is now a [T]-theme label ONLY:
    # a build-time probe-training label, never user-facing.
    margin = None
    if signals.null_move_eval_cp is not None and signals.sf_eval_cp is not None:
        margin = signals.null_move_eval_cp - signals.sf_eval_cp
    present = bool(theme_says)
    src: LabelSource = "T"
    return Label(
        concept=concept, present=present, square=None, label_source=src,
        detail={
            "theme": theme_says,
            "E_arm_deprecated": True,
            "null_minus_best_cp_diagnostic": margin if margin is not None else 0,
            "base_eval_cp": signals.sf_eval_cp if signals.sf_eval_cp is not None else 0,
        },
    )
