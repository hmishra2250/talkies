# Run 7 (Round 4) — better supervision, same recipe (plan, written 2026-12-09 before any Run 7 label, training or score)

## Why (owner's pasted review of Round 3 phase 1)
B@500 gained 40 corrections over Standard and lost 4, but 6 of its 8 new critical mistakes were on sentences that were not
self-corrections: the editor has not learnt *which words* it may change. Round 2/3 targets were teacher rewrites of the raw
transcript (then Standard's tic step); some rewrite more than the speaker asked for.

## What changes (only the examples)
1. **Audit of teacher rewrites.** Every personal training row whose teacher target differs in words from Standard's draft
   (1,162 Wispr + 206 Talkies = 1,368, from run6/private/rows.jsonl) is relabelled by Claude Opus agents (private/audit/GUIDE.md):
   KEEP, or exact draft phrase -> replacement, each supported by what was heard (a self-correction cue, a spoken command, a clear
   recognition slip, a leftover filler). Unsupported rewrites become KEEP. New target = draft with the supported edits applied.
   Rows marked unsure are dropped (counted). Reported: share of teacher rewrites judged unsupported.
2. **Matched pairs.** ~300 new invented training rows from a separate agent that sees no training, dev or final data:
   minimal pairs where one member is a self-correction and the other a contrast/negation that must stay ("Tuesday, no, Wednesday"
   vs "Tuesday, not Wednesday"), plus pairs where only some words may change.
3. Everything else as Round 3's phase-2 winner: format, learning rate, number of updates, checkpoints every 250, seed 20261208,
   same public, invented, identity and unchanged rows. One training run (gate-1 measured).

## Selection and tests
- Dev (482 practice traps) and the same selection rule as Round 3 pick Run 7's checkpoint. Compared on dev with Round 3's
  phase-2 winner at the same budget: this is the "did better supervision help" question. Columns: new critical, corrections
  gained/lost vs Standard, damage, runaway answers, short-input p95.
- Reported separately, not used for selection: the same predictions with a guard that returns Standard's draft when generation
  hits its length limit.
- Final: final300 is opened once, after both Round 3's and Round 4's selections are frozen; both candidates and the controls are
  scored then against Round 3's GATES.md thresholds (unchanged), plus owner-gold and the gate-6 timing.
