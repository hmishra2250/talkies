"""A local alternative for one selected meeting passage, released after each request."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from . import nano, nano_policy, parakeet
from .config import TranscriptionConfig

LOG = logging.getLogger(__name__)
SAMPLE_RATE = 16000
MAX_SECONDS = 25.0
MODEL = nano.LARGE_4BIT


class ReviewError(RuntimeError):
    """A safe message about why a local passage could not be reviewed."""


def unavailable(language: str | None = "en") -> str | None:
    """Check the existing local installation without loading weights or downloading anything."""

    if not isinstance(language, str) or not nano.speaks(language, MODEL):
        return "Local passage review currently supports an English meeting language."
    try:
        if nano.unsupported():
            return "Local passage review needs Apple silicon and macOS 14 or later."
        if not nano.runtime_installed():
            return "Download Cohere Large in Speech settings to prepare local passage review."
        if not nano.weights_here(MODEL):
            return "Download Cohere Large in Speech settings to prepare local passage review."
    except Exception as exc:  # noqa: BLE001 - keep paths private
        LOG.warning("Passage model check failed (%s)", type(exc).__name__)
        return "The local passage review model could not be checked. Try again."
    return None


def _text(value: Any, seconds: float) -> str:
    text = str(value or "").strip()
    if not text:
        raise ReviewError("No words were heard in the selected passage.")
    if nano_policy.check(text, seconds):
        raise ReviewError("The local model repeated words. The passage was left as it is.")
    return text


def transcribe(
    samples: Any, config: TranscriptionConfig, *, rate: int = SAMPLE_RATE
) -> dict[str, Any]:
    """Recognize one mono float32 passage and close every engine before returning.

    The service owns selection, source timestamps, transcription locks and saving a proposal.
    A successful result contains text only, with no invented word times or speaker labels.
    """

    import numpy as np

    if (
        rate != SAMPLE_RATE
        or not isinstance(samples, np.ndarray)
        or samples.dtype != np.float32
        or samples.ndim != 1
        or not 0 < len(samples) <= MAX_SECONDS * SAMPLE_RATE
        or not np.isfinite(samples).all()
        or np.max(np.abs(samples)) > 1
    ):
        raise ReviewError("Choose a passage of up to 25 seconds from a 16 kHz recording.")
    if not np.any(samples):
        raise ReviewError("No words were heard in the selected passage.")
    reason = unavailable(config.language)
    if reason:
        raise ReviewError(reason)
    local = replace(config, model=MODEL, offline=True, local_model="", language="en")
    engine = None
    fallback = None
    try:
        engine = nano.NanoTranscriber(local)
        engine.load()
        # One bounded request keeps dictation formatting and long-file segmentation out of review.
        text = engine._recognise(np.ascontiguousarray(samples))
        looped = bool(nano_policy.check(text, len(samples) / SAMPLE_RATE))
        engine.close()
        engine = None
        actual, backend = MODEL, "mlx/gpu"
        if looped:
            if not parakeet.available(parakeet.DEFAULT):
                raise ReviewError(
                    "The local model repeated words and Parakeet is unavailable for recovery."
                )
            fallback = parakeet.ParakeetTranscriber(replace(local, model=parakeet.DEFAULT))
            fallback.load()
            text = " ".join(str(part[2]) for part in fallback.transcribe_samples(samples))
            actual, backend = parakeet.DEFAULT, fallback.backend
        return {
            "text": _text(text, len(samples) / SAMPLE_RATE),
            "requested_model": MODEL,
            "model": actual,
            "backend": backend,
            "fallback_used": looped,
        }
    except ReviewError:
        raise
    except Exception as exc:  # noqa: BLE001 - keep paths and decoder output private
        LOG.warning("Local passage model failed (%s)", type(exc).__name__)
        raise ReviewError("Local passage review failed. The passage was left as it is.") from None
    finally:
        for loaded in (engine, fallback):
            if loaded is not None:
                try:
                    loaded.close()
                except Exception as exc:  # noqa: BLE001 - preserve the original error
                    LOG.warning("Passage model release failed (%s)", type(exc).__name__)
