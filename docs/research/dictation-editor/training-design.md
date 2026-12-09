# From the papers to a training decision

[Research home](README.md) · [Experiment history](experiments.md) · [Figures](figures/README.md)

## The decision after experiment C

Keep Standard as the paste editor. The span-trained model met the local speed and training-cost targets, but its selected checkpoint returned the draft on every held-out family example. A word-level control trained on the same examples fixed substantially more corrections and damaged too many contrasts. The follow-up training recipe fixed more corrections than the earlier word selector on the shared 150 pairs. Data, optimization and training exposure changed together, so their individual contributions are unresolved. Generalization of the edit decision remains the limiting result. [Run 9 report](evidence/run9-span-report.md)

## Why these experiments were proposed

| Research finding | Talkies hypothesis at the time | What Talkies learned |
|---|---|---|
| Spoken-repair work labels the withdrawn phrase, cue and intended repair. Reference transcripts can lose the cue. [Papers 01–08](papers/01-spoken-repairs.md) | Supply both the heard transcript and Standard’s draft. Teach “Tuesday, sorry, Wednesday” alongside examples where both days belong. | Seeing both texts helped on development. Run 9 also found cases where Standard had already discarded necessary words. A deletion applied to that draft cannot recover them. |
| Constrained output can reduce over-editing under domain shift. [Papers 09–16](papers/02-asr-post-editing.md) | Reuse the word-selector checkpoint and restrict it to KEEP or one deletion. | Experiment B reduced development harms from 32 to 11 at one margin while retaining 68 of 73 corrections. At the strictest calibration margin it harmed nine and helped none. Restricting the output alone was insufficient. |
| Edit-level supervision and hard preservation examples improve precision in some editing tasks. [Papers 17–24](papers/03-minimal-edits.md) | Train a model to score entire spans. Credit all acceptable alignments and use plausible harmful spans as competing choices. | C’s chosen checkpoint made zero edits. A later checkpoint gained 21 corrections and lost none on development but retained only three useful edits at its calibrated margin. Its held-out accuracy was never measured. |
| Compact parallel scoring can be fast; published throughput depends on hardware and input length. [Papers 33–40](papers/05-efficiency-and-abstention.md) | Compare local batch-one latency with the full-text model and measure process memory during training. | Word selection reached 19 ms warm p95 and span selection 26 ms. A token cap and a limit on the MLX buffer cache brought C and its control within the training memory budget. |

The early label audit found that 1,952 of the 2,321 Run 8 deletion examples had a single-span equivalent under word normalization. In 654 of those, two or more spans yielded the same target words. These are counts from an exploratory equivalence check. Run 9’s actual builder reported 650 ambiguous rows and dropped 376 rows needing multiple spans under its own acceptance rules. Use the run-specific counts when reproducing C. [Run 9 rules and build counts](evidence/run9-span-GATES.md)

## What C tested

C consumed the heard text and the draft. It scored KEEP and spans of up to 30 draft words. The loss credited the combined probability of acceptable choices and penalized overlapping wrong spans. The word-level control used the same added examples, input cap, backbone and budget. Both used separate learning rates for the new head and the adapted backbone. The experiment split invented examples by template family so names and numbers substituted into the same pattern could not cross the split. [Run 9 protocol](evidence/run9-span-GATES.md)

The matched control makes the objective comparison informative **within Run 9**. On 235 held-out corrections the control resolved 139 and touched 14 contrasts. The chosen span model resolved 32 and touched zero, exactly matching Standard. Comparing the control with the older Run 8 model also changes the head learning rate, input handling and data composition. The gain on the older benchmark is consistent with better examples helping, but its size cannot be attributed solely to the new examples. [Held-out comparison](figures/README.md) · [Experiment results](experiments.md)

## Open questions a successor can test

1. **Is a useful checkpoint eligible for selection?** Before another run, specify a minimum gain over Standard on development and a harm ceiling. Among candidates satisfying both, choose using the declared rule. If none qualifies, record a failed run. The zero-edit model can remain the baseline. Keep the existing C verdict and give any revised rule a new holdout.
2. **Does the input contain the intended output?** On new development examples, distinguish a cue missing from the heard transcript, words lost during Standard cleanup, a repair requiring several edits, and a reachable repair scored incorrectly. Compare exact-word reachability with protected punctuation, identifiers and formatting where those carry meaning. This separates an upstream transcription problem from a limitation of deletion-only editing.
3. **Do the labels reflect what the person would send?** On a separate blind owner sample, compare both versions against a human-written reference. Use disagreements for subsequent training only after retiring that sample from evaluation. Report both corrections gained and previously correct cases lost. Preserve a representative sample as well as a deliberately hard one.
4. **Do acoustic features help with the remaining ambiguity?** Where local word timings or confidence are available, compare identical models with and without those features on the same recordings. ASR confidence estimates whether a word was heard accurately. A speaker can pronounce a word clearly and then withdraw it. [Acoustic literature](papers/04-acoustic-evidence.md)
5. **Does it still run well during dictation?** Record warm p50 and p95 for short inputs, including cases actually edited, cold start, process memory, and behavior when the live recognizer needs the GPU. Protect the live dictation path when scheduling comparisons. The 19 and 26 ms results measure the editor in their stated benchmark conditions.

These are prospective designs. Confidence is high in the recorded local speed results and the finding that the selected C did not improve the held-out text. Confidence is lower about which intervention will improve faithful edits on real dictation. A new release candidate still faces all six original criteria. [Release criteria](evidence/run6-GATES.md)
