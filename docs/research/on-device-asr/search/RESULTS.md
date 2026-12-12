# Which settings help quiet dictation?

**13 December 2026 · Keep Parakeet v3 as default.** Nano c2 led on the script. Test conditional gain on a different quiet recording session before changing Talkies.

## Previously seen script · owner-proxy

All 110 recordings triggered the quiet detector. Median peak was −31.3 dBFS. Selection used 926 scripted words and 60 exact terms. Speech may differ from the script.

| System | Errors | WER | Terms | Gained/lost | Short p95 |
|---|---:|---:|---:|---:|---:|
| v3 control | 153 | 16.52% | 16 | — | 137 ms |
| v3 selected | 113 | 12.20% | 18 | +7/−5 | 138 ms |
| Nano c2 control | 107 | 11.56% | 29 | — | 135 ms |
| Nano c2 selected | 96 | 10.37% | 33 | +6/−2 | 148 ms |

v3 cut bass below 60 Hz. Nano reduced noise by up to 3 dB. Both boosted toward −6 dBFS with a 32 dB cap, then applied guarded vocabulary. Without vocabulary, errors fell to 118 and 98 but terms dropped to 13 and 27. The 55-entry glossary tied the 40-entry guard. Both contain scripted answers. Each finalist made one unsupported substitution.

## Public speech

| Pipeline | Errors, 120 fresh chapter clips | Errors, 140 reused clips | WER | Terms/100 | False speech/16 | p95 |
|---|---:|---:|---:|---:|---:|---:|
| v3 control | 36 | 133 | 5.49% | 46 | 2 | 158 ms |
| v3 selected | 38 | 131 | 5.49% | 48 | 0 | 165 ms |
| Nano c2 control | 39 | 98 | 4.45% | 58 | 0 | 172 ms |
| Nano c2 selected | 40 | 99 | 4.51% | 58 | 0 | 175 ms |

v3 passed pooled checks despite two extra errors on new chapters. Nano failed. Both paired 95% intervals include zero (v3 −0.33 to +0.30 points, Nano −0.06 to +0.20). Nano retains internal formatting. Timing excludes loading and live paste.

Additional checks flagged no new public categories. Two v3 script lines and one Nano line raised warnings. An apparent added negation was a flag written as ordinary words. Both v3 versions missed its spelling. Other warnings need context review.

## Is level enough?

Only three public clips triggered the detector. We set the same 140 regression clips to −31.3 dBFS without adding microphone noise.

| Errors | Normal | Quiet | Gain | Filter + gain | Full |
|---|---:|---:|---:|---:|---:|
| v3 | 133 | 157 | 134 | 130 | 126 |
| Nano c2 | 98 | 97 | 98 | 98 | 98 |

Gain recovered 23 of 24 excess v3 errors. Full v3 gained eight terms and lost two versus quiet input. WER fell 1.96 points (95% interval 0.55–3.32). Each profile raised one quantity-context warning. These copies cannot independently confirm quality.

## Fine-tuning

Six Nano adapter runs used one public speaker. Rank four tied at 11 errors in 329 words. Rank eight with quiet augmentation lowered validation loss but made 31 versus 30 errors on 452 words and 26 versus 24 on quiet copies. Only one personal correction was verified. No personal training followed.

[Rules](GATES.md) · [Secondary checks](SECONDARY.md) · [Level study](LEVEL.md) · [Trials](trials.csv) · [Evidence](evidence.json) · [Profiles](profiles.json) · [Run and audit](../../../../scripts/asr_search/README.md)
