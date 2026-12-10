# Run 10 gates (new speech recognizers, December 2026): written 2026-12-10, before any scoring

These copy Run 2's gates (`../run2-asr/GATES.md`, 2026-12-08) unchanged: the same thresholds,
metrics, normalizer, sentinel set, bootstrap and labels. Only the baseline's build and the
candidates are new. Nothing here is loosened after scoring; results are reported against these
as written, and anything not measured is **unresolved**, not a pass.

## What is compared

- **Shipped English recognizer (baseline)**: what the installed Talkies runs today, main 0b86872:
  `parakeet-tdt-0.6b-v3` on MLX (mlx-community@ed2b7e8c), through Talkies' own
  `ParakeetTranscriber`, which since Run 2 cuts long audio with `talkies.chunks` (every sample
  heard, cuts at quiet points, ≤ 25 s). It is rerun here on that build, so its numbers can differ
  from Run 2's on clips over 25 s.
- **Candidates (English)**:
  - `cohere2`: CohereLabs/cohere-transcribe-2.0 (2B, Apache 2.0), reference implementation
    (transformers 5.27.0, MPS), `language="en"`, verbatim mode, greedy.
  - `cohere2-nano`: CohereLabs/cohere-transcribe-2.0-nano (450M, Apache 2.0), the same way.
  - `parakeet-ultra`: moondream/parakeet-ultra (post-trained v3, CC BY 4.0), converted to
    parakeet-mlx's layout and run through Talkies' own `ParakeetTranscriber`, exactly as the
    baseline. The conversion is checked against the transformers implementation on a subset
    before its results count.
  - The Cohere models' MLX build (mlx-audio 0.6.10) is what a Mac release would run: it is
    timed, and its text is checked against the reference on a subset.
- **Long audio for candidates that are not Parakeet**: clips over 25 s are cut with
  `talkies.chunks.plan(samples, 25.0, overlap=False)`; silent pieces (`chunks.silent`) are
  skipped, as Talkies does. Clips up to 25 s go whole.
- **Hinglish**: `maya-transcribe` (maya-research, a Qwen3-ASR-0.6B fine-tune, Apache 2.0,
  training data undisclosed), transformers 5.27.0 on MPS, `language="Hindi"`,
  prompt `style: mixed` (English kept in Latin script, as the references write it). Compared with
  Run 2's stock Qwen3-ASR-0.6B and Talkies' Whisper path predictions on the same clips.
  MUCS and CoSHE are labelled **possibly exposed** for it (its training data is unpublished).

## English promotion gate (candidate vs the shipped v3, as Run 2)

A candidate passes only if all hold:

- **G1 accuracy**: ≥ 10% relative normalized-WER reduction on the pooled technical/dictation
  slice (Tech-Sentences held-out + Streaming Dictation quiet), with the paired 95% interval of
  the absolute difference entirely below zero.
- **G2 ordinary guard**: on the ordinary slice (LibriSpeech test-clean + test-other samples, plus
  the Indian-accented English sample) the WER increase is ≤ +0.5 pp and its upper 95% bound is
  ≤ +0.5 pp.
- **G3 sentinels**: zero newly introduced critical changes on Run 2's fixed sentinel set
  (`../run2-asr/results/sentinels.json`).
- **G4 silence**: no more false-text events than the baseline on the non-speech clips.
- **G5 speed**: warm p95 latency on clips under 15 s within 100 ms of the baseline, measured on
  the runtime a release would use (MLX for every candidate here). A failure blocks shipping, not
  the accuracy finding.
- **G6 blind correction time**: not measurable (no human timing): unresolved for every arm.

## Hinglish gate (as Run 2)

- **H1**: ≥ 10% relative reduction in native-script WER on the pooled Hinglish slices, interval
  below zero, versus both stock Qwen3-ASR-0.6B and Talkies' Whisper path.
- **H2**: on each slice (MUCS tutorial, CoSHE conversational) no increase above +0.5 pp versus
  stock Qwen (upper-bound rule as G2).
- **H3**: no more false-text events than stock Qwen on the non-speech clips.

Scoring rules (normalizer, script folding, bootstrap clusters, 2,000 resamples, seed 20261208)
are Run 2's, in `../run2-asr/harness/scoring.py` and `score.py`, used as they are.

## Cost (reported, as Run 2)

Each arm in a fresh process while holding `bench.lock`: cold load, warm p50/p95 latency and RTF
on Run 2's timing IDs, peak RSS and physical footprint (Metal included), CPU seconds, threads.

## Labels

`public`, `public-exposed` (named), `possibly-exposed` (new here: a candidate's training data is
unpublished), `owner-proxy` (no human reference: agreement only, never pass or fail), `invented`.
The owner's recordings are used on this Mac only; reports show aggregates only.

## Amendment, 2026-12-10 (before any Run 10 scoring; no threshold changed)

- Run 2's Hinglish and Fritter predictions cut clips over 25 s with the old VAD stretches, which
  dropped audio Silero did not hear as speech. So that every arm sees the same audio, these are
  **rerun here** with the candidates' cut (`talkies.chunks.plan`, 25 s, no overlap, silent pieces
  skipped): stock Qwen3-ASR-0.6B, Srota (mixed and tutorial) and Shruti (Run 2's packages and
  settings otherwise), and Fritter v1.4 through Talkies' current `ParakeetTranscriber` (ONNX int8,
  as Run 2). Talkies' Whisper path (`whisper-small-hi`) is reused from Run 2 (Talkies 4165977;
  faster-whisper's own VAD, not the stretches), labelled as such.
- The fine-tuned recognizers tested in Run 2 (Fritter, Srota, Shruti) are reported beside the new
  models on the same clips; they are not ours (no speech model has been fine-tuned in this project).
- Conversion check for parakeet-ultra (done before scoring, 60 public clips ≤ 25 s): the MLX
  conversion in Talkies' engine and the transformers reference differ on 1.47% of words (17 clips,
  near-miss spellings of hard words; bf16 MLX vs fp32 MPS and different audio front ends). Accepted:
  the baseline v3 runs the same bf16 MLX way.

## Amendment 2, 2026-12-10 (meeting proxy, added before any meeting run; reported, not gated)

- Data: Run 3's four AMI test meetings (ES2004a, ES2004d, IS1009a, IS1009d; CC BY 4.0; not the
  reserved EN2002), Run 3's call recordings with the two channels averaged to mono, as Talkies'
  "Transcribe again" mixes them. About 1.7 h.
- Each arm transcribes each whole meeting as it would in the app: Parakeet arms through
  `ParakeetTranscriber` (its own cut), the others through the shared cut above.
- Score: Run 2's normalized WER, one stream, against the AMI reference words in start-time order.
  Speaker-agnostic; overlapped speech makes word order ambiguous, which costs every arm. No
  speaker attribution or cpWER here (that needs word times from every arm). Paired bootstrap over
  the 4 meetings is too small to mean much, so per-meeting WERs are shown instead.
- Arms: parakeet-v3-mlx (baseline), parakeet-ultra-mlx, cohere2-nano, cohere2.
