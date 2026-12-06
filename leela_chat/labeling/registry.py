"""Calibration-set concept registry.

The single table the audit, dataset builder, and probe sweep iterate. Maps each
concept key to its production labeling function + metadata. The Wave-2 fan-out
extends this dict; the calibration thread uses the 10 keys here.

Calling convention (the dataset builder dispatches on ``needs_signals``):
- ``[P]`` (needs_signals=False): ``fn(board)``.
- ``[E]``/``[T]`` (needs_signals=True): ``fn(board, signals=engine_signals)`` —
  signals are computed ONCE per position (``engine_signals.compute_engine_signals``).

NOTE: ``knight_outpost`` maps to the CORRECT function; the deliberately-wrong
variant is never registered (only fed to the audit positive-control test).
"""
from __future__ import annotations

from typing import Callable

import chess
from pydantic import BaseModel, ConfigDict

from leela_chat.labeling.back_rank import detect_back_rank
from leela_chat.labeling.base import ConceptTier, Label, LabelSource
from leela_chat.labeling.centralization import detect_centralization
from leela_chat.labeling.compensation import detect_compensation
from leela_chat.labeling.critical_position import detect_critical_position
from leela_chat.labeling.discovered import (
    detect_discovered,
    detect_discovered_threatened,
)
from leela_chat.labeling.divergence import detect_policy_vs_search_divergence
from leela_chat.labeling.fork import detect_fork, detect_fork_threatened
from leela_chat.labeling.fortress import detect_fortress
from leela_chat.labeling.in_check import detect_in_check
from leela_chat.labeling.initiative import detect_initiative
from leela_chat.labeling.iqp import detect_iqp
from leela_chat.labeling.knight_fork import detect_knight_fork
from leela_chat.labeling.knight_outpost import detect_knight_outpost
from leela_chat.labeling.passed_pawn import detect_passed_pawn
from leela_chat.labeling.pin import detect_pin, detect_pin_threatened
from leela_chat.labeling.skewer import detect_skewer, detect_skewer_threatened
from leela_chat.labeling.zugzwang import detect_zugzwang


class ConceptSpec(BaseModel):
    concept: str
    tier: ConceptTier
    label_source: LabelSource
    positional: bool  # has a meaningful Label.square (drives the own_square reduction)
    needs_signals: bool  # True ⇒ call fn(board, signals=...); False ⇒ fn(board)
    fn: Callable[..., Label]

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)


def _p(concept, tier, fn, positional):
    return ConceptSpec(concept=concept, tier=tier, label_source="P",
                       positional=positional, needs_signals=False, fn=fn)


def _e(concept, tier, fn, label_source="E"):
    return ConceptSpec(concept=concept, tier=tier, label_source=label_source,
                       positional=False, needs_signals=True, fn=fn)


CALIBRATION: dict[str, ConceptSpec] = {
    # [P] local predicates (board-only)
    "in_check": _p("in_check", "T0", detect_in_check, positional=True),
    "knight_outpost": _p("knight_outpost", "T1", detect_knight_outpost, positional=True),
    "passed_pawn": _p("passed_pawn", "T1", detect_passed_pawn, positional=True),
    "centralization": _p("centralization", "T1", detect_centralization, positional=True),
    # [P] Atlas known-concept battery predicates (board-only)
    "knight_fork": _p("knight_fork", "T1", detect_knight_fork, positional=True),
    "iqp": _p("iqp", "T1", detect_iqp, positional=True),
    "back_rank": _p("back_rank", "T1", detect_back_rank, positional=True),
    # [P] Atlas Wave-1 motif pairs (static + threatened ~1-ply forms).
    "fork": _p("fork", "T1", detect_fork, positional=True),
    "fork_threatened": _p("fork_threatened", "T1", detect_fork_threatened, positional=True),
    "pin": _p("pin", "T1", detect_pin, positional=True),
    "pin_threatened": _p("pin_threatened", "T1", detect_pin_threatened, positional=True),
    "skewer": _p("skewer", "T1", detect_skewer, positional=True),
    "skewer_threatened": _p("skewer_threatened", "T1", detect_skewer_threatened, positional=True),
    "discovered": _p("discovered", "T1", detect_discovered, positional=True),
    "discovered_threatened": _p(
        "discovered_threatened", "T1", detect_discovered_threatened, positional=True),
    # [E] reasoning-bound (need EngineSignals)
    "policy_vs_search_divergence": _e(
        "policy_vs_search_divergence", "T2", detect_policy_vs_search_divergence),
    "critical_position": _e("critical_position", "T2", detect_critical_position),
    "initiative": _e("initiative", "T2", detect_initiative),
    "compensation": _e("compensation", "T2", detect_compensation),
    "fortress": _e("fortress", "T2", detect_fortress),
    # zugzwang: [E] arm DEPRECATED (ADR-0030); [T]-theme label only (still reads
    # signals.puzzle_themes, so needs_signals stays True).
    "zugzwang": _e("zugzwang", "T2", detect_zugzwang, label_source="T"),
}
