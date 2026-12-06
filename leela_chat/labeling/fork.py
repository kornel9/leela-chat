"""[P] T1 — `fork`: a side-to-move piece (any type) attacks >= 2 enemy pieces.

This module ships TWO registered predicates, the campaign's static/threatened
pair for the generic-fork motif:

- ``detect_fork`` — the STATIC form. The side to move has ONE piece that, AS-IS
  on the board, attacks >= 2 distinct enemy pieces each worth >= a knight
  (knight/bishop/rook/queen), and that forking piece is not *trivially*
  recapturable for nothing (defined below). The enemy KING is NEVER counted as
  a static target: a static board in which the side-to-move piece attacks the
  enemy king is illegal (python-chess ``STATUS_OPPOSITE_CHECK``), so a royal
  fork is only realisable as a MOVE — it lives in the move-based oracle and in
  the THREATENED form, never in the static count.

- ``detect_fork_threatened`` — the ~1-ply form (SOUNDNESS-CRITICAL). True iff
  SOME legal side-to-move move lands a fork the mover did not previously have.
  See its docstring for the exact "counts as a fork" rule and the flagged
  ambiguities.

"Not trivially recapturable for nothing" (static, conservative):
  the forking piece's square is excluded ONLY when the attacker is en-prise to
  an enemy PAWN and is itself undefended (a free pawn-takes-piece that ends the
  fork at no cost to the opponent). This is the single unambiguous "the fork is
  a gift" case. We deliberately do NOT try to adjudicate fuller SEE/material
  math statically — that is a Phase-6 causal question, not a board predicate —
  so a fork by a piece that a higher-valued enemy piece could capture STILL
  fires (the opponent giving up material to break the fork is a real defensive
  resource, not a refutation of the fork's existence). The geometry-vs-tactics
  gap mirrors ``knight_fork``: this labels "fork geometry that isn't a free
  gift", not "fork wins material".

``square`` is the forking piece; ``squares`` carries every static forker.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "fork"
tier = "T1"
label_source = "P"

# A "real" fork target is an enemy piece worth >= a knight. Pawns are excluded
# (forking two pawns is not the motif); the king is excluded statically (see
# the module docstring) but counted in the move-based oracle.
_TARGET_TYPES = (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)


def _fork_targets(board: chess.Board, attacker_sq: int, enemy: chess.Color) -> list[int]:
    """Enemy pieces worth >= a knight (king EXCLUDED) attacked from ``attacker_sq``.

    Uses ``board.attacks`` (the static attack set of the piece on the square).
    """
    out: list[int] = []
    for t in board.attacks(attacker_sq):
        pc = board.piece_at(t)
        if pc is not None and pc.color == enemy and pc.piece_type in _TARGET_TYPES:
            out.append(t)
    return out


def _is_free_gift(board: chess.Board, attacker_sq: int, color: chess.Color) -> bool:
    """Is the forking piece on ``attacker_sq`` a trivial give-away?

    True iff an enemy PAWN attacks the square AND no friendly piece defends it
    (pawn-takes-undefended-piece ends the fork for free). Conservative on
    purpose — only the one unambiguous gift case is excluded.
    """
    enemy = not color
    pawn_attacks_it = any(
        board.piece_type_at(a) == chess.PAWN
        for a in board.attackers(enemy, attacker_sq)
    )
    if not pawn_attacks_it:
        return False
    defended = bool(board.attackers(color, attacker_sq))
    return not defended


def _static_forkers(board: chess.Board, color: chess.Color) -> list[int]:
    """Side-to-move squares whose piece statically forks >= 2 enemy targets and
    is not a trivial free gift."""
    enemy = not color
    out: list[int] = []
    for sq in chess.SQUARES:
        pc = board.piece_at(sq)
        if pc is None or pc.color != color:
            continue
        if len(_fork_targets(board, sq, enemy)) >= 2 and not _is_free_gift(board, sq, color):
            out.append(sq)
    return out


def detect_fork(board: chess.Board, /, **_ctx: object) -> Label:
    """STATIC: a side-to-move piece attacks >= 2 enemy pieces (>= a knight each),
    not a trivial free gift. King excluded from the static count."""
    color = board.turn
    forkers = _static_forkers(board, color)
    primary = max(forkers, key=lambda s: relative_rank(color, s)) if forkers else None
    n_targets = (
        len(_fork_targets(board, primary, not color)) if primary is not None else 0
    )
    return Label(
        concept=concept,
        present=bool(forkers),
        square=primary,
        squares=tuple(forkers),
        label_source="P",
        detail={"n_forkers": len(forkers), "n_targets": n_targets},
    )


def fork_static_oracle(board: chess.Board) -> bool:
    """INDEPENDENT static oracle (different code path from the predicate).

    Where ``detect_fork`` iterates each friendly square and reads its outgoing
    ``board.attacks`` set, this oracle iterates the ENEMY target pieces and asks
    ``board.attackers(color, target_sq)`` (the inverse-direction query),
    tallying how many distinct targets each friendly attacker square hits. A
    static fork exists iff some friendly square hits >= 2 targets AND is not a
    trivial free gift. Same concept, opposite-direction attack query — so
    agreement is a meaningful cross-check, not a tautology.
    """
    color = board.turn
    enemy = not color
    attacker_hits: dict[int, int] = {}
    for piece_type in _TARGET_TYPES:
        for tsq in board.pieces(piece_type, enemy):
            for a in board.attackers(color, tsq):
                attacker_hits[a] = attacker_hits.get(a, 0) + 1
    for asq, count in attacker_hits.items():
        if count >= 2 and not _is_free_gift(board, asq, color):
            return True
    return False


def _lands_fork(board_after: chess.Board, mover: chess.Color, landed_sq: int) -> bool:
    """Does the piece that just moved to ``landed_sq`` fork the opponent?

    Called on the CHILD position (``mover`` has just moved; it is the
    opponent's turn). True iff that piece attacks >= 2 enemy (opponent) pieces
    each worth >= a knight, OR it attacks the enemy KING plus >= 1 other piece
    worth >= a knight (the royal fork that cannot exist statically), AND the
    forking piece is not a trivial free gift to the opponent.

    The fork is attributed ONLY to the moved piece on ``landed_sq`` (a discovered
    second-attacker is a different motif, ``discovered``); this keeps the
    "the move CREATES the fork" semantics tight.
    """
    enemy = not mover  # the opponent, who is now to move
    targets = 0
    king_hit = False
    for t in board_after.attacks(landed_sq):
        pc = board_after.piece_at(t)
        if pc is None or pc.color != enemy:
            continue
        if pc.piece_type == chess.KING:
            king_hit = True
        elif pc.piece_type in _TARGET_TYPES:
            targets += 1
    if targets >= 2:
        forks = True
    elif king_hit and targets >= 1:
        forks = True
    else:
        return False
    # Not a trivial free gift: the landed piece must not be pawn-takeable while
    # undefended (computed from the mover's perspective on the child board).
    return not _is_free_gift(board_after, landed_sq, mover)


def detect_fork_threatened(board: chess.Board, /, **_ctx: object) -> Label:
    """THREATENED (~1-ply, SOUNDNESS-CRITICAL): a legal side-to-move move LANDS a
    fork the mover did not already have.

    For each legal move: push it, check whether the piece that just moved forks
    the opponent (>= 2 targets >= a knight, OR king + 1 such target), the forking
    piece is not a trivial free gift, AND a fork did not already statically exist
    before the move (so we count CREATED forks, not pre-existing ones). Returns
    ``present=True`` iff any legal move qualifies. ``square`` = the destination
    square of the (first, by own-rank) creating move; ``detail`` records the
    creating move UCI and the target count.

    What counts as "creates a fork" (conservative, exact):
    - The fork is attributed to the MOVED piece only (discovered double-attacks
      are the ``discovered`` motif, not this one).
    - The enemy king IS a valid target here (royal forks are legal as a move).
    - The free-gift exclusion is applied on the child board (a forking move that
      simply hangs the forker to an enemy pawn for free does NOT count).
    - A move is NOT counted if a static fork already existed (we want CREATED).

    SEE BEYOND: this predicate intentionally does NOT verify the fork wins
    material, nor that the forking piece survives a non-pawn recapture, nor that
    the two targets cannot both flee in one tempo. Those are the flagged
    soundness ambiguities (module-level FLAGS list) the Conductor must hand-audit.
    """
    color = board.turn
    pre_existing = bool(_static_forkers(board, color))
    creating_moves: list[tuple[int, str, int]] = []  # (to_sq, uci, n_targets)
    for mv in board.legal_moves:
        board.push(mv)
        try:
            if _lands_fork(board, color, mv.to_square):
                enemy = not color
                n = sum(
                    1
                    for t in board.attacks(mv.to_square)
                    if (pc := board.piece_at(t)) is not None
                    and pc.color == enemy
                    and pc.piece_type in _TARGET_TYPES
                )
                creating_moves.append((mv.to_square, mv.uci(), n))
        finally:
            board.pop()
    # Only CREATED forks count (a static fork is the static predicate's job).
    present = bool(creating_moves) and not pre_existing
    primary = (
        max(creating_moves, key=lambda x: relative_rank(color, x[0]))
        if (creating_moves and not pre_existing)
        else None
    )
    return Label(
        concept="fork_threatened",
        present=present,
        square=primary[0] if primary else None,
        squares=tuple(sorted({m[0] for m in creating_moves})) if not pre_existing else (),
        label_source="P",
        detail={
            "n_creating_moves": len(creating_moves) if not pre_existing else 0,
            "creating_move": primary[1] if primary else "",
            "n_targets": primary[2] if primary else 0,
            "static_fork_already_present": pre_existing,
        },
    )


def fork_threatened_oracle(board: chess.Board) -> bool:
    """INDEPENDENT threatened oracle (different code path from the predicate).

    Re-derives "a legal move creates a fork" WITHOUT the
    ``detect_fork``/``_lands_fork`` helpers' outgoing-attack scan: for each legal
    move it pushes, then iterates the ENEMY target pieces and counts how many are
    in ``board.attackers(mover, target_sq)`` of the just-moved square (the
    inverse-direction query), adding the king via ``board.is_check()`` (the king
    being attacked on the child board == the mover gave check). Free-gift and
    pre-existing-fork exclusions match the predicate. Inverse query + check-based
    king detection make agreement a meaningful cross-check.
    """
    color = board.turn
    enemy = not color
    if _static_forkers(board, color):
        return False  # only CREATED forks count
    for mv in board.legal_moves:
        board.push(mv)
        try:
            landed = mv.to_square
            targets = 0
            for piece_type in _TARGET_TYPES:
                for tsq in board.pieces(piece_type, enemy):
                    if landed in board.attackers(color, tsq):
                        targets += 1
            king_hit = board.is_check()  # mover's move gives check == attacks K
            if targets >= 2 or (king_hit and targets >= 1):
                if not _is_free_gift(board, landed, color):
                    return True
        finally:
            board.pop()
    return False


# === SOUNDNESS FLAGS (Conductor must hand-audit the THREATENED predicate) ====
# Cases where "creates a fork" is judgment-dependent and the predicate makes a
# conservative-but-arguable call:
#   F1. Both targets flee in one tempo: the predicate fires even if the opponent
#       can save BOTH forked pieces with a single move (e.g. a check that the
#       fork itself delivers, or one piece defending the other). True 1-ply
#       threat geometry, but not necessarily a winning fork.
#   F2. Non-pawn recapture of the forker: the free-gift filter only excludes
#       pawn-takes-undefended-forker. A forking move that hangs the forker to a
#       MINOR/ROOK/QUEEN for material the opponent is happy to give still fires
#       (treated as a real fork the opponent must pay to break). Arguable.
#   F3. Forking a defended-equal piece + the king: king + a single defended
#       target fires (royal fork geometry); whether it wins depends on whether
#       the king must move and abandon the target — a causal question.
#   F4. The mover is themselves left in check is impossible (illegal move,
#       filtered by legal_moves), but a forking move that ALLOWS an immediate
#       enemy fork/mate in reply is NOT screened (1-ply horizon only).
FLAGS = (
    "F1: fires even if opponent saves both targets in one tempo",
    "F2: free-gift filter is pawn-only; non-pawn recapture of forker still fires",
    "F3: king + single defended target fires (royal-fork geometry, win unverified)",
    "F4: 1-ply horizon only; an enemy refutation in reply is not screened",
)
