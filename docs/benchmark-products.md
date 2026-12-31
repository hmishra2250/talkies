# Comparing complete transcription workflows

Use `scripts/product_compare.py` to create a small original speech fixture set, preserve delivered app outputs and score every product with the same rules. The kit has no Python dependencies. Audio preparation requires an installed local speech synthesizer and ffmpeg. Running Talkies requires its existing environment and already downloaded models.

The scripted meeting has 15 turns, three speakers, negation, a changed launch date, named owners, a budget correction and a question spoken over another person. `clean.wav` and `interrupt.wav` contain the same words. Interruption timing, a long pause and low noise make the latter more difficult. Both have a companion stereo file with the microphone on the left and remote speakers on the right. The developer case has spoken commands, a path, an email address and an identifier, alongside its expected written output. A 20-second silence fixture checks invented words.

## Prepare one shared set

Run from the repository root on macOS, using installed voices. This writes audio directly to files without playing it or opening Talkies.

```bash
python3 scripts/product_compare.py prepare ../talkies-product-comparison --tts mac
```

On Linux with `espeak-ng` and ffmpeg installed, use the following command.

```bash
python3 scripts/product_compare.py prepare ../talkies-product-comparison --tts espeak
```

Supply three installed voice names through `--voices A B C` when the defaults are unavailable. The command creates a new directory and refuses to replace an existing one. Keep this directory under your home folder so results survive a restart.

`manifest.json` records the generator and text fixture hashes, voice names, platform, turn times, reference text, critical checks and generated audio hashes. Speech synthesizers and their versions can produce different audio. Generate once and give every app the same WAV bytes. For cross-machine comparisons, copy this entire prepared folder. Independently generated Mac and Linux sets are different conditions.

The text script is shared with the earlier internal meeting experiment. This scorer retains currency units and normalizes currency symbols into units, so this meeting has 193 normalized reference words. The earlier experiment removed currency words and counted 190. Recompute every compared output with this scorer before quoting differences.

## Run the current Talkies file workflow

Activate the development environment containing the installed model, then run the following command.

```bash
python3 scripts/product_compare.py run-talkies ../talkies-product-comparison \
  --model parakeet-tdt-0.6b-v3
```

To test the optional written formatting path, make a separate run.

```bash
python3 scripts/product_compare.py run-talkies ../talkies-product-comparison \
  --model parakeet-tdt-0.6b-v3 --written
```

Each case starts `python -m talkies transcribe` in a separate process with an isolated configuration directory and installed local model caches. It records the product version, requested model, command, delivered text, diagnostic output and elapsed process time. Your replacements, application-specific modes and history are outside this file workflow. Model downloads stay disabled. A timeout or failed command is preserved as a failed result and makes the runner exit nonzero.

`actual_model` stays null because the file CLI permits an installed fallback and does not expose the resolved model in its text output. Record externally verified engine details before publishing a named-model comparison. A missing requested model cannot establish that model's performance. For strict model-only comparisons, use the existing [recognition benchmark](benchmark.md).

Process duration includes process startup and model loading. It does not measure microphone capture, live captions, hotkey response, clipboard restoration or insertion into another application.

## Replay the stereo meetings

With Parakeet v3 installed in the Talkies development environment, run the following command.

```bash
python3 scripts/product_compare.py replay-meetings ../talkies-product-comparison
```

This loads Parakeet v3 offline once. For both clean and interrupted speech it feeds the
same stereo WAV to the meeting engine in two-second steps, in mixed, separate and
adaptive modes. Check the `meeting-replay` results for the engine revision when known,
the number of passages split adaptively and the echo decision. An incomplete replay
is marked failed and excluded from quality scores.

The replay measures the final words from the live transcription engine. It skips device
capture, speaker identification, note generation and the window. Its processing time
excludes loading the model. Keep it separate from mono imports and real-time latency.
Phrase checks test whether the expected words appear. Listen to their context before
drawing conclusions about intent or who said them.

## Import another app's delivered text

Open the shared mono WAV in the app's file transcription workflow. Record its exact product version, model, mode, options and whether any cloud processing was used. Save the delivered transcript as UTF-8 text without manually repairing it. Then import it explicitly.

```bash
python3 scripts/product_compare.py import ../talkies-product-comparison interrupt \
  ../interrupt-delivered.txt --product 'Example app' --version '1.2.3' \
  --workflow file --variant 'local model, default mode'
```

Repeat for `clean`, `developer` and `silence`. For an explicitly observed stereo meeting workflow, import with `--audio-kind stereo` and name that workflow. The stereo and mono input hashes stay separate. Missing cases remain unscored. An empty text file is a valid empty transcript. Importing a result with the same case, product, version, workflow and variant twice fails instead of silently overwriting evidence. Use a new variant name for a separate trial.

The importer records the declared input hash. The tester must verify that the app actually received that input. A saved transcript alone cannot establish which audio, model or settings the other app used. Preserve a screen recording or export alongside the result when possible. The kit never opens competitor histories or sends recordings to an API.

## Score the preserved outputs

```bash
python3 scripts/product_compare.py score ../talkies-product-comparison \
  > ../talkies-product-comparison/report.json
```

The report checks audio and manifest hashes before reading results. Edited references invalidate earlier results. Changed audio also stops scoring. The report includes the current scorer hash so its rules can be pinned with the result.

- `wer` is English word error rate against the intended written reference. Unicode, case, punctuation and numeric representation are normalized. Negation and currency units remain. Commands can have a low WER while still being unusable.
- `spoken_wer` uses the literal spoken script. It separates recognition from written formatting on the developer case.
- `facts` reports each declared phrase or literal field individually. Phrase checks preserve the complete critical wording. Literal fields preserve casing and technical punctuation, and cannot match a prefix inside another identifier.
- `facts_passed` counts retained checks. It is a diagnostic of exact retention. It does not assess the meaning of arbitrary summaries, contradictory statements elsewhere, the true speaker or task execution.
- `silence_insertions` counts words invented on the silence input. Silence has no WER denominator, so its WER is null.
- Failed results retain null quality scores. Unsubmitted cases appear in `unscored`. These cannot be interpreted as zero errors.

Compare matching workflows, audio hashes, language, model/mode variants and processing conditions. Inspect each transcript as well as the totals. Do not pool file imports with live microphone or stereo meeting runs into a single product ranking.

## Measure the rest of the customer workflow

The file runner tests decoding and delivered text. A product comparison also needs an observed desktop trial. Use the prepared stereo tracks for an authorized simulated call, and capture these measurements separately for each app and version.

| Task | Evidence to preserve |
| --- | --- |
| Fresh installation and permissions | Time until the first successful insertion into the target app, any recovery steps, OS and package version |
| Dictation | Time from key release to accepted text, exact fields, corrections and seconds spent repairing them |
| App switching | Whether text lands in the intended field, clipboard restoration and recovery from refused access |
| Live meeting | Both sides captured, draft delay, missing turns, speaker changes and finalization time |
| Interruption and device loss | Whether saved audio survives, the visible failure, restart/retry outcome and missing intervals |
| Follow-up | Correct decisions, owners and dates, whether each claim can be checked against audio, and preservation of manual edits |
| Resource use | Process RAM, GPU memory when measurable, CPU time and idle release under the same hardware conditions |

Publish sample counts, individual failures and settings with any comparison. Synthetic English voices cannot establish performance on real rooms, accents, multilingual calls, headset changes or long meetings. Test those with separately consented fixtures and human references before extending a claim.
