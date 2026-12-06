"""Lichess Puzzle DB sampling API.

The Lichess Puzzles Open Database (~5M puzzles, free, legal, available
at ``https://database.lichess.org/lichess_db_puzzle.csv.zst``) is the
project's primary external corpus for:

- The Chunk 6.8 smoke battery (stratified ~20-position sample for
  validation-coverage / regression / operational checks).
- Phase 3 probe-training data (themes are pre-labeled concept tags;
  ``fork`` / ``pin`` / ``discoveredAttack`` / ``endgame`` etc. are
  concept labels delivered for free at scale).
- Phase 4 SAE training data (position-activation pairs at scale).
- Phase 6+ counterfactual experiments (theme-stratified sampling).

This module is the canonical sampling layer. The corpus itself lives on
the network volume at ``/workspace/lichess_puzzle_db/`` (see
``leela_chat/scripts/download_lichess_puzzles.py`` for the
download + parse + integrity-check pipeline).

Schema of the parsed Parquet (matches the CSV columns):
- ``PuzzleId`` (str)
- ``FEN`` (str) — position from which the solver moves first
- ``Moves`` (str, space-separated UCI) — the FULL solution including
  the opponent's setup move at index 0. **The solver's first move is
  at index 1** (use ``solver_first_uci``).
- ``Rating`` (int)
- ``RatingDeviation`` (int)
- ``Popularity`` (int)
- ``NbPlays`` (int)
- ``Themes`` (list[str] OR space-separated str depending on parse)
- ``GameUrl`` (str)
- ``OpeningTags`` (str | null)

The Lichess docs note that "all player moves of the solution are 'only
moves'" — so at lower ratings (1800-2200) MCTS at 1000 nodes finds the
solution ~95%+ of the time (concordant case). The harder bands
(2600-3000, 3000-3400, 3400+) produce more divergent cases where
``focal_uci != mcts_bestmove_uci`` — those exercise the dual-timescale
framework's most-distinctive prose patterns (search-refutes,
MCTS-rescue).
"""
from __future__ import annotations

import functools
import hashlib
import random
from pathlib import Path
from typing import Any, Iterable, Sequence

import chess
from loguru import logger

# Lazy imports — pyarrow + zstandard only imported when actually used so
# unit tests that build synthetic in-memory tables don't pay the import
# cost (and don't fail if these deps aren't installed locally).


DEFAULT_PARQUET_PATH = Path(
    "/workspace/lichess_puzzle_db/lichess_db_puzzle.parquet"
)
DEFAULT_CSV_PATH = Path(
    "/workspace/lichess_puzzle_db/lichess_db_puzzle.csv"
)
LICHESS_PUZZLE_DB_URL = (
    "https://database.lichess.org/lichess_db_puzzle.csv.zst"
)


# === material-signature filter ============================================


def material_signature(fen: str) -> str:
    """Return a stable string describing the position's material.

    Format: ``<white_pieces>_vs_<black_pieces>``, with pieces sorted
    alphabetically and kings included. Example: ``KNN_vs_K`` is the
    canonical "two-knight endgame" theoretical-draw position that BT4
    doesn't interpret correctly (project-memory endgame-theory gap).

    Args:
        fen: Position in FEN.

    Returns:
        Material signature string. Pieces are upper-case symbols (P, N,
        B, R, Q, K). Both sides always include their king.
    """
    board = chess.Board(fen)
    white_pieces: list[str] = []
    black_pieces: list[str] = []
    for square in chess.SQUARES:
        piece = board.piece_at(square)
        if piece is None:
            continue
        sym = piece.symbol().upper()
        if piece.color == chess.WHITE:
            white_pieces.append(sym)
        else:
            black_pieces.append(sym)
    return "".join(sorted(white_pieces)) + "_vs_" + "".join(sorted(black_pieces))


# === Moves-column parsing =================================================


def setup_uci(moves: str) -> str:
    """Extract the opponent's SETUP move (``Moves[0]``) from the Moves column.

    Per the Lichess Puzzle DB convention (database.lichess.org — unchanged
    since the DB's introduction): ``FEN`` is the position BEFORE the
    opponent's setup move; ``Moves[0]`` is that setup move; the puzzle is
    presented to the solver AFTER applying it; ``Moves[1]`` is the solver's
    first move. Use :func:`puzzle_start_fen` for the position the solver
    actually faces.

    Args:
        moves: The Moves column value (space-separated UCI).

    Returns:
        UCI of the opponent's setup move (``Moves[0]``).

    Raises:
        ValueError: if the Moves string is empty.
    """
    parts = moves.split()
    if not parts:
        raise ValueError(f"Moves column is empty: {moves!r}")
    return parts[0]


def solver_first_uci(moves: str) -> str:
    """Extract the solver's first move (``Moves[1]``) from the Moves column.

    **Convention (empirically re-verified 2026-07-02 on the then-current
    ``lichess_db_puzzle.csv.zst``):** ``FEN`` is the position BEFORE the
    opponent's setup move; ``Moves[0]`` is the opponent's setup;
    ``Moves[1]`` is the solver's first move; the solver's moves are at ODD
    raw indices (1, 3, 5, …). Evidence — a semantic discriminator, not a
    legality check: in a 3,000-row mateIn1 sample, ``Moves[1]`` (after
    applying ``Moves[0]``) is checkmate **3000/3000** and ``Moves[0]`` is
    checkmate **0/3000**; every mateIn1 row has exactly 2 moves and every
    mateIn2 row exactly 4 (setup + solution), impossible under a
    solver-first convention.

    **History of this function (do not re-flip it without a semantic
    test):** the original implementation returned ``Moves[1]``; Chunk 6.8
    (2026-05-21) flipped it to ``Moves[0]`` because ``Moves[1]`` was
    illegal-on-FEN in a pod run — but ILLEGALITY CANNOT DISCRIMINATE the
    conventions: the setup move is also legal on the raw FEN (it is the
    raw FEN's side-to-move making it), while the solver's move is only
    legal AFTER the setup. The 6.8 flip silently made every downstream
    focal move the opponent's setup move. Corrected 2026-07-02 with the
    checkmate discriminator above. If this ever needs re-verification, use
    a SEMANTIC test (mateIn1 ⇒ the returned move mates on
    :func:`puzzle_start_fen`), never a legality test.

    Args:
        moves: The Moves column value (space-separated UCI).

    Returns:
        UCI of the solver's first move (``Moves[1]``).

    Raises:
        ValueError: if the Moves string has fewer than 2 moves (a puzzle
            row without a solution move is malformed under this
            convention).
    """
    parts = moves.split()
    if len(parts) < 2:
        raise ValueError(
            f"Moves column has no solution move (need >= 2, setup + "
            f"solution): {moves!r}"
        )
    return parts[1]


def puzzle_start_fen(fen: str, moves: str) -> str:
    """Return the position the solver actually faces (FEN after the setup).

    Applies ``Moves[0]`` (the opponent's setup move) to the raw ``FEN``.
    The returned FEN's side-to-move is the solver's color, and
    :func:`solver_first_uci` is legal on it.

    Args:
        fen: The raw ``FEN`` column value (pre-setup position).
        moves: The Moves column value (space-separated UCI).

    Returns:
        FEN of the puzzle-start position (post-setup).

    Raises:
        ValueError: if the FEN is invalid or the setup move is illegal on
            it (malformed row).
    """
    board = chess.Board(fen)
    setup = chess.Move.from_uci(setup_uci(moves))
    if setup not in board.legal_moves:
        raise ValueError(
            f"setup move {setup.uci()!r} is not legal on FEN {fen!r}"
        )
    board.push(setup)
    return board.fen()


def themes_to_list(themes_value: Any) -> list[str]:
    """Normalise the Themes column to a list of strings.

    The Themes column may parse as a single space-separated string
    (CSV path) or as a list (Parquet path). This helper accepts either
    and returns a clean list.

    Args:
        themes_value: The Themes column value from the corpus.

    Returns:
        List of theme tags (e.g. ``["fork", "middlegame", "short"]``).
    """
    if themes_value is None:
        return []
    if isinstance(themes_value, str):
        return themes_value.split()
    if isinstance(themes_value, (list, tuple)):
        return [str(t) for t in themes_value]
    return [str(themes_value)]


# === corpus loading =======================================================


@functools.lru_cache(maxsize=2)
def load_corpus(path: Path | str = DEFAULT_PARQUET_PATH):
    """Lazy-load the parsed corpus (Parquet) as a PyArrow Table.

    Cached at module level — subsequent calls return the same table.
    Use ``load_corpus.cache_clear()`` in tests if you need a fresh load.

    Args:
        path: Path to the Parquet file. Defaults to the network-volume
            location set up by ``download_lichess_puzzles.py``.

    Returns:
        ``pyarrow.Table`` with the columns documented at module level.

    Raises:
        FileNotFoundError: if the Parquet doesn't exist.
    """
    import pyarrow.parquet as pq  # lazy import
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"Lichess puzzle Parquet not found at {p}. "
            f"Run `python -m leela_chat.scripts.download_lichess_puzzles` "
            f"to fetch + parse the corpus first."
        )
    return pq.read_table(str(p))


def _is_solver_move_legal(fen: str, solver_uci: str) -> bool:
    """Return True iff ``solver_uci`` parses cleanly AND is legal on ``fen``.

    NOTE (2026-07-02): this guard is NOT sufficient to catch the Lichess
    convention bug class on the RAW fen — the setup move is also legal on
    the raw FEN (an earlier docstring claimed "permanent immunity"; that
    claim was false and the bug it missed shipped for six weeks). It IS a
    real guard once the caller checks the solver move against the
    NORMALIZED :func:`puzzle_start_fen` (as ``sample_by_theme`` now does):
    a convention regression there makes the move the wrong color, hence
    illegal. The semantic backstop lives in the unit tests (real mateIn1
    fixtures assert the solver move mates).

    Wraps ``chess.Move.from_uci()`` in try/except because the corpus has
    5.94M rows and any data-drift edge case (truncated UCI, wrong format,
    missing promotion piece) must be handled gracefully rather than crash
    the whole sampling pass.

    Args:
        fen: Position in FEN.
        solver_uci: The candidate solver move in UCI.

    Returns:
        ``True`` iff the move parses AND is legal on the FEN-derived board.
        ``False`` for either parse failure OR illegality.
    """
    try:
        board = chess.Board(fen)
        move = chess.Move.from_uci(solver_uci)
    except (ValueError, IndexError):
        return False
    return move in board.legal_moves


# === sampling API =========================================================


def sample_by_theme(
    theme: str | Sequence[str],
    n: int,
    rating_range: tuple[int, int] = (1500, 2400),
    exclude_themes: Sequence[str] = (),
    exclude_material_signatures: Sequence[str] = (),
    seed: int = 0,
    table=None,
) -> list[dict]:
    """Stratified random sample of puzzles matching theme + rating + exclusions.

    Theme matching is **all-of** when ``theme`` is a sequence (every theme
    must appear in the puzzle's Themes column) and **single-tag** when
    ``theme`` is a string. To match "any of [a, b, c]," call this function
    separately per theme and merge results.

    Args:
        theme: A single theme tag or a sequence of tags (all-of match).
        n: Maximum number of rows to return. If the filter matches fewer
            than ``n``, returns all matching rows (does not pad).
        rating_range: ``(min_rating, max_rating)`` inclusive.
        exclude_themes: Puzzles containing ANY of these themes are
            dropped (e.g. ``["mateIn1", "mateIn2"]`` to skip too-easy).
        exclude_material_signatures: Material signatures (from
            ``material_signature``) to drop, e.g. ``["KNN_vs_K"]`` for
            the known endgame-theory gap.
        seed: PRNG seed for deterministic sampling. Same seed +
            same corpus → same sample.
        table: A PyArrow Table to sample from. If None, calls
            ``load_corpus()``. Provided for tests + parameterised use.

    Returns:
        List of dicts, each NORMALIZED to the puzzle-start frame
        (2026-07-02 convention fix): ``FEN`` = the position the solver
        faces (post-setup), ``Moves`` = the solution line from that
        position (solver's moves at EVEN indices),
        ``solver_first_uci`` = the solver's first move (legal on ``FEN``),
        plus raw provenance ``raw_fen`` (pre-setup) and ``setup_uci``,
        and ``PuzzleId``, ``Rating``, ``Themes``, ``OpeningTags``,
        ``material_signature`` (computed on the puzzle-start position).
        Length ≤ ``n``.
    """
    if table is None:
        table = load_corpus()

    themes_required: list[str] = (
        [theme] if isinstance(theme, str) else list(theme)
    )
    exclude_set = set(exclude_themes)
    exclude_mat_set = set(exclude_material_signatures)

    # Convert to a row-iterator: Parquet → Python dicts. This is slow on
    # a 5M-row corpus if we naively iterate; we filter pre-iteration via
    # PyArrow's compute kernels.
    import pyarrow.compute as pc  # lazy

    # Rating filter is cheap — use PyArrow.
    rating = table.column("Rating")
    rating_mask = pc.and_(
        pc.greater_equal(rating, rating_range[0]),
        pc.less_equal(rating, rating_range[1]),
    )
    filtered = table.filter(rating_mask)

    # Theme filter requires per-row inspection because themes are
    # space-separated strings (or lists). Materialize as Python.
    rows: list[dict] = []
    examined_count = 0
    dropped_count = 0  # legality + parse failures (Chunk 6.8.1 guard)
    for batch in filtered.to_batches(max_chunksize=10000):
        records = batch.to_pylist()
        for rec in records:
            examined_count += 1
            tags = themes_to_list(rec.get("Themes"))
            tag_set = set(tags)
            # All required themes present?
            if not all(t in tag_set for t in themes_required):
                continue
            # Any excluded theme present?
            if exclude_set & tag_set:
                continue
            # (Material-signature exclusion runs AFTER normalization below —
            # the setup move can be a capture, so the signature must be read
            # on the position the solver actually faces.)
            # Build the output row — NORMALIZED to the puzzle-start frame
            # (2026-07-02 convention fix): the raw DB row is (pre-setup FEN,
            # setup+solution Moves); every emitted row is rewritten so that
            # "FEN" = the position the solver faces, "Moves" = the solution
            # line only (solver's moves at EVEN indices), and
            # "solver_first_uci" = the solver's actual first move. Raw
            # provenance is kept in "raw_fen"/"setup_uci". Downstream
            # consumers (smoke battery, wave-1 battery, calibration sweeps)
            # therefore get a coherent (position, focal move) pair without
            # convention knowledge of their own.
            try:
                focal = solver_first_uci(rec["Moves"])
                start_fen = puzzle_start_fen(rec["FEN"], rec["Moves"])
            except ValueError:
                dropped_count += 1
                continue  # malformed row (no solution move / illegal setup)
            # Guard: the solver's first move MUST be legal on the
            # puzzle-start FEN. On the normalized frame this genuinely
            # catches a convention regression (wrong-color move = illegal).
            if not _is_solver_move_legal(start_fen, focal):
                logger.warning(
                    f"sample_by_theme: dropping puzzle {rec.get('PuzzleId')}: "
                    f"solver move {focal!r} is not legal on puzzle-start FEN "
                    f"{start_fen[:40]}..."
                )
                dropped_count += 1
                continue
            # Material signature exclusion — on the puzzle-start position.
            if exclude_mat_set and material_signature(start_fen) in exclude_mat_set:
                continue
            solution_moves = " ".join(rec["Moves"].split()[1:])
            rows.append({
                "PuzzleId": rec["PuzzleId"],
                "FEN": start_fen,
                "solver_first_uci": focal,
                "Moves": solution_moves,  # solution line from the puzzle start (solver at even indices)
                "raw_fen": rec["FEN"],  # pre-setup provenance
                "setup_uci": setup_uci(rec["Moves"]),
                "Rating": rec["Rating"],
                "Themes": tags,
                "OpeningTags": rec.get("OpeningTags"),
                "material_signature": material_signature(start_fen),
            })

    # If any rows were dropped due to legality / parse failures,
    # escalate log level by drop ratio: a small absolute count over a
    # large examined_count is expected data-integrity noise (e.g. 5.94M
    # rows have edge cases); a high ratio is a real signal (either
    # `solver_first_uci` has a bug OR the corpus drifted).
    if dropped_count > 0 and examined_count > 0:
        ratio = dropped_count / examined_count
        if ratio <= 0.001:  # ≤ 0.1%: expected noise
            logger.info(
                f"sample_by_theme: dropped {dropped_count} of "
                f"{examined_count} rows ({ratio:.3%}) due to illegal/"
                f"malformed solver moves"
            )
        else:  # > 0.1%: real signal worth investigating
            logger.warning(
                f"sample_by_theme: dropped {dropped_count} of "
                f"{examined_count} rows ({ratio:.2%}) due to illegal/"
                f"malformed solver moves — drop rate is unusually high; "
                f"investigate solver_first_uci OR corpus drift"
            )

    # Deterministic sample.
    if len(rows) <= n:
        return rows
    rng = random.Random(seed)
    return rng.sample(rows, n)


def sample_stratified(
    strata: dict[str, dict],
    seed: int = 0,
    table=None,
) -> dict[str, list[dict]]:
    """Sample multiple categories per a strata configuration.

    Calls ``sample_by_theme`` once per stratum and deduplicates by
    ``PuzzleId`` across all strata (a puzzle that matches two strata's
    filters appears in the first stratum only).

    Each stratum dict accepts:

    - ``themes`` (str | list[str], required) — passed as ``theme`` to
      ``sample_by_theme``.
    - ``n`` (int, required) — number of samples to draw.
    - ``rating_range`` (tuple[int, int], required) — ``(min, max)``.
    - ``exclude_themes`` (list[str], optional)
    - ``exclude_material_signatures`` (list[str], optional)
    - ``fallback_to_lower`` (bool, optional, default False) — if the
      band has fewer matching puzzles than ``n``, the missing slots
      do NOT crash; the next-lower stratum (by rating_range[1]) fills
      them. Use for "extreme" bands (e.g. 3400+) where the DB may have
      very few matching puzzles.

    Returns:
        Dict from stratum name to list of sample rows. Each list has
        length ≤ that stratum's ``n``. With ``fallback_to_lower=True``,
        the effective ``n`` is honored by borrowing from lower bands.
    """
    if table is None:
        table = load_corpus()

    # Deduplication set across all strata.
    seen_puzzle_ids: set[str] = set()
    out: dict[str, list[dict]] = {}

    # Order strata by rating_range[1] descending so high bands fill first
    # and fallback_to_lower borrows from already-sampled lower bands.
    # But the strata config is a dict (preserves insertion order in
    # Python 3.7+); we honor that order for primary sampling and only
    # fall back when needed.
    for name, cfg in strata.items():
        themes = cfg.get("themes")
        n = cfg["n"]
        rating_range = cfg["rating_range"]
        exclude_themes = tuple(cfg.get("exclude_themes", ()))
        exclude_mats = tuple(cfg.get("exclude_material_signatures", ()))
        # Salt the seed per stratum so different strata use different
        # PRNG sequences even with the same global seed.
        stratum_seed = (seed * 1000 + hash(name)) & 0x7FFFFFFF

        rows = sample_by_theme(
            themes,
            n + 50,  # over-sample so dedup doesn't starve us
            rating_range=rating_range,
            exclude_themes=exclude_themes,
            exclude_material_signatures=exclude_mats,
            seed=stratum_seed,
            table=table,
        )

        # Dedup across strata.
        unique = [r for r in rows if r["PuzzleId"] not in seen_puzzle_ids]
        chosen = unique[:n]
        for r in chosen:
            seen_puzzle_ids.add(r["PuzzleId"])
        out[name] = chosen

    # Fallback pass: any stratum below its target n that opted in?
    for name, cfg in strata.items():
        if not cfg.get("fallback_to_lower", False):
            continue
        n_target = cfg["n"]
        if len(out[name]) >= n_target:
            continue
        deficit = n_target - len(out[name])
        # Walk strata in reverse (lower-rated first) looking for surplus.
        # Lower-rated strata are MORE likely to have surplus.
        for other_name, other_cfg in strata.items():
            if other_name == name:
                continue
            # Try a lower-rated re-sample with the borrower's other constraints.
            lower_range = other_cfg["rating_range"]
            if lower_range[1] >= cfg["rating_range"][1]:
                continue  # not strictly lower
            extra_rows = sample_by_theme(
                cfg.get("themes"),
                deficit + 20,
                rating_range=lower_range,
                exclude_themes=tuple(cfg.get("exclude_themes", ())),
                exclude_material_signatures=tuple(
                    cfg.get("exclude_material_signatures", ())
                ),
                seed=(seed * 1000 + hash(name) + 7) & 0x7FFFFFFF,
                table=table,
            )
            extra_unique = [
                r for r in extra_rows if r["PuzzleId"] not in seen_puzzle_ids
            ]
            take = extra_unique[:deficit]
            for r in take:
                seen_puzzle_ids.add(r["PuzzleId"])
            out[name].extend(take)
            deficit -= len(take)
            if deficit <= 0:
                break

    return out
