"""Unit tests for the BT4 look-ahead bilinear probe MATH (no BT4/GPU needed).

Synthetic d_model=1024 data (matching BT4, not the upstream-hardcoded 768) with
a learnable separable target: a fixed direction in ``Z`` plus a fixed direction
in ``X[:, true_square, :]`` jointly determine the target square. The probe must
recover this well above chance (1/64 ~= 1.56%). Also covers the parametrized
d_model assertions, the shuffled-label control floor, the conditioning gather,
and the train/val split.
"""
from __future__ import annotations

import numpy as np

from leela_chat.lookahead.probe import (
    BilinearSquarePredictor,
    ProbeData,
    SplitProbeData,
    conditioning_from_squares,
    evaluate_probe,
    shuffle_label_control_data,
    train_lookahead_probe,
)

D_MODEL = 1024  # BT4, NOT the upstream-hardcoded 768.


def _make_separable_lookahead_data(
    n: int, d_model: int = D_MODEL, seed: int = 0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Synthesize (X, y, z_squares) with a recoverable target.

    Construction: pick a random target square ``y`` and a random conditioning
    square ``z`` per example. Plant a strong signal so the bilinear probe can
    learn ``y`` from X[:, y, :] conditioned on Z = X[:, z, :]:

    - X is small Gaussian noise everywhere.
    - We write a large shared "key" vector into X at the conditioning square,
      and the same large "key" vector into X at the target square. The bilinear
      form (Z=key-at-z) dotted with X[:, s, :] then peaks at s == y, because
      only the target square carries the matching key. This is exactly the kind
      of "the residual at the look-ahead target square is reachable from the
      first-move-target residual" structure the real probe detects.

    Returns:
        X: (n, 64, d_model); y: (n,); z_squares: (n,).
    """
    rng = np.random.default_rng(seed)
    X = (rng.standard_normal((n, 64, d_model)) * 0.1).astype(np.float32)
    y = rng.integers(0, 64, size=n).astype(np.int64)
    z_squares = rng.integers(0, 64, size=n).astype(np.int64)
    # Ensure target != conditioning so the signal isn't trivially at z itself.
    same = y == z_squares
    y[same] = (y[same] + 1) % 64

    key = rng.standard_normal(d_model).astype(np.float32) * 3.0
    for i in range(n):
        X[i, z_squares[i], :] += key  # conditioning square carries the key
        X[i, y[i], :] += key          # target square carries the matching key
    return X, y, z_squares


def test_probe_learns_separable_target_at_d1024():
    """Probe recovers a planted look-ahead target far above chance at d_model=1024."""
    X, y, z_squares = _make_separable_lookahead_data(800, seed=1)
    n_train = 600
    probe = train_lookahead_probe(
        X[:n_train], y[:n_train], z_squares[:n_train],
        n_epochs=40, lr=1e-2, batch_size=128, k=32, device="cpu", seed=0,
    )
    acc = evaluate_probe(probe, X[n_train:], y[n_train:], z_squares[n_train:])
    # Chance is 1/64 ~= 0.0156. Planted signal is strong; expect well above 0.5.
    assert acc > 0.5, f"probe accuracy {acc:.3f} should be >> chance (1/64)"


def test_probe_weight_shapes_use_d_model_not_768():
    """Trained weights are sized by the data's d_model (1024), not hardcoded 768."""
    X, y, z_squares = _make_separable_lookahead_data(128, d_model=1024, seed=2)
    probe = train_lookahead_probe(
        X, y, z_squares, n_epochs=2, k=16, device="cpu", seed=0
    )
    assert probe.W_x.shape == (16, 1024), probe.W_x.shape
    assert probe.W_z.shape == (16, 1024), probe.W_z.shape  # Z is a 1024-dim residual
    assert probe.k == 16


def test_probe_works_at_a_different_d_model():
    """d_model is truly parametrized — a non-1024, non-768 width also trains."""
    X, y, z_squares = _make_separable_lookahead_data(400, d_model=256, seed=3)
    n_train = 300
    probe = train_lookahead_probe(
        X[:n_train], y[:n_train], z_squares[:n_train],
        n_epochs=40, lr=1e-2, batch_size=64, k=16, device="cpu", seed=0,
    )
    assert probe.W_x.shape == (16, 256)
    acc = evaluate_probe(probe, X[n_train:], y[n_train:], z_squares[n_train:])
    # The shape assertion above is the load-bearing parametrization check. The
    # accuracy here just confirms the probe still LEARNS at a non-1024 width;
    # chance is 1/64 ~= 0.0156, so >> chance (0.2) is a comfortable margin given
    # the smaller train set + smaller k. (The primary d_model=1024 test uses the
    # stricter > 0.5 bar.)
    assert acc > 0.2, f"probe accuracy {acc:.3f} at d_model=256 should beat chance"


def test_shuffled_label_control_is_at_chance():
    """Training on shuffled labels destroys signal -> accuracy near chance (1/64).

    This is the shuffled-label control: the GAP (real minus control) is the
    headline, so the control must NOT recover the target.
    """
    X, y, z_squares = _make_separable_lookahead_data(800, seed=4)
    n_train = 600
    y_shuf = shuffle_label_control_data(y[:n_train], seed=7)
    probe = train_lookahead_probe(
        X[:n_train], y_shuf, z_squares[:n_train],
        n_epochs=40, lr=1e-2, batch_size=128, k=32, device="cpu", seed=0,
    )
    # Evaluate against the TRUE held-out labels — shuffled-trained probe can't predict them.
    acc = evaluate_probe(probe, X[n_train:], y[n_train:], z_squares[n_train:])
    assert acc < 0.15, f"shuffled-label control acc {acc:.3f} should be near chance"


def test_real_minus_control_gap_is_large():
    """The real-probe-vs-shuffled-control GAP is large on separable data."""
    X, y, z_squares = _make_separable_lookahead_data(800, seed=5)
    n_train = 600
    real = train_lookahead_probe(
        X[:n_train], y[:n_train], z_squares[:n_train],
        n_epochs=40, lr=1e-2, batch_size=128, device="cpu", seed=0,
    )
    real_acc = evaluate_probe(real, X[n_train:], y[n_train:], z_squares[n_train:])
    y_shuf = shuffle_label_control_data(y[:n_train], seed=9)
    ctrl = train_lookahead_probe(
        X[:n_train], y_shuf, z_squares[:n_train],
        n_epochs=40, lr=1e-2, batch_size=128, device="cpu", seed=0,
    )
    ctrl_acc = evaluate_probe(ctrl, X[n_train:], y[n_train:], z_squares[n_train:])
    assert real_acc - ctrl_acc > 0.4, (
        f"gap real({real_acc:.3f}) - control({ctrl_acc:.3f}) should be large"
    )


def test_conditioning_from_squares_gathers_correct_rows():
    """Z = X[i, z_squares[i], :] is gathered correctly."""
    n, d = 5, 1024
    rng = np.random.default_rng(0)
    X = rng.standard_normal((n, 64, d)).astype(np.float32)
    z_squares = np.array([0, 13, 63, 7, 40])
    Z = conditioning_from_squares(X, z_squares)
    assert Z.shape == (n, d)
    for i in range(n):
        np.testing.assert_array_equal(Z[i], X[i, z_squares[i], :])


def test_predict_proba_shape_and_normalization():
    """predict_proba returns (n, 64) rows that sum to ~1."""
    X, y, z_squares = _make_separable_lookahead_data(64, seed=6)
    probe = train_lookahead_probe(X, y, z_squares, n_epochs=2, device="cpu", seed=0)
    Z = conditioning_from_squares(X, z_squares)
    proba = probe.predict_proba(X, Z)
    assert proba.shape == (64, 64)
    np.testing.assert_allclose(proba.sum(axis=-1), np.ones(64), atol=1e-4)


def test_split_probe_data_fractions():
    """SplitProbeData splits by the leading (1 - val_split) fraction."""
    n, d = 100, 1024
    X = np.zeros((n, 64, d), dtype=np.float32)
    y = np.arange(n) % 64
    Z = np.zeros((n, d), dtype=np.float32)
    split = ProbeData.create(X=X, y=y, Z=Z).split(val_split=0.3)
    assert isinstance(split, SplitProbeData)
    assert len(split.train.X) == 70
    assert len(split.val.X) == 30


def test_train_requires_Z():
    """The bilinear probe raises if Z is missing (it's required)."""
    n, d = 32, 1024
    X = np.zeros((n, 64, d), dtype=np.float32)
    y = np.arange(n) % 64
    data = ProbeData.create(X=X, y=y, Z=None).split(val_split=0)
    probe = BilinearSquarePredictor()
    raised = False
    try:
        probe.train(data, n_epochs=1, device="cpu")
    except AssertionError:
        raised = True
    assert raised, "training without Z should assert"


def test_train_rejects_wrong_square_dim():
    """X with a non-64 middle dimension is rejected."""
    n, d = 16, 1024
    X = np.zeros((n, 32, d), dtype=np.float32)  # 32 squares, wrong
    y = np.arange(n) % 64
    Z = np.zeros((n, d), dtype=np.float32)
    data = ProbeData.create(X=X, y=y, Z=Z).split(val_split=0)
    probe = BilinearSquarePredictor()
    raised = False
    try:
        probe.train(data, n_epochs=1, device="cpu")
    except AssertionError:
        raised = True
    assert raised, "X must have 64 squares in the middle dimension"
