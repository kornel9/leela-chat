"""Unit tests for known-basis residualization (Atlas novelty geometry).

Pure-numpy synthetic bases: a vector fully in-span → spanned_fraction ≈ 1;
fully orthogonal → ≈ 0; a partial mix → in-between and analytically checkable.
Plus the rank-deficient / empty-basis / zero-vector edge cases the design's
``B_known`` must survive.
"""
from __future__ import annotations

import numpy as np
import pytest

from leela_chat.features.orthogonality import (
    codified_spanned_fraction,
    residualize_against_known,
)


def _standard_basis(d: int, dims: list[int]) -> np.ndarray:
    """Return a (d, k) matrix whose columns are standard basis vectors `dims`."""
    B = np.zeros((d, len(dims)), dtype=np.float64)
    for col, dim in enumerate(dims):
        B[dim, col] = 1.0
    return B


# === core cases =============================================================

def test_fully_in_span_fraction_one():
    """A candidate lying entirely in span(B) → spanned_fraction == 1, residual ~0."""
    B = _standard_basis(5, [0, 1])           # span = e0, e1 plane
    v = np.array([3.0, 4.0, 0.0, 0.0, 0.0])  # lives in that plane
    frac, resid = residualize_against_known(v, B)
    assert frac == pytest.approx(1.0, abs=1e-9)
    assert np.allclose(resid, 0.0, atol=1e-9)


def test_fully_orthogonal_fraction_zero():
    """A candidate orthogonal to span(B) → spanned_fraction == 0, residual == v."""
    B = _standard_basis(5, [0, 1])
    v = np.array([0.0, 0.0, 7.0, 0.0, 0.0])  # along e2, orthogonal to the plane
    frac, resid = residualize_against_known(v, B)
    assert frac == pytest.approx(0.0, abs=1e-9)
    assert np.allclose(resid, v, atol=1e-9)


def test_partial_overlap_in_between():
    """Half-in / half-out candidate → fraction equals the analytic ratio.

    v has component (3,4) inside the e0/e1 plane (||.||^2 = 25) and component
    12 along e2 (||.||^2 = 144). spanned_fraction = 25 / 169.
    """
    B = _standard_basis(5, [0, 1])
    v = np.array([3.0, 4.0, 12.0, 0.0, 0.0])
    frac, resid = residualize_against_known(v, B)
    expected = 25.0 / (25.0 + 144.0)
    assert frac == pytest.approx(expected, abs=1e-9)
    assert 0.0 < frac < 1.0
    # Residual is the orthogonal (e2) part only.
    assert np.allclose(resid, np.array([0.0, 0.0, 12.0, 0.0, 0.0]), atol=1e-9)
    # proj + resid reconstructs v.
    proj = v - resid
    assert np.allclose(proj, np.array([3.0, 4.0, 0.0, 0.0, 0.0]), atol=1e-9)


def test_non_axis_aligned_basis():
    """Works for a non-orthogonal, non-axis-aligned basis (least-squares projection)."""
    # Two skewed columns spanning the e0/e1 plane (linearly independent, not orthonormal).
    B = np.array(
        [[1.0, 1.0],
         [0.0, 1.0],
         [0.0, 0.0]],
        dtype=np.float64,
    )
    v_in = np.array([5.0, -2.0, 0.0])   # in the e0/e1 plane → fully spanned
    frac_in, resid_in = residualize_against_known(v_in, B)
    assert frac_in == pytest.approx(1.0, abs=1e-9)
    assert np.allclose(resid_in, 0.0, atol=1e-9)

    v_out = np.array([0.0, 0.0, 9.0])   # along e2 → orthogonal
    frac_out, resid_out = residualize_against_known(v_out, B)
    assert frac_out == pytest.approx(0.0, abs=1e-9)
    assert np.allclose(resid_out, v_out, atol=1e-9)


# === rank-deficiency / degeneracy ==========================================

def test_duplicate_columns_rank_deficient():
    """Duplicate / collinear columns don't break the projector (SVD collapses them)."""
    col = np.array([1.0, 1.0, 0.0])
    B = np.column_stack([col, col, 2.0 * col])  # rank 1 despite 3 columns
    v = np.array([2.0, 2.0, 5.0])               # (2,2,0) spanned + (0,0,5) orthogonal
    frac, resid = residualize_against_known(v, B)
    expected = 8.0 / (8.0 + 25.0)               # ||(2,2,0)||^2 / ||v||^2
    assert frac == pytest.approx(expected, abs=1e-9)
    assert np.allclose(resid, np.array([0.0, 0.0, 5.0]), atol=1e-9)


def test_zero_columns_ignored():
    """All-zero columns contribute nothing (treated as rank-deficient)."""
    B = np.zeros((4, 3), dtype=np.float64)
    B[:, 0] = np.array([0.0, 0.0, 1.0, 0.0])    # only one real direction
    v = np.array([0.0, 0.0, 3.0, 4.0])
    frac, resid = residualize_against_known(v, B)
    expected = 9.0 / 25.0
    assert frac == pytest.approx(expected, abs=1e-9)
    assert np.allclose(resid, np.array([0.0, 0.0, 0.0, 4.0]), atol=1e-9)


def test_empty_basis_spans_nothing():
    """A (d, 0) basis spans nothing → fraction 0, residual is v unchanged."""
    B = np.zeros((6, 0), dtype=np.float64)
    v = np.arange(6, dtype=np.float64) + 1.0
    frac, resid = residualize_against_known(v, B)
    assert frac == 0.0
    assert np.allclose(resid, v)


def test_all_zero_basis_spans_nothing():
    """An all-zero (d, k) basis is rank-zero → fraction 0, residual is v."""
    B = np.zeros((6, 4), dtype=np.float64)
    v = np.arange(6, dtype=np.float64) + 1.0
    frac, resid = residualize_against_known(v, B)
    assert frac == 0.0
    assert np.allclose(resid, v)


def test_zero_candidate_no_nan():
    """A zero candidate must not 0/0 → fraction 0, residual zeros (no NaN)."""
    B = _standard_basis(5, [0, 1])
    v = np.zeros(5)
    frac, resid = residualize_against_known(v, B)
    assert frac == 0.0
    assert np.allclose(resid, 0.0)
    assert not np.any(np.isnan(resid))


def test_one_d_basis_treated_as_column():
    """A 1-D basis array is treated as a single column direction."""
    B = np.array([0.0, 1.0, 0.0])               # single direction e1
    v = np.array([0.0, 3.0, 4.0])
    frac, resid = residualize_against_known(v, B)
    expected = 9.0 / 25.0
    assert frac == pytest.approx(expected, abs=1e-9)
    assert np.allclose(resid, np.array([0.0, 0.0, 4.0]), atol=1e-9)


def test_full_rank_basis_spans_everything():
    """A full-rank basis (d independent columns) spans all of R^d → fraction 1."""
    rng = np.random.default_rng(0)
    B = rng.standard_normal((8, 8))             # almost surely rank 8
    v = rng.standard_normal(8)
    frac, resid = residualize_against_known(v, B)
    assert frac == pytest.approx(1.0, abs=1e-9)
    assert np.allclose(resid, 0.0, atol=1e-8)


# === input validation =======================================================

def test_dimension_mismatch_raises():
    """A candidate whose length disagrees with the basis row dim raises."""
    B = _standard_basis(5, [0, 1])
    v = np.zeros(4)                             # wrong length
    with pytest.raises(ValueError):
        residualize_against_known(v, B)


def test_non_1d_candidate_raises():
    """A non-1-D candidate raises ValueError."""
    B = _standard_basis(5, [0])
    v = np.zeros((5, 2))
    with pytest.raises(ValueError):
        residualize_against_known(v, B)


# === convenience wrapper =====================================================

def test_codified_spanned_fraction_matches():
    """The convenience wrapper returns exactly the fraction from the full call."""
    B = _standard_basis(5, [0, 1])
    v = np.array([3.0, 4.0, 12.0, 0.0, 0.0])
    frac_only = codified_spanned_fraction(v, B)
    frac_full, _ = residualize_against_known(v, B)
    assert frac_only == pytest.approx(frac_full, abs=1e-12)
