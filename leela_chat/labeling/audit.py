"""Label-audit harness — risk #1 mitigation (ADR-0027 / plan build #5).

A wrong predicate silently poisons its dataset, and AUC cannot catch a
consistent-but-wrong label (a probe scores high on it anyway). So every
labeling function is audited BEFORE its dataset is trusted. Two paths:

- ``audit_against_oracle`` (the DETERMINISTIC test backbone): cross-checks a
  labeling function against an INDEPENDENT reference oracle (a different code
  path implementing the same concept) on an edge-case-stratified FEN set.
  Disagreement ⇒ route to FIX. This is how the planted-wrong ``knight_outpost``
  is caught deterministically in a unit test (not via AUC).
- ``build_review_sample`` (the PRODUCTION path): produces the edge-stratified
  (fen, label) sample for LLM + KF spot-verification (the human/oracle judgment
  the deterministic oracle stands in for at test time).

Failures route to FIX / manual_review — NEVER "drop". A naive predicate fails
hardest on the hard [E]/T2 concepts; silently dropping failures leaves a
shallow-but-clean pool (the opposite of the goal).
"""
from __future__ import annotations

import random
from typing import Callable, Literal

import chess
from pydantic import BaseModel, ConfigDict, Field

from leela_chat.labeling.base import Label

Stratum = Literal["en_passant", "castling", "black_to_move", "baseline"]
Routing = Literal["pass", "FIX", "manual_review"]


class AuditFinding(BaseModel):
    concept: str
    fen: str
    lf_present: bool
    oracle_present: bool
    agree: bool
    stratum: Stratum
    routing: Routing  # NEVER "drop"

    model_config = ConfigDict(frozen=True)


class AuditReport(BaseModel):
    concept: str
    n_sampled: int
    agreement_rate: float
    by_stratum: dict[str, float]
    failures: list[AuditFinding] = Field(default_factory=list)
    verdict: Literal["clean", "needs_fix"]

    model_config = ConfigDict(frozen=True)


def classify_stratum(board: chess.Board) -> Stratum:
    """First-matching edge stratum (priority: ep > castling > black-to-move)."""
    if board.ep_square is not None:
        return "en_passant"
    if board.castling_rights:
        return "castling"
    if board.turn == chess.BLACK:
        return "black_to_move"
    return "baseline"


def stratified_sample(
    fens: list[str], *, per_stratum: int, seed: int = 0,
) -> list[str]:
    """Edge-case-stratified sample (NOT uniform random) — over-weights the
    exact predicate-bug pitfalls (en passant, castling, side-to-move)."""
    buckets: dict[str, list[str]] = {}
    for fen in fens:
        s = classify_stratum(chess.Board(fen))
        buckets.setdefault(s, []).append(fen)
    rng = random.Random(seed)
    out: list[str] = []
    for s in ("en_passant", "castling", "black_to_move", "baseline"):
        pool = buckets.get(s, [])
        rng.shuffle(pool)
        out.extend(pool[:per_stratum])
    return out


def audit_against_oracle(
    lf: Callable[[chess.Board], Label],
    oracle: Callable[[chess.Board], bool],
    fens: list[str],
    *,
    concept: str,
) -> AuditReport:
    """DETERMINISTIC gate: a labeling function vs an independent oracle.

    ``oracle(board) -> bool`` is the reference ``present`` value via a different
    code path. Any disagreement routes to FIX and flips the verdict to
    ``needs_fix`` — blocking the concept from the dataset until corrected.
    """
    findings: list[AuditFinding] = []
    strata_totals: dict[str, int] = {}
    strata_agree: dict[str, int] = {}
    n_agree = 0
    for fen in fens:
        board = chess.Board(fen)
        stratum = classify_stratum(board)
        lf_present = lf(board).present
        oracle_present = oracle(board)
        agree = lf_present == oracle_present
        strata_totals[stratum] = strata_totals.get(stratum, 0) + 1
        if agree:
            n_agree += 1
            strata_agree[stratum] = strata_agree.get(stratum, 0) + 1
        else:
            findings.append(AuditFinding(
                concept=concept, fen=fen,
                lf_present=lf_present, oracle_present=oracle_present,
                agree=False, stratum=stratum, routing="FIX",
            ))
    n = len(fens)
    by_stratum = {
        s: strata_agree.get(s, 0) / t for s, t in strata_totals.items()
    }
    return AuditReport(
        concept=concept,
        n_sampled=n,
        agreement_rate=(n_agree / n) if n else 1.0,
        by_stratum=by_stratum,
        failures=findings,
        verdict="needs_fix" if findings else "clean",
    )


def build_review_sample(
    lf: Callable[[chess.Board], Label],
    fens: list[str],
    *,
    per_stratum: int = 5,
    seed: int = 0,
) -> list[dict[str, object]]:
    """PRODUCTION path: the edge-stratified (fen, label) sample handed to
    LLM + KF for spot-verification. (The LLM/KF verdict is applied externally;
    the deterministic oracle stands in for it at test time.)"""
    sample = stratified_sample(fens, per_stratum=per_stratum, seed=seed)
    rows: list[dict[str, object]] = []
    for fen in sample:
        board = chess.Board(fen)
        label = lf(board)
        rows.append({
            "fen": fen,
            "stratum": classify_stratum(board),
            "present": label.present,
            "square": label.square,
            "detail": dict(label.detail),
        })
    return rows
