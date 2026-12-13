# Talkies · request for independent technical review

**13 December 2026 · Decision requested**
Which changes, if any, warrant a wider trial? Please record a separate decision for Linux packaging, vocabulary, recognizer choice and training. For each, identify the strongest counterexample, the evidence still missing and the smallest test that could change your decision. Set your criteria before reading the implementation notes.

Talkies transcribes audio locally. Parakeet v3 is the shipping recognizer. Standard is a separate rule-based text editor. The numbers below concern recognition and spelling. The original Nano c2 failed its registered exact-spelling and fresh-panel requirements on both platforms. That decision is preserved.

## 1 · Linux encoder

PCMM changes how the v3 encoder represents matrix weights and retains floating-point convolutions. The INT8 decoder is unchanged.

| Measure | Shipped Linux v3 | PCMM |
|---|---:|---:|
| Prior technical/dictation WER, 373 clips | 11.09% | 8.74% |
| Prior ordinary/accented WER, 500 clips | 5.48% | 3.90% |
| Prior four-meeting WER | 41.66% | 33.17% |
| New warm file-transcription p95 | 461.2 ms | 311.9 ms |
| New peak process memory | 997.9 MiB | 1,420.4 MiB |
| New replay of 51 marked items | 23 | 24 |

WER is total word insertions, deletions and substitutions divided by reference words. Lower is better. The prior technical change was −2.35 percentage points, with a paired 95% interval of −3.20 to −1.58. The meeting sample is four recordings.

A separate rebuild on the same host matched all four staged files. Four alternating blocks replayed 30 clips per build. Each produced 19 qualifying warm samples, so 76 timings per build cover 19 distinct short clips. All 240 transcripts matched their respective prior runs. The p95 excludes loading, microphone release and paste. This was one busy CPU machine. The 51-item result hides four gains and three losses. The known 60 sentinels also show six technical losses under the severity-based measure.

## 2 · Recognizer and spelling

New development replay on **48 reused audio clips containing 51 marked items**. The glossary deliberately includes previously seen targets. The reference is a dataset script. This exercise estimates performance on those examples only.

| Exact marked items correct | Mac | Linux |
|---|---:|---:|
| v3 | 20 | 23 |
| v3 with guarded vocabulary | 22 | 25 |
| Nano c2 | 31 | 31 |
| Nano c2 with the same guarded vocabulary | 34 | 34 |
| Nano with only case or spacing changes allowed by the guard | 33 | 33 |
| Nano with guard and an additional version-name prototype | 39 | 39 |

The last two rows are competing post-hoc controls. Exclude version restoration from the decision. The guard alone added three items for Nano and two for v3 on reused clips. The two machines replayed the same recordings. Neither the larger number nor agreement across machines supplies independent confirmation.

**An error the headline score missed.** Nano wrote “DeepSeed” for “DeepSpeed.” The guard changed that to “DeepSeek,” a different product. Only “two” was tagged in the sentence. The destination was unsupported on both machines. The spacing control left the original error in place and also missed a legitimate FaceTec fix. Inspect changes outside marked spans and count errors both systems share.

The version-name prototype was developed on exposed Qwen failures. An earlier revision mishandled one of 24 do-nothing cases in a second synthetic set. After seeing the failure, the new revision preserved all 24 and correctly restored 11 of 16 positive cases. These are regression tests now.

## 3 · Evidence still absent

- The frozen 110-line personal vocabulary study has no accepted takes at this snapshot. It compares two engines and three treatments. Twenty decoys informed the guard and only twenty more were independently written. Even zero errors on the latter would provide limited precision.
- Proposed G3 v2.1 uses zero confirmed new critical errors, technical gains exceeding losses with at most three losses, and no net loss of fresh TECH identifiers. These are proposed thresholds. The revised proposal compares v3 and Nano with identical qualified vocabulary, applies technical limits only on fresh examples and requires zero new critical errors on each set separately. Critique the handling of shared errors and whether per-category limits are needed.
- The independent 60-clip panel requires actual listening before inference. It is separate from the historical 60 and scripted prompts. The prospective dual-platform machine suite and the blind 120-clip, eight-day correction-time comparison have no qualifying result.
- The actual Nano model completed one disposable adapter update on synthetic speech on Apple Silicon. Reload reproduced a second clip’s loss and decoding worked. No conclusion about personal accuracy follows. The training plan requires verbatim labels, separated sessions and additional held-out confirmation data.

## 4 · Review questions

1. Which baseline belongs in a cross-platform comparison if the Linux encoder changes? What installation, rollback and memory evidence would you require?
2. How should a plausible but wrong product name be weighted against missed cleanups? Which text changes should require explicit user vocabulary or abstention?
3. Would the proposed comparisons detect test-list leakage, untagged errors, repeated speakers and dependence between technical terms? Which decision rules would you change **before** the next registration?
4. Does a 10% reduction in average correction time with a day-bootstrap lower bound above zero justify a trial? Identify confounds from clip assignment, listening, pauses, interface overhead and correction quality.
5. What evidence would make you prioritize adapting the acoustic model, decoder or vocabulary? Specify a stopping criterion and the comparison most likely to falsify your view.

This brief is self-contained. The companion archive includes code, aggregate evidence, synthetic tests, replay timings and a checksum manifest. The archive excludes recordings, model weights, private transcripts and user dictionaries. No model or default was released.
