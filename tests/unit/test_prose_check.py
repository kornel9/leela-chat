"""Prose-usefulness check tests (build #4) — fake LLM, no network.

Certifies the machinery: a prompt is built from ONLY the concept's finding, and
citation detection fires iff the concept vocabulary appears. The value judgment
is KF's; this only verifies the automatable vocabulary-detection layer.
"""
from __future__ import annotations

from leela_chat.probes.prose_check import (
    CONCEPT_VOCAB,
    build_prompt,
    prose_usefulness_check,
)


def test_prompt_contains_only_the_finding_and_concept():
    p = build_prompt("knight_outpost", {"present": True, "square": 36, "n_outposts": 1})
    assert "knight_outpost" in p and "square" in p
    # Rule-1 guard surfaced in the prompt: don't invent.
    assert "Do not invent" in p


def test_citation_detected_when_vocabulary_present():
    def fake_llm(_prompt: str) -> str:
        return "The knight sits on a powerful outpost the opponent cannot challenge."
    r = prose_usefulness_check("knight_outpost", {"present": True}, complete=fake_llm)
    assert r.cited is True
    assert "outpost" in r.matched_terms


def test_citation_absent_when_vocabulary_missing():
    def fake_llm(_prompt: str) -> str:
        return "White is slightly better and should continue developing."
    r = prose_usefulness_check("knight_outpost", {"present": True}, complete=fake_llm)
    assert r.cited is False
    assert r.matched_terms == ()


def test_divergence_vocab_is_chess_words_not_numbers():
    # KF direction: the divergence sentence must read in CHESS words, not numbers.
    # The detector's vocab for the crown jewel is all natural-language phrasing.
    assert all(not any(ch.isdigit() for ch in term)
               for term in CONCEPT_VOCAB["policy_vs_search_divergence"])


def test_every_calibration_concept_has_vocab():
    from leela_chat.labeling.registry import CALIBRATION
    for concept in CALIBRATION:
        assert concept in CONCEPT_VOCAB, concept
