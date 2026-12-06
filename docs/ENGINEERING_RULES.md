# Engineering Rules

The rules this codebase is built against. Code comments cite them by section
number (e.g. "ENGINEERING_RULES.md §2 Rule 2"); the section numbers below are
kept stable so those references resolve. The key design decisions (ADRs) behind
these rules are summarised in [`ARCHITECTURE.md`](ARCHITECTURE.md#key-decisions).

---

## §2 — The three non-negotiable rules

### Rule 1: The LLM never invents chess facts

The LLM is a **translator**, not an analyst. It receives a JSON object of
findings extracted from Leela (and Stockfish) and writes prose about them. It
does not invent moves, evaluations, lines, or feature firings that are not in
the JSON, and it does not fill gaps with general chess knowledge. If the
findings don't contain enough to answer, the correct response is "I don't have
that information" — never a plausible-sounding guess.

### Rule 2: Every response is validated before it reaches the user

An output validator runs on every LLM response. It extracts every move-like
string and checks legality with python-chess; it extracts every evaluation
number and percentage and checks it is grounded in the findings JSON (within
tolerance, including a small set of explicitly-whitelisted derived ratios such
as visit share). On failure:

1. retry once with a stricter prompt;
2. if the retry also fails, fall back to a templated response built directly
   from the JSON;
3. log the failure;
4. never show an unvalidated response.

### Rule 3: The eval set is protected

Before a change to extraction, translation, or validation lands, the automatic
regression floors run (unit suite, validator pass rate on the smoke battery)
and are compared with the baseline. Positions are added to the eval set, never
removed. Each stage's success criteria are written down **before** its results
are read (pre-registration).

---

## §3 — Architecture invariants

```
USER → CLI / CONVERSATION → HANDLER → EXTRACTOR(S) → LEELA / STOCKFISH → findings JSON
                                                                            ↓
                                   VALIDATED RESPONSE ← VALIDATOR ← LLM ← prompt + JSON
```

- **Extractors return only facts** — numbers, FENs, UCI moves, feature IDs,
  activation strengths — always as a Pydantic model. No prose, no opinions.
- **Handlers orchestrate extractors** and assemble the findings model. They
  contain no chess logic and never call the LLM.
- **The translation layer is the only place the LLM is called.** It takes
  findings + question + history + a versioned prompt, and its output always
  goes through the validator.
- **Nothing bypasses the validator.**
- **Every analysis is logged** as one JSONL line: timestamp, FEN, question,
  handler, full findings, prompt version, raw LLM response, validation result,
  final response, latency.

File conventions: one handler per file in `leela_chat/handlers/`; one extractor
per logical operation in `leela_chat/extractors/`; prompts versioned as
`leela_chat/llm/prompts/{handler}/v{N}.md` and referenced by a constant in the
handler; Pydantic models live next to the code that produces them.

---

## §4 — Pinned foundations

| Item | Value |
|---|---|
| Python | 3.11, managed with `uv` |
| Leela network | `BT4-1024x15x32h-swa-6147500` (Lc0 `model.pb.gz` SHA-256 `66e6c1b5308c3423…`) |
| Lc0 | v0.32.1 |
| Sparse features | Fudan University pretrained Transcoders + Lorsa for BT4 (ADR-0017) |
| LLM | Anthropic Claude — Opus for production, Sonnet for prompt iteration (ADR-0005) |
| Logging / validation / tests | `loguru` / `pydantic` / `pytest` |

Changing the network invalidates every probe, feature dictionary, and label
built on it, so these are changed only through a new ADR.

---

## §6 — Code conventions

- Type hints on every signature; docstrings on every public function/class;
  `from __future__ import annotations` in every module.
- Pydantic models (frozen for value-like data) for every layer contract —
  never raw dicts across a layer boundary.
- Catch errors at boundaries (CLI, LLM client, subprocesses); never swallow
  silently. LLM/validator failures degrade to templated responses, not stack
  traces.
- Every extractor has a unit test on a known FEN; every handler has an
  integration test with the LLM mocked.

---

## §8 — Known pitfalls (learned the hard way)

- **Validator derivations.** The validator recognises only explicitly listed
  derived numbers (e.g. visit share = child visits / total nodes). A new
  extractor whose prose cites a derived ratio must extend the validator with
  the exact field-pair mapping plus a false-positive test — otherwise correct
  prose is rejected as ungrounded.
- **`--dry-run` must exercise the real failure surface.** Scale down the
  iteration *count*, never skip the iteration *content* (real LLM call, real
  engine call).
- **UCI `setoption` silently accepts unknown options.** Verify an engine option
  exists (parse the `uci` option list) before relying on it.
- **python-chess rejects "automatically managed" options** (e.g. `MultiPV`) in
  `configure()`; pass them per call to `analyse()` instead.
- **Engine state distorts trajectory measurements.** Cold vs. warm NN cache can
  change search-trajectory deltas by 5–200×; control and document the regime
  for every benchmark. A physically implausible ratio is a methodology bug
  first.
- **Hardware changes silently invalidate compiled binaries.** After a GPU
  architecture change, smoke every native binary with a real search, and gate
  batch-job success on a "measurement happened" invariant (nodes searched > 0),
  not on exit codes.
- **Data conventions need a semantic check, not a legality check.** (The Lichess
  puzzle FEN is the position *before* the opponent's setup move; legality could
  not distinguish the two readings, a mate-in-1 subset could.)
- **Research validity:** rank features by causal effect (ablation), never by
  activation; vocabulary is not content; use blind controls and measure the
  real-minus-control gap.
- **Implementation:** preserve full FEN metadata; handle underpromotion SAN;
  BT4's smolgen attention and attention-policy head are not vanilla
  transformer components.

---

## §11 — Phase gates

The project is built in gated phases, each with exit criteria fixed in advance:

| Phase | Scope | Status |
|---|---|---|
| 0 | Environment: Lc0 + BT4 + Stockfish + network hooks | done |
| 1 | Network-first chat MVP (policy / layer-wise signals) | done |
| 2 | MCTS integration: search-tree parsing, trajectories, 4 handlers, latency caps (quick < 30 s, deep < 300 s) | done (provisional close) |
| 3 | Concept probes, used as a naming aid for features | closed (lean) |
| 4 | Sparse features: adopt pretrained Transcoders + Lorsa, feature extraction | in progress |
| 5 | Feature labeling (≥ 500 labeled features, precision-checked) | not started |
| 6 | Differential / counterfactual analysis (ablation, patching) | not started |
| 7 | Reasoning pathways (attribution graphs narrated as steps) | not started |
| 8 | Polish and launch | not started |
