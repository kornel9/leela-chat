# Leela Chat

**Ask a superhuman chess engine *why*, and get an answer that can't be made up.**

Chess engines tell you *what* to play, not *why*. Large language models will
happily explain why, but they invent moves and evaluations. Leela Chat combines
the two safely. It extracts measurable signals from the Leela Chess Zero neural
network and its search (and from Stockfish as an independent referee), and a
frontier LLM acts strictly as a **translator** of those signals into plain
language. Before any answer reaches the user, a validator checks every move it
mentions for legality and every number against the extracted data. If the check
fails, the user gets a fallback built directly from the data. The same pattern
(constrain the LLM to verified facts, validate mechanically, log everything)
applies to any domain where a fluent but wrong answer is costly.

---

## Example

<img src="docs/img/rxd4.svg" alt="Chess position, Black to move; arrow shows Rxd4" width="300" align="right">

**Position:** Black to move. **Question:** *"Why Rxd4?"*

> Yes, Rxd4 is Leela's committed pick — 4199 of 4762 visits (88%, Q +0.92, the
> winning bucket from Black's perspective). This is the substantive finding: the
> network's pattern recognition doesn't suggest this move at any layer of
> computation — rank 43 at L=0, … only reaching rank 14 at L=14 and rank 9 at
> L=15. Rxd4 never enters BT4's top-5; its discovery is a search artifact … (the
> policy head's top suggestion is Rxb1+ at 33%, with Rxd4 unlisted). … Stockfish
> at depth 15 fully corroborates: Rxd4 first at −4.02 (winning for Black), with
> the next candidate Ra8 at only −1.60 … after Black removes the d4 knight, the
> back-rank attack with Rxb1+ and Qb8+ becomes decisive — exactly the kind of
> two-step combination where Leela's policy commits to the wrong half (Rxb1+
> first) and search has to reorder.

Excerpt from a `why_this_move --detailed` answer (an earlier prompt version);
every move and number in it passed the validator before it was shown. Full text and more examples:
[`docs/examples/`](docs/examples/).

<br clear="right">

## How it works

```mermaid
flowchart LR
    Q[FEN + question] --> H[Handler]
    H --> X[Extractors:<br/>BT4 network · Lc0 search ·<br/>board facts · Stockfish]
    X --> J[(Findings JSON)]
    J --> L[LLM translator<br/>versioned prompt]
    L --> V{Validator:<br/>legal moves?<br/>grounded numbers?}
    V -- pass --> A[Answer]
    V -- fail --> R[Stricter retry → else<br/>templated answer from JSON]
    R --> A
```

- **Extractors** return only facts (numbers, moves) as typed models. They never
  produce prose.
- **The LLM is called in exactly one place**, and every output goes through the
  validator. Nothing bypasses it.
- **Everything is logged**: findings, prompt version, raw and final answer,
  validation result, latency.

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Results at a glance

| | |
|---|---|
| Answers passing validation (100-question smoke battery) | **100%** (87% first try, 13% after one stricter retry) |
| Hallucinated moves reaching the user | **0** |
| Latency (median / p95), quick mode | **12.7 s / 23.3 s** (cap: 30 s) |
| Pretrained feature dictionary (Transcoders + Lorsa) for Leela's network | adopted after a 4/4 pre-registered reproduction check |
| Look-ahead probe: does Leela plan two moves ahead? | **62.7%** vs. 0.2% for a random-weights control |
| Mining *new* chess concepts from engine–human disagreements | **0 / 22** candidates passed (recorded null) |

Each gate's pass criteria were written down **before** its results were read.
Negative results are kept. Full methodology, caveats and sources:
[`docs/RESULTS.md`](docs/RESULTS.md).

## Status: what's built and what isn't

| Area | State |
|---|---|
| Four question types: *what is Leela seeing*, *why this move*, *did you consider X*, *why is my move wrong* | ✅ working (CLI) |
| Leela network signals (policy, value, per-layer move ranks) and search signals (visits, Q, search trajectory and why a move's evaluation dipped) | ✅ |
| Board-fact and Stockfish cross-check extractors | ✅ |
| Validator with retry and templated fallback; JSONL logging | ✅ |
| Concept probes with control tasks; look-ahead probe | ✅ research code |
| Sparse-feature extraction from Leela's network | 🔬 in progress |
| Feature labeling → feature-grounded explanations | ⏳ planned |
| Natural-language routing to handlers (currently chosen with `--handler`) | ⏳ planned |
| Web UI | ⏳ out of scope until the explanations are good enough |

**Known limitation:** the answers are faithful, but on hard positions they
narrate engine statistics more than they explain chess ideas. Because the
translator is not allowed to add chess knowledge of its own, closing that gap
requires richer signal from inside the network. That is the current work.

## Tech stack

Python 3.11 · PyTorch · Lc0 (Leela Chess Zero) with the BT4 transformer network ·
TransformerLens (vendored fork with BT4 support) · python-chess · Stockfish ·
Anthropic Claude API · Pydantic · pytest · uv

## Running it

```bash
uv sync
uv run pytest tests/unit            # CPU-only; no engines, GPU or API key needed
```

The full pipeline needs an NVIDIA GPU, Lc0 v0.32.1 with the BT4 weights
(`LC0_PATH`, `LC0_WEIGHTS`), Stockfish (`STOCKFISH_PATH`) and an Anthropic API
key (see `.env.example`):

```bash
uv run python -m leela_chat.cli ask \
  --fen "1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1" \
  --question "Why Rxd4?" --move d8d4 --detailed
```

## Repository map

```
leela_chat/
  extractors/   facts from Leela, Lc0 search, the board and Stockfish
  handlers/     one file per question type
  llm/          translation layer + versioned prompts
  validator/    legality + grounding checks
  engine/ network/   Lc0 / Stockfish wrappers; BT4 as a hookable transformer
  probes/ lookahead/ labeling/ features/   interpretability research code
  eval/         grader, LLM-as-judge, regression tooling
  _vendor/      third-party TransformerLens fork (see VENDOR.md)
tests/          unit, integration and eval-set tests
docs/           ARCHITECTURE · RESULTS · ENGINEERING_RULES · reports · examples
```

## How it was built

Built as a solo project in gated phases, each with exit criteria fixed in
advance ([`docs/ENGINEERING_RULES.md`](docs/ENGINEERING_RULES.md) §11). Every
significant design choice was recorded as an architecture decision record
(ADR); the most important ones are summarised in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#key-decisions). Development used Claude Code as an
AI coding assistant, working under the rules in `docs/ENGINEERING_RULES.md`.
