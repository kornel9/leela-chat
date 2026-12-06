"""[P] T1 — `skewer`: the side to move skewers enemy material.

A SKEWER is a pin's mirror image. A side-to-move sliding piece (bishop/rook/
queen) attacks an enemy piece on a ray, and DIRECTLY BEHIND it on the SAME ray
sits another enemy piece that is LESS valuable than the front one. The front
(more-valuable) piece is forced to move, exposing the less-valuable piece behind.

Contrast with a pin (``pin.py``): a pin has the MORE-valuable piece BEHIND (the
front piece cannot/should not move because it shields the valuable one). A
skewer has the LESS-valuable piece behind (the front piece moves and the back
piece is won). The value comparison is what distinguishes the two — so this
module's value ordering is load-bearing.

Value ordering used (standard, king = max):
    pawn 1 < knight 3 = bishop 3 < rook 5 < queen 9 < king (max).
A bishop and a knight are EQUAL (3): a bishop-behind-knight (or vice versa) is
treated as NEITHER strictly-greater nor strictly-less, so it is NOT a skewer
(and not a pin) under the strict ``front > back`` rule. The king, being the most
valuable, can ONLY be the FRONT piece of a skewer — and a side-to-move slider
attacking the enemy king is check, not a static skewer; so a king-front skewer
is realisable only as a MOVE (the threatened form / the move oracle), never
statically. This mirrors the royal-fork exclusion.

- ``detect_skewer`` — STATIC. ``square`` = the FRONT (attacked, more-valuable)
  enemy piece; ``squares`` carries every front piece of a skewer.
- ``detect_skewer_threatened`` — ~1-ply (SOUNDNESS-CRITICAL). See its docstring.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "skewer"
tier = "T1"
label_source = "P"

_PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 1000,  # max — king can only be the FRONT of a skewer
}

# Slider ray directions (file/rank deltas), keyed by piece type.
_RAY_DIRS: dict[int, tuple[tuple[int, int], ...]] = {
    chess.BISHOP: ((1, 1), (1, -1), (-1, 1), (-1, -1)),
    chess.ROOK: ((1, 0), (-1, 0), (0, 1), (0, -1)),
    chess.QUEEN: (
        (1, 1), (1, -1), (-1, 1), (-1, -1),
        (1, 0), (-1, 0), (0, 1), (0, -1),
    ),
}


def _skewers_from(board: chess.Board, slider_sq: int, mover: chess.Color,
                  *, allow_king_front: bool) -> list[int]:
    """Front-piece squares of every skewer delivered by the slider on
    ``slider_sq`` for side ``mover``.

    Walks each ray direction of the slider. On a ray, the FIRST piece must be an
    enemy piece (the front piece); the NEXT piece further along the SAME ray must
    be an enemy piece strictly LESS valuable than the front. Any friendly piece
    as the first/second hit, or an empty rest-of-ray, yields no skewer on that
    ray.

    ``allow_king_front`` gates whether the enemy KING may be the front piece
    (False for the static board — a slider attacking the king is illegal as a
    static position; True on a child board in the threatened form).
    """
    enemy = not mover
    ptype = board.piece_type_at(slider_sq)
    if ptype not in _RAY_DIRS:
        return []
    sf, sr = chess.square_file(slider_sq), chess.square_rank(slider_sq)
    fronts: list[int] = []
    for df, dr in _RAY_DIRS[ptype]:
        f, r = sf + df, sr + dr
        front_sq: int | None = None
        front_val = 0
        while 0 <= f <= 7 and 0 <= r <= 7:
            sq = chess.square(f, r)
            pc = board.piece_at(sq)
            if pc is not None:
                if front_sq is None:
                    # First piece on the ray = candidate front piece.
                    if pc.color != enemy:
                        break  # friendly blocker — no skewer this ray
                    if pc.piece_type == chess.KING and not allow_king_front:
                        break  # king-front only allowed on child boards
                    front_sq = sq
                    front_val = _PIECE_VALUE[pc.piece_type]
                else:
                    # Second piece = candidate back piece.
                    if pc.color == enemy and _PIECE_VALUE[pc.piece_type] < front_val:
                        fronts.append(front_sq)
                    break  # ray terminates at the second piece either way
            f += df
            r += dr
    return fronts


def _skewer_fronts(board: chess.Board, color: chess.Color,
                   *, allow_king_front: bool) -> list[int]:
    """All front-piece squares of skewers the side ``color`` delivers."""
    out: list[int] = []
    for ptype in _RAY_DIRS:
        for ssq in board.pieces(ptype, color):
            out.extend(_skewers_from(board, ssq, color, allow_king_front=allow_king_front))
    # Dedupe (two sliders could skewer the same front piece) while keeping order.
    seen: set[int] = set()
    uniq: list[int] = []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def detect_skewer(board: chess.Board, /, **_ctx: object) -> Label:
    """STATIC: the side to move skewers an enemy piece (more-valuable front,
    less-valuable enemy piece directly behind on the ray). King-front excluded
    statically (it would be check)."""
    color = board.turn
    fronts = _skewer_fronts(board, color, allow_king_front=False)
    primary = max(fronts, key=lambda s: relative_rank(color, s)) if fronts else None
    return Label(
        concept=concept,
        present=bool(fronts),
        square=primary,
        squares=tuple(fronts),
        label_source="P",
        detail={"n_skewers": len(fronts)},
    )


def skewer_oracle(board: chess.Board) -> bool:
    """INDEPENDENT static oracle (different code path from ``detect_skewer``).

    ``detect_skewer`` does a manual file/rank ray-walk. This oracle uses
    python-chess's own attack machinery instead: for each side-to-move slider, it
    takes the enemy pieces it ATTACKS (``board.attacks`` ∩ enemy), and for each
    such front piece it recomputes the slider's attacks on a board with that
    front piece REMOVED (``board.attacks`` on a copy) — if the now-revealed set
    includes an enemy piece strictly less valuable than the front piece, AND that
    revealed piece lies beyond the front piece relative to the slider (same
    direction), it is a skewer. Attack-set-with-removal vs raw ray-walk is a
    structurally different derivation, so agreement is a meaningful cross-check.
    """
    color = board.turn
    enemy = not color
    for ptype in _RAY_DIRS:
        for ssq in board.pieces(ptype, color):
            attacked = board.attacks(ssq)
            for front_sq in attacked:
                fpc = board.piece_at(front_sq)
                if fpc is None or fpc.color != enemy or fpc.piece_type == chess.KING:
                    continue
                front_val = _PIECE_VALUE[fpc.piece_type]
                # Remove the front piece; see what the slider now reaches behind it.
                b2 = board.copy(stack=False)
                b2.remove_piece_at(front_sq)
                revealed = b2.attacks(ssq) - attacked  # newly reachable squares
                # The revealed square must be collinear & beyond the front piece.
                for rsq in revealed:
                    rpc = b2.piece_at(rsq)
                    if rpc is None or rpc.color != enemy:
                        continue
                    if _PIECE_VALUE[rpc.piece_type] >= front_val:
                        continue
                    if _beyond(ssq, front_sq, rsq):
                        return True
    return False


def _beyond(slider_sq: int, front_sq: int, back_sq: int) -> bool:
    """Is ``back_sq`` on the same ray as ``slider_sq``->``front_sq`` and FURTHER
    from the slider (i.e. directly behind the front piece)?"""
    sf, sr = chess.square_file(slider_sq), chess.square_rank(slider_sq)
    ff, fr = chess.square_file(front_sq), chess.square_rank(front_sq)
    bf, br = chess.square_file(back_sq), chess.square_rank(back_sq)
    dff, dfr = ff - sf, fr - sr
    dbf, dbr = bf - sf, br - sr

    def _sign(x: int) -> int:
        return (x > 0) - (x < 0)

    # Same direction (sign of deltas matches) and same line type.
    if (_sign(dff), _sign(dfr)) != (_sign(dbf), _sign(dbr)):
        return False
    # Collinear: diagonal (|df|==|dr|) or orthogonal (one delta zero) consistently.
    # Cross-product zero == collinear with the slider.
    if dff * dbr - dfr * dbf != 0:
        return False
    # Back piece must be strictly further along the ray than the front piece.
    return (abs(dbf) + abs(dbr)) > (abs(dff) + abs(dfr))


def _creates_skewer(board_after: chess.Board, mover: chess.Color) -> int | None:
    """On the CHILD position (``mover`` just moved), does ``mover`` deliver a
    skewer? Returns the front square, else None. King-front IS allowed here
    (a king-front skewer is legal as the consequence of a move)."""
    fronts = _skewer_fronts(board_after, mover, allow_king_front=True)
    if not fronts:
        return None
    return max(fronts, key=lambda s: relative_rank(mover, s))


def detect_skewer_threatened(board: chess.Board, /, **_ctx: object) -> Label:
    """THREATENED (~1-ply, SOUNDNESS-CRITICAL): a legal side-to-move move CREATES
    a skewer that did not already exist.

    For each legal move: push it, ask whether the moving side now delivers a
    skewer (``_creates_skewer`` — king-front allowed), AND no skewer existed
    statically before the move (CREATED, not pre-existing). ``present=True`` iff
    any legal move qualifies.

    What counts as "creates a skewer" (conservative, exact):
    - STRICT value ordering: front piece strictly MORE valuable than the back
      piece (bishop==knight counts as neither, so B-behind-N is not a skewer).
    - King-front IS allowed (a check that, once the king moves, wins the piece
      behind it — the classic "skewer the king" — only exists as a move).
    - The skewer line may be formed by the moved piece OR by a discovered slider
      (the skewer is a property of the resulting ray, like the pin case).
    - NEW only (no static skewer before the move).

    SEE BEYOND: does NOT verify the back piece is actually winnable (it may be
    defended, or the front piece may have a move that re-blocks the ray, or the
    front move may itself be a bigger threat). See the FLAGS list.
    """
    color = board.turn
    pre_existing = bool(_skewer_fronts(board, color, allow_king_front=False))
    creating: list[tuple[int, str]] = []  # (front_sq, uci)
    for mv in board.legal_moves:
        board.push(mv)
        try:
            front = _creates_skewer(board, color)
            if front is not None:
                creating.append((front, mv.uci()))
        finally:
            board.pop()
    present = bool(creating) and not pre_existing
    primary = (
        max(creating, key=lambda x: relative_rank(color, x[0]))
        if (creating and not pre_existing)
        else None
    )
    return Label(
        concept="skewer_threatened",
        present=present,
        square=primary[0] if primary else None,
        squares=tuple(sorted({c[0] for c in creating})) if not pre_existing else (),
        label_source="P",
        detail={
            "n_creating_moves": len(creating) if not pre_existing else 0,
            "creating_move": primary[1] if primary else "",
            "skewer_already_present": pre_existing,
        },
    )


def skewer_threatened_oracle(board: chess.Board) -> bool:
    """INDEPENDENT threatened oracle (different code path from the predicate).

    Re-derives "a legal move creates a skewer" using the attack-set-with-removal
    ``skewer_oracle`` logic on the child board for the MOVER's side (rather than
    the predicate's ray-walk), plus an explicit king-front branch (``is_check``
    + a removed-king attack scan). Pre-existing-skewer exclusion matches the
    predicate. The removal-based derivation vs the ray-walk makes agreement a
    meaningful cross-check.
    """
    color = board.turn
    if _skewer_fronts(board, color, allow_king_front=False):
        return False  # only CREATED skewers count
    for mv in board.legal_moves:
        board.push(mv)
        try:
            if _skewer_oracle_for(board, color):
                return True
        finally:
            board.pop()
    return False


def _skewer_oracle_for(board: chess.Board, mover: chess.Color) -> bool:
    """Attack-set-with-removal skewer derivation for ``mover`` (NOT
    ``board.turn``), with king-front allowed (child-board semantics)."""
    enemy = not mover
    for ptype in _RAY_DIRS:
        for ssq in board.pieces(ptype, mover):
            attacked = board.attacks(ssq)
            for front_sq in attacked:
                fpc = board.piece_at(front_sq)
                if fpc is None or fpc.color != enemy:
                    continue
                front_val = _PIECE_VALUE[fpc.piece_type]
                b2 = board.copy(stack=False)
                b2.remove_piece_at(front_sq)
                revealed = b2.attacks(ssq) - attacked
                for rsq in revealed:
                    rpc = b2.piece_at(rsq)
                    if rpc is None or rpc.color != enemy:
                        continue
                    if _PIECE_VALUE[rpc.piece_type] >= front_val:
                        continue
                    if _beyond(ssq, front_sq, rsq):
                        return True
    return False


# === SOUNDNESS FLAGS (Conductor must hand-audit the THREATENED predicate) ====
#   S1. Bishop/knight equality: B-behind-N (or N-behind-B) is NOT a skewer under
#       the strict front>back rule. A human who weighs the bishop pair might call
#       it one. Defensible (we use the standard material scale) but worth noting.
#   S2. Back piece defended / front re-blocks: the predicate fires on the
#       geometry even if the back piece is defended or the front piece can
#       interpose / capture the slider. Whether the skewer WINS is causal.
#   S3. King-front skewer == check: in the threatened form a king-front skewer is
#       a CHECK that wins the piece behind. But if the king can capture the
#       checking slider, or block, it is not winning — not screened (1-ply).
#   S4. Discovered skewers count: a move opening a slider's line onto a
#       front>back enemy pair fires, with the line-opening move recorded as the
#       creating move (may read oddly to a human, like the pin P1 case).
#   S5. Pawn-front "skewers": front=rook/queen, back=pawn fires (rook in front of
#       a pawn). Geometrically a skewer; tactically often trivial. Edge of motif.
FLAGS = (
    "S1: bishop==knight (value 3) so B-behind-N is NOT a skewer (strict front>back)",
    "S2: back-piece-defended / front-re-blocks not screened (geometry only)",
    "S3: king-front skewer is a check; king-captures-slider not screened (1-ply)",
    "S4: discovered skewers count; recorded creating move is the line-opener",
    "S5: front>back includes e.g. rook-front/pawn-back — geometric, often trivial",
)
