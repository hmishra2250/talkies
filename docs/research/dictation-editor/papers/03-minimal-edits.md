# Minimal edits, overcorrection, and training objectives

[Research home and reading guide](../README.md)

This chapter covers papers 17–24 of the 40-paper review. Metadata and the cited methods/results were checked against the publisher pages and full primary PDFs on 2026-12-09. These are focused technical readings of the relevant sections and tables; they are not independent reproductions. Numerical scores are the papers' own benchmark results, not predictions for Talkies. “Transfer” identifies our proposed experiment rather than a published finding.

<a id="paper-17"></a>

## 17. Alirector

[Read the archived paper](../originals/17.pdf)

**Citation.** Haihui Yang and Xiaojun Quan. *Alirector: Alignment-Enhanced Chinese Grammatical Error Corrector*. Findings of ACL, 2024. [Publisher record](https://aclanthology.org/2024.findings-acl.148/) · [PDF](https://aclanthology.org/2024.findings-acl.148.pdf). This note uses the ACL proceedings version.

**Method and evidence.** The system first produces a correction, then trains alignment teachers using the source and correction in forward/reverse configurations. Knowledge distillation transfers their information into the final corrector. Table 3, the component ablation, reports that Baichuan2-7B's F0.5 rises from 58.12 without distillation to 60.71 with full Alirector on NaCGEC-Test; on FCGEC-Dev it rises from 48.31 to 53.49. See the method's alignment/distillation subsections and Tables 2–3 for the exact configurations.

**Limits and transfer.** This is Chinese grammatical correction with a 7B model and additional training stages. It does not establish safe English retraction handling or Mac latency. The useful hypothesis for Talkies is to make an offline teacher explicitly compare heard text, Standard's draft, and a proposed deletion, then distill that comparison into a small selector. Treating alignment as a preservation signal requires a fresh controlled test; the paper's aggregate correction score does not certify preservation of names, numbers, or negation.

<a id="paper-18"></a>

## 18. Edit-wise preference optimization

[Read the archived paper](../originals/18.pdf)

**Citation.** Jiehao Liang, Haihui Yang, Shiping Gao, and Xiaojun Quan. *Edit-Wise Preference Optimization for Grammatical Error Correction*. COLING, 2025. [Publisher record](https://aclanthology.org/2025.coling-main.229/) · [PDF](https://aclanthology.org/2025.coling-main.229.pdf). Proceedings version.

**Method and evidence.** EPO starts with supervised fine-tuning, samples alternatives, and weights preference learning around edit spans and the token where alternatives diverge. Table 2 reports Mistral-7B BEA-test F0.5 of 73.37 for SFT and 75.91 for EPO; precision rises from 74.55 to 78.16, while recall falls from 69.01 to 68.07. Table 6 makes the tradeoff explicit for Llama2-7B: overcorrections fall from 1,441 to 1,111, but undercorrections rise from 1,918 to 1,945. Ordinary DPO gives 1,450/1,899. Table 5 also warns that using the original source indiscriminately as the rejected answer can induce overcorrection.

**Limits and transfer.** The demonstrated models are much larger than Talkies' selector. Preference optimization improves an average tradeoff, not a zero-harm guarantee. A relevant experiment would compare correct retraction spans against partial deletions and unsupported deletions, with KEEP explicitly preferred on correct inputs. Compare against ordinary supervised ranking and ordinary DPO at equal data exposure before crediting edit weighting.

<a id="paper-19"></a>

## 19. Minimal-edit adaptation with a preservation finish

[Read the archived paper](../originals/19.pdf)

**Citation.** Ryszard Staruch, Filip Graliński, and Daniel Dzienisiewicz. *Adapting LLMs for Minimal-edit Grammatical Error Correction*. BEA workshop, 2025, pp. 118–128. [Publisher record](https://aclanthology.org/2025.bea-1.9/) · [PDF](https://aclanthology.org/2025.bea-1.9.pdf). Proceedings version.

**Method and evidence.** The paper investigates fine-tuning data and schedules for minimal editing, including a final low-learning-rate stage using correctly written examples. Table 7 compares Gemma2-9B “Augmentation” with “Training-Schedule” on BEA-test: precision/recall/F0.5 changes from 74.86/71.35/74.13 to 79.87/68.90/77.41. These named configurations should not be read as an isolated finishing-stage ablation. Table 6 contains the learning-rate sensitivity analysis. The result is chiefly a precision improvement accompanied by lost recall; it should not be described as uniformly improving correction ability.

**Limits and transfer.** These are 9B/27B text correction models, not a measured 100 ms local selector. Correct-only finishing may teach excessive abstention when retractions are rare. For Talkies, test a short, low-rate preservation phase after retraction training, using separate checkpoints and matched total training exposure. Report correction recall alongside harms and KEEP frequency. This directly addresses over-editing, but must not hide the selector's existing difficulty finding the complete withdrawn phrase.

<a id="paper-20"></a>

## 20. PoCO: learning to undo overcorrection

[Read the archived paper](../originals/20.pdf)

**Citation.** Taehee Park, Heejin Do, and Gary Geunbae Lee. *Leveraging What's Overfixed: Post-Correction via LLM Grammatical Error Overcorrection*. EMNLP, 2025. [Publisher record](https://aclanthology.org/2025.emnlp-main.1431/) · [PDF](https://aclanthology.org/2025.emnlp-main.1431.pdf). Proceedings version; the PDF gives the third author's fuller name, while the publisher page abbreviates it.

**Method and evidence.** PoCO uses an aggressive LLM correction as an intermediate candidate and trains a postcorrector to recover appropriate corrections while undoing unsupported changes. Table 4 compares target construction. For PoCO-large on BEA-test, recovered targets change precision/recall/F0.5 from the gold-target setting's 73.9/69.7/73.0 to 78.2/63.4/74.7. Mixing target types reaches F0.5 75.7. The target-design ablation matters: increased preservation is accompanied by reduced recall.

**Limits and transfer.** The published pipeline has two correction stages, which adds inference work. It provides no evidence that such a pipeline meets Talkies' latency budget. The transferable component is offline data construction: retain the harmful outputs from earlier runs, annotate which original words must be restored, and train against those concrete errors. This can improve hard negatives without placing another generative model in the live path. It remains necessary to separate grammatical overcorrection from genuine spoken retraction.

<a id="paper-21"></a>

## 21. EARM: reward the edited tokens

[Read the archived paper](../originals/21.pdf)

**Citation.** Yilin Li and Xiaojun Wan. *Edit-Aware Reward Modeling for Chinese Grammatical Error Correction*. ACL, 2026. [Publisher record](https://aclanthology.org/2026.acl-long.1900/) · [PDF](https://aclanthology.org/2026.acl-long.1900.pdf). Proceedings version.

**Method and evidence.** EARM combines sentence-level preference rewards with weighted token-level signals around edits, then uses GRPO. The paper uses Qwen2.5-7B and approximately 180,000 preference pairs. Table 2's FCGEC single-output comparison changes rule-based-reward GRPO's precision/recall/F0.5 from 60.68/46.95/57.33 to 68.98/42.39/61.29 with EARM. Table 6's preference-ranking accuracy is 75.69% for the sentence reward model and 81.33% for EARM. Importantly, Table 4's uniformly weighted token loss scores 56.89 F0.5, below the sentence-only configuration's 57.32 in Table 3; the weighted full variant reaches 58.61.

**Limits and transfer.** Chinese 7B-model RL and a large preference corpus do not establish a practical Mac training recipe. The ablation rules out “add token loss” as a sufficient recommendation. A lower-cost Talkies experiment would first rank complete correct deletion spans against partial/wrong spans, weighting the annotated withdrawn phrase. Only a demonstrated supervised-ranking improvement would justify testing more expensive reward learning.

<a id="paper-22"></a>

## 22. CSRP: efficiency-aware correction rewards

[Read the archived paper](../originals/22.pdf)

**Citation.** Wei Tian, Yuhao Zhou, and Man Lan. *CSRP: Chain-of-Thought Reasoning for Chinese Text Correction via Reinforcement Learning with Efficiency-Aware Rewards*. ACL, 2026. [Publisher record](https://aclanthology.org/2026.acl-long.1733/) · [PDF](https://aclanthology.org/2026.acl-long.1733.pdf). Proceedings version.

**Method and evidence.** CSRP combines continued pretraining, teacher-distilled diagnostic rationales, and GRPO rewarding correction improvement relative to edits. Its 4B model uses 5.9 million continued-pretraining samples. The most useful control is Table 4's “CPT + SFT (w/ RL data),” which exposes the supervised comparator to all the data. On NACGEC, full CSRP changes precision/recall/F0.5 from 52.20/36.00/47.21 to 57.17/35.60/50.99. Thus the RL-stage result is not explained solely by access to its extra examples. The limitations section reports that reducing rollouts from eight to four cuts sampling cost by 50% with F0.5 changing from 50.99 to 50.61.

**Limits and transfer.** Training scale, multiple rollouts, and generated reasoning exceed the existing selector's simple budget. No quoted result proves 100 ms inference. For Talkies, first test an explicit loss penalizing unsupported edits against matched-data SFT. Distilled reasoning could help offline labels; it need not be generated during dictation.

<a id="paper-23"></a>

## 23. Context windows and batched editing prompts

[Read the archived paper](../originals/23.pdf)

**Citation.** Kateryna Karpo and Artem Chernodub. *Larger Context Window, Fewer Overcorrections: Optimizing Prompts and Batching for Minimal-Edit Grammatical Error Correction*. Findings of EMNLP, 2026. [Publisher record](https://aclanthology.org/2026.findings-emnlp.1049/) · [PDF](https://aclanthology.org/2026.findings-emnlp.1049.pdf). Proceedings version.

**Method and evidence.** The study combines error-taxonomy instructions, demonstrations, prompt optimization, and batches ranging from one to 120 sentences. Table 3 reports Gemini 3.1 Pro BEA-test F0.5 of 56.45 with the vanilla setup, 72.87 with taxonomy/few-shot/batch-15 prompting, and 78.32 with the optimized setup. These comparisons change multiple components, so the whole improvement cannot be attributed to batching. The appendix's batch-size sweep is the place to inspect the precision/recall tradeoff for each model; increased preservation is not equivalent to improved recall.

**Limits and transfer.** Large-model batched editing differs from a single, short live dictation. The suggested attention mechanism is a hypothesis, not a verified causal explanation. This paper most directly informs an offline teacher-labeling protocol: batch examples under an explicit minimal-edit policy, then audit retractions and look-alikes separately. Do not assume a batch-level gain transfers to the small deployed model without checking its independently labeled outputs.

<a id="paper-24"></a>

## 24. Prompting open and commercial models

[Read the archived paper](../originals/24.pdf)

**Citation.** Christopher Davis, Andrew Caines, Øistein E. Andersen, Shiva Taslimipoor, Helen Yannakoudakis, Zheng Yuan, Christopher Bryant, Marek Rei, and Paula Buttery. *Prompting open-source and commercial language models for grammatical error correction of English learner text*. Findings of ACL, 2024. [Publisher record](https://aclanthology.org/2024.findings-acl.711/) · [PDF](https://aclanthology.org/2024.findings-acl.711.pdf). Proceedings version.

**Method and evidence.** Sections 4–5 and Tables 2–3 compare retained zero-shot prompts and one-to-four demonstrations across English learner benchmarks. The evaluation includes 1,312 CoNLL-2014 test sentences, 2,695 FCE test sentences, 747 JFLEG test sentences, and 4,384 W&I development sentences. Few-shot prompting does not consistently improve performance. Specialized fine-tuned correction systems remain stronger on minimal-edit CoNLL/FCE evaluation, while prompted models are relatively stronger on fluency-oriented JFLEG evaluation.

**Limits and transfer.** Model versions are from the earlier experimental period; this is evidence about evaluation and prompting, not a current model leaderboard. Some GPT-4 comparisons are limited by the study's budget. For Talkies, the durable lesson is that teacher quality depends on the editorial task and reference policy. More demonstrations alone do not establish better labels. Audit teacher outputs against the intended “preserve unless retracted” policy before treating grammatical polish as training truth.

## Implications for the next training design

Our inference from these papers is to prioritize labels and objectives before adopting a larger training stack. A bounded next comparison can test complete-span supervision, hard negatives from actual harmful edits, and a low-rate preservation finish. Keep the selector architecture, held-out data, and training exposure controlled. Preference/RL methods are later options if the simpler comparison demonstrates that the labels and span representation are sound.

None of these papers demonstrates zero critical errors for English dictation retractions under Talkies' memory and latency limits. F0.5 favors precision but does not substitute for the existing critical-error, correct-text preservation, correction recall, and latency measurements. [Return to the research home](../README.md) for the archive's shared evaluation and proposed experiments.
