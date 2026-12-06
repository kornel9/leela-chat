"""Handler: why_is_my_move_wrong (the differential — Track A, MCTS-only).

The user proposes a move; the handler diffs it against Leela's actual choice and
assembles the findings for the LLM to explain *why Leela disagrees* (or to confirm
the move when Leela agrees). Same engine pipeline as ``why_this_move`` (policy net +
Stockfish + MCTS) but framed as a **two-move comparison**, plus the practical-
complexity signal (``extract_complexity``) so the prose can say not just "Leela
prefers X" but "and here's how much sharper/simpler the position is."

This is the MCTS-only differential (migration Phase E's near-term floor): no SAEs,
no feature attribution. Every fact traces to a number from the policy net, MCTS, or
Stockfish.

Per docs/ENGINEERING_RULES.md §3 architecture invariants:
- Handlers orchestrate extractors and assemble JSON for the LLM.
- Handlers do not contain chess logic (the extractors do).
- Handlers do not call the LLM directly (the translation layer does).

Design choices (Track A2):
- A shared ``MoveAssessment`` sub-model holds each move's per-source stats so the
  user-move and Leela-best callouts are symmetric (the prompt diffs two identical
  shapes). This is the reuse ``why_this_move`` deferred (its module docstring notes
  "no shared module across handlers yet — premature"); the differential makes the
  reuse real, so it lives here next to the handler that needs it.
- ``eval_gap_cp`` / ``q_gap`` are signed to the SIDE TO MOVE (>=0 = the user's move
  is worse), pre-computed so the prompt cites the gap without re-deriving sign.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Literal

import chess
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.complexity import ComplexityFindings, extract_complexity
from leela_chat.extractors.material_delta import (
    MaterialDelta,
    extract_material_delta,
)
from leela_chat.extractors.mcts import extract_mcts
from leela_chat.extractors.adaptive_multipv import select_reported_children
from leela_chat.extractors.mcts_parser import MCTSChild, MCTSFindings
from leela_chat.extractors.mcts_trajectory import extract_mcts_trajectory
from leela_chat.extractors.pv_consequences import (
    PVConsequences,
    extract_pv_consequences,
)
from leela_chat.extractors.network_confidence import (
    NetworkConfidence,
    compute_network_confidence,
)
from leela_chat.extractors.network_inference import (
    MoveCandidate,
    WDL,
    extract_network_inference,
)
from leela_chat.extractors.stockfish import (
    SF_DEPTH_DEEP,
    SF_DEPTH_QUICK,
    SF_TOP_N_DEEP,
    SF_TOP_N_QUICK,
)
from leela_chat.extractors.stockfish import (
    StockfishMoveCandidate,
    StockfishResult,
    extract_stockfish_eval,
)
from leela_chat.handlers import Mode

if TYPE_CHECKING:
    import chess.engine
    from transformer_lens import HookedTransformer

    from leela_chat.engine.lc0_engine import Lc0Engine

# leela_chat/llm/prompts/why_is_my_move_wrong/v1.md
# v1 → v2 (2026-06-13, Chunk 7e / away Part 2): network_confidence
# findings field + words-first citation section (same pattern as
# what_is_leela_seeing v7/v10). Rollback = revert to 1. Per docs/ENGINEERING_RULES.md
# §3: v1.md retained.
# v2 → v3 (2026-06-13, Chunk 7k.3 / away Part 5): user/leela move
# material-delta fields + citation section ("trades a rook for a
# knight and can be retaken by two pieces" — counts, never exchange
# verdicts). Rollback = revert to 2. v2.md retained.
# v3 → v4 (2026-06-13, Chunk 7l.3 / away Part 6): refutation_consequences
# field — the mechanical 'point of the line' (material swing, capture
# sequence, hanging-at-end, terminal check). The coach clause KF's
# review asked for. Rollback = revert to 3. v3.md retained.
PROMPT_VERSION = 4
HANDLER_NAME = "why_is_my_move_wrong"

# Wide enough that both the user's move and Leela's pick land in the candidate lists.
MCTS_TOP_N_FOR_LLM = 10


class MoveAssessment(BaseModel):
    """One move's stats across the three sources — the unit the differential diffs.

    All per-source fields are None when that source didn't surface the move (policy
    outside top-N, MCTS never expanded it, Stockfish outside its multipv). Ranks are
    1-based.
    """

    uci: str = Field(..., description="Move in UCI.")
    san: str = Field(..., description="Move in SAN (from the root board).")

    mcts_child: MCTSChild | None = Field(
        ..., description="Raw MCTS stats (visits, Q, prior, pv) or None if unexpanded.",
    )
    mcts_rank_by_visits: int | None = Field(
        ..., description="1-based rank among MCTS candidates by visits, or None.",
    )
    policy_pct: float | None = Field(
        ..., description="Policy-net weight (percent) or None if outside top-N.",
    )
    policy_rank: int | None = Field(..., description="1-based policy rank, or None.")
    stockfish_candidate: StockfishMoveCandidate | None = Field(
        ..., description="Stockfish's line for this move, or None if outside its multipv.",
    )
    stockfish_rank: int | None = Field(..., description="1-based Stockfish rank, or None.")

    model_config = ConfigDict(frozen=True)


class WhyIsMyMoveWrongFindings(BaseModel):
    """Findings JSON for the differential handler."""

    fen: str
    side_to_move: Literal["white", "black"]
    eval_cp: int = Field(..., description="Leela policy-net eval at root (cp, White POV).")
    wdl: WDL
    moves_left_estimate: float = Field(..., ge=0.0)
    network_confidence: NetworkConfidence | None = Field(
        default=None,
        description=(
            "Chunk 7e — forward-pass confidence meta-signals (normalized "
            "policy entropy, top policy %, draw %, decisiveness points). "
            "Raw values only; no percentile claims."
        ),
    )

    user_move_material: MaterialDelta | None = Field(
        default=None,
        description=(
            "Chunk 7k.3 — mechanical material facts of the user's move "
            "(captures what, can it be retaken — counts, not evaluation)."
        ),
    )
    leela_move_material: MaterialDelta | None = Field(
        default=None,
        description="Chunk 7k.3 — same facts for Leela's choice.",
    )
    user_move: MoveAssessment = Field(..., description="The move the user asked about.")
    leela_best: MoveAssessment = Field(..., description="Leela's actual choice (MCTS bestmove or policy top-1).")
    agree: bool = Field(..., description="True iff the user's move IS Leela's choice (then there's no disagreement).")

    # The differential, pre-signed to the side to move (>= 0 means the user's move is worse).
    eval_gap_cp: int | None = Field(
        ...,
        description=(
            "Stockfish eval lost by the user's move vs Leela's, in cp from the SIDE-TO-MOVE's "
            "perspective (>=0 = user's move is worse). None if either move lacks a cp eval."
        ),
    )
    q_gap: float | None = Field(
        ...,
        description=(
            "MCTS Q advantage of Leela's move over the user's (side-to-move perspective; "
            ">=0 = user's move is worse). None if either move wasn't expanded."
        ),
    )
    refutation_pv_san: list[str] = Field(
        default_factory=list,
        description=(
            "The line that makes the user's move worse — Stockfish's PV after the user's move "
            "(begins with the user's move). Empty if Stockfish didn't surface the move."
        ),
    )

    refutation_consequences: PVConsequences | None = Field(
        default=None,
        description=(
            "Chunk 7l.3 — what the refutation line mechanically "
            "accomplishes: net material swing (signed to the side to "
            "move), capture sequence, pieces left hanging at line end, "
            "terminal check. The grounded 'point of the line'."
        ),
    )
    complexity: ComplexityFindings = Field(
        ..., description="Practical-complexity / sharpness of the position (MCTS + Stockfish).",
    )
    top_moves: list[MoveCandidate] = Field(..., description="Policy top-N for context.")
    stockfish: StockfishResult
    mcts: MCTSFindings | None = Field(..., description="MCTS findings (truncated children), or None.")

    model_config = ConfigDict(frozen=True)


def _assess(
    move_uci: str,
    move_san: str,
    *,
    policy: list[MoveCandidate],
    mcts: MCTSFindings | None,
    stockfish: StockfishResult,
) -> MoveAssessment:
    """Collect a move's per-source stats into a MoveAssessment."""
    policy_pct = policy_rank = None
    for i, m in enumerate(policy, start=1):
        if m.uci == move_uci:
            policy_pct, policy_rank = m.policy_pct, i
            break

    mcts_child = mcts_rank = None
    if mcts is not None:
        for i, c in enumerate(mcts.children, start=1):
            if c.uci == move_uci:
                mcts_child, mcts_rank = c, i
                break

    sf_candidate = sf_rank = None
    for i, c in enumerate(stockfish.top_moves, start=1):
        if c.uci == move_uci:
            sf_candidate, sf_rank = c, i
            break

    return MoveAssessment(
        uci=move_uci, san=move_san,
        mcts_child=mcts_child, mcts_rank_by_visits=mcts_rank,
        policy_pct=policy_pct, policy_rank=policy_rank,
        stockfish_candidate=sf_candidate, stockfish_rank=sf_rank,
    )


def _eval_gap_cp(white_to_move: bool, best: MoveAssessment, user: MoveAssessment) -> int | None:
    """Stockfish cp lost by the user's move vs the best, signed to the side to move (>=0 worse)."""
    if best.stockfish_candidate is None or user.stockfish_candidate is None:
        return None
    b, u = best.stockfish_candidate.eval_cp, user.stockfish_candidate.eval_cp
    if b is None or u is None:
        return None  # mate scores — out of scope for the cp gap (prompt reads mate_in directly)
    # eval_cp is White POV after the move. White wants higher, Black wants lower.
    return (b - u) if white_to_move else (u - b)


def handle_why_is_my_move_wrong(
    board: chess.Board,
    user_move: chess.Move,
    *,
    model: "HookedTransformer",
    stockfish_engine: "chess.engine.SimpleEngine",
    lc0_engine: "Lc0Engine | None" = None,
    top_n: int = 10,
    stockfish_depth: int | None = None,
    stockfish_top_n: int | None = None,
    mcts_nodes: int = 10000,
    mode: Mode = "quick",
) -> WhyIsMyMoveWrongFindings:
    """Build the findings JSON diffing the user's move against Leela's choice.

    Args:
        board: Position to assess.
        user_move: The move the user is asking about. Must be legal on ``board``.
        model: BT4 HookedTransformer (caller-managed).
        stockfish_engine: Live Stockfish engine.
        lc0_engine: Optional live Lc0 engine for MCTS. None → MCTS fields are None and the
            differential falls back to policy + Stockfish (eval_gap_cp still works; q_gap is None).
        top_n / stockfish_depth / stockfish_top_n / mcts_nodes: extractor knobs.
        mode: ``"quick"`` (snapshot MCTS) or ``"deep"`` (trajectory MCTS so the complexity
            extractor gets q-dynamics). MCTS-only — no layer-emergence in either mode.

    Returns:
        :class:`WhyIsMyMoveWrongFindings`.
    """
    if user_move not in board.legal_moves:
        raise ValueError(
            f"Move {user_move.uci()} is not legal on FEN {board.fen()}. "
            "Caller must validate move legality before calling the handler."
        )

    user_uci = user_move.uci()
    user_san = board.san(user_move)

    # 7f: per-mode Stockfish defaults (deep = super-GM config, ADR-0026).
    if stockfish_depth is None:
        stockfish_depth = SF_DEPTH_DEEP if mode == "deep" else SF_DEPTH_QUICK
    if stockfish_top_n is None:
        stockfish_top_n = SF_TOP_N_DEEP if mode == "deep" else SF_TOP_N_QUICK

    leela = extract_network_inference(board, model=model, top_n=top_n)

    with ThreadPoolExecutor(max_workers=2) as ex:
        sf_future = ex.submit(
            extract_stockfish_eval, board,
            engine=stockfish_engine, depth=stockfish_depth, top_n=stockfish_top_n,
        )
        mcts_future = None
        if lc0_engine is not None:
            if mode == "deep":
                # 7d Step 5.B (ADR-0016): trajectory pass runs COLD via a
                # fresh object() sentinel (complexity reads q_range etc.
                # from the trajectory); quick-mode snapshot stays warm.
                mcts_future = ex.submit(
                    extract_mcts_trajectory, board, engine=lc0_engine, max_nodes=mcts_nodes, multipv=5,
                    game=object(),
                )
            else:
                mcts_future = ex.submit(extract_mcts, board, engine=lc0_engine, nodes=mcts_nodes)

    sf = sf_future.result()
    full_mcts = mcts_future.result() if mcts_future is not None else None

    # Leela's choice: MCTS bestmove when MCTS ran, else policy top-1.
    if full_mcts is not None and full_mcts.bestmove_uci is not None:
        best_uci = full_mcts.bestmove_uci
    elif leela.top_moves:
        best_uci = leela.top_moves[0].uci
    else:
        best_uci = user_uci  # terminal/degenerate — shouldn't happen if user_move legal
    best_san = board.san(chess.Move.from_uci(best_uci)) if best_uci else user_san

    user_assessment = _assess(user_uci, user_san, policy=leela.top_moves, mcts=full_mcts, stockfish=sf)
    leela_assessment = _assess(best_uci, best_san, policy=leela.top_moves, mcts=full_mcts, stockfish=sf)
    agree = best_uci == user_uci

    eval_gap = _eval_gap_cp(board.turn == chess.WHITE, leela_assessment, user_assessment)
    q_gap = None
    if leela_assessment.mcts_child is not None and user_assessment.mcts_child is not None:
        q_gap = leela_assessment.mcts_child.q - user_assessment.mcts_child.q
    refutation = list(user_assessment.stockfish_candidate.pv_san) if user_assessment.stockfish_candidate else []

    complexity = extract_complexity(full_mcts, sf) if full_mcts is not None else None
    if complexity is None:
        # No MCTS → a minimal complexity from Stockfish alone (decisiveness fields None).
        complexity = extract_complexity(
            MCTSFindings(total_nodes_searched=0, bestmove_uci=best_uci, bestmove_san=best_san,
                         children=[], root_stats=None, search_complete=False),
            sf,
        )

    mcts_truncated = None
    if full_mcts is not None:
        mcts_truncated = full_mcts.model_copy(
            update={"children": select_reported_children(
                full_mcts.children,
                total_nodes_searched=full_mcts.total_nodes_searched,
                top_n=MCTS_TOP_N_FOR_LLM,
            )},
        )

    return WhyIsMyMoveWrongFindings(
        fen=leela.fen,
        side_to_move=leela.side_to_move,
        eval_cp=leela.eval_cp,
        wdl=leela.wdl,
        moves_left_estimate=leela.moves_left_estimate,
        network_confidence=compute_network_confidence(leela),
        user_move_material=extract_material_delta(board, user_move),
        leela_move_material=(
            extract_material_delta(board, chess.Move.from_uci(best_uci))
            if best_uci else None
        ),
        user_move=user_assessment,
        leela_best=leela_assessment,
        agree=agree,
        eval_gap_cp=eval_gap,
        q_gap=q_gap,
        refutation_pv_san=refutation,
        refutation_consequences=(
            extract_pv_consequences(board, refutation, source_field="refutation_pv_san")
            if refutation else None
        ),
        complexity=complexity,
        top_moves=leela.top_moves,
        stockfish=sf,
        mcts=mcts_truncated,
    )


def templated_fallback(findings: WhyIsMyMoveWrongFindings) -> str:
    """Mechanical rendering for when LLM validation fails twice (CLAUDE §2 Rule 2).

    Grounded by construction — every number traces to the findings model.
    """
    u, b = findings.user_move, findings.leela_best
    if findings.agree:
        head = f"Your move {u.san} IS Leela's choice — no disagreement."
    else:
        gap_bits = []
        if findings.eval_gap_cp is not None:
            gap_bits.append(f"{findings.eval_gap_cp} cp by Stockfish")
        if findings.q_gap is not None:
            gap_bits.append(f"{findings.q_gap:+.2f} Q by MCTS")
        gap = (" (worse by " + ", ".join(gap_bits) + ")") if gap_bits else ""
        head = f"Leela prefers {b.san} over your {u.san}{gap}."

    def _src(m: MoveAssessment) -> str:
        parts = []
        if m.mcts_child is not None:
            parts.append(f"MCTS N={m.mcts_child.visits}, Q={m.mcts_child.q:+.2f} (rank {m.mcts_rank_by_visits})")
        if m.policy_rank is not None:
            parts.append(f"policy {m.policy_pct:.1f}% (rank {m.policy_rank})")
        if m.stockfish_candidate is not None and m.stockfish_candidate.eval_cp is not None:
            parts.append(f"SF {m.stockfish_candidate.eval_cp:+d} cp (rank {m.stockfish_rank})")
        return "; ".join(parts) if parts else "not surfaced by any source"

    refutation = ""
    if not findings.agree and findings.refutation_pv_san:
        refutation = " Line after your move: " + " ".join(findings.refutation_pv_san) + "."

    c = findings.complexity
    sharp = ""
    if c.sf_eval_spread_cp is not None:
        sharp = f" Position sharpness: Stockfish top moves span {c.sf_eval_spread_cp} cp."

    return (
        f"{head} "
        f"Your move {u.san} — {_src(u)}. "
        f"Leela's {b.san} — {_src(b)}.{refutation}"
        f"{sharp} "
        f"Eval (policy net): {findings.eval_cp:+d} cp; side to move {findings.side_to_move}."
    )
