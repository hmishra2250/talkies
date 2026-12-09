# Diagrams and measurements

[Research home](../README.md) · [Training design](../training-design.md) · [Experiment history](../experiments.md)

## Where the editor can act

![The recognizer supplies heard text to Standard. Standard pastes the draft. A parallel experimental branch sees both versions and scores KEEP or one deletion.](decision-path.svg)

For “send fifteen, sorry, fifty,” the selector can remove the obsolete value only if the draft still contains it. The heard words help interpret the correction. The selector can only copy or delete from the draft. [Span experiment protocol](../evidence/run9-span-GATES.md)

## Why experiment C failed

![On new template families no candidate met both the minimum of 188 resolved corrections and maximum of seven contrasts touched.](held-out-results.svg)

| Candidate | Corrections resolved, of 235 | Contrasts touched, of 235 |
|---|---:|---:|
| Standard | 32 | 0 |
| Round 4 + guard | 89 | 15 |
| Span objective, selected C checkpoint | 32 | 0 |
| Word objective, same new training examples | 139 | 14 |
| Pass criterion | At least 188 | At most 7 |

The two panels use different scales. Each dashed line shows its own pilot threshold. The selected C checkpoint learned to keep all drafts and therefore tied Standard. The control recovered 107 more corrections than Standard, while exceeding the contrast limit by seven. [Source report](../evidence/run9-span-report.md)

These editable SVGs illustrate the Talkies experiments. The [source paper index](../originals/README.md) provides the original publications with their figures, captions and tables.
