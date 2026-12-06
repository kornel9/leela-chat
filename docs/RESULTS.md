# Results

What has been measured, how, and what it does and doesn't show. Every gate
below had its pass criteria written down before its results were read. Negative
results are reported as measured.

---

## 1. Product pipeline — faithfulness and latency

### Smoke battery (100 questions, 2026-05-24)

A stratified sample of 20 Lichess-puzzle-database positions (tactical
puzzles across four rating bands, quiet middlegames, endgames, openings), run
through every handler and mode, for 100 end-to-end questions using production
prompts and Claude Opus.

| Metric | Result | Target |
|---|---|---|
| Responses passing validation | **100 / 100** | ≥ 90 % |
| — on first attempt | 87 / 100 | — |
| — after one stricter-prompt retry | 13 / 100 | — |
| Templated fallback used | 0 / 100 | ≤ 10 % |
| Hallucinated moves reaching the user | **0** | 0 |
| Validator parser false positives (correct prose wrongly rejected) | 0 | — |
| Latency, median / p95 / p99 | **12.7 s / 23.3 s / 25.6 s** | quick mode < 30 s |

Source: [`tests/eval/smoke_summaries/2026-05-24-postv6.md`](../tests/eval/smoke_summaries/2026-05-24-postv6.md);
method: [`tests/eval/SMOKE_BATTERY.md`](../tests/eval/SMOKE_BATTERY.md).

**Caveats.**
- The puzzle positions were later found to be one ply off (the Lichess database
  stores the position *before* the opponent's setup move; see §4). The
  faithfulness and latency numbers stand, because the validator checks grounding
  regardless of which move was asked about. The battery cannot be read as a
  puzzle-solving accuracy measure.
- Prompts have been iterated since (the active versions are newer than those
  used in this run).

### Deep-mode captures (2026-06-12)

Deep-mode `did_you_consider` answers on three review positions (50k-node
search passes) all validated: one on first attempt, two after the
stricter-prompt retry.
Examples: [`docs/examples/did_you_consider_captures.md`](examples/did_you_consider_captures.md).

**Owner verdict at this gate:** the mechanical bar was met (coherent, accurate,
no hallucination), but the chess-meaning bar was **not**. The prose faithfully
narrates search statistics without explaining the chess. This finding
redirected the project toward Phase 4: the next gain in explanation quality
has to come from new *signal* (network features), not from prompt wording,
because the translator is not allowed to add chess knowledge of its own.

### Unit suite

The unit tests run on CPU without Lc0, Stockfish, a GPU or an API key (engines
and the LLM are mocked or replayed from captured fixtures): **596 passed,
4 skipped** (the skipped tests exercise a live Stockfish binary when one is
present).

---

## 2. Interpretability — adopting a feature dictionary for Leela

| Check | Result |
|---|---|
| **Adopt-or-retrain gate** for Fudan University's pretrained Transcoders + Lorsa on BT4 (4 pre-registered parts: hook alignment, end-to-end run, paper-feature reproduction, firing density) | **4 / 4 pass → adopted**, no training needed. Firing density 30.0 features / square / layer (TopK = 30) on project positions. Six import/dependency bugs and one aggregation bug in the upstream code were found and fixed; none affected the weights. [Report](reports/feature_substrate_adoption.md) |
| **Substrate parity** (our BT4 port vs. lc0 + reproducing published feature effects) | Reproduced to 4 decimals: policy P(Qxh7+) = 0.4149; ablating one published feature moves it to 0.9169, matching the paper. [Report](reports/substrate_parity.md) |

## 3. Interpretability — what does Leela encode?

| Question | Result | Reading |
|---|---|---|
| Does BT4 linearly encode classic tactical motifs (fork, pin, discovered attack)? | Probe AUC **0.98–0.99** on the static arm | Motif geometry is clearly encoded. The "threatened" arm was weaker (0.63–0.88) and confounded, so it was not used for any claim |
| Does BT4 plan ahead? (port of Jenner et al.'s look-ahead probe to BT4) | Predicts the solver's move two plies ahead **62.7 %** at layer 14, vs. **0.2 %** for a random-weights model and **2.5 %** with shuffled labels; every pre-registered bar passes, at every layer 10–14 | Real learned look-ahead in BT4. Below the 92 % the original paper reports for a different network |
| Can we mine *new* concepts from positions where Leela's evaluation diverges from strong human play? (22 candidate clusters) | **0 / 22** pass the pre-registered gate: any property describing a cluster was common chess vocabulary (precision 0.01–0.14 vs. a 0.75 bar). A follow-up teachability test (can a small student model learn the cluster?) was also 0 / 22 | Recorded as a substantive null for this clustering method. Other methods are not excluded; reopening this line requires a new pre-registered approach |

An earlier "vertical slice" (feature-grounded explanation of one position) ran
end-to-end but produced an explanation of a mate-in-1 that the owner (a 2000+
player) judged useless. This is the reason gates now have to measure *value to a
player*, not just whether the pipeline produces internally grounded output.

## 4. Engineering lessons recorded along the way

- **A legality check cannot validate a data convention.** A Lichess-database
  "fix" passed because both readings produce legal moves. A semantic check
  caught it: in 3,000 mate-in-1 rows, one reading mates 3000/3000 times and the
  other 0/3000.
- **Engine state can fake a result.** A cold vs. warm neural-network cache
  changed measured search deltas by 5–200×, and once produced an "impossible"
  20× parallel speedup. Every trajectory measurement now controls the engine
  state explicitly.
- **Exit codes lie.** After a GPU change, an incompatible engine binary died
  mid-search while the batch job exited 0 with an empty output. Batch steps now
  gate success on a "measurement happened" invariant (nodes searched > 0).
- **Validators need false-positive tests.** Several validator rules were
  tightened after correct prose was wrongly rejected; each fix ships with a
  test that the rule still fires where it should.
