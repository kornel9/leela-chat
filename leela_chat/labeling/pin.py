"""[P] T1 — `pin`: the side to move pins an enemy piece (absolute pin).

This module ships the static/threatened pair for the absolute-pin motif.

- ``detect_pin`` — STATIC. The side to move owns an ABSOLUTE pin: some ENEMY
  (not-to-move) piece is pinned against the enemy KING (``board.is_pinned``),
  and the pinning slider belongs to the side to move. ``square`` = the pinned
  enemy piece; ``squares`` carries every pinned enemy piece.

- ``detect_pin_threatened`` — ~1-ply (SOUNDNESS-CRITICAL). True iff some legal
  side-to-move move CREATES an absolute pin on an enemy piece that was not
  already pinned. See its docstring + the FLAGS list.

SCOPE — ABSOLUTE pins only. A RELATIVE pin (an enemy piece pinned against a
more-valuable enemy piece that is NOT the king) is deliberately OUT OF SCOPE:
``chess.Board.is_pinned`` only models pins to the king, and "pinned against the
queen" requires value-aware line analysis that is judgment-dependent (is a
knight really pinned to a rook if it can give check by moving?). Relative pins
are flagged for a future battery entry; this file is absolute-pin only.

Side-relativity: the pinned piece is the OPPONENT's (the side to move is the one
benefitting from the pin). This mirrors ``knight_fork`` (the side to move owns
the tactic). A position where the side to move's OWN piece is pinned is NOT a
``present`` here (that is the opponent's pin — the matched-other-side concept).
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "pin"
tier = "T1"
label_source = "P"

# Pieces that can DELIVER a pin (sliders only).
_PINNERS = (chess.BISHOP, chess.ROOK, chess.QUEEN)


def _pinner_is_side_to_move(board: chess.Board, color: chess.Color, pinned_sq: int) -> bool:
    """Is the slider pinning the enemy piece on ``pinned_sq`` owned by ``color``?

    ``board.pin(enemy, pinned_sq)`` returns the ray (BB) along which the piece is
    pinned to its king. The pinning slider is the friendly (``color``) slider on
    that ray that attacks ``pinned_sq``. We confirm a ``color`` slider sits on
    the pin ray AND attacks the pinned square, so the pin is genuinely the side
    to move's (not, e.g., an artefact of a battery).
    """
    enemy = not color
    ray = board.pin(enemy, pinned_sq)  # SquareSet along the pin line (incl. king)
    for a in board.attackers(color, pinned_sq):
        pc = board.piece_at(a)
        if pc is not None and pc.piece_type in _PINNERS and a in ray:
            return True
    return False


def _pinned_enemy_pieces(board: chess.Board, color: chess.Color) -> list[int]:
    """Enemy pieces absolutely pinned (to their king) by a side-to-move slider."""
    enemy = not color
    out: list[int] = []
    for sq in chess.SQUARES:
        pc = board.piece_at(sq)
        if pc is None or pc.color != enemy or pc.piece_type == chess.KING:
            continue
        if board.is_pinned(enemy, sq) and _pinner_is_side_to_move(board, color, sq):
            out.append(sq)
    return out


def detect_pin(board: chess.Board, /, **_ctx: object) -> Label:
    """STATIC: the side to move has an absolute pin on an enemy piece."""
    color = board.turn
    pinned = _pinned_enemy_pieces(board, color)
    # Primary = the most-advanced (own-rank) pinned enemy piece, deterministic.
    primary = max(pinned, key=lambda s: relative_rank(color, s)) if pinned else None
    return Label(
        concept=concept,
        present=bool(pinned),
        square=primary,
        squares=tuple(pinned),
        label_source="P",
        detail={"n_pins": len(pinned)},
    )


def pin_oracle(board: chess.Board) -> bool:
    """INDEPENDENT static oracle (different code path from ``detect_pin``).

    ``detect_pin`` relies on ``board.is_pinned`` + ``board.pin``. This oracle
    re-derives an absolute pin GEOMETRICALLY: for each side-to-move slider, it
    walks each of the slider's ray directions; if the first enemy piece on a ray
    is a non-king piece AND the next piece further along the SAME ray is the
    enemy king (no other piece between), that enemy piece is absolutely pinned.
    Pure ray-walk, no ``is_pinned`` call — a structurally different derivation of
    the same fact, so agreement is a meaningful cross-check.
    """
    color = board.turn
    enemy = not color
    enemy_king = board.king(enemy)
    if enemy_king is None:
        return False

    ray_dirs = {
        chess.BISHOP: ((1, 1), (1, -1), (-1, 1), (-1, -1)),
        chess.ROOK: ((1, 0), (-1, 0), (0, 1), (0, -1)),
        chess.QUEEN: (
            (1, 1), (1, -1), (-1, 1), (-1, -1),
            (1, 0), (-1, 0), (0, 1), (0, -1),
        ),
    }
    for ptype in _PINNERS:
        for ssq in board.pieces(ptype, color):
            sf, sr = chess.square_file(ssq), chess.square_rank(ssq)
            for df, dr in ray_dirs[ptype]:
                f, r = sf + df, sr + dr
                first_enemy: int | None = None
                while 0 <= f <= 7 and 0 <= r <= 7:
                    sq = chess.square(f, r)
                    pc = board.piece_at(sq)
                    if pc is not None:
                        if first_enemy is None:
                            # First piece encountered on the ray.
                            if pc.color != enemy or pc.piece_type == chess.KING:
                                break  # blocked by friendly, or king is first
                            first_enemy = sq
                        else:
                            # Second piece: pin iff it is the enemy king.
                            if pc.color == enemy and pc.piece_type == chess.KING:
                                return True
                            break  # any other second piece breaks the pin
                    f += df
                    r += dr
    return False


def _creates_pin(board_after: chess.Board, mover: chess.Color) -> int | None:
    """On the CHILD position (``mover`` just moved), does ``mover`` hold an
    absolute pin on an enemy piece? Returns the pinned square, else None.

    Reuses ``_pinned_enemy_pieces`` but for ``mover`` specifically (NOT
    ``board_after.turn``, which is the opponent). This is why a fresh helper is
    needed: after the push it is the opponent's move, so the side-relative
    static predicate would read the wrong side.
    """
    enemy = not mover
    for sq in chess.SQUARES:
        pc = board_after.piece_at(sq)
        if pc is None or pc.color != enemy or pc.piece_type == chess.KING:
            continue
        if board_after.is_pinned(enemy, sq) and _pinner_is_side_to_move(board_after, mover, sq):
            return sq
    return None


def detect_pin_threatened(board: chess.Board, /, **_ctx: object) -> Label:
    """THREATENED (~1-ply, SOUNDNESS-CRITICAL): a legal side-to-move move CREATES
    an absolute pin that did not already exist.

    For each legal move: push it, ask whether the moving side now holds an
    absolute pin on an enemy piece (``_creates_pin``), AND that no absolute pin
    existed before the move (CREATED, not pre-existing). ``present=True`` iff any
    legal move qualifies. ``square`` = the pinned enemy square of the (first, by
    own-rank) creating move.

    What counts as "creates a pin" (conservative, exact):
    - ONLY absolute pins (to the enemy king) — relative pins are out of scope.
    - The pin must be NEW (no absolute pin existed statically before the move).
    - The pinning piece may be the moved piece OR an existing slider whose line
      opens because the move vacated a square / removed a blocker (i.e. a
      discovered pin counts — unlike the fork case, the pin is attributed to the
      RESULTING geometry, not to a single moved piece, because a pin is a static
      property of the line, not of a capture).

    SEE BEYOND: does NOT verify the pin wins material, that the pinned piece is
    valuable, or that the pinning slider survives. See the FLAGS list.
    """
    color = board.turn
    pre_existing = bool(_pinned_enemy_pieces(board, color))
    creating: list[tuple[int, str]] = []  # (pinned_sq, uci)
    for mv in board.legal_moves:
        board.push(mv)
        try:
            pinned_sq = _creates_pin(board, color)
            if pinned_sq is not None:
                creating.append((pinned_sq, mv.uci()))
        finally:
            board.pop()
    present = bool(creating) and not pre_existing
    primary = (
        max(creating, key=lambda x: relative_rank(color, x[0]))
        if (creating and not pre_existing)
        else None
    )
    return Label(
        concept="pin_threatened",
        present=present,
        square=primary[0] if primary else None,
        squares=tuple(sorted({c[0] for c in creating})) if not pre_existing else (),
        label_source="P",
        detail={
            "n_creating_moves": len(creating) if not pre_existing else 0,
            "creating_move": primary[1] if primary else "",
            "absolute_pin_already_present": pre_existing,
        },
    )


def pin_threatened_oracle(board: chess.Board) -> bool:
    """INDEPENDENT threatened oracle (different code path from the predicate).

    Re-derives "a legal move creates an absolute pin" using the GEOMETRIC
    ray-walk ``pin_oracle`` on the child board (for the mover's side) instead of
    ``is_pinned``. For each legal move it pushes, then runs a mover-perspective
    ray-walk (the same logic as ``pin_oracle`` but parameterised on ``mover``,
    not ``board.turn``). Pre-existing-pin exclusion matches the predicate.
    Ray-walk vs ``is_pinned`` makes agreement a meaningful cross-check.
    """
    color = board.turn
    if _pinned_enemy_pieces(board, color):
        return False  # only CREATED pins count
    for mv in board.legal_moves:
        board.push(mv)
        try:
            if _ray_walk_pin_for(board, color):
                return True
        finally:
            board.pop()
    return False


def _ray_walk_pin_for(board: chess.Board, mover: chess.Color) -> bool:
    """Geometric absolute-pin ray-walk for ``mover`` (NOT ``board.turn``).

    Same algorithm as ``pin_oracle`` but parameterised on the side, so it can be
    run on a child board where it is the opponent's move.
    """
    enemy = not mover
    enemy_king = board.king(enemy)
    if enemy_king is None:
        return False
    ray_dirs = {
        chess.BISHOP: ((1, 1), (1, -1), (-1, 1), (-1, -1)),
        chess.ROOK: ((1, 0), (-1, 0), (0, 1), (0, -1)),
        chess.QUEEN: (
            (1, 1), (1, -1), (-1, 1), (-1, -1),
            (1, 0), (-1, 0), (0, 1), (0, -1),
        ),
    }
    for ptype in _PINNERS:
        for ssq in board.pieces(ptype, mover):
            sf, sr = chess.square_file(ssq), chess.square_rank(ssq)
            for df, dr in ray_dirs[ptype]:
                f, r = sf + df, sr + dr
                first_enemy: int | None = None
                while 0 <= f <= 7 and 0 <= r <= 7:
                    sq = chess.square(f, r)
                    pc = board.piece_at(sq)
                    if pc is not None:
                        if first_enemy is None:
                            if pc.color != enemy or pc.piece_type == chess.KING:
                                break
                            first_enemy = sq
                        else:
                            if pc.color == enemy and pc.piece_type == chess.KING:
                                return True
                            break
                    f += df
                    r += dr
    return False


# === SOUNDNESS FLAGS (Conductor must hand-audit the THREATENED predicate) ====
#   P1. Discovered pins count: a move that does not itself pin but opens a
#       friendly slider's line onto an enemy-piece-then-king IS counted (the pin
#       is a property of the resulting line, not the moved piece). Defensible,
#       but the "creating move" recorded is the line-opening move, which may read
#       oddly to a human ("why does Nf3-d4 create a pin?" -> it unblocked the Bb2).
#   P2. Worthless pins fire: pinning a defended pawn-shielded knight to the king
#       on an edge file with no follow-up still counts as a created pin. Geometry
#       only; "is the pin useful" is a causal question.
#   P3. Self-unpinning replies not screened: the opponent may immediately block
#       or capture the pinner; 1-ply horizon only.
#   P4. A move giving CHECK that also lines up a slider behind the checking piece
#       is NOT a pin while it is check (the king is the first piece on the ray);
#       the predicate correctly does not fire here, but a human might loosely
#       call a check + skewer-ish geometry a "pin". Boundary case worth a glance.
FLAGS = (
    "P1: discovered pins count; the recorded creating move is the line-opener",
    "P2: worthless/no-follow-up pins still fire (geometry only)",
    "P3: opponent block/capture of the pinner in reply is not screened (1-ply)",
    "P4: check-not-pin boundary (king-first-on-ray) — correct, but verify on edge FENs",
)
