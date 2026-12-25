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

`--model` takes a Whisper model (`small.en`, `whisper:large-v3-turbo`) or a Parakeet one
(`parakeet-tdt-0.6b-v3`, `parakeet-tdt-0.6b-v2`). Parakeet runs with MLX on Apple Silicon and
ONNX Runtime (int8, CPU) elsewhere; Whisper with faster-whisper (CTranslate2).

Models must already be downloaded unless `--online` is passed, which fetches them. A model asked
for by name runs as itself or fails: Whisper never stands in for a missing Parakeet as it does
for dictation. A failed model appears as a failed row and makes the command exit nonzero. Each
successful row includes case transcripts, word error rate, elapsed inference time, and peak
process resident memory. On platforms where
process isolation is available, each model runs in a separate process for comparable peak RSS.
The peak RSS does not include GPU memory, and elapsed inference time is not the same as full
key-release-to-paste latency. Measure the latter on the actual desktop separately. A silent
smoke clip can verify that a model loads, but cannot compare recognition quality.

Other engines need an adapter in `transcriber.make_transcriber` and the same normalization and
input clips before their results can be compared fairly.

## Metrics

Each model row records `requested_model`, `actual_model` (the name resolved, such as
`small.en` for `whisper:small.en`), `runtime` (`mlx`, `onnx` or `ctranslate2`), `device`,
`precision` (compute type), and the Hugging Face `repository` and `revision` (the commit of the
weights loaded, when they came from the Hugging Face cache).

Each model row and each case report:

- `wer`: word error rate after NFKC normalization, case folding and punctuation removal. Words
  are letters and digits in any script, accents kept (`café` and `cafe` differ). Use this one
  to compare models, especially when the reference comes from another product's transcript.
- `metric`: what `wer` counts. `wer` is words; `cer` is characters, used for references in
  scripts written without spaces (Chinese, Japanese, Thai, Lao, Burmese, Khmer); a model row
  that mixes both says `wer+cer`, and its `word_count` and `word_errors` then add both units.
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

## Your own words

How well the words you list come out, with Parakeet v3 on a Mac (`own_words.py`), measured on 25
December 2026. The limits were set on one half of a test set and tried once on the other, with the
pass mark written down before. This is the other half, 463 clips: 160 sentences with a listed word,
94 with a sound-alike or the ordinary word ("the cloud backup"), and 209 public clips of people
speaking.

| | Spelled afterwards only | Also checked against the sound |
|---|---|---|
| Listed words written exactly right | 87 of 160 (54%) | 112 of 160 (70%) |
| Listed words that were right and no longer are | | 0 |
| Listed words written where they weren't said, 40 words listed | 0 | 2, both in the sound-alikes |
| The same with 540 listed | 0 | 8, of them 5 in the people speaking |
| The same with 1,040 listed | 0 | 10, of them 7 in the people speaking |
| Word errors, people speaking | 5.5% | 5.5%, and 0.1 points more with 1,040 listed |
| Time added to the transcription | | 5% with 40 words, 20% with 1,040 |

The gain in listed words is 15.6 points, 95% interval 8.8 to 23.1. In a separate test of 20 pairs of
near names, one of them invited to the call (Meyer and Meera), no wrong person was named, and the
invited one's name was right 19 times of 20 against 16 without.

What this doesn't show: the sentences with listed words and the pairs of names are spoken by a Mac's
voices, not by people, who say names less clearly. There were 40 listed words in this half, so another
40 could give quite another number. Hesitation, long dictations and mixed languages were not tried.

A name heard as two words with a capital each ("Orbit Lane") has been checked too since this was
measured. That rule changed no listed word in the first half and put none in a wrong place there; it
hasn't had a test of its own.

### Words that were right and shouldn't change

That test set had no abbreviations in it, and a review found what it missed: with "APIs" on the list
every API became APIs. So three versions were compared on people talking about their work: ten
interviews of the [Kubernetes Podcast](https://kubernetespodcast.com/), 156 minutes, word by word
against the published transcripts, which are edited. "Changed for the worse" is a word that was
right without the check against the sound and no longer is, listed or not.

| | Words in the transcripts, of them listed | Listed words right: no check, first version, now | Changed for the worse: first version, now |
|---|---|---|---|
| Four interviews the list of 40 was made from | 9,035, 286 | 243, 264, 261 | 41, 3 |
| Three more, the same list | 6,604, 85 | 84, 84, 84 | 5, 2 |
| Three not used before, a list of 45 | 11,449, 216 | 177, 182, 183 | 37, 3 |

The rule was written after seeing the first seven. The last three were run once, with the list made
by a rule beforehand and plurals of abbreviations put on it on purpose. 85 of its 216 listed words
are "Kubernetes" and the gain is small, so they say more about harm than about help. What is still
wrong: somebody called Letterman became Lieberman, who was on the list, twice. A listed name can
still take the place of another person's that sounds much like it.

## Parakeet v3 on Linux

Outside Apple silicon Parakeet runs with weights rounded to 8 bits. Its publisher made them anew in
December 2026, and Talkies has moved to those. 419 public clips of people speaking (45 minutes:
LibriSpeech, Common Voice with Indian and South Asian accents, Tech-Sentences), through Talkies' own
code on the processor of a Mac, 25 December 2026:

| | Before | Now |
|---|---|---|
| Word errors | 6.7% | 4.8% |
| Clips that came out empty | 2 | 0 |

This isn't an Intel or AMD processor, where the rounding can work out differently. There GitHub has
eight sentences transcribed each week, from a fresh download (`scripts/check-linux-speech.py`).
Parakeet v2 on Linux stays with the weights it had.
