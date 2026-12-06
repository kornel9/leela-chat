"""Regression check — diff a current eval run against a recorded baseline.

On the seed set the >5% gate is **DIRECTIONAL** (per-handler n is tiny → one
stochastic flip is a 33–50% swing, so a hard fail would cry wolf). The **hard
exit-1 gate** (what actually gates Phase D) engages only when every handler has
enough positions (``>= MIN_N_PER_HANDLER``), or with ``--strict``.

    uv run python -m leela_chat.eval.regression --baseline logs/eval/baseline.json
        [--strict] [--mode quick|deep] [--judge-model ...] [--eval-path ...]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from loguru import logger

from leela_chat.eval.positions import DEFAULT_EVAL_PATH, load_positions
from leela_chat.eval.runner import load_engines_and_grade
from leela_chat.eval.types import EvalRun

REGRESSION_DROP = 0.05
# Below this per-handler count, a pass_rate is too noisy for a hard gate.
MIN_N_PER_HANDLER = 10


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--strict", action="store_true",
                        help="Force the hard exit-1 gate even on a small position set.")
    parser.add_argument("--mode", choices=["quick", "deep"], default="quick")
    parser.add_argument("--judge-model", default="opus")
    parser.add_argument("--eval-path", default=str(DEFAULT_EVAL_PATH))
    parser.add_argument("--gate-insight", action="store_true",
                        help="Gate pass/fail on insight_score (ADR-0020: only after insight calibration).")
    args = parser.parse_args()

    baseline = EvalRun.model_validate_json(Path(args.baseline).read_text())
    positions = load_positions(args.eval_path)
    if not positions:
        logger.error("No eval positions; nothing to check.")
        return 0

    current = load_engines_and_grade(
        positions, mode=args.mode, no_llm=False, judge_spec=args.judge_model,
        gate_insight=args.gate_insight,
    )

    # Apples-to-apples provenance warnings.
    if current.prod_model != baseline.prod_model:
        logger.warning(
            f"prod_model differs (baseline={baseline.prod_model} "
            f"current={current.prod_model}) — comparison is not strictly comparable."
        )
    if (current.judge_model != baseline.judge_model
            or current.judge_prompt_version != baseline.judge_prompt_version):
        logger.warning(
            f"judge differs (baseline={baseline.judge_model}/v{baseline.judge_prompt_version} "
            f"current={current.judge_model}/v{current.judge_prompt_version})."
        )
    if current.prompt_versions != baseline.prompt_versions:
        logger.warning(
            f"prompt_versions differ (baseline={baseline.prompt_versions} "
            f"current={current.prompt_versions})."
        )

    print(f"\n{'handler':22s} {'base':>6} {'curr':>6} {'delta':>7}  verdict")
    print("-" * 60)
    regressions: list[tuple[str, float]] = []
    min_n = min((a.n for a in current.handlers.values()), default=0)
    hard_gate = args.strict or (min_n >= MIN_N_PER_HANDLER)

    for h, b in baseline.handlers.items():
        c = current.handlers.get(h)
        if c is None:
            print(f"{h:22s} {b.pass_rate:>6.0%}    n/a      --  MISSING in current run")
            continue
        delta = c.pass_rate - b.pass_rate
        regressed = delta < -REGRESSION_DROP
        print(f"{h:22s} {b.pass_rate:>6.0%} {c.pass_rate:>6.0%} {delta:>+7.0%}  "
              f"{'REGRESSION' if regressed else 'ok'}")
        if regressed:
            regressions.append((h, delta))
        if c.templated_fraction > b.templated_fraction + REGRESSION_DROP:
            print(f"    ^ templated_fraction {b.templated_fraction:.0%} -> {c.templated_fraction:.0%} "
                  f"(LLM-translation failures rising)")

    if not regressions:
        print("\nNo handler regressed beyond 5%.")
        return 0
    if hard_gate:
        print(f"\nFAIL: {len(regressions)} handler(s) regressed >5% (hard gate, min_n={min_n}). "
              f"This gates Phase D.")
        return 1
    print(f"\nDIRECTIONAL only: {len(regressions)} handler(s) down >5%, but min_n={min_n} "
          f"< {MIN_N_PER_HANDLER} — too few positions for a hard gate. Investigate; the hard "
          f"exit-1 gate engages at the ~50-position bank (or --strict).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
