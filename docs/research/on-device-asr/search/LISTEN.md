# Blind listening on everyday dictations

This is a personal preference and transcription study. It cannot by itself change the shipping model. Both optional backends and the Mac log offset stay off by default. No gain, learned adapter or personal word list is applied.

## Freeze before decoding

Use all currently retained Talkies dictation WAVs on this Mac that are complete, mono 16 kHz signed 16-bit PCM, non-silent and 0.5–60 seconds long. Use each unique recording once. Save the original bytes and their SHA-256 under random IDs in a private local directory outside Git. Never pick the panel based on recognition quality. Compare the exact same clips across three offline runs.

1. Stock Mac Parakeet v3.
2. The same engine with the experimental log offset.
3. Nano c2 with its frozen formatter, repetition check and on-demand fallback. Record fallbacks and reject failed execution. Empty strings are valid predictions.

Count word differences as lowercased sequences of word characters and apostrophes, ignoring punctuation, as in the independent audit. The exact number can change with retention, new dictations, deduplication and the app's handling of long clips. The first queue is the two v3 variants' word disagreements. Include the remaining disagreements before comparing Nano to either v3. Selecting only the first queue would bias that comparison.

## How to rate

Listen first. Pick the wording that most faithfully captures what you said, including names, technical terms, numbers and negation. Ignore equally acceptable punctuation. Give equal credit to identical versions. Use a tie for equivalent readings, neither when all are wrong, and skip unclear audio. Supply or confirm a transcript only after checking it against the recording. A preference alone does not create a training label.

Report each pair's wins and losses, ties, identical outputs, unavailable judgments and completion separately. A third version winning does not rank two distinct losing versions. An identical pair contributes no preference. Check the actual product-name errors in verified transcripts separately. Keep this panel held out of training. It measures neither editing time nor generalization to other people. A release decision still needs independent evidence on safety, memory, loops, real paste latency and correction effort.

## Privacy and retention

The study copy outlives the app's automatic deletion. It contains sensitive audio, transcripts and votes. Keep the private study on this Mac, outside source control and cloud sync. Stop the local listener when done. Remove the study directory when retention is no longer desired. Deleting the copy does not affect the app's history.

## Running the local study

The prepared panel needs only a local Python 3.11+ interpreter. From the Talkies repository, use the same study directory for all sessions.

```sh
study=../talkies-experiments/owner-audio/private/listen-01
.venv/bin/python -B scripts/asr_search/listen.py "$study" --port 8793
```

Open http://127.0.0.1:8793/ on the same Mac. The server binds only to loopback. As with other local tools, use a trusted machine. Other local processes can access this port. Stop a foreground session with Control-C. To see aggregate results privately, run the following from another terminal.

```sh
.venv/bin/python -B scripts/asr_search/listen.py ../talkies-experiments/owner-audio/private/listen-01 --summary
```

The listening state is bound to the panel fingerprint. A reviewed clip may be skipped or left without a verified transcript. The pair counts separate a third version winning from all versions being rejected. Identical output counts overlap the vote categories. Check disagreement completion before comparing engines.

### Reproduction on the original study machine

Only for a new, empty study, run `scripts/asr_search/listen_prepare.py freeze` and then `scripts/asr_search/listen_prepare.py replay` with the repository interpreter. These steps require the local study harnesses, offline model snapshots and run environments described in the [search guide](../../../../scripts/asr_search/README.md). The prepared study needs neither inference nor downloads to resume. The study uses Run 13 Nano c2. The separate experimental app setting uses the Run 11 c1 formatter with memory changes. Do not attribute c2 results to that setting.
