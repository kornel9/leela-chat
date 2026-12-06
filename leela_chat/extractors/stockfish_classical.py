"""Stockfish classical-eval-term extractor (the ``eval`` console command).

Why this exists (Atlas codified-knowledge instrument, stage2_design.md §2.1.3):
the codified-human-knowledge basis ``B_codified`` wants one sub-basis built from
"Stockfish's evaluation term breakdown" — the per-position decomposition the
``eval`` console command prints. Each position becomes a fixed-length feature
vector ``s(x)``; across a corpus that is an ``[n, k]`` matrix whose columns are
later regressed into Leela's latent space.

This extractor is SEPARATE from ``extractors/stockfish.py`` (that one wraps the
UCI ``go``/``analyse`` search and returns a ``StockfishResult``). Here we drive
the *raw process* with the custom ``eval`` console command — ``eval`` is NOT a
UCI command, so ``chess.engine.SimpleEngine`` cannot issue it; we spawn the
binary and write to its stdin directly.

VERIFY-AGAINST-LIVE-TOOL FINDING (CLAUDE §8; stage2_design.md §2.1.3 + §5.6).
The design anticipated that "NNUE-only builds may print only the NNUE-derived
eval." That is exactly the case for the in-repo binary:

    Stockfish 16.1, third_party/stockfish/stockfish-ubuntu-x86-64-avx2

Stockfish removed the **classical** evaluation (the Material / Imbalance /
Pawns / Knights / Bishops / Rooks / Queens / Mobility / King-safety / Threats /
Passed / Space / Winnable term table) in version 16. There is no ``Use NNUE``
option to toggle it back (``uci`` lists no such option — verified). So the
"classical term table" the campaign names DOES NOT EXIST in this binary.

What the ``eval`` command DOES print, stably, for every position:
- an **NNUE network contributions** table: 8 evaluation *buckets*, each with a
  ``Material (PSQT)``, ``Positional (Layers)``, and ``Total`` contribution (cp,
  white-side, pawn units) — 24 numbers — plus a ``<-- this bucket is used``
  marker on the active bucket;
- an **NNUE evaluation** scalar and a **Final evaluation** scalar (white side).

That is the build's actual evaluation *decomposition* — a faithful, stable,
fixed-length per-position vector. We parse THAT (the bucket table + the two
summary scalars + the active-bucket one-hot), because the task is "parse whatever
the build prints into a fixed-length vector," and this build prints the NNUE
decomposition, not the classical terms. The downstream codified-basis build
should treat this as the Stockfish-eval sub-basis with the caveat that it is the
NNUE term breakdown, not the classical one (a different — arguably richer, but
less human-legible — vocabulary). If a true *classical*-term vector is required,
a pre-16 Stockfish (or a build with classical eval) must be supplied via the
``binary_path`` constructor arg; this extractor's parser is specific to the
SF16-style NNUE-contributions table.

Conventions: evals are pawn units (NOT centipawns) and white-side, exactly as
the ``eval`` command prints them. The board-art sections ("NNUE derived piece
values") are skipped — they are per-square and decorative for this purpose.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

# Default in-repo binary (Stockfish 16.1, NNUE-only — see module docstring).
DEFAULT_STOCKFISH_BINARY = (
    Path(__file__).resolve().parents[2]
    / "update_research"
    / "repos"
    / "CoSMIC-production"
    / "third_party"
    / "stockfish"
    / "stockfish-ubuntu-x86-64-avx2"
)

# The SF16 NNUE-contributions table always prints exactly 8 buckets.
_N_BUCKETS = 8

# A bucket row, e.g.:  "|  7         |  +  1.05   |  -  0.61   |  +  0.43   | <-- this bucket is used"
# Sign and magnitude are space-separated ("+  1.05"). NOTE: a value of exactly
# zero prints as a BARE "0.00" with NO sign token (verified on startpos), so the
# sign group is optional. The magnitude is always present.
_SIGN_NUM = r"(?:([+-])\s+)?([0-9]+\.[0-9]+)"
_BUCKET_ROW = re.compile(
    r"\|\s*(\d+)\s*\|\s*" + _SIGN_NUM + r"\s*\|\s*" + _SIGN_NUM + r"\s*\|\s*" + _SIGN_NUM + r"\s*\|(.*)$"
)

# Summary lines, e.g. "NNUE evaluation        +0.09 (white side)"
#                     "Final evaluation       +0.11 (white side) [with scaled NNUE, ...]"
_NNUE_EVAL = re.compile(r"NNUE evaluation\s+([+-]?[0-9]+\.[0-9]+)")
_FINAL_EVAL = re.compile(r"Final evaluation\s+([+-]?[0-9]+\.[0-9]+)")

# The "none (in check)" / mate edge case: Stockfish refuses to print eval terms.
_NONE_EVAL = re.compile(r"Final evaluation\s*:?\s*none", re.IGNORECASE)


def _signed(sign: str | None, magnitude: str) -> float:
    """Combine an optional ``+``/``-`` sign token and a magnitude into a float.

    ``sign`` is ``None`` for a bare ``0.00``-style cell (Stockfish drops the sign
    for exact zeros); treated as positive.
    """
    val = float(magnitude)
    return -val if sign == "-" else val


# Stable term-name layout for the fixed-length vector. Order is load-bearing:
# the vector index N maps to TERM_NAMES[N] for every position.
def _build_term_names() -> list[str]:
    names: list[str] = []
    for b in range(_N_BUCKETS):
        names.append(f"bucket{b}_material_psqt")
        names.append(f"bucket{b}_positional_layers")
        names.append(f"bucket{b}_total")
    names.append("used_bucket_total")  # the Total of the active bucket (the eval Stockfish uses)
    names.append("nnue_evaluation")
    names.append("final_evaluation")
    # 8 one-hot flags marking which bucket is active for this position.
    for b in range(_N_BUCKETS):
        names.append(f"used_bucket_onehot_{b}")
    return names


TERM_NAMES: list[str] = _build_term_names()
VECTOR_LENGTH: int = len(TERM_NAMES)  # 8*3 + 3 + 8 = 35


class StockfishClassicalEval(BaseModel):
    """Parsed Stockfish ``eval``-command term decomposition for one position.

    ``terms`` is the name->value map; ``vector`` is the same data in a
    fixed-length, index-stable list (``term_names[i]`` labels ``vector[i]``).
    All values are pawn units, white-side, exactly as the ``eval`` command
    prints them. See the module docstring for why this is the NNUE bucket
    decomposition and not the (removed-in-SF16) classical term table.
    """

    fen: str = Field(..., description="FEN of the evaluated position.")
    terms: dict[str, float] = Field(
        ..., description="Term-name -> value (pawn units, white-side)."
    )
    vector: list[float] = Field(
        ..., description="Fixed-length feature vector; index-aligned with term_names."
    )
    term_names: list[str] = Field(
        ..., description="Names for each vector slot (length == len(vector))."
    )
    used_bucket: int = Field(
        ..., ge=-1, description="Index of the active NNUE bucket (-1 if not marked)."
    )

    model_config = ConfigDict(frozen=True)


class StockfishClassicalExtractor:
    """Spawns the Stockfish binary per call and parses the ``eval`` term table.

    The binary path is a constructor arg so a different build (e.g. a pre-16
    Stockfish that still emits the classical term table) can be substituted.
    Graceful failure: if the binary is missing or the output cannot be parsed,
    :meth:`extract` logs and returns ``None`` rather than raising.
    """

    def __init__(self, binary_path: str | Path = DEFAULT_STOCKFISH_BINARY) -> None:
        """Store the binary path. No process is spawned until :meth:`extract`."""
        self.binary_path = Path(binary_path)

    def extract(self, fen: str, *, timeout: float = 10.0) -> StockfishClassicalEval | None:
        """Run ``eval`` on ``fen``; return the parsed decomposition or ``None``.

        Spawns the binary, writes ``position fen <fen>\\neval\\nquit\\n`` to its
        stdin, captures stdout, and parses the NNUE-contributions table. Returns
        ``None`` (with a logged WARNING/ERROR) on any failure: missing binary,
        non-zero exit, timeout, or an unparseable / absent term table.

        Args:
            fen: Position in FEN. Passed verbatim to ``position fen``.
            timeout: Subprocess wall-clock budget in seconds.

        Returns:
            :class:`StockfishClassicalEval`, or ``None`` on failure.
        """
        if not self.binary_path.exists():
            logger.error(
                f"stockfish_classical: binary not found at {self.binary_path}; "
                "returning None (supply binary_path to the constructor)."
            )
            return None

        commands = f"position fen {fen}\neval\nquit\n"
        try:
            proc = subprocess.run(
                [str(self.binary_path)],
                input=commands,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            logger.error(f"stockfish_classical: timeout after {timeout}s on fen={fen}")
            return None
        except OSError as exc:  # not executable, ENOEXEC, etc.
            logger.error(f"stockfish_classical: failed to spawn binary: {exc}")
            return None

        if proc.returncode != 0:
            logger.warning(
                f"stockfish_classical: non-zero exit {proc.returncode} on fen={fen}; "
                f"stderr={proc.stderr.strip()[:200]}"
            )
            # Continue anyway — Stockfish sometimes exits non-zero after quit but
            # still produced valid stdout. Parsing decides success.

        return self._parse(fen, proc.stdout)

    def _parse(self, fen: str, output: str) -> StockfishClassicalEval | None:
        """Parse Stockfish ``eval`` stdout into a :class:`StockfishClassicalEval`."""
        if _NONE_EVAL.search(output):
            # In-check / terminal positions: Stockfish prints "Final evaluation: none".
            logger.warning(
                f"stockfish_classical: 'none' eval (in check / terminal?) on fen={fen}"
            )
            return None

        # Collect bucket rows. Each captures: idx, sign1,mag1, sign2,mag2, sign3,mag3, tail.
        bucket_rows: dict[int, tuple[float, float, float]] = {}
        used_bucket = -1
        for line in output.splitlines():
            m = _BUCKET_ROW.match(line.strip())
            if not m:
                continue
            idx = int(m.group(1))
            material = _signed(m.group(2), m.group(3))
            positional = _signed(m.group(4), m.group(5))
            total = _signed(m.group(6), m.group(7))
            tail = m.group(8)
            bucket_rows[idx] = (material, positional, total)
            if "this bucket is used" in tail:
                used_bucket = idx

        if len(bucket_rows) != _N_BUCKETS or set(bucket_rows) != set(range(_N_BUCKETS)):
            logger.warning(
                f"stockfish_classical: expected {_N_BUCKETS} bucket rows, "
                f"got {sorted(bucket_rows)} on fen={fen}; cannot build stable vector."
            )
            return None

        nnue_m = _NNUE_EVAL.search(output)
        final_m = _FINAL_EVAL.search(output)
        if nnue_m is None or final_m is None:
            logger.warning(
                f"stockfish_classical: missing NNUE/Final eval summary on fen={fen}."
            )
            return None
        nnue_eval = float(nnue_m.group(1))
        final_eval = float(final_m.group(1))

        # Build the fixed-length vector in TERM_NAMES order.
        vector: list[float] = []
        for b in range(_N_BUCKETS):
            material, positional, total = bucket_rows[b]
            vector.extend([material, positional, total])
        used_total = bucket_rows[used_bucket][2] if used_bucket >= 0 else 0.0
        vector.append(used_total)
        vector.append(nnue_eval)
        vector.append(final_eval)
        for b in range(_N_BUCKETS):
            vector.append(1.0 if b == used_bucket else 0.0)

        if len(vector) != VECTOR_LENGTH:  # invariant guard
            logger.error(
                f"stockfish_classical: internal vector length {len(vector)} != "
                f"{VECTOR_LENGTH}; parser/term-name drift. fen={fen}"
            )
            return None

        # numpy round-trip confirms a clean float vector (task asks for numpy).
        arr = np.asarray(vector, dtype=np.float64)
        terms = {name: float(val) for name, val in zip(TERM_NAMES, arr.tolist())}

        logger.debug(
            f"stockfish_classical: fen={fen} used_bucket={used_bucket} "
            f"nnue={nnue_eval:+.2f} final={final_eval:+.2f} "
            f"vector_len={len(vector)}"
        )
        return StockfishClassicalEval(
            fen=fen,
            terms=terms,
            vector=arr.tolist(),
            term_names=list(TERM_NAMES),
            used_bucket=used_bucket,
        )
