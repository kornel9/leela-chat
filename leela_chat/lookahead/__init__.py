"""Look-ahead probe package — port of Jenner et al. "Evidence of Learned
Look-Ahead" (arXiv 2406.00877) bilinear future-move probe onto BT4.

Public surface:

- :mod:`leela_chat.lookahead.dataset` — build a JSONL look-ahead dataset from
  the Lichess puzzle DB. Each example is a to-move puzzle FEN; the label is the
  *target square* of the solver's 2-ply-ahead move (``Moves[2]``), in BT4's
  side-to-move-relative square indexing (0-63). No GPU needed.
- :mod:`leela_chat.lookahead.probe` — :class:`BilinearSquarePredictor`, a
  d_model-parametrized port of leela-interp's probe (originally hardcoded to
  d_model=768; BT4 is 1024). Predicts a square ``y`` in ``{0..63}`` from the
  full 64-square residual ``X`` conditioned on ``Z`` (the residual at a chosen
  conditioning square). Plus :func:`train_lookahead_probe` /
  :func:`evaluate_probe` driver helpers and a shuffled-label control.

The GPU-side activation collection + training entry point lives at
``scripts/fleet_lookahead_probe.py`` (Conductor runs it on the pod).
"""
from __future__ import annotations

from leela_chat.lookahead.dataset import (
    LookaheadExample,
    build_lookahead_dataset,
    write_jsonl,
)
from leela_chat.lookahead.probe import (
    BilinearSquarePredictor,
    ProbeData,
    SplitProbeData,
    evaluate_probe,
    shuffle_label_control_data,
    train_lookahead_probe,
)

__all__ = [
    "LookaheadExample",
    "build_lookahead_dataset",
    "write_jsonl",
    "BilinearSquarePredictor",
    "ProbeData",
    "SplitProbeData",
    "evaluate_probe",
    "shuffle_label_control_data",
    "train_lookahead_probe",
]
