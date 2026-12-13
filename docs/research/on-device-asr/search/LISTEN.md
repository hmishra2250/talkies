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
