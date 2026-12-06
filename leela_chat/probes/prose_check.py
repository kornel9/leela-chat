"""Prose-usefulness check (plan build #4 — honestly renamed from "behavioral test").

ADR-0007 named a "behavioral test" in the probe gate. It is NOT a network-use
test: encoding ≠ use is a CAUSAL question (Phase 6), structurally out of Phase-3
scope. What this actually measures is GROUNDING/USEFULNESS: given a concept's
findings JSON, does the translator LLM spontaneously CITE the concept (in the
coach vocabulary) when describing the position? A signal KF judges — the
automatable part is vocabulary detection; the value judgment is KF's.

Decoupled from the LLM client: takes an injectable ``complete(prompt) -> str``
so it's testable with a fake and wired to the real translator at call time
(Rule 1 still holds upstream — this only checks whether the concept's own
vocabulary surfaces, it does not let the LLM invent chess facts).
"""
from __future__ import annotations

import json
from typing import Callable

from pydantic import BaseModel, ConfigDict

# Per-concept vocabulary for citation detection (calibration set). Extends via
# coach_lexicon.md ([lex] terms). Lowercased substring match on the prose.
CONCEPT_VOCAB: dict[str, tuple[str, ...]] = {
    "in_check": ("check", "in check", "checked"),
    "knight_outpost": ("outpost", "strong knight", "anchored", "unchallengeable knight"),
    "passed_pawn": ("passed pawn", "passer", "passed"),
    "centralization": ("central", "centraliz", "in the center", "centre"),
    # Atlas known-concept battery [P] predicates.
    "knight_fork": ("fork", "forks", "forked", "double attack"),
    "iqp": ("isolated", "isolani", "isolated queen's pawn", "isolated d-pawn",
            "isolated pawn"),
    "back_rank": ("back rank", "back-rank", "back rank mate", "back-rank mate",
                  "back rank weakness"),
    # Atlas Wave-1 motif pairs (static + threatened ~1-ply forms). The threatened
    # forms share the motif's vocabulary plus threat-framing words ("threatens",
    # "wins ... with", "would"); KF judges value, this only feeds citation detection.
    "fork": ("fork", "forks", "forked", "double attack", "forking"),
    "fork_threatened": ("fork", "forks", "threatens a fork", "forking", "double attack",
                        "would fork", "threatens to fork"),
    "pin": ("pin", "pinned", "pinning", "pin against", "absolute pin"),
    "pin_threatened": ("pin", "pinned", "pinning", "threatens a pin", "would pin",
                       "threatens to pin"),
    "skewer": ("skewer", "skewered", "skewering", "x-ray"),
    "skewer_threatened": ("skewer", "skewered", "skewering", "threatens a skewer",
                         "would skewer", "threatens to skewer"),
    "discovered": ("discovered attack", "discovered", "discovery", "x-ray", "battery"),
    "discovered_threatened": ("discovered attack", "discovered check", "discovery",
                             "uncovers", "threatens a discovered", "would uncover",
                             "discovered"),
    "policy_vs_search_divergence": ("first instinct", "deeper look", "search reveals",
                                    "on reflection", "second glance", "rethink", "calculation shows",
                                    # widened after the Stage-2 prose check false-negatived
                                    # genuinely-correct divergence prose (KF eyeball caught it):
                                    "divergence", "policy", "instinct", "pattern-recognition",
                                    "pattern recognition", "deeper calculation", "non-obvious",
                                    "search prefers", "search identifies", "requires calculation"),
    "critical_position": ("critical", "only move", "precise", "decision point", "must find"),
    "initiative": ("initiative", "pressure", "forcing", "tempo", "attack"),
    "compensation": ("compensation", "compensated", "enough for the", "activity for"),
    "fortress": ("fortress", "hold", "impregnable", "cannot break through"),
    "zugzwang": ("zugzwang", "would prefer to pass", "any move worsens", "in trouble to move"),
}


class ProseCheckResult(BaseModel):
    concept: str
    cited: bool
    matched_terms: tuple[str, ...]
    prose: str

    model_config = ConfigDict(frozen=True)


def _detect_citation(concept: str, prose: str) -> tuple[bool, tuple[str, ...]]:
    vocab = CONCEPT_VOCAB.get(concept, (concept.replace("_", " "),))
    low = prose.lower()
    hits = tuple(t for t in vocab if t in low)
    return bool(hits), hits


def build_prompt(concept: str, findings: dict) -> str:
    """Minimal describe-style prompt: the LLM is given ONLY this concept's
    findings JSON and asked to describe what it implies (no other context, so a
    citation is attributable to this concept's finding, not general knowledge)."""
    return (
        "You are translating chess engine findings into prose for a strong player. "
        "Using ONLY the finding below, describe in one or two sentences what it means "
        "for the position. Do not invent moves or evaluations not present.\n\n"
        f"FINDING (concept={concept}):\n{json.dumps(findings, indent=2)}\n"
    )


def prose_usefulness_check(
    concept: str,
    findings: dict,
    *,
    complete: Callable[[str], str],
) -> ProseCheckResult:
    """Render the prompt, call the (injected) LLM, detect concept citation."""
    prose = complete(build_prompt(concept, findings))
    cited, hits = _detect_citation(concept, prose)
    return ProseCheckResult(concept=concept, cited=cited, matched_terms=hits, prose=prose)
