"""Hermetic unit tests for the Lichess Puzzle DB sampling API.

Builds small synthetic PyArrow tables in-memory; no network access; no
dependency on the actual ~5M-row Parquet on the network volume.
"""
from __future__ import annotations

import chess
import pytest

pa = pytest.importorskip("pyarrow")
pacsv = pytest.importorskip("pyarrow.csv")  # ensure pyarrow.csv reachable

from leela_chat.eval.lichess_puzzle_db import (
    material_signature,
    puzzle_start_fen,
    sample_by_theme,
    sample_stratified,
    setup_uci,
    solver_first_uci,
    themes_to_list,
)


# === fixture builder ======================================================


def _mk_table(rows: list[dict]) -> "pa.Table":
    """Build a PyArrow Table from a list of row dicts."""
    cols = ["PuzzleId", "FEN", "Moves", "Rating", "Themes", "OpeningTags"]
    by_col: dict[str, list] = {c: [] for c in cols}
    for r in rows:
        for c in cols:
            by_col[c].append(r.get(c))
    return pa.table(by_col)


START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def _row(
    pid: str,
    *,
    fen: str = START_FEN,
    moves: str = "e2e4 c7c5",
    rating: int = 1900,
    themes: str = "fork middlegame short",
    opening_tags: str | None = None,
) -> dict:
    """Synthetic puzzle row for tests.

    Default `fen` + `moves` pair MUST be consistent under the setup-first
    convention: Moves[0] (the opponent's setup) legal on the FEN, and
    Moves[1] (the solver's first move) legal on the post-setup position —
    sample_by_theme normalizes rows and drops inconsistent ones. Tests
    that override `fen` typically must also override `moves`.
    """
    return {
        "PuzzleId": pid, "FEN": fen, "Moves": moves, "Rating": rating,
        "Themes": themes, "OpeningTags": opening_tags,
    }


# === material_signature ===================================================


def test_material_signature_startpos():
    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    sig = material_signature(fen)
    assert sig == "BBKNNPPPPPPPPQRR_vs_BBKNNPPPPPPPPQRR"


def test_material_signature_knn_vs_k():
    """The canonical endgame-theory gap per project memory."""
    fen = "8/8/8/4k3/8/2NK4/4N3/8 w - - 0 1"
    sig = material_signature(fen)
    assert sig == "KNN_vs_K"


def test_material_signature_kr_vs_k():
    fen = "8/8/8/4k3/8/2KR4/8/8 w - - 0 1"
    sig = material_signature(fen)
    assert sig == "KR_vs_K"


# === setup_uci / solver_first_uci / puzzle_start_fen ======================
#
# Convention (empirically re-verified 2026-07-02, semantic discriminator —
# see the module docstring): FEN = the position BEFORE the opponent's setup
# move; Moves[0] = the setup; Moves[1] = the solver's first move. Chunk 6.8
# had flipped solver_first_uci to Moves[0] based on a legality diagnostic
# that cannot discriminate the conventions; these tests pin the corrected
# semantics with REAL corpus fixtures (mateIn1 ⇒ the solver move MATES).


# Two real mateIn1 rows from lichess_db_puzzle.csv.zst (verified 2026-07-02;
# disjoint from the blind Step-A trivial-control set).
REAL_MATE_IN_1_ROWS = [
    {
        "PuzzleId": "000rZ",
        "FEN": "2kr1b1r/p1p2pp1/2pqb3/7p/3N2n1/2NPB3/PPP2PPP/R2Q1RK1 w - - 2 13",
        "Moves": "d4e6 d6h2",
        "Rating": 602,
        "Themes": "kingsideAttack mate mateIn1 oneMove opening",
        "OpeningTags": None,
    },
    {
        "PuzzleId": "001KR",
        "FEN": "6Qk/p1p3pp/4N3/1p6/2q1r1n1/2B5/PP4PP/3R1R1K b - - 0 28",
        "Moves": "h8g8 f1f8",
        "Rating": 598,
        "Themes": "mate mateIn1 middlegame oneMove",
        "OpeningTags": None,
    },
]


def test_setup_uci_extracts_index_0():
    assert setup_uci("e2e4 c7c5 g1f3") == "e2e4"


def test_setup_uci_raises_on_empty():
    with pytest.raises(ValueError, match="empty"):
        setup_uci("")


def test_solver_first_uci_extracts_index_1():
    """Moves[0] is the opponent's setup; the solver's first move is
    Moves[1] (see the module docstring's 3000/3000 mateIn1 evidence)."""
    moves = "e2e4 c7c5 g1f3"
    assert solver_first_uci(moves) == "c7c5"


def test_solver_first_uci_raises_on_single_move():
    """A single-move row has no solution move under the setup-first
    convention — malformed, must raise (silently returning the setup
    move is exactly the Chunk-6.8 bug class)."""
    with pytest.raises(ValueError, match="no solution move"):
        solver_first_uci("e2e4")


def test_solver_first_uci_raises_on_empty():
    with pytest.raises(ValueError, match="no solution move"):
        solver_first_uci("")


def test_puzzle_start_fen_applies_setup_move():
    start = puzzle_start_fen(START_FEN, "e2e4 c7c5")
    board = chess.Board(START_FEN)
    board.push_uci("e2e4")
    assert start == board.fen()
    # The solver's move is legal on the puzzle-start position.
    assert chess.Move.from_uci("c7c5") in chess.Board(start).legal_moves


def test_puzzle_start_fen_raises_on_illegal_setup():
    with pytest.raises(ValueError, match="not legal"):
        puzzle_start_fen(START_FEN, "e7e5 c7c5")  # black move on white-to-move FEN


def test_convention_semantic_discriminator_real_mate_in_1_rows():
    """THE convention regression test — semantic, not legality-based.

    For a real mateIn1 puzzle: the solver's first move must be CHECKMATE
    on the puzzle-start position, and the setup move (also legal on the
    raw FEN — which is why legality checks cannot catch a convention
    flip) must NOT be. If someone re-flips solver_first_uci to Moves[0],
    this test fails loudly."""
    for row in REAL_MATE_IN_1_ROWS:
        start = puzzle_start_fen(row["FEN"], row["Moves"])
        solver_move = solver_first_uci(row["Moves"])
        setup_move = setup_uci(row["Moves"])
        # The setup move is legal on the raw FEN — legality can't discriminate.
        raw_board = chess.Board(row["FEN"])
        assert chess.Move.from_uci(setup_move) in raw_board.legal_moves
        # ...but it is not the mate.
        raw_after_setup = chess.Board(row["FEN"])
        raw_after_setup.push_uci(setup_move)
        assert not raw_after_setup.is_checkmate()
        # The solver's move IS the mate, on the puzzle-start position.
        board = chess.Board(start)
        board.push_uci(solver_move)
        assert board.is_checkmate(), (
            f"{row['PuzzleId']}: solver move {solver_move} must mate"
        )


# === themes_to_list =======================================================


def test_themes_to_list_from_string():
    assert themes_to_list("fork middlegame short") == ["fork", "middlegame", "short"]


def test_themes_to_list_from_list():
    assert themes_to_list(["fork", "middlegame"]) == ["fork", "middlegame"]


def test_themes_to_list_from_none():
    assert themes_to_list(None) == []


# === sample_by_theme ======================================================


def test_sample_by_theme_filters_by_single_tag():
    rows = [
        _row("p1", themes="fork middlegame"),
        _row("p2", themes="pin endgame"),
        _row("p3", themes="fork endgame"),
    ]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p1", "p3"}


def test_sample_by_theme_filters_by_all_tags_with_sequence():
    rows = [
        _row("p1", themes="fork middlegame short"),
        _row("p2", themes="fork endgame short"),
        _row("p3", themes="pin middlegame short"),
    ]
    table = _mk_table(rows)
    # All-of: must contain both fork AND middlegame.
    out = sample_by_theme(["fork", "middlegame"], n=10, table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p1"}


def test_sample_by_theme_respects_rating_range():
    rows = [
        _row("p1", themes="fork", rating=1500),
        _row("p2", themes="fork", rating=1900),
        _row("p3", themes="fork", rating=2500),
    ]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, rating_range=(1800, 2200), table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p2"}


def test_sample_by_theme_excludes_themes():
    rows = [
        _row("p1", themes="fork middlegame"),
        _row("p2", themes="fork middlegame mateIn1"),
        _row("p3", themes="fork middlegame mateIn2"),
    ]
    table = _mk_table(rows)
    out = sample_by_theme(
        "fork", n=10, table=table,
        exclude_themes=("mateIn1", "mateIn2"),
    )
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p1"}


def test_sample_by_theme_excludes_material_signature():
    """Confirms the K+N+N gap can be filtered out per project memory."""
    # Both FENs are white-to-move; pick legal white moves for each.
    knn_fen = "8/8/8/4k3/8/2NK4/4N3/8 w - - 0 1"
    other_fen = "8/8/8/4k3/8/2KR4/8/8 w - - 0 1"  # K+R vs K
    rows = [
        # knn: white knight on c3 → c3a4 is a legal knight move
        _row("p1", fen=knn_fen, themes="endgame", moves="c3a4 e5d4"),
        # K+R vs K: white rook on d3 → d3d8 is legal (gives check)
        _row("p2", fen=other_fen, themes="endgame", moves="d3d8 e5e4"),
    ]
    table = _mk_table(rows)
    out = sample_by_theme(
        "endgame", n=10, table=table,
        rating_range=(0, 9999),
        exclude_material_signatures=("KNN_vs_K",),
    )
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p2"}


def test_sample_by_theme_deterministic_seed():
    """Same seed + same corpus → same sample."""
    rows = [_row(f"p{i}", themes="fork", rating=1900) for i in range(20)]
    table = _mk_table(rows)
    a = sample_by_theme("fork", n=5, table=table, seed=42)
    b = sample_by_theme("fork", n=5, table=table, seed=42)
    a_pids = [r["PuzzleId"] for r in a]
    b_pids = [r["PuzzleId"] for r in b]
    assert a_pids == b_pids


def test_sample_by_theme_returns_all_when_fewer_than_n():
    rows = [_row(f"p{i}", themes="fork") for i in range(3)]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, table=table)
    assert len(out) == 3


def test_sample_by_theme_extracts_focal_move_and_normalizes():
    """Rows come out in the puzzle-start frame: FEN is post-setup, Moves
    is the solution line only, solver_first_uci is the solver's move
    (legal on the emitted FEN), raw provenance carried."""
    rows = [_row("p1", themes="fork", moves="e2e4 c7c5 g1f3")]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=1, table=table)
    r = out[0]
    assert r["solver_first_uci"] == "c7c5"
    assert r["setup_uci"] == "e2e4"
    assert r["raw_fen"] == START_FEN
    expected = chess.Board(START_FEN)
    expected.push_uci("e2e4")
    assert r["FEN"] == expected.fen()
    assert r["Moves"] == "c7c5 g1f3"
    assert chess.Move.from_uci(r["solver_first_uci"]) in chess.Board(r["FEN"]).legal_moves


def test_sample_by_theme_skips_malformed_moves():
    """Empty and single-move rows are dropped (no solution move exists
    under the setup-first convention), as are malformed-UCI setups."""
    rows = [
        _row("p1", themes="fork", moves="e2e4 c7c5"),  # OK
        _row("p2", themes="fork", moves="onlyone"),    # single token → no solution move → skipped
        _row("p3", themes="fork", moves=""),           # empty → skipped
    ]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p1"}


# === malformed-row dropping (post-2026-07-02 normalization) ===============
#
# sample_by_theme normalizes every row to the puzzle-start frame. Rows
# whose setup move is illegal on the raw FEN (data drift / wrong-color),
# or whose solver move is illegal on the puzzle-start FEN (a convention
# regression would make it the wrong color), are DROPPED — never emitted.
# The semantic backstop is test_convention_semantic_discriminator above.


def test_sample_by_theme_skips_puzzle_with_illegal_setup_move(caplog):
    """Drop a row whose setup move is the wrong color for the raw FEN
    (data-drift class). Dropped, not raised."""
    # Black-to-move FEN; a white knight move (c3a4) is not a legal setup.
    black_to_move_fen = "r1b1k2r/pp1p1ppp/1qn1pn2/2b5/8/P1N1PN2/1PPQ1PPP/R1B1KB1R b KQkq - 2 7"
    rows = [
        _row("p_legal", fen=START_FEN, themes="fork", moves="e2e4 c7c5"),
        _row("p_illegal", fen=black_to_move_fen, themes="fork", moves="c3a4 d7d5"),
    ]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p_legal"}
    # p_illegal is dropped, not raised.


def test_sample_by_theme_skips_puzzle_with_malformed_uci():
    """`chess.Move.from_uci` raises ValueError on malformed UCI; the
    legality check wraps that in try/except so corpus data-drift doesn't
    crash the sampling pass."""
    rows = [
        _row("p_truncated", fen=START_FEN, themes="fork", moves="e2 c7c5"),
        _row("p_garbage", fen=START_FEN, themes="fork", moves="xxxxx c7c5"),
        _row("p_legal", fen=START_FEN, themes="fork", moves="e2e4 c7c5"),
    ]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=10, table=table)
    pids = {r["PuzzleId"] for r in out}
    assert pids == {"p_legal"}


def test_sample_by_theme_keeps_legal_solver_move():
    """The happy path: a well-formed row passes through, normalized."""
    rows = [_row("p1", fen=START_FEN, themes="fork", moves="e2e4 c7c5")]
    table = _mk_table(rows)
    out = sample_by_theme("fork", n=1, table=table)
    assert len(out) == 1
    assert out[0]["PuzzleId"] == "p1"
    assert out[0]["solver_first_uci"] == "c7c5"


# === sample_stratified ====================================================


def test_sample_stratified_per_stratum():
    rows = (
        [_row(f"e{i}", themes="fork", rating=1900) for i in range(10)]
        + [_row(f"h{i}", themes="fork", rating=2700) for i in range(10)]
    )
    table = _mk_table(rows)
    strata = {
        "easy": {"themes": "fork", "n": 2, "rating_range": (1800, 2200)},
        "hard": {"themes": "fork", "n": 2, "rating_range": (2600, 3000)},
    }
    out = sample_stratified(strata, seed=0, table=table)
    assert len(out["easy"]) == 2
    assert len(out["hard"]) == 2
    # All easy puzzles in the right rating band.
    assert all(1800 <= r["Rating"] <= 2200 for r in out["easy"])
    assert all(2600 <= r["Rating"] <= 3000 for r in out["hard"])


def test_sample_stratified_deduplicates_across_strata():
    """A puzzle matching two strata's filters appears in the first only."""
    # Italian position with BLACK to move; legal black solver move = g8f6 (Nf6).
    overlapping_fen = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3"
    # One puzzle matches both forks(1500-2500) and middlegame(1500-2500).
    rows = [
        _row("shared", fen=overlapping_fen, themes="fork middlegame",
             moves="g8f6 d2d3", rating=1900),
        _row("only_fork", themes="fork", rating=1900),
        _row("only_mg", themes="middlegame quiet", rating=1900),
    ]
    table = _mk_table(rows)
    strata = {
        "tactical": {"themes": "fork", "n": 5, "rating_range": (1500, 2500)},
        "quiet": {"themes": "middlegame", "n": 5, "rating_range": (1500, 2500)},
    }
    out = sample_stratified(strata, seed=0, table=table)
    tactical_pids = {r["PuzzleId"] for r in out["tactical"]}
    quiet_pids = {r["PuzzleId"] for r in out["quiet"]}
    # shared is in tactical (first); should NOT also be in quiet.
    assert "shared" in tactical_pids
    assert "shared" not in quiet_pids


def test_sample_stratified_fallback_to_lower():
    """fallback_to_lower=True borrows from lower-rated strata when the
    high band has fewer matches than requested."""
    rows = (
        [_row(f"e{i}", themes="fork", rating=1900) for i in range(10)]
        + [_row("h_only_one", themes="fork", rating=3500)]  # only 1 in high band
    )
    table = _mk_table(rows)
    strata = {
        "easy": {"themes": "fork", "n": 2, "rating_range": (1800, 2200)},
        "extreme": {
            "themes": "fork", "n": 3,
            "rating_range": (3400, 9999),
            "fallback_to_lower": True,
        },
    }
    out = sample_stratified(strata, seed=0, table=table)
    # extreme gets 1 from its own band + 2 borrowed from the easy band.
    assert len(out["extreme"]) == 3
    # The borrowed entries should be different from the easy stratum's
    # picks (dedup is global).
    extreme_pids = {r["PuzzleId"] for r in out["extreme"]}
    easy_pids = {r["PuzzleId"] for r in out["easy"]}
    assert extreme_pids.isdisjoint(easy_pids)
