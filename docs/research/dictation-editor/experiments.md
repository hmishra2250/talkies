# Experiment history and evidence

[Back to the research reading guide](README.md)

This chapter preserves the experimental context needed to interpret the research recommendations. It was cross-checked on **2026-12-09**, using aggregate reports, gate documents, aggregate score files and relevant scoring code in the sibling `talkies-experiments` workspace. No private dictations, training rows, prediction rows or sealed test sentences were opened for this archive.

**Current decision — Standard stays as the paste editor.** The generative editors failed the release gates. The one-pass selectors solved measured inference latency, but failed useful and safe correction selection. Experiment C has already finished and failed. It is no longer a proposed next experiment. There are still no owner-reviewed references in the dashboard aggregate at this snapshot.

The results establish failures of these particular recipes and evaluations. They do not establish that fine-tuning cannot solve dictation cleanup, or identify a single parameter change that will solve it.

## Names and reading order

The cleanup round numbers differ from their directories. Earlier directories named `run1-cleanup`, `run2-asr` and `run3-meetings` are separate work and must not be mistaken for cleanup Rounds 1–3.

| User-facing experiment | Artifact directory | Main change |
| --- | --- | --- |
| Round 1 | `run4-editor` | Personal LoRA editors against public-only and existing-model controls |
| Round 2 | `run5-personal` | More personal and invented training examples, Standard draft as input |
| Round 3 | `run6` | Heard text plus draft, checkpoint selection, learning-rate sweep and repeat seeds |
| Round 4 | `run7`, with shared final results in `run6` | Audited personal targets and additional invented examples, plus a guard |
| Run 8 selector | `run8-selector` | One-pass word deletion instead of generated text |
| Experiment B | `run8-selector` | Decode the same word model as one contiguous deletion or KEEP |
| Experiment C | `run9-span` | Train explicitly over KEEP and deletion spans, with a matched word-objective control |

```mermaid
flowchart TD
  R1[Round 1 · teacher targets and public controls] --> R2[Round 2 · more personal and invented data]
  R2 --> R3[Round 3 · heard plus draft and checkpoint sweep]
  R3 --> R4[Round 4 · audited targets and guard]
  R4 --> FINAL[Shared frozen 300-sentence final test]
  FINAL --> S8[Run 8 · one-pass word selector]
  S8 --> B[B · contiguous-span decoding]
  B --> C[C · span objective and family-held-out pairs]
  C --> NEXT[Future design · useful abstention and new independent evidence]
```

The arrows explain design motivation. They do not mean that the same examples, metrics or release criteria were used throughout.

## What the measurements mean

Talkies first applies **Standard**, its deterministic cleanup. The optional model edits the resulting draft. From Round 3 onward, the strongest input format also provides what was originally heard, so the model can recover context that Standard removed. A deletion-only editor still cannot restore words absent from its draft.

- **Corrections resolved** is the experiment's correction-specific scoring rule. It is not always whole-sentence correctness. For example, Round 1 Standard resolved 25 of 56 correction cues but produced the entirely correct sentence on only 19 of those 56 rows.
- **New critical mistakes** counts rows with a checked critical change that Standard did not make. The checker covers names, numbers, identifiers, negation and forbidden additions. Zero new mistakes is relative to Standard. It does not mean Standard makes no absolute critical mistakes or that automated checks prove semantic fidelity.
- **Correct text damaged** counts word changes on examples intended to stay unchanged. It is a preservation test on that subset, rather than a count of every possible harmful edit.
- **Practice harms** in later checkpoint selection is `new_critical + max(0, damaged - Standard_damaged)`. This is an ordering index. A row can contribute through more than one category, so the number need not count distinct harmful sentences.
- **Calibration harmed** in B/C is different. For invented corrections, a changed output that fails the allowed exact word references counts as harm, including incomplete corrections. For invented contrasts, any word change is harm. For held-out personal examples with teacher references, harm means increased word edit distance. These categories must not be merged with practice harms or owner judgments.
- **Word error / word-edit proxy** measures differences from a reference. A teacher's preferred wording can penalize an acceptable sentence. It is not a direct measure of what the owner wants to send.
- **p95 latency** is the time within which 95% of the measured short inputs finish. The <=100 ms gates concern the local warm editor path for nonempty drafts of at most 40 words, rather than the entire speech-to-paste system.

## Release gates and data boundaries

Rounds 1–4 required all six gate categories, specified before their respective scoring. The review minimum below is the Round 2 onward definition. Round 1 required a confidence-interval improvement on existing owner edits, without the later 60-review minimum, and had zero eligible owner edits.

| Gate | Requirement |
| --- | --- |
| Training | At most 60 minutes and 12 GB peak memory |
| Owner preference | At least 60 non-skipped owner reviews, with the upper bound of the paired 95% bootstrap interval for candidate-minus-Standard word edits below zero |
| Correction usefulness | Resolve at least as many test corrections as SpeakoFlow |
| Critical preservation | Zero new checked critical mistakes relative to Standard |
| Already-correct preservation | Damage no more already-correct test sentences than Standard |
| Latency | Warm short-input p95 at most 100 ms under the specified measured path |

The later small pilots used their own advancement gates. They were not automatically cleared for release by passing a pilot. Run 8 required at least 80% of test corrections, at most 3% of contrasts touched, and the latency bound. C additionally required the training time and process-memory bounds. The original six release gates would still apply to a proposed full round.

**Development is not an independent test.** The 482 known practice traps combine the earlier 262 traps and Round 2's 220. They have been inspected repeatedly and used to choose checkpoints and formats. Round 3/4's 300-sentence final was evaluated after selection was frozen. Once those results were inspected, that set ceased to be fresh for future design decisions. Run 8's 150 matched pairs also became a reused secondary test in C. C's primary test held out complete template families, though it remains invented language rather than owner-gold.

### Chronology of the important rule changes

1. Round 1 froze Standard at `81fea08`. Its untrained Qwen control and whole-sentence correction report were added after scoring began as descriptive checks, with gates unchanged. Round 2 froze Standard at `b6db854`. Fixes to three Standard trap failures were incorporated in snapshot `286fbf1` for Round 3. Baseline counts from different snapshots cannot be treated as the same experiment.
2. Round 3 compared draft-only generation, heard-plus-draft generation, and generated small edits. It then swept three learning rates and repeated seeds. Checkpoints were selected by fewest practice harms, then most corrections, then word-edit proxy, then earlier checkpoint.
3. Before the shared final was opened, the rules were amended to co-score frozen Round 3/4 candidates, complete the draft-only repeat controls, and include guarded candidates. The final guard was `g6`, after a teacher-judged personal pilot showed an earlier guard rejected useful capitalization changes. That pilot was not owner-gold.
4. Run 8's initial learning rate produced nearly constant word decisions and failed a small training memorization check. A lower rate was recorded before scoring. Its full-run process footprint later exceeded the training memory limit.
5. Before C's full training or scoring, a short learning check justified separate rates for newly initialized heads and LoRA weights. Memory checks also justified a 384-token cap and a 1 GB MLX freed-buffer cache limit. Both C and the word control received these changes.

Recorded amendments help reconstruct what happened. They do not make later analyses independent of previously inspected examples.

## Round 1 — teacher style and preservation

Round 1 tested Qwen3-0.6B personal editors and a further-trained SpeakoFlow editor. The synthetic set had 56 correction examples and 171 already-correct examples among 262 traps.

| Arm | Corrections / 56 | New critical | Correct text damaged | Short p95 | Training |
| --- | ---: | ---: | ---: | ---: | --- |
| Standard | 25 | 0, relative baseline | 3 | — | — |
| SpeakoFlow reference | 56 | 7 | 10 | — | — |
| C-public | 54 | 7 | 8 | 330 ms | 14 min, 7.8 GB |
| A-wispr | 56 | 9 | 15 | 303 ms | 15 min, 7.9 GB |
| A-claude | 55 | 3 | 3 | 245 ms | 15 min, 7.9 GB |
| B-claude | 55 | 4 | 5 | 350 ms | 33 min, 15 GB |

No candidate met all gates. A-claude preserved already-correct text better than A-wispr, supporting conservative target construction. B-claude failed the memory bound. A missing owner reference prevented the preference gate from being evaluated. The November set had no actual owner edits, and only 11 such edits existed earlier in the available history.

Scores against Wispr's polished text were useful as a teacher-style proxy only. On that proxy, Standard had 12.2% word errors, A-wispr 10.4% and A-claude 12.3%. This is insufficient evidence that Wispr targets match the owner's intended output better. The B-claude run also required a reduced training configuration after prompt length consumed the target space and produced invalid validation loss. Model-family comparisons therefore had practical confounds.

Sources are `run4-editor/GATES.md`, `run4-editor/report.md`, `run4-editor/run.json` and `run4-editor/scores.csv`.

## Round 2 — more examples did not clear the gates

The candidate used 7,954 examples, comprising 4,202 public, 2,275 Wispr with Claude targets, 592 identity, 312 Talkies and 573 invented examples. With 1,000 updates and batch size four, the budget visited about 4,000 rows, roughly half an epoch. It used Standard's draft as model input and initially evaluated the final adapter rather than a checkpoint sweep.

| Arm on 220 new traps | Corrections / 40 | New critical | Correct text damaged / 132 |
| --- | ---: | ---: | ---: |
| Standard | 21 | 0, relative baseline | 3 |
| SpeakoFlow | 36 | 3 | 6 |
| Round 1 A-claude | 35 | 3 | 4 |
| Round 2 R5-claude | 34 | 5 | 5 |

R5-claude trained in 13.8 minutes at 7.59 GB but its short p95 was 234.8 ms. It passed only the training gate. There were still zero owner-gold rows. These results show that this data mixture and budget did not improve the candidate. They do not isolate whether additional data itself was harmful, because data composition and effective coverage also matter.

Three Standard failures discovered here were fixed before the next baseline snapshot. Sources are `run5-personal/GATES.md`, `run5-personal/run.json` and `run5-personal/scores.csv`.

## Rounds 3 and 4 — stronger inputs, checkpoint sensitivity, guarded final

Round 3 systematically compared input/output formats. Heard-plus-draft won the development selection. The phase-one B checkpoint at step 500 had 12 practice harms, 8 new critical mistakes, 7 damaged correct sentences and 82 of 96 corrections resolved. Checkpoint sensitivity was substantial, so later comparisons used saved snapshots rather than assuming the last step was best.

The following sweep used learning rates `1e-5`, `3e-5` and `1e-4` for 2,000 steps, with three-seed repeat comparisons. The selected Round 3 candidate was `R6-B-lr3e-5-2k@500`. Round 4 used 1,368 audited personal nonidentity targets with supported-span labeling, dropped uncertain labels and added 300 invented training pairs. Its selected candidate was `R7-B@250`.

### Shared final — 300 previously sealed sentences

| Arm | Corrections / 75 | New critical | Correct text damaged | Release gates met |
| --- | ---: | ---: | ---: | ---: |
| Standard | 26 | — | 4 | Baseline |
| SpeakoFlow reference | 67 | 9 | 11 | Reference |
| Round 3 | 53 | 7 | 7 | 1 / 6 |
| Round 4 | 58 | 10 | 6 | 1 / 6 |
| Round 3 + g6 guard | 46 | 5 | 5 | 1 / 6 |
| Round 4 + g6 guard | 52 | 5 | 4 | 2 / 6 |

Round 3 trained in 48 minutes at 10.41 GB and measured 271.4 ms p95. Round 4 trained in 43.5 minutes at about 10.4 GB and measured 259.9 ms p95. The guard's reported small overhead reused the corresponding editor timing, rather than establishing a separate complete guarded latency distribution. These candidates failed the bound by a wide margin either way.

Round 4 plus guard passed training and already-correct preservation. It still failed critical preservation, usefulness, latency and the unevaluable owner gate. The final aggregate reports Standard itself had 24 absolute critical flags, which is why a dash for its *new* critical mistakes must not be read as absolute safety.

The guard reduced checked critical mistakes, but also rejected useful corrections. Audited targets increased correction coverage without establishing critical safety. Neither observation supports relaxing the frozen gates. The authoritative shared results are the separate `R3g` and `R4g` candidates in `run6/final_results.json`. Embedded `with_guard` helper fields are not the final g6 candidates.

Sources are `run6/GATES.md`, `run7/PLAN.md` and `run6/final_results.json`.

## Run 8 — word selection solved measured speed, not quality

The selector changed Qwen3-0.6B to bidirectional attention and predicted word deletion in one pass using an all-layer LoRA adapter and a binary head. Deleted-word loss received fourfold weight. Its deletion-only training set had 6,869 usable rows, including 2,321 with deletions. Only about 3.1% of training words were deleted. The imbalance and sparse genuine retractions matter to the diagnosis.

The selected heard-plus-draft model, `S8-heard@800`, had 32 practice harms and 73 of 96 corrections resolved. Round 4 plus guard had 2 practice harms and 77 corrections on that same practice evaluation.

| Arm on 150 correction/contrast pairs | Corrections / 150 | Contrasts touched / 150 |
| --- | ---: | ---: |
| Standard | 23 | 0 |
| Round 4 | 104 | 33 |
| Round 4 + guard | 92 | 16 |
| Run 8 word selector | 32 | 23 |
| Required | At least 120 | At most 4 |

The selector's warm p95 was 19.1 ms, median 17.6 ms, with about 1.49 GB resident memory. Inference met the speed bound on the measured workload. Training did not meet the process-memory bound. Draft-only training took 20.9 minutes at 12.97 GB, and heard-plus-draft took 43.2 minutes at 17.21 GB. MLX's allocator peak is not interchangeable with full process footprint.

### Experiment B — decoding the same checkpoint as one phrase

B did not retrain the representation. It summed deletion logits to choose one contiguous deletion, or KEEP, and calibrated an acceptance margin. At development margin 2, practice harms fell to 11 and corrections to 68. This promising development tradeoff did not transfer to calibration.

The calibration set had **339 rows**, comprising 139 held-out personal examples with teacher references plus **100 matched pairs**, or 200 invented sentences. The permitted harm count was three. No margin in the grid qualified. At the strictest margin, 15, it still harmed nine rows and helped none. The prescribed result was always KEEP, with no gated B test.

A separate no-margin diagnostic helped identify failure modes. Of 117 missed corrections, 54 kept the draft, 31 deleted part of the withdrawn phrase and 32 deleted outside it. An oracle found 105 of those 117 were expressible as one deletion. This supports a training/representation diagnosis more than an output-language impossibility diagnosis, within that dataset.

**The reported 32 and 33 are different decoders.** The official Run 8 word rule resolved 32 fresh corrections. The descriptive no-margin contiguous-span B decoder resolved 33. The 117-miss analysis belongs to the latter, so it must not be attached to the 32-result rule.

Sources are `run8-selector/GATES.md`, `run8-selector/report.md`, `run8-selector/logs/run8_results.json` and `run8-selector/logs/spanb.json`.

## Experiment C — complete and failed

C trained over KEEP and every contiguous deletion of up to 30 draft words. All choices producing an acceptable reference received credit through a summed-probability loss, with an additional margin term against overlapping wrong spans. A matched word-objective control used the same examples, input format, cap and learning rates.

Two hundred invented template families were split at family level into 152 training, 24 calibration and 24 test families. Instantiations produced 2,932 training-pair rows, 472 calibration rows and 470 test rows. After removing unreachable examples and old multispan rows, there were 9,277 potential training rows. The 384-token cap retained 8,911.

A short check found a newly initialized head learning too slowly at `1e-5`. The recorded pre-score amendment used head learning rate `1e-3` and LoRA rate `1e-5` for both models. With the cache limit, longest-input memory checks were around 7.3 GB. Full training also remained around 7.3 GB. C used 12.5 active training minutes plus 7.8 paused minutes, and the control 13.4 active plus 5.8 paused. Both fit the 60-minute wall-time bound. Idle-aware pauses prevented training from competing with active Talkies use.

### The frozen selection rule chose abstention

The harm-first rule selected **C at step 600**, with zero edits, zero new critical mistakes and the same 46 of 96 practice corrections as Standard. Later checkpoints did edit. Step 1,800 had one practice harm and 67 corrections, but it was not the selected candidate. The matched word control selected step 2,400, with 68 practice harms and 74 corrections.

C's calibration had 811 rows, comprising 472 new family-held-out rows, 200 earlier Run 8 calibration sentences and 139 teacher-reference personal rows. The selected KEEP-only candidate passed the calibration harm ceiling at margin zero because it made no edits. Passing calibration therefore did not establish usefulness.

| Primary family-held-out test | Corrections / 235 | Contrasts touched / 235 |
| --- | ---: | ---: |
| Standard | 32 | 0 |
| Selected C at step 600 | 32 | 0 |
| Matched word control | 139 | 14 |
| Round 4 + guard | 89 | 15 |
| Required | At least 188 | At most 7 |

On the reused secondary 150-pair set, C again matched Standard at 23 corrections and zero contrasts touched. The word control reached 81 corrections and touched 19 contrasts. C's p95 was 25.7 ms with about 1.49 GB resident memory. It passed speed, training and contrast preservation, but failed correction usefulness. The control failed both quality gates. The archived C timing must not be attributed to the control without its own measurement.

Step 1,800 was examined descriptively after the frozen choice. On calibration, margin zero harmed 50 rows and helped 31. A margin of three reduced this to seven harmed and three helped under the allowed eight harms. Those are calibration observations, not an independent test or a replacement winner. There is no reported final test for that checkpoint in the aggregate results.

### Reachability and counting caveat

Standard's handling of certain delete commands had already removed needed left context. Twenty of the 235 primary corrections were unreachable with a deletion-only edit, while 32 were already correct and needed KEEP. The resulting reachable ceiling was 215 of 235, or 91.5%, still above the 80% threshold.

The generator aggregate calls 52 rows `test_correction_unreachable_one_span`. Its code increments that counter whenever there are no deletion spans, including rows where KEEP is already correct. Thus 52 equals the 20 truly unreachable rows plus 32 already-correct rows. The gates document's split is the meaningful interpretation. This archive does not count all 52 as impossible corrections.

Sources are `run9-span/GATES.md`, `run9-span/report.md`, `run9-span/logs/run9_results.json`, `run9-span/logs/build_stats.json`, `run9-span/logs/gen_stats.json`, `run9-span/harness/gen9.py` and `run9-span/harness/eval9.py`.

## What remains open for future design

1. **Owner preference is unmeasured.** The dashboard aggregate at this snapshot shows zero completed, zero skipped and 194 available reviews. The operational target is 120 and the minimum gold gate is 60. Teacher-reference personal validation, invented contrasts and shadow outputs do not substitute for these reviews.
2. **Safe abstention also needs useful coverage.** The frozen C selection rule correctly avoided observed harm but selected no improvement. A usefulness floor or a prespecified risk/coverage selection rule belongs in a new experiment design. It must not be retroactively used to replace the tested winner.
3. **The edit target depends on the available input.** Deletion from a Standard draft cannot recover information Standard removed. Data construction should measure representability before training and separate raw-heard recovery from draft editing.
4. **The evidence favors investigating the learned retraction decision.** Expressible missed corrections, cue-only deletions and calibration failures show that changing the decoder alone was insufficient. C also demonstrates that a span objective plus these examples and this selection rule was insufficient. These results do not isolate data, objective, optimization or backbone capacity as the sole cause.
5. **Future tests need new independence.** The 482 practice traps, shared 300-sentence final, Run 8 pairs and C test families have now informed design. Preserve their results for regression, then evaluate new decisions on fresh families and owner-gold with frozen rules.
6. **Zero observed harm is not a population guarantee.** Even a zero-failure result on a finite test would require uncertainty and coverage reporting. These pilots did not meet their own usefulness and preservation requirements in the first place.

## Source snapshot and preservation map

All paths below are relative to the sibling workspace, shown as code because that workspace is outside this Git repository. They are source pointers, not portable local links. Report dates are artifact modification dates observed during the 2026-12-09 archive check, not claims about immutable creation time. Re-running a harness can change an aggregate file. For a portable evidence copy and its provenance, follow the [reading guide](README.md).

| Evidence | Source relative to sibling workspace | Observed artifact date |
| --- | --- | --- |
| Round 1 summary and scores | `../talkies-experiments/run4-editor/GATES.md`, `run4-editor/report.md`, `run4-editor/run.json`, `run4-editor/scores.csv` | Report 2026-12-08 |
| Round 2 frozen rules and aggregate | `../talkies-experiments/run5-personal/GATES.md`, `run5-personal/run.json`, `run5-personal/scores.csv` | Rules and scores 2026-12-08 |
| Rounds 3/4 rules, audit plan and shared final | `../talkies-experiments/run6/GATES.md`, `run7/PLAN.md`, `run6/final_results.json` | Rules and final aggregate 2026-12-09 |
| Run 8 and B | `../talkies-experiments/run8-selector/GATES.md`, `run8-selector/report.md`, `run8-selector/logs/run8_results.json`, `run8-selector/logs/spanb.json` | Rules, report and B aggregate 2026-12-09 |
| C rules and final aggregate | `../talkies-experiments/run9-span/GATES.md`, `run9-span/report.md`, `run9-span/logs/run9_results.json` | Final report and aggregate 2026-12-09, approximately 18:58 IST |
| C construction and scoring semantics | `../talkies-experiments/run9-span/logs/build_stats.json`, `run9-span/logs/gen_stats.json`, `run9-span/harness/gen9.py`, `run9-span/harness/eval9.py` | Checked 2026-12-09 |
| Current review count | Dashboard `/api/state`, aggregate `run5.reviews` only | Checked 2026-12-09, approximately 19:15 IST |

The source workspace's Git head was `7815806` when inspected. Many experiment artifacts are generated or untracked, so that commit alone does not reconstruct the evidence. Preserve the source copies, timestamps and checksums alongside this narrative when transporting the archive.
