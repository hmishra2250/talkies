# Run 10: newer speech recognizers against what Talkies ships

**Question.** Does a newer on-device recognizer type more accurately than Parakeet v3, with no new mistakes, fast enough on this Mac? The rules (GATES.md, Run 2's) were fixed before scoring. None was loosened.

**Answer.** No model passes every gate. Three English models are clearly more accurate, but each fails the protected-words gate (G3), and Cohere 2B is also too slow (G5). For Hinglish, nothing beats stock Qwen3-ASR.

## English, against Parakeet v3

| Model | Technical + dictation errors | Everyday (G2) | Indian English | Text on silence (of 16) | Typical / slow clip | Peak memory | Fails |
|---|---|---|---|---|---|---|---|
| Parakeet v3 (shipped) | 8.92% | 4.19% | 10.50% | 2 | 135 / 159 ms | 2.5 GB | baseline |
| Parakeet Ultra | 7.30% | 4.21% | 10.50% | 0 | 131 / 143 ms | 2.5 GB | G3 (1) |
| Cohere Transcribe 2 Nano | 6.83% | 3.67% | 8.01% | 0 | 60 / 70 ms | 3.0 GB | G3 (15) |
| Cohere Transcribe 2 (2B) | 6.25% | 3.09% | 5.74% | 0 | 168 / 262 ms | 6.5 GB | G3 (11), G5 |
| Fritter (fine-tuned Parakeet v2) | 6.62% | 5.41% | 17.64% | 0 | not timed | – | G2, G3 |

- All candidates pass G1, with 18–30% fewer errors and confidence intervals that exclude zero.
- Cohere was timed on its Mac (MLX) builds, which give the same text as the reference on 59 of 60 clips (2B) and 57 of 60 (Nano).
- Ultra's converted weights differ from the reference on 1.47% of words.

**What the G3 failures are.**
- All 26 of Cohere's are formatting: a hyphenated term split in two, or "20" written as "twenty". None is a misheard word.
- Ultra's one failure is a dropped hyphen.
- They still count. Cohere's own clean mode, tried after the fact, leaves Nano with 14.

**Meetings** (four public AMI meetings, 1.7 hours; reported, not gated).
- About a third of words count as wrong for every model: v3 33.8%, Ultra 33.5%, Nano 33.5%, 2B 32.3%. The audio is a call simulation built from headset microphones, scored as one stream in time order. Most errors are dropped backchannels and overlapping speech. These figures describe these four meetings under this scoring, not a limit on meeting quality.
- Nano repeated one token about 200 times in one meeting. A shipped Cohere build needs a repetition guard.

## Hinglish, against stock Qwen3-ASR (30.58%)

- **Maya Transcribe** (29.43%): not significantly better, worse on conversation, and it types a word on 15 of 16 silent clips. Fails H1–H3.
- **Srota, mixed and tutorial (33.42%, 43.72%), and Shruti (30.60%)**:
  - 14–18 points better on tutorial speech and 8–38 points worse on conversation. They fit their training style, not Hinglish in general.
  - All fail.
- **Stock Qwen** stays best. Whisper small, Talkies' current Hindi model, gets 85.40%.

## Caveats

- **Timing.** The Mac was busy (load average 2.4–4.6, swap in use). The models were timed back to back, with v3 first at the highest load, so the comparison holds but absolute times may be pessimistic.
- **G6** (correction time) waits on a reference set of the user's own corrected speech.
- **Maya's** training data is undisclosed.

## What it means

1. **Cohere Nano is the strongest candidate.**
   - 23% fewer errors, and better on accents, noise and whispers.
   - Faster than v3, using 0.5 GB more memory.
   - Next step: a new pre-registered test pairing it with a formatting step (digits, known hyphenated terms) and a repetition guard, judged on the same protected words.
2. **Parakeet Ultra is the easiest to ship**: same engine, speed and memory, and 18% fewer errors. One hyphen fails it, and the gate as written says no.
3. **Cohere 2B is the most accurate, but slower and 6.5 GB.** Not for dictation here.
4. **Fine-tuning on a user's own speech** follows FINETUNE_PLAN.md once a reference set exists.

In this folder: `GATES.md`, `gates.json`, `extra.json`, `FINETUNE_PLAN.md`.
