"""Engine signals computed ONCE per position, feeding all [E] concept labels.

The [E] reasoning-bound concepts (initiative, compensation, fortress, critical,
divergence, zugzwang) all need engine output. Computing it per-concept would
re-run the engines N times per position; instead ``compute_engine_signals``
runs the cold Lc0 + Stockfish passes ONCE (ADR-0016 cold regime, ADR-0026
config) and packs the results into a frozen ``EngineSignals``. Each [E]
predicate is then a PURE function of ``(board, EngineSignals)`` — efficient and
unit-testable with a hand-built fixture (no engine).

All eval fields are SIDE-TO-MOVE-RELATIVE (positive = good for the side to move)
so the labels are side-relative per ADR-0027 / brief §4b.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import chess
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # pragma: no cover
    from leela_chat.engine.lc0_engine import Lc0Engine
    from leela_chat.extractors.network_inference import WDL

_PIECE_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
                 chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}


class EngineSignals(BaseModel):
    """Cold-engine signals for one position, side-to-move-relative."""

    side_to_move: str
    material_balance: int = Field(
        ..., description="STM piece-value sum minus opponent's (+ = STM ahead).",
    )
    side_forcing_count: int = Field(..., description="STM legal checks+captures.")
    opp_forcing_count: int = Field(..., description="Opponent legal checks+captures (after a null move).")

    policy_top_uci: str | None = None
    policy_ranked_ucis: tuple[str, ...] = Field(
        default_factory=tuple, description="Policy candidates, best-first (for rank lookups).",
    )
    mcts_bestmove_uci: str | None = None

    sf_best_uci: str | None = None
    sf_eval_cp: int | None = Field(default=None, description="Root eval, STM POV (+ = STM better).")
    sf_eval_deep_cp: int | None = Field(default=None, description="Deeper-depth root eval, STM POV (fortress stability).")
    sf_multipv_cp: tuple[tuple[str, int], ...] = Field(
        default_factory=tuple, description="(uci, cp STM POV) for the top lines, best-first.",
    )
    null_move_eval_cp: int | None = Field(
        default=None, description="Eval after the STM passes (null move), STM POV; None if in check.",
    )
    wdl_white_wins: float | None = None
    wdl_draw: float | None = None
    wdl_black_wins: float | None = None

    puzzle_themes: tuple[str, ...] = Field(default_factory=tuple)

    model_config = ConfigDict(frozen=True)

    def policy_rank(self, uci: str | None) -> int | None:
        """1-based policy rank of ``uci`` (None if absent)."""
        if uci is None or uci not in self.policy_ranked_ucis:
            return None
        return self.policy_ranked_ucis.index(uci) + 1


def material_balance(board: chess.Board) -> int:
    """STM piece-value sum minus opponent's (+ = STM ahead). Kings excluded."""
    stm = board.turn
    bal = 0
    for sq, piece in board.piece_map().items():
        v = _PIECE_VALUES[piece.piece_type]
        bal += v if piece.color == stm else -v
    return bal


def count_forcing_moves(board: chess.Board) -> int:
    """Legal checks + captures for the side to move (a cheap forcing proxy)."""
    n = 0
    for mv in board.legal_moves:
        if board.is_capture(mv) or board.gives_check(mv):
            n += 1
    return n


def _opp_forcing_moves(board: chess.Board) -> int:
    """Opponent's checks+captures, via a null move (0 when STM is in check —
    a null move is illegal there, so the opponent's count is left at 0)."""
    if board.is_check():
        return 0
    b = board.copy(stack=False)
    b.push(chess.Move.null())
    return count_forcing_moves(b)


def compute_engine_signals(
    board: chess.Board,
    *,
    model: object | None = None,
    lc0: "Lc0Engine | None" = None,
    stockfish: "chess.engine.SimpleEngine | None" = None,
    sf_depth: int = 18,
    sf_deep_depth: int = 26,
    sf_multipv: int = 3,
    mcts_nodes: int = 50_000,
    policy_top_n: int = 16,
    puzzle_themes: tuple[str, ...] = (),
) -> EngineSignals:
    """Run the cold Lc0 + Stockfish passes once; pack into EngineSignals.

    Pod-side (needs real engines). Reuses the existing extractors so the cold
    regime + ADR-0026 config are honored. The PURE helpers above (material,
    forcing) are computed regardless; engine fields stay None when an engine
    is absent.
    """
    from leela_chat.extractors.mcts import extract_mcts
    from leela_chat.extractors.network_inference import extract_network_inference
    from leela_chat.extractors.stockfish import extract_stockfish_eval

    stm_sign = 1 if board.turn == chess.WHITE else -1

    policy_ranked: tuple[str, ...] = ()
    policy_top: str | None = None
    wdl_w = wdl_d = wdl_b = None
    if model is not None:
        # Policy ranking + WDL come from the BT4 forward pass (not the lc0
        # engine). Divergence reads policy_rank; compensation/fortress may read
        # WDL. Cheap (single forward pass).
        nw = extract_network_inference(board, model=model, top_n=policy_top_n)
        policy_ranked = tuple(m.uci for m in nw.top_moves)
        policy_top = policy_ranked[0] if policy_ranked else None
        wdl_w, wdl_d, wdl_b = nw.wdl.white_wins, nw.wdl.draw, nw.wdl.black_wins

    mcts_best: str | None = None
    if lc0 is not None:
        mcts = extract_mcts(board, engine=lc0, nodes=mcts_nodes, game=object())
        mcts_best = mcts.bestmove_uci

    sf_best = None
    sf_cp = sf_deep_cp = None
    sf_lines: tuple[tuple[str, int], ...] = ()
    null_cp = None
    if stockfish is not None:
        sf = extract_stockfish_eval(board, engine=stockfish, depth=sf_depth, top_n=sf_multipv)
        sf_best = sf.top_moves[0].uci if sf.top_moves else None
        if sf.root_eval_cp is not None:
            sf_cp = stm_sign * sf.root_eval_cp
        sf_lines = tuple(
            (m.uci, stm_sign * m.eval_cp) for m in sf.top_moves if m.eval_cp is not None
        )
        deep = extract_stockfish_eval(board, engine=stockfish, depth=sf_deep_depth, top_n=1)
        if deep.root_eval_cp is not None:
            sf_deep_cp = stm_sign * deep.root_eval_cp
        if not board.is_check():
            b = board.copy(stack=False)
            b.push(chess.Move.null())
            nm = extract_stockfish_eval(b, engine=stockfish, depth=sf_depth, top_n=1)
            # root_eval_cp is WHITE POV (turn-independent — same convention as
            # the main eval), so convert to STM POV with stm_sign ONLY. (An
            # earlier draft double-negated, making "passing" look great and
            # spuriously firing zugzwang in sharp middlegames — caught by the
            # Stage-1b real-engine sanity run.)
            if nm.root_eval_cp is not None:
                null_cp = stm_sign * nm.root_eval_cp

    return EngineSignals(
        side_to_move="white" if board.turn == chess.WHITE else "black",
        material_balance=material_balance(board),
        side_forcing_count=count_forcing_moves(board),
        opp_forcing_count=_opp_forcing_moves(board),
        policy_top_uci=policy_top,
        policy_ranked_ucis=policy_ranked,
        mcts_bestmove_uci=mcts_best,
        sf_best_uci=sf_best,
        sf_eval_cp=sf_cp,
        sf_eval_deep_cp=sf_deep_cp,
        sf_multipv_cp=sf_lines,
        null_move_eval_cp=null_cp,
        wdl_white_wins=wdl_w, wdl_draw=wdl_d, wdl_black_wins=wdl_b,
        puzzle_themes=puzzle_themes,
    )
