"""Phase-3 concept LABELING functions — distinct from ``extractors/``.

``extractors/`` produce handler findings (prose inputs). ``labeling/`` produce
binary, side-to-move-relative CONCEPT LABELS for probe training (ADR-0027).
One detector per file; pure python-chess for ``[P]``; cold-engine for ``[E]``.

The label-audit harness (``audit.py``) is risk #1's mitigation: it catches a
wrong predicate BEFORE its dataset is trusted (AUC can't — a consistent-but-
wrong label still scores high). ``knight_outpost.py`` ships a deliberately-wrong
variant beside the correct one as the audit's positive control.
"""
from __future__ import annotations
