# Native Nano in Talkies

30 December 2026 · Apple M5, 16 GB · English

Since then a new install on a Mac uses MLX Nano 4-bit, not the native build, for English dictation
([when](../../guide.md#english-dictation-on-mac-and-linux)). The advice of 30 December was:

**Offer native Nano as an experiment. Keep Automatic unchanged.** The 335 MB model
ran on Apple silicon and Linux CPU. Its accuracy was close to MLX Nano on the
recordings below. MLX Nano still has the acoustic dictionary check. Native Nano
does not supply word times or vocabulary hints. [Setup and limits](../../nano-local-fast.md)

## What changed when the model ran inside Talkies

We loaded [Nano Q4_K_M](https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf/tree/e964315c3683c5c767418452ccce0819f455ac11)
through [transcribe.cpp 0.6.0](https://github.com/handy-computer/transcribe.cpp/releases/tag/v0.6.0).
The standalone run used the library's file mode. The integrated run went through
Talkies' strict model selection, process boundary, 25-second audio planner,
repetition check and number formatting. All 336 files produced text through
the same worker, with zero Parakeet retries. We scored the recognizer output
before editing and pasting. No microphone or live meeting was involved.

| Recognizer | Code WER | Indian English WER | Calls WER | Complete values | False transcripts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Talkies native Nano | 5.72% | 3.12% | 5.36% | 219/334 | 0/313 |
| Standalone native Nano | 5.27% | 3.12% | 5.01% | 216/334 | 1/313 |
| MLX Nano 4-bit | 5.99% | 3.26% | 5.38% | 218/334 | 0/313 |
| Parakeet v3 | 9.69% | 4.10% | 6.97% | 194/334 | 10/313 |
| Telegram TinyASR EN/RU/UK | 8.66% | 7.54% | 13.19% | 188/334 | 0/313 |

The paired 95% intervals for integrated native minus MLX Nano word error, in
percentage points, were −0.65 to +0.09 for code, −0.39 to +0.08 for Indian
English and −0.18 to +0.15 for calls. All include zero. The two Nano options
both recovered 212 values. Native alone recovered seven and MLX alone six.
Neither recovered the remaining 109. Always review flags, paths and numbers.

[Telegram TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) has an
attractive download of about 35 MB including the detector. Its errors on Indian
English and financial calls keep it in the benchmark.

## How to read the numbers

- The same 3 h 54 min of audio covers 70 [Voice Code Bench](https://huggingface.co/datasets/besimple-ai/voice-code-bench)
  examples, 260 [MonsoonASR](https://huggingface.co/datasets/VoiceArena/MonsoonASR-Open-ASR-leaderboard-en-IN)
  clips and six [Earnings-22](https://huggingface.co/datasets/ArtificialAnalysis/Earnings22-Cleaned-AA-chunked)
  calls. We rescored saved MLX and Parakeet predictions against the same references.
  The paired intervals use 10,000 resamples of whole clusters (48, 250 and 6).
  Six earnings calls cannot establish live meeting quality or speaker attribution.
- Word error rate counts substitutions, insertions and deletions relative to
  reference words. Scoring normalizes case, punctuation, fillers, common numbers
  and word boundaries. Code references accept spoken or written forms. A complete
  value can therefore still require formatting before it will run in a terminal.
- The quiet set includes one 12-second zero signal, 300 synthesized white noise,
  pink noise and hum examples and 12 keyboard or knock examples. File mode
  produced text on the zero signal. Talkies skips exact zeros in both processes.
  Low-amplitude nonzero audio still reaches the recognizer for short dictations.
- Smoke checks on Ubuntu ARM64 and emulated Debian x86-64 used three short
  public clips and silence. They check compatibility only. Linux performance,
  live dictation latency, proper names and room noise need separate trials before
  any change to defaults.
