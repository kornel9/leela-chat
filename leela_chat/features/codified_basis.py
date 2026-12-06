"""Codified-knowledge basis assembler — the Stage-2 novelty instrument's `B_codified`.

stage2_design.md §2 defines **codified human knowledge** as the union of three
sub-bases, all expressed as directions in BT4's pooled residual space
(`blocks.{L}.resid_mid_after_ln`):

    B_codified = orth([ B_predicates | B_themes | B_sf ])

- **B_predicates** (§2.1.2) — one column per audit-gated board predicate
  (fork/pin/skewer/discovered/knight_outpost/iqp/back_rank/passed_pawn/…). Each
  column is the weight vector of a logistic probe trained to predict "concept
  present" vs matched negatives from the pooled activation.
- **B_themes** (§2.1.1) — same construction, label = a Lichess theme tag.
- **B_sf** (§2.1.3) — the Stockfish-NNUE-contributions vector (len 35,
  `extractors/stockfish_classical`) regressed onto BT4 features; the fitted
  per-term ridge weight vectors span the SF-explained subspace. OPTIONAL/swappable
  (the in-repo SF is NNUE-only, not classical — flagged; a future pre-16 SF could
  replace it). Default: include it.

The **novelty screen** (§2.2) reuses the DONE residualizer
(`features/orthogonality.codified_spanned_fraction`): for a candidate decoder
direction `v`, `novelty = 1 - codified_spanned_fraction(v, B_codified)`.

The **negative-control band** (§3.2) is the instrument's self-test: every KNOWN
concept's own probe direction must score `codified_spanned_fraction >= 0.8`
against `B_codified` (a known mate must NOT read as alien). This module computes
+ asserts that band and raises if it fails (the instrument is broken).

This module is PURE numpy/sklearn — NO torch, NO engine, NO I/O. It takes
already-collected pooled activations + labels and assembles the basis, so the
assembly + band logic is unit-testable on synthetic activations (BT4 needs the
pod). The torch/engine collection lives in `scripts/fleet_build_codified_basis.py`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from leela_chat.features.orthogonality import (
    _orthonormal_basis,
    codified_spanned_fraction,
    residualize_against_known,
)

# --- defaults / proposals (KF confirms before any run) ---------------------

# Probe AUC floor for a predicate/theme direction to enter the basis. A column
# below this means the latent does not linearly encode that codified fact, so it
# would inject noise into B_codified. stage2_design.md §2.1.2 uses AUC>0.9 as the
# "the latent linearly encodes that codified fact" bar; we keep that.
DEFAULT_MIN_PROBE_AUC: float = 0.9

# Negative-control band: every KNOWN concept must score AT LEAST this spanned
# fraction (stage2_design.md §3.2 pre-registered assertion). Below ⇒ a known
# concept reads as alien ⇒ the instrument is broken.
NEG_CONTROL_SPAN_FLOOR: float = 0.8

# PROPOSED novelty thresholds (stage2_design.md §1.2/§2.2 — locked later by the
# cage-lifting ADR, KF-signed). Exposed here as named constants, NOT enforced by
# this assembler (the assembler builds the instrument; the run applies the floor).
TAU_SPAN_PROPOSED: float = 0.5  # §1.2, vs B_known (the validated-battery basis)
TAU_ORTH_PROPOSED: float = 0.4  # §2.2, vs B_codified (the broader basis; stricter)


# --- column construction ---------------------------------------------------


@dataclass(frozen=True)
class BasisColumn:
    """One direction in B_codified + the provenance that produced it."""

    name: str  # e.g. "predicate:knight_outpost", "theme:fork", "sf:bucket3_total"
    kind: str  # "predicate" | "theme" | "sf"
    direction: np.ndarray  # (d,) unit-norm weight vector in pooled resid space
    auc: float | None = None  # CV AUC for probe columns; None for sf-regression columns
    n_pos: int | None = None
    n_neg: int | None = None
    note: str = ""


def probe_direction(
    X: np.ndarray,
    y: np.ndarray,
    *,
    seed: int = 0,
    n_splits: int = 5,
    C: float = 1.0,
) -> tuple[np.ndarray, float]:
    """Train a logistic probe (present vs absent) on pooled activations.

    Returns the standardized-space weight vector mapped back to raw activation
    space, unit-normalized, and the stratified-CV AUC. The direction is the
    concept's direction in BT4's pooled residual space (stage2_design.md §2.1.2:
    "the weight vector is that concept's direction").

    The probe is fit on a `StandardScaler` + `LogisticRegression` pipeline (same
    as `probes.train`). The classifier acts on z-scored features ``z = (x - mu)/sd``,
    so the decision direction in RAW activation space is ``w_raw = w_clf / sd``
    (the scaler's per-feature inverse-std). We return ``w_raw`` unit-normalized so
    every column of B_codified is a comparable direction.

    Args:
        X: ``(n, d)`` pooled activations (one row per position).
        y: ``(n,)`` binary labels (1 = concept present).
        seed: PRNG seed for CV + the classifier.
        n_splits: CV folds (capped at the minority-class count, like probes.train).
        C: logistic inverse-regularization strength.

    Returns:
        ``(direction, auc)`` — ``direction`` is a unit-norm ``(d,)`` vector;
        ``auc`` is the mean stratified-CV AUC (``nan`` if a class is too thin).
    """
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedKFold
    from sklearn.preprocessing import StandardScaler

    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y).astype(int)
    d = X.shape[1]

    # CV AUC (mirrors probes.train._cv_auc: cap folds at minority count, nan on
    # a too-thin class rather than crashing).
    classes, counts = np.unique(y, return_counts=True)
    auc = float("nan")
    if len(classes) == 2:
        k = min(n_splits, int(counts.min()))
        if k >= 2:
            skf = StratifiedKFold(n_splits=k, shuffle=True, random_state=seed)
            aucs: list[float] = []
            for tr, te in skf.split(X, y):
                if len(np.unique(y[tr])) < 2 or len(np.unique(y[te])) < 2:
                    continue
                sc = StandardScaler().fit(X[tr])
                clf = LogisticRegression(max_iter=2000, C=C, random_state=seed)
                clf.fit(sc.transform(X[tr]), y[tr])
                scores = clf.decision_function(sc.transform(X[te]))
                aucs.append(roc_auc_score(y[te], scores))
            if aucs:
                auc = float(np.mean(aucs))

    # Full-data fit for the direction itself (we want the best estimate of the
    # direction; AUC above is the held-out quality signal that gates inclusion).
    # A single-class label has no direction to fit — return a zero vector + the
    # nan AUC (the gate excludes it; the band reports it as degenerate).
    if len(classes) < 2:
        return np.zeros(d, dtype=np.float64), auc
    scaler = StandardScaler().fit(X)
    clf = LogisticRegression(max_iter=2000, C=C, random_state=seed)
    clf.fit(scaler.transform(X), y)
    w_clf = clf.coef_.ravel()  # (d,) in z-scored space
    # Map back to raw activation space: z = (x-mu)/sd ⇒ w·z = (w/sd)·x + const.
    sd = scaler.scale_.copy()
    sd[sd == 0.0] = 1.0  # guard a constant feature (no information; weight→0 anyway)
    w_raw = w_clf / sd
    norm = float(np.linalg.norm(w_raw))
    if norm == 0.0 or not np.isfinite(norm):
        return np.zeros(d, dtype=np.float64), auc
    return (w_raw / norm).astype(np.float64), auc


def sf_directions(
    X: np.ndarray,
    S: np.ndarray,
    term_names: list[str],
    *,
    alpha: float = 1.0,
    min_term_std: float = 1e-8,
) -> list[BasisColumn]:
    """Regress each Stockfish-NNUE term onto BT4 features → per-term directions.

    stage2_design.md §2.1.3: "for each term t, fit a (ridge) linear regressor
    latent → s_t(x); the regressor weight vector r_t is the direction in
    Leela-space that encodes Stockfish's term t." Columns {r_t} form B_sf.

    We z-score the activations, ridge-fit ``latent → s_t``, and map the weight
    back to raw activation space (same inverse-std trick as :func:`probe_direction`).
    Terms that are constant across the corpus (std below ``min_term_std`` — e.g.
    a one-hot bucket flag that never fires) carry no direction and are skipped.

    Args:
        X: ``(n, d)`` pooled activations.
        S: ``(n, k)`` Stockfish-term matrix (column j = term ``term_names[j]``).
        term_names: length-``k`` names (from ``stockfish_classical.TERM_NAMES``).
        alpha: ridge regularization strength.
        min_term_std: skip terms whose corpus std is below this (no signal).

    Returns:
        List of :class:`BasisColumn` (kind="sf"), one per non-constant term.
    """
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    X = np.asarray(X, dtype=np.float64)
    S = np.asarray(S, dtype=np.float64)
    if S.ndim != 2 or S.shape[0] != X.shape[0]:
        raise ValueError(f"S shape {S.shape} incompatible with X shape {X.shape}")
    if len(term_names) != S.shape[1]:
        raise ValueError(
            f"term_names ({len(term_names)}) != S columns ({S.shape[1]})"
        )

    scaler = StandardScaler().fit(X)
    Xz = scaler.transform(X)
    sd = scaler.scale_.copy()
    sd[sd == 0.0] = 1.0
    d = X.shape[1]

    cols: list[BasisColumn] = []
    for j, name in enumerate(term_names):
        s_t = S[:, j]
        if float(np.std(s_t)) < min_term_std:
            continue  # constant term carries no direction
        reg = Ridge(alpha=alpha)
        reg.fit(Xz, s_t)
        w_raw = reg.coef_ / sd
        norm = float(np.linalg.norm(w_raw))
        if norm == 0.0 or not np.isfinite(norm):
            continue
        cols.append(
            BasisColumn(
                name=f"sf:{name}",
                kind="sf",
                direction=(w_raw / norm).astype(np.float64),
                note="ridge latent->sf_nnue_term",
            )
        )
    return cols


# --- basis assembly ---------------------------------------------------------


@dataclass(frozen=True)
class CodifiedBasis:
    """`B_codified` + provenance + the per-concept probe directions.

    ``matrix`` is ``(d, k)`` with each column a unit-norm direction; ``columns``
    carries the parallel provenance. ``concept_directions`` keeps EVERY trained
    probe direction (predicate + theme) keyed by concept name — including those
    dropped from the basis for low AUC — so the negative-control band can test a
    known concept's own direction even if it was excluded from the basis itself.
    """

    matrix: np.ndarray  # (d, k) columns = unit-norm directions
    columns: list[BasisColumn]
    concept_directions: dict[str, np.ndarray] = field(default_factory=dict)
    d_model: int = 0

    @property
    def rank(self) -> int:
        """Numerical rank of the assembled basis (orthonormalized column count)."""
        if self.matrix.size == 0:
            return 0
        return int(_orthonormal_basis(self.matrix).shape[1])

    def column_layout(self) -> dict[str, list[str]]:
        """Column names grouped by kind — for the VERDICT_JSON / report."""
        out: dict[str, list[str]] = {"predicate": [], "theme": [], "sf": []}
        for c in self.columns:
            out.setdefault(c.kind, []).append(c.name)
        return out


def build_codified_basis(
    *,
    predicate_acts: dict[str, tuple[np.ndarray, np.ndarray]],
    theme_acts: dict[str, tuple[np.ndarray, np.ndarray]],
    sf_acts: tuple[np.ndarray, np.ndarray, list[str]] | None = None,
    min_probe_auc: float = DEFAULT_MIN_PROBE_AUC,
    seed: int = 0,
    n_splits: int = 5,
    sf_alpha: float = 1.0,
) -> CodifiedBasis:
    """Assemble `B_codified` from labeled pooled activations (stage2_design.md §2.2).

    Each predicate / theme entry is ``(X, y)`` — pooled activations + binary
    labels — from which a logistic probe direction is trained. A direction enters
    the basis iff its CV AUC ``>= min_probe_auc`` (a low-AUC concept the latent
    does not encode would inject noise). EVERY trained direction is also kept in
    ``concept_directions`` for the negative-control band, regardless of inclusion.

    The Stockfish-NNUE sub-basis (§2.1.3) is OPTIONAL: pass ``sf_acts =
    (X, S, term_names)`` to include it (default in the pod script), or ``None`` to
    omit it (swappable — a future pre-16 classical SF would supply a different S).

    Args:
        predicate_acts: ``{concept: (X[n,d], y[n])}`` for audit-gated predicates.
        theme_acts: ``{theme: (X[n,d], y[n])}`` for Lichess themes.
        sf_acts: ``(X[n,d], S[n,k], term_names)`` or ``None``.
        min_probe_auc: AUC floor for a probe column to enter the basis.
        seed, n_splits: probe-training config.
        sf_alpha: ridge alpha for the SF regression.

    Returns:
        :class:`CodifiedBasis`.

    Raises:
        ValueError: if no activations are supplied, or d_model disagrees across
            inputs.
    """
    columns: list[BasisColumn] = []
    concept_dirs: dict[str, np.ndarray] = {}
    d_model = _infer_d_model(predicate_acts, theme_acts, sf_acts)

    for kind, source in (("predicate", predicate_acts), ("theme", theme_acts)):
        for name, (X, y) in source.items():
            X = np.asarray(X, dtype=np.float64)
            y = np.asarray(y).astype(int)
            _check_d(X, d_model, f"{kind}:{name}")
            direction, auc = probe_direction(
                X, y, seed=seed, n_splits=n_splits
            )
            concept_dirs[name] = direction
            n_pos, n_neg = int(y.sum()), int((1 - y).sum())
            included = (
                np.isfinite(auc)
                and auc >= min_probe_auc
                and float(np.linalg.norm(direction)) > 0.0
            )
            note = "" if included else f"excluded: auc={auc:.3f} < {min_probe_auc}"
            if included:
                columns.append(
                    BasisColumn(
                        name=f"{kind}:{name}", kind=kind, direction=direction,
                        auc=auc, n_pos=n_pos, n_neg=n_neg,
                    )
                )
            else:
                # Still record provenance (handy for the report) but keep it out
                # of the basis matrix.
                columns.append(
                    BasisColumn(
                        name=f"{kind}:{name}", kind=kind,
                        direction=np.zeros(d_model), auc=auc,
                        n_pos=n_pos, n_neg=n_neg, note=note,
                    )
                )

    if sf_acts is not None:
        Xsf, S, term_names = sf_acts
        Xsf = np.asarray(Xsf, dtype=np.float64)
        _check_d(Xsf, d_model, "sf")
        columns.extend(sf_directions(Xsf, S, term_names, alpha=sf_alpha))

    # The basis matrix = only the INCLUDED columns (non-zero direction).
    included_cols = [c for c in columns if float(np.linalg.norm(c.direction)) > 0.0]
    if included_cols:
        matrix = np.stack([c.direction for c in included_cols], axis=1)
    else:
        matrix = np.zeros((d_model, 0), dtype=np.float64)

    return CodifiedBasis(
        matrix=matrix,
        columns=columns,
        concept_directions=concept_dirs,
        d_model=d_model,
    )


# --- novelty screen + negative-control band --------------------------------


def novelty(v_cand: np.ndarray, basis: CodifiedBasis) -> float:
    """Novelty = 1 - codified_spanned_fraction(v_cand, B_codified) (§2.2).

    ``1`` ⇒ fully orthogonal to everything codified (strong alien geometry,
    pending the causal residual test that lives in the steering harness — NOT
    here); ``0`` ⇒ the candidate IS a combination of codified concepts.

    Args:
        v_cand: ``(d,)`` candidate decoder direction.
        basis: the assembled :class:`CodifiedBasis`.

    Returns:
        Novelty in ``[0, 1]``.
    """
    spanned = codified_spanned_fraction(v_cand, basis.matrix)
    return float(1.0 - spanned)


@dataclass(frozen=True)
class NegControlResult:
    """One known concept run through the novelty gate as a negative control."""

    concept: str
    spanned_fraction: float
    spanned_fraction_loo: float  # leave-one-out (own column removed); nan if not in basis
    passes: bool  # spanned_fraction >= floor
    in_basis: bool  # whether the concept's own column is part of B_codified
    note: str = ""


def negative_control_band(
    basis: CodifiedBasis,
    *,
    floor: float = NEG_CONTROL_SPAN_FLOOR,
    leave_one_out: bool = True,
) -> tuple[list[NegControlResult], dict[str, float]]:
    """Run EVERY known concept through the novelty gate; assert the band (§3.2).

    The instrument's self-test: a known concept's own probe direction,
    residualized against `B_codified`, must leave a near-zero residual
    (``codified_spanned_fraction >= floor``). A known mate that reads as alien
    means the basis is mis-built — the caller FAILS loudly (the pod script asserts
    on the returned ``all_pass``).

    Two reads per concept (stage2_design.md §3.2):
    - **self-consistency**: spanned fraction vs the FULL basis (includes the
      concept's own column if it entered — trivially high; proves nothing alone).
    - **leave-one-out**: spanned fraction vs ``B_codified \\ {concept's column}``.
      A true codified concept should still be largely spanned by the OTHER
      codified directions (concepts overlap). LOO < floor is flagged (a finding,
      KF-reviewed — NOT silently treated as broken; §3.2 subtlety).

    Args:
        basis: the assembled :class:`CodifiedBasis`.
        floor: the band floor (``NEG_CONTROL_SPAN_FLOOR`` per §3.2).
        leave_one_out: also compute the LOO read (default True).

    Returns:
        ``(results, summary)`` where ``summary`` holds the band statistics
        (``min_spanned``, ``mean_spanned``, ``all_pass`` on the BINDING read,
        and the LOO aggregates). The binding pass/fail is the self-consistency
        ``spanned_fraction >= floor`` for concepts whose column is in the basis;
        LOO is reported as a corroborating signal + flag, not the gate.
    """
    # Map basis column name -> its index in the matrix (for LOO removal).
    included = [c for c in basis.columns if float(np.linalg.norm(c.direction)) > 0.0]
    name_to_col_idx: dict[str, int] = {}
    for i, c in enumerate(included):
        # column name is "{kind}:{concept}"; strip the kind prefix for matching.
        concept_name = c.name.split(":", 1)[1] if ":" in c.name else c.name
        name_to_col_idx[concept_name] = i

    results: list[NegControlResult] = []
    spanned_vals: list[float] = []
    loo_vals: list[float] = []

    for concept, direction in basis.concept_directions.items():
        if float(np.linalg.norm(direction)) == 0.0:
            # The probe produced no direction (degenerate / all-one-class). Cannot
            # test; record as a non-passing flag so it surfaces, but it is a
            # data problem, not an instrument-broken signal.
            results.append(
                NegControlResult(
                    concept=concept, spanned_fraction=float("nan"),
                    spanned_fraction_loo=float("nan"), passes=False,
                    in_basis=concept in name_to_col_idx,
                    note="degenerate probe direction (zero vector)",
                )
            )
            continue

        spanned = codified_spanned_fraction(direction, basis.matrix)
        in_basis = concept in name_to_col_idx

        loo = float("nan")
        if leave_one_out and in_basis and basis.matrix.shape[1] > 1:
            col = name_to_col_idx[concept]
            loo_matrix = np.delete(basis.matrix, col, axis=1)
            loo = codified_spanned_fraction(direction, loo_matrix)
            loo_vals.append(loo)

        passes = bool(spanned >= floor)
        note = ""
        if not passes:
            note = f"known concept reads as ALIEN (spanned={spanned:.3f} < {floor})"
        elif not np.isnan(loo) and loo < floor:
            note = (
                f"LOO flag: spanned by OTHER codified dirs only {loo:.3f} < {floor} "
                "(KF-review; may mean Leela holds non-codified structure)"
            )
        spanned_vals.append(spanned)
        results.append(
            NegControlResult(
                concept=concept, spanned_fraction=spanned,
                spanned_fraction_loo=loo, passes=passes,
                in_basis=in_basis, note=note,
            )
        )

    finite = [s for s in spanned_vals if np.isfinite(s)]
    summary = {
        "n_concepts": float(len(results)),
        "min_spanned": float(min(finite)) if finite else float("nan"),
        "mean_spanned": float(np.mean(finite)) if finite else float("nan"),
        "floor": float(floor),
        # all_pass binds on concepts with a VALID direction; degenerate (no-direction) concepts are a
        # data-coverage flag (n_degenerate), not an instrument-broken failure.
        "all_pass": float(all(r.passes for r in results if np.isfinite(r.spanned_fraction))),
        "n_degenerate": float(sum(1 for r in results if not np.isfinite(r.spanned_fraction))),
        "min_loo": float(min(loo_vals)) if loo_vals else float("nan"),
        "mean_loo": float(np.mean(loo_vals)) if loo_vals else float("nan"),
        "n_loo_flagged": float(
            sum(1 for r in results if np.isfinite(r.spanned_fraction_loo)
                and r.spanned_fraction_loo < floor)
        ),
    }
    return results, summary


def assert_negative_control_band(
    basis: CodifiedBasis,
    *,
    floor: float = NEG_CONTROL_SPAN_FLOOR,
) -> tuple[list[NegControlResult], dict[str, float]]:
    """Run the band and RAISE if any known concept reads as alien (§3.2).

    Convenience wrapper for the pod entry point: a failed band means the
    instrument is broken (wrong hook/layer, un-orthonormalized, pooling artifact),
    so we must not report aliens. Raises ``AssertionError`` listing the offenders.

    Returns ``(results, summary)`` on success (band held).
    """
    results, summary = negative_control_band(basis, floor=floor)
    # Only a known concept with a VALID direction that reads alien (finite spanned < floor) means the
    # instrument is broken. A DEGENERATE concept (no positives in the corpus -> no probe direction, nan
    # spanned — e.g. back-rank mate is vanishingly rare in random positions) is a DATA-coverage problem,
    # not instrument-broken; it is flagged in the summary (n_degenerate) but does NOT fail the band.
    failures = [r for r in results if not r.passes and np.isfinite(r.spanned_fraction)]
    if failures:
        lines = "\n".join(
            f"  - {r.concept}: spanned={r.spanned_fraction:.3f} ({r.note})"
            for r in failures
        )
        raise AssertionError(
            "NEGATIVE-CONTROL BAND FAILED — known concept(s) read as ALIEN "
            f"(floor={floor}). The novelty instrument is broken; do NOT report "
            f"aliens. Offenders:\n{lines}"
        )
    return results, summary


def novelty_gap(
    candidate_spanned: float,
    neg_control_summary: dict[str, float],
) -> float:
    """Reportable novelty GAP (stage2_design.md §3.3): candidate novelty MINUS the
    known-concept negative-control novelty band (CLAUDE §8 blind-control rule).

    novelty = 1 - spanned. The gap = candidate_novelty - mean_known_novelty
            = (1 - candidate_spanned) - (1 - mean_known_spanned)
            = mean_known_spanned - candidate_spanned.

    A positive gap ⇒ the candidate is LESS spanned by codified knowledge than the
    average known concept (the alien direction). A gap near zero ⇒ the candidate
    spans the codified basis as much as known concepts do ⇒ the instrument is
    uninformative for it.

    Args:
        candidate_spanned: ``codified_spanned_fraction`` of the candidate.
        neg_control_summary: the ``summary`` dict from
            :func:`negative_control_band` (uses ``mean_spanned``).

    Returns:
        The novelty gap (can be negative).
    """
    mean_known_spanned = neg_control_summary.get("mean_spanned", float("nan"))
    return float(mean_known_spanned - candidate_spanned)


# --- internal helpers -------------------------------------------------------


def _infer_d_model(
    predicate_acts: dict[str, tuple[np.ndarray, np.ndarray]],
    theme_acts: dict[str, tuple[np.ndarray, np.ndarray]],
    sf_acts: tuple[np.ndarray, np.ndarray, list[str]] | None,
) -> int:
    for source in (predicate_acts, theme_acts):
        for X, _ in source.values():
            arr = np.asarray(X)
            if arr.ndim == 2 and arr.shape[1] > 0:
                return int(arr.shape[1])
    if sf_acts is not None:
        arr = np.asarray(sf_acts[0])
        if arr.ndim == 2 and arr.shape[1] > 0:
            return int(arr.shape[1])
    raise ValueError("no activations supplied; cannot infer d_model")


def _check_d(X: np.ndarray, d_model: int, label: str) -> None:
    if X.ndim != 2:
        raise ValueError(f"{label}: activations must be 2-D (n, d), got {X.shape}")
    if X.shape[1] != d_model:
        raise ValueError(
            f"{label}: d_model mismatch {X.shape[1]} != {d_model}"
        )


# Use the residualizer directly when the residual vector is needed (re-export so
# callers don't reach into orthogonality for the same projection).
__all__ = [
    "BasisColumn",
    "CodifiedBasis",
    "NegControlResult",
    "DEFAULT_MIN_PROBE_AUC",
    "NEG_CONTROL_SPAN_FLOOR",
    "TAU_SPAN_PROPOSED",
    "TAU_ORTH_PROPOSED",
    "probe_direction",
    "sf_directions",
    "build_codified_basis",
    "novelty",
    "negative_control_band",
    "assert_negative_control_band",
    "novelty_gap",
    "residualize_against_known",
]
