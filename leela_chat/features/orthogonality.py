"""Pure-numpy known-basis residualization for the Atlas novelty instrument.

stage2_design.md §1.2 / §2.2 define "alien" as *causal but not spanned by the
known-concept basis*. The geometric half of that test — "how much of a candidate
direction does the known basis already explain?" — is the function here:

    v_resid          = v_cand - P_known @ v_cand        (the unexplained part)
    spanned_fraction = ||P_known @ v_cand||^2 / ||v_cand||^2   in [0, 1]

``spanned_fraction ≈ 1`` ⇒ the candidate IS a combination of known concepts
(reject as not-alien); ``≈ 0`` ⇒ fully orthogonal to everything codified (the
strong alien geometry, pending the causal residual test the design also requires,
which lives in the steering/ablation harness — NOT here).

This module is pure numpy: no torch, no engine, no I/O. It is the one shared
projection used by both the §1 ``B_known`` arm and the §2 ``B_codified`` arm
(stage2_design.md §2.3: "one function, two bases").
"""
from __future__ import annotations

import numpy as np

# Default singular-value cutoff for treating a basis column direction as real
# (relative to the largest singular value). Columns below this are dropped as
# numerically rank-deficient so the projector stays well-conditioned.
_DEFAULT_RCOND = 1e-10


def _orthonormal_basis(B_known: np.ndarray, rcond: float = _DEFAULT_RCOND) -> np.ndarray:
    """Return an orthonormal column basis (``Q``) spanning the columns of ``B_known``.

    Uses SVD so rank-deficient / duplicate columns collapse: only left-singular
    vectors whose singular value exceeds ``rcond * sigma_max`` are kept. Handles
    the empty / all-zero basis by returning a ``(d, 0)`` array.

    Args:
        B_known: ``(d, k)`` matrix of known directions (columns). A 1-D array of
            length ``d`` is treated as a single column.
        rcond: Relative singular-value cutoff for rank determination.

    Returns:
        ``(d, r)`` array with orthonormal columns, ``r = rank(B_known) <= k``.
    """
    B = np.asarray(B_known, dtype=np.float64)
    if B.ndim == 1:
        B = B.reshape(-1, 1)
    if B.size == 0 or B.shape[1] == 0:
        return np.zeros((B.shape[0], 0), dtype=np.float64)

    # Economy SVD: U is (d, min(d,k)); columns of U are an orthonormal basis for
    # the column space, ordered by singular value.
    U, S, _ = np.linalg.svd(B, full_matrices=False)
    if S.size == 0 or S[0] == 0.0:
        return np.zeros((B.shape[0], 0), dtype=np.float64)
    rank = int(np.sum(S > rcond * S[0]))
    return U[:, :rank]


def residualize_against_known(
    v_cand: np.ndarray,
    B_known: np.ndarray,
    *,
    rcond: float = _DEFAULT_RCOND,
) -> tuple[float, np.ndarray]:
    """Project ``v_cand`` onto ``span(B_known)``; return spanned-fraction + residual.

    Implements stage2_design.md §1.2. The projection is least-squares onto the
    column space of ``B_known`` via an orthonormalized basis ``Q`` (so duplicate
    or rank-deficient columns do not destabilize it):

        proj   = Q @ (Q^T @ v_cand)
        resid  = v_cand - proj
        spanned_fraction = ||proj||^2 / ||v_cand||^2

    Args:
        v_cand: ``(d,)`` candidate direction in the latent space.
        B_known: ``(d, k)`` known-concept basis (columns are directions). May be
            empty, rank-deficient, or contain duplicate/zero columns. A 1-D array
            is treated as a single column.
        rcond: Relative singular-value cutoff passed to the orthonormalization.

    Returns:
        ``(spanned_fraction, residual)`` where ``spanned_fraction in [0, 1]`` is
        ``||proj||^2 / ||v_cand||^2`` and ``residual`` is the ``(d,)`` component
        of ``v_cand`` orthogonal to ``span(B_known)``.

        Edge cases:
        - empty / zero basis  → ``(0.0, v_cand.copy())`` (nothing is spanned).
        - zero candidate      → ``(0.0, zeros_like(v_cand))`` (no direction to
          explain; fraction defined as 0 to avoid 0/0).

    Raises:
        ValueError: if ``v_cand`` is not 1-D, or its length disagrees with the
            basis row dimension.
    """
    v = np.asarray(v_cand, dtype=np.float64)
    if v.ndim != 1:
        raise ValueError(f"v_cand must be 1-D, got shape {v.shape}")

    Q = _orthonormal_basis(B_known, rcond=rcond)
    if Q.shape[0] not in (0, v.shape[0]) and Q.shape[1] > 0:
        raise ValueError(
            f"basis row dim {Q.shape[0]} != v_cand length {v.shape[0]}"
        )

    v_norm_sq = float(v @ v)
    if v_norm_sq == 0.0:
        # No direction to explain. Fraction is undefined (0/0); report 0.0.
        return 0.0, np.zeros_like(v)

    if Q.shape[1] == 0:
        # Empty / rank-zero basis spans nothing.
        return 0.0, v.copy()

    coeffs = Q.T @ v            # (r,)
    proj = Q @ coeffs           # (d,)
    resid = v - proj
    proj_norm_sq = float(proj @ proj)
    spanned_fraction = proj_norm_sq / v_norm_sq

    # Clamp to [0, 1] against floating-point spillover (proj is a sub-component
    # of v, so the ratio is mathematically in [0, 1]).
    spanned_fraction = float(min(1.0, max(0.0, spanned_fraction)))
    return spanned_fraction, resid


def codified_spanned_fraction(
    v_cand: np.ndarray,
    B_known: np.ndarray,
    *,
    rcond: float = _DEFAULT_RCOND,
) -> float:
    """Convenience: just the spanned fraction of ``v_cand`` by ``B_known``.

    Same semantics as :func:`residualize_against_known` but discards the residual.
    Named per stage2_design.md §2.2 (``codified_spanned_fraction``) — used for the
    orthogonality gate where the residual vector itself is not needed.

    Args:
        v_cand: ``(d,)`` candidate direction.
        B_known: ``(d, k)`` known/codified basis.
        rcond: Relative singular-value cutoff.

    Returns:
        ``spanned_fraction in [0, 1]``.
    """
    fraction, _ = residualize_against_known(v_cand, B_known, rcond=rcond)
    return fraction
