# GATES — Run 5, personal cleanup editor after Standard

Written 2026-12-08, before Run 5 training and before any arm was scored on the Run 5 trap set or on owner reviews.
Thresholds are Run 4's, unchanged. Nothing here is loosened afterwards; later changes go under "Amendments" with a
reason, and results are still reported against these gates as written.

## The system under test
Every editor arm is measured as the real Talkies path: **Standard first, then the editor**. The editor's input is
Standard's output (talkies-src/ = `git archive b6db854 src`; `normalize_text` then `take_submit_command`). Its output is
the final text. On the invented sets Standard is called exactly as in Run 4 (harness predict_standard.py: Standard level
switches, the case's own dictionary as vocabulary, no personal replacements, no app style). On the owner review set it
uses this Mac's Talkies config (replacements, vocabulary, styles), as harness/standard_review.py.
(Clarified 2026-12-08 while writing the scoring harness, before any Run 5 prediction or score existed.)

## Arms
- **standard**: Standard alone. Baseline for every "vs Standard" comparison.
- **speakoflow**: SpeakoFlow Mini as in Run 4 (Q4_K_M GGUF, card prompt, llama-server, greedy), on Standard's output.
  Reference for gate 3.
- **qwen-base** (control): Qwen3-0.6B, no adapter, short system prompt, greedy, on Standard's output.
- **A-claude-r4** (control): Run 4's A-claude adapter unchanged, on Standard's output.
- **R5-claude** (the one candidate): Qwen3-0.6B + LoRA, Run 4's A-claude recipe unchanged (rank 16, scale 20, top 16
  layers, batch 4, 1,000 iterations, lr 3e-5 cosine, mask prompt, short system prompt, seed 20261208), trained on
  `private/train/R5` built by harness/build_train.py:
  - public 4,202 + Wispr train 2,275 (Claude targets) + 592 identity rows + Talkies Sep–Oct 312 (Sonnet labels not
    marked unsure; 473 unsure rows not used) + invented 573 (27 format rows dropped: Standard already produces the target)
    = 7,954 rows, about 0.5 epoch at this budget;
  - every input passed through Standard; every target given Standard's verbal-tic step only (decision in PLAN.md).
  One substantive training run. If it fails for a technical reason (crash, NaN), one rerun with the same recipe is allowed
  and reported.

## Test sets
- **traps-run5** (220, invented, written by an agent that saw neither the training examples nor Run 4's traps):
  gates 3–5. Label: invented.
- **sentinels262** (Run 4's 81 + 181): regression check, reported, not gated. Label: invented.
- **owner-gold**: review-set dictations (Nov 26 – Dec 8) the owner reviewed in the blind page, not skipped; reference =
  the text the owner chose or typed. Label: owner-gold. Known bias: the owner chose among Standard, A-claude-r4 and
  qwen-base outputs, so those arms can match the reference exactly and R5-claude cannot; this favours the baselines.

## Feasibility gates (R5-claude is **feasible** only if it meets all six)
Intervals: paired bootstrap over cases, 10,000 resamples, seed 20261208, 95% percentile interval of (candidate − Standard),
Run 1's `score.boot`. Metrics: Run 1's `score.case_metrics`, unchanged.
1. **Training cost:** wall time ≤ 60 min and peak memory ≤ 12 GB, measured as in Run 4 (train.sh under bench.lock).
2. **Owner-gold:** word-edit proxy vs the owner's reference beats Standard: upper bound of the paired 95% CI < 0.
   Evaluable with at least 60 reviewed, non-skipped dictations at scoring time; otherwise not evaluable and counts as not met.
3. **Self-corrections:** corrections resolved on traps-run5 ≥ speakoflow's count on traps-run5.
4. **Critical changes:** zero traps-run5 rows with a critical change (name, number, identifier, negation lost or
   forbidden token introduced) that Standard does not have.
5. **Correct-unchanged damage:** traps-run5 rows whose reference equals the input, changed in words, ≤ Standard's count.
6. **Latency:** warm p95 ≤ 100 ms for editor inputs ≤ 40 words (non-empty traps-run5 rows after Standard), fresh process,
   under bench.lock, model loaded once, plain greedy (Run 4 harness/timing_mlx.py). Standard's own time is reported separately.

## Reported, not gated
- sentinels262 for every arm (regression vs Run 4).
- Routed share and latency: how many inputs the editor changes at all, and p50/p95 including Standard.
- owner-gold for every arm, with the number of dictations where the owner accepted each arm as is.
- Talkies Nov 1–25 (98 rows) stays aside; not used.

## Amendments
(none)
