# Efficient encoders, distillation, and abstention

[Return to the research guide](../README.md).

These eight papers address model architecture, training signals, and deciding when to keep an existing answer. They provide possible components for Talkies. None evaluates its complete task of repairing spoken retractions while preserving every intended fact within 100 ms on this Mac.

Checked on 2026-12-09. Review depth is the primary method, cited experiment or theorem, and relevant limitations in each paper. This is a targeted technical review, not a claim that every appendix proof or implementation was reproduced. Numerical results below are the authors' measurements. No paper figures are copied here.

<a id="paper-33"></a>

## 33. ModernBERT

[Read the archived paper](../originals/33.pdf)

- **Identity.** Benjamin Warner et al. *Smarter, Better, Faster, Longer: A Modern Bidirectional Encoder for Fast, Memory Efficient, and Long Context Finetuning and Inference*. ACL 2025, following the 2024 preprint. [Proceedings and authors](https://aclanthology.org/2025.acl-long.127/), [reviewed proceedings PDF](https://aclanthology.org/2025.acl-long.127.pdf).
- **Method.** An encoder family using rotary positions, alternating local and global attention, and unpadding. The 149M base model supports 8,192 tokens. A small classification or span head could score edits in one forward pass.
- **Measured comparison.** Section 4 and Table 2 benchmark four synthetic sets of 8,192 documents on one RTX 4090, averaging ten runs. Fixed lengths are 512 and 8,192 tokens, with variable-length sets centered on 256 and 4,096. The base model processes long documents 2.65 times faster than the next encoder. Original BERT and RoBERTa remain faster on fixed short inputs. Appendix F reports runtimes and dataset details.
- **Talkies implication and limit.** Worth benchmarking as an encoder baseline. These are throughput measurements over document workloads, not Mac batch-one latency or a demonstrated improvement in deletion accuracy. Parameter count and long-context speed do not establish the 100 ms requirement.

<a id="paper-34"></a>

## 34. NeoBERT

[Read the archived paper](../originals/34.pdf)

- **Identity.** Lola Le Breton et al. *NeoBERT: A Next-Generation BERT*. TMLR, May 2025, as dated on the first page of the journal PDF. The [bibliographic record](https://mlanthology.org/tmlr/2025/breton2025tmlr-neobert/) independently identifies the venue and year. [Published record](https://openreview.net/forum?id=TJRyDi7mwH), [published PDF](https://openreview.net/pdf/32bef62940154817dfd3cf714a9ad0e3e9ce9331.pdf), [reviewed arXiv v2, 6 June 2025](https://arxiv.org/html/2502.19587v2). The arXiv metadata still says submitted to TMLR.
- **Method.** A 250M encoder with a deep, narrow architecture, modern normalization and activations, and 4,096-token context. Pretraining and common downstream evaluation receive substantial attention.
- **Measured comparison.** Section 5.4 and Figure 3 use synthetic sequences of 512–8,192 tokens. Batch sizes range from one to 512 or out-of-memory. The reported value is the highest throughput over 100 steps on one A100. At 4,096 tokens it is 46.7% faster than ModernBERT-base. BERT and RoBERTa are most efficient through 512 tokens.
- **Talkies implication and limit.** Include only if local short-input measurements justify its extra parameters. The published-venue metadata was independently checked, while this review's method and speed details were read from arXiv v2. No Mac p95 or repair-task result is established.

<a id="paper-35"></a>

## 35. GLiNER

[Read the archived paper](../originals/35.pdf)

- **Identity.** Urchade Zaratiana et al. *GLiNER: Generalist Model for Named Entity Recognition using Bidirectional Transformer*. NAACL 2024, with an earlier 2023 preprint. [Proceedings](https://aclanthology.org/2024.naacl-long.300/), [reviewed proceedings PDF](https://aclanthology.org/2024.naacl-long.300.pdf).
- **Method.** A bidirectional encoder represents candidate spans and textual entity labels, then scores their compatibility in parallel. It trains on synthetic entity annotations with positive and negative label examples. Sections 2–3 describe the representation, loss, and training.
- **Measured comparison.** Table 1 reports average zero-shot F1 over seven out-of-domain NER datasets. GLiNER-S, M, and L score 52.7, 55.4, and 60.9 with approximately 50M, 90M, and 0.3B parameters. UniNER-13B scores 55.6. This particular benchmark supports compact span prediction, while Table 2 shows substantial variation across other domains.
- **Talkies implication and limit.** Candidate deletion spans can borrow the span-scoring pattern. Named entity extraction does not identify whether a speaker withdrew an assertion. Entity preservation also needs context because a corrected name may intentionally disappear. The paper's prediction threshold is not a calibrated bound on harmful edits. It provides no Talkies latency result.

<a id="paper-36"></a>

## 36. GLiNER2

[Read the archived paper](../originals/36.pdf)

- **Identity.** Urchade Zaratiana et al., EMNLP 2025 System Demonstrations. The [proceedings record](https://aclanthology.org/2025.emnlp-demos.10/) uses *GLiNER2: Schema-Driven Multi-Task Learning for Structured Information Extraction*. The [reviewed proceedings PDF](https://aclanthology.org/2025.emnlp-demos.10.pdf) prints *GLiNER2: An Efficient Multi-Task Information Extraction System with Schema-Driven Interface*. Both identify the same proceedings item.
- **Method.** A 205M bidirectional model extends span extraction to schema-driven entity extraction, classification, and structured records. The schema is encoded with the text.
- **Measured comparison.** Table 4 reports classification latency for 5, 10, 20, and 50 labels. GLiNER2 takes 130, 132, 163, and 208 ms. GLiClass takes 137, 131, 140, and 190 ms. Local models run on CPU, while GPT-4o uses an API. The reported section does not specify a CPU model, batch size, or p95. Table 3 CrossNER mean F1 is .590, compared with .615 for GLiNER-M and .599 for GPT-4o.
- **Talkies implication and limit.** Useful evidence for a shared encoder with structured heads. More task coverage does not imply better retraction detection. Its published latency numbers already exceed 100 ms and cannot be transferred to this Mac.

<a id="paper-37"></a>

## 37. Advantage-Guided Distillation

[Read the archived paper](../originals/37.pdf)

- **Identity.** Shiping Gao et al. *Advantage-Guided Distillation for Preference Alignment in Small Language Models*. ICLR 2025. [Reviewed conference PDF](https://proceedings.iclr.cc/paper_files/paper/2025/file/2f891d026c7ba978168621842bc6fe73-Paper-Conference.pdf).
- **Method.** DCKD matches teacher token distributions on preferred and dispreferred responses. ADPA derives fine-grained guidance from the difference between a preference-aligned teacher and its reference model. ADPA+ starts from a DCKD-initialized student. Sections 3–4 specify objectives and experiments.
- **Measured comparison.** Figure 1 compares MT-Bench changes from supervised fine-tuning. For Danube3-500M, DPO changes the score by −0.02 while ADPA+ adds 0.21. For Danube2-1.8B, the changes are +0.07 and +0.60. These results show that one preference objective can behave differently across student sizes.
- **Talkies implication and limit.** Supports testing richer teacher signals after training examples represent genuine retractions and hard keep cases. This is general instruction alignment, with no measured guarantee for critical facts or deletion spans. Exact reproduction needs token distributions from the relevant teacher and reference models. Saved text corrections from a closed API do not supply those distributions. Benchmark gains cannot establish that a new loss fixes Run 8's data problem.

<a id="paper-38"></a>

## 38. Conformal Risk Control

[Read the archived paper](../originals/38.pdf)

- **Identity.** Anastasios N. Angelopoulos et al. *Conformal Risk Control*. ICLR 2024. [Reviewed conference PDF](https://proceedings.iclr.cc/paper_files/paper/2024/file/f3549ef9b5ff520a7e41ff3cc306ab2b-Paper-Conference.pdf).
- **Method and guarantee.** Section 1.1, Equation 4, and Theorem 1 calibrate a parameter for a bounded, right-continuous loss that is non-increasing as the rule becomes more conservative. Exchangeability and an attainable safe endpoint are required. The result controls expected loss on the next example, averaging over calibration and test randomness.
- **Measured comparison.** Appendix B and Figure 5 compare calibration with RCPS/Learn Then Test on polyp segmentation at target risk .1 and calibration sizes 25–300. The reported expected-risk gap is 50% closer to target than Baseline 1. Its calibration computation is 14 times faster. Baseline 1 uses confidence parameter .5 and is not itself valid expectation control, an essential comparison caveat.
- **Talkies implication and limit.** Could calibrate an abstention rule after defining the loss and proving the required monotonicity. Conditional harm among accepted edits can be non-monotone, so the basic theorem does not automatically apply. Expected-risk control supplies no zero-harm guarantee for every future dictation. Application latency and calibration computation are separate costs.

<a id="paper-39"></a>

## 39. Selective Generation

[Read the archived paper](../originals/39.pdf)

- **Identity.** Minjae Lee and Kyungmin Kim, equal first authors, et al. *Selective Generation for Controllable Language Models*. NeurIPS 2024. [Reviewed conference PDF](https://proceedings.neurips.cc/paper_files/paper/2024/file/5a6815122f533193a022cbc41786c1cc-Paper-Conference.pdf).
- **Method.** Select or abstain using scores for semantic entailment. SGenSup uses entailment labels. SGenSemi combines labeled and unlabeled examples with certified pseudo-labeling. Section 2 defines entailment-based false discovery rate, FDR-E. Guarantees depend on independent, identically distributed learning and test samples and the specified statistical bounds.
- **Measured comparison.** Section 5 compares accepted-output fractions when satisfying the requested FDR-E bound. Fully supervised methods achieve .7535 for GPT-3.5 and .2959 for Alpaca-7B. SGenSemi uses 75% of labeled examples plus unlabeled data and achieves .7334 and .3173. These are acceptance fractions, not word accuracy or speed. Experiments normally target risk .25 with failure probability .02.
- **Talkies implication and limit.** Useful precedent for learning a separate accept-or-keep decision and reporting coverage against harm. Its entailment labels do not define faithful dictation repair. A shortened sentence can preserve one entailed statement while losing another intended fact. Local harm labels and fresh calibration data remain necessary. Its nonzero risk targets do not satisfy a zero-critical-mistake requirement.

<a id="paper-40"></a>

## 40. Conformal Language Modeling

[Read the archived paper](../originals/40.pdf)

- **Identity.** Victor Quach et al. *Conformal Language Modeling*. ICLR 2024, following a 2023 preprint. [Reviewed arXiv v2, 1 June 2024](https://arxiv.org/html/2306.10193v2), [PDF](https://arxiv.org/pdf/2306.10193v2).
- **Method and guarantee.** Calibrate sampling and rejection so a response set contains at least one acceptable answer with specified coverage. Equation 1 distinguishes calibration confidence from test coverage under i.i.d. prompts and admission functions. Section 4.4 separately treats selection of answer components.
- **Measured comparison.** Section 5 and Figure 2 compare candidate-set rules on radiology, summarization, and question answering. In TriviaQA, the area under the expected-set-size curve for likelihood-based MAX and SUM rules is less than half that of FIRST-K. This measures candidate-set efficiency across risk levels, not a twofold improvement in inference latency.
- **Talkies implication and limit.** Clarifies how to separate calibration uncertainty from application error. A set containing one acceptable response does not guarantee that any particular selected response is correct. Multiple sampled answers and admission labels carry costs unsuitable for assuming a 100 ms dictation path. A one-pass selector would require a separately justified calibration procedure and an appropriate faithfulness definition.

## How these components fit

```mermaid
flowchart LR
    A[Heard words and Standard draft] --> B[Compact encoder scores candidate edits]
    B --> C[Accept or keep decision]
    C --> D[Standard text or accepted edit]
    E[Reviewed keep and correction examples] --> B
    F[Fresh calibration examples and defined harm labels] --> C
```

This is an original transfer sketch, not a published architecture. ModernBERT, NeoBERT, and GLiNER motivate the scoring component. ADPA suggests an optional training-signal experiment. The three calibration papers motivate careful abstention evaluation. None establishes that combining these pieces will pass Talkies' gates. Data coverage, local latency, and fresh end-to-end evaluation must supply that evidence.
