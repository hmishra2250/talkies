# Measuring models on your own voice and machine

Public leaderboards are measured on clean read speech and datacenter GPUs. They say nothing
about your accent, your jargon (ticket ids, product names) or your laptop's battery. Talkies
benchmarks candidate models on **your recordings, on your machine**, and records enough
provenance that two results can be compared honestly.

## 1. Build a benchmark set

```bash
talkies benchmark set build      # seeded, repeatable selection from history
talkies benchmark set list
talkies benchmark set verify     # every clip still matches its recorded SHA-256
```

A set is about 40 clips drawn from history across four duration buckets (under 10 s,
10–30 s, 30–120 s, 2–10 min), with roughly a third of each bucket taken from clips that
mention ticket ids or numbers. Failed, empty and audio-less transcripts are skipped.

The audio is **copied** into `~/.local/share/talkies/benchmark/sets/<set-id>/`, so the
dictation retention window cannot delete it. The set id is derived from the audio hashes:
two reports naming the same set id measured the same audio. Sets stay on your machine;
they contain your voice and are never committed.

## 2. References: model drafts, then your corrections

```bash
talkies benchmark set draft      # large-v3, fp16 on CUDA, beam 5
```

Each clip gets a draft reference from the strongest local model, labelled
`model:large-v3` with the exact Hugging Face revision that produced it. Drafts let the
benchmark run immediately, but they only measure agreement with large-v3.

To turn a draft into a true reference, open the dashboard, choose **Status → Benchmark
set**, and edit each clip marked *needs review*. The editor starts from the large-v3 draft;
saving marks the clip *verified* and records it as a `human` reference. From the command
line, `talkies benchmark set refresh` does the same promotion.

Reports always show accuracy separately for human and model references.

## 3. Run the matrix

```bash
talkies benchmark download large-v3-turbo parakeet-tdt-0.6b-v2   # once, for offline use
talkies benchmark run                    # the packaged matrix over the newest set
talkies benchmark run --tag quick        # a smaller subset
talkies benchmark run --tag battery      # what to run again unplugged
talkies benchmark report <result.json>   # Markdown table
talkies benchmark report <result.json> --format summary   # text-free JSON
```

The packaged matrix (`src/talkies/benchmark-matrix.toml`) covers faster-whisper models
from `tiny.en` to `large-v3` on CUDA and CPU, plus Parakeet and Moonshine through
sherpa-onnx (install the `engines` extra). Pass `--matrix` for your own.

Each configuration runs in its own process. The parent process samples that process and
records, per configuration:

| Measurement | How |
|---|---|
| Accuracy | WER overall, per duration bucket and per reference source; *jargon miss rate*: the share of ids, numbers and acronyms in the reference not matched in a minimum edit alignment |
| Speed | Per-clip time (median of repeats for clips under 30 s), real-time factor, p50/p95 latency for short clips |
| Load | Cold model load and first inference |
| Memory | Peak resident memory and peak GPU memory of the worker (NVML, 10 Hz) |
| Energy | GPU energy from the NVML counter; whole-system energy from the battery's voltage and current when discharging, both per minute of audio processed |

Every result file records the git commit (and whether the tree was dirty), library
versions, model repository, revision and weight hashes, CPU, RAM, GPU, driver and CUDA
versions, and a power/thermal snapshot before and after each configuration. Results are
written after every configuration to `~/.local/share/talkies/benchmark/results/`.

## Caveats

- CPU package energy (Intel RAPL) is root-only on most distributions, so CPU-only runs on
  AC power have no energy figure. Run the `battery` tag unplugged for whole-system energy.
- The PyPI sherpa-onnx wheel is CPU-only; sherpa-onnx rows never claim GPU numbers.
- Moonshine v2 (2026-02-27 exports) is excluded: with sherpa-onnx 1.13.8 its decoder fails
  on every clip and sherpa-onnx reports that as empty text. Runs count empty outputs so a
  silent failure like this cannot pass as a result.
- If Hugging Face downloads stall at 0 bytes, set `HF_HUB_DISABLE_XET=1`.
- Elapsed inference time is not key-release-to-paste latency; measure that on the desktop.
