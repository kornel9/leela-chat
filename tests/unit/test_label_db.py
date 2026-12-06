"""Label DB + probe-registry tests: gate selection + query API."""
from __future__ import annotations

import json

from leela_chat.labels.db import LabelDB, build_probe_registry


def _write_results(path):
    rows = [
        # passes: auc>0.9 and sel>0.1
        {"concept": "outpost", "layer": 10, "site": "resid_mid_after_ln", "reduction": "mean_pool",
         "kind": "logistic", "auc": 0.95, "control_auc": 0.55, "selectivity": 0.40, "n_pos": 30},
        # same key, higher auc → should win
        {"concept": "outpost", "layer": 10, "site": "resid_mid_after_ln", "reduction": "max_pool",
         "kind": "logistic", "auc": 0.97, "control_auc": 0.52, "selectivity": 0.45, "n_pos": 30},
        # fails selectivity (capacity, not signal)
        {"concept": "outpost", "layer": 2, "site": "hook_mlp_out", "reduction": "mean_pool",
         "kind": "logistic", "auc": 0.93, "control_auc": 0.90, "selectivity": 0.03, "n_pos": 30},
        # fails auc
        {"concept": "fortress", "layer": 12, "site": "resid_mid_after_ln", "reduction": "mean_pool",
         "kind": "logistic", "auc": 0.70, "control_auc": 0.50, "selectivity": 0.20, "n_pos": 6},
        # nan (thin class)
        {"concept": "zugzwang", "layer": 8, "site": "resid_mid_after_ln", "reduction": "mean_pool",
         "kind": "logistic", "auc": None, "control_auc": None, "selectivity": None, "n_pos": 1},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_build_probe_registry_applies_gate_and_dedupes(tmp_path):
    res = tmp_path / "probe_results.jsonl"
    _write_results(res)
    reg = tmp_path / "probe_registry.jsonl"
    entries = build_probe_registry(res, reg)
    # only the winning outpost probe survives (best auc at its layer/site; others fail gate/nan)
    assert len(entries) == 1
    e = entries[0]
    assert e.concept == "outpost" and e.reduction == "max_pool" and e.auc == 0.97
    assert reg.exists()


def test_label_db_queries(tmp_path):
    ds = tmp_path / "datasets"
    ds.mkdir()
    (ds / "outpost.jsonl").write_text(
        json.dumps({"id": "c0", "fen": "x", "present": True, "square": 36}) + "\n" +
        json.dumps({"id": "c1", "fen": "y", "present": False, "square": None}) + "\n")
    (ds / "_summary.json").write_text("{}")  # ignored
    res = tmp_path / "probe_results.jsonl"
    _write_results(res)
    reg = tmp_path / "probe_registry.jsonl"
    build_probe_registry(res, reg)

    db = LabelDB(ds, reg)
    assert db.concepts() == ["outpost"]                       # _summary skipped
    assert len(db.labels("outpost")) == 2
    assert len(db.labels("outpost", present_only=True)) == 1
    assert len(db.probes(concept="outpost")) == 1
    assert db.probes(layer=10, site="resid_mid_after_ln")[0].auc == 0.97
    assert db.probes(concept="nonexistent") == []
