# Training a faithful dictation editor

**Research record · 9 December 2026.** Talkies needs to understand a spoken change of mind without silently changing a name, number, negation, or other fact. Standard, the rule-based editor, still supplies the pasted text. A learned editor can be fast enough. On unfamiliar sentence patterns, the tested models have yet to preserve meaning while making enough useful repairs.

Consider two invented dictations. In “Send it Tuesday, sorry, Wednesday,” the speaker withdraws *Tuesday*. In “Move it from Tuesday to Wednesday,” both days belong in the message. A recognizer can hear every word correctly in either case. The editing task is to identify what the speaker intended to send.

In the offline ZIP, open **index.html** in a browser. The chapters, diagrams and all 40 full papers open locally.

## Reading order

1. **Understand the decision.** The [training and decision record](training-design.md) explains why a 40-paper review led to a span selector, what changed when experiments B and C finished, and which questions remain worth testing.
2. **Follow the measurements.** The [experiment history](experiments.md) distinguishes development, calibration, personal reference data and held-out tests. The [figures](figures/README.md) show the editing decision and the latest held-out comparison. The [original experiment records](evidence/README.md) preserve the rules and reports.
3. **Check a research claim.** Choose a topic below. Each numbered note links to the primary work, identifies where to look for the result, and explains how far it transfers to Talkies. The [originals index](originals/README.md) maps those same numbers to offline reading copies and retrieval information.
4. **Continue the work.** The [review and maintenance guide](review-method.md) explains the scope, metrics, verification process and how to add a result without erasing the earlier decision.

## The five research questions

| Paper IDs | Question | Chapter |
|---|---|---|
| 01–08 | How do people retract, repeat and contrast phrases, and what evidence survives recognition? | [Spoken repairs and intended speech](papers/01-spoken-repairs.md) |
| 09–16 | When does a second model correct recognition errors without damaging good text? | [ASR post-editing and constrained decisions](papers/02-asr-post-editing.md) |
| 17–24 | Which labels and objectives teach an editor to make fewer unsupported changes? | [Minimal edits and preservation](papers/03-minimal-edits.md) |
| 25–32 | When do source audio, timing or recognizer confidence change the decision? | [Acoustic evidence and failure cases](papers/04-acoustic-evidence.md) |
| 33–40 | Which models can score candidate phrases quickly, and how can an editor learn when to abstain? | [Efficiency, calibration and abstention](papers/05-efficiency-and-abstention.md) |

## What the numbers mean

- **Heard** is the recognizer's transcript. **Draft** is the text produced by Standard. **KEEP** returns the draft. A **span** is a contiguous sequence of words.
- **Correction resolved** measures success on a retraction. The exact scoring rule changes between experiments. **Contrast touched** counts a change to the meaningful look-alike. The Run 8 and Run 9 pilot scorers evaluate words after normalization.
- **Critical change** uses the experiment's checks for facts such as names, numbers and negation. **New critical** counts cases the candidate damaged where Standard had passed that check. **Harms** in the development tables is a selection score. It has a different definition in calibration.
- **Owner-gold** is the owner's reviewed final wording. Teacher references, invented sentences, and candidates saved in shadow mode answer different questions. A shadow comparison leaves Standard in charge of the user's paste.
- **Warm p95** is the 95th-percentile response time after loading and warm-up. Report it for the stated input-length bucket, alongside training memory and cost. Published GPU throughput gives a different measurement.

The decision layer, literature notes, diagrams and historical records are readable directly from this folder. Paths beginning with a run name in the historical records identify the separate local experiment workspace.
