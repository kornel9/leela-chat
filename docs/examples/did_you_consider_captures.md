# 7d Step 5.C — exit-gate captures (cold regime, v7 prompt)

> Captured 2026-06-12 on the RTX 3090 pod (50k-node cold trajectory passes per
> ADR-0016 + its 7d amendment; did_you_consider/v7/deep). Closes clauses 1+2 of
> the 7c.9 exit gate; **clause 3 (KF-verified read) is PENDING — this doc is the
> review packet.** Verification status of clause 1: `extract_trajectory_decomposition`
> populates on all three positions (standalone pod diagnostic, culprits Ra8 / h6 /
> Qc7 with grounded PVs); the capture row does not serialize the field (known
> gap, cleanup item), but the WHY-narration engaging in the prose below is the
> end-to-end evidence.

## KF review checklist (per capture)
1. Coherent — reads cleanly?
2. Accurate — describes the actual search dynamic correctly?
3. No hallucination — every move/number grounded?
4. No cross-pass number mixing (normal-pass vs focused-pass numbers kept apart)?

## What it took (4 capture rounds; all structural responses surfaced for retro sign-off)
- **v7 prompt** (`did_you_consider/v7.md`): cold-regime rules — Guard 4 (Q numbers
  for at most focal+culprit; triplet-together citation; 8-ply PV quote cap),
  Rules A-D, explanations-over-numbers style per ADR-0025.
- **Validator fix 1 — satisfy-any warm-value attribution:** under cold data nearly
  every child shares q_first (the root first-glance value); a single legitimate
  trough-complete focal citation no longer re-binds to every sibling summary
  (was: structurally unsatisfiable, 4-6 false positives per response).
- **Validator fix 2 — cold-start flicker exemption:** a summary trough recorded at
  < MIN_TROUGH_CITATION_VISITS (=8) visits is first-glance noise and does not
  OBLIGATE citation (the 7c canonical 22-visit refutation trough still binds;
  unknown visit count fails closed).
- **Validator fix 3 — snapshot-Q provenance:** numbers matching
  trough_explanation.snapshots[*].q attribute to the WHY-narration (a complete
  dip story by construction) instead of re-binding to the culprit's own summary.
- 7 new validator unit tests (false-positive guards + still-fires guards). Suite: 342.


---

## user_06_kh8_idea (focal Kh8) — guaranteed-positive, cold delta 0.55

FEN: `2r2rk1/p5bp/2p5/4p1B1/N3Pn2/P2P4/2P2PpK/RR6 b - - 1 28` · focal: `g8h8 (Kh8)`

`source=llm` · `validation_ok=True` · prompt v7 (first-attempt pass)

> Yes, Kh8 is Leela's committed pick — 21,257 of 22,273 visits (95%, Q +0.62), squarely in the better bucket for Black. Network-time, Kh8 was a mid-pack candidate that climbed steadily: rank 17 at L=0, into the top-10 by L=5–6, crossing into the top-5 at L=9 and ending at rank 4 by the final layer (prob ~12%) — a clean `rose_and_stayed` emergence. Search-time, this is `explored_and_confirmed`: after an early first-glance dip to +0.06 before any visits accrued, Q settled into the mid-0.50s and stabilized around +0.60 by ~11,600 visits, reaching +0.62 at the end as PUCT poured visits in — visit share never wavered. The early trough is worth a word: around the very first samples, search was briefly weighing h6 (the highest-prior move at 23.6%), whose own first-glance Q dropped from +0.39 to +0.30 (Δ −0.09) before PUCT redirected back to Kh8; Leela's settled read of the h6 line runs h6 Bh4 h5 Rg1 Kh7 Rab1 Rf7 Bg3 …, which it scores far lower than Kh8. The remaining candidates — c5, Bf6, Rce8 and the rest — were examined early and set aside without sustained attention, none of them mounting a competitive visit count.
> 
> Stockfish concurs: Kh8 is its number-one move at depth 15 (−1.17, also "better" for Black), with the line Kh8 Ra2 c5 f3 Rc6. Under a focused search with all budget concentrated below Kh8, Leela's intended continuation runs deep — the first eight plies are Kh8 c3 Nxd3 Rg1 c5 Rxg2 Nxf2 Re1, then the line heads into a long technical phase with Black's c-pawn and active knight pressing. Within the focused subtree Q opened at +0.17, climbed without a meaningful trough, and peaked at +0.62 around 13,000 visits — essentially confirming the normal pass's verdict, just with a longer principal variation than the normal-pass line (which the two engines share through the same opening moves before diverging).

---

## user_08_short_queen_sac (focal Nxe5) — guaranteed-positive, cold delta 0.86

FEN: `r1q2rk1/pb1n1pnp/1p1N2pB/2ppP1b1/8/6PQ/PP3PBP/R2R2K1 b - - 1 21` · focal: `d7e5 (Nxe5)`

`source=llm_retry` · `validation_ok=True` · prompt v7 (retry pass)

> Yes, Nxe5 is Leela's committed pick — 21,537 of 22,515 visits (about 96%) at Q +0.25, putting it in the draw/equal-to-slightly-better bucket. Network-time, Nxe5 was a slow climber: rank 31 at L=0, drifting through the 20s and high teens until L=7, then sharpening from rank 10 at L=8 to entering the top-5 at L=11 (rank 3), peaking at rank 1 by L=14 before settling at rank 2 by the final layer — a clean `rose_and_stayed` emergence concentrated in the back third of the network. Search-time, this is an `explored_and_confirmed` trajectory: Q opened deeply negative at the V-head (+−0.61 with no visits), crossed zero almost immediately once visits accrued, climbed to a peak of +0.34 around 2,873 visits, and settled near +0.25 as the bulk of the budget poured in — the move was confirmed, not refuted. The early dip toward the V-head baseline was shallow and brief; around the 2-3 visit mark search was sampling Qc7, whose own Q slipped from +−0.28 to +−0.36 (a Δ of −0.09) before PUCT swung back to Nxe5 — Leela's settled read of the Qc7 line runs Qc7 Bxg5 Bc6 f4 f6 Bh6 fxe5 Bxd5+, heading into a long technical phase.
> 
> Stockfish agrees on the move, ranking Nxe5 first, though more pessimistically from Black's side at −73 cp with the short line Nxe5 Nxc8 Bxc8 g4 Bxg4. Under a focused search with all budget concentrated below Nxe5, Leela's intended continuation runs deep — the first eight plies are Nxe5 Qxc8 Bxc8 Bxg5 Bg4 Rxd5 Nf3+ Bxf3, heading into a long technical middlegame where Black regains material; within the focused subtree Q opened at +−0.25, never troughed below that, and peaked at +0.34 around 4,655 visits before settling at +0.31, slightly firmer than the normal pass. Both engines open with Nxe5 but diverge at White's reply — Stockfish expects Nxc8 immediately, while Leela's lines play Qxc8 first, then the bishop trade.

---

## walkthrough_rxd4 (focal Rxd4) — bank redirection read, cold delta 0.51

FEN: `1r1r2k1/5ppp/p3pn2/4q3/b1PN4/Q4P2/P2RB1PP/KR6 b - - 0 1` · focal: `d8d4 (Rxd4)`

`source=llm_retry` · `validation_ok=True` · prompt v7 (retry pass)

> Yes, Rxd4 is Leela's committed pick — 21244 of 22478 visits (95%, Q +0.94, squarely in the winning bucket). This is the standout case where the **network's pattern recognition doesn't suggest this move at any layer of computation**: rank 43 at L=0, drifting through the high 20s and 30s across the middle layers, and only climbing to rank 14 at L=14 and rank 9 at L=15 — Rxd4 never enters BT4's top-5 at any depth, so its discovery is a search artifact, not a network-emergence finding. Search-time, Q opened around +0.56 from the value head, dipped to a brief trough of +0.42 at zero visits before any real sampling, then climbed to a peak of +0.97 around visit 138 as PUCT committed and visits accumulated to 21244 — a clean `explored_and_confirmed` profile. Around that early dip the search was momentarily sampling Ra8, whose own Q held essentially flat (+0.42 pre to +0.42 at the trough, a Δ of −0.00) before attention snapped to Rxd4; Leela's settled assessment of the Ra8 line reads Ra8 Qxa4 Rxd4 Rxd4 Qxd4+ Rb2 Qg1+ Qd1, heading into a long technical phase. The remaining candidates — Rbc8, Rxb1+, Qf4 and the rest — were examined early and dismissed without sustained attention.
> 
> Stockfish at depth 15 fully corroborates: Rxd4 is its top move at −4.02, with the line Rxd4 Qc3 Rxb1+ Kxb1 Qb8+. Under a focused search with all budget concentrated below Rxd4, Leela's intended continuation runs deeper — Rxd4 Qc3 Rxb1+ Kxb1, then into a long technical phase — and within that focused subtree Q opened at +0.91, troughed at +0.65 around the first couple of visits, and peaked at +0.97 near visit 148. Both engines agree this rook-takes-knight shot is the move; it's just that the verdict here came entirely from search, not from the network's first impression.

---

## Verdict

- Clause 1 (populated trough_explanation): **MET** (standalone diagnostic; WHY-narration engaged in prose).
- Clause 2 (coherent validated LLM prose under the WHY template): **MET** (3/3 validate; user06 first-attempt).
- Clause 3 (KF read, 2026-06-12): **recorded.** KF's assessment: the prose is "a
  detailed description of the numbers behind Leela's thinking but still not
  useful for chess players — a good foundation to build on"; the end product
  must translate these into meaningful chess terms with coach-style
  why-explanations ("why did I first not consider it, then rethink at layer
  5..."). No grounding/hallucination/coherence issues raised. **Mechanical gate:
  MET. Product bar (chess meaning): NOT met — by substrate design** (ADR-0021's
  measured insight ceiling on the MCTS+SF+rank substrate). KF's assessment is
  the binding constraint driving the content roadmap: 7k board-fact vocabulary
  (threats / king-safety / material), 7l.3 PV-consequence extraction (what the
  lines accomplish, mechanically derivable), 7m coach-voice prose contract, and
  — for the "why did the network rethink at layer N" sentence specifically —
  Phase 4/5 named features at those layers (structurally impossible on the
  current substrate; the core bet per ADR-0025).

## 7d — CLOSED (KF, 2026-06-13)

KF away-run review **closes 7d** (was provisional). Machine-readable verdicts
for the three gate captures (Kh8 / Nxe5 / Rxd4) written to `logs/verdicts.jsonl`
(2026-06-13). Clause-3 verdict, verbatim: *"grounded, coherent, accurate; no
hallucination. Mechanical gate MET. Chess-meaning bar not-yet-met by substrate
design — the Phase-4/5 job."* All three clauses satisfied; chunk closed. The
chess-meaning gap is acknowledged, not a 7d defect — it is the Phase-4/5 mandate
(ADR-0025).
