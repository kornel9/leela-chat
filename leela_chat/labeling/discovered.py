"""[P] T1 — `discovered`: a discovered attack (inherently MOVE-based).

A DISCOVERED ATTACK is, by definition, a move phenomenon: a friendly piece moves
OFF a line, UNCOVERING a friendly slider (bishop/rook/queen) behind it that now
attacks an enemy piece it could not attack before. The discovering piece is NOT
the one delivering the uncovered attack — that is what makes it "discovered"
(and what separates it from an ordinary fork/pin/skewer attributed to the moved
piece). The strongest case is a discovered CHECK (the uncovered attack hits the
enemy king), often combined with a second threat from the moved piece.

Because the motif is move-based, the THREATENED form is the PRIMARY predicate:

- ``detect_discovered_threatened`` — PRIMARY, ~1-ply, SOUNDNESS-CRITICAL. True
  iff some legal side-to-move move UNCOVERS a friendly slider's attack on an
  enemy piece worth >= a knight (or the enemy king == discovered check) that the
  slider did NOT attack before the move. The uncovering piece must differ from
  the uncovered slider.

- ``detect_discovered`` — the "static-on-delivered" form. There is no static
  board that shows a discovered attack mid-creation (it IS the move). Per the
  brief, the static-on-delivered reading is: GIVEN a position reached just after
  a discovering move, the uncovered attack is simply "a friendly slider attacks
  an enemy piece". Concretely we register the static form as: the side to move
  has a slider attacking an enemy piece worth >= a knight along a line where the
  slider is the ONLY friendly attacker on that ray (i.e. the line is already
  open onto the target) — the residue a discovered attack leaves on the board.
  This is intentionally a weak/over-broad static label (every open-line slider
  attack qualifies); the MEANINGFUL signal is the threatened form. The static
  form exists only so the pair has a registered static entry and an audit gate.

``square`` (threatened) = the uncovered target; ``square`` (static) = the
attacked enemy piece on the open line.
"""
from __future__ import annotations

import chess

from leela_chat.labeling.base import Label, relative_rank

concept = "discovered"
tier = "T1"
label_source = "P"

_SLIDERS = (chess.BISHOP, chess.ROOK, chess.QUEEN)
# An uncovered attack on a piece worth >= a knight (or the king) is meaningful.
_TARGET_TYPES = (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)


def _slider_targets(board: chess.Board, slider_sq: int, enemy: chess.Color,
                    *, include_king: bool) -> set[int]:
    """Enemy pieces (>= a knight, optionally the king) the slider on
    ``slider_sq`` attacks AS-IS."""
    out: set[int] = set()
    for t in board.attacks(slider_sq):
        pc = board.piece_at(t)
        if pc is None or pc.color != enemy:
            continue
        if pc.piece_type in _TARGET_TYPES:
            out.add(t)
        elif include_king and pc.piece_type == chess.KING:
            out.add(t)
    return out


def _open_line_slider_attacks(board: chess.Board, color: chess.Color) -> list[int]:
    """Static-residue form: enemy pieces (>= a knight) attacked by a side-to-move
    slider where that slider is the ONLY thing on its ray to the target (the line
    is open). Returns the attacked enemy squares.

    King excluded (a slider attacking the enemy king statically is illegal).
    """
    enemy = not color
    out: list[int] = []
    for ptype in _SLIDERS:
        for ssq in board.pieces(ptype, color):
            for t in _slider_targets(board, ssq, enemy, include_king=False):
                out.append(t)
    # Dedupe, preserve order.
    seen: set[int] = set()
    uniq: list[int] = []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def detect_discovered(board: chess.Board, /, **_ctx: object) -> Label:
    """STATIC-on-delivered (weak residue form — see module docstring).

    The side to move has a slider attacking an enemy piece worth >= a knight on
    an open line. This is deliberately over-broad; the discovered-attack SIGNAL
    is the threatened predicate. Registered so the pair has a static entry.
    """
    color = board.turn
    targets = _open_line_slider_attacks(board, color)
    primary = max(targets, key=lambda s: relative_rank(color, s)) if targets else None
    return Label(
        concept=concept,
        present=bool(targets),
        square=primary,
        squares=tuple(targets),
        label_source="P",
        detail={"n_open_line_attacks": len(targets)},
    )


def discovered_static_oracle(board: chess.Board) -> bool:
    """INDEPENDENT static oracle (different code path from ``detect_discovered``).

    ``detect_discovered`` reads each slider's outgoing ``board.attacks`` set.
    This oracle instead iterates the ENEMY target pieces and asks whether any of
    their ``board.attackers(color, target_sq)`` is a SLIDER (the inverse query).
    Same fact, opposite direction — a meaningful cross-check.
    """
    color = board.turn
    enemy = not color
    for ptype in _TARGET_TYPES:
        for tsq in board.pieces(ptype, enemy):
            for a in board.attackers(color, tsq):
                if board.piece_type_at(a) in _SLIDERS:
                    return True
    return False


def _discovered_after(board: chess.Board, mv: chess.Move, mover: chess.Color,
                      pre_attacks: dict[int, set[int]]) -> int | None:
    """On the CHILD board (after ``mv`` by ``mover``), did the move UNCOVER a
    slider attack? Returns the uncovered target square, else None.

    ``pre_attacks`` maps each friendly slider square (BEFORE the move) to the
    enemy targets it attacked. A discovery = a friendly slider OTHER than the
    moved piece now attacks an enemy target it did NOT attack before, AND the
    moved piece was a blocker on that slider's ray (captured: the slider that
    discovers is not the moved piece, and the new target is genuinely newly
    reachable). King counts (discovered check).
    """
    enemy = not mover
    moved_to = mv.to_square
    # Iterate the mover's sliders on the CHILD board.
    for ptype in _SLIDERS:
        for ssq in board.pieces(ptype, mover):
            if ssq == moved_to:
                continue  # the moved piece is not the "discoverer"
            now = _slider_targets(board, ssq, enemy, include_king=True)
            before = pre_attacks.get(ssq, set())
            new_targets = now - before
            if new_targets:
                # Return the most-advanced newly attacked target (king first if any).
                king_sq = board.king(enemy)
                if king_sq in new_targets:
                    return king_sq
                return max(new_targets, key=lambda s: relative_rank(mover, s))
    return None


def detect_discovered_threatened(board: chess.Board, /, **_ctx: object) -> Label:
    """PRIMARY (~1-ply, SOUNDNESS-CRITICAL): a legal side-to-move move UNCOVERS a
    friendly slider's attack on an enemy piece (>= a knight) or the enemy king.

    Algorithm: snapshot each friendly slider's current enemy-target set
    (``pre_attacks``). For each legal move, push it, then for every friendly
    slider OTHER than the just-moved piece, compute its enemy-target set on the
    child board; if it gained a target it did not have before, the move uncovered
    a discovered attack. ``present=True`` iff any legal move does so.

    What counts as a "discovered attack" (conservative, exact):
    - The UNCOVERED attacker (the slider that gains a target) must be DIFFERENT
      from the piece that moved — that is the definition of discovered. A moved
      piece attacking a new target is an ordinary attack, not a discovery.
    - The newly attacked enemy piece is worth >= a knight, OR is the king
      (discovered check). Uncovering an attack on a pawn does not count.
    - "Newly attacked" is per-slider set difference (target attacked AFTER but
      not BEFORE the move), so re-routing the SAME slider's attack onto a new
      square via a different blocker also reads as new — see FLAG D2.

    SEE BEYOND: does not verify the discovered attack wins material, nor that the
    moved piece also makes a threat (the strong "discovered double attack" case);
    a bare discovered attack on a defended piece still fires. See FLAGS.
    """
    color = board.turn
    enemy = not color
    pre_attacks: dict[int, set[int]] = {}
    for ptype in _SLIDERS:
        for ssq in board.pieces(ptype, color):
            pre_attacks[ssq] = _slider_targets(board, ssq, enemy, include_king=False)

    creating: list[tuple[int, str]] = []  # (target_sq, uci)
    for mv in board.legal_moves:
        board.push(mv)
        try:
            tgt = _discovered_after(board, mv, color, pre_attacks)
            if tgt is not None:
                creating.append((tgt, mv.uci()))
        finally:
            board.pop()
    primary = (
        max(creating, key=lambda x: relative_rank(color, x[0])) if creating else None
    )
    return Label(
        concept="discovered_threatened",
        present=bool(creating),
        square=primary[0] if primary else None,
        squares=tuple(sorted({c[0] for c in creating})),
        label_source="P",
        detail={
            "n_creating_moves": len(creating),
            "creating_move": primary[1] if primary else "",
        },
    )


def discovered_threatened_oracle(board: chess.Board) -> bool:
    """INDEPENDENT threatened oracle (different code path from the predicate).

    Re-derives "a legal move uncovers a slider attack" via the INVERSE query:
    snapshot, for each enemy target piece, the set of friendly SLIDER squares
    attacking it BEFORE the move (``board.attackers(color, tsq)`` filtered to
    sliders). For each legal move, push it, then for each enemy target recompute
    that slider-attacker set; a discovery exists iff some enemy target gains a
    NEW friendly slider attacker that is NOT the just-moved piece. Enemy king
    included (discovered check). The attacker-side (inverse) query vs the
    predicate's attack-side query makes agreement a meaningful cross-check.
    """
    color = board.turn
    enemy = not color

    def _slider_attackers_of(b: chess.Board, tsq: int) -> set[int]:
        return {a for a in b.attackers(color, tsq) if b.piece_type_at(a) in _SLIDERS}

    pre: dict[int, set[int]] = {}
    enemy_targets_before = []
    for ptype in (*_TARGET_TYPES, chess.KING):
        for tsq in board.pieces(ptype, enemy):
            enemy_targets_before.append(tsq)
            pre[tsq] = _slider_attackers_of(board, tsq)

    for mv in board.legal_moves:
        board.push(mv)
        try:
            moved_to = mv.to_square
            for ptype in (*_TARGET_TYPES, chess.KING):
                for tsq in board.pieces(ptype, enemy):
                    now = _slider_attackers_of(board, tsq)
                    new = now - pre.get(tsq, set())
                    new.discard(moved_to)  # the moved piece is not a discoverer
                    if new:
                        return True
        finally:
            board.pop()
    return False


# === SOUNDNESS FLAGS (Conductor must hand-audit the THREATENED predicate) ====
#   D1. Discoverer != moved piece is enforced, BUT a target that becomes attacked
#       because the MOVED piece captured a blocker (not because it vacated a
#       square) is still attributed to a different slider correctly — verify the
#       blocker-capture-on-the-ray edge case reads as intended.
#   D2. Per-slider set difference: if a slider's OWN line is unchanged but a
#       moved blocker shifts which target it hits, the set difference flags the
#       new target. This is a genuine discovery (the line opened to a new piece),
#       but a human might not call a re-aimed same-slider attack "discovered".
#   D3. Discovered attack on a DEFENDED piece fires (geometry, not win). The
#       strong motif is discovered CHECK or discovered double attack; a bare
#       discovered attack on a defended minor still counts here.
#   D4. The moved piece making its OWN new threat (the second prong of a
#       discovered double attack) is NOT required — only the uncovered prong is
#       tested. So a "discovery" with no follow-up by the moved piece fires.
#   D5. En passant / castling moves: pushing these can vacate/relocate multiple
#       squares (the rook in castling; the captured pawn square in EP). The
#       set-difference logic handles them, but they are the canonical predicate
#       pitfalls — the audit FENs include both strata; spot-check these rows.
FLAGS = (
    "D1: discoverer != moved piece enforced; verify blocker-capture-on-ray edge",
    "D2: re-aimed same-slider attack via a shifted blocker reads as 'discovered'",
    "D3: discovered attack on a DEFENDED piece fires (geometry, not material win)",
    "D4: moved piece's own second threat NOT required (bare discovery fires)",
    "D5: EP/castling vacate multiple squares — spot-check those audit rows",
)
