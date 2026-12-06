"""[E] T2 — `policy_vs_search_divergence` (the crown jewel, expanded-pool #1):
the side to move's MCTS search commits to a move its raw POLICY ranked low —
deep calculation found a resource the gut missed (the Rxd4 pattern).

Pure function of (board, EngineSignals). The defining T2 concept (ADR-0027):
Leela-specific, no cheap predicate exists, the whole "sees what a human doesn't"
thesis lives here. Provisional rank threshold in detail{}.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label
from leela_chat.labeling.engine_signals import EngineSignals

concept = "policy_vs_search_divergence"
tier = "T2"
label_source = "E"

DIVERGENCE_RANK_K = 3  # search-best must be ranked >= K by policy (or absent) to count


def detect_policy_vs_search_divergence(
    board: chess.Board, *, signals: EngineSignals, **_ctx: object,
) -> Label:
    search_best = signals.mcts_bestmove_uci
    policy_top = signals.policy_top_uci
    rank = signals.policy_rank(search_best)
    # Search rescued a move the policy did NOT favor: search-best differs from
    # the policy-top AND the policy ranked it low (>= K) or off its radar.
    rescued = (
        search_best is not None
        and policy_top is not None
        and search_best != policy_top
        and (rank is None or rank >= DIVERGENCE_RANK_K)
    )
    # Stockfish corroboration (recorded, not gating): does SF also rate the
    # search move as (near-)best? Filters noise downstream without hard-coding.
    sf_agrees = signals.sf_best_uci is not None and search_best == signals.sf_best_uci
    return Label(
        concept=concept, present=bool(rescued), square=None, label_source="E",
        detail={
            "search_best": search_best or "", "policy_top": policy_top or "",
            "policy_rank_of_search_best": rank if rank is not None else -1,
            "sf_agrees": sf_agrees, "rank_k": DIVERGENCE_RANK_K,
        },
    )
