"""Complexity / sharpness extractor — position practical-difficulty from MCTS + Stockfish.

Why this exists (Track A, the MCTS-only product lane): two moves can evaluate the
same yet pose very different *practical* problems — one is a knife-edge where the
only move holds and everything else loses, the other has many roads that all keep
the balance. That difference is invisible in a single eval number but visible in
the **MCTS search dynamics + the Stockfish eval spread**, and it needs **no feature
interpretability** (no SAE / transcoders / GPU). It surfaces coaching signal like
"both moves are ~+0.4, but A is razor-sharp and B is technically simple."

Per docs/ENGINEERING_RULES.md Rule 1, this returns **facts only** — raw measurable scalars derived
from :class:`MCTSFindings` + :class:`StockfishResult`. No baked-in thresholds and no
opaque composite score: the prose layer (and a later calibration) decides what counts
as "sharp." This is a **pure function** over the two findings models — the handler owns
the engines and passes their results in, so the unit path needs no engine/GPU.

Conventions match ``extractors/stockfish.py`` (evals in centipawns; Q in [-1,1],
side-to-move perspective).
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.mcts_parser import MCTSFindings
from leela_chat.extractors.stockfish import StockfishResult


class ComplexityFindings(BaseModel):
    """Practical-complexity / sharpness signals for a position. Facts only, MCTS-only.

    All fields are ``None`` when the underlying signal is unavailable (e.g. <2
    candidates, no Stockfish eval, or quick-mode MCTS with no per-move trajectory).
    """

    n_candidates: int = Field(..., ge=0, description="Number of MCTS root candidates reported.")

    # --- Decisiveness: how far the engine's pick sits above the field ---
    best_move_uci: str | None = Field(..., description="Engine's selected best move (UCI), or None.")
    best_move_q: float | None = Field(
        ..., description="Q of the best move (side-to-move perspective), or None.",
    )
    best_alt_q: float | None = Field(
        ..., description="Highest Q among the OTHER candidates (the best alternative), or None.",
    )
    q_gap_to_alt: float | None = Field(
        ...,
        description=(
            "best_move_q − best_alt_q. Large ⇒ one clearly-best move; near 0 ⇒ "
            "several moves of equal merit (contested / forgiving choice)."
        ),
    )
    best_visit_share: float | None = Field(
        ..., description="Best move's visit share of the whole search (MCTS confidence), or None.",
    )

    # --- Sharpness: how much eval the move choice can swing (Stockfish) ---
    sf_root_eval_cp: int | None = Field(..., description="Stockfish root eval (cp, White POV), or None.")
    sf_eval_spread_cp: int | None = Field(
        ...,
        description=(
            "max−min of Stockfish's top-move evals (cp). Large ⇒ a wrong move is "
            "punished hard (sharp); small ⇒ many moves hold (technically simple). "
            "None if <2 top moves carry a cp eval (e.g. mate scores)."
        ),
    )

    # --- Search difficulty: the best move's intra-search Q trajectory ---
    best_move_q_range: float | None = Field(
        ..., description="q_peak − q_trough of the best move's search trajectory, or None (quick mode).",
    )
    best_move_q_crossed_zero: bool | None = Field(
        ..., description="Did the best move's Q flip sign during search? (eval flip) None if no trajectory.",
    )
    best_move_q_stabilized_at_visits: int | None = Field(
        ..., description="Visits after which the best move's Q settled (±0.05). None if it never did / no trajectory.",
    )

    # --- Leela vs Stockfish ---
    leela_sf_agree: bool | None = Field(
        ..., description="Does Leela's best move equal Stockfish's top move? None if either is missing.",
    )

    model_config = ConfigDict(frozen=True)


def extract_complexity(
    mcts: MCTSFindings,
    stockfish: StockfishResult | None,
) -> ComplexityFindings:
    """Derive position practical-complexity signals from MCTS + (optional) Stockfish findings.

    Pure function — no engine calls. The handler runs ``extract_mcts`` /
    ``extract_stockfish_eval`` and passes the results here.

    Args:
        mcts: MCTS findings (children sorted by visits desc, with per-move Q and
            optional ``trajectory_summary``).
        stockfish: Stockfish findings, or None when Stockfish wasn't run.

    Returns:
        :class:`ComplexityFindings` (frozen).
    """
    children = mcts.children
    best_uci = mcts.bestmove_uci

    # The best move: prefer the one matching bestmove_uci; else the most-visited.
    best_child = next((c for c in children if c.uci == best_uci), None)
    if best_child is None and children:
        best_child = children[0]
    best_move_q = best_child.q if best_child is not None else None

    # Best alternative = highest Q among the OTHER candidates.
    alts = [c for c in children if best_child is None or c.uci != best_child.uci]
    best_alt_q = max((c.q for c in alts), default=None) if alts else None
    q_gap = (best_move_q - best_alt_q) if (best_move_q is not None and best_alt_q is not None) else None

    total = mcts.total_nodes_searched
    best_visit_share = (
        best_child.visits / total if (best_child is not None and total > 0) else None
    )

    # Search difficulty from the best move's trajectory summary (deep mode only).
    ts = best_child.trajectory_summary if best_child is not None else None
    q_range = (ts.q_peak - ts.q_trough) if ts is not None else None
    q_crossed = ts.q_crossed_zero if ts is not None else None
    q_stab = ts.q_stabilized_at_visits if ts is not None else None

    # Stockfish sharpness + agreement.
    sf_root = stockfish.root_eval_cp if stockfish is not None else None
    sf_spread = None
    leela_sf_agree = None
    if stockfish is not None:
        cps = [m.eval_cp for m in stockfish.top_moves if m.eval_cp is not None]
        if len(cps) >= 2:
            sf_spread = max(cps) - min(cps)
        if stockfish.top_moves and best_uci is not None:
            leela_sf_agree = stockfish.top_moves[0].uci == best_uci

    return ComplexityFindings(
        n_candidates=len(children),
        best_move_uci=best_uci,
        best_move_q=best_move_q,
        best_alt_q=best_alt_q,
        q_gap_to_alt=q_gap,
        best_visit_share=best_visit_share,
        sf_root_eval_cp=sf_root,
        sf_eval_spread_cp=sf_spread,
        best_move_q_range=q_range,
        best_move_q_crossed_zero=q_crossed,
        best_move_q_stabilized_at_visits=q_stab,
        leela_sf_agree=leela_sf_agree,
    )
