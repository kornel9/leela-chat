"""Unit tests for the Chunk 7e network-confidence extractor."""
from __future__ import annotations

from leela_chat.extractors.network_confidence import (
    NetworkConfidence,
    compute_network_confidence,
)
from leela_chat.extractors.network_inference import (
    MoveCandidate,
    NetworkInferenceResult,
    WDL,
)

_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def _leela(pcts: list[float], wdl: WDL) -> NetworkInferenceResult:
    return NetworkInferenceResult(
        fen=_FEN, side_to_move="white", eval_cp=20, wdl=wdl,
        moves_left_estimate=40.0, moves_left_plies=80.0,
        top_moves=[
            MoveCandidate(uci=f"a{i+2}a{i+3}", san=f"a{i+3}", policy_pct=p)
            for i, p in enumerate(pcts)
        ],
    )


def test_concentrated_policy_low_entropy():
    nc = compute_network_confidence(
        _leela([90.0, 5.0, 5.0], WDL(white_wins=0.70, draw=0.20, black_wins=0.10)),
    )
    assert isinstance(nc, NetworkConfidence)
    assert nc.policy_entropy_normalized < 0.60
    assert nc.top_policy_pct == 90.0
    assert nc.decisiveness_pct == 60.0
    assert nc.draw_pct == 20.0


def test_torn_policy_high_entropy_balanced_eval():
    nc = compute_network_confidence(
        _leela([34.0, 33.0, 33.0], WDL(white_wins=0.18, draw=0.64, black_wins=0.18)),
    )
    assert nc.policy_entropy_normalized > 0.95
    assert nc.decisiveness_pct == 0.0
    assert nc.draw_pct == 64.0


def test_empty_policy_returns_none():
    assert compute_network_confidence(
        _leela([], WDL(white_wins=0.3, draw=0.4, black_wins=0.3)),
    ) is None


def test_values_ground_in_flat_pool():
    """Every field is a raw literal in findings — the validator's flat
    numeric pool grounds citations with no derivation mapping needed."""
    from leela_chat.validator import validate_response
    nc = compute_network_confidence(
        _leela([62.0, 20.0, 18.0], WDL(white_wins=0.40, draw=0.45, black_wins=0.15)),
    )
    findings = {"network_confidence": nc.model_dump()}
    r = validate_response(
        f"Leela's instinct is fairly concentrated: {nc.top_policy_pct:.0f}% "
        f"on one move with normalized entropy {nc.policy_entropy_normalized}. "
        f"The value head reads it {nc.decisiveness_pct:.0f} points from balanced.",
        fen=_FEN, findings=findings,
    )
    assert r.ok, r.errors
