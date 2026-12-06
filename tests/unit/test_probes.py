"""Probe-machinery certification (the plan's local verification).

Synthetic data only — no activation cache. Proves the trainer/control/reduction
machinery behaves: a separable concept scores high AUC with high selectivity;
mush scores ~chance; the Hewitt–Liang control collapses selectivity even when
the real task is separable (so a high control-AUC can't masquerade as signal).
"""
from __future__ import annotations

import numpy as np

from leela_chat.probes.control import control_labels, selectivity
from leela_chat.probes.reductions import REDUCTIONS, reduce_activation
from leela_chat.probes.train import evaluate_probe


def _separable(n=200, d=16, gap=3.0, seed=0):
    rng = np.random.default_rng(seed)
    y = np.array([0, 1] * (n // 2))
    X = rng.standard_normal((n, d))
    X[y == 1, 0] += gap  # one informative dim shifted by class
    return X, y


# === reductions =============================================================

def test_reductions_shapes():
    acts = np.arange(64 * 8, dtype=np.float32).reshape(64, 8)
    assert reduce_activation(acts, "own_square", square=5).shape == (8,)
    assert reduce_activation(acts, "max_pool").shape == (8,)
    assert reduce_activation(acts, "mean_pool").shape == (8,)
    assert reduce_activation(acts, "flattened64").shape == (64 * 8,)


def test_own_square_picks_the_square_and_respects_mapping():
    acts = np.arange(64 * 4, dtype=np.float32).reshape(64, 4)
    np.testing.assert_array_equal(reduce_activation(acts, "own_square", square=3), acts[3])
    m = {3: 10}
    np.testing.assert_array_equal(
        reduce_activation(acts, "own_square", square=3, square_to_token=m), acts[10])


def test_reduction_names_and_errors():
    assert set(REDUCTIONS) == {"own_square", "max_pool", "mean_pool", "flattened64"}
    try:
        reduce_activation(np.zeros((64, 4)), "own_square")  # missing square
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("own_square without square should raise")


# === control labels =========================================================

def test_control_labels_match_cardinality_and_are_deterministic():
    y = np.array([1, 1, 1, 0, 0, 0, 0, 0])
    c1 = control_labels(y, seed=0)
    c2 = control_labels(y, seed=0)
    assert c1.sum() == y.sum()                 # same marginal
    np.testing.assert_array_equal(c1, c2)      # deterministic
    assert not np.array_equal(control_labels(y, seed=1), c1)  # seed matters


# === trainer ================================================================

def test_separable_concept_high_auc_high_selectivity():
    X, y = _separable()
    r = evaluate_probe(X, y, concept="synthetic", kind="logistic")
    assert r.auc > 0.9            # decodable
    assert r.control_auc < 0.7    # random labels not learnable from this signal
    assert r.selectivity > 0.25   # real >> control


def test_mush_scores_chance():
    rng = np.random.default_rng(1)
    X = rng.standard_normal((200, 16))
    y = np.array([0, 1] * 100)    # label independent of X
    r = evaluate_probe(X, y, concept="mush", kind="logistic")
    assert 0.3 < r.auc < 0.7      # ~chance
    assert abs(r.selectivity) < 0.25


def test_control_collapses_even_when_real_is_separable():
    # The control AUC on a separable concept must be ~chance — proving the
    # control measures capacity, not the concept (else selectivity is a lie).
    X, y = _separable(gap=4.0)
    ctrl_y = control_labels(y, seed=0)
    r_ctrl = evaluate_probe(X, ctrl_y, concept="ctrl-as-real", kind="logistic")
    assert r_ctrl.auc < 0.7


def test_thin_class_returns_nan_not_crash():
    X = np.random.default_rng(2).standard_normal((20, 8))
    y = np.array([1] + [0] * 19)  # a single positive
    r = evaluate_probe(X, y, concept="thin", kind="logistic")
    assert np.isnan(r.auc) and "too few" in r.note


def test_mlp_kind_runs_on_separable():
    X, y = _separable(n=120, d=8)
    r = evaluate_probe(X, y, concept="synthetic", kind="mlp")
    assert r.auc > 0.85
