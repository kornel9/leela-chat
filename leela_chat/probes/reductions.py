"""Square-reductions: per-square cached activations → one probe feature vector.

The activation cache stores ALL 64 squares per (position, block, site) — the
reduction to a probe input is deferred to here (KF's Stage-2 decision). Four
reductions, swept per concept (the plan's open "which token does a probe read"):

- ``own_square``  — the concept's own square (positional concepts, e.g. a knight
  outpost on e5). Needs ``Label.square`` AND the square→token mapping.
- ``max_pool``    — max over the 64 squares (presence-of-a-feature anywhere).
- ``mean_pool``   — mean over the 64 squares (diffuse / global concepts).
- ``flattened64`` — concatenation of all 64 squares (a linear probe can then
  learn its own spatial weighting; the plan's "flattened64_sparse").

OPEN (settle in the calibration thread): the cache token order is
``lcz_token_order_0..63``; whether token *i* equals python-chess square *i* is
NOT yet verified. ``own_square`` takes an explicit ``square_to_token`` map
(default identity) so the verified mapping is injected, not assumed.
"""
from __future__ import annotations

import numpy as np

REDUCTIONS = ("own_square", "max_pool", "mean_pool", "flattened64")


def reduce_activation(
    acts: np.ndarray,
    reduction: str,
    *,
    square: int | None = None,
    square_to_token: dict[int, int] | None = None,
) -> np.ndarray:
    """Reduce a ``[64, d_model]`` per-square activation to a probe feature vector.

    Args:
        acts: ``[64, d_model]`` activations for one (position, block, site).
        reduction: one of :data:`REDUCTIONS`.
        square: python-chess square (0..63) of the concept; required for
            ``own_square``, ignored otherwise.
        square_to_token: optional map from python-chess square → cache token
            index (defaults to identity — TO BE VERIFIED in calibration).

    Returns:
        ``[d_model]`` for own/max/mean, ``[64*d_model]`` for ``flattened64``.
    """
    if acts.ndim != 2 or acts.shape[0] != 64:
        raise ValueError(f"expected [64, d_model], got {acts.shape}")
    if reduction == "own_square":
        if square is None:
            raise ValueError("own_square reduction requires `square`")
        tok = square if square_to_token is None else square_to_token[square]
        return acts[tok]
    if reduction == "max_pool":
        return acts.max(axis=0)
    if reduction == "mean_pool":
        return acts.mean(axis=0)
    if reduction == "flattened64":
        return acts.reshape(-1)
    raise ValueError(f"unknown reduction {reduction!r} (expected one of {REDUCTIONS})")
