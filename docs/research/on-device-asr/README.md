# Choosing Talkies’ on-device speech recognizer

**30 December 2026.** The [native Nano integration report](native-nano.md) compares the Talkies worker with MLX, standalone GGUF, Parakeet v3 and Telegram TinyASR. Native Nano is an optional English dictation choice.

**13 December 2026. Keep Parakeet v3 as the default.** The [Mac input-level follow-up](search/OFFSET-RESULTS.md) tests the log offset on 120 unused utterances. The [quiet-dictation search](search/RESULTS.md) covers audio processing, vocabulary, decoder settings and six public Nano fine-tuning runs.

The next step is a [single blind listening study](search/LISTEN.md) of the three systems on the same everyday recordings. Keep gain and the experimental offset off. The 120 public clips were new, though 103 came from chapters represented in previous work.

The [Run 11 review and Mac memory replay](run11/README.md) cover Nano’s accuracy gains, remaining spelling errors, and the next test of project vocabulary.
See the [independent review brief](next/REVIEW.md) and [evidence and implementation index](next/README.md) for the Linux encoder rebuild, vocabulary and critical-content experiments, and personal adaptation checks.

This record covers the recognizer that turns audio into words. The [dictation editor handbook](../dictation-editor/README.md) covers the downstream decision about which words to keep when someone changes their mind.

## Read the result

1. The [original Run 10 report](run10/report.md) compares English, Hinglish and meetings. The [rules](run10/GATES.md), [gate decisions and confidence intervals](run10/gates.json), and [per-meeting and runtime comparisons](run10/extra.json) are snapshots of the original experiment.
2. The [Nano follow-up protocol](nano-follow-up.md) specifies the candidate, controls, what counts as a harmful edit, and when a result can support promotion. Run 11 completed the machine checks. The listening panel and blind correction-time test remain open.
3. The [fine-tuning proposal](run10/FINETUNE_PLAN.md) is a separate track. It needs verbatim transcripts of the user's own speech. A corrected transcript by itself supplies no blind timing comparison.

## Personalizing Nano on a user's speech

On 10 December 2026 the cached Nano checkpoint completed one in-memory adapter update on this 16 GB Mac with PyTorch Metal. The probe used a 1.25-second locally synthesized English phrase, the verbatim transcript loss, float32 eager attention, and a rank-4 adapter on the first decoder layer’s self-attention query projection. With the base frozen, the loss and adapter gradient were finite and the optimizer changed the adapter. A full training run’s peak memory, adapter export to MLX, and accuracy on a user's own speech remain unmeasured. Axolotl also publishes a Nano LoRA recipe with memory measured on GPU hardware. [Transformers training guide](https://huggingface.co/docs/transformers/main/en/model_doc/cohere_asr_v2#training) · [Axolotl Nano recipe](https://docs.axolotl.ai/docs/models/cohere-transcribe-2.html)

Before exporting training examples, assign train, development and test by recording session, reserve the evaluation sessions, keep duplicates together, and put recording groups without dates wholly on one side. A separate collection of day-disjoint audio with checked verbatim transcripts can supply training while review of the evaluation set continues. Text that a dictation app has polished, and cleanup-editor targets, are not verbatim and serve a different objective.

The first comparison should give frozen Nano and personalized Nano the same dictionary, formatter and repetition fallback, and retain v3 as the shipping baseline. The personal target in the original proposal is a 15 percentage-point gain in exact terms. Report results for familiar and held-out terms, false insertions when no term was spoken, and all existing release gates on the complete Mac build.

## What Run 10 established on 10 December 2026

The original decision was to keep Parakeet v3 for English dictation, follow up on the existing Nano weights and hold the download budget at 30 GB. Parakeet Ultra also missed the original protected-token requirement.

| English recognizer | Technical and dictation WER | New protected-token misses on 60 clips | Warm p95 under 15 s |
|---|---:|---:|---:|
| Parakeet v3 | 8.92% | baseline | 159 ms |
| Parakeet Ultra | 7.30% | 1 | 143 ms |
| Cohere Nano | 6.83% | 15 | 70 ms |
| Cohere 2B | 6.25% | 11 | 262 ms |

Nano reduced pooled word error rate by 23.4% relative to v3 on 373 clips. The paired 95% interval for the absolute change was −2.85 to −1.41 percentage points. The technical slice carries the run’s public-exposed label, so some material could have been seen in training. The report attributes all 15 new protected-token misses to formatting. The counter measures individual tokens and can count several in one clip. Human correction time, G6, is unresolved for every English candidate.

Cohere’s full accuracy run used the Transformers reference. The Mac release path used MLX for timing. Nano matched the reference text exactly on 57/60 public clips, and 2B on 59/60. The timing run put v3 first under the highest load. Nano’s 89 ms lead warrants retesting. The 2B model missed G5 by only 3 ms in that session. Rotating run order and timing the complete candidate matter for a release decision.

The four AMI meetings (a call simulation built from the headset microphones) gave pooled single-stream WER of 33.79% for v3, 33.46% for Ultra, 33.47% for Nano and 32.26% for 2B. Nano reached 40.55% on one meeting, versus 32.41% for v3. Four meetings with overlapping speech and no speaker-attribution score support a limited comparison of these builds.

For Hinglish, stock Qwen remains the benchmark to beat. Maya had a lower observed pooled WER, 29.43% versus 30.58%, but missed the required gain, had an interval crossing zero, and emitted text on 15/16 silence clips versus Qwen’s 1/16. Srota and Shruti’s tutorial gains came with conversational losses. The current Talkies Hindi path in this experiment was Whisper small.

**Provenance.** The files under `run10/` come from the Run 10 experiment directory. The two JSON files are unchanged aggregate scores. The report and fine-tuning proposal were edited to remove local paths and details of personal data, and the report carries a corrected description of the meeting audio. This guide qualifies the timing and meeting conclusions using the run configuration and aggregate scores.
