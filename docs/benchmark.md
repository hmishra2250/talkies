# Measuring recognition on your own voice

The dashboard keeps raw audio for dictation when `behavior.keep_dictation_audio = true` and
records saved corrections. Export those pairs with:

```bash
talkies export-benchmark ~/.local/share/talkies/benchmark/manifest.json
```

The manifest is a JSON array. Each item contains an `audio` path and the corrected `reference`
text. Audio remains in its original location, subject to the configured retention window. Export
and run the benchmark before the audio expires, or keep consented test clips separately.

```bash
talkies benchmark ~/.local/share/talkies/benchmark/manifest.json \
  --model small.en --model distil-large-v3 \
  --output ~/.local/share/talkies/benchmark/report.json
```

Models must already be downloaded unless `--online` is passed. A failed model appears as a
failed row and makes the command exit nonzero. Each successful row includes case transcripts,
word error rate, elapsed inference time, and peak process resident memory. On platforms where
process isolation is available, each model runs in a separate process for comparable peak RSS.
The peak RSS does not include GPU memory, and elapsed inference time is not the same as full
key-release-to-paste latency. Measure the latter on the actual desktop separately. A silent
smoke clip can verify that a model loads, but cannot compare recognition quality.

The current harness supports `faster-whisper` models. Other engines need adapters and the same
normalization and input clips before their results can be compared fairly.

## Metrics

Each model row and each case report:

- `wer`: word error rate after case folding and punctuation removal. Use this one to compare
  models, especially when the reference comes from another product's transcript.
- `raw_wer`: word error rate on whitespace tokens with case and punctuation kept. It also counts
  formatting differences, such as `Hello,` against `hello`.
- `load_seconds`: model load time, measured before the first clip so that clip's time does not
  include it.
- `elapsed_seconds`, `audio_seconds` and `real_time_factor` (inference time divided by audio
  length, lower is faster). The model row also has the median and maximum per-clip factor.
- `peak_rss_mb`: peak resident memory of the model's worker process.

Each worker process gets 15 minutes, or 300 seconds plus four times the total audio length if
that is longer. Set `BenchmarkOptions.timeout_seconds` to override this.

## Using Wispr Flow history

If Wispr Flow is installed, its local history keeps some dictations with their audio. To turn
them into a benchmark set:

```bash
python -m talkies.wispr export-benchmark ~/.local/share/talkies/benchmark/wispr
talkies benchmark ~/.local/share/talkies/benchmark/wispr/manifest.json --model small.en
```

The importer opens `~/Library/Application Support/Wispr Flow/flow.sqlite` read-only and
immutable, so it is safe while Wispr Flow is running. It never writes to that file or copies it.
It exports rows that have WAV audio. It skips archived rows, rows with an empty reference, and
rows whose status is dismissed, error or processing. The importer writes each clip to
`audio/wispr-<id>.wav` and builds a standard manifest whose paths are relative to the manifest.
Each item also records `reference_source`, which the benchmark loader ignores.

By default (`--reference auto`), the reference is Wispr's raw cloud ASR text (`asrText`). The
exception is a row where the user actually changed the words of Wispr's output, which uses
`editedText`. Wispr also fills `editedText` for dictations nobody edited, with a copy of the
LLM-polished `formattedText`, which is further from the spoken words. The references are
another recogniser's output, not ground truth, so treat the normalised `wer` as agreement with
Wispr rather than as accuracy. Number words against digits (`eight` against `8`) are still
counted as errors.

`python -m talkies.wispr dictionary` prints the Wispr custom dictionary as Talkies config:

- Plain vocabulary entries become a `transcription.initial_prompt` glossary.
- Entries with a replacement become `[replacements]`.
- Snippets, which are spoken triggers that expand into longer text, are left out unless you
  pass `--include-snippets`.

Add `--json` for machine-readable output.
