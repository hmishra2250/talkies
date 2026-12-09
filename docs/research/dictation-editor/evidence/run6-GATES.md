# GATES — Run 6 (Round 3): what the editor sees, what it predicts, how the winner is chosen

Written 2026-12-08, before any Run 6 training run, prediction or score. Thresholds are Run 4/5's, unchanged. Nothing is
loosened afterwards; later changes go under "Amendments" with a reason, and results are reported against these gates.

## Why (from the owner's pasted review of Round 2)
Round 2 trained 1,000 updates (4,000 of 7,954 rows), saved only the final adapter, and its loss was dominated by copying
(99.1% of target words copyable). Standard sometimes removes the cue the editor needs ("us-east-1, I mean ap-south-1" reached
the model as "us-east-1 ap-south-1"). Round 3 tests the input, the output format and checkpoint/learning-rate choice.

## Fixed parts
- Base model Qwen3-0.6B, LoRA rank 16, scale 20, top 16 layers, batch 4, cosine schedule with 50 warm-up steps, mask prompt,
  max length 2,048 tokens (longest rendered row: A 1,209, B 1,805, C 1,494), greedy decoding.
- Standard = talkies main @ 286fbf1 (with the three trap fixes), this Mac's config for training drafts and the review set; the
  Run 4 call (case dictionary, no personal replacements) on invented sets.
- One frozen row list (`run6/private/rows.jsonl`, harness/build6.py): Round 2's 7,954 rows and targets (Standard's tic step on
  targets, as Round 2). Format C uses the 7,742 rows whose target is reachable by anchored edits (212 not; counted).

## Formats
- **A (control)**: input = Standard's draft; output = final text. Round 2 reproduced on the frozen split.
- **B (restore the evidence)**: input = what the recognizer heard + Standard's draft; output = final text. Same rows/targets as A.
- **C (small edits)**: input as B; output = `KEEP` or anchored phrase replacements against the draft (harness/common6.py).
  Talkies applies valid edits and keeps the rest verbatim; malformed, ambiguous or overlapping edits fall back to the draft.

## Phases (each training run is one gate-1 measurement)
1. A, B, C at lr 3e-5, 1,000 updates, checkpoints every 250 (4 per run).
2. On the phase-1 winning format: peak lr 1e-5, 3e-5, 1e-4, 2,000 updates (about one pass), checkpoints every 250.
3. The phase-2 winning setting and format A at the same setting, two more seeds each (20261209, 20261210). Reported as spread;
   the candidate stays the phase-2 winner at seed 20261208.

## Selection (dev only)
Dev = Round 2 traps (220) + Run 4 sentinels (262), 482 invented rows, Standard @ 286fbf1 first. Both were inspected earlier,
so they are used only for choosing. Rule, applied to every checkpoint: (1) fewest harms = new critical changes vs Standard +
max(0, correct-unchanged damaged − Standard's); (2) then most corrections resolved; (3) then lower word-edit proxy; (4) then
the earlier checkpoint. Phase 1 picks the format by its best checkpoint; phase 2 picks lr and checkpoint the same way.

## Final test (scored once, after selection is frozen)
- **final300**: 300 invented rows written by a separate agent that saw no training data, no earlier traps and no Talkies code,
  including 25 correction/contrast minimal pairs and 40 meaningful look-alikes. Not opened by the lead before final scoring.
- **owner-gold**: the owner's blind reviews (run5-personal/private/reviews.jsonl), as Run 5.

## Feasibility gates (the selected candidate is feasible only if it meets all six)
Run 1's `score.case_metrics` and paired bootstrap (10,000 resamples, seed 20261208), as Runs 4–5.
1. **Training cost**: its training run ≤ 60 min wall and ≤ 12 GB peak (train.sh under bench.lock).
2. **Owner-gold**: word-edit proxy beats Standard, upper bound of the paired 95% CI < 0, with ≥ 60 reviewed dictations; else not met.
3. **Corrections**: corrections resolved on final300 ≥ SpeakoFlow's (SpeakoFlow on Standard's draft, as Run 5).
4. **Critical changes**: zero final300 rows with a critical change Standard does not have.
5. **Damage**: final300 correct-unchanged rows changed in words ≤ Standard's count.
6. **Latency**: warm p95 ≤ 100 ms for inputs ≤ 40 words (non-empty final300 rows), fresh process, under bench.lock, through the
   intended editor path (B/C: the longer prompt; C: including parsing and applying edits), plain greedy.

## Reported, not gated
Every checkpoint's dev scores; C's fallback rate; routed share (how often the editor changes the draft); whole-sentence
corrections; seeds' spread; Round 2 model and SpeakoFlow on final300; over-deletion (words removed from correct text).

## Amendments

- 2026-12-09, before phase 2 finished and before final300 was opened: final300 will be opened once, after both this run's selection
  and Round 4's (run7/PLAN.md, better supervision at the phase-2 settings) are frozen, and both candidates are scored together.
  Thresholds, selection rule and phases unchanged. Phase-1/2 dev tables also report corrections gained/lost vs Standard,
  runaway (truncated) answers and short-input p95, as the owner's review asked; not used for selection.
- 2026-12-09: phase 3's control "format A at the same setting" has no seed-20261208 run at the 2,000-step setting, so A is trained
  with all three seeds (one more run than written).
- 2026-12-09 ~01:30, before final300 was opened: **guarded candidates.** harness/guard6.py variant g4 (sha256 prefix 6d195e91055206b4), a rule-based
  check that returns Standard's draft when the editor's answer drops or invents a name, number, identifier or negation without a
  correction cue, deletes words without a correction, is much shorter with no cue, or ran into its length limit. Chosen on dev only
  (g1-g4 compared on the 482 practice traps; with g4, B@750/B@1000/A@500 had 0 harms on dev). The phase-2 winner and Round 4's
  winner, each with g4, are scored on final300 and owner-gold as two more candidates against the same six gates (gate 6 timed on
  the unguarded editor; the guard adds well under 1 ms). Thresholds unchanged.
- 2026-12-09 ~02:00, before final300 was opened: the guarded candidates use **g6** instead of g4 (guard6.py sha256 prefix 06ccdcf41e811836).
  Reason: on the 416-dictation pilot (owner's real dictations, Claude-judged, not final data) g4 blocked 105 of the model's 123
  judged wins because it read a change of capitalisation as a dropped or invented name. g6 = g4's rules with names and identifiers
  compared as words regardless of case. Dev: 0 harms for B@500/B@750/A@500 (as g4). Pilot: keeps 54 wins, 9 meaning changes
  (unguarded 123/32; g4 18/6). Only g6 goes to final; thresholds unchanged.
