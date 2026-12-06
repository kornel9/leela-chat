"""Unit tests for the codified-knowledge basis assembler (Stage-2 instrument).

All synthetic — BT4 needs the pod, so we plant known directions in fake pooled
activations and check the assembly + negative-control-band logic:

- a concept whose presence is encoded along a planted direction → its logistic
  probe recovers that direction at high AUC → it enters B_codified;
- a low-AUC (label-independent) concept is EXCLUDED from the basis but still
  recorded + still tested by the band;
- the negative-control band PASSES when every known concept's direction is
  spanned by the basis (the design's >= 0.8 floor), and FAILS LOUDLY when a
  known direction is orthogonal to everything codified (the "a known mate reads
  as alien" failure the band exists to catch);
- the Stockfish-NNUE sub-basis is optional/swappable;
- the novelty + novelty-gap screens compute as designed.
"""
from __future__ import annotations

import numpy as np
import pytest

from leela_chat.features.codified_basis import (
    NEG_CONTROL_SPAN_FLOOR,
    BasisColumn,
    CodifiedBasis,
    assert_negative_control_band,
    build_codified_basis,
    negative_control_band,
    novelty,
    novelty_gap,
    probe_direction,
    sf_directions,
)

D = 24  # synthetic d_model


def _planted_dataset(
    direction_dim: int, *, n: int = 240, gap: float = 6.0, seed: int = 0
) -> tuple[np.ndarray, np.ndarray]:
    """Synthetic pooled activations where label presence shifts ONE coordinate.

    Positives get a +gap shift on ``direction_dim``; everything else is i.i.d.
    noise. A logistic probe should recover ~``e_{direction_dim}`` at AUC ~1.
    """
    rng = np.random.default_rng(seed)
    X = rng.standard_normal((n, D))
    y = np.zeros(n, dtype=np.int64)
    y[: n // 2] = 1
    X[y == 1, direction_dim] += gap
    # shuffle so positives aren't contiguous (CV folds see both classes)
    perm = rng.permutation(n)
    return X[perm], y[perm]


def _noise_dataset(n: int = 240, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """Activations with NO relationship to the label (probe AUC ~0.5)."""
    rng = np.random.default_rng(seed)
    X = rng.standard_normal((n, D))
    y = np.zeros(n, dtype=np.int64)
    y[: n // 2] = 1
    return X, rng.permutation(y)


# === probe_direction =======================================================


def test_probe_direction_recovers_planted_axis():
    """A label encoded on coordinate 3 → probe direction aligns with e3, AUC ~1."""
    X, y = _planted_dataset(3)
    direction, auc = probe_direction(X, y, seed=0)
    assert auc > 0.95, auc
    assert direction.shape == (D,)
    assert pytest.approx(1.0, abs=1e-6) == float(np.linalg.norm(direction))
    # The dominant component is coordinate 3.
    assert int(np.argmax(np.abs(direction))) == 3
    assert abs(direction[3]) > 0.8  # nearly axis-aligned


def test_probe_direction_noise_low_auc():
    """No signal → AUC near chance (so the basis builder will EXCLUDE it)."""
    X, y = _noise_dataset()
    _direction, auc = probe_direction(X, y, seed=0)
    assert auc < 0.85, auc  # comfortably below the 0.9 inclusion floor


def test_probe_direction_single_class_nan_auc():
    """All-one-class label → nan AUC (reported, not crashed)."""
    X = np.random.default_rng(0).standard_normal((40, D))
    y = np.ones(40, dtype=np.int64)
    direction, auc = probe_direction(X, y, seed=0)
    assert np.isnan(auc)
    assert direction.shape == (D,)


# === build_codified_basis ==================================================


def _three_concept_basis(seed: int = 0) -> CodifiedBasis:
    """Two predicates + one theme, each planted on a distinct coordinate."""
    pred = {
        "knight_outpost": _planted_dataset(0, seed=seed),
        "back_rank": _planted_dataset(1, seed=seed + 10),
    }
    themes = {"fork": _planted_dataset(2, seed=seed + 20)}
    return build_codified_basis(predicate_acts=pred, theme_acts=themes, seed=seed)


def test_build_basis_column_layout_and_rank():
    """Three well-separated concepts → 3 columns, rank 3, correct kinds."""
    basis = _three_concept_basis()
    layout = basis.column_layout()
    assert layout["predicate"] == ["predicate:knight_outpost", "predicate:back_rank"]
    assert layout["theme"] == ["theme:fork"]
    assert basis.d_model == D
    assert basis.matrix.shape == (D, 3)
    assert basis.rank == 3  # three orthogonal planted axes


def test_build_basis_excludes_low_auc_concept():
    """A noise concept is recorded but kept OUT of the basis matrix."""
    pred = {
        "knight_outpost": _planted_dataset(0),
        "mush_concept": _noise_dataset(seed=99),
    }
    basis = build_codified_basis(predicate_acts=pred, theme_acts={})
    included = [c.name for c in basis.columns if np.linalg.norm(c.direction) > 0]
    assert "predicate:knight_outpost" in included
    assert "predicate:mush_concept" not in included
    # but the noise concept's direction is STILL retrievable for the band
    assert "mush_concept" in basis.concept_directions
    # and it's flagged as excluded in the provenance
    excluded = [c for c in basis.columns if np.linalg.norm(c.direction) == 0]
    assert any("mush_concept" in c.name and "excluded" in c.note for c in excluded)


def test_build_basis_requires_some_activations():
    with pytest.raises(ValueError, match="no activations"):
        build_codified_basis(predicate_acts={}, theme_acts={})


def test_build_basis_d_model_mismatch_raises():
    good = _planted_dataset(0)
    bad_X = np.random.default_rng(0).standard_normal((100, D + 5))
    bad_y = np.array([0, 1] * 50)
    with pytest.raises(ValueError, match="d_model mismatch"):
        build_codified_basis(
            predicate_acts={"a": good, "b": (bad_X, bad_y)}, theme_acts={}
        )


# === Stockfish-NNUE sub-basis (optional/swappable) =========================


def test_sf_directions_skips_constant_terms():
    """A constant SF term carries no direction; a varying one does."""
    rng = np.random.default_rng(0)
    X = rng.standard_normal((120, D))
    # term 0 = linear in coordinate 5; term 1 = constant; term 2 = linear in coord 7
    S = np.zeros((120, 3))
    S[:, 0] = X[:, 5] * 2.0 + rng.standard_normal(120) * 0.01
    S[:, 1] = 3.14  # constant
    S[:, 2] = X[:, 7] * -1.5 + rng.standard_normal(120) * 0.01
    cols = sf_directions(X, S, ["material", "const_term", "passed"], alpha=0.1)
    names = {c.name for c in cols}
    assert "sf:material" in names
    assert "sf:passed" in names
    assert "sf:const_term" not in names  # constant skipped
    for c in cols:
        assert c.kind == "sf"
        assert pytest.approx(1.0, abs=1e-6) == float(np.linalg.norm(c.direction))


def test_sf_directions_align_with_predictive_axis():
    """The ridge direction for a term linear in coord 5 should weight coord 5 most."""
    rng = np.random.default_rng(2)
    X = rng.standard_normal((200, D))
    S = (X[:, 5] * 4.0).reshape(-1, 1) + rng.standard_normal((200, 1)) * 0.01
    cols = sf_directions(X, S, ["t"], alpha=0.01)
    assert int(np.argmax(np.abs(cols[0].direction))) == 5


def test_basis_includes_optional_sf():
    """Passing sf_acts adds sf columns; omitting it does not."""
    pred = {"knight_outpost": _planted_dataset(0)}
    X = pred["knight_outpost"][0]
    S = (X[:, 4] * 3.0).reshape(-1, 1) + 0.01
    basis_with = build_codified_basis(
        predicate_acts=pred, theme_acts={}, sf_acts=(X, S, ["material"])
    )
    basis_without = build_codified_basis(predicate_acts=pred, theme_acts={})
    assert len(basis_with.column_layout()["sf"]) == 1
    assert len(basis_without.column_layout()["sf"]) == 0


# === negative-control band =================================================


def test_negative_control_band_passes_when_spanned():
    """Every planted concept's own direction is spanned by the basis → all pass."""
    basis = _three_concept_basis()
    results, summary = negative_control_band(basis)
    assert summary["all_pass"] == 1.0
    assert summary["min_spanned"] >= NEG_CONTROL_SPAN_FLOOR
    # each concept reads as essentially NOT alien
    for r in results:
        assert r.spanned_fraction >= NEG_CONTROL_SPAN_FLOOR
        assert r.passes


def test_assert_band_does_not_raise_on_healthy_basis():
    basis = _three_concept_basis()
    results, summary = assert_negative_control_band(basis)
    assert summary["all_pass"] == 1.0
    assert len(results) == 3


def test_negative_control_band_fails_when_known_reads_alien():
    """Inject a known concept whose direction is orthogonal to the basis.

    This is the load-bearing self-test: a known concept that is NOT spanned by
    B_codified must FAIL the band (the "Anastasia's mate reads as alien → the
    instrument is broken" clause, stage2_design.md §3.2).
    """
    basis = _three_concept_basis()
    # Forge a concept direction along a coordinate NO basis column uses (e.g. 15).
    rogue = np.zeros(D)
    rogue[15] = 1.0
    broken = CodifiedBasis(
        matrix=basis.matrix,
        columns=basis.columns,
        concept_directions={**basis.concept_directions, "rogue_mate": rogue},
        d_model=D,
    )
    results, summary = negative_control_band(broken)
    assert summary["all_pass"] == 0.0
    rogue_r = next(r for r in results if r.concept == "rogue_mate")
    assert not rogue_r.passes
    assert rogue_r.spanned_fraction < NEG_CONTROL_SPAN_FLOOR
    assert "ALIEN" in rogue_r.note

    with pytest.raises(AssertionError, match="NEGATIVE-CONTROL BAND FAILED"):
        assert_negative_control_band(broken)


def test_leave_one_out_read_present_for_basis_columns():
    """LOO spanned fraction is computed (may be low when axes are orthogonal)."""
    basis = _three_concept_basis()
    results, _summary = negative_control_band(basis, leave_one_out=True)
    in_basis = [r for r in results if r.in_basis]
    assert len(in_basis) == 3
    # With three ORTHOGONAL planted axes, removing a column leaves the concept
    # un-spanned by the rest — so LOO is ~0 and should be FLAGGED (a finding, not
    # an instrument-broken signal; the binding read is the full-basis span).
    for r in in_basis:
        assert np.isfinite(r.spanned_fraction_loo)
        assert r.spanned_fraction_loo < NEG_CONTROL_SPAN_FLOOR
        # the full-basis read still passes (binding gate)
        assert r.passes


def test_degenerate_probe_direction_flagged_not_crashed():
    """A concept whose probe gave a zero direction is reported as a flag."""
    basis = CodifiedBasis(
        matrix=np.eye(D)[:, :2],
        columns=[
            BasisColumn(name="predicate:a", kind="predicate", direction=np.eye(D)[:, 0]),
            BasisColumn(name="predicate:b", kind="predicate", direction=np.eye(D)[:, 1]),
        ],
        concept_directions={"a": np.eye(D)[:, 0], "dead": np.zeros(D)},
        d_model=D,
    )
    results, summary = negative_control_band(basis)
    dead = next(r for r in results if r.concept == "dead")
    assert not dead.passes
    assert "degenerate" in dead.note
    assert np.isnan(dead.spanned_fraction)


# === novelty + gap screens =================================================


def test_novelty_orthogonal_is_high_spanned_is_zero():
    basis = _three_concept_basis()
    rogue = np.zeros(D)
    rogue[15] = 1.0  # a coordinate NONE of the (real, slightly-noisy) probe
    # directions dominate — so it is nearly (not exactly, since probe directions
    # leak a little onto other coords) orthogonal to everything codified.
    assert novelty(rogue, basis) > 0.95
    # a vector inside the span has ~0 novelty
    spanned_v = basis.matrix[:, 0].copy()
    assert novelty(spanned_v, basis) == pytest.approx(0.0, abs=1e-6)


def test_novelty_gap_positive_for_alien_candidate():
    """An orthogonal candidate has a positive novelty gap vs the known band."""
    basis = _three_concept_basis()
    _results, summary = negative_control_band(basis)
    rogue = np.zeros(D)
    rogue[15] = 1.0
    cand_spanned = 1.0 - novelty(rogue, basis)  # ~0
    gap = novelty_gap(cand_spanned, summary)
    # mean known spanned (~1) minus candidate spanned (~0) → strongly positive
    assert gap > 0.8


def test_novelty_gap_near_zero_for_known_like_candidate():
    """A candidate that spans as much as known concepts → gap ~0 (uninformative)."""
    basis = _three_concept_basis()
    _results, summary = negative_control_band(basis)
    known_like = basis.matrix[:, 0].copy()  # a known direction
    cand_spanned = 1.0 - novelty(known_like, basis)  # ~1
    gap = novelty_gap(cand_spanned, summary)
    assert abs(gap) < 0.1
