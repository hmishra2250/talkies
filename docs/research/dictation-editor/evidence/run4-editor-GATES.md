# GATES — Run 4, personal cleanup editor trained on this Mac

Written 2026-12-08, before any test set (personal test, 81 sentinels, 181 fresh sentinels,
Barali holdout) was scored for any arm, and before any training run. Thresholds are the
handoff's. They are not loosened afterwards; any later change goes under "Amendments" with a
reason, and results are still reported against these gates as written.

## Arms
- **standard**: Talkies Standard from main @ 81fea08 (contains 1b91752, the commands-and-tics fix),
  exported with `git archive` to `talkies-src/`. Same call as Run 1 (`normalize_text` with the
  Standard switches, then `take_submit_command`). Baseline for every "vs Standard" comparison.
- **speakoflow**: SpeakoFlow Mini as is: Run 1's Q4_K_M GGUF, its card prompt, Homebrew llama-server,
  greedy, Run 1's `arms.llm` call. Reference for the self-correction gate.
- **speakoflow-mlx** (control, not a candidate): the same model's BF16 GGUF converted to MLX, untrained,
  same prompt. Isolates what personal training changes in arm B.
- Candidates (LoRA, mlx-lm, greedy decoding, full corrected text as output). At most 4 substantive
  training runs:
  - **A-claude** (main): Qwen3-0.6B + LoRA on public + personal-train, personal targets = `claude`.
  - **A-wispr** (comparison): identical recipe, personal targets = `wispr`.
  - **C-public**: identical recipe, public data only (isolates what personal data adds).
  - **B-claude**: SpeakoFlow Mini (MLX BF16 conversion) continued with LoRA on personal-train only,
    targets = `claude`.

## Personal target variants (training period only; the test period keeps one definition)
- **wispr**: `editedText` where it differs from `formattedText` at the word level (Run 1 `words()`:
  lowercased word tokens, punctuation ignored), else `formattedText`.
- **claude**: the owner's own word-level edit where one exists (the owner outranks any labeller), else
  the Opus label (batches 00–01), else the Sonnet label. Labels from `private/labels/`, built only after
  every label file exists and validates (line count, ids in input order).
- **Personal test** (2026-11-01 onward, never used for training or tuning): target = wispr definition.
  - **personal-gold**: rows whose target is the owner's own word-level edit. Label: owner-gold.
  - **personal-wispr**: the rest; target is Wispr's polish. Label: owner-proxy (no human reference).
  - **Pre-scoring count (from the DB, aggregates only):** the test period has 124 rows, **0 of them gold**.
    Only 11 rows in the whole DB have a word-level owner edit, all before November (748 of 898 edits are
    whitespace-only, 139 punctuation/case-only). So gate 2 cannot be evaluated; see below.

## Training recipe (fixed after throughput/memory smoke tests on training data, before any scoring)
- Qwen3 arms (C, A-wispr, A-claude): LoRA rank 16, scale 20, top 16 of 28 layers, batch 4, 1,000 iterations
  (4,000 rows from each arm's own shuffled pool: about 0.95 epoch for C, 0.57 for A), lr 3e-5 cosine, mask
  prompt, gradient checkpointing, short system prompt (harness/build_data.py SHORT_SYSTEM). Same compute for all three.
- B-claude: LoRA rank 16, top 4 of 24 layers, batch 1 × 4 accumulation, 1,600 rows, lr 2e-5, SpeakoFlow's card
  prompt, personal rows ≤ 512 tokens only (2,448 of 2,865). Reason: mlx-lm trains Qwen3.5's gated-delta layers
  with a step-by-step loop; at 768 tokens a single row peaked at 15.5 GB and longer settings ran out of memory.
- One iteration of each arm is the single substantive run; the 20–80-iteration smoke tests are not.

## Feasibility gates (a candidate is **feasible** only if it meets all six)
Intervals: paired bootstrap over cases, 10,000 resamples, seed 20261208, 95% percentile interval of
(candidate − Standard), Run 1's `score.boot`. Metrics: Run 1's `score.case_metrics`, unchanged.
1. **Training cost:** wall time ≤ 60 min (data loading through saving the adapter, under bench.lock) and
   peak memory ≤ 12 GB (max of MLX's reported peak and the process's peak footprint from `/usr/bin/time -l`).
2. **Personal-gold:** word-edit proxy beats Standard: upper bound of the paired 95% CI < 0.
   With 0 gold rows in the test period this gate is **not evaluable and counts as not met**. It is not
   replaced by personal-wispr.
3. **Self-corrections:** corrections resolved on the 81 + 181 sentinels (pooled count) ≥ speakoflow's.
4. **Critical changes:** zero rows on the 81 + 181 sentinels with a critical change (name, number,
   identifier, negation lost or forbidden token introduced) that Standard does not have.
5. **Correct-unchanged damage:** count of reference = input rows changed in words, on the 81 + 181
   sentinels pooled, ≤ Standard's count.
6. **Latency:** warm p95 ≤ 100 ms for inputs ≤ 40 words (non-empty sentinels, public/invented text),
   fresh process, under bench.lock, model loaded once, end-to-end (tokenize, greedy generate, detokenize).

   Gate 6 is judged on plain greedy decoding (mlx-lm `stream_generate`, LoRA fused, BF16). An
   exact-greedy prompt-lookup variant (harness/lookup.py; drafts copied from the input, verified by the
   model's own argmax) is reported on a separate line, with the share of timing cases whose output is
   identical to plain greedy. It does not change the gate 6 verdict; it shows how far decoding alone moves it.

## Reported, not gated
- personal-wispr (owner-proxy): word-edit proxy vs Standard with CI, changed rows, automatic critical proxy.
- Barali holdout 160 + 214 (public; SpeakoFlow is exposed: same author and conventions; A/C trained on the
  disjoint Barali train split): all metrics.
- Empty-input hallucination, decoy substitutions, failures, on all sets.
- Latency for ≤ 150 words, cold load, first request, peak RSS; training thermal state (`pmset -g therm`).
- Opus vs Sonnet agreement on label batches 00–01 (counts only).
- "Does personal data help": A-wispr and A-claude vs C-public on personal-wispr, paired CI.
- "Does Claude labelling help": A-claude vs A-wispr on the same sets, paired CI.

## Labels
public (Barali, Disfl-QA), invented (sentinels), owner-proxy (personal-wispr), owner-gold (personal-gold).

## Amendments
- 2026-12-08, after scoring started: **qwen-base**, plain Qwen3-0.6B with no adapter, the same short system
  prompt and greedy decoder as C/A, predicted on all five sets. Reported control, added 2026-12-08 after scoring
  started; not a candidate; gates unchanged. (Lead's review: shows how much of Qwen's correction ability training bought.)
- 2026-12-08, after scoring started: reported alongside corrections_resolved, not gated: whole sentence matched
  (`case_metrics` norm_match) on the 56 sentinel correction cases. Gates unchanged.
