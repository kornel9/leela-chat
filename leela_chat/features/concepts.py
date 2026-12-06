"""Concept directions, prototypes, and per-cluster L1 excavation (Arm B of ADR-0023).

A "concept" here is a direction ``v`` in a BT4 latent space such that the concept score ``c(x) = v·f(x)``
is high on positions where the concept applies. Two ways to get ``v``:
- a transcoder/Lorsa feature's decoder vector (Arm A — supplied by the pod side), or
- **L1 excavation** (Arm B): a sparse direction that separates a cluster's positions (z⁺) from agree
  positions (z⁻), à la Schut ``min‖v‖₁ s.t. v·z⁺ ≥ v·z⁻``. We implement it as an L1-regularised linear
  classifier, which both yields the sparse direction AND a held-out separation AUC — a *learning-test*
  coherence signal (does a sparse linear learner cleanly separate this cluster? = is it a real concept?).

Pure numpy/sklearn — runs locally on the miner's embeddings, no GPU.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ExcavatedConcept:
    """An L1-excavated concept direction + its quality signals."""

    direction: np.ndarray  # [d] sparse-ish weight vector (the concept direction)
    intercept: float
    heldout_auc: float  # how cleanly a sparse linear learner separates z+ from z- (coherence)
    sparsity: float  # fraction of near-zero weights (Schut's "concise concept")
    n_pos: int
    n_neg: int


def excavate_l1_direction(
    z_pos: np.ndarray, z_neg: np.ndarray, *, C: float = 0.05, seed: int = 0, test_frac: float = 0.3
) -> ExcavatedConcept:
    """L1-regularised logistic separation of z⁺ (concept) from z⁻ (agree) → a sparse concept direction.

    The held-out AUC is the coherence/learning signal: a real concept is one a sparse linear learner
    can separate from baseline on held-out data; a mush cluster cannot. ``C`` small ⇒ stronger L1 ⇒
    sparser (more "concise") direction.
    """
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import train_test_split
    from sklearn.preprocessing import normalize

    x = normalize(np.vstack([z_pos, z_neg]).astype(np.float64))
    y = np.concatenate([np.ones(len(z_pos)), np.zeros(len(z_neg))])
    xtr, xte, ytr, yte = train_test_split(x, y, test_size=test_frac, random_state=seed, stratify=y)
    clf = LogisticRegression(penalty="l1", solver="liblinear", C=C, max_iter=2000)
    clf.fit(xtr, ytr)
    w = clf.coef_.ravel()
    auc = float(roc_auc_score(yte, xte @ w)) if len(np.unique(yte)) == 2 else float("nan")
    sparsity = float(np.mean(np.abs(w) < 1e-6))
    return ExcavatedConcept(direction=w, intercept=float(clf.intercept_[0]), heldout_auc=auc,
                            sparsity=sparsity, n_pos=len(z_pos), n_neg=len(z_neg))


def concept_score(direction: np.ndarray, activations: np.ndarray) -> np.ndarray:
    """c(x) = v·f(x) for each row of ``activations`` ([n, d])."""
    return activations.astype(np.float64) @ direction.astype(np.float64)


def select_prototypes(scores: np.ndarray, frac: float = 0.025, min_k: int = 5) -> np.ndarray:
    """Indices of the top-``frac`` positions by concept score (Schut's top-2.5% prototypes)."""
    k = max(min_k, int(np.ceil(len(scores) * frac)))
    k = min(k, len(scores))
    return np.argsort(scores)[::-1][:k]
