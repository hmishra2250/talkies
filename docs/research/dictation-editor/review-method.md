# How to use and maintain this review

[Research home](README.md) · [Decision record](training-design.md) · [Paper index and originals](originals/README.md)

## Scope and reading depth

The question was how to improve faithful editing of English personal dictation on a Mac. The review was assembled on 9 December 2026. Five research lanes examined eight distinct primary works each. A subsequent archive pass rechecked the 40 notes against the primary publications. A separate pass reconciled the local experiments against their aggregate results and rules. An additional reviewer read all five chapters and independently checked nine primary PDFs against their tables, figures or theorems (papers 01, 02, 15, 18, 27, 31, 34, 38 and 39). The reviewer also reconciled experiment C against its selection and final-score logs. That pass added the right-continuity condition to the calibration theorem and narrowed the attribution of Run 9’s gains. This is a targeted engineering literature review. It has no exhaustive database search or meta-analysis protocol.

The date range covers work published or revised in 2024–2026, including conference publications with earlier preprints. A revised title and an earlier preprint of the same work share one ID. Notes distinguish the venue from the version inspected. The reading depth is the method and the result or ablation relevant to Talkies. The reported experiments are the authors’ measurements; new local measurements appear in the experiment history.

## Reading a claim

- For a **published result**, open the numbered note, check the baseline, dataset, language and metric, then follow its table or section pointer in the original. WER and CER measure word or character errors. TER follows each source's definition. Precision and recall depend on the unit being tagged. Higher token precision does not directly measure whether the sentence still conveys the intended fact.
- For a **Talkies result**, check the run, candidate, split and denominator. A practice result influenced selection. Calibration chose the acceptance margin. A test result describes a frozen candidate. A model that keeps every draft can achieve zero new damage while adding zero value.
- For a **transfer hypothesis**, ask what would change in a controlled Talkies experiment. Strong findings about Japanese ASR, Chinese grammar, clinical speech, or GPU throughput motivate specific tests. Their numerical effects cannot simply be applied to English dictation on a Mac.

## Corrections that matter when citing this archive

| Source | What the cross-check clarified |
|---|---|
| DACL, paper 01 | Precision and recall depend on the checkpoint. The best validation-loss model and the longer-trained model have different tradeoffs. |
| Failing Forward, paper 15 | On Vox, changing the correction-training domain can substantially improve WER. Comparisons must hold the underlying recognizer fixed. The earlier summary put figures from different recognizer conditions side by side. |
| Specialized ASR correction, paper 16 | The 44 ms result was measured on an H100. The authors’ hallucination measure counts novel words; it does not measure every change of meaning. |
| EPO, paper 18 | The reduction in overcorrections comes with additional missed edits. Counting only successes would obscure the training tradeoff. |
| Confidence-guided correction, paper 29 | The large relative gain on TORGO was against a damaging naive corrector. The guided model scored 10.58 WER against 10.83 for the original recognizer. |
| NeoBERT and GLiNER2, papers 34 and 36 | OpenReview confirms NeoBERT's TMLR publication. The GLiNER2 proceedings PDF and catalog page use different titles for one work. The notes identify the versions. |
| Talkies’ own labels | Run 8's 32 solved cases and the 33 in the no-margin diagnostic come from different decision rules. Owner-proxy references were teacher-produced. The later Run 9 control and the selected span model have different results. |

## Adding an experiment or paper

1. Append a stable paper ID or a dated experiment entry. Preserve the verified version, direct source and precise comparison. Record a changed result separately from its earlier interpretation.
2. For new paper sources, record the retrieval URL, exact edition and SHA-256 digest in the originals inventory. Keep the author's figures and captions together inside the source publication. Update the chapter and index together.
3. For a Talkies experiment, snapshot the public rules and aggregate result. Record what was frozen before scoring, the train/development/calibration/test separation, and any amendments. Keep owner recordings, raw transcripts, credentials, weights and sealed examples outside the archive.
4. Update the reading guide, decision record and affected figures. Check relative links and verify the PDF inventory before distributing an offline copy. To verify or restore originals, see the [originals instructions](originals/README.md).
