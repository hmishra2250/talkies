# Run 9: experiment C, the span-trained selector (2026-12-09)

**Verdict: C fails under its pre-registered rules. Standard stays. The new examples helped; the span objective made the model careful but did not teach it which phrase was withdrawn in unfamiliar sentences.**

| Test (invented) | Held-out families: corrections (need 188 of 235) | Look-alikes touched (max 7) | Older 150 pairs: corrections (need 120) | Touched (max 4) |
|---|---|---|---|---|
| Standard | 32 | 0 | 23 | 0 |
| Round 4 + guard | 89 | 15 | 92 | 16 |
| C (selected checkpoint, step 600) | 32 | 0 | 23 | 0 |
| Control (word objective, same new examples, step 2400) | 139 | 14 | 81 | 19 |

- **The selection rule chose a checkpoint that never edits.** Run 3's rule ("fewest harms, then most corrections") picked C at step 600: 0 harms on the practice traps because it changed nothing. So it equals Standard and fails P1. This rule was fine for models that always write text, but it needs a floor (more corrections than Standard) for models that may keep everything.
- **Descriptive only, not tested:** C at step 1800 is the safest edited model in any round on the practice traps: 1 harm and 67 corrections (21 gained, 0 lost). Round 4 + guard has 2 harms and 77 corrections.
  - On the calibration families at no margin, it got 31 corrections right and 47 wrong, and touched only 3 of about 336 contrasts.
  - The margin that keeps calibration harms to 1% (3.0) leaves only 3 useful edits.
  - So it learned to leave look-alikes alone, but its choice of phrase does not transfer to new sentence patterns. Its test results were not looked at.
- **Better examples help:** on the older 150 pairs, the word-level control rose from Run 8's 32 corrections to 81. On held-out families it beat Round 4 + guard on corrections (139 vs 89) with similar touches (14 vs 15). It still damages text: 68 harms on the practice traps.
- **Passes:**
  - speed: p95 26 ms, 1.5 GB;
  - training cost: C took 12.5 min at 7.3 GB, the control 13.4 min at 7.3 GB, both with the 1 GB MLX cache limit. The idle guard paused for 8 and 6 minutes while the owner was active.
- **Standard finding:** on "scratch that" and "never mind", Standard deletes everything before the cue. That made 148 training corrections unreachable for any delete-only editor.

Settings changed before scoring (GATES.md): a 384-token cap; the MLX cache limit; the head layers at a 1e-3 learning rate, which the learning check needed.
