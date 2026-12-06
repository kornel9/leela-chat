"""Human-move oracle for the divergence miner — what move would a strong human play here?

Two backends behind one interface:
- **GameMoveOracle (v1 default):** the move actually played in the master game (passed in via
  context). For mining over a 2400+/2500+ PGN corpus this IS a strong-human move for that exact
  position — the cleanest, zero-dependency oracle. Band = the corpus's rating filter.
- **MaiaOracle (Phase-2 stub):** a rating-conditioned human-move *model* (CSSLab/maia*, loaded via
  lczerolens) that generalises to positions with no game continuation. Needed to set the novelty
  band at master/GM level for the existential question. Not implemented in v1.

The miner asks: does Leela's confident move disagree with the human oracle? (divergence = novelty).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class HumanOracle(ABC):
    """Return the UCI move(s) a strong human would plausibly play at this position."""

    band: str

    @abstractmethod
    def human_moves(self, fen: str, context: dict[str, Any]) -> list[str]:
        ...


class GameMoveOracle(HumanOracle):
    """The move actually played in the (strong) game — read from ``context['played_uci']``.

    The corpus's rating filter is the band (e.g. Lichess Elite = 2500+ vs 2300+).
    """

    def __init__(self, band: str = "elite-2500") -> None:
        self.band = band

    def human_moves(self, fen: str, context: dict[str, Any]) -> list[str]:
        played = context.get("played_uci")
        return [played] if played else []


class MaiaOracle(HumanOracle):
    """Phase-2: human-move distribution at a chosen rating band (Maia via lczerolens). STUB.

    Set the band to master/GM level for the existential novelty oracle. Verify ``maia*``'s rating
    ceiling before trusting it for the super-GM target (a low-Maia divergence overstates novelty).
    """

    def __init__(self, rating: int = 2000, top_k: int = 3) -> None:
        self.band = f"maia-{rating}"
        self.rating = rating
        self.top_k = top_k
        self._model = None

    def human_moves(self, fen: str, context: dict[str, Any]) -> list[str]:  # pragma: no cover
        raise NotImplementedError(
            "MaiaOracle is a Phase-2 stub: load CSSLab/maia via lczerolens, run the forward, return "
            "the top-k human moves at self.rating. Verify the rating ceiling first (ADR-0018 reversal)."
        )
