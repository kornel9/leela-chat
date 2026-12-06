"""Loader for the eval set (``tests/eval/eval_positions.yaml``).

Parses the YAML into validated :class:`~leela_chat.eval.types.EvalPosition`
objects and **fails fast** on a malformed entry (unknown handler, missing or
illegal focal move for a move-handler, invalid FEN) — *before* any engine or
LLM spins up. See ``eval/types.py`` for the shapes and the plan at
`the private planning notes`.
"""
from __future__ import annotations

from pathlib import Path

import chess
import yaml

from leela_chat.eval.types import EvalPosition, GroundTruth

# Handlers that require a focal move (the user asks about a *specific* move).
_MOVE_HANDLERS = {"why_this_move", "did_you_consider"}
_VALID_HANDLERS = {"what_is_leela_seeing", "why_this_move", "did_you_consider"}

# repo_root/leela_chat/eval/positions.py -> repo_root/tests/eval/eval_positions.yaml
DEFAULT_EVAL_PATH = (
    Path(__file__).resolve().parents[2] / "tests" / "eval" / "eval_positions.yaml"
)


def _normalize_or_groups(raw: object) -> list[list[str]]:
    """Normalise a ``must_mention``/``must_not_mention`` field to OR-groups.

    Each element is either a string (a single required phrase → a one-member
    group) or a list of strings (a synonym OR-group). Returns
    ``list[list[str]]`` where any member of an inner list satisfies that group.
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"must_mention/must_not_mention must be a list, got {type(raw).__name__}")
    groups: list[list[str]] = []
    for el in raw:
        if isinstance(el, str):
            groups.append([el])
        elif isinstance(el, list):
            groups.append([str(x) for x in el])
        else:
            raise ValueError(
                f"must_mention/must_not_mention element must be str or list, got {type(el).__name__}"
            )
    return groups


def load_positions(
    path: str | Path = DEFAULT_EVAL_PATH,
    *,
    handler: str | None = None,
    position_id: str | None = None,
    limit: int | None = None,
) -> list[EvalPosition]:
    """Load + validate eval positions.

    Args:
        path: Path to ``eval_positions.yaml``.
        handler: If set, keep only positions for this handler.
        position_id: If set, keep only the position with this id.
        limit: If set, cap the number returned (after filtering).

    Returns:
        Validated :class:`EvalPosition` list.

    Raises:
        ValueError: On a malformed entry (unknown handler, missing/illegal
            focal move for a move-handler, invalid FEN). Fail fast at load,
            before any engine or LLM call.
    """
    path = Path(path)
    raw = yaml.safe_load(path.read_text()) or {}
    entries = raw.get("positions") or []
    out: list[EvalPosition] = []

    for i, e in enumerate(entries):
        pid = e.get("id", f"<entry {i}>")

        h = e.get("handler")
        if h not in _VALID_HANDLERS:
            raise ValueError(f"eval position {pid!r}: unknown handler {h!r}")

        fen = e.get("fen")
        try:
            board = chess.Board(fen)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"eval position {pid!r}: invalid FEN {fen!r}: {exc}") from exc

        move_san = e.get("move")
        if h in _MOVE_HANDLERS:
            if not move_san:
                raise ValueError(
                    f"eval position {pid!r}: handler {h!r} requires a `move` (SAN focal move)"
                )
            try:
                board.parse_san(move_san)  # legal-on-FEN check; fail fast pre-engine
            except ValueError as exc:
                raise ValueError(
                    f"eval position {pid!r}: focal move {move_san!r} is illegal on the FEN: {exc}"
                ) from exc

        gt_raw = e.get("ground_truth") or {}
        gt = GroundTruth(
            best_move_san=gt_raw.get("best_move_san"),
            reasoning_tags=list(gt_raw.get("reasoning_tags") or []),
            must_mention=_normalize_or_groups(gt_raw.get("must_mention")),
            must_not_mention=_normalize_or_groups(gt_raw.get("must_not_mention")),
            judge_rubric=gt_raw.get("judge_rubric"),
        )

        out.append(EvalPosition(
            id=e["id"],
            fen=fen,
            handler=h,  # type: ignore[arg-type]  # validated against _VALID_HANDLERS above
            question=e.get("question", ""),
            move_san=move_san,
            ground_truth=gt,
            tags=list(e.get("tags") or []),
            added=str(e.get("added", "")),
            author=e.get("author"),
            notes=e.get("notes"),
        ))

    if handler is not None:
        out = [p for p in out if p.handler == handler]
    if position_id is not None:
        out = [p for p in out if p.id == position_id]
    if limit is not None:
        out = out[:limit]
    return out
