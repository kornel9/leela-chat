"""Look-ahead dataset builder (no GPU).

Selects Lichess puzzles whose solution is a forced/unambiguous line of at least
3 plies, then emits one example per puzzle:

- ``fen``           — the to-move puzzle FEN (the position the network sees).
- ``target_square`` — the *target square* of the solver's 2-ply-ahead move
  (``Moves[2]``), as a BT4 side-to-move-relative board index in ``{0..63}``.
- ``line``          — the full UCI solution line (``Moves``), space-joined, for
  debugging / auditing.

This mirrors leela-interp's ``scripts/probing.py:collect_data`` "target"
prediction target: ``y = principal_variation[2][2:4]`` (the 3rd move's target
square), encoded via ``board.sq2idx`` with the puzzle's side-to-move turn.

**Square indexing (board-encoding match, KF #2).** BT4's residual stream is
indexed in a *side-to-move-relative* orientation — when it's Black to move, the
board is flipped so the mover's back rank is rank 1. We reproduce leela-interp's
``sq2idx(sq, turn)`` exactly so the label aligns with the residual position the
probe reads. The function is a 7-line pure transform; we vendor a local copy
(``_sq2idx``) so the dataset build has no heavy ``transformer_lens`` import, and
assert it agrees with the vendored network copy when that import is available.

Why ``Moves[2]`` is the label: per ``lichess_puzzle_db`` the current Lichess
convention is ``Moves[0]`` = solver's first move, ``Moves[1]`` = opponent reply,
``Moves[2]`` = solver's SECOND move = the 2-ply-ahead move Jenner predicts. A
"≥3-ply forced line" therefore requires at least 3 UCI tokens AND every
solver move being the unique solution ("all player moves of the solution are
'only moves'", per the Lichess docs — so puzzle solution lines are forced by
construction; we additionally require the line to be long enough and legal).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Sequence

import chess
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.eval.lichess_puzzle_db import puzzle_start_fen

_LETTERS = {letter: i for i, letter in enumerate("abcdefgh")}


def _sq2idx(sq: str, turn: bool) -> int:
    """Side-to-move-relative square index, 0-63 (leela-interp / BT4 convention).

    Local copy of ``leela_chat._vendor.transformer_lens.components.leela_features.sq2idx``
    (and leela-interp's identical ``core/utils.sq2idx``). Kept local so dataset
    building doesn't import ``transformer_lens``. Verified against the vendored
    copy by :func:`_assert_sq2idx_matches_vendor` (best-effort) and by unit test.

    Args:
        sq: Algebraic square name, e.g. ``"e4"``.
        turn: ``True`` for White to move, ``False`` for Black to move. When
            Black is to move the rank is mirrored (``9 - rank``) so the mover's
            side is always "at the bottom", matching BT4's input orientation.

    Returns:
        Board index in ``{0..63}``.
    """
    file, row = sq[0], sq[1]
    file_idx = _LETTERS[file]
    rank = int(row)
    if not turn:
        rank = 9 - rank
    return (rank - 1) * 8 + file_idx


def _target_square_name(uci: str) -> str:
    """Return the target (destination) square of a UCI move, e.g. ``e2e4`` -> ``e4``."""
    return uci[2:4]


class LookaheadExample(BaseModel):
    """One look-ahead training example.

    ``target_square`` is in BT4 side-to-move-relative indexing (0-63), computed
    from the puzzle FEN's side to move — NOT absolute a1=0 indexing.
    """

    fen: str = Field(..., description=(
        "Puzzle-start FEN (post-setup; the position BT4 sees, SOLVER to move)."
    ))
    target_square: int = Field(
        ..., ge=0, le=63,
        description=(
            "Target square of the solver's 2-ply-ahead move (solution[2]), "
            "BT4 stm-relative index in the SOLVER's orientation."
        ),
    )
    line: str = Field(..., description=(
        "UCI solution line from the puzzle start (solver at even indices), space-joined."
    ))
    puzzle_id: str | None = Field(
        default=None, description="Lichess puzzle id, for auditing."
    )
    rating: int | None = Field(default=None, description="Lichess puzzle rating.")

    model_config = ConfigDict(frozen=True)


def _line_is_forced_and_legal(fen: str, moves: Sequence[str], min_plies: int) -> bool:
    """True iff the line has >= min_plies moves and every move is legal in sequence.

    The Lichess puzzle solution is forced by construction ("only moves"); this
    additionally guards against (a) too-short lines (< min_plies, so there is no
    2-ply-ahead solver move at ``Moves[2]``), and (b) any data-drift row where a
    move doesn't actually parse / play on the running board. We replay the whole
    line on a board copy; if any move is illegal we reject the puzzle.

    Args:
        fen: Puzzle FEN (solver to move).
        moves: UCI tokens of the solution line.
        min_plies: Minimum number of plies required (>= 3 to have a Moves[2]).

    Returns:
        ``True`` iff the line is long enough and fully legal when replayed.
    """
    if len(moves) < min_plies:
        return False
    try:
        board = chess.Board(fen)
        for uci in moves:
            move = chess.Move.from_uci(uci)
            if move not in board.legal_moves:
                return False
            board.push(move)
    except (ValueError, IndexError):
        return False
    return True


def build_lookahead_dataset(
    puzzles: Iterable[dict],
    *,
    min_plies: int = 3,
    target_move_index: int = 2,
) -> list[LookaheadExample]:
    """Build look-ahead examples from puzzle rows.

    Args:
        puzzles: Iterable of dicts each with at least ``FEN`` and the full UCI
            ``Moves`` string (e.g. rows from a corpus read; NOTE the
            ``sample_by_theme`` rows only carry ``solver_first_uci`` not the full
            ``Moves`` line, so the pod entry point reads the corpus directly to
            get full lines — see ``scripts/fleet_lookahead_probe.py``).
            Optional ``PuzzleId`` / ``Rating`` are carried through for auditing.
        min_plies: Minimum solution-line length in plies (default 3, the minimum
            to have a ``Moves[2]`` 2-ply-ahead solver move).
        target_move_index: Index into the moves list whose *target square* is the
            label. Default 2 = the solver's 2-ply-ahead move (Jenner's target).

    Returns:
        List of :class:`LookaheadExample`. Puzzles whose line is too short,
        malformed, or illegal-on-replay are skipped (logged at DEBUG).
    """
    examples: list[LookaheadExample] = []
    skipped = 0
    for rec in puzzles:
        fen = rec.get("FEN")
        moves_str = rec.get("Moves")
        if not fen or not moves_str:
            skipped += 1
            continue
        moves = moves_str.split()
        # NORMALIZE to the puzzle-start frame (2026-07-02 convention fix):
        # raw corpus rows are (pre-setup FEN, setup+solution Moves) — the
        # raw FEN's side-to-move is the OPPONENT and the solver's moves sit
        # at ODD raw indices. Apply the setup move so that `fen` is the
        # position the solver faces and `moves` is the solution line with
        # the solver at EVEN indices — making `target_move_index=2` truly
        # "the solver's 2-ply-ahead move" (Jenner's target) and `turn` the
        # solver's color. (Before this fix the probe's target was the
        # opponent's reply read from the pre-setup position in the wrong
        # side's frame — see PHASE_NOTES 2026-07-02.)
        try:
            fen = puzzle_start_fen(fen, moves_str)
        except ValueError:
            skipped += 1
            continue
        moves = moves[1:]
        if not _line_is_forced_and_legal(fen, moves, min_plies):
            skipped += 1
            continue
        try:
            board = chess.Board(fen)
        except ValueError:
            skipped += 1
            continue
        turn = board.turn  # True = White to move (the SOLVER's color)
        target_uci = moves[target_move_index]
        target_sq_name = _target_square_name(target_uci)
        try:
            target_square = _sq2idx(target_sq_name, turn)
        except (KeyError, ValueError):
            skipped += 1
            continue
        examples.append(
            LookaheadExample(
                fen=fen,
                target_square=target_square,
                line=" ".join(moves),
                puzzle_id=rec.get("PuzzleId"),
                rating=rec.get("Rating"),
            )
        )
    if skipped:
        logger.debug(
            f"build_lookahead_dataset: kept {len(examples)}, "
            f"skipped {skipped} (short/malformed/illegal lines)"
        )
    return examples


def write_jsonl(examples: Iterable[LookaheadExample], path: str | Path) -> int:
    """Write examples as JSONL ({fen, target_square, line, ...} per line).

    Args:
        examples: Iterable of :class:`LookaheadExample`.
        path: Output path. Parent dirs are created.

    Returns:
        Number of lines written.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with p.open("w", encoding="utf-8") as f:
        for ex in examples:
            f.write(json.dumps(ex.model_dump(exclude_none=True)) + "\n")
            n += 1
    logger.info(f"write_jsonl: wrote {n} examples to {p}")
    return n


def read_jsonl(path: str | Path) -> list[LookaheadExample]:
    """Read a JSONL look-ahead dataset back into :class:`LookaheadExample`s.

    Args:
        path: Path to a JSONL file produced by :func:`write_jsonl`.

    Returns:
        List of parsed examples.
    """
    out: list[LookaheadExample] = []
    with Path(path).open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            out.append(LookaheadExample.model_validate_json(line))
    return out


def _assert_sq2idx_matches_vendor() -> bool:
    """Best-effort check that the local ``_sq2idx`` matches the vendored network copy.

    Imports the vendored ``transformer_lens`` ``sq2idx`` and asserts agreement on
    all 64 squares for both turns. Returns ``True`` if the import succeeds and
    they agree; ``False`` if the vendored copy can't be imported (e.g. locally
    without the BT4 stack). Raises ``AssertionError`` on a real mismatch.
    """
    try:
        from leela_chat import _vendor  # noqa: F401
        from transformer_lens.components.leela_features import sq2idx as vendor_sq2idx
    except Exception:  # pragma: no cover - import-availability dependent
        return False
    for file in "abcdefgh":
        for rank in range(1, 9):
            sq = f"{file}{rank}"
            for turn in (True, False):
                assert _sq2idx(sq, turn) == vendor_sq2idx(sq, turn), (
                    f"sq2idx mismatch at {sq} turn={turn}: "
                    f"{_sq2idx(sq, turn)} != {vendor_sq2idx(sq, turn)}"
                )
    return True
