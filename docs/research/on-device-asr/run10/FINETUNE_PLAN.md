# Fine-tuning a recognizer on a user's own speech: proposal (not started)

Status: a proposal. Nothing here has been trained or downloaded.

## Why not straight away

- There is no verified transcript of the user's speech. Text from a dictation app that polishes
  its output is not what was said, and Talkies' history is v3's own output, so training on either
  teaches v3's mistakes back.
- Published evidence on small personal sets is thin and mixed:
  - Fritter used about 5 h of the author's read speech with checked text: +15 pp on terms, but
    worse on accented and long-form audio.
  - An NVIDIA draft found 25 min of human-checked audio held up only with about 15% general
    speech mixed in, and machine-made labels diluted the gain.
- Biasing the recognizer toward the dictionary costs no training and may get most of the term
  gain. Do it first.

## Order of work

1. **Pick the base from Run 10.** Use the candidate that passes G1–G4. If none passes, use the
   one with the best technical WER.
   - Cohere Nano (450M) is small enough to train a LoRA on a 16 GB Mac (PyTorch on MPS; untested
     for this model).
   - Cohere 2B needs a machine with a larger GPU.
2. **Dictionary biasing, no training.** Pre-register a test on Tech-Sentences:
   - Boost list: the target terms plus 500 decoy terms.
   - Measure exact term match, and false insertions on term-free clips.
   - Methods per model: parakeet-mlx beam search with word boosting; Cohere logit bias
     (`sequence_bias`); Qwen3-ASR context prompt.
3. **Reference set (needs the user, about 1–1.5 h for 120 clips).**
   - A local page plays each clip with a strong model's text, and the user fixes it.
   - 150 clips, split by recording day: 100 locked as the test set, 50 for development.
   - Nothing leaves the machine.
4. **Training data.**
   - Optionally, the user reads 300–500 generated sentences built around their dictionary
     terms. That takes about 1 h and gives checked text, as Fritter did. Keep 30% of terms out
     of training to test generalisation.
   - History clips, used only where two strong models (Cohere 2B and Parakeet Ultra) agree word
     for word.
   - 15–30% public general speech mixed in, to limit forgetting.
5. **Training.**
   - Decoder-only LoRA on the chosen base (rank 16–24, learning rate 1e-4, about 3 epochs).
   - The encoder stays frozen, which keeps accent and noise robustness.
   - Full runs only while the machine is otherwise idle.
6. **Gates, written before training:**
   - At least +15 pp exact term match on the locked reference set.
   - No more than +0.5 pp WER on LibriSpeech, Indian-accented English and Tech-Sentences
     (Run 2's G2 rule).
   - No more false insertions on term-free clips, with the decoy list.
   - No more false text on silence (G4).
   - Paired bootstrap. With 100 clips, only differences of about 10 points or more will show.

## What the user decides

- Whether to spend about 1–1.5 h correcting transcripts (needed for any real measurement, and
  useful even without fine-tuning).
- Optionally, about 1 h reading prompted sentences.
- Whether to train the 2B model on a machine with a larger GPU.
