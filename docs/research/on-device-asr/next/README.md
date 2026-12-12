# Optional Linux v3 encoder

The [review brief](REVIEW.md) summarizes the experiments. The original [follow-up](../nano-follow-up.md) and [fine-tuning proposal](../run10/FINETUNE_PLAN.md) retain their historical meaning. Parakeet v3 remains the default.

## Local evaluation

The [Linux package validator](../../../../src/talkies/pcmm.py) pins four matching files by name and SHA-256. The [Parakeet loader](../../../../src/talkies/parakeet.py) uses this option only for Linux v3. Set `TALKIES_EXPERIMENTAL_V3_PCMM` to an absolute, standalone package directory in the evaluation process. Keep the shipped model available. No package is downloaded by this option.

An invalid setting or failed verification warns and uses shipped v3. Check the loaded backend and revision before accepting measurements. Require `onnx/cpu-pcmm` and the pinned encoder digest. Successful digests are cached in process until file identity, size or timestamps change. Restart without the variable to roll back. The [loader tests](../../../../tests/test_pcmm.py) use small fixtures and can be run with `python -m pytest tests/test_pcmm.py`.

The historical replay preceded the fallback and digest cache changes. It used one Linux host. A second CPU and packaged installation and rollback still need verification. No default or service changes are included. The [dictation editor](../../dictation-editor/README.md) is a separate decision.
