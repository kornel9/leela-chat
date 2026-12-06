"""Adversarial Stockfish cross-check (Chunk 7f).

When deep-mode Stockfish's top-3 contains a move that Leela's exploration
search barely looked at (< :data:`ADVERSARIAL_VISIT_FLOOR` visits), run an
automatic focused-MCTS pass on that move (cold sentinel, ADR-0016) and
surface the engine-disagreement explicitly. Facts only: the prose may say
"Stockfish's #2 move got 3 visits from Leela; a focused dive reads it at
Q -0.31 with line ..." — never speculate WHY Leela neglected it.

Wired (away Part 3) into ``what_is_leela_seeing`` deep mode only — the
panoramic handler is where an unprompted engine-disagreement belongs;
other handlers get wiring + bump together at 7m (symmetric rule).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import chess
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.mcts_parser import MCTSFindings
from leela_chat.extractors.mcts_trajectory import extract_mcts_trajectory_focused
from leela_chat.extractors.stockfish import StockfishResult

if TYPE_CHECKING:  # pragma: no cover
    from leela_chat.engine.lc0_engine import Lc0Engine

# A Stockfish-top-3 move below this exploration-visit count counts as
# "Leela barely looked at it" and triggers the focused cross-check.
# Numerically pinned by ADR-0026.
ADVERSARIAL_VISIT_FLOOR = 100

# Focused cross-check budget (cap; SmartPruning may exit earlier).
ADVERSARIAL_FOCUSED_NODES = 10_000


class AdversarialCheck(BaseModel):
    """One SF-favored, Leela-neglected move + its focused-dive verdict.

    Literal ``uci`` / ``san`` / ``pv_san`` keys for validator walker trust.
    """

    uci: str
    san: str
    sf_rank: int = Field(..., description="1-based rank in Stockfish's multipv.")
    sf_eval_cp: int | None = Field(default=None)
    sf_mate_in: int | None = Field(default=None)
    exploration_visits: int = Field(
        ..., description="Visits Leela's exploration pass gave the move (0 = unexpanded).",
    )
    focused_total_nodes: int = Field(
        ..., description="Nodes the focused cross-check actually searched.",
    )
    focused_visits: int | None = Field(default=None)
    focused_q: float | None = Field(default=None)
    pv_san: list[str] = Field(
        default_factory=list,
        description="Leela's settled line for the move under the focused dive.",
    )

    model_config = ConfigDict(frozen=True)


def extract_adversarial_check(
    board: "chess.Board",
    *,
    engine: "Lc0Engine",
    stockfish_result: StockfishResult,
    mcts: MCTSFindings | None,
    visit_floor: int = ADVERSARIAL_VISIT_FLOOR,
    max_nodes: int = ADVERSARIAL_FOCUSED_NODES,
) -> AdversarialCheck | None:
    """Cross-check the first SF-top-3 move Leela's exploration neglected.

    Returns None when there is no disagreement (all SF-top-3 moves are
    well-visited), or when the exploration MCTS is unavailable.
    """
    if mcts is None:
        return None
    visits_by_uci = {c.uci: c.visits for c in mcts.children}
    for rank, cand in enumerate(stockfish_result.top_moves[:3], start=1):
        visits = visits_by_uci.get(cand.uci, 0)
        if visits >= visit_floor:
            continue
        logger.debug(
            "adversarial check fires: SF #{} {} has {} exploration visits",
            rank, cand.san, visits,
        )
        focused = extract_mcts_trajectory_focused(
            board, engine=engine,
            focal_move=chess.Move.from_uci(cand.uci),
            max_nodes=max_nodes,
            game=object(),  # cold per ADR-0016 (trajectory consumed)
        )
        child = next((c for c in focused.children if c.uci == cand.uci), None)
        return AdversarialCheck(
            uci=cand.uci, san=cand.san,
            sf_rank=rank, sf_eval_cp=cand.eval_cp, sf_mate_in=cand.mate_in,
            exploration_visits=visits,
            focused_total_nodes=focused.total_nodes_searched,
            focused_visits=child.visits if child else None,
            focused_q=child.q if child else None,
            pv_san=list(child.pv_san or []) if child else [],
        )
    return None
