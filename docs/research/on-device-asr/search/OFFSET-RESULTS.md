# Mac v3 handles quiet inputs better with a smaller log offset

**13 December 2026 · Keep the shipped default.** The offset reduced errors when the same audio was made quieter. On natural speech the improvement was one word in 4,963. Neither candidate met the [advance criteria](OFFSET.md). The most informative next test is the offset alone on new Talkies recordings. Leave gain off.

## New utterances

120 public LibriSpeech clips, 50 speakers, 74 chapters, median 15.5 seconds. Only 17 clips came from previously unused chapters. The two quieter rows are copies of the first row with peaks set to match observed app levels. They reproduce neither room noise nor different microphones.

| Input | Stock errors | Smaller offset | Offset and conditional gain | Offset vs stock, WER points (95% interval) |
|---|---:|---:|---:|---:|
| Original | 129 | 128 | 128 | −0.02 (−0.24 to +0.20) |
| −20.2 dBFS | 145 | 129 | 128 | −0.32 (−0.65 to −0.02) |
| −26.7 dBFS | 162 | 129 | 127 | −0.66 (−1.07 to −0.30) |

The prespecified intervals resample paired clips. An additional check resampling speakers puts the median-level interval at −0.69 to 0.00 and the quieter interval at −1.23 to −0.23. The quieter result is more convincing. Conditional gain triggered on none of the original clips and every scaled copy. Its incremental intervals include zero at both levels.

Natural warm p95 took 317.0, 317.5 and 316.9 ms respectively in a single pass. This measures local recognition through Talkies with gain where applicable. It excludes model loading, file reads and paste. Small differences are inconclusive.

## Previously exposed checks

| Panel | Stock | Offset | Offset and gain |
|---|---:|---:|---:|
| 140 public clips, errors | 133 | 122 | 124 |
| Public exact terms / 100 | 46 | 46 | 46 |
| Silence clips with text / 16 | 2 | 0 | 0 |
| Browser errors / 926 words | 153 | 133 | 115 |
| Browser exact terms / 60 | 16 | 12 | 16 |
| Browser gains / losses vs stock | — | +3 / −7 | +5 / −5 |

Stock reproduced all 110 browser transcripts. No glossary was used. Adding gain lost a negation that offset alone recovered and stock also missed. An unchanged term count concealed five substitutions in the set of correct terms. Supplemental quantity alerts included word splits, a singular/plural mismatch and a technical spelling change. An apparent added negation involved a spoken flag. Context warnings still need listening.

A level-only recheck of 142 usable app files found a median peak of −20.2 dBFS and median RMS of −39.8 dBFS. 71 triggered the quiet rule. The earlier browser session peaked at −31.3 dBFS. Its microphone is unknown.

[Aggregate evidence](offset-evidence.json) · [Capture and verification guide](../../../../scripts/asr_search/README.md) · [Earlier search, corrected](RESULTS.md)
