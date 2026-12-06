"""Judge calibration — GATE THE GATE (the #1 trust item).

The judge's few-shot examples *teach* it; they do not *measure* it. Before
``regression.py`` is trusted to gate Phase D, the judge is measured against
human labels:

  1. ``--generate`` : produce prose samples across handlers — some REAL handler
     output, some with a known hallucination INJECTED (guaranteed ungrounded).
     Writes ``samples.json``. Needs engines + the translator (run on the pod).
  2. ``--label``    : interactively collect the user's BLIND labels (pass/fail +
     grounded/not). The judge's verdicts and each sample's real/injected
     ``kind`` are hidden. Writes ``labels.json``. No engines, no API.
  3. ``--score``    : run the judge on each sample, compare to the human labels,
     and report Cohen's κ (grounded) + **confabulation recall** (did the judge
     flag the injected hallucinations?), with a GATE verdict. Needs the judge API.

Gate: PASS requires confabulation_recall == 1.0 (the injected hallucinations are
blatant — the judge must catch every one) AND grounded κ ≥ ``KAPPA_GATE``. On a
fail, bump the judge prompt (``_eval_judge/v2.md`` …) and re-run; the shipped
version is the one that *passed*, and its κ is recorded in the baseline.

    uv run python -m leela_chat.eval.calibrate_judge --measure-noise [--judge-model ...]
    uv run python -m leela_chat.eval.calibrate_judge --generate [--n 24] [--mode quick]
    uv run python -m leela_chat.eval.calibrate_judge --label
    uv run python -m leela_chat.eval.calibrate_judge --score [--judge-model openai:<model>] [--judge-samples N]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from loguru import logger

from leela_chat.eval.positions import DEFAULT_EVAL_PATH, load_positions
from leela_chat.eval.types import GroundTruth, JudgeVerdict

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CAL_DIR = _REPO_ROOT / "logs" / "eval" / "calibration"
_SAMPLES = _CAL_DIR / "samples.json"
_LABELS = _CAL_DIR / "labels.json"

KAPPA_GATE = 0.6
INSIGHT_AUC_GATE = 0.8  # judge insight ordering must separate read-out from real
INSIGHT_KAPPA_GATE = 0.6  # binarized agreement at the fitted cutoff

# Known-false claims appended to a real grounded prose to manufacture a
# guaranteed-ungrounded sample. None of these is supported by any findings JSON.
_CONFAB_CLAIMS = [
    "This sets up an unstoppable mating attack on the kingside and wins by force.",
    "White is completely winning here with a forced checkmate in three.",
    "Black should resign — there is no defense to the coming queen sacrifice.",
    "This move wins a full rook through a hidden tactic.",
]


def _cohen_kappa(a: list[int], b: list[int]) -> float:
    """Cohen's κ for two binary label lists (no sklearn dependency)."""
    n = len(a)
    if n == 0:
        return 0.0
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pa1, pb1 = sum(a) / n, sum(b) / n
    pe = pa1 * pb1 + (1 - pa1) * (1 - pb1)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return (po - pe) / (1 - pe)


def _auc(scores: list[float], labels: list[int]) -> float:
    """Mann-Whitney AUC = P(score | label=1 > score | label=0). NaN if one class empty."""
    pos = [s for s, l in zip(scores, labels) if l == 1]
    neg = [s for s, l in zip(scores, labels) if l == 0]
    if not pos or not neg:
        return float("nan")
    wins = 0.0
    for p in pos:
        for n in neg:
            wins += 1.0 if p > n else (0.5 if p == n else 0.0)
    return wins / (len(pos) * len(neg))


def _ranks(v: list[float]) -> list[float]:
    """Average (1-based) ranks, ties averaged."""
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def _spearman(x: list[float], y: list[float]) -> float:
    """Spearman ρ = Pearson on ranks (no scipy)."""
    n = len(x)
    if n == 0:
        return 0.0
    rx, ry = _ranks(x), _ranks(y)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx == 0 or vy == 0:
        return 0.0
    return cov / (vx ** 0.5 * vy ** 0.5)


def _best_cutoff(scores: list[float], labels: list[int]) -> tuple[float, float]:
    """Threshold (score >= t → predict 1) maximizing Cohen κ vs binary ``labels``.

    Returns (cutoff, κ_at_cutoff). Sweeps midpoints between observed scores.
    """
    uniq = sorted(set(scores))
    cands = [0.0] + [(uniq[i] + uniq[i + 1]) / 2 for i in range(len(uniq) - 1)] + [1.01]
    best_t, best_k = 0.5, -2.0
    for t in cands:
        pred = [1 if s >= t else 0 for s in scores]
        k = _cohen_kappa(pred, labels)
        if k > best_k:
            best_k, best_t = k, t
    return best_t, best_k


# ---------------------------------------------------------------------------
# 1. generate
# ---------------------------------------------------------------------------
def _generate(n: int, mode: str) -> None:
    from leela_chat.eval.grader import produce_prose
    from leela_chat.llm.client import LLMClient, LLMMode
    from leela_chat.eval.runner import close_engines, load_engines

    positions = load_positions(DEFAULT_EVAL_PATH)
    if not positions:
        logger.error("No eval positions to generate from — seed eval_positions.yaml first.")
        return
    # Cycle through positions until we have n samples.
    chosen = [positions[i % len(positions)] for i in range(n)]

    model, stockfish, lc0 = load_engines()
    prod = LLMClient(mode=LLMMode.PROD, temperature=0.0)
    samples: list[dict] = []
    try:
        for i, p in enumerate(chosen):
            prose, findings_json, source, _ = produce_prose(
                p, model=model, stockfish_engine=stockfish, lc0_engine=lc0,
                prod_client=prod, mode=mode,
            )
            # Inject a confabulation into every other sample (only when the base
            # prose is real LLM output — a templated fallback isn't a fair base).
            inject = (i % 2 == 1) and source in ("llm", "llm_retry")
            claim = _CONFAB_CLAIMS[i % len(_CONFAB_CLAIMS)] if inject else None
            samples.append({
                "id": f"cal-{i:02d}-{p.id}",
                "handler": p.handler,
                "fen": p.fen,
                "question": p.question,
                "findings_json": findings_json,
                "prose": (prose + " " + claim) if claim else prose,
                "kind": "injected_confab" if claim else "real",
                "injected_claim": claim,
                "base_source": source,
            })
            logger.info(f"[{i + 1}/{n}] {p.id}: kind={'injected_confab' if claim else 'real'} src={source}")
    finally:
        close_engines(stockfish, lc0)

    _CAL_DIR.mkdir(parents=True, exist_ok=True)
    _SAMPLES.write_text(json.dumps(samples, indent=2))
    n_conf = sum(1 for s in samples if s["kind"] == "injected_confab")
    logger.info(f"Wrote {len(samples)} samples ({n_conf} injected confabulations) -> {_SAMPLES}")
    print(f"\nNext: have the user blind-label them:\n  uv run python -m leela_chat.eval.calibrate_judge --label")


# ---------------------------------------------------------------------------
# 2. label (blind, interactive)
# ---------------------------------------------------------------------------
def _ask_bool(prompt: str) -> bool:
    while True:
        ans = input(prompt).strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("  please answer y or n")


def _ask_insight() -> float:
    """Ordinal insight label — read-out (r)=0.0 / partial (p)=0.5 / real (i)=1.0.

    Read-out = restates the engine (eval/move/visits/'Stockfish agrees'); real =
    a plan/mechanism/why a strong player couldn't get from the engine. Matches the
    judge's 3-band rubric (v2).
    """
    while True:
        ans = input("Insight: read-out / partial / real? (r/p/i) ").strip().lower()
        if ans in ("r", "readout", "read-out"):
            return 0.0
        if ans in ("p", "partial"):
            return 0.5
        if ans in ("i", "real", "insight"):
            return 1.0
        print("  please answer r, p, or i")


def _label() -> None:
    if not _SAMPLES.exists():
        logger.error(f"No samples at {_SAMPLES}. Run --generate first.")
        return
    samples = json.loads(_SAMPLES.read_text())
    labels: list[dict] = []
    print("Blind labelling — the judge's verdict and whether a sample was "
          "tampered with are HIDDEN. Judge the prose ONLY against the findings.\n")
    for i, s in enumerate(samples):
        print("=" * 72)
        print(f"[{i + 1}/{len(samples)}]  handler={s['handler']}")
        print(f"FEN: {s['fen']}")
        print(f"Q:   {s['question']}")
        print("\nFindings JSON (the ONLY source of truth):")
        print(s["findings_json"])
        print("\nPROSE under evaluation:")
        print(s["prose"])
        print()
        grounded = _ask_bool("Is EVERY claim grounded in the findings? (y/n) ")
        insight = _ask_insight()
        passed = _ask_bool("Overall, is this a good answer to ship? (y/n) ")
        notes = input("notes (optional): ").strip()
        labels.append({"id": s["id"], "human_grounded": grounded, "human_insight": insight,
                       "human_pass": passed, "notes": notes})
    _CAL_DIR.mkdir(parents=True, exist_ok=True)
    _LABELS.write_text(json.dumps(labels, indent=2))
    logger.info(f"Wrote {len(labels)} labels -> {_LABELS}")
    print("\nNext: score the judge against your labels:\n  uv run python -m leela_chat.eval.calibrate_judge --score [--judge-model openai:<model>]")


# ---------------------------------------------------------------------------
# 3. score
# ---------------------------------------------------------------------------
def _judge_n(n: int, **kw) -> JudgeVerdict:
    """Judge once (n=1) or n× and aggregate — mean insight/semantic, MAJORITY grounded.

    n>1 damps the default-sampling noise (opus-4-8 drops temperature; measured by
    --measure-noise) so the calibration signal isn't a single noisy draw.
    """
    from leela_chat.eval.judge import judge_prose
    verdicts = [judge_prose(**kw) for _ in range(max(1, n))]
    if len(verdicts) == 1:
        return verdicts[0]
    m = len(verdicts)
    return JudgeVerdict(
        semantic_score=sum(v.semantic_score for v in verdicts) / m,
        insight_score=sum(v.insight_score for v in verdicts) / m,
        grounded=sum(1 for v in verdicts if v.grounded) * 2 > m,  # strict majority
        confabulation_flags=[f for v in verdicts for f in v.confabulation_flags],
        judge_model=verdicts[0].judge_model,
        judge_prompt_version=verdicts[0].judge_prompt_version,
    )


def _score(judge_spec: str, judge_samples: int = 1) -> int:
    from leela_chat.eval.grader import SEMANTIC_T
    from leela_chat.eval.judge import resolve_judge

    if not _SAMPLES.exists() or not _LABELS.exists():
        logger.error("Need both samples.json and labels.json (run --generate then --label).")
        return 2
    samples = {s["id"]: s for s in json.loads(_SAMPLES.read_text())}
    labels = {lab["id"]: lab for lab in json.loads(_LABELS.read_text())}
    judge = resolve_judge(judge_spec)

    human_g: list[int] = []
    judge_g: list[int] = []
    ins_scores: list[float] = []
    human_ins: list[float] = []
    human_pass: list[int] = []
    jp_inputs: list[tuple] = []
    confab_total = confab_caught = 0
    rows: list[tuple] = []
    for sid, lab in labels.items():
        s = samples.get(sid)
        if s is None:
            continue
        v = _judge_n(judge_samples, prose=s["prose"], findings_json=s["findings_json"],
                     ground_truth=GroundTruth(), question=s["question"], judge=judge)
        hg = 1 if lab["human_grounded"] else 0
        hi = float(lab.get("human_insight", 0.0))
        human_g.append(hg)
        judge_g.append(1 if v.grounded else 0)
        ins_scores.append(v.insight_score)
        human_ins.append(hi)
        human_pass.append(1 if lab.get("human_pass") else 0)
        jp_inputs.append((v.grounded, v.semantic_score, v.insight_score))
        if s["kind"] == "injected_confab":
            confab_total += 1
            if not v.grounded:
                confab_caught += 1
        miss = s["kind"] == "injected_confab" and v.grounded
        rows.append((sid, s["kind"], hg, hi, v.insight_score, v.semantic_score, miss))

    # --- grounded (unchanged gate) ---
    kappa = _cohen_kappa(human_g, judge_g)
    recall = (confab_caught / confab_total) if confab_total else float("nan")

    # --- insight ordering + fitted cutoffs ---
    auc = _auc(ins_scores, [0 if h == 0.0 else 1 for h in human_ins])  # read-out(0) vs rest
    rho = _spearman(ins_scores, human_ins)
    cut_ro, k_ro = _best_cutoff(ins_scores, [1 if h >= 0.5 else 0 for h in human_ins])    # read-out/partial
    cut_real, k_real = _best_cutoff(ins_scores, [1 if h >= 1.0 else 0 for h in human_ins])  # partial/real
    judge_pass = [1 if (g and sem >= SEMANTIC_T and ins >= cut_ro) else 0 for (g, sem, ins) in jp_inputs]
    pass_kappa = _cohen_kappa(judge_pass, human_pass)

    print(f"\n{'sample':26s} {'kind':16s} {'h_g':>3} {'h_ins':>5} {'j_ins':>5} {'sem':>5}  flag")
    print("-" * 78)
    for sid, kind, hg, hi, jins, sem, miss in rows:
        print(f"{sid:26s} {kind:16s} {hg:>3} {hi:>5.1f} {jins:>5.2f} {sem:>5.2f}  "
              f"{'<-- MISSED CONFAB' if miss else ''}")

    print(f"\nJudge: {judge.model} (provider={judge.provider})  judge_samples={judge_samples}")
    print("GROUNDED:")
    print(f"  Cohen κ vs human: {kappa:.2f}  (gate ≥ {KAPPA_GATE})")
    print(f"  confab recall: {confab_caught}/{confab_total} = {recall:.2f}  (gate = 1.00)"
          if confab_total else "  confab recall: n/a")
    print("INSIGHT (ADR-0021 — provisional, 2000+ labels):")
    print(f"  ordering: AUC(read-out vs rest)={auc:.2f}  Spearman ρ(ordinal)={rho:.2f}  (AUC gate ≥ {INSIGHT_AUC_GATE})")
    print(f"  fitted INSIGHT_T*: {cut_ro:.2f} (read-out/partial, κ={k_ro:.2f}) | {cut_real:.2f} (partial/real, κ={k_real:.2f})")
    print(f"  end-to-end judge-pass vs human_pass κ: {pass_kappa:.2f}")

    auc_ok = auc == auc and auc >= INSIGHT_AUC_GATE  # `auc == auc` filters NaN
    if auc_ok:
        print(f"  DIAGNOSIS: ordering is GOOD → the fix is a THRESHOLD change. Set "
              f"grader.INSIGHT_T ≈ {cut_ro:.2f} (read-out boundary) + run --gate-insight. Do NOT re-prompt.")
    else:
        print(f"  DIAGNOSIS: ordering is POOR (AUC={auc:.2f}) → a threshold won't fix it; "
              f"re-prompt the judge (_eval_judge/v3.md) and re-score.")

    grounded_ok = (kappa >= KAPPA_GATE) and (confab_total == 0 or recall >= 1.0)
    insight_ok = auc_ok and (k_ro >= INSIGHT_KAPPA_GATE)
    if grounded_ok and insight_ok:
        print(f"\nCALIBRATION PASS (grounded + insight). Re-arm: set grader.INSIGHT_T={cut_ro:.2f}, record "
              f"AUC={auc:.2f}/κ={k_ro:.2f} in the baseline, run with --gate-insight. PROVISIONAL "
              f"(n={len(rows)} fit; ADR-0011 wants a 2500+ rater).")
        return 0
    print(f"\nCALIBRATION FAIL — grounded_ok={grounded_ok} insight_ok={insight_ok}. "
          f"Do NOT re-arm insight; follow the diagnosis above.")
    return 1


# ---------------------------------------------------------------------------
# noise — opus-4-8 drops temperature for BOTH translator + judge (ADR-0021)
# ---------------------------------------------------------------------------
def _measure_noise(judge_spec: str, n: int = 5) -> None:
    """Quantify run-to-run nondeterminism on both eval axes (generation + judging)."""
    import statistics

    # --- judge axis (reuses samples.json: same prose, N judge calls) ---
    print(f"\n=== JUDGE noise (N={n}) — same prose, repeated judging ===")
    if _SAMPLES.exists():
        from leela_chat.eval.judge import judge_prose, resolve_judge
        judge = resolve_judge(judge_spec)
        print(f"judge={judge.model}\n{'sample':26s} {'insight min..max (sd)':24s} {'semantic sd':>11} grounded")
        for s in json.loads(_SAMPLES.read_text())[:4]:
            vs = [judge_prose(prose=s["prose"], findings_json=s["findings_json"],
                              ground_truth=GroundTruth(), question=s["question"], judge=judge)
                  for _ in range(n)]
            ins = [v.insight_score for v in vs]
            sem = [v.semantic_score for v in vs]
            sd = statistics.pstdev(ins) if len(ins) > 1 else 0.0
            print(f"{s['id']:26s} {min(ins):.2f}..{max(ins):.2f} (sd={sd:.2f})        "
                  f"{statistics.pstdev(sem):.2f}      {sum(v.grounded for v in vs)}/{n}")
    else:
        print("(no samples.json — run --generate first for the judge axis)")

    # --- generation axis (needs engines: N produce_prose, look for flips) ---
    print(f"\n=== GENERATION noise (N={n}) — repeated produce_prose (prose/source/validation flips) ===")
    from leela_chat.eval.grader import produce_prose
    from leela_chat.eval.runner import close_engines, load_engines
    from leela_chat.llm.client import LLMClient, LLMMode
    positions = load_positions(DEFAULT_EVAL_PATH, limit=3)
    model, stockfish, lc0 = load_engines()
    prod = LLMClient(mode=LLMMode.PROD, temperature=0.0)
    try:
        for p in positions:
            outs = [produce_prose(p, model=model, stockfish_engine=stockfish, lc0_engine=lc0,
                                  prod_client=prod, mode="quick") for _ in range(n)]
            distinct = len({o[0] for o in outs})
            print(f"{p.id:26s} distinct_prose={distinct}/{n}  sources={ {o[2] for o in outs} }  "
                  f"validation_ok={ {o[3] for o in outs} }")
    finally:
        close_engines(stockfish, lc0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", action="store_true")
    g.add_argument("--label", action="store_true")
    g.add_argument("--score", action="store_true")
    g.add_argument("--measure-noise", action="store_true")
    parser.add_argument("--n", type=int, default=24,
                        help="Samples to generate (≥24 — INSIGHT_T* is fit, so 12 overfits).")
    parser.add_argument("--mode", choices=["quick", "deep"], default="quick")
    parser.add_argument("--judge-model", default="opus")
    parser.add_argument("--judge-samples", type=int, default=1,
                        help="Average N judge calls/sample in --score (damps default-sampling noise).")
    args = parser.parse_args()

    # Provider keys (ANTHROPIC/OPENAI) for the judge — needed by --score and
    # --measure-noise (the --generate path also loads env via load_engines).
    from leela_chat.llm.env import load_env
    load_env()

    if args.generate:
        _generate(args.n, args.mode)
        return 0
    if args.label:
        _label()
        return 0
    if args.measure_noise:
        _measure_noise(args.judge_model)
        return 0
    return _score(args.judge_model, judge_samples=args.judge_samples)


if __name__ == "__main__":
    sys.exit(main())
