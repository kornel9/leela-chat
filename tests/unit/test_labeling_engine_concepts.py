"""Unit tests for Stage-1b labeling: the [E] reasoning-bound concepts (pure
functions of a hand-built EngineSignals — no engine) + centralization [P] +
the engine-signal helpers + the registry.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.centralization import detect_centralization
from leela_chat.labeling.compensation import detect_compensation
from leela_chat.labeling.critical_position import detect_critical_position
from leela_chat.labeling.divergence import detect_policy_vs_search_divergence
from leela_chat.labeling.engine_signals import (
    EngineSignals,
    count_forcing_moves,
    material_balance,
)
from leela_chat.labeling.fortress import detect_fortress
from leela_chat.labeling.initiative import detect_initiative
from leela_chat.labeling.registry import CALIBRATION
from leela_chat.labeling.zugzwang import detect_zugzwang

_B = chess.Board()  # the [E] predicates are pure signal functions; board is unused


def _sig(**kw) -> EngineSignals:
    base = dict(side_to_move="white", material_balance=0,
                side_forcing_count=0, opp_forcing_count=0)
    base.update(kw)
    return EngineSignals(**base)


# === pure helpers ===========================================================

def test_material_balance_startpos_zero():
    assert material_balance(chess.Board()) == 0


def test_material_balance_side_relative():
    # White up a knight, white to move → +3; same position black to move → -3.
    w = chess.Board("4k3/8/8/8/8/4N3/8/4K3 w - - 0 1")
    b = chess.Board("4k3/8/8/8/8/4N3/8/4K3 b - - 0 1")
    assert material_balance(w) == 3 and material_balance(b) == -3


def test_count_forcing_startpos_zero():
    assert count_forcing_moves(chess.Board()) == 0


# === compensation ===========================================================

def test_compensation_down_but_holding():
    assert detect_compensation(_B, signals=_sig(material_balance=-3, sf_eval_cp=-20)).present is True

def test_compensation_down_and_losing():
    assert detect_compensation(_B, signals=_sig(material_balance=-3, sf_eval_cp=-300)).present is False

def test_compensation_not_down():
    assert detect_compensation(_B, signals=_sig(material_balance=0, sf_eval_cp=50)).present is False


# === fortress ===============================================================

def test_fortress_down_piece_holds_and_stable():
    assert detect_fortress(_B, signals=_sig(material_balance=-5, sf_eval_cp=-50, sf_eval_deep_cp=-60)).present is True

def test_fortress_losing_not_a_hold():
    assert detect_fortress(_B, signals=_sig(material_balance=-5, sf_eval_cp=-400, sf_eval_deep_cp=-420)).present is False

def test_fortress_breakthrough_not_stable():
    assert detect_fortress(_B, signals=_sig(material_balance=-5, sf_eval_cp=-50, sf_eval_deep_cp=-300)).present is False

def test_fortress_not_down_enough():
    assert detect_fortress(_B, signals=_sig(material_balance=-1, sf_eval_cp=-20, sf_eval_deep_cp=-20)).present is False

def test_fortress_down_but_winning_is_not_a_fortress():
    # Regression (Stage-2 calibration retro): down material but eval strongly
    # POSITIVE is compensation / a winning sac, NOT a fortress (which holds near
    # a draw). The missing upper bound mislabeled these and scored AUC 0.949.
    assert detect_fortress(_B, signals=_sig(material_balance=-3, sf_eval_cp=643, sf_eval_deep_cp=679)).present is False


# === initiative =============================================================

def test_initiative_forcing_asymmetry():
    assert detect_initiative(_B, signals=_sig(side_forcing_count=6, opp_forcing_count=2, sf_eval_cp=0)).present is True

def test_initiative_symmetric_forcing():
    assert detect_initiative(_B, signals=_sig(side_forcing_count=3, opp_forcing_count=3, sf_eval_cp=0)).present is False

def test_initiative_worse_eval_kills_it():
    assert detect_initiative(_B, signals=_sig(side_forcing_count=6, opp_forcing_count=2, sf_eval_cp=-200)).present is False


# === critical_position ======================================================

def test_critical_wide_gap():
    s = _sig(sf_multipv_cp=(("a1a2", 300), ("b1b2", 50)))
    assert detect_critical_position(_B, signals=s).present is True

def test_critical_narrow_gap():
    s = _sig(sf_multipv_cp=(("a1a2", 300), ("b1b2", 250)))
    assert detect_critical_position(_B, signals=s).present is False

def test_critical_single_line():
    assert detect_critical_position(_B, signals=_sig(sf_multipv_cp=(("a1a2", 300),))).present is False


# === divergence (crown jewel) ===============================================

def test_divergence_search_rescues_low_policy_move():
    s = _sig(mcts_bestmove_uci="d8d4", policy_top_uci="b8b1",
             policy_ranked_ucis=("b8b1", "b8c8", "d8d4"))
    lab = detect_policy_vs_search_divergence(_B, signals=s)
    assert lab.present is True
    assert lab.detail["policy_rank_of_search_best"] == 3

def test_divergence_search_agrees_with_policy():
    s = _sig(mcts_bestmove_uci="b8b1", policy_top_uci="b8b1",
             policy_ranked_ucis=("b8b1", "b8c8", "d8d4"))
    assert detect_policy_vs_search_divergence(_B, signals=s).present is False

def test_divergence_search_move_was_policy_second():
    # search-best differs from policy-top but was the policy #2 → not "rescued".
    s = _sig(mcts_bestmove_uci="d8d4", policy_top_uci="b8b1",
             policy_ranked_ucis=("b8b1", "d8d4", "b8c8"))
    assert detect_policy_vs_search_divergence(_B, signals=s).present is False


# === zugzwang (E/T bridge) ==================================================

def test_zugzwang_engine_arm_deprecated_does_not_fire():
    # [E] arm DEPRECATED (ADR-0030 predicate triage): a strong null-vs-best margin
    # no longer fires zugzwang — the engine proxy can't separate it from a depth artifact.
    lab = detect_zugzwang(_B, signals=_sig(null_move_eval_cp=150, sf_eval_cp=20))
    assert lab.present is False and lab.detail["E_arm_deprecated"] is True

def test_zugzwang_theme_arm():
    lab = detect_zugzwang(_B, signals=_sig(puzzle_themes=("zugzwang", "endgame")))
    assert lab.present is True and lab.label_source == "T"

def test_zugzwang_no_signal():
    assert detect_zugzwang(_B, signals=_sig(null_move_eval_cp=50, sf_eval_cp=20)).present is False

def test_zugzwang_no_engine_fire_even_on_huge_margin():
    # The [E] arm is gone (deprecated): even a huge null-vs-best margin (the old
    # depth-artifact case) does not fire — only the [T] theme labels zugzwang.
    lab = detect_zugzwang(_B, signals=_sig(null_move_eval_cp=4344, sf_eval_cp=774))
    assert lab.present is False


# === centralization [P] =====================================================

def test_centralization_present_on_central_pieces():
    b = chess.Board("4k3/8/8/4N3/3QN3/8/8/4K3 w - - 0 1")  # Qd4 + Ne4 + Ne5
    lab = detect_centralization(b)
    assert lab.present is True and lab.detail["score"] >= 6.0

def test_centralization_absent_startpos():
    assert detect_centralization(chess.Board()).present is False


# === registry ===============================================================

# The Phase-3 calibration set (the original 10) plus the additive Atlas
# known-concept battery [P] predicates (recon §2.0: a distinct, additive set).
CALIBRATION_10 = {
    "in_check", "knight_outpost", "passed_pawn", "centralization",
    "policy_vs_search_divergence", "critical_position", "initiative",
    "compensation", "fortress", "zugzwang",
}
ATLAS_BATTERY_P = {
    "knight_fork", "iqp", "back_rank",
    # Atlas Wave-1 motif pairs (static + threatened ~1-ply forms).
    "fork", "fork_threatened",
    "pin", "pin_threatened",
    "skewer", "skewer_threatened",
    "discovered", "discovered_threatened",
}


def test_registry_has_phase3_calibration_concepts():
    # The original Phase-3 calibration set is intact ...
    assert CALIBRATION_10 <= set(CALIBRATION)
    # ... and the registry is exactly that set plus the Atlas [P] battery.
    assert set(CALIBRATION) == CALIBRATION_10 | ATLAS_BATTERY_P

def test_registry_needs_signals_flags():
    # [P] predicates (board-only) carry needs_signals=False; [E]/[T] carry True.
    p_only = {"in_check", "knight_outpost", "passed_pawn", "centralization"} | ATLAS_BATTERY_P
    for key, spec in CALIBRATION.items():
        assert spec.needs_signals == (key not in p_only), key
        assert spec.concept == key

def test_registry_knight_outpost_is_correct_variant():
    # The registered fn is the CORRECT predicate (False on the challengeable knight),
    # never the planted-wrong one.
    spec = CALIBRATION["knight_outpost"]
    challengeable = chess.Board("4k3/5p2/8/4N3/3P4/8/8/4K3 w - - 0 1")
    assert spec.fn(challengeable).present is False
