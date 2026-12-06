"""Read side of the per-square activation cache (`build_activation_cache.py`).

Concatenates the position-chunked per-block shards back into a per-(block,site)
array + an id→row index, and serves reduced probe-feature vectors. Kept separate
from the trainer so it's unit-testable on a tiny synthetic cache.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from leela_chat.probes.reductions import reduce_activation


class ActivationCache:
    """Lazy per-(block, site) reader over the sharded npz cache."""

    def __init__(self, cache_dir: Path):
        self.dir = Path(cache_dir)
        manifest = json.loads((self.dir / "manifest.json").read_text())
        self.config = manifest["cache_config"]
        self.sites: list[str] = self.config["sites"]
        self.n_blocks: int = self.config["n_blocks"]
        self.shards = manifest["shards"]
        self._cache: dict[tuple[int, str], tuple[np.ndarray, dict[str, int]]] = {}

    def _load_block(self, block: int) -> tuple[dict[str, np.ndarray], list[str]]:
        chunks = sorted((s for s in self.shards if s["block"] == block), key=lambda s: s["chunk"])
        acts: dict[str, list[np.ndarray]] = {s: [] for s in self.sites}
        ids: list[str] = []
        for sh in chunks:
            data = np.load(self.dir / sh["file"], allow_pickle=True)
            ids.extend(str(x) for x in data["ids"])
            for site in self.sites:
                acts[site].append(data[f"site::{site}"])
        return {s: np.concatenate(acts[s], axis=0) for s in self.sites}, ids

    def block_site(self, block: int, site: str) -> tuple[np.ndarray, dict[str, int]]:
        """``([N, 64, d_model], {id: row})`` for one (block, site), memoized."""
        key = (block, site)
        if key not in self._cache:
            blk, ids = self._load_block(block)
            idx = {pid: i for i, pid in enumerate(ids)}
            for s in self.sites:
                self._cache[(block, s)] = (blk[s], idx)
        return self._cache[key]

    def matrix(
        self,
        ids: list[str],
        *,
        block: int,
        site: str,
        reduction: str,
        squares: dict[str, int] | None = None,
        square_to_token: dict[int, int] | None = None,
    ) -> np.ndarray:
        """Stack reduced feature vectors for ``ids`` (skips ids absent from cache).

        For ``own_square`` reduction, ``squares`` maps id → python-chess square.
        Returns ``[len(present_ids), feat_dim]`` and the parallel kept-id mask
        is the caller's responsibility (use :meth:`present_mask`).
        """
        acts, idx = self.block_site(block, site)
        rows = []
        for pid in ids:
            if pid not in idx:
                continue
            sq = None if squares is None else squares.get(pid)
            rows.append(reduce_activation(acts[idx[pid]], reduction,
                                          square=sq, square_to_token=square_to_token))
        return np.stack(rows) if rows else np.empty((0,))

    def present_mask(self, ids: list[str], *, block: int, site: str) -> list[bool]:
        _, idx = self.block_site(block, site)
        return [pid in idx for pid in ids]
