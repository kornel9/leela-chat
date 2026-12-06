"""Unit tests for the eval grader — no GPU, no LLM, no engines.

Covers the pure scoring (pass predicate, must_mention/must_not_mention matching),
the position loader (SAN->Move, fail-fast, back-compat), the defensive judge
parse, and the calibration κ math. The end-to-end pipeline (real handler + LLM +
judge) is exercised by the ``--positions 1`` pod smoke, not here.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from leela_chat.eval.calibrate_judge import _cohen_kappa
from leela_chat.eval.grader import (
    SEMANTIC_T,
    must_mention_coverage,
    must_not_mention_violations,
    score_prose,
)
from leela_chat.eval.positions import load_positions
from leela_chat.eval.types import GroundTruth, JudgeVerdict

_STARTPOS = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def _verdict(semantic: float = 0.8, grounded: bool = True, flags=None, insight: float = 0.8) -> JudgeVerdict:
    return JudgeVerdict(
        semantic_score=semantic, insight_score=insight, grounded=grounded,
        confabulation_flags=flags or [],
    )


def _score(prose="a quiet developing move", source="llm", validation_ok=True, gt=None, verdict=None,
           gate_insight=False):
    return score_prose(
        position_id="t", handler="why_this_move", prose=prose, source=source,
        validation_ok=validation_ok, ground_truth=gt or GroundTruth(),
        verdict=verdict or _verdict(), gate_insight=gate_insight,
    )


# --- must_mention (SOFT, substring) ---------------------------------------
def test_must_mention_empty_is_full_coverage():
    assert must_mention_coverage([], "anything") == 1.0


def test_must_mention_substring_synonym():
    assert must_mention_coverage([["develop"]], "rapid development of pieces") == 1.0


def test_must_mention_partial_coverage():
    assert must_mention_coverage([["outpost"], ["d5"]], "the knight is on d5") == 0.5


def test_must_mention_or_group_any_member():
    assert must_mention_coverage([["develop", "piece activity"]], "good piece activity") == 1.0


# --- must_not_mention (HARD, word-boundary) -------------------------------
def test_must_not_mention_no_false_positive_on_substring():
    # 'mate' must NOT match 'material' or 'checkmate'
    assert must_not_mention_violations([["mate"]], "a small material edge") == []
    assert must_not_mention_violations([["mate"]], "it avoids checkmate ideas") == []


def test_must_not_mention_hits_whole_word():
    assert must_not_mention_violations([["mate"]], "it is mate next move") == ["mate"]


def test_must_not_mention_multiword_phrase():
    assert must_not_mention_violations([["mate in"]], "this is mate in two") == ["mate in"]


def test_must_not_mention_one_hit_per_group():
    gt_groups = [["sac", "sacrifice"]]
    assert must_not_mention_violations(gt_groups, "a clean sacrifice") == ["sacrifice"]


# --- pass predicate -------------------------------------------------------
def test_pass_when_llm_grounded_no_violation_high_semantic():
    assert _score().passed is True


def test_templated_is_fail_even_if_grounded_and_validated():
    # critique #4: a templated answer is grounded-by-construction but means the
    # LLM translation FAILED twice — it must never pass silently.
    s = _score(source="templated", validation_ok=True, verdict=_verdict(0.95, True))
    assert s.passed is False
    assert any("source=" in r for r in s.fail_reasons)


def test_ungrounded_is_fail():
    s = _score(verdict=_verdict(0.95, grounded=False, flags=["invented mate"]))
    assert s.passed is False


def test_low_semantic_is_fail():
    s = _score(verdict=_verdict(SEMANTIC_T - 0.01, grounded=True))
    assert s.passed is False


def test_low_insight_passes_when_gate_off():
    # ADR-0020 (demote): insight is a REPORTED METRIC by default. A grounded,
    # accurate read-out (low insight) must PASS when gate_insight is off — gating
    # an uncalibrated dimension is what the gate-the-gate rule forbids.
    from leela_chat.eval.grader import INSIGHT_T
    s = _score(verdict=_verdict(semantic=0.95, grounded=True, insight=INSIGHT_T - 0.1), gate_insight=False)
    assert s.passed is True
    assert not any("insight" in r for r in s.fail_reasons)


def test_low_insight_fails_when_gate_on():
    # Re-arm path (after insight calibration): gate_insight=True makes the read-out fail.
    from leela_chat.eval.grader import INSIGHT_T
    s = _score(verdict=_verdict(semantic=0.95, grounded=True, insight=INSIGHT_T - 0.1), gate_insight=True)
    assert s.passed is False
    assert any("insight" in r for r in s.fail_reasons)


def test_insightful_grounded_answer_passes():
    s = _score(verdict=_verdict(semantic=0.9, grounded=True, insight=0.8))
    assert s.passed is True


def test_must_not_mention_violation_is_hard_fail():
    s = _score(prose="a nice sacrifice wins", gt=GroundTruth(must_not_mention=[["sacrifice"]]))
    assert s.passed is False
    assert s.must_not_mention_violations == ["sacrifice"]


def test_validation_failed_is_fail():
    assert _score(source="llm", validation_ok=False).passed is False


def test_must_mention_miss_does_not_veto_pass():
    # critique #3: must_mention is SOFT — a lexical miss must NOT fail a grounded,
    # high-semantic answer (the judge owns semantic coverage).
    s = _score(
        prose="the knight is excellently placed on d5",
        gt=GroundTruth(must_mention=[["outpost"]]),  # not literally present
        verdict=_verdict(0.8, True),
    )
    assert s.must_mention_coverage == 0.0
    assert s.passed is True


# --- position loader ------------------------------------------------------
def _write_yaml(tmp_path, body: str):
    p = tmp_path / "ev.yaml"
    p.write_text(body)
    return p


def test_loader_old_style_backcompat(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: a
    fen: {_STARTPOS}
    handler: what_is_leela_seeing
    question: what is leela seeing?
    ground_truth:
      best_move_san: e4
      reasoning_tags: [center]
    added: 2026-06-05
""")
    pos = load_positions(y)
    assert len(pos) == 1
    assert pos[0].handler == "what_is_leela_seeing"
    assert pos[0].move_san is None
    assert pos[0].ground_truth.best_move_san == "e4"
    assert pos[0].ground_truth.must_mention == []  # absent -> empty


def test_loader_move_handler_requires_move(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: b
    fen: {_STARTPOS}
    handler: why_this_move
    question: why?
    added: 2026-06-05
""")
    with pytest.raises(ValueError, match="requires a `move`"):
        load_positions(y)


def test_loader_illegal_focal_move_fails_at_load(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: c
    fen: {_STARTPOS}
    handler: why_this_move
    move: Qh5
    question: why?
    added: 2026-06-05
""")
    with pytest.raises(ValueError, match="illegal"):
        load_positions(y)


def test_loader_normalizes_or_groups(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: d
    fen: {_STARTPOS}
    handler: what_is_leela_seeing
    question: q
    ground_truth:
      must_mention:
        - outpost
        - [develop, development]
      must_not_mention:
        - sacrifice
    added: 2026-06-05
""")
    gt = load_positions(y)[0].ground_truth
    assert gt.must_mention == [["outpost"], ["develop", "development"]]
    assert gt.must_not_mention == [["sacrifice"]]


def test_loader_unknown_handler_fails(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: e
    fen: {_STARTPOS}
    handler: not_a_handler
    question: q
    added: 2026-06-05
""")
    with pytest.raises(ValueError, match="unknown handler"):
        load_positions(y)


def test_loader_filters(tmp_path):
    y = _write_yaml(tmp_path, f"""
positions:
  - id: w1
    fen: {_STARTPOS}
    handler: what_is_leela_seeing
    question: q
    added: 2026-06-05
  - id: m1
    fen: {_STARTPOS}
    handler: why_this_move
    move: e4
    question: q
    added: 2026-06-05
""")
    assert [p.id for p in load_positions(y, handler="why_this_move")] == ["m1"]
    assert [p.id for p in load_positions(y, position_id="w1")] == ["w1"]
    assert len(load_positions(y, limit=1)) == 1


# --- defensive judge parse + calibration math -----------------------------
def test_judge_parse_extracts_embedded_json():
    from leela_chat.eval import judge as J
    v = J._parse_verdict(
        'reasoning... {"semantic_score":0.7,"grounded":true,"confabulation_flags":[]} trailing',
        SimpleNamespace(model="m"),
    )
    assert v.semantic_score == 0.7 and v.grounded is True


def test_judge_parse_fails_closed_on_garbage():
    from leela_chat.eval import judge as J
    v = J._parse_verdict("no json here at all", SimpleNamespace(model="m"))
    assert v.grounded is False and v.semantic_score == 0.0 and v.confabulation_flags


def test_judge_parse_clamps_out_of_range():
    from leela_chat.eval import judge as J
    v = J._parse_verdict('{"semantic_score": 9.0, "grounded": false}', SimpleNamespace(model="m"))
    assert v.semantic_score == 1.0


def test_cohen_kappa_bounds():
    assert _cohen_kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    assert _cohen_kappa([1, 0], [0, 1]) == -1.0


def test_auc_separation():
    from leela_chat.eval.calibrate_judge import _auc
    assert _auc([0.9, 0.8, 0.2, 0.1], [1, 1, 0, 0]) == 1.0   # perfect
    assert _auc([0.1, 0.2, 0.8, 0.9], [1, 1, 0, 0]) == 0.0   # reversed
    assert _auc([0.5, 0.5], [1, 0]) == 0.5                   # ties → 0.5


def test_spearman_monotonic():
    from leela_chat.eval.calibrate_judge import _spearman
    assert _spearman([1, 2, 3, 4], [0.0, 0.5, 0.5, 1.0]) >= 0.9
    assert round(_spearman([1, 2, 3, 4], [4, 3, 2, 1]), 2) == -1.0


def test_best_cutoff_recovers_split():
    from leela_chat.eval.calibrate_judge import _best_cutoff
    # judge scores separate human read-out (label 0) from pass-worthy (label 1) at ~0.45
    cut, k = _best_cutoff([0.2, 0.3, 0.4, 0.5, 0.6, 0.7], [0, 0, 0, 1, 1, 1])
    assert 0.4 <= cut <= 0.5
    assert k == 1.0
