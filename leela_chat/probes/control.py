"""Hewitt–Liang control tasks — selectivity = real-AUC − control-AUC.

A probe can score high AUC because the concept is linearly decodable OR because
the probe has the capacity to memorize arbitrary labels. The control task
(Hewitt & Liang, EMNLP 2019) disentangles them: assign each position a RANDOM
label (cardinality-matched to the real labels, so the marginal is identical) and
fit the same probe. A probe that scores well on the control is fitting capacity,
not the concept. ``selectivity = real_auc − control_auc``: high selectivity ⇒ a
real, decodable concept; near-zero ⇒ the AUC was capacity, not signal.

The control label is a deterministic function of position identity (a fixed
permutation seeded by ``seed``) so the same control is reproducible — the
control is a fixed random *map from input to label*, exactly as Hewitt–Liang
specify, not re-rolled per fit.
"""
from __future__ import annotations

import numpy as np


def control_labels(y: np.ndarray, *, seed: int = 0) -> np.ndarray:
    """Cardinality-matched random control labels for binary ``y``.

    Same number of positives as ``y`` (identical marginal), assigned by a fixed
    permutation — so the structure→label relationship is destroyed while class
    balance is preserved. Deterministic in ``seed``.
    """
    y = np.asarray(y).astype(int)
    n, n_pos = len(y), int(y.sum())
    rng = np.random.default_rng(seed)
    ctrl = np.zeros(n, dtype=int)
    ctrl[rng.permutation(n)[:n_pos]] = 1
    return ctrl


def selectivity(real_auc: float, control_auc: float) -> float:
    """Hewitt–Liang selectivity: real-task AUC minus control-task AUC."""
    return real_auc - control_auc
