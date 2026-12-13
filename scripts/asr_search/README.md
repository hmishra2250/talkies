# Local speech search

Read the [result](../../docs/research/on-device-asr/search/RESULTS.md), [fixed gates](../../docs/research/on-device-asr/search/GATES.md) and [secondary checks](../../docs/research/on-device-asr/search/SECONDARY.md) first. No profile loads in Talkies. This branch implements a bounded version of the [Karpathy experiment loop](https://github.com/karpathy/autoresearch/blob/228791fb499afffb54b46200aca536f79142f117/program.md). It uses an explicit grid and successive screening, with no package installation, program self-modification or remote inference.

## Try a finalist locally

From this checkout on the study Mac, use a new 16 kHz mono PCM16 WAV between 0.2 and 25 seconds. The command prints a transcript in the terminal. It takes the existing benchmark lock, uses temporary local files and leaves the source intact. Keep terminal output private. A failed public check means the profile is for troubleshooting only.

```sh
.venv/bin/python -B scripts/asr_search/try_profile.py --family nano-c2 sample.wav
.venv/bin/python -B scripts/asr_search/try_profile.py --family v3 sample.wav
```

Add `--mode control` for untreated audio and no external glossary, or `--mode quiet-only` for the [conditional diagnostic](../../docs/research/on-device-asr/search/SECONDARY.md). The default here is `--mode selected`. A separate `--mode quiet-gain` diagnostic applies only a boost on quiet clips with the external glossary disabled. It was added after the [level study](../../docs/research/on-device-asr/search/LEVEL.md), without tuning its thresholds.

## Audit the completed study

These commands require the original local workspace. The Git archive contains code and aggregates only. Dependencies include the sibling talkies-experiments checkout, its frozen Run 2, 11, 13 and 14 harnesses and G3 v2, the asr-next runner, pilot and critical checks, local model caches, macOS dictionary, pinned project Git history and original private receipts. Do not copy private data to reproduce the report elsewhere.

```sh
.venv/bin/python -B -m pytest -p no:cacheprovider scripts/asr_search -o addopts= -q
.venv/bin/python -B scripts/asr_search/validate.py
```

Validation replays scoring from receipts. It checks the baseline against the original 110 outputs per system, source hashes, identifiers, fallback exceptions, selection, public scores, adapter manifests and byte-for-byte aggregate exports. It does not repeat inference, remeasure latency or independently retrain adapters. The completion file under .omx/specs/autoresearch-asr records evidence integrity only.

### Verification after app integration

The offset receipts fingerprint the application source, including `config.py` and `parakeet.py`. Later merges change those files, so running the original offset checker from an integrated checkout correctly rejects its source identity. Keep the original receipts and their hashes intact.

Use the archived checker after integration. It exports the original source at commit `f10e84261385932f87a0934e471d36e52fbccc1b` into a temporary sibling directory and runs the original scoring checks there. This preserves the frozen checks and the sibling experiments paths. It leaves the application checkout intact, removes the temporary export on exit, and prints aggregate pass or fail messages. The search check writes its completion marker only inside that temporary export.

```sh
.venv/bin/python -B scripts/asr_search/verify_archive.py all
```

Choose `offset` or `search` to check one study. Both checks require the original audio, receipts, public panels and frozen sibling harnesses. Cleaning model weights does not erase the recorded result, but deleting required audio or receipts prevents a complete replay. Archive validation proves the integrity and reproducibility of the original scoring. It supplies no release decision for the integrated application.

## Original run sequence

The commands below document the one-time sequence. Existing splits and test access records are consumed. For a **new study**, first change the experiment directory in batch.py and the reserve path in confirm.py, exclude used chapters and adapter test days, arrange a new untouched panel, and lock a new protocol and report location. Do not remove the old locks. The developer Mac already has the environments below.

```sh
umask 077
EXP=$(cd ../talkies-experiments && pwd)
D="$EXP/owner-audio/private/asr-search-01"
S="$PWD/scripts/asr_search"
T="$EXP/run10-asr2/.venv/bin/python"
"$T" -B "$S/reserve.py" "$EXP"
.venv/bin/python -B "$S/search.py"
.venv/bin/python -B "$S/confirm.py"
.venv/bin/python -B "$EXP/run2-asr/harness/benchlock.py" "$T" -B "$S/adapt.py" "$EXP" "$D/adapter"
.venv/bin/python -B "$EXP/run2-asr/harness/benchlock.py" "$T" -B "$S/robust.py" "$EXP" "$D/robust"
.venv/bin/python -B "$S/level.py"
.venv/bin/python -B "$S/export.py"
```

Training is independent of inference selection and was interleaved between locked batches. Two setup failures occurred before their respective scoring runs. An inherited Hugging Face cache override prevented offline model loading, and the adapter pilot initially lacked the Talkies source import path. Both were fixed and the failed attempts retained privately.

## Interpret the ledger

* Screen 17 audio treatments on the same 26 lines per family. Keep raw and two more profiles, ordered by rejection count then rank. Test all three with the family baseline decoder and the first two with each alternative. Eight vocabulary rules reuse each recognition. The screen and development rows overlap. Identical setting IDs across stages are intentional.
* Rank within each family on 110 lines. After errors and terms, break ties by losses, unsupported edits, D2 edits, fewer processing steps and stable setting names. The last tie can prefer expanded_guard over guard with equal scores. D2 is the 20 newer decoys. Unsupported counts lines where a vocabulary substitution introduced a span absent from the reference. Both measures concern vocabulary edits only.
* Public controls use unchanged audio and no external vocabulary. Nano c2 retains internal formatting and loop fallback. Matched controls apply the same external rule to both pipelines. A public term hit uses case-sensitive matching from Run 2. Run 14 uses the frozen exact-term scorer. The word-error rate uses normalized words. Lower is better. Gains and losses are relative to each family control unless comparing matched systems.
* Each short-call timing includes preparation, recorded engine time and external vocabulary execution. It skips the first eligible 1–8 second call per setting. Peak footprint and load are shared per decoder batch. The warm p95 is descriptive, with no repeated timing rounds. Public intervals resample paired clips 2,000 times. They do not account for speaker or chapter correlation.
* Supplemental warnings use the independent asr-next critical checker after selection. It compares categories added or removed per line against the reference, including changed contexts. It can miss a different error in an already flagged category or flag harmless context. Never treat a zero as proof of meaning preservation.
* Adapter training freezes the base and fits decoder query/value LoRA with AdamW, gradient clipping and one example per update on Apple Metal. Public speech comes from [Daniel Rosehill’s Tech-Sentences](https://huggingface.co/datasets/danielrosehill/Tech-Sentences), revision 2031b9db, CC BY 4.0. The new test dates are separate from training and from the first pilot. Attenuation simulates level only. It adds no microphone or room noise.

## Mac v3 offset follow-up

See the [frozen comparison](../../docs/research/on-device-asr/search/OFFSET.md). The application setting is `experimental_v3_log_offset = true` in the TOML transcription section. It defaults to false and affects every Mac v3 invocation in this branch, including meetings. Leave it off for normal use. Conditional gain exists only in the harness. No change to installed preferences is needed for evaluation.

From the repository root, verify the completed private receipts and regenerate aggregate statistics in memory with the following command.

```sh
.venv/bin/python -B scripts/asr_search/offset_score.py --check
```

The one-time study used long_panel.py with the Run 10 interpreter and the absolute sibling experiments directory. offset_run.py replay and offset_run.py public used the repo interpreter, one fresh process per arm under bench.lock. Every accepted result includes an ordered prediction file, timing and the pinned revision in owner-audio/private/asr-offset-01. The public panel under owner-audio/private/asr-offset-panel comes from [LibriSpeech](https://www.openslr.org/12/) at revision 71cacbfb of the cached Hugging Face release, CC BY 4.0. Preserve both directories. Retesting on them cannot supply new evidence.

### New personal comparison

Two separate voluntary recording sessions use the same recorder selection code as Talkies. The terminal environment may choose a different backend from the packaged app. It logs the backend, selected microphone, device list and levels privately. An unresolved physical device is marked unknown. No dictionary is supplied to recognition. Sessions contain invented English prompts, distinct exact terms and room tone. The script is a proxy for personal dictation.

```sh
.venv/bin/python -B scripts/asr_search/personal_offset.py session-1
.venv/bin/python -B scripts/asr_search/personal_offset.py session-2
.venv/bin/python -B scripts/asr_search/personal_offset.py score
```

Run each session separately under normal working conditions. Use Enter to start and stop. Type yes only if the line was spoken as written or the silence prompt contained room tone. Type q at the start prompt to pause. The same command resumes an incomplete session. The scorer verifies the scripts, WAVs and accepted takes, then saves the comparison privately. No automatic promotion follows. For a different study, capture.py accepts a custom JSONL script and a fresh private output folder. A new study needs its own scoring protocol.
