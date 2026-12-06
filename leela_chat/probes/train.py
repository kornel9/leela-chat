"""Probe trainer: stratified-CV AUC + Hewitt–Liang selectivity per probe.

Two probe kinds per the plan: ``logistic`` (the *certifying* linear probe — a
high linear AUC means the concept is linearly decodable) and ``mlp`` (a small
*diagnostic* nonlinear probe — a logistic-vs-MLP gap flags a concept that's
present but not linearly available). Both report stratified-CV AUC, the
cardinality-matched control AUC, and selectivity = real − control.

Robust at small N (calibration concepts like fortress/zugzwang have few
positives): CV folds are capped at the minority-class count; a class with <2
examples yields ``auc=nan`` (reported, not crashed) — the gate, not the trainer,
decides what to do with a thin concept.
"""
from __future__ import annotations

import numpy as np
from pydantic import BaseModel, ConfigDict
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from leela_chat.probes.control import control_labels, selectivity

ProbeKind = str  # "logistic" | "mlp"


class ProbeResult(BaseModel):
    """One probe's CV scores (concept × layer × site × reduction × kind)."""

    concept: str
    layer: int | None = None
    site: str | None = None
    reduction: str | None = None
    kind: ProbeKind = "logistic"
    n: int
    n_pos: int
    n_neg: int
    auc: float
    control_auc: float
    selectivity: float
    note: str = ""

    model_config = ConfigDict(frozen=True)


def _make_clf(kind: ProbeKind, seed: int) -> Pipeline:
    if kind == "logistic":
        clf = LogisticRegression(max_iter=2000, C=1.0)
    elif kind == "mlp":
        clf = MLPClassifier(hidden_layer_sizes=(64,), max_iter=500,
                            early_stopping=False, random_state=seed)
    else:
        raise ValueError(f"unknown probe kind {kind!r}")
    return Pipeline([("scale", StandardScaler()), ("clf", clf)])


def _cv_auc(X: np.ndarray, y: np.ndarray, *, kind: ProbeKind, n_splits: int, seed: int) -> float:
    """Stratified-CV mean AUC; nan when a class is too thin for CV."""
    classes, counts = np.unique(y, return_counts=True)
    if len(classes) < 2:
        return float("nan")
    k = min(n_splits, int(counts.min()))
    if k < 2:
        return float("nan")
    skf = StratifiedKFold(n_splits=k, shuffle=True, random_state=seed)
    aucs: list[float] = []
    for tr, te in skf.split(X, y):
        if len(np.unique(y[tr])) < 2 or len(np.unique(y[te])) < 2:
            continue
        clf = _make_clf(kind, seed)
        clf.fit(X[tr], y[tr])
        scores = clf.predict_proba(X[te])[:, 1]
        aucs.append(roc_auc_score(y[te], scores))
    return float(np.mean(aucs)) if aucs else float("nan")


def evaluate_probe(
    X: np.ndarray,
    y: np.ndarray,
    *,
    concept: str,
    kind: ProbeKind = "logistic",
    layer: int | None = None,
    site: str | None = None,
    reduction: str | None = None,
    n_splits: int = 5,
    seed: int = 0,
) -> ProbeResult:
    """Fit + score one probe: real CV-AUC, control CV-AUC, selectivity."""
    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y).astype(int)
    n_pos, n_neg = int(y.sum()), int((1 - y).sum())
    real = _cv_auc(X, y, kind=kind, n_splits=n_splits, seed=seed)
    ctrl_y = control_labels(y, seed=seed)
    ctrl = _cv_auc(X, ctrl_y, kind=kind, n_splits=n_splits, seed=seed)
    note = ""
    if np.isnan(real):
        note = f"too few of a class for CV (n_pos={n_pos}, n_neg={n_neg})"
    sel = float("nan") if (np.isnan(real) or np.isnan(ctrl)) else selectivity(real, ctrl)
    return ProbeResult(
        concept=concept, layer=layer, site=site, reduction=reduction, kind=kind,
        n=len(y), n_pos=n_pos, n_neg=n_neg,
        auc=real, control_auc=ctrl, selectivity=sel, note=note,
    )
