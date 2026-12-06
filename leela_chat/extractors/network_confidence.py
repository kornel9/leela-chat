"""Network-confidence findings (Chunk 7e).

Cheap meta-signals computed from the EXISTING forward-pass data (no new
engine calls): how concentrated the policy's first impression is, and how
decisive the value head reads the position. Facts only — raw values, no
percentile claims (pre-flight 2026-06-13: the 5k calibration corpus carries
no entropy field, so no reference distribution exists yet; percentile
framing is deferred until one is built).

Wired (away run Part 2) into ``what_is_leela_seeing`` and
``why_is_my_move_wrong`` only — wiring AND prompt bump stay symmetric per
the bundling rule; the other two handlers get both together at 7m.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from leela_chat.extractors.adaptive_multipv import policy_entropy_normalized
from leela_chat.extractors.network_inference import NetworkInferenceResult


class NetworkConfidence(BaseModel):
    """How sure the network's single forward pass is, in raw numbers.

    All values are mechanically derived from the policy/WDL in the same
    findings object, so every citation grounds against the flat pool.
    """

    policy_entropy_normalized: float = Field(
        ...,
        description=(
            "Shannon entropy of the top-N policy distribution normalized "
            "by ln(N) into [0, 1]. 0 = all mass on one move (the gut is "
            "certain); 1 = uniform over the candidates (the gut is torn). "
            "Same computation as the adaptive-MultiPv branch input "
            "(ADR-0015)."
        ),
    )
    top_policy_pct: float = Field(
        ...,
        description="The single highest policy percentage (0-100).",
    )
    draw_pct: float = Field(
        ...,
        description="Value-head draw probability as a percentage (0-100).",
    )
    decisiveness_pct: float = Field(
        ...,
        description=(
            "|P(white wins) - P(black wins)| as percentage points (0-100): "
            "how far the value head reads the position from balanced, "
            "independent of which side is better."
        ),
    )

    model_config = ConfigDict(frozen=True)


def compute_network_confidence(
    leela: NetworkInferenceResult,
) -> NetworkConfidence | None:
    """Pure reduction of an existing forward-pass result; None if empty."""
    if not leela.top_moves:
        return None
    pcts = [m.policy_pct for m in leela.top_moves]
    return NetworkConfidence(
        policy_entropy_normalized=round(policy_entropy_normalized(pcts), 3),
        top_policy_pct=max(pcts),
        draw_pct=round(100.0 * leela.wdl.draw, 1),
        decisiveness_pct=round(
            100.0 * abs(leela.wdl.white_wins - leela.wdl.black_wins), 1,
        ),
    )
