# Original papers and offline index

[Research home](../README.md) · [Review method](../review-method.md) · [Talkies figures](../figures/README.md)

The numbers below match the chapter notes. Each PDF is a complete primary-source reading copy with its original tables, figures, captions and references. Use the **note** link for the evidence locator and interpretation. The **source** link identifies the edition archived, which can differ from a later journal or proceedings record.

The full offline bundle and the archive on the research Mac include the PDFs beside this file. Git stores the notes, diagrams, retrieval URLs and checksums. For a fresh checkout, download the originals by running the restore command below. Each publication retains its original authorship and licensing terms.

From this directory, verify the 40 PDFs with Python 3.10 or later:

```sh
python3 originals.py
```

Restore missing PDFs from their recorded public sources and verify each download:

```sh
python3 originals.py --restore
```

If a host no longer returns the recorded bytes, use the matching copy from the offline bundle. A new edition gets a new entry with its own checksum. [Machine-readable inventory](sources.tsv)


## Spoken repairs, disfluencies, and intended speech

| ID | Evidence note | Reading copy |
|---|---|---|
| 01 | [DACL](../papers/01-spoken-repairs.md#paper-01) | [Offline PDF](01.pdf) · [Source PDF](https://aclanthology.org/2024.lrec-main.385.pdf) |
| 02 | [FluencyBank Timestamped](../papers/01-spoken-repairs.md#paper-02) | [Offline PDF](02.pdf) · [Source PDF](https://pmc-oa-opendata.s3.amazonaws.com/PMC12379651.1/PMC12379651.1.pdf) |
| 03 | [Augmenting ASR with disfluency detection](../papers/01-spoken-repairs.md#paper-03) | [Offline PDF](03.pdf) · [Source PDF](https://arxiv.org/pdf/2409.10177v1) |
| 04 | [Portuguese LLM disfluency removal](../papers/01-spoken-repairs.md#paper-04) | [Offline PDF](04.pdf) · [Source PDF](https://aclanthology.org/2024.stil-1.16.pdf) |
| 05 | [Looks can be Deceptive](../papers/01-spoken-repairs.md#paper-05) | [Offline PDF](05.pdf) · [Source PDF](https://aclanthology.org/2025.coling-main.15.pdf) |
| 06 | [Mind the Pause](../papers/01-spoken-repairs.md#paper-06) | [Offline PDF](06.pdf) · [Source PDF](https://aclanthology.org/2026.acl-long.2137.pdf) |
| 07 | [PACER](../papers/01-spoken-repairs.md#paper-07) | [Offline PDF](07.pdf) · [Source PDF](https://aclanthology.org/2026.emnlp-main.1313.pdf) |
| 08 | [Swedish RaPID ASR study](../papers/01-spoken-repairs.md#paper-08) | [Offline PDF](08.pdf) · [Source PDF](https://aclanthology.org/2026.rapid-1.3.pdf) |

## ASR post-editing

| ID | Evidence note | Reading copy |
|---|---|---|
| 09 | [Conservative data filtering](../papers/02-asr-post-editing.md#paper-09) | [Offline PDF](09.pdf) · [Source PDF](https://arxiv.org/pdf/2407.13300v2) |
| 10 | [N-best constrained correction](../papers/02-asr-post-editing.md#paper-10) | [Offline PDF](10.pdf) · [Source PDF](https://arxiv.org/pdf/2409.09554v2) |
| 11 | [Compact phrasal rewrites](../papers/02-asr-post-editing.md#paper-11) | [Offline PDF](11.pdf) · [Source PDF](https://arxiv.org/pdf/2501.13831v1) |
| 12 | [Detector-gated contextual span correction](../papers/02-asr-post-editing.md#paper-12) | [Offline PDF](12.pdf) · [Source PDF](https://arxiv.org/pdf/2609.09889v1) |
| 13 | [Select or rewrite](../papers/02-asr-post-editing.md#paper-13) | [Offline PDF](13.pdf) · [Source PDF](https://arxiv.org/pdf/2610.15056v1) |
| 14 | [Confidence interfaces for LLM correction](../papers/02-asr-post-editing.md#paper-14) | [Offline PDF](14.pdf) · [Source PDF](https://arxiv.org/pdf/2407.21414v1) |
| 15 | [Failing Forward / DARAG](../papers/02-asr-post-editing.md#paper-15) | [Offline PDF](15.pdf) · [Source PDF](https://aclanthology.org/2025.findings-acl.125.pdf) |
| 16 | [Specialized ASR correction models](../papers/02-asr-post-editing.md#paper-16) | [Offline PDF](16.pdf) · [Source PDF](https://arxiv.org/pdf/2405.15216v2) |

## Minimal edits, overcorrection, and training objectives

| ID | Evidence note | Reading copy |
|---|---|---|
| 17 | [Alirector](../papers/03-minimal-edits.md#paper-17) | [Offline PDF](17.pdf) · [Source PDF](https://aclanthology.org/2024.findings-acl.148.pdf) |
| 18 | [Edit-wise preference optimization](../papers/03-minimal-edits.md#paper-18) | [Offline PDF](18.pdf) · [Source PDF](https://aclanthology.org/2025.coling-main.229.pdf) |
| 19 | [Minimal-edit adaptation with a preservation finish](../papers/03-minimal-edits.md#paper-19) | [Offline PDF](19.pdf) · [Source PDF](https://aclanthology.org/2025.bea-1.9.pdf) |
| 20 | [PoCO: learning to undo overcorrection](../papers/03-minimal-edits.md#paper-20) | [Offline PDF](20.pdf) · [Source PDF](https://aclanthology.org/2025.emnlp-main.1431.pdf) |
| 21 | [EARM: reward the edited tokens](../papers/03-minimal-edits.md#paper-21) | [Offline PDF](21.pdf) · [Source PDF](https://aclanthology.org/2026.acl-long.1900.pdf) |
| 22 | [CSRP: efficiency-aware correction rewards](../papers/03-minimal-edits.md#paper-22) | [Offline PDF](22.pdf) · [Source PDF](https://aclanthology.org/2026.acl-long.1733.pdf) |
| 23 | [Context windows and batched editing prompts](../papers/03-minimal-edits.md#paper-23) | [Offline PDF](23.pdf) · [Source PDF](https://aclanthology.org/2026.findings-emnlp.1049.pdf) |
| 24 | [Prompting open and commercial models](../papers/03-minimal-edits.md#paper-24) | [Offline PDF](24.pdf) · [Source PDF](https://aclanthology.org/2024.findings-acl.711.pdf) |

## Acoustic evidence, confidence, and hallucination control

| ID | Evidence note | Reading copy |
|---|---|---|
| 25 | [Careless Whisper](../papers/04-acoustic-evidence.md#paper-25) | [Offline PDF](25.pdf) · [Source PDF](https://talkbank.org/aphasia/publications/2024/Koenecke24.pdf) |
| 26 | [ClozeGER](../papers/04-acoustic-evidence.md#paper-26) | [Offline PDF](26.pdf) · [Source PDF](https://aclanthology.org/2024.findings-acl.37.pdf) |
| 27 | [Calm-Whisper](../papers/04-acoustic-evidence.md#paper-27) | [Offline PDF](27.pdf) · [Source PDF](https://www.isca-archive.org/interspeech_2025/wang25b_interspeech.pdf) |
| 28 | [Lost in Transcription, Found in Distribution Shift](../papers/04-acoustic-evidence.md#paper-28) | [Offline PDF](28.pdf) · [Source PDF](https://aclanthology.org/2025.findings-acl.1190.pdf) |
| 29 | [Confidence-Guided Error Correction](../papers/04-acoustic-evidence.md#paper-29) | [Offline PDF](29.pdf) · [Source PDF](https://arxiv.org/pdf/2509.25048v1) |
| 30 | [Whisper SAE steering](../papers/04-acoustic-evidence.md#paper-30) | [Offline PDF](30.pdf) · [Source PDF](https://arxiv.org/pdf/2606.07473v1) |
| 31 | [How to Reduce Whisper Hallucination](../papers/04-acoustic-evidence.md#paper-31) | [Offline PDF](31.pdf) · [Source PDF](https://arxiv.org/pdf/2609.32560v2) |
| 32 | [Text-Only LLM Correctors Break Correct Transcripts](../papers/04-acoustic-evidence.md#paper-32) | [Offline PDF](32.pdf) · [Source PDF](https://arxiv.org/pdf/2610.30385v1) |

## Efficient encoders, distillation, and abstention

| ID | Evidence note | Reading copy |
|---|---|---|
| 33 | [ModernBERT](../papers/05-efficiency-and-abstention.md#paper-33) | [Offline PDF](33.pdf) · [Source PDF](https://aclanthology.org/2025.acl-long.127.pdf) |
| 34 | [NeoBERT](../papers/05-efficiency-and-abstention.md#paper-34) | [Offline PDF](34.pdf) · [Source PDF](https://arxiv.org/pdf/2502.19587v2) |
| 35 | [GLiNER](../papers/05-efficiency-and-abstention.md#paper-35) | [Offline PDF](35.pdf) · [Source PDF](https://aclanthology.org/2024.naacl-long.300.pdf) |
| 36 | [GLiNER2](../papers/05-efficiency-and-abstention.md#paper-36) | [Offline PDF](36.pdf) · [Source PDF](https://aclanthology.org/2025.emnlp-demos.10.pdf) |
| 37 | [Advantage-Guided Distillation](../papers/05-efficiency-and-abstention.md#paper-37) | [Offline PDF](37.pdf) · [Source PDF](https://proceedings.iclr.cc/paper_files/paper/2025/file/2f891d026c7ba978168621842bc6fe73-Paper-Conference.pdf) |
| 38 | [Conformal Risk Control](../papers/05-efficiency-and-abstention.md#paper-38) | [Offline PDF](38.pdf) · [Source PDF](https://proceedings.iclr.cc/paper_files/paper/2024/file/f3549ef9b5ff520a7e41ff3cc306ab2b-Paper-Conference.pdf) |
| 39 | [Selective Generation](../papers/05-efficiency-and-abstention.md#paper-39) | [Offline PDF](39.pdf) · [Source PDF](https://proceedings.neurips.cc/paper_files/paper/2024/file/5a6815122f533193a022cbc41786c1cc-Paper-Conference.pdf) |
| 40 | [Conformal Language Modeling](../papers/05-efficiency-and-abstention.md#paper-40) | [Offline PDF](40.pdf) · [Source PDF](https://arxiv.org/pdf/2306.10193v2) |
