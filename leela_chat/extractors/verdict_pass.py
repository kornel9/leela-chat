"""Verdict-pass extractor (Chunk 7d Step 5.D).

The 7d two-pass architecture separates deep mode's MCTS work into:

- the **exploration pass** (existing ``extract_mcts_trajectory`` at 50k
  cold nodes, multipv=5): the *journey* — full Q-trajectories,
  ``trough_explanation``, the WHY-narration substrate; and
- the **verdict pass** (this module; 100k nodes, multipv=1, end-of-search
  snapshot only): the *definitive answer* — what Leela concludes with
  double the budget, reduced to a compact, prompt-friendly model.

Engine regime (ADR-0016 + its 2026-06-12 amendment): the verdict pass
passes its OWN freshly-constructed ``object()`` sentinel — deterministic
cold, order-independent. The empirically-verified ``object()→None``
transition (verify_game_sentinel T4) means a ``game=None`` verdict after
the trajectory passes would run cold anyway but ORDER-DEPENDENTLY; the
own-sentinel design makes ``cross_pass_disagreement`` always compare two
independent searches.

Facts only (docs/ENGINEERING_RULES.md §3): numbers, moves, visit counts. No prose.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.mcts import extract_mcts

if TYPE_CHECKING:  # pragma: no cover
    import chess

    from leela_chat.engine.lc0_engine import Lc0Engine

# Node budget for the verdict pass, per the 7d plan of record ("the
# verdict pass uses 100k nodes"; Pre-flight B confirmed multipv handling
# is latency-free at this budget — the verdict stays multipv=1 by the
# 7b.2.E pre-commitment). Numerically pinned later by 7n's baseline ADR.
VERDICT_PASS_NODES = 100_000

# Top-N children carried on the compact model (mirrors MCTS_TOP_N_FOR_LLM
# on the handlers; the verdict pass is a snapshot, not a story — the top
# few visit-getters are all the prompt needs).
VERDICT_PASS_TOP_N = 5


class VerdictPassChild(BaseModel):
    """One root candidate's end-of-search verdict-pass stats.

    Literal ``uci`` / ``san`` / ``pv_san`` key names keep the validator's
    trusted-move walker coverage (same convention as 7c.9's
    TrajectoryDecomposition).
    """

    uci: str
    san: str
    visits: int
    q: float
    pv_san: list[str] = Field(default_factory=list)

    model_config = ConfigDict(frozen=True)


class VerdictPass(BaseModel):
    """Compact end-of-search snapshot of the 100k-node verdict search."""

    total_nodes_searched: int
    bestmove_uci: str | None
    bestmove_san: str | None
    search_complete: bool
    children: list[VerdictPassChild] = Field(
        default_factory=list,
        description="Top-N root candidates by visits, descending.",
    )

    model_config = ConfigDict(frozen=True)


def extract_verdict_pass(
    board: "chess.Board",
    *,
    engine: "Lc0Engine",
    max_nodes: int = VERDICT_PASS_NODES,
    top_n: int = VERDICT_PASS_TOP_N,
) -> VerdictPass:
    """Run the verdict-pass search and reduce it to a :class:`VerdictPass`.

    Constructs its own fresh ``object()`` sentinel internally — callers
    cannot accidentally make the verdict order-dependent or warm (the
    regime is part of the verdict's *meaning*: an independent cold
    search, per ADR-0016's 7d amendment).

    Args:
        board: Position to analyse. Caller-owned; not mutated.
        engine: Live :class:`Lc0Engine`. Caller owns lifecycle.
        max_nodes: Verdict budget (default :data:`VERDICT_PASS_NODES`).
        top_n: Children carried on the compact model.

    Returns:
        :class:`VerdictPass` with the end-of-search verdict.
    """
    findings = extract_mcts(
        board, engine=engine, nodes=max_nodes, multipv=1,
        game=object(),  # ADR-0016 amendment: deterministic cold, own sentinel
    )
    children = [
        VerdictPassChild(
            uci=c.uci, san=c.san, visits=c.visits, q=c.q,
            pv_san=list(c.pv_san or []),
        )
        for c in findings.children[:top_n]
    ]
    logger.debug(
        "verdict pass: {} nodes, bestmove={}, top child visits={}",
        findings.total_nodes_searched, findings.bestmove_san,
        children[0].visits if children else None,
    )
    return VerdictPass(
        total_nodes_searched=findings.total_nodes_searched,
        bestmove_uci=findings.bestmove_uci,
        bestmove_san=findings.bestmove_san,
        search_complete=findings.search_complete,
        children=children,
    )
