# Run 8: one-pass word selector, and experiment B (span or keep) — 2026-12-09

**Verdict: the selector fails two of its three pilot pass marks. Standard stays. Speed is solved; choosing the right words is not.**

| Fresh pairs (150 corrections, 150 look-alikes; INVENTED) | Corrections fixed | Look-alikes touched |
|---|---|---|
| Pass mark | ≥ 120 | ≤ 4 |
| Standard alone | 23 | 0 |
| Round 4 | 104 | 33 |
| Round 4 + guard | 92 | 16 |
| Selector (heard + draft, step 800) | 32 | 23 |

- **P3 passes:** warm p95 19 ms (p50 18 ms) on drafts ≤ 40 words, 1.5 GB RSS; Round 4 is 260 ms. One forward pass does fix latency.
- **Training cost:** the draft arm took 21 min at a 13.0 GB peak footprint; the heard arm took 43 min at 17.2 GB. Both are over the 12 GB training gate.
- **A config bug was found and fixed before scoring:** at learning rate 1e-4 the model collapsed to a constant answer. It now trains at 1e-5, recorded in GATES.md.
- **Practice traps (dev):** the best checkpoint makes 32 harms and catches 73 corrections. Round 3's winner makes 8 harms and Round 4 + guard makes 2.

**Experiment B** (same checkpoint; keep the draft or delete the single best-scoring span, if its score beats a margin):
- On dev, a margin cuts harms from 32 to 11 (margin 2) or 7 (margin 7), while corrections fall from 73 to 68 or 64. Standard alone gets 46.
- On calibration (139 held-out owner rows + 100 new invented hard pairs), no margin up to 15 keeps harms to the 3 allowed: at margin 15, 9 rows are still harmed and none helped. The model's most confident edits are mostly wrong, so B's pre-registered rule is "always keep": **B fails**. B was therefore not tested on the fresh pairs.
- Where the harm sits: on the owner rows the selector is fairly safe (2 harmed, 9 helped, no margin). On the hard correction pairs it fails (56 harmed, 7 helped).
- Missed corrections on the fresh pairs (descriptive, no margin): 105 were possible with one deletion but ranked badly, and 12 were impossible with one span.
- On the fresh corrections: 33 right, 54 left alone, 31 had only part of the retracted phrase removed (often just the cue), and 32 lost words outside it.

**What this says:** the remaining problem is mostly what the model learned from the labels, not which edits are possible or how it chooses between them. The audited training rows hold few genuine retractions; most deletions are fillers, so it learned to strip cue words, not withdrawn facts. A decision rule helps on the traps but cannot rescue rankings that are wrong on hard pairs.
