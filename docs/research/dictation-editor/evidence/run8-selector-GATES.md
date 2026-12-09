# Run 8 pilot: one-pass word selector (written 2026-12-09, before any scoring)

Question: can a small model that labels each word of Standard's draft keep/delete in ONE forward pass (no generation)
resolve spoken corrections, leave look-alike contrasts alone, and run under 100 ms? Everything it keeps is copied verbatim.

Model: Qwen3-0.6B (cached, no download), bidirectional attention over the input, LoRA r16 on all layers + a linear
delete/keep head, MLX. Training data: Round 4's audited format-B rows reduced to the deletion-only ones
(logs/train_data_stats.json: 6,869 of 8,240 usable; 2,321 delete something). Labels per draft word.
Arms: S-draft (input = Standard's draft) and S-heard (input = what was heard + the draft; labels on the draft only).
Decision threshold 0.5 (word deleted when the mean token probability > 0.5), fixed now.

Checkpoint choice (per arm and between arms): Round 3's rule on the 482 practice traps (run6/data/std traps220 + sentinels262):
fewest harms (new critical + damage beyond Standard's), then most corrections, then the earlier checkpoint.

Test set: data/fresh-pairs.jsonl, 150 invented correction/contrast pairs written for this pilot by a Claude agent that read
no training data (label: INVENTED). Rows with a near-duplicate (8-gram overlap) in the training data are dropped and counted.
Each raw sentence goes through Standard @ 286fbf1 (this Mac's config) first; the selector edits that draft.
- Correction resolved: the output's words (lowercased, punctuation stripped) equal those of Standard(expected) or of expected.
- Contrast kept: the selector deletes nothing from the draft.
Reported beside it: Standard alone and Round 4 + guard (R7-B@250, g6) on the same rows.

Pilot pass marks (all three needed before proposing a full round, which would then face run6/GATES.md's six gates):
P1. corrections resolved >= 80% (>= 120 of 150, scaled if rows are dropped)
P2. contrast twins kept >= 97% (at most 4 of 150 touched, scaled)
P3. warm p95 <= 100 ms for drafts of <= 40 words on this Mac, end to end (tokenize, forward, reassemble), fresh process,
    under bench.lock, with peak RSS reported.
Not loosened afterwards. Losses are reported.

## Amendment (2026-12-09, before any selector output was scored)
Training configuration fix, not a pass-mark change. At learning rate 1e-4 (bs 8 and bs 4) the bidirectional selector
collapsed to a constant answer: it could not memorise 32 training rows (0 of 124 deleted words). On the same rows, 3e-5
was unstable and 1e-5 recalled all 124. Both arms now train at lr 1e-5, bs 4, 3,200 steps, checkpoints every 800.
The bs 8 run peaked at 14.0 GB (over the 12 GB limit), hence bs 4 (about 7–8 GB). Already measured for reference before
the selector: on the fresh pairs, Standard fixes 23 of 150 corrections; Round 4 104 (33 look-alikes touched);
Round 4 + guard 92 (16 touched).

## Experiment B (written 2026-12-09, before any span-rule output was computed)
Same checkpoint as Run 8's winner (chosen by the rule above), no retraining. Only the decision rule changes.
- Per draft word w the checkpoint gives a delete logit z_w (mean over the word's tokens). Score(KEEP) = 0; score of deleting
  one contiguous span S = sum of z_w over S (the log-odds gain of that span over KEEP under the word model). The best span is
  the maximum-sum contiguous run (one span only, so two unrelated phrases can never both go).
- Accept the best span only if its score > margin m; otherwise paste Standard's draft unchanged.
- m is chosen on CALIBRATION data only, from the grid 0, 0.5, ..., 15: the smallest m at which at most 1% of calibration rows
  are harmed (floor(0.01 N)). If no m qualifies, B's rule is "always KEEP" and B fails.
- Calibration data (never used for training, checkpoint choice or testing): (a) Round 4's held-out valid rows
  (run6/private/train/B/valid.jsonl, 139, owner-proxy, teacher targets): an accepted edit is harmful if it moves the output
  further (word edit distance) from the target than the draft was; (b) data/calib-pairs.jsonl, about 100 new invented
  correction/contrast pairs written by a separate agent (pairs with an 8-gram overlap with the fresh pairs or training data
  are dropped): an accepted edit on a contrast row is harmful; on a correction row it is harmful unless the output's words
  equal Standard(expected) or expected.
- Reported on the 482 practice traps (dev) for the word-by-word rule and for B at several margins (acceptance-rate curve):
  harms, corrections, gained/lost, share of drafts edited. Then B at the chosen m on the fresh pairs against P1/P2 (same
  thresholds; the fresh pairs were already used once for Run 8's winner, so this is a second look, labelled as such). P3 is
  shared with Run 8's winner (same forward pass; the span search is linear in the number of words).
- Diagnostics: for correction cases B misses, count those impossible with one span (no single deletion from the draft
  yields the reference words) and those the model ranked badly.
- Decision: if B cuts harms on dev while keeping most of the word rule's corrections, the decision rule caused part of the
  problem; run C (span-trained) only if B shows that. Pass marks are not loosened.
