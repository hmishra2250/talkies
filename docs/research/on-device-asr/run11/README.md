# Does Nano improve the text you paste?

[ASR research home](../README.md) · [Frozen protocol](../nano-follow-up.md) · [Aggregate measurements](measurements.json)

**12 December 2026.** Keep Parakeet v3 as the default. Nano merits a dictation-only trial with project vocabulary. The original Run 11 candidate failed exact spelling checks on both platforms. The later Mac experiment resolved the excessive footprint in a standalone dictation process. The remaining question is how much editing a person saves after Talkies applies its own rules.

## What Run 11 established

The frozen candidate, `nano-full-c1`, used Cohere Transcribe 2 Nano at revision `5c711e69`, English verbatim mode, a WordNet and number formatter, and a per-chunk loop check with Parakeet fallback. The Mac used mlx-audio 0.6.10. Linux used Transformers 5.27.0 on CPU in float32 with eight threads. Baselines were shipped v3 on MLX and shipped v3 on int8 ONNX respectively. The audio planner used 25-second pieces with silence-aware cuts. Some public test material carries an exposure flag. Results describe these systems on these clips.

| Frozen test | Mac | Linux |
|---|---|---|
| Technical and dictation word error rate, 373 clips | 8.92% → 6.78% | 11.09% → 6.76% |
| Paired 95% interval for the change, percentage points | −2.95 to −1.42 | −5.32 to −3.46 |
| Ordinary speech, 500 clips | 4.19% → 3.82% | 5.48% → 3.81% |
| New protected-token misses, 60 clips, zero allowed | 7 | 5 |
| False transcriptions on 16 silence clips | 2 → 0 | 0 → 0 |
| Warm pooled p95 for short clips | 259.0 → 132.3 ms | 501.2 → 487.5 ms |
| Newly lost protected items on a separate 60-clip proxy panel | 0 | 2 |
| Formatter losses / restorations on that panel | 1 / 2 | 1 / 2 |
| False fallbacks on synthetic legitimate repetition | 0/40 | 0/40 |
| Injected loops recovered | 18/18 | 18/18 |
| Four AMI meetings, single-stream WER | 33.79% → 32.52% | 41.66% → 32.49% |

The same panel error appeared on both platforms when the formatter inserted a hyphen in “high resolution”. On Linux the scorer also penalized “22-point” for failing a standalone “22” check. Preserve its original score and add a regression test for the next scorer. The panel used script labels, leaving the required listening check unresolved. G6, blind correction time, remains open. Neither platform qualified.

The two Linux timing blocks with Nano p95 of 848 and 1,037 ms belong beside its pooled pass. The 39% relative English gain on Linux depends on a weaker shipped baseline. Run the same Linux decoder and preprocessing with matching float and int8 weights before attributing that gap to compression. Track missing words, empty outputs, latency and peak RSS independently.

## Mac memory and timing replay

This follow-up held c1’s text policy fixed, cleared the MLX cache after each transcription, and loaded v3 on the first loop. Each run used a fresh process. Values below are process physical footprint in GiB, using 1,024 MiB per GiB. The first two rows are from the original run. The third is a new replay of the same 934 public clips.

| System | Lifetime peak | End of run |
|---|---:|---:|
| v3 | 2.61 | 2.03 |
| Original Nano with v3 loaded | 11.42 | 11.36 |
| Nano with cache clearing and on-demand v3 | 1.83 | 1.14 |

All 934 new outputs matched c1 exactly, with zero failed calls and zero natural fallbacks. The two resource changes were tested together. This measures a standalone recognizer process. A meeting with v3 already resident has a different memory profile.

Four new paired blocks alternated order under the benchmark lock. Each used the same 30 public inputs. After dropping the first call and restricting to audio under 15 seconds, 19 observations per block remained. The pooled sample contains **76 observations per system on repeated clips**.

| Mac system | Median | Pooled p95 | Block p95 values in ms |
|---|---:|---:|---|
| v3 | 125.6 ms | 154.4 ms | 225.6, 134.7, 139.2, 137.9 |
| Revised Nano | 66.1 ms | 149.1 ms | 453.5, 64.0, 63.7, 110.4 |

The revised system met the paired +100 ms rule on this sample. Its median advantage was large and its pooled p95 advantage small. System load varied. The first forced fallback took 1.34 seconds end to end, including 1.26 seconds in fallback. Peak footprint with fallback reached 3.42 GiB. All 30 forced results matched the prior forced outputs. Test the first fallback, idle eviction, live speech and meeting transitions inside the app before claiming a paste latency or app memory figure.

## What survives Standard cleanup

This exploratory replay applied Talkies’ Standard filler, backtrack, verbal tic, command and list rules to saved public outputs from each platform. It ran without private vocabulary, active-window context, custom replacements, styling or paste injection. The references are the original speech scripts. A deliberate change by Standard can disagree with a script even when it helps the writer.

| On 373 technical and dictation clips | v3 WER | Nano with c1 rules WER | Nano better / tied / worse by word errors |
|---|---:|---:|---:|
| Mac | 7.86% | 5.90% | 114 / 226 / 33 |
| Linux | 10.07% | 5.89% | 150 / 201 / 22 |

Across the wider Mac pool, Nano recovered 56 protected-token occurrences v3 missed and lost 24 that v3 had. Sixteen of those 24 have the same words separated by spaces instead of hyphens. The other eight require separate inspection. The frozen 60-clip G3 check caught seven losses, all hyphen differences. These counts test token presence. A sentence can retain a word and change which fact it negates.

The c1 formatter improved normalized errors on four Mac technical/dictation clips and worsened none. On ordinary speech it worsened nine clips and improved none. Every one of the nine changes came from the rule converting standalone number words to digits. Style preference and word recognition need separate scores. The formatter left exact technical term hits at 145/300, identical to bare Nano.

## Test the vocabulary source first

The Mac replay below used the same public target list for scoring and the same glossary per condition across all clips. The development glossary had 303 distinct terms. Only six overlapped the 273 distinct evaluated terms. The last two rows deliberately added every test term to measure sensitivity to coverage. They are diagnostic and ineligible as held-out accuracy results.

| Glossary after Standard | v3 exact hits / 300 | Nano exact hits / 300 | Ordinary clips changed by Nano’s glossary / 500 |
|---|---:|---:|---:|
| None | 116 | 145 | 0 |
| Development terms only | 119 | 147 | 1 |
| Development plus all test terms | 198 | 231 | 4 |
| Same answer-informed list with fuzzy name matching disabled | 193 | 221 | 0 |

All four changed ordinary clips in the third row gained word errors. A project glossary built **before the speaker dictates** is the experiment that can tell us how much of this opportunity is real. Test a project with its own vocabulary and with an unrelated project's terms. Count false insertions and measure the fraction of intended terms covered by the context before reporting recognition gains.

## Next evaluation and release decision

1. **Freeze the inputs.** Build each glossary from project files or an explicit dictionary available before recording. Exclude test transcripts. Keep new projects, days, speakers and similar sentence families together when splitting. Independently listen to ambiguous number, hyphen, name and negation cases. Track required spellings and acceptable variants separately alongside the original strict score.
2. **Compare equivalent systems.** Run v3 and Nano with the same Standard settings, each with and without the frozen glossary. Test direct spelling matches before enabling fuzzy matches. Keep the guarded fallback. Evaluate live short and long dictation, first use, idle restart, and meeting transitions. Preserve each processing stage for diagnosis.
3. **Measure the interaction.** Record key release to first visible text, final field contents, edits before acceptance and time to accept. Separately run the [120-clip blind comparison](../nano-follow-up.md) with one anonymous version per clip. Require at least 10% less correction time with a positive lower confidence bound and all existing safeguards. A useful demo contrasts “Schedule a five-minute review” with “The review took five minutes”, then repeats the task with an unfamiliar project identifier.
4. **Train on residual mistakes.** If the same terms are still misheard with the right context, compare frozen Nano against a small decoder LoRA using identical context, formatting and fallback. Deduplicate recordings by source and audio, split by recording day first, use checked verbatim labels, and hold out terms and sessions. Include ordinary speech and near-sounding negatives. Report the proposed 15 percentage-point exact-term target alongside regressions and correction time. A synthetic optimizer step established feasibility only.
5. **Publish in stages.** The frozen benchmark and exploratory replays can be reported separately. Include source and model revisions, pinned scorer and environment, input manifests with exposure labels, per-block timings, denominators and paired uncertainty. Keep pooled G5 and its block results together. Require successful, complete, unique IDs before scoring. The original repetition check could accept failed rows and the pooled speed check could accept missing blocks. A stricter independent check verified complete results here. Release claims still need the listening panel, the blind trial and integration measurements.

The [aggregate tables](measurements.json) preserve the figures behind this review. The source benchmark and diagnostic scripts live in the local experiment workspace. The tables alone support inspection of reported results. A public rerun additionally needs portable setup and dataset retrieval instructions, scorer code, and the public split manifests.
