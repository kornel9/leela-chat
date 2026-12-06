"""Unit tests for ``compute_adaptive_multipv`` (Chunk 7c.8).

Verifies the policy-character → multipv mapping per ADR-0015's
contract. Synthetic distributions cover each branch of the mapping;
the test also pins per-mode cap behaviour.
"""
from __future__ import annotations

import math

import pytest

from leela_chat.extractors.adaptive_multipv import (
    PER_MODE_CAP,
    compute_adaptive_multipv,
    policy_entropy_normalized,
)


# === policy_entropy_normalized ============================================


def test_entropy_zero_on_empty_input():
    assert policy_entropy_normalized([]) == 0.0


def test_entropy_zero_on_single_candidate():
    """Single candidate has no distribution to disperse over;
    convention 0.0 (matches the "all probability on one move" intuition)."""
    assert policy_entropy_normalized([100.0]) == 0.0


def test_entropy_one_on_uniform_distribution():
    """Uniform distribution = maximum entropy = 1.0 (normalized)."""
    assert math.isclose(
        policy_entropy_normalized([20.0, 20.0, 20.0, 20.0, 20.0]),
        1.0, rel_tol=1e-6,
    )


def test_entropy_low_on_dominant_top():
    """A dominant top move produces low normalized entropy."""
    e = policy_entropy_normalized([90.0, 3.0, 3.0, 2.0, 2.0])
    assert 0.20 < e < 0.40


def test_entropy_handles_zero_entries_per_convention():
    """Zero-policy entries contribute nothing (0*log(0) = 0); they're
    skipped before normalization. [50, 50, 0, 0, 0] is effectively a
    two-element uniform distribution."""
    e_with_zeros = policy_entropy_normalized([50.0, 50.0, 0.0, 0.0, 0.0])
    e_no_zeros = policy_entropy_normalized([50.0, 50.0])
    # Both: 2 candidates with equal mass = uniform over 2 → max entropy
    # → normalized 1.0. The zeros are pruned identically.
    assert math.isclose(e_with_zeros, 1.0, rel_tol=1e-6)
    assert math.isclose(e_no_zeros, 1.0, rel_tol=1e-6)


def test_entropy_renormalizes_when_pcts_dont_sum_to_100():
    """top_moves may be truncated to top-N so policy_pcts can sum to
    less than 100%; entropy is computed over the renormalized
    distribution (the remaining tail isn't visible)."""
    # Top-2 from a longer distribution: 50% + 30% = 80% captured.
    # Renormalized: [50/80, 30/80] = [0.625, 0.375].
    # Raw entropy: -0.625*ln(0.625) - 0.375*ln(0.375) ≈ 0.6616 nats.
    # Max entropy ln(2) ≈ 0.6931. Normalized ≈ 0.9544.
    e = policy_entropy_normalized([50.0, 30.0])
    assert math.isclose(e, 0.9544, abs_tol=0.001)


# === compute_adaptive_multipv ==============================================


@pytest.mark.parametrize("mode,expected_cap", [
    ("quick", 3),
    ("deep", 10),  # KF away-run review 2026-06-13 (ADR-0015 amendment): 8→10
                   # (multipv=10 = 1.85x, under the 2x trigger) + visit floor.
])
def test_per_mode_cap_table_matches_constants(mode, expected_cap):
    """Sanity guard: PER_MODE_CAP matches the values quick/deep ADRs assume."""
    assert PER_MODE_CAP[mode] == expected_cap


def test_dominant_top_returns_2():
    """top_prob > 0.70 AND normalized entropy < 0.60 → base 2."""
    # [80, 8, 6, 3, 2] → top=0.80, n_ent ≈ 0.45.
    multipv = compute_adaptive_multipv(top_prob=0.80, policy_entropy=0.45, mode="deep")
    assert multipv == 2


def test_dominant_top_quick_mode_still_2():
    """Quick cap (3) doesn't shrink dominant's 2 further."""
    multipv = compute_adaptive_multipv(top_prob=0.80, policy_entropy=0.45, mode="quick")
    assert multipv == 2


def test_moderate_top_returns_5():
    """Default 7b case (the original hardcoded multipv=5) preserved."""
    # [50, 25, 15, 7, 3] → top=0.50, n_ent ≈ 0.82.
    multipv = compute_adaptive_multipv(top_prob=0.50, policy_entropy=0.82, mode="deep")
    assert multipv == 5


def test_moderate_top_quick_mode_caps_to_3():
    """The 7b default (5) caps to 3 in quick mode."""
    multipv = compute_adaptive_multipv(top_prob=0.50, policy_entropy=0.82, mode="quick")
    assert multipv == 3


def test_contested_returns_10_in_deep():
    """top_prob < 0.30 AND normalized entropy > 0.85 → base 10, deep cap 10.

    KF away-run review (2026-06-13) raised the deep cap 8→10, so the
    contested mapping's base (10) now passes through uncapped in deep.
    """
    # [25, 22, 20, 18, 15] → top=0.25, n_ent ≈ 0.99.
    multipv = compute_adaptive_multipv(top_prob=0.25, policy_entropy=0.99, mode="deep")
    assert multipv == 10


def test_contested_quick_mode_caps_to_3():
    """Contested → base 10 caps to 3 in quick mode."""
    multipv = compute_adaptive_multipv(top_prob=0.25, policy_entropy=0.99, mode="quick")
    assert multipv == 3


def test_naturally_flat_caps_to_per_mode():
    """Naturally flat → base 15. Deep cap 10 (post KF 2026-06-13); quick cap 3."""
    # Strongly flat: top=0.15, n_ent very close to 1.0.
    deep = compute_adaptive_multipv(top_prob=0.15, policy_entropy=0.97, mode="deep")
    quick = compute_adaptive_multipv(top_prob=0.15, policy_entropy=0.97, mode="quick")
    # Both flat (base 15) and contested (base 10) cap to 10 in deep now;
    # the cap masks the distinction. Quick caps both to 3.
    assert deep == 10
    assert quick == 3


def test_walkthrough_rxd4_synthetic_picks_moderate_5():
    """Sanity: the canonical walkthrough_rxd4 policy [33, 16, 12, 11, 9]
    (per ADR-0009's Lc0 top-5) lands in the moderate branch (base 5).
    This is the position where the 7b hardcoded multipv=5 was set;
    adaptive-multipv preserves that default for it.
    """
    pcts = [33.0, 16.4, 11.9, 10.6, 9.1]
    n_ent = policy_entropy_normalized(pcts)
    multipv = compute_adaptive_multipv(
        top_prob=pcts[0] / 100.0,
        policy_entropy=n_ent,
        mode="deep",
    )
    assert multipv == 5


def test_unknown_mode_falls_back_to_5_cap():
    """Defensive: an unknown mode string falls back to the original
    7b default (5) rather than raising. PER_MODE_CAP.get uses default=5.
    """
    multipv = compute_adaptive_multipv(
        top_prob=0.15, policy_entropy=0.99, mode="future_mode_x",  # type: ignore[arg-type]
    )
    # Naturally-flat base 15 caps to 5 (the get-default).
    assert multipv == 5


def test_returned_value_is_always_at_least_1():
    """No path should produce multipv < 1 — even with degenerate inputs."""
    # Forcing edge values.
    cases = [
        {"top_prob": 0.99, "policy_entropy": 0.0, "mode": "quick"},
        {"top_prob": 0.0,  "policy_entropy": 1.0, "mode": "quick"},
        {"top_prob": 0.50, "policy_entropy": 0.50, "mode": "deep"},
    ]
    for c in cases:
        assert compute_adaptive_multipv(**c) >= 1  # type: ignore[arg-type]


# === select_reported_children (KF 2026-06-13 visit-driven inclusion floor) ===

from leela_chat.extractors.adaptive_multipv import (  # noqa: E402
    VISIT_INCLUSION_SHARE,
    select_reported_children,
)


class _Child:
    """Minimal visits-bearing stand-in for MCTSChild."""
    def __init__(self, uci: str, visits: int):
        self.uci = uci
        self.visits = visits


def _kids(*pairs):
    """Build visits-descending children from (uci, visits) pairs."""
    return [_Child(u, v) for u, v in pairs]


def test_inclusion_floor_keeps_search_rescued_low_rank_move():
    """A 6th-by-visits move above the 5% floor survives a top_n=5 cut."""
    # 7 children; the 6th has 8% share (above 5%), the 7th has 1%.
    kids = _kids(("a", 4000), ("b", 1500), ("c", 1200), ("d", 1000),
                 ("e", 900), ("f", 900), ("g", 100))  # total = 9600
    out = select_reported_children(kids, total_nodes_searched=9600, top_n=5)
    ucis = [c.uci for c in out]
    assert "f" in ucis  # 900/9600 = 9.4% ≥ 5% → kept despite rank 6
    assert "g" not in ucis  # 100/9600 ≈ 1% < 5% → dropped
    assert ucis[:5] == ["a", "b", "c", "d", "e"]  # top-5 order preserved


def test_inclusion_floor_noop_when_tail_below_floor():
    """No child beyond top_n reaches the floor → plain top-N slice."""
    kids = _kids(("a", 5000), ("b", 2000), ("c", 1500), ("d", 1000),
                 ("e", 400), ("f", 100))  # total = 10000; f=1%, e=4%
    out = select_reported_children(kids, total_nodes_searched=10000, top_n=5)
    assert [c.uci for c in out] == ["a", "b", "c", "d", "e"]


def test_inclusion_floor_zero_total_degrades_to_slice():
    kids = _kids(("a", 0), ("b", 0), ("c", 0))
    out = select_reported_children(kids, total_nodes_searched=0, top_n=2)
    assert [c.uci for c in out] == ["a", "b"]


def test_inclusion_floor_fewer_children_than_top_n():
    kids = _kids(("a", 100), ("b", 50))
    out = select_reported_children(kids, total_nodes_searched=150, top_n=5)
    assert [c.uci for c in out] == ["a", "b"]


def test_inclusion_floor_share_constant_is_5pct():
    assert VISIT_INCLUSION_SHARE == 0.05
