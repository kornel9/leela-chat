# Architecture

Leela Chat answers natural-language questions about a chess position by
extracting measurable signals from Leela Chess Zero (and, as an independent
referee, Stockfish), then having an LLM translate those signals into prose.
The central design problem is **faithfulness**: an LLM asked about chess will
happily invent moves and evaluations. The architecture exists to make that
impossible to reach the user.

## Request flow

```mermaid
flowchart LR
    U[User: FEN + question] --> CLI[CLI / conversation state]
    CLI --> H[Handler]
    H --> E1[Network extractors<br/>BT4 forward pass, per-layer policy]
    H --> E2[Search extractors<br/>Lc0 MCTS tree, Q-trajectory]
    H --> E3[Board-fact extractors<br/>threats, motifs, king safety, material]
    H --> E4[Stockfish extractors<br/>multi-PV, classical eval terms]
    E1 & E2 & E3 & E4 --> F[(Findings JSON<br/>typed Pydantic model)]
    F --> T[Translation layer<br/>versioned prompt + Claude]
    T --> V{Validator}
    V -- pass --> R[Response]
    V -- fail --> RT[Retry with stricter prompt]
    RT --> V2{Validator}
    V2 -- pass --> R
    V2 -- fail --> TF[Templated response<br/>built from JSON only]
    TF --> R
    R --> L[(JSONL log:<br/>findings, prompt version,<br/>raw + final response, latency)]
```

## Layers and contracts

| Layer | Location | Responsibility | Must not |
|---|---|---|---|
| Extractors | `leela_chat/extractors/` | Return facts only — numbers, UCI moves, FENs — as frozen Pydantic models | produce prose, call the LLM |
| Handlers | `leela_chat/handlers/` | Pick and orchestrate extractors for one question type; assemble the findings model | contain chess logic, call the LLM |
| Translation | `leela_chat/llm/translate.py` | The **only** LLM call site. Findings + question + history + versioned prompt → prose | skip validation |
| Validator | `leela_chat/validator/` | Mechanical check of every response against the findings | be bypassed |
| Engines | `leela_chat/engine/`, `leela_chat/network/` | Lc0/Stockfish UCI wrappers; BT4 loaded as a hookable transformer | — |

### Question types (handlers)

| Handler | Answers | Example |
|---|---|---|
| `what_is_leela_seeing` | What does Leela make of this position? | "What's going on here?" |
| `why_this_move` | Why does Leela play (or not play) move X? | "Why Rxd4?" |
| `did_you_consider` | Did Leela consider X, and what happened to it in search? | "Did you consider Rxb1+?" |
| `why_is_my_move_wrong` | What is wrong with the move I played? | "Why is Qg5 bad?" |

The handler is selected explicitly (`--handler`, or `--move` implies
`why_this_move`); natural-language routing is a stub for later.

### The validator

The validator (`leela_chat/validator/__init__.py`) is deliberately **strict and
mechanical** — it does not judge whether an argument is good, only whether every
checkable claim is grounded:

- **Move legality** — every SAN-like token is extracted and checked with
  python-chess against the position (and along quoted lines).
- **Number grounding** — every signed evaluation and percentage must appear in
  the findings within tolerance, or be one of an explicitly whitelisted set of
  derivations (e.g. visit share = child visits ÷ total nodes). Each whitelisted
  derivation ships with a false-positive test.
- **Citation completeness** — some findings may not be quoted selectively:
  prose that cites a move's first and last search evaluation but omits the dip
  in between (which would misrepresent a refuted move as "stable") is rejected.
- **Structure** — format violations and references to fields absent from the
  findings are rejected; API errors and empty responses go to the fallback.

Semantic quality ("is this explanation actually insightful?") is measured
offline by an LLM-as-judge grader (`leela_chat/eval/`), never on the live path.

### Prompts

Prompts are versioned files (`leela_chat/llm/prompts/{handler}/v{N}.md`)
referenced by a constant in each handler; every logged response records the
prompt version that produced it. This repository ships only the active
versions; the full iteration history is kept privately.

## Signals extracted

| Signal family | Examples | Source |
|---|---|---|
| Network ("intuition") | policy distribution, value/WDL, per-layer rank of each move (logit lens), confidence/entropy | BT4 forward pass via TransformerLens hooks |
| Search ("calculation") | visits, Q, principal variations, Q-trajectory over the search, trough decomposition (why a move's evaluation dipped) | Lc0 `--verbose-move-stats` + live stats |
| Board facts | threats, tactical motifs, king safety, material balance, PV consequences | python-chess |
| Referee | Stockfish multi-PV eval, classical eval terms, adversarial cross-check | Stockfish 16 |
| Interpretability (research) | sparse features (Transcoders + Lorsa), concept probes, look-ahead probe | Fudan pretrained dictionaries; own probes |

## Interpretability stack (research track)

- **Sparse features:** BT4's residual stream is decomposed with Fudan
  University's pretrained Transcoders (MLP sublayers) and Lorsa (attention),
  ~16k features per layer × 15 layers. Adopted after a pre-registered
  reproduction check rather than retraining (see `reports/`).
- **Concept probes** (`leela_chat/probes/`): linear probes with Hewitt–Liang
  control tasks, so a probe counts only if it beats a control by a selectivity
  margin.
- **Look-ahead probe** (`leela_chat/lookahead/`): a port of Jenner et al.'s
  bilinear future-move probe to BT4.
- **Concept labeling** (`leela_chat/labeling/`): deterministic board predicates
  (fork, pin, IQP, outpost, zugzwang…) used as ground truth for probes and
  features.

## Logging and evaluation

Every analysis writes one JSONL line (findings, prompt version, raw and final
response, validation result, latency). Regression floors before a change lands:
the unit suite (CPU-only, no engines needed), a stratified 100-question smoke
battery from the Lichess puzzle database (validator pass rate, fallback rate,
latency percentiles), and the owner's logged verdicts from real sessions.

## Key decisions

Design decisions were recorded as numbered architecture decision records
(ADRs); code comments cite them by number. The full log is kept in the private
research repository; the decisions that shaped the system most:

| ADR | Decision | Why |
|---|---|---|
| 0001 | Pin one network (BT4) | Every probe, feature dictionary and label is network-specific |
| 0005 | Frontier LLM as translator only; strict mechanical validator | Hallucination risk falls nonlinearly with model strength; semantic checks belong offline |
| 0012 | Two latency tiers: quick < 30 s, deep < 300 s | Deep search signals are worth waiting for; quick answers must stay interactive |
| 0016 | Hybrid warm/cold engine; trajectory passes always run cold | Engine cache state changed measured deltas by 5–200× |
| 0017 | Adopt pretrained sparse dictionaries before training our own | Weights for this exact network existed; a reproduction check was cheaper than training |
| 0019 | Select feature configs by chess ground truth, not SAE leaderboards | Generic SAE benchmarks are too noisy to choose architectures |
| 0025 | Pre-register every gate; build phases in order | Three early "value tests" failed because they ran ahead of their foundations |
