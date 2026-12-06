"""Phase-3 concept probes — train, control, gate.

The probe sweep rides the per-square activation cache (`scripts/build_activation_
cache.py`): for each concept × layer × site × square-reduction it fits a linear
(certifying) and a small-MLP (diagnostic) classifier, scores held-out AUC, and
measures Hewitt–Liang selectivity (real-AUC − control-AUC) so a high score
reflects a decodable concept, not probe capacity.

KF guard (2026-06-13): calibration-set AUCs are NOT gating numbers (control-AUC
especially noisy at small N) — the gate thresholds apply at the fan-out. The
calibration thread only certifies the *machinery* (separable → high; mush →
chance; control → low selectivity).
"""
from __future__ import annotations

from leela_chat.probes.control import control_labels, selectivity
from leela_chat.probes.reductions import REDUCTIONS, reduce_activation
from leela_chat.probes.train import ProbeResult, evaluate_probe

__all__ = [
    "REDUCTIONS", "reduce_activation",
    "control_labels", "selectivity",
    "ProbeResult", "evaluate_probe",
]
