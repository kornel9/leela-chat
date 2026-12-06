"""ActivationCache read-side test on a synthetic mini-cache.

Writes the exact shard format `build_activation_cache.py` produces (per-block
`block_NN_chunk_CCCC.npz` with `site::*` arrays + `ids`, plus a manifest), then
checks concatenation across chunks, id→row lookup, and each reduction.
"""
from __future__ import annotations

import json

import numpy as np

from leela_chat.probes.cache import ActivationCache


def _build_mini_cache(tmp_path, *, n_blocks=2, sites=("resid_mid_after_ln",), d=4):
    # two chunks of 2 + 3 positions; values encode (pos, square, dim) so we can assert.
    chunks = [["p0", "p1"], ["p2", "p3", "p4"]]
    shards = []
    for b in range(n_blocks):
        for ci, ids in enumerate(chunks):
            payload = {}
            for s in sites:
                arr = np.zeros((len(ids), 64, d), dtype=np.float16)
                for i, pid in enumerate(ids):
                    base = int(pid[1:]) * 1000 + b * 100
                    for sq in range(64):
                        arr[i, sq] = base + sq  # constant across dims, varies by square
                payload[f"site::{s}"] = arr
            payload["ids"] = np.array(ids)
            fname = f"block_{b:02d}_chunk_{ci:04d}.npz"
            np.savez(tmp_path / fname, **payload)
            shards.append({"block": b, "chunk": ci, "file": fname})
    manifest = {
        "cache_config": {"model": "test", "n_blocks": n_blocks, "sites": list(sites),
                         "dtype": "float16", "d_model": d},
        "shards": shards,
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))


def test_cache_concatenates_chunks_and_looks_up_ids(tmp_path):
    _build_mini_cache(tmp_path)
    c = ActivationCache(tmp_path)
    acts, idx = c.block_site(0, "resid_mid_after_ln")
    assert acts.shape == (5, 64, 4)              # 2 + 3 positions concatenated
    assert set(idx) == {"p0", "p1", "p2", "p3", "p4"}
    # p2 on block 0, square 7 → base 2*1000 + 0 + 7 = 2007
    assert acts[idx["p2"]][7][0] == 2007
    # block 1 shifts base by +100
    acts1, idx1 = c.block_site(1, "resid_mid_after_ln")
    assert acts1[idx1["p2"]][7][0] == 2107


def test_cache_matrix_reductions(tmp_path):
    _build_mini_cache(tmp_path)
    c = ActivationCache(tmp_path)
    ids = ["p0", "p2", "p4"]
    mean = c.matrix(ids, block=0, site="resid_mid_after_ln", reduction="mean_pool")
    assert mean.shape == (3, 4)
    flat = c.matrix(ids, block=0, site="resid_mid_after_ln", reduction="flattened64")
    assert flat.shape == (3, 64 * 4)
    own = c.matrix(ids, block=0, site="resid_mid_after_ln", reduction="own_square",
                   squares={"p0": 0, "p2": 7, "p4": 63})
    assert own.shape == (3, 4)
    assert own[1][0] == 2007  # p2's square 7


def test_cache_skips_absent_ids(tmp_path):
    _build_mini_cache(tmp_path)
    c = ActivationCache(tmp_path)
    m = c.matrix(["p0", "ghost", "p1"], block=0, site="resid_mid_after_ln", reduction="mean_pool")
    assert m.shape == (2, 4)  # ghost skipped
    assert c.present_mask(["p0", "ghost", "p1"], block=0, site="resid_mid_after_ln") == [True, False, True]
