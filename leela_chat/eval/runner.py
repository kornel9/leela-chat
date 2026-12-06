"""Eval runner — runs the eval set through the handlers + grader, records a baseline.

    uv run python -m leela_chat.eval.runner [--positions N] [--handler H] [--id ID]
        [--mode quick|deep] [--no-llm] [--judge-model opus|haiku|openai:<model>]
        [--baseline-write] [--out PATH]

Needs BT4 (GPU), Stockfish, optionally Lc0 (``LC0_BIN``/``LC0_WEIGHTS``), and the
Anthropic API (plus OpenAI for a cross-family judge). The translator runs at
**temperature 0** (determinism — an LLM flip must not read as a regression).
Writes a self-describing run to ``logs/eval/``. See the plan + ADR-0010.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from loguru import logger

from leela_chat.eval.grader import grade_position
from leela_chat.eval.judge import JUDGE_PROMPT_VERSION, JudgeBackend, resolve_judge
from leela_chat.eval.positions import DEFAULT_EVAL_PATH, load_positions
from leela_chat.eval.types import EvalPosition, EvalRun, HandlerAggregate, JudgeVerdict, PositionScore
from leela_chat.llm.client import MODE_MODEL, LLMClient, LLMMode

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LOG_DIR = _REPO_ROOT / "logs" / "eval"


def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=_REPO_ROOT,
        )
        return out.stdout.strip()[:12]
    except Exception:  # noqa: BLE001
        return ""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _prompt_versions_for(positions: list[EvalPosition], mode: str) -> dict[str, int]:
    """Resolve the prompt version each handler runs under (for provenance)."""
    out: dict[str, int] = {}
    for p in positions:
        if p.handler in out:
            continue
        if p.handler == "what_is_leela_seeing":
            from leela_chat.handlers.what_is_leela_seeing import PROMPT_VERSION, PROMPT_VERSION_DETAILED
            out[p.handler] = PROMPT_VERSION_DETAILED if mode == "deep" else PROMPT_VERSION
        elif p.handler == "why_this_move":
            from leela_chat.handlers.why_this_move import PROMPT_VERSION, PROMPT_VERSION_DETAILED
            out[p.handler] = PROMPT_VERSION_DETAILED if mode == "deep" else PROMPT_VERSION
        elif p.handler == "did_you_consider":
            from leela_chat.handlers.did_you_consider import PROMPT_VERSION
            out[p.handler] = PROMPT_VERSION
    return out


def aggregate(scores: list[PositionScore]) -> dict[str, HandlerAggregate]:
    by_handler: dict[str, list[PositionScore]] = defaultdict(list)
    for s in scores:
        by_handler[s.handler].append(s)
    out: dict[str, HandlerAggregate] = {}
    for h, ss in by_handler.items():
        n = len(ss)
        out[h] = HandlerAggregate(
            handler=h,  # type: ignore[arg-type]
            n=n,
            pass_rate=sum(s.passed for s in ss) / n,
            templated_fraction=sum(s.source == "templated" for s in ss) / n,
            mean_semantic=sum(s.semantic_score for s in ss) / n,
            mean_insight=sum(s.insight_score for s in ss) / n,
            mean_must_mention_cov=sum(s.must_mention_coverage for s in ss) / n,
            validation_ok_rate=sum(s.validation_ok for s in ss) / n,
        )
    return out


def run_eval(
    positions: list[EvalPosition],
    *,
    model: object,
    stockfish: object,
    lc0: object | None,
    judge: JudgeBackend | None,
    prod_client: LLMClient | None,
    mode: str,
    no_llm: bool,
    gate_insight: bool = False,
) -> EvalRun:
    """Grade every position (engines already loaded). An exception on one
    position is recorded as a hard fail — a grading crash never silently
    vanishes from the aggregate."""
    scores: list[PositionScore] = []
    for i, p in enumerate(positions, start=1):
        t0 = time.perf_counter()
        try:
            s = grade_position(
                p, model=model, stockfish_engine=stockfish, lc0_engine=lc0,
                judge=judge, prod_client=prod_client, mode=mode, no_llm=no_llm,
                gate_insight=gate_insight,
            )
        except Exception as exc:  # noqa: BLE001 - record, don't drop
            logger.error(f"[{i}/{len(positions)}] {p.id}: grading error: {exc!r}")
            s = PositionScore(
                id=p.id, handler=p.handler, passed=False, validation_ok=False,
                source="templated", must_mention_coverage=0.0,
                must_not_mention_violations=[], semantic_score=0.0, grounded=False,
                confabulation_flags=[f"grading_error: {type(exc).__name__}"],
                prose="", fail_reasons=[f"exception: {exc}"],
            )
        scores.append(s)
        logger.info(
            f"[{i}/{len(positions)}] {p.id} ({p.handler}): passed={s.passed} "
            f"src={s.source} sem={s.semantic_score:.2f} grounded={s.grounded} "
            f"{time.perf_counter() - t0:.1f}s"
        )
    return EvalRun(
        handlers=aggregate(scores),
        positions=scores,
        prod_model=(prod_client.model if prod_client else MODE_MODEL[LLMMode.PROD]),
        prompt_versions=_prompt_versions_for(positions, mode),
        judge_model=(judge.model if judge else ""),
        judge_prompt_version=(JUDGE_PROMPT_VERSION if judge else 0),
        temperature=(prod_client.effective_temperature if prod_client else None),
        git_sha=_git_sha(),
        timestamp=_now_iso(),
    )


def load_engines() -> tuple[object, object, object | None]:
    """Load BT4 (GPU) + Stockfish (+ optional Lc0). Returns (model, stockfish, lc0).

    Shared by the runner, regression, and the judge-calibration harness. The
    caller is responsible for :func:`close_engines`.
    """
    import chess.engine

    from leela_chat.llm.env import load_env
    from leela_chat.network import load_bt4

    load_env()
    logger.info("Loading BT4 (~20s first call)...")
    t0 = time.perf_counter()
    model = load_bt4()
    logger.info(f"BT4 loaded in {time.perf_counter() - t0:.1f}s")

    stockfish_path = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")
    stockfish = chess.engine.SimpleEngine.popen_uci(stockfish_path)
    logger.info(f"Stockfish ready: {stockfish.id.get('name', '?')}")

    lc0 = _maybe_load_lc0()
    return model, stockfish, lc0


def close_engines(stockfish: object, lc0: object | None) -> None:
    try:
        stockfish.close()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    if lc0 is not None:
        for closer in ("close", "quit", "stop"):
            fn = getattr(lc0, closer, None)
            if callable(fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
                break


def load_engines_and_grade(
    positions: list[EvalPosition],
    *,
    mode: str,
    no_llm: bool,
    judge_spec: str,
    gate_insight: bool = False,
) -> EvalRun:
    """Load engines, build the temp-0 client + judge, grade all positions, clean up."""
    model, stockfish, lc0 = load_engines()
    prod_client = None if no_llm else LLMClient(mode=LLMMode.PROD, temperature=0.0)
    judge = None if no_llm else resolve_judge(judge_spec)
    try:
        return run_eval(
            positions, model=model, stockfish=stockfish, lc0=lc0,
            judge=judge, prod_client=prod_client, mode=mode, no_llm=no_llm,
            gate_insight=gate_insight,
        )
    finally:
        close_engines(stockfish, lc0)


def _maybe_load_lc0():
    """Best-effort Lc0 load from ``LC0_BIN``/``LC0_WEIGHTS``; ``None`` if absent.

    MCTS-dependent positions (did_you_consider, the why_this_move search pass)
    degrade gracefully without it — but a real seed run should set the env vars.
    """
    try:
        from leela_chat.engine.lc0_engine import Lc0Engine
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Lc0Engine import failed ({exc}); proceeding without MCTS.")
        return None
    binary = os.environ.get("LC0_BIN", "/workspace/bin/lc0")
    weights = os.environ.get("LC0_WEIGHTS", "")
    if not weights or not Path(binary).exists():
        logger.warning(
            "Lc0 not configured (set LC0_BIN + LC0_WEIGHTS); MCTS-dependent "
            "positions will degrade to network-only findings."
        )
        return None
    try:
        eng = Lc0Engine(binary=binary, weights=weights)
        logger.info(f"Lc0 ready: {binary}")
        return eng
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Lc0 start failed ({exc}); proceeding without MCTS.")
        return None


def print_summary(run: EvalRun) -> None:
    print(f"\n{'=' * 72}")
    print(f"EVAL RUN  model={run.prod_model}  judge={run.judge_model} (v{run.judge_prompt_version})  "
          f"temp={run.temperature}  sha={run.git_sha}")
    print(f"{'handler':22s} {'n':>3} {'pass':>6} {'insight':>8} {'templated':>10} {'mean_sem':>9} {'val_ok':>7}")
    print("-" * 80)
    for h, agg in run.handlers.items():
        print(f"{h:22s} {agg.n:>3} {agg.pass_rate:>6.0%} {agg.mean_insight:>8.2f} "
              f"{agg.templated_fraction:>10.0%} {agg.mean_semantic:>9.2f} {agg.validation_ok_rate:>7.0%}")
    n_fail = sum(1 for p in run.positions if not p.passed)
    if n_fail:
        print(f"\n{n_fail} non-passing position(s):")
        for p in run.positions:
            if not p.passed:
                print(f"  - {p.id} ({p.handler}): {'; '.join(p.fail_reasons) or 'unknown'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--positions", type=int, default=None, help="Cap number of positions (smoke).")
    parser.add_argument("--handler", default=None, help="Only this handler.")
    parser.add_argument("--id", default=None, help="Only this position id.")
    parser.add_argument("--mode", choices=["quick", "deep"], default="quick")
    parser.add_argument("--no-llm", action="store_true", help="Mechanical only (templated, judge off). NOT verification.")
    parser.add_argument("--judge-model", default="opus", help="opus|haiku|sonnet|openai:<model>|<raw model>")
    parser.add_argument("--eval-path", default=str(DEFAULT_EVAL_PATH))
    parser.add_argument("--out", default=None, help="Output JSON path (default: logs/eval/run-<ts>.json).")
    parser.add_argument("--baseline-write", action="store_true", help="Also write logs/eval/baseline.json.")
    parser.add_argument("--gate-insight", action="store_true",
                        help="Gate pass/fail on insight_score (ADR-0020: only after insight calibration; OFF by default).")
    args = parser.parse_args()

    positions = load_positions(
        args.eval_path, handler=args.handler, position_id=args.id, limit=args.positions,
    )
    if not positions:
        logger.error("No eval positions matched. Seed tests/eval/eval_positions.yaml first.")
        return

    run = load_engines_and_grade(
        positions, mode=args.mode, no_llm=args.no_llm, judge_spec=args.judge_model,
        gate_insight=args.gate_insight,
    )
    print_summary(run)

    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(run.model_dump(), indent=2)
    out_path = Path(args.out) if args.out else _LOG_DIR / f"run-{run.timestamp.replace(':', '').replace('.', '')}.json"
    out_path.write_text(payload)
    logger.info(f"Wrote run -> {out_path}")
    if args.baseline_write:
        baseline = _LOG_DIR / "baseline.json"
        baseline.write_text(payload)
        logger.info(f"Wrote baseline -> {baseline}")


if __name__ == "__main__":
    main()
