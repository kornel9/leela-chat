"""Queryable label DB + probe registry (plan build #6).

Two stores, both line-oriented (greppable, diffable, hashable per ADR-0026):

- the **label store** = the per-concept dataset jsonl files (`labels/phase3/
  datasets/<concept>.jsonl`) — already the per-position labels; queried by concept.
- the **probe registry** (`probe_registry.jsonl`) — one row per probe that
  PASSED the gate, queryable by concept and by ``(layer, site)``, pointing at
  the saved weights. Built from the sweep's `probe_results.jsonl` by applying
  the gate (the survivors), NOT every fit.

`LabelDB` is the read API the `describe_position` handler (Phase 3 or 3b per the
§11 clause-2 carve) and the T2 pilot consume.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class ProbeRegistryEntry(BaseModel):
    concept: str
    layer: int
    site: str
    reduction: str
    kind: str
    auc: float
    control_auc: float
    selectivity: float
    n_pos: int
    weights_path: str | None = None

    model_config = ConfigDict(frozen=True)


def build_probe_registry(
    probe_results: Path,
    out: Path,
    *,
    auc_gate: float = 0.9,
    sel_gate: float = 0.1,
) -> list[ProbeRegistryEntry]:
    """Select gate-passing probes (best per concept×layer×site) → registry jsonl.

    A concept can register multiple (layer, site) probes; for each we keep the
    best-AUC reduction/kind that clears AUC>gate AND selectivity>gate.
    """
    rows = [json.loads(l) for l in probe_results.read_text().splitlines() if l.strip()]
    best: dict[tuple[str, int, str], dict] = {}
    for r in rows:
        if r["auc"] is None or r["selectivity"] is None:
            continue
        if not (r["auc"] > auc_gate and r["selectivity"] > sel_gate):
            continue
        key = (r["concept"], r["layer"], r["site"])
        if key not in best or r["auc"] > best[key]["auc"]:
            best[key] = r
    entries = [
        ProbeRegistryEntry(
            concept=r["concept"], layer=r["layer"], site=r["site"],
            reduction=r["reduction"], kind=r["kind"], auc=r["auc"],
            control_auc=r["control_auc"], selectivity=r["selectivity"], n_pos=r["n_pos"],
        )
        for r in best.values()
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for e in sorted(entries, key=lambda e: (e.concept, e.layer, e.site)):
            f.write(e.model_dump_json() + "\n")
    return entries


class LabelDB:
    """Read API over the dataset label store + the probe registry."""

    def __init__(self, datasets_dir: Path, probe_registry: Path | None = None):
        self.datasets_dir = Path(datasets_dir)
        self._registry: list[ProbeRegistryEntry] = []
        if probe_registry and Path(probe_registry).exists():
            self._registry = [
                ProbeRegistryEntry(**json.loads(l))
                for l in Path(probe_registry).read_text().splitlines() if l.strip()
            ]

    def concepts(self) -> list[str]:
        return sorted(p.stem for p in self.datasets_dir.glob("*.jsonl")
                      if not p.name.startswith("_"))

    def labels(self, concept: str, *, present_only: bool = False) -> list[dict]:
        path = self.datasets_dir / f"{concept}.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
        return [r for r in rows if r["present"]] if present_only else rows

    def probes(
        self, *, concept: str | None = None, layer: int | None = None, site: str | None = None,
    ) -> list[ProbeRegistryEntry]:
        return [
            e for e in self._registry
            if (concept is None or e.concept == concept)
            and (layer is None or e.layer == layer)
            and (site is None or e.site == site)
        ]
