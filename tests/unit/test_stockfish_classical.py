"""Unit tests for the Stockfish ``eval``-term extractor.

Two layers:
- parser tests on captured stdout fixtures (no binary needed — they exercise the
  regexes, the bare-``0.00`` no-sign edge case, the used-bucket marker, the
  fixed-length vector, and the graceful-failure paths);
- a live test against the in-repo Stockfish 16.1 binary, skipped if absent.

The live binary is local CPU only (no pod / GPU / LLM).
"""
from __future__ import annotations

import chess
import pytest

from leela_chat.extractors.stockfish_classical import (
    DEFAULT_STOCKFISH_BINARY,
    TERM_NAMES,
    VECTOR_LENGTH,
    StockfishClassicalExtractor,
)

# A real captured `eval` stdout (startpos) — note bucket Material prints bare
# "0.00" with NO sign, the no-sign edge case the parser must handle.
_FIXTURE_STARTPOS = """\
info string NNUE evaluation using nn-baff1ede1f90.nnue

 NNUE network contributions (White to move)
+------------+------------+------------+------------+
|   Bucket   |  Material  | Positional |   Total    |
|            |   (PSQT)   |  (Layers)  |            |
+------------+------------+------------+------------+
|  0         |     0.00   |  -  0.26   |  -  0.26   |
|  1         |     0.00   |  +  0.87   |  +  0.87   |
|  2         |     0.00   |  +  0.26   |  +  0.26   |
|  3         |     0.00   |  +  0.10   |  +  0.10   |
|  4         |     0.00   |  +  0.28   |  +  0.28   |
|  5         |     0.00   |  +  0.07   |  +  0.07   |
|  6         |     0.00   |  +  0.08   |  +  0.08   |
|  7         |     0.00   |  +  0.09   |  +  0.09   | <-- this bucket is used
+------------+------------+------------+------------+

NNUE evaluation        +0.09 (white side)
Final evaluation       +0.11 (white side) [with scaled NNUE, ...]
"""

# An endgame fixture where a DIFFERENT bucket (2) is active and signs are mixed.
_FIXTURE_ENDGAME = """\
 NNUE network contributions (White to move)
+------------+------------+------------+------------+
|   Bucket   |  Material  | Positional |   Total    |
+------------+------------+------------+------------+
|  0         |  -  0.21   |  +  1.41   |  +  1.20   |
|  1         |  +  0.33   |  -  0.20   |  +  0.13   |
|  2         |  +  0.35   |  -  0.14   |  +  0.21   | <-- this bucket is used
|  3         |  +  0.34   |  -  0.11   |  +  0.23   |
|  4         |  +  0.35   |  -  0.22   |  +  0.13   |
|  5         |  +  0.41   |  -  0.37   |  +  0.03   |
|  6         |  +  0.44   |  +  0.20   |  +  0.65   |
|  7         |  +  0.55   |  +  0.29   |  +  0.85   |
+------------+------------+------------+------------+

NNUE evaluation        +0.21 (white side)
Final evaluation       +0.17 (white side) [with scaled NNUE]
"""


def _ex() -> StockfishClassicalExtractor:
    return StockfishClassicalExtractor()


# === parser tests (no binary) ===============================================

def test_parse_startpos_fixture():
    """Bare-0.00 Material cells parse; used bucket 7; fixed-length vector."""
    r = _ex()._parse(chess.STARTING_FEN, _FIXTURE_STARTPOS)
    assert r is not None
    assert len(r.vector) == VECTOR_LENGTH == len(r.term_names)
    assert r.term_names == TERM_NAMES
    assert set(r.terms) == set(TERM_NAMES)
    assert r.used_bucket == 7
    # bucket 0: material 0.00 (bare, no sign), positional -0.26, total -0.26
    assert r.terms["bucket0_material_psqt"] == pytest.approx(0.0)
    assert r.terms["bucket0_positional_layers"] == pytest.approx(-0.26)
    assert r.terms["bucket0_total"] == pytest.approx(-0.26)
    # bucket 1 total positive
    assert r.terms["bucket1_total"] == pytest.approx(0.87)
    # summary scalars
    assert r.terms["nnue_evaluation"] == pytest.approx(0.09)
    assert r.terms["final_evaluation"] == pytest.approx(0.11)
    # used-bucket total == bucket 7 total
    assert r.terms["used_bucket_total"] == pytest.approx(0.09)
    # one-hot: exactly bucket 7 set
    onehots = [r.terms[f"used_bucket_onehot_{b}"] for b in range(8)]
    assert onehots == [0, 0, 0, 0, 0, 0, 0, 1]


def test_parse_endgame_fixture_different_used_bucket():
    """A non-7 active bucket + mixed signs parse; one-hot tracks the marker."""
    fen = "8/5pk1/6p1/8/8/1R6/r4PPP/6K1 w - - 0 1"
    r = _ex()._parse(fen, _FIXTURE_ENDGAME)
    assert r is not None
    assert r.used_bucket == 2
    assert r.terms["bucket0_material_psqt"] == pytest.approx(-0.21)
    assert r.terms["bucket2_total"] == pytest.approx(0.21)
    assert r.terms["used_bucket_total"] == pytest.approx(0.21)
    onehots = [r.terms[f"used_bucket_onehot_{b}"] for b in range(8)]
    assert onehots == [0, 0, 1, 0, 0, 0, 0, 0]
    assert r.terms["final_evaluation"] == pytest.approx(0.17)


def test_vector_term_name_alignment():
    """vector[i] equals terms[term_names[i]] for every slot."""
    r = _ex()._parse(chess.STARTING_FEN, _FIXTURE_STARTPOS)
    assert r is not None
    for i, name in enumerate(r.term_names):
        assert r.vector[i] == pytest.approx(r.terms[name])


def test_parse_truncated_buckets_returns_none():
    """Fewer than 8 bucket rows → None (cannot build a stable vector)."""
    truncated = "\n".join(_FIXTURE_STARTPOS.splitlines()[:9])  # cut bucket rows off
    assert _ex()._parse("x", truncated) is None


def test_parse_missing_summary_returns_none():
    """Bucket table present but no NNUE/Final summary → None."""
    lines = [ln for ln in _FIXTURE_STARTPOS.splitlines() if "evaluation" not in ln.lower()]
    assert _ex()._parse("x", "\n".join(lines)) is None


def test_parse_none_eval_returns_none():
    """An in-check / terminal 'Final evaluation: none' → None."""
    text = _FIXTURE_STARTPOS + "\nFinal evaluation: none (in check)\n"
    assert _ex()._parse("x", text) is None


def test_parse_empty_output_returns_none():
    """Garbage / empty stdout → None, no exception."""
    assert _ex()._parse("x", "") is None
    assert _ex()._parse("x", "Stockfish 16.1\nreadyok\n") is None


# === graceful failure =======================================================

def test_missing_binary_returns_none():
    """A non-existent binary path returns None rather than raising."""
    ex = StockfishClassicalExtractor(binary_path="/nonexistent/stockfish")
    assert ex.extract(chess.STARTING_FEN) is None


# === live binary (skipped if absent) ========================================

_HAVE_BINARY = DEFAULT_STOCKFISH_BINARY.exists()


@pytest.mark.skipif(not _HAVE_BINARY, reason="in-repo Stockfish binary not present")
@pytest.mark.parametrize(
    "fen",
    [
        chess.STARTING_FEN,
        "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3",
        "rnbqkb1r/1p3ppp/p2ppn2/8/3NP3/2N5/PPP1BPPP/R1BQ1RK1 w kq - 0 8",
        "8/5pk1/6p1/8/8/1R6/r4PPP/6K1 w - - 0 1",
    ],
)
def test_live_binary_stable_vector(fen):
    """The real binary yields a fixed-length vector with a valid one-hot."""
    r = _ex().extract(fen)
    assert r is not None, f"extraction failed on {fen}"
    assert len(r.vector) == VECTOR_LENGTH == len(r.term_names)
    assert r.fen == fen
    # exactly one active bucket
    onehots = [r.terms[f"used_bucket_onehot_{b}"] for b in range(8)]
    assert sum(onehots) == 1.0
    assert 0 <= r.used_bucket <= 7
    # used_bucket_total mirrors that bucket's total
    assert r.terms["used_bucket_total"] == pytest.approx(
        r.terms[f"bucket{r.used_bucket}_total"]
    )
