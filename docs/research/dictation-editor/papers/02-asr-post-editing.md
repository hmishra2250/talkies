# ASR post-editing: papers 09–16

[Back to the research guide](../README.md)

Rechecked on 2026-12-09. These are eight distinct works. Each note identifies the inspected version; a later publication is not silently substituted for an earlier preprint's experiments. “Read” here means inspecting the primary method and relevant results/limitations, not reproducing the experiment or auditing its code.

**Task boundary.** Most papers below recover the words that were spoken. Talkies also removes words the speaker deliberately withdrew. A perfectly recognized retraction can require editing despite high acoustic confidence. WER against a verbatim transcript therefore cannot establish success on intended final text. The Talkies implications below are proposed experiments, not published findings about Talkies.

<a id="paper-09"></a>

## 09. Conservative data filtering

[Read the archived paper](../originals/09.pdf)

**Reference:** Takuma Udagawa et al., *Robust ASR Error Correction with Conservative Data Filtering*. EMNLP Industry 2024. [Published record](https://aclanthology.org/2024.emnlp-industry.20/); [inspected full text, arXiv v2, 2024-10-16](https://arxiv.org/html/2407.13300v2).

**Question and method (§3).** Teach a corrector to avoid unnecessary or unsupported changes. Two likelihood-ratio filters check whether a target improves linguistic acceptability and whether it is inferable from source phonemes. Rejected targets become unchanged-source targets; examples are retained as explicit preservation supervision.

**Verified result (Table 2).** Across 21 internal Japanese test sets, macro-average CER is 11.84% for the Conformer-CTC recognizer, 12.51% with unfiltered Swallow-Mistral-7B correction, and 11.69% with both filters. The filtered model changes 13.9% of utterances versus 43.0%; it improves CER on 15/21 sets versus 8/21 unfiltered.

**Limits and Talkies implication.** The gain is modest, some domains still worsen, and neither critical semantic errors nor Mac latency is established. Japanese phoneme-based inferability is not an intent detector. Test whether converting ambiguous cleanup targets into KEEP examples helps; do not copy the filters without validating them for retractions.

**Reading depth:** primary §§3–5, Table 2, training setup; no reproduction.

<a id="paper-10"></a>

## 10. N-best constrained correction

[Read the archived paper](../originals/10.pdf)

**Reference:** Rao Ma and Mengjie Qian (equal first authors) et al., *ASR Error Correction using Large Language Models*. [Inspected arXiv v2, 2025-01-18](https://arxiv.org/html/2409.09554v2), originally submitted 2024. [Version record](https://arxiv.org/abs/2409.09554). Treat as a preprint here; the inspected manuscript's generic IEEE header does not establish an accepted venue.

**Question and method (§§II–III).** Fine-tune T5 using N-best ASR hypotheses; compare unrestricted generation, restricting generation to candidates, mapping to the closest candidate, and lattice constraints.

**Verified result (Table II).** On LibriSpeech test-clean/other with a Conformer-Transducer, baseline WER is 2.79/6.90%, unrestricted 10-best T5 gives 2.54/6.37%, and constrained decoding gives 2.42/6.15%. Constraints are not uniformly superior: Whisper's matched unrestricted correction beats its constrained counterpart. Under ASR mismatch (Whisper-trained corrector applied to Transducer), Table III reports 3.86/7.72% unrestricted versus 2.62/6.65% constrained, against 2.79/6.90% baseline.

**Limits and Talkies implication.** Candidate constraints limit unsupported generation but can exclude the desired answer. An accurately transcribed retraction may require output absent from the N-best list. Evaluate intent recovery separately before adopting candidate selection.

**Reading depth:** primary methods and Tables II–V; no reproduction.

<a id="paper-11"></a>

## 11. Compact phrasal rewrites

[Read the archived paper](../originals/11.pdf)

**Reference:** Hao Zhang, Felix Stahlberg, Shankar Kumar, *Predicting Compact Phrasal Rewrites with Large Language Models for ASR Post Editing*. ICASSP 2025. [Published DOI](https://doi.org/10.1109/ICASSP49660.2025.10890428); [inspected arXiv v1, 2025-01-23](https://arxiv.org/html/2501.13831v1). Venue/title also checked against DOI metadata.

**Question and method (§II).** Reduce autoregressive output by generating numeric spans, source–target phrases, or target phrases with surrounding anchors; deterministic expansion applies the edits. Anchors reduce indexing brittleness but introduce matching ambiguity.

**Verified result (Table II).** For USM plus PaLM-2 Otter on LibriSpeech test-clean, full rewriting yields 2.7% WER and 20 average output tokens; numeric spans yield 3.4% and 4 tokens; target-only phrases yield 3.0% and 6 tokens. Test-other gives 6.2%/18, 7.5%/5, and 6.8%/8 respectively. Table III reports 99.80% target-only representation recovery with three-word dilation, not 100%.

**Limits and Talkies implication.** Output length is an efficiency proxy, not measured Mac latency. Short edits still sacrifice quality and can fail expansion. Talkies already observed invalid edit instructions; this supports measuring representation failures explicitly, not assuming compact output fixes them.

**Reading depth:** primary §§II–V and Tables II–III; no reproduction.

<a id="paper-12"></a>

## 12. Detector-gated contextual span correction

[Read the archived paper](../originals/12.pdf)

**Reference:** Yonghyun Jun et al., *Leveraging Fine-grained Error Correction in Korean Speech Recognition for Consultation Services*. *Engineering Applications of Artificial Intelligence* 183 (2026), 116038. [Published DOI](https://doi.org/10.1016/j.engappai.2026.116038); [inspected accepted-manuscript preprint v1, 2026-09-09](https://arxiv.org/html/2609.09889v1). Publication metadata cross-checked via DOI.

**Question and method (§4).** DCSC uses token-level detection to gate a span corrector, adding prior dialogue context. DasanCallDial contains 1,974 Korean consultation dialogues and 115,460 utterances.

**Verified result (Table 6, §5.3).** For pkoT5, adding the detector to contextual span correction lowers N-WER from 0.55±0.07% to 0.35±0.14%; E-WER changes from 26.48±1.62% to 26.27±1.36%. N-WER is word error rate on initially correct inputs, **not the percentage of utterances damaged**. Reported uncertainty is standard deviation across runs.

**Limits and Talkies implication.** Residual harm remains; these are Korean recognition errors rather than English speaker-intent edits. No local 100-ms proof follows. Ablate detector, span target, and context separately, measuring both missed retractions and damage to already-correct text.

**Reading depth:** primary dataset/method, metric definitions, Tables 5–6, ablation discussion; no reproduction.

<a id="paper-13"></a>

## 13. Select or rewrite

[Read the archived paper](../originals/13.pdf)

**Reference:** Shiran Liu and Gaohui Xu (equal first authors) et al., *Select or Rewrite: Oracle-Guided Fine-Tuning for Generative ASR Post-Editing from N-Best Hypotheses*. [Inspected arXiv v1, 2026-10-10](https://arxiv.org/html/2610.15056v1). Preprint; no peer-reviewed venue established by the inspected source.

**Question and method (§III).** Curate training by oracle recoverability: retain recoverable errors, sample hard-but-correct cases using a risk score, and add cases whose reference is absent from N-best. Train listwise selection or rewriting. The stated regularizer proportion is 20%; hard negatives are sampled at 30% relative to recoverable corrections.

**Verified finding (§V, Figures 2–3).** With matched training budgets, the authors describe modest, more consistent benefits from roughly 3B parameters on proprietary definedAI conversational speech. Their 0.5B Qwen experiments are unstable and can worsen the ASR baseline. CommonVoice advantages over random-data fine-tuning are less consistent. Exact WER values are plotted; this note does not invent table values from those plots.

**Limits and Talkies implication.** This is not proof that all small specialized models fail. The useful hypothesis is behavior-targeted curation, especially difficult KEEP cases; candidate recoverability must be defined against intended final text for Talkies.

**Reading depth:** primary §§III–VI, Tables I–II and result discussion; plot values not digitized.

<a id="paper-14"></a>

## 14. Confidence interfaces for LLM correction

[Read the archived paper](../originals/14.pdf)

**Reference:** Maryam Naderi et al., *Towards interfacing large language models with ASR systems using confidence measures and prompting*. Interspeech 2024, pp.2980–2984. [Published DOI](https://doi.org/10.21437/Interspeech.2024-989); [inspected arXiv v1, 2024-07-31](https://arxiv.org/html/2407.21414v1); [version record](https://arxiv.org/abs/2407.21414).

**Question and method (§§3–4).** Route low-confidence utterances to an LLM using sentence confidence or minimum word confidence; separately test prompts restricting edits to low-confidence words.

**Verified result (Table 4).** At minimum-word-confidence threshold 0.7, Whisper-Medium LibriSpeech test-clean WER changes from 4.27% to 3.42% with GPT-3.5, forwarding 64.3% of utterances. For Whisper-Large-v3, the same setup worsens 2.78% to 2.86%; GPT-4 gives 3.21%, with 53.0% forwarded. Confidence gating therefore does not establish universal benefit. The restricted-word prompt is a separate experiment, not the cause of the Table 4 result.

**Limits and Talkies implication.** Thresholds are recognizer/domain specific; results use remote GPT models. Acoustic uncertainty differs from uncertainty about the speaker's final intent. Test confidence as one feature alongside correction cues and draft/heard disagreement; preserve high-confidence spoken-retraction coverage.

**Reading depth:** primary §4 and Tables 2–5; no reproduction.

<a id="paper-15"></a>

## 15. Failing Forward / DARAG

[Read the archived paper](../originals/15.pdf)

**Reference:** Sreyan Ghosh et al., *Failing Forward: Improving Generative Error Correction for ASR with Synthetic Data and Retrieval Augmentation*. Findings ACL 2025, pp.2466–2482. [Published record](https://aclanthology.org/2025.findings-acl.125/); [final PDF](https://aclanthology.org/2025.findings-acl.125.pdf); [earlier inspected v1](https://arxiv.org/html/2410.13198v1).

**Question and method (§§3–4).** Generate domain text, synthesize/clone speech, run ASR to obtain realistic error pairs, and retrieve named entities during correction. Matching the recognizer's likely errors matters more than arbitrary noise.

**Verified results (final PDF, Tables 1 and 3).** Vox-trained ASR on Vox has 10.1% baseline WER; DARAG gives 8.6% (Table 3). Separately, for an **LS-trained ASR tested on Vox**, Table 1's mismatched versus matched correction-training domains give 14.5% versus 6.9%. Comparing that 14.5% directly with the different Vox-trained baseline conflates systems. Retrieval is not uniformly beneficial: LS-clean with Vox-trained ASR gives 6.1% full versus 5.9% without retrieval augmentation (Table 3).

**Limits and Talkies implication.** TTS-generated recognition confusions do not automatically reproduce spontaneous retractions. Build intended-text labels and realistic withdrawn/retained contrasts first; ablate retrieval independently.

**Reading depth:** primary methods, v1 tables cross-checked against final PDF text; no reproduction.

<a id="paper-16"></a>

## 16. Specialized ASR correction models

[Read the archived paper](../originals/16.pdf)

**Reference:** Zijin Gu et al., *Revisiting ASR Error Correction with Specialized Models*. [Inspected arXiv v2](https://arxiv.org/html/2405.15216v2); [version record](https://arxiv.org/abs/2405.15216). Under review. Earlier v1 (2024) was titled *Denoising LM: Pushing the Limits of Error Correction Models for Speech Recognition*: count once. Metadata says revised 2026-03-16; manuscript date says 2026-08-24, an unresolved inconsistency.

**Method (§§3–4).** Specialized seq2seq correction learns real and TTS→ASR errors; correction-first decoding reranks generated candidates using acoustic scores.

**Verified result (Table 2).** On LibriSpeech, baseline WER is 2.2/5.3%. The 0.5B greedy corrector gives 2.0/4.1% at 44 ms; correction-first gives 1.6/3.6% at 457 ms. Timings use one H100. Reported “0 hallucinations” means no output words absent from both hypothesis and reference; it does **not** measure critical semantic preservation. §4.3 reports training on eight 80-GB A100s for 3–5 days.

**Limits and Talkies implication.** Neither timing nor training fits the Mac constraints by inference. Specialized noise-matched models remain a candidate, but require a smaller feasibility test and intent-level safety metrics.

**Reading depth:** primary §§3–5, Table 2, compute and hallucination definitions; no reproduction.

## Cross-paper interpretation

The strongest common direction is better supervision about *when to preserve text*, paired with training errors that match deployment. Architecture, candidate constraints, and compact outputs affect the trade-off but do not remove that supervision problem. These papers do not demonstrate a model meeting Talkies' combined critical-error, correction-recall, latency, and training-memory requirements.

Before another training run, define separate labels for (a) recognition mistakes, (b) genuinely withdrawn phrases, and (c) look-alike wording that must remain. Keep real held-out corrections, hard KEEP cases, and fresh intended-text tests distinct. An ablation can then show whether the improvement comes from data curation, candidate representation, gating, or a different backbone. This is an engineering recommendation derived from the evidence above, not a published result.
