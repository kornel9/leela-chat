"""Unit tests for the look-ahead dataset builder (no GPU/corpus needed).

Synthetic RAW puzzle dicts ({FEN, Moves}) in the Lichess corpus convention
(re-verified 2026-07-02): FEN = position BEFORE the opponent's setup move,
Moves[0] = the setup, Moves[1:] = the solution line (solver first). The
builder normalizes to the puzzle-start frame internally. Covers:
- sq2idx side-to-move-relative orientation (the board-encoding match, KF #2).
- normalization: setup applied; the SOLVER is the post-setup side-to-move.
- label = target square of the solver's 2-ply-ahead move (solution[2]).
- >=3-solution-ply / legality filtering.
- JSONL round-trip.
"""
from __future__ import annotations

import chess

from leela_chat.lookahead.dataset import (
    LookaheadExample,
    _sq2idx,
    _target_square_name,
    build_lookahead_dataset,
    read_jsonl,
    write_jsonl,
)


def test_sq2idx_white_to_move_is_absolute():
    """White-to-move: a1=0, h1=7, a8=56, h8=63 (standard a1=0 order)."""
    assert _sq2idx("a1", True) == 0
    assert _sq2idx("h1", True) == 7
    assert _sq2idx("a8", True) == 56
    assert _sq2idx("h8", True) == 63
    assert _sq2idx("e4", True) == 28  # rank 4 -> (4-1)*8 + 4 = 28


def test_sq2idx_black_to_move_mirrors_rank():
    """Black-to-move: ranks are mirrored (9 - rank) so the mover is 'at the bottom'."""
    # a8 for black: rank 8 -> 9-8=1 -> (1-1)*8 + 0 = 0
    assert _sq2idx("a8", False) == 0
    assert _sq2idx("h8", False) == 7
    assert _sq2idx("a1", False) == 56
    assert _sq2idx("h1", False) == 63
    # File is NOT mirrored, only the rank.
    assert _sq2idx("e4", False) == _sq2idx("e5", True)  # rank4 black <-> rank5 white


def test_sq2idx_matches_vendor_when_available():
    """If the vendored network sq2idx imports, our local copy agrees on all squares.

    Best-effort: returns False (skips the assertion) when the BT4 stack isn't
    importable locally. Never silently passes on a real mismatch — it raises.
    """
    from leela_chat.lookahead.dataset import _assert_sq2idx_matches_vendor

    # Either it agrees (returns True) or the vendor import is unavailable (False).
    # A real mismatch raises AssertionError inside the helper.
    result = _assert_sq2idx_matches_vendor()
    assert result in (True, False)


def test_target_square_name():
    assert _target_square_name("e2e4") == "e4"
    assert _target_square_name("e7e8q") == "e8"  # promotion: target is e8
    assert _target_square_name("g1f3") == "f3"


def test_build_dataset_normalizes_setup_and_labels_solver_2ply_target():
    """Raw row (pre-setup FEN + setup-first Moves) is normalized: the setup
    is applied, the SOLVER is the post-setup side-to-move, and the label is
    the target square of the solver's 2-ply-ahead move (solution[2])."""
    fen = chess.STARTING_FEN  # WHITE to move = the OPPONENT (plays the setup)
    # Raw line: e2e4 (setup, W) | solution: e7e5 (B, solver) g1f3 (W) b8c6 (B, solver 2-ply-ahead).
    moves = "e2e4 e7e5 g1f3 b8c6"
    examples = build_lookahead_dataset([{"FEN": fen, "Moves": moves}])
    assert len(examples) == 1
    ex = examples[0]
    # Normalized fen = after the setup, BLACK (the solver) to move.
    expected = chess.Board(fen)
    expected.push_uci("e2e4")
    assert ex.fen == expected.fen()
    # Label = solution[2] = b8c6 -> c6, in the SOLVER's (black) orientation.
    assert ex.target_square == _sq2idx("c6", False)
    # Line = the solution only (solver at even indices).
    assert ex.line == "e7e5 g1f3 b8c6"


def test_build_dataset_white_solver_uses_white_orientation():
    """Black-to-move raw FEN => black plays the setup => WHITE is the solver."""
    # Position after 1.e4 — black to move (the opponent).
    fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
    # Raw: e7e5 (setup, B) | solution: g1f3 (W solver) b8c6 (B) f1b5 (W, 2-ply-ahead).
    moves = "e7e5 g1f3 b8c6 f1b5"
    examples = build_lookahead_dataset([{"FEN": fen, "Moves": moves}])
    assert len(examples) == 1
    # White solver -> white orientation for b5.
    assert examples[0].target_square == _sq2idx("b5", True)


def test_build_dataset_skips_short_lines():
    """Lines whose SOLUTION is shorter than min_plies (no solution[2]) are skipped."""
    fen = chess.STARTING_FEN
    # Raw 3 plies = setup + 2 solution plies -> too short.
    examples = build_lookahead_dataset([{"FEN": fen, "Moves": "e2e4 e7e5 g1f3"}])
    assert examples == []


def test_build_dataset_skips_illegal_line():
    """A line with an illegal move on replay is dropped."""
    fen = chess.STARTING_FEN
    # Setup e2e4 legal; then e2e4 again is illegal (wrong side, pawn gone).
    examples = build_lookahead_dataset([{"FEN": fen, "Moves": "e2e4 e2e4 e7e5 g1f3"}])
    assert examples == []


def test_build_dataset_skips_illegal_setup():
    """A raw row whose setup move is illegal on the raw FEN is dropped."""
    fen = chess.STARTING_FEN  # white to move
    # e7e5 is a black move — illegal as the setup on a white-to-move FEN.
    examples = build_lookahead_dataset([{"FEN": fen, "Moves": "e7e5 g1f3 b8c6 f1b5"}])
    assert examples == []


def test_build_dataset_skips_malformed_rows():
    """Rows missing FEN or Moves are skipped without crashing."""
    rows = [
        {"FEN": chess.STARTING_FEN},  # no Moves
        {"Moves": "e2e4 e7e5 g1f3 b8c6"},  # no FEN
        {"FEN": chess.STARTING_FEN, "Moves": ""},  # empty Moves
    ]
    assert build_lookahead_dataset(rows) == []


def test_build_dataset_carries_metadata():
    """PuzzleId and Rating are carried through when present."""
    fen = chess.STARTING_FEN
    rows = [{"FEN": fen, "Moves": "e2e4 e7e5 g1f3 b8c6", "PuzzleId": "abc12",
             "Rating": 1900}]
    ex = build_lookahead_dataset(rows)[0]
    assert ex.puzzle_id == "abc12"
    assert ex.rating == 1900


def test_jsonl_round_trip(tmp_path):
    """write_jsonl + read_jsonl preserves examples (normalized frame)."""
    fen = chess.STARTING_FEN
    examples = build_lookahead_dataset(
        [{"FEN": fen, "Moves": "e2e4 e7e5 g1f3 b8c6", "PuzzleId": "p1", "Rating": 1800}]
    )
    out = tmp_path / "ds.jsonl"
    n = write_jsonl(examples, out)
    assert n == 1
    back = read_jsonl(out)
    assert len(back) == 1
    expected = chess.Board(fen)
    expected.push_uci("e2e4")
    assert back[0].fen == expected.fen()  # puzzle-start (post-setup) fen
    assert back[0].target_square == examples[0].target_square
    assert back[0].line == "e7e5 g1f3 b8c6"  # solution line only
    assert back[0].puzzle_id == "p1"


def test_target_square_in_range():
    """All produced target squares are valid board indices 0-63 (and the
    fixture actually produces an example — no vacuous pass)."""
    fen = chess.STARTING_FEN
    examples = build_lookahead_dataset(
        [{"FEN": fen, "Moves": "d2d4 d7d5 c2c4 e7e6"}]
    )
    assert len(examples) == 1
    assert all(0 <= ex.target_square <= 63 for ex in examples)


def test_longer_line_uses_index_2_not_last():
    """With a longer solution, the label is still solution[2]'s target, not the last move."""
    fen = chess.STARTING_FEN
    # Setup e2e4 | solution: e7e5 g1f3 b8c6 f1b5 a7a6 -> solution[2]=b8c6 -> c6
    # (black solver orientation); last move a7a6 -> a6 (different).
    moves = "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6"
    ex = build_lookahead_dataset([{"FEN": fen, "Moves": moves}])[0]
    assert ex.target_square == _sq2idx("c6", False)
    assert ex.target_square != _sq2idx("a6", False)
