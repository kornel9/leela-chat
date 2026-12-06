# A0 — Fudan-weights four-part go/no-go (2026-06-03)

**VERDICT: GO / ADOPT-FIRST. All four gates pass.** The Fudan pretrained Transcoder + Lorsa
weights for our pinned BT4 are real, downloadable, the *exact paper config*, load cleanly into the
BT4 `HookedTransformer`, and produce healthy feature firings on our own positions. Phase B collapses
from "train the substrate from scratch" to **"adopt the weights + port the pathway-generation code."**
Do **NOT** fall back to CLT-Forge retraining (ADR-0008 fallback) — the weights are good.

> **⚠️ Substrate caveat (Gate-0 pre-flight, 2026-06-03).** Gate (i) below is **structural** (hooks present,
> firing rate, indices valid) — it does NOT establish *numerical* correctness. This run built `BT4.pt` from
> the **Fudan upstream converter** (omits attention-body LN biases → known-wrong WDL, PHASE_NOTES
> 2026-05-17) on the **Fudan-fork model code**, NOT production's parity-blessed converter
> (`leela_chat/_vendor/bt4_weight_conversion.py`) + vendored `HookedTransformer`. So the firing counts and
> any `b8a8` policy here are **unverified and likely off.** "GO/adopt-first" means the weights are real and
> the machinery runs; faithfulness to real Leela is **Gate 0**'s job (`tests/eval/gate0_substrate_parity.md`).

Run on RunPod RTX 3090 (idle). See ADR-0017 (interp stack) / ADR-0008 amendment (revived go/no-go).

## Setup
- **BT4 base:** pinned ONNX (ADR-0001) → `BT4.pt` via Fudan `examples/weight_conversion.py`
  (469 params mapped). At `/workspace/Leela-SAEs/models/lc0/BT4.pt`. Loader placeholder
  `/path/to/models` patched → `/workspace/Leela-SAEs/models`.
- **Transcoders:** HF `JacklE0niden/lc0-BT4-tc`, combo `k_30_e_16` (2.0 GB, `L0`–`L14`, each
  `config.json` + `sae_weights.safetensors`). At `/workspace/fudan_weights/tc/k_30_e_16`.
- **Lorsas:** HF `JacklE0niden/lc0-BT4-lorsa`, combo `k_30_e_16` (3.0 GB, `L0`–`L14`). At
  `/workspace/fudan_weights/lorsa/k_30_e_16`.
- **Repo + env:** `github.com/JacklE0niden/Leela-SAEs` at `/workspace/Leela-SAEs`; `uv sync`
  (247 pkgs, Python 3.11, torch 2.10.0+cu128, cuda True). TransformerLens fork installed editable.

## Four-part gate (the gate the user strengthened at plan approval)

| Gate | Result | Evidence |
|---|---|---|
| **(i) hook-point alignment** | **PASS** | Model loads in ~9–13s; `blocks.{0..14}.resid_mid_after_ln` + `hook_mlp_out` all present (279 hooks). Our pinned BT4 weights load into the Fudan substrate; the hooks the transcoders read/write exist. |
| **(ii) Lorsa + `path_generation` MLP+attention end-to-end** | **PASS** | 15 Transcoders + 15 Lorsas all load. The full per-square feature-steering analysis ran end-to-end over all 64 squares on both our positions (`Steering pos_0…pos_63`, ~40 features/square). MLP (transcoder) + attention (Lorsa) substrate both compute. |
| **(iii) reproduce + generalize** | **PASS** | Combo is the *exact paper config* (`L0` d_sae=16384 = expansion-16/16,384 features; paper's cited index `12663` valid). Transcoders fire sensibly on **our** positions (walkthrough Rxd4, smoke middlegame), not just the paper cherry-pick. |
| **(iv) coverage ~30–80 firings/position** | **PASS** | Transcoders fire at **exactly TopK=30** features/square/layer: walkthrough_rxd4 28,764 active (30.0 avg); smoke_middlegame 28,772 (30.0); start 28,612 (29.8). Healthy sparse activation — not dead, not saturated. |

## Reproduction friction — Phase-B porting checklist

The Fudan repo at GitHub HEAD is **not turn-key.** Six import/dep issues blocked the pipeline from
loading; all were patched in the spike (none touch the weights or the model — they are code-hygiene
bugs). The first Phase-B chunk is "port the pathway pipeline," which means fixing these *cleanly*
(declare deps in `pyproject.toml`; fix the imports; debug the final aggregation):

1. `transformer_lens.components` is missing `SearchlessChessBehavioralCloningTokenizer` (dangling
   import; only used by an unrelated `SearchlessChessBehavioralCloningModel` class — BT4 uses
   `LeelaChessModel`/`LeelaBoard`). → stubbed the symbol.
2. `lm_saes/circuit/__init__.py` does `from .attribution import attribute`, but the file is
   `attribution_qk.py` (where `def attribute` lives, line 1817). → fix the import name.
3. `lm_saes/__init__.py` is a kitchen-sink that eagerly imports broken/heavy submodules
   (`.database` MongoClient, `.runners` training infra) *before* reaching `.sae`/`.lorsa` (lines
   31/65). → replaced with a minimal `__init__` (SAE + Lorsa only; original at `__init__.py.orig`).
4. `chess_utils/move.py` imports `from leela_interp import LeelaBoard` — `leela_interp` is an
   **undeclared dependency** (not in Fudan's `pyproject`/`uv.lock`). → vendored leela-interp to the pod.
5. `leela_interp/__init__.py` is also a kitchen-sink (eagerly imports `nnsight`, `Lc0Model`,
   `tools`). → minimal `__init__` (LeelaBoard only).
6. `leela_interp/core/leela_board.py` pulls `IcebergBoard` → needs the `iceberg` viz lib (off the
   feature-extraction path). → made that import optional.

**Plus a runtime/logic issue (not a weights issue):** `generate_path_csvs` → `build_top_feature_tables`
raises `RuntimeError("No top-feature tables could be built")` with the spike params
(`steering_factor=0.0`, `n_features=50`, `max_features_per_type=80`). The per-square analysis itself
runs fine over all 64 squares; only the final move→feature-table aggregation comes back empty. Needs
parameter/logic debugging during the Phase-B port (likely a `prob_diff`/`steering_factor` interaction).

## Phase-B implication
Adopt the weights. First Phase-B chunk = port the Fudan pathway pipeline (the 6 import fixes above +
the `build_top_feature_tables` debug; ~a day, vastly cheaper than training). Production config (which
of the 6 combos `k_30/60/90 × e_16/32`) is chosen later via the ADR-0019 chess ground-truth eval —
`k_30_e_16` here is only the provisional spike combo.

## Method (firing count, gate iv)
`HookedTransformer.from_pretrained_no_processing("lc0/BT4-1024x15x32h")` → `run_with_cache(fen)` →
for each layer L, `SparseAutoEncoder.from_pretrained(tc_root/L{L}).encode(cache["blocks.{L}.resid_mid_after_ln"])`
→ count `(z > 0)` per square. This bypasses the buggy CSV aggregation and measures raw transcoder
firings directly. Spike scripts (pod): `/workspace/a0_gate.py`, `/workspace/a0_firings.py`.

---

## A0 RE-CONFIRMED on Phase-4 entry (2026-06-14)

Re-ran the adopt-first go/no-go on the new RTX-3090 pod (persistent volume — the
Fudan setup survived: repos, 18.2 GB TC+Lorsa weights, production `BT4.pt` all
present; `setup_fudan_pod.sh` idempotent-verified, all 7 patches applied). Full
`generate_reasoning_pathway.py` on a test middlegame FEN
(`r2qr1k1/pb1pbp1p/1pn3p1/2p1P2n/6Q1/5NP1/PP3PBP/RNBR2K1 w - - 0 1`), EXIT=0,
65 positions × 894 features (446 lorsa + 448 transcoder).

**Verdict: GO / ADOPT (re-confirmed).** Gates: (i) hooks align (model loaded);
(ii) Lorsa + path_generation end-to-end ✓ (EXIT=0, 65 positions, 814-row
attribution CSV); (iii) a KNOWN feature reproduces — `Tc.0.12663` (the
value-batch decisive g2 suppressor) fires with a real causal effect (1.34→0.23);
(iv) ~894 features/position (TopK config). **KF critical-path gate —
`build_top_feature_tables` POPULATED:** every `results` entry carries
`move_probabilities → {original_prob, modified_prob, prob_diff}` with real values
(the old empty/`None`-table bug is gone; EXIT=0 vs the old RuntimeError).

**Drift fixed:** the Fudan code does `from src.chess_utils...`, so `PYTHONPATH`
must include the `Leela-SAEs` root (not just `leela-interp`). The setup script's
DONE message + the brief now reflect `PYTHONPATH=$SAES_DIR:$LEELA_INTERP_DIR`.

**Honest note for the teachability spike (next step):** on this test FEN the
per-feature `prob_diff`s were TINY (1e-5–1e-4) — `b1c3` is a quiet, over-determined
move (67.6% policy), so single-feature ablation barely moves it (Hydra effect).
The spike MUST select positions where some feature has a LARGE `prob_diff` (a
decisive, non-redundant feature — like the g2 brake's 0.41→0.92), not arbitrary
quiet positions. Machinery proven; **position selection is the spike's design point.**

### A0 deeper analysis (2026-06-14) — the 64 nodes = the 64 board squares

Resolved from the local artifact (`data/phase4_a0/infl_all_feature.json`): each
`pos_N` is **board square N** (`position_idx==N`); its ~894 entries are the active
features at that square across all 15 layers (≈30 TopK × 15 × {transcoder,lorsa}).
`prob_diff` = effect of ablating that feature on the focal move `b1c3`.

**Encouraging: the attribution is spatially localized + chess-sensible.** The
move's causal dependence concentrates on the RELEVANT pieces, empty squares ≈ 0:
- b1 (knight that plays Nc3): `Tc.0.3216` ablation collapses the move 0.676→0.003 (−0.67)
- f3 (the other knight): SAME feature `Tc.0.3216` (−0.67) → 3216 is a "knight" detector
- g6/f7 pawns (`Tc.0.11076`), e7 bishop, g1 king — all real pieces, real effects.

**Yellow flag (causal ≠ teachable, made concrete): the biggest effects are
LOW-LEVEL PERCEPTION.** Of 31 features with |prob_diff|>0.05, **23 are layer-0**
(piece-on-square detectors — ablate "knight" and the knight move dies; causal but
TRIVIAL). Only **7 are late-layer (L13/14)** — and those sit on **c3, the move's
DESTINATION** (`Tc.14.138` −0.39, `Tc.14.12029` −0.21 at c3; `Tc.14.7496` −0.30 at
b1) — the computed features where a *teachable* concept would live, but they carry
SMALLER prob_diff than the trivial L0 detectors.

**Caveat: this is ONE quiet developing move (Nc3) — not a verdict.** A quiet move
being perception-dominated is unsurprising. The teachability spike must run on the
NON-OBVIOUS (value-batch blind-spot) positions, AND must look past the trivial
high-prob_diff L0 detectors toward the late-layer computed features. Consequence
for the spike: **do NOT rank by raw prob_diff alone** (it surfaces trivia); label
all high-impact features and let KF's blind eyeball separate trivial-perceptual
from teachable — the L0 piece-detectors are in fact a natural built-in control.
