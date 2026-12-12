# Secondary checks before public inference

The original [selection rules](GATES.md) remain fixed. These diagnostics cannot rescue a failed primary candidate or select another one on public scores.

## Quiet inputs

The owner study was exceptionally quiet. A filter selected there could harm normal speech. Test a fallback decision without retraining or more reference access. Apply the full selected system only when the input has both a peak below −20 dBFS and a 90th-percentile frame RMS at least twice the 10th percentile. Otherwise use the original recognizer with no dictionary. Always bypass near-silence below −60 dBFS peak. Each frame lasts 20 ms. The rule uses samples alone, before decoding. Recombine paired outputs to measure this fixed policy. Report its coverage, WER, terms, lost facts and silence behavior separately. No dual decoding is necessary to implement this policy in practice.

## Stronger public adaptation

The initial rank-four pilot had equal test error counts. Its test day stays excluded. A separate public stress test may train on up to 100 clips from 8 November and use 24 clips from 1 November for development. Keep 30 other development-corpus clips from 25 October and 6 November for one comparison. Check unique prompts, references and waveforms. Compare rank-eight decoder adapters with two learning rates, with and without 0.04 amplitude augmentation on half the training input. Limit to two epochs. Select the checkpoint by development loss averaged across natural and attenuated inputs, retaining an unchanged baseline for ties or worse. Compare on both forms of the same held-out clips. They are paired, never 60 independent clips. Report trial losses even if lower validation loss fails to improve recognition. Do not promote any adapter.
