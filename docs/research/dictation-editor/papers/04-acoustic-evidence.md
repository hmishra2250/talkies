# Acoustic evidence, confidence, and hallucination control

[Back to the research guide](../README.md)

These notes cover papers 25–32 of the 40-paper review. Primary methods and the cited result tables were checked on **2026-12-09**. “Checked” means targeted reading of those sections, results, and limitations. It does not mean an independent replication. Conference status is separated from arXiv posting status. Proposed Talkies applications are our interpretation and require local experiments.

The shared question is whether the editor lacks evidence needed to distinguish a real correction from valid wording. Audio, uncertainty, and preservation examples are different interventions. None of these papers establishes zero critical errors or a 100 ms local editing pipeline for Talkies.

<a id="paper-25"></a>

## 25. Careless Whisper

[Read the archived paper](../originals/25.pdf)

**Paper.** *Careless Whisper: Speech-to-Text Hallucination Harms*. Allison Koenecke, Anna Seo Gyeong Choi, Katelyn X. Mei, Hilke Schellmann, Mona Sloane. Peer-reviewed FAccT 2024, June 3–6. [DOI](https://doi.org/10.1145/3630106.3658996), [primary PDF](https://talkbank.org/aphasia/publications/2024/Koenecke24.pdf).

**Evidence checked.** Sections 2–4 describe 13,140 English AphasiaBank segments, aphasia and control groups, and Whisper API calls in April/May 2023. Comparing repeated outputs flagged candidates for manual listening. Review confirmed 187 affected segments, about 1.4%. Across the hallucinated transcriptions, 38% contained explicit harms. Longer nonvocal durations were associated with hallucination. This is an observational audit, with no proposed training cure.

**Limits.** The repeated-output detection can miss consistently repeated hallucinations. The API/model vintage and clinical speech population prevent assigning this rate to current Whisper, Parakeet, or Talkies users. The paper also retests affected clips in December 2023, finding fewer failures.

**Talkies transfer.** Preserve a separate evaluation slice for pauses, background noise, and hesitant speech. Confirm fabricated content against audio. Treat fluent output as insufficient evidence of faithfulness. The paper supports measuring source fidelity, without proving a particular editor architecture.

<a id="paper-26"></a>

## 26. ClozeGER

[Read the archived paper](../originals/26.pdf)

**Paper.** *Listen Again and Choose the Right Answer: A New Paradigm for Automatic Speech Recognition with Large Language Models*. Yuchen Hu, Chen Chen, Chengwei Qin, Qiushi Zhu, Eng Siong Chng, Ruizhe Li. Peer-reviewed Findings ACL 2024, August, pp. 666–679. [Record and PDF](https://aclanthology.org/2024.findings-acl.37/).

**Evidence checked.** Sections 3–4 and Tables 1, 4–6. ClozeGER turns disagreements among five ASR hypotheses into blanks with candidate answers. SpeechGPT receives the audio, and inference includes option-logit calibration and final correction. HyPoradise supplies over 332,000 hypothesis/reference pairs. On English Switchboard, Table 1 reports WER 14.8% for text-only GER, 14.3% with speech, and 13.3% for full ClozeGER, against 16.4% ASR. Uncalibrated ClozeGER scores 15.8%, showing that format alone is insufficient.

**Limits.** This is a trained, multistage, audio-and-N-best system. Aggregate WER does not establish critical-word preservation. It provides no evidence for Talkies' Mac latency budget. Tables include other English domains, with differing gains.

**Talkies transfer.** Test candidate-span selection using the original utterance and draft. Ablate audio, candidate construction, and calibration separately. Hearing the original text and receiving the audio are distinct conditions. Budget audio encoding and candidate generation in latency measurements.

<a id="paper-27"></a>

## 27. Calm-Whisper

[Read the archived paper](../originals/27.pdf)

**Paper.** *Calm-Whisper: Reduce Whisper Hallucination On Non-Speech By Calming Crazy Heads Down*. Yingzhi Wang, Anas Alhmoud, Saad Alsahly, Muhammad Alqurishi, Mirco Ravanelli. Peer-reviewed Interspeech 2025, August 17–21. [Record](https://www.isca-archive.org/interspeech_2025/wang25b_interspeech.html), [primary PDF](https://www.isca-archive.org/interspeech_2025/wang25b_interspeech.pdf).

**Evidence checked.** Sections 3–4, Tables 2–3. Head masking identifies three of twenty decoder self-attention heads with strong influence on non-speech emissions. Those heads are fine-tuned on non-speech with empty labels. Five epochs reduce UrbanSound8K hallucination from 99.97% to 15.51%. English LibriSpeech WER changes from 2.12% to 2.19% on clean and 4.07% to 4.13% on other. Training the entire decoder gives nearly zero emissions but 100% speech WER.

**Limits.** The hallucination metric is any nonempty output on non-speech clips. It differs from errors on spoken corrections. The English preservation benchmark is limited, and parameters selected in Whisper do not transfer directly to Parakeet or a text selector.

**Talkies transfer.** This demonstrates how trainable-module choice changes preservation. Compare narrowly scoped adapters with broader tuning under matched data and compute. Include genuine speech preservation controls whenever training the recognizer to suppress output.

<a id="paper-28"></a>

## 28. Lost in Transcription, Found in Distribution Shift

[Read the archived paper](../originals/28.pdf)

**Paper.** *Lost in Transcription, Found in Distribution Shift: Demystifying Hallucination in Speech Foundation Models*. Hanin Atwany, Abdul Waheed, Rita Singh, Monojit Choudhury, Bhiksha Raj. Peer-reviewed Findings ACL 2025, July 27–August 1, pp. 23181–23203. [Record and PDF](https://aclanthology.org/2025.findings-acl.1190/).

**Evidence checked.** Sections 3–5 introduce an LLM-based error taxonomy and hallucination error rate (HER), evaluating over twenty ASR models across domains and perturbations. Results separate hallucination from aggregate WER and report a strong association between distribution shift and HER, coefficient 0.91. Table 4 reports human–GPT raw agreement of 0.60 versus human–human 0.71. Noise, pitch shifts, and time stretching can worsen hallucination.

**Limits.** This is evaluation research with an imperfect automated judge. Correlation does not identify a training cure. Its multi-domain speech-recognition findings do not quantify a personal cleanup editor's safety, nor establish a universal hallucination threshold.

**Talkies transfer.** Report critical semantic errors and unchanged-input damage alongside WER. Stratify tests by microphone/noise, speaking style, vocabulary, and domain. Use human confirmation for serious failures. Keep a shifted holdout to detect regressions hidden by the average score.

<a id="paper-29"></a>

## 29. Confidence-Guided Error Correction

[Read the archived paper](../originals/29.pdf)

**Paper.** *Confidence-Guided Error Correction for Disordered Speech Recognition*. Abner Hernandez, Tomás Arias-Vergara, Andreas Maier, Paula Andrea Pérez-Toro. arXiv **2509.25048v1**, September 29, 2025. Preprint submitted to ICASSP, with acceptance unverified. [Versioned primary text](https://arxiv.org/html/2509.25048v1).

**Evidence checked.** Sections 3–4, Tables 1–3. Word uncertainty derived from Tsallis entropy is included when fine-tuning LLaMA 3.1-8B on Parakeet outputs. On English disordered-speech TORGO, confidence-aware WER is 10.58%, versus naive correction 20.01% and original ASR 10.83%. Thus the headline 47% relative gain is against a damaging corrector. Improvement over original ASR is 2.3%. On SAP-unshared, naive/guided WER is 10.56%/9.48%. On SAP-shared, guidance is slightly worse, 4.69%/4.95%.

**Limits.** Entropy settings and filtering thresholds vary by dataset. Best tested thresholds are reported. High-confidence utterances still suffer harmful edits. The clinical populations and structured commands limit transfer.

**Talkies transfer.** Preserve recognizer uncertainty as a possible input feature and calibrate on separate data. Acoustic confidence estimates recognition uncertainty. They cannot establish whether a clearly recognized phrase was subsequently withdrawn. An 8B corrector also requires separate latency validation.

<a id="paper-30"></a>

## 30. Whisper SAE steering

[Read the archived paper](../originals/30.pdf)

**Paper.** *Whisper Hallucination Detection and Mitigation via Hidden Representation Steering and Sparse AutoEncoders*. Georgii Aparin, Vadim Popov, Tasnima Sadekova, Assel Yermekova. arXiv **2606.07473v1**, June 5, 2026. Preprint, peer-review status unverified. [Versioned primary text](https://arxiv.org/html/2606.07473v1).

**Evidence checked.** Sections 3–5 and Table 4. Linear classifiers use encoder activations or sparse-autoencoder latents to detect non-speech hallucination. Steering selected latents changes decoder behavior. Whisper large-v3's full non-speech hallucination rate falls from 86.88% to 27.33% with layers 26+32. English LibriSpeech clean/other WER rises from 2.11%/4.02% to 3.70%/7.58%. Chinese FLEURS CER rises from 9.29% to 59.92%. The UrbanSound-only result, 19.88%, has a different denominator.

**Limits.** The multilingual degradation materially qualifies the abstract's description of a small WER cost. Sparse-autoencoder distribution mismatch is discussed. These are Whisper-specific interventions and non-speech emissions, with no evidence for safe semantic cleanup in Parakeet.

**Talkies transfer.** Internal representations may help detect risky inputs. Treat detection and steering as separate experiments. Any intervention must preserve speech across every supported language and domain. This result supports a cautious diagnostic study, with weak grounds for adopting steering in production.

<a id="paper-31"></a>

## 31. How to Reduce Whisper Hallucination

[Read the archived paper](../originals/31.pdf)

**Paper.** *How to Reduce Whisper Hallucination*. Husein Zolkepli. arXiv **2609.32560v2**, revised October 19, 2026, first posted September 26. Preprint, peer-review status unverified. [Versioned primary text](https://arxiv.org/html/2609.32560v2).

**Evidence checked.** Sections 4–5 and 8, especially Table 16. The training pairs non-speech suppression with synthesized speech that genuinely says hallucination-prone phrases. Thirty-three matched configuration pairs isolate added synthetic positives. Adding them lowers word emission on real voice-free audio in 31 pairs and improves spoken-phrase recovery in 32. The highlighted checkpoint reduces silence hallucination 61.9%→2.4% and real voice-free word emission 99.9%→47.8%, while phrase recovery rises 69.8%→82.7%.

**Limits.** The same checkpoint raises English LibriSpeech WER 3.5%→4.1% and multilingual FLEURS CER 30.5%→39.8%. Suppression remains incomplete. Reported gains require replication. The study targets Whisper non-speech behavior, with no established local editing latency.

**Talkies transfer.** Use paired training controls where the same cue occurs in genuine retractions and valid statements. Measure both correction recovery and preservation. Hold architecture, seed, and optimization fixed when isolating data changes. The matched design is more transferable than its checkpoint.

<a id="paper-32"></a>

## 32. Text-Only LLM Correctors Break Correct Transcripts

[Read the archived paper](../originals/32.pdf)

**Paper.** *Text-Only LLM Correctors Break Correct Transcripts: A Repair–Damage Analysis of Audio Grounding in ASR Error Correction*. Vasiliy Kudryavtsev, Kirill Borodin, Nikita Vasiliev, Mikhail Gorodnichev, Grach Mkrtchian. arXiv **2610.30385v1**, October 21, 2026. Preprint, peer-review status unverified. [Versioned primary text](https://arxiv.org/html/2610.30385v1).

**Evidence checked.** Sections 2–5, Tables 1–2. Gemini 2.5 Flash corrects its own draft or independent ASR, with/without audio. Already-correct self-draft break rates fall from 31.9%→2.6% on 2,260 Russian TTS samples, 16.3%→1.0% on 270 Russian audiobook samples, and 12.8%→2.3% on 284 English medical samples. The medical net audio benefit is inconclusive, −0.09 WER points, interval [−1.02,+0.82]. Repairs, damage, and insertions explain this divergence.

**Limits.** Prompts differ across arms, confounding an isolated causal audio effect. Natural-data break rates use few correct drafts, lack intervals, and include spelling changes. Voxtral behaves differently. These are zero-shot correctors, with no local latency result.

**Talkies transfer.** Add the repair/damage/insertion decomposition and unchanged-input break rate. Compare matched prompts with and without audio. Keep genuine repairs separate from formatting changes. Audio is a hypothesis to test, rather than a guarantee of improvement.
