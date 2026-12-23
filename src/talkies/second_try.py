"""Another way to transcribe speech that came back without a word.

Parakeet now and then returns nothing at all for ordinary speech, and does so again each time it
is given the same audio. So the same audio is not tried twice: it is given to the model a little
differently, and, last, to Whisper where that is downloaded.

Only where the voice detector hears speech: a model pressed to find words in a fan's hum finds
some. And only for the two kinds of recording someone is waiting for the text of, dictations and
commands. When no way finds words the recording is kept and the pill says that it failed
(finishing.keep_for_retry): it never ends in silence.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from .engine_process import make_transcriber
from .live import SegmentTranscriber, find_speech
from .parakeet import is_parakeet
from .transcriber import whisper_installed, whisper_stand_in

LOG = logging.getLogger(__name__)

RATE = 16000
ENOUGH = 0.3  # seconds of speech, by the voice detector, that ought to have given words
LEAD = 0.5  # seconds of silence for "later"
HALVES_FROM = 3.0  # seconds of audio worth cutting in two

Results = list[tuple[Any, ...]]


def speech_seconds(mono: Any) -> float:
    try:
        return sum(end - start for start, end in find_speech(mono, RATE))
    except Exception:  # noqa: BLE001 - no voice detector: nothing to go by
        LOG.warning("Couldn't look for speech in audio without words", exc_info=True)
        return 0.0


def _later(transcribe: SegmentTranscriber, mono: Any) -> Results:
    """The same audio after half a second of silence: other frames, other levels."""

    import numpy as np

    found = transcribe(np.concatenate((np.zeros(round(LEAD * RATE), dtype=np.float32), mono)))
    return [(max(0.0, start - LEAD), max(0.0, end - LEAD), text) for start, end, text, *_ in found]


def _in_two(transcribe: SegmentTranscriber, mono: Any) -> Results:
    """Cut at the quietest tenth of a second of its middle third."""

    import numpy as np

    if len(mono) < HALVES_FROM * RATE:
        return []
    step = RATE // 10
    first = len(mono) // 3
    blocks = (len(mono) // 3) // step
    energy = (mono[first : first + blocks * step].reshape(blocks, step) ** 2).mean(axis=1)
    cut = first + int(np.argmin(energy)) * step + step // 2
    after = cut / RATE
    found = [tuple(result[:3]) for result in transcribe(mono[:cut])]
    return found + [(a + after, b + after, text) for a, b, text, *_ in transcribe(mono[cut:])]


# In this order. No measurement chose it yet: the lab is comparing them on real failures.
WAYS: tuple[tuple[str, Callable[[SegmentTranscriber, Any], Results]], ...] = (
    ("later", _later),
    ("in two", _in_two),
)


def with_another_try(transcribe: SegmentTranscriber, engine: Any) -> SegmentTranscriber:
    """``transcribe`` for a dictation's pieces: one with speech and no words is tried each of
    WAYS. Only Parakeet: Whisper leaves out what its voice detector doesn't hear, however it is
    given the audio."""

    def hear(mono: Any) -> Results:
        found = transcribe(mono)
        if _has_words(found) or not is_parakeet(_model(engine)):
            return found
        seconds = speech_seconds(mono)
        if seconds < ENOUGH:
            return found
        for name, way in WAYS:
            again = way(transcribe, mono)
            if _has_words(again):
                LOG.info("No words for %.1f s of speech; the try %r found them", seconds, name)
                return again
        LOG.warning("No words for %.1f s of speech, whichever way it was tried", seconds)
        return found

    return hear


def whole_file(engine: Any, path: Path) -> tuple[str, dict[str, Any]] | None:
    """The text of a recording whose transcription came back empty, tried every way left;
    ("", ...) when it holds speech all the same, None when it holds none."""

    from faster_whisper.audio import decode_audio

    try:
        mono = decode_audio(str(path), sampling_rate=RATE)
    except Exception:  # noqa: BLE001 - not audio that can be read: nothing to try
        return None
    if speech_seconds(mono) < ENOUGH:
        return None
    samples = getattr(engine, "transcribe_samples", None)
    if samples is not None and is_parakeet(_model(engine)):
        for name, way in WAYS:
            with contextlib.suppress(Exception):  # the next way may do
                if _has_words(found := way(samples, mono)):
                    text = " ".join(str(result[2]).strip() for result in found)
                    return text, {"second_try": name}
        if (heard := _whisper(engine, path)) is not None:
            return heard
    return "", {"speech_without_words": True}


def _whisper(engine: Any, path: Path) -> tuple[str, dict[str, Any]] | None:
    """What Whisper hears, where it is downloaded already: loaded for this one recording, then
    let go of."""

    config = engine.config
    name = whisper_stand_in(config)
    if not whisper_installed(name):
        return None
    whisper = make_transcriber(replace(config, model=f"whisper:{name}", offline=True))
    try:
        text, metadata = whisper.transcribe(path)
    except Exception:  # noqa: BLE001 - it couldn't load or run: the recording is still kept
        LOG.warning("Whisper couldn't stand in for a recording without words", exc_info=True)
        return None
    finally:
        with contextlib.suppress(Exception):
            whisper.close()
    return (text, {**metadata, "second_try": "whisper"}) if text.strip() else None


def _model(engine: Any) -> str:
    return str(getattr(getattr(engine, "config", None), "model", "") or "")


def _has_words(found: Results) -> bool:
    return any(str(result[2]).strip() for result in found)
