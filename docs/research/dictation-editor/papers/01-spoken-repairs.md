# Spoken repairs, disfluencies, and intended speech

[Back to research guide](../README.md)

These are papers 01–08 in the archive's fixed numbering. Primary methods and the result locations named below were checked on 2026-12-09. Numbers are author-reported results, not reproduced experiments. Reading depth is methods plus relevant tables and limitations; this does not claim exhaustive reading of every appendix. Each Talkies implication is our proposed transfer, rather than a result demonstrated by the paper.

<a id="paper-01"></a>

## 01. DACL

[Read the archived paper](../originals/01.pdf)

**Identity.** Rohan Chaudhury, Maria Teleki, Xiangjue Dong, and James Caverlee. *DACL: Disfluency Augmented Curriculum Learning for Fluent Text Generation*. LREC-COLING 2024, published proceedings. [Primary record and PDF](https://aclanthology.org/2024.lrec-main.385/).

**Method and evidence.** The authors progressively increase synthetic disfluency difficulty before Switchboard fine-tuning, using T5-base and a longest-common-subsequence output filter. Table 4 reports word-based precision/recall/F1: ordinary Switchboard fine-tuning **93.57/83.66/88.34**; Spotify DACL plus 14 fine-tuning epochs **97.10/84.75/90.50**. The paper's 66-epoch “Overfit” checkpoint reaches **96.10/90.25/93.08**. Thus 90.50 is not the highest F1 in that table, and higher F1 trades away some precision.

**Boundary.** Word-level detection and overlap scores do not establish preservation of names, negation, or corrections. Synthetic corruptions need not represent genuine withdrawn facts. Comparing the whole curriculum with ordinary fine-tuning also changes data and training exposure; use the paper's curriculum ablations before attributing the entire gain to ordering.

**Talkies implication.** Test controlled difficulty stages and retain a precision–recall checkpoint frontier. Do not select solely by aggregate loss or F1. Inspection covered curriculum construction, filtering, and Tables 2, 4–5; no local replication.

<a id="paper-02"></a>

## 02. FluencyBank Timestamped

[Read the archived paper](../originals/02.pdf)

**Identity.** Amrit Romana, Minxue Niu, Matthew Perez, and Emily Mower Provost. *FluencyBank Timestamped: An Updated Data Set for Disfluency Detection and Automatic Intended Speech Recognition*. JSLHR **67(11), 4203–4215**, 2024; online October 8, November issue. [Primary full text](https://pmc.ncbi.nlm.nih.gov/articles/PMC12379651/), [DOI](https://doi.org/10.1044/2024_JSLHR-24-00070).

**Method and evidence.** Updated word timings and disfluency annotations cover **3,430 segments, 5.3 hours, 37 participants** who stutter. A BERT detector trained on Switchboard is evaluated without adaptation to this domain. Table 4 reports weighted disfluency F1 **0.85 on Switchboard versus 0.76 on FluencyBank Timestamped**; revision recall is **0.68 versus 0.62**. These are averages over repeated runs, not probabilities that an entire edited sentence is safe.

**Boundary.** This is a clinical speech dataset, not a personalized dictation benchmark. Intended-speech transcription removes annotated disfluencies; an application's desired wording still needs separate judgment. Text and audio detection benchmarks are different tasks.

**Talkies implication.** Preserve word timestamps and repair types, and evaluate repetition, revision, filler, and partial-word slices independently. Use the dataset for robustness checks subject to its access/license conditions. Inspection covered dataset construction, benchmark setup, and text-detector Table 4; no reproduction.

<a id="paper-03"></a>

## 03. Augmenting ASR with disfluency detection

[Read the archived paper](../originals/03.pdf)

**Identity.** Robin Amann, Zhaolin Li, Barbara Bruno, and Jan Niehues. *Augmenting Automatic Speech Recognition Models with Disfluency Detection*. Inspected **arXiv:2409.10177v1, September 16, 2024**, a preprint version. [Primary versioned text](https://arxiv.org/html/2409.10177v1).

**Method and evidence.** Modified CTC forced alignment exposes gaps between transcribed words; a trained wav2vec2 classifier distinguishes speech-containing gaps from silence. Across **121,738 untranscribed words**, alignment alone covers **81.69%**, versus **46.10%** for ordinary CTC (§4.4). The gap classifier has **80.07% F1** (§4.5). The complete pipeline detects **15,478/20,880 missed words, 74.13%**, in its final evaluation (§4.6/Table 5).

**Boundary.** Alignment coverage, classifier F1, and complete-pipeline detection use different denominators. Gap detection does not itself recover the correct missing words. “Inference-only” augmentation means the ASR need not be fine-tuned; the gap classifier is trained. Detected gaps can also include already transcribed material, risking duplication on re-transcription.

**Talkies implication.** Audit whether ASR has already omitted repair cues before blaming the editor. Keep raw audio/timing evidence locally for that audit; an audio fallback needs its own latency and duplication tests. Inspection covered alignment, classifier setup, and §§4.4–4.6.

<a id="paper-04"></a>

## 04. Portuguese LLM disfluency removal

[Read the archived paper](../originals/04.pdf)

**Identity.** Pedro L. S. de Lima and Cláudio E. C. Campelo. *Disfluency Detection and Removal in Speech Transcriptions via Large Language Models*. STIL 2024, published proceedings. [Primary record and PDF](https://aclanthology.org/2024.stil-1.16/).

**Method and evidence.** Prompted LLMs edit Portuguese debate transcripts. The corpus contains **114 minutes** across four debate sessions. In Group 14, described by the authors as the most disfluent group, GPT-4o few-shot prompting removes **67.19%** of annotated disfluencies with **96.83% Levenshtein similarity to the input** (Table 4). Chain-of-thought prompting yields **68.75%** removal and **97.85%** similarity (Table 5). Few-shot results differ substantially across groups: Group 8 removal is **48.15%** (Table 6).

**Boundary.** Similarity to the input measures how much text remains; it does not prove semantic preservation or correctness against a desired final transcript. Reported tens-of-seconds group processing times are not short-sentence Mac p95 latency. Group-level prompting results are not evidence that a small fine-tuned model will inherit the same behavior.

**Talkies implication.** Use teacher outputs as proposals requiring audit. Track successful removals and unintended edits separately, including on low-disfluency inputs. Inspection covered corpus grouping and Tables 4–8; no model calls were replicated.

<a id="paper-05"></a>

## 05. Looks can be Deceptive

[Read the archived paper](../originals/05.pdf)

**Identity.** Arif A. Ahmad, Khyathi Gayathri Mothika, and Pushpak Bhattacharyya. *Looks can be Deceptive: Distinguishing Repetition Disfluency from Reduplication*. COLING 2025, published proceedings. [Primary record and PDF](https://aclanthology.org/2025.coling-main.15/).

**Method and evidence.** IndicRedRep distinguishes intentional reduplication from disfluent repetition in Hindi, Telugu, and Marathi. Models receive reparandum–interregnum–repair (RiR) structural information. Table 4's controlled mBERT comparison raises overall macro F1 from **78.33→80.74**, **75.91→78.48**, and **77.14→79.78**, respectively. The table reports five-run averages; Appendices A's Tables 6–8 break down classes.

**Boundary.** These are word-level classification results on three Indic languages, not English deletion safety or end-to-end dictation latency. An adjacent repeated sequence can be intentional. Structural annotations add information, so gains should not be read as a free benefit from merely changing the loss.

**Talkies implication.** Label the withdrawn span, cue, and replacement explicitly, while including matched examples of intentional repetition and emphasis. Prefer a controlled ablation with identical underlying examples, comparing labels with and without repair structure. Inspection covered dataset construction, RiR usage, Table 4, and Appendix A; English transfer remains untested.

<a id="paper-06"></a>

## 06. Mind the Pause

[Read the archived paper](../originals/06.pdf)

**Identity.** Deepak Kumar, Baban Gain, and Asif Ekbal. *Mind the Pause: Disfluency-Aware Objective Tuning for Multilingual Speech Correction with LLMs*. ACL 2026, published proceedings. [Primary record and PDF](https://aclanthology.org/2026.acl-long.2137/).

**Method and evidence.** A MuRIL sequence tagger identifies disfluent tokens. Instruction-tuned LLMs receive these cues, with an additional objective penalizing generation of identified disfluent lexical tokens. Table 4 compares Qwen2.5-3B-Instruct without versus with this additional loss. On real ASR data, reported **TER falls 9.5→6.0 Hindi, 20.3→16.2 Bengali, 14.0→10.0 Marathi**. These are matched loss comparisons, not comparisons against an untouched base model.

**Boundary.** The tables label the metric **TER**; this archive does not relabel it “token error rate.” BLEU, chrF2, and TER are reference-based text scores and do not bound rare critical errors. Penalizing a lexical identity may also suppress a valid occurrence of the same word. Results concern three Indic languages and 3B models, without a demonstrated Talkies memory or latency fit.

**Talkies implication.** Investigate span-position-aware negative supervision as a separate experiment, with fluent contrast pairs and protected-fact tests. This adaptation is our proposal. Inspection covered the loss equations and Tables 3–4; no implementation reproduction.

<a id="paper-07"></a>

## 07. PACER

[Read the archived paper](../originals/07.pdf)

**Identity.** Zijie Zeng et al. *Self-Corrected Speech Reasoning: Diagnosing and Improving Condition Updating via PACER*. EMNLP 2026, published proceedings. [Primary record and PDF](https://aclanthology.org/2026.emnlp-main.1313/).

**Method and evidence.** SCURBench contains **13,295 Chinese speech-reasoning examples**, including a **2,490-example test split**. PACER adapts Qwen2.5-Omni-7B with structured GRPO rewards and speech-evidence contrast. Table 4 reports overall error **27.91%→16.79%**, and condition-related error divided by all examples **14.46%→4.70%**, versus no training. Crucially, SFT-only improves condition adoption **83.46%→92.90%** while worsening overall error **27.91%→33.37%**.

**Boundary.** Adoption, correct recognition, and successful reasoning are distinct outcomes. These are controlled Chinese reasoning tasks, not final-transcript editing. A 7B multimodal reinforcement-learning setup is not evidence of feasibility under Talkies' local training budget. Judge-based rewards require their own error audit.

**Talkies implication.** Supervise which fact was withdrawn and which remains valid, and measure both adoption and total harm. Do not treat better cue handling as sufficient evidence of better user output. Inspection covered benchmark splits, reward design, Table 4, and ablations; no RL reproduction.

<a id="paper-08"></a>

## 08. Swedish RaPID ASR study

[Read the archived paper](../originals/08.pdf)

**Identity.** Dimitrios Kokkinakis, Herbert Lange, and Ricardo Muñoz Sánchez. *Disfluencies and ASR Performance on Swedish Spontaneous Speech from the ‘Trip to Stockholm’ Discourse Narrative Task*. RaPID workshop at LREC 2026, published proceedings. [Primary record and PDF](https://aclanthology.org/2026.rapid-1.3/).

**Method and evidence.** Approximately **80 minutes from 30 older participants** are transcribed with Whisper variants and temperature settings. Table 2 gives OpenAI Whisper large WER **67.4% at temperature 0**, versus medium **20.2%** at the same setting. The paper identifies a reproducible repetition outlier in large-model output. Swedish KB-Whisper large obtains **14.7% WER at temperature 0.5**. Hardware is an RTX 3060 server, not a Mac.

**Boundary.** Model family, language adaptation, size, decoding, and outliers interact. This does not establish that larger models are generally worse. The small clinical narrative sample is exploratory; the authors do not claim inferential statistical significance. No direct conclusion follows about Talkies' ASR model.

**Talkies implication.** Test decoding and language/domain fit alongside model size, retain per-utterance outliers, and inspect repetition failures. Separate ASR omissions from editor harms. Inspection covered sample description, decoding setup, Table 2, and discussion; no transcription runs replicated.
