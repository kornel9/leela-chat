"""Board-fact motif extractor (Chunk 7l.1).

Mechanically-checkable tactical geometry on the root position — facts,
never verdicts:

- **forks**: one piece attacking ≥2 enemy pieces of knight-or-greater
  value (or the king plus anything) simultaneously. Geometric only — no
  claim the fork wins material.
- **line motifs** (pins/skewers by sliders): an enemy slider ray hitting
  two pieces in line; ``front_more_valuable=True`` is skewer-shaped,
  ``False`` is pin-shaped (RELATIVE pins included here; absolute pins to
  the king live in ``threats.pinned``).
- **discovered checks available**: legal moves for the side to move that
  give check where the moved piece is NOT the checker (1-ply lookahead).
"""
from __future__ import annotations

import chess
from pydantic import BaseModel, ConfigDict, Field

_NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
          chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}
_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
           chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}


class Fork(BaseModel):
    square: str = Field(..., description="The forking piece's square.")
    piece: str
    color: str
    targets: list[str] = Field(
        ..., description='Forked targets, e.g. ["king@g8", "rook@d8"].',
    )

    model_config = ConfigDict(frozen=True)


class LineMotif(BaseModel):
    attacker_square: str
    attacker_piece: str
    attacker_color: str
    front_square: str
    front_piece: str
    back_square: str
    back_piece: str
    front_more_valuable: bool = Field(
        ..., description="True = skewer-shaped; False = pin-shaped (relative).",
    )

    model_config = ConfigDict(frozen=True)


class Motifs(BaseModel):
    forks: list[Fork] = Field(default_factory=list)
    line_motifs: list[LineMotif] = Field(default_factory=list)
    discovered_checks_available: list[str] = Field(
        default_factory=list,
        description="SANs of side-to-move legal moves giving discovered check.",
    )

    model_config = ConfigDict(frozen=True)


def _forks(board: chess.Board) -> list[Fork]:
    out: list[Fork] = []
    for square, piece in board.piece_map().items():
        targets = []
        for t in board.attacks(square):
            victim = board.piece_at(t)
            if victim is not None and victim.color != piece.color and (
                victim.piece_type == chess.KING
                or _VALUES[victim.piece_type] >= 3
            ):
                targets.append(f"{_NAMES[victim.piece_type]}@{chess.square_name(t)}")
        if len(targets) >= 2:
            out.append(Fork(
                square=chess.square_name(square),
                piece=_NAMES[piece.piece_type],
                color="white" if piece.color else "black",
                targets=sorted(targets),
            ))
    return out


_RAY_DIRS = {
    chess.BISHOP: [9, 7, -7, -9],
    chess.ROOK: [8, 1, -1, -8],
    chess.QUEEN: [9, 8, 7, 1, -1, -7, -8, -9],
}


def _line_motifs(board: chess.Board) -> list[LineMotif]:
    out: list[LineMotif] = []
    for square, piece in board.piece_map().items():
        if piece.piece_type not in _RAY_DIRS:
            continue
        for d in _RAY_DIRS[piece.piece_type]:
            first = second = None
            sq = square
            while True:
                prev_file = chess.square_file(sq)
                sq += d
                if not 0 <= sq <= 63 or abs(chess.square_file(sq) - prev_file) > 1:
                    break
                hit = board.piece_at(sq)
                if hit is None:
                    continue
                if first is None:
                    if hit.color == piece.color:
                        break
                    first = (sq, hit)
                    continue
                if hit.color != piece.color:
                    second = (sq, hit)
                break
            if first and second:
                fv = _VALUES[first[1].piece_type]
                bv = _VALUES[second[1].piece_type]
                out.append(LineMotif(
                    attacker_square=chess.square_name(square),
                    attacker_piece=_NAMES[piece.piece_type],
                    attacker_color="white" if piece.color else "black",
                    front_square=chess.square_name(first[0]),
                    front_piece=_NAMES[first[1].piece_type],
                    back_square=chess.square_name(second[0]),
                    back_piece=_NAMES[second[1].piece_type],
                    front_more_valuable=fv > bv,
                ))
    return out


def _discovered_checks(board: chess.Board) -> list[str]:
    out: list[str] = []
    enemy_king = board.king(not board.turn)
    for move in board.legal_moves:
        if not board.gives_check(move):
            continue
        after = board.copy(stack=False)
        after.push(move)
        to_sq = move.to_square
        # Discovered = the moved piece itself does NOT attack the king.
        if enemy_king is not None and enemy_king not in after.attacks(to_sq):
            out.append(board.san(move))
    return out


def extract_motifs(board: chess.Board) -> Motifs:
    """Mechanical motif inventory (facts only; no winnability claims)."""
    return Motifs(
        forks=_forks(board),
        line_motifs=_line_motifs(board),
        discovered_checks_available=_discovered_checks(board),
    )
