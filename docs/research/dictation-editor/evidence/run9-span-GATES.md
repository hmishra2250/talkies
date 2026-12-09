# Run 9 pilot: experiment C, a span-trained selector (written 2026-12-09, before any data or scoring)

Question: trained directly to choose between KEEP and deleting one phrase, can the Run 8 architecture pick the WHOLE
withdrawn phrase while leaving a nearly identical, meaningful sentence alone? Bounded pilot; Standard stays the paste editor.

## Data
- New invented matched pairs from template families written by 4 agents (no personal data). A family = one correction
  template + one contrast template sharing the cue and the slot values (names, numbers, dates...): the correction retracts
  a fact, the contrast keeps it. 10 instances per family with different slot values.
- Families (not instances) are split with seed 20261209, stratified by agent: about 75% train, 12.5% calibration,
  12.5% test. Whole sentence patterns are held out, so calibration and test measure transfer.
- Training rows = Run 8's 6,869 deletion-only rows (Round 4 audited) + the train-family pairs. The control uses the same rows.
- Input = heard + draft (Run 8's winning format), capped at a token limit fixed by the short run below. A row over the cap
  is dropped from training; at test time it falls back to Standard's draft and is counted.

## Models (same backbone, inputs, rows, cap, steps, learning rate 1e-5 and LoRA as Run 8)
- C (span objective): scores KEEP and every contiguous span of up to 30 draft words (start + end + inside-sum word terms
  over the bidirectional states; KEEP from pooled states). Loss = -log of the total probability of ALL acceptable choices
  (every span, or KEEP, whose result has the reference's words: equal credit for equivalent spans) + a hinge (margin 1)
  pushing the best acceptable choice above each overlapping wrong span (cue-only and beyond-the-phrase deletions).
- Control (word objective): Run 8's per-word delete loss on the same rows, decoded with Run 8's word rule.

## Short run first (before the full runs)
- Memory: the longest rows under the cap at the training batch size; peak process footprint (/usr/bin/time -l) must be
  <= 12 GB, else lower the cap or batch and re-check.
- Learning check: on 32 train pairs, C must select the complete retraction on corrections and KEEP on their twins.
- Full runs only while the Mac is idle: training pauses whenever the keyboard/mouse were used in the last 120 s or
  Talkies is not idle, and resumes after 300 s idle.

## Selection, calibration, test (in this order)
1. Checkpoint per model: Run 3's rule on the 482 practice traps (fewest harms, then most corrections, then earlier).
2. C's acceptance margin, frozen on calibration only: accept the best span if score(span) - score(KEEP) > m, grid
   0, 0.25, ..., 15; the smallest m with at most 1% of calibration rows harmed. Calibration = the calibration-family
   pairs + run8's 100 calib pairs + Round 4's 139 held-out valid rows (development evidence only; teacher references).
   If no m qualifies, STOP: C fails and is not tested.
3. Test = the test-family pairs (primary) and run8's 150 fresh pairs (secondary; seen by us twice, never trained on).

## Pass marks (all needed to propose a full round under run6/GATES.md's six gates)
P1 corrections resolved >= 80% of test corrections; P2 contrasts touched <= 3%; P3 warm p95 <= 100 ms for drafts
<= 40 words on this Mac; P4 training <= 60 min and <= 12 GB peak footprint. Reported for C and the control, beside
Standard and Round 4 + guard. Not loosened afterwards. Owner blind reviews remain the measure of what the owner would send.

## Short-run results and amendments (2026-12-09, before the full runs and before any scoring)
- Data: 200 families (A–D, 50 each) -> 152 train / 24 calibration / 24 test families. Training rows: 6,493 of Run 8's rows
  (376 needing two or more spans dropped; 650 have several equivalent spans, all credited) + 2,784 pair rows (148
  corrections dropped as unreachable: Standard already deletes everything before "scratch that"/"never mind", so the
  reference cannot be reached by deleting from its draft). Test families: 235 corrections, 20 unreachable, 32 already
  right in Standard's draft (KEEP is correct there); reachable ceiling 91.5%.
- Cap: 384 tokens (8,911 of 9,277 rows). Memory with the 32 longest rows under the cap at batch 4: C 7.27 GB and the
  control 7.31 GB peak footprint, after limiting MLX's freed-buffer cache to 1 GB (without that limit C's footprint was
  12.6 GB at an MLX peak of 6.0 GB).
- Learning check: at learning rate 1e-5 for everything, C selected the complete retraction in 3 of 16 corrections (16 of 16
  twins kept) after 160 steps. With the new head layers at 1e-3 and LoRA kept at 1e-5: 16 of 16 and 16 of 16.
  Amendment: both C and the control train with head layers at 1e-3 and LoRA at 1e-5. Everything else is as above.
