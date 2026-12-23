"""Another way to transcribe speech that came back without a word.

Parakeet now and then returns nothing at all for ordinary speech, and does so again each time it
is given the same audio. So the same audio is not tried twice: it is given to Whisper, where that
is downloaded, and else to the model again a little differently.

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
# Words for each second of speech, pauses left out: with fewer a try may have come back half empty
# too, and the next is asked as well. Few complete transcripts of ordinary English have fewer; one
# that does only costs another try. Not yet checked with the voice detector's own seconds.
THIN = 2.2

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


def _whisper(engine: Any, mono: Any) -> Results:
    """What Whisper hears, where it is downloaded already: loaded for this once, then let go of."""

    name = whisper_stand_in(engine.config)
    if not whisper_installed(name):
        return []
    whisper = make_transcriber(replace(engine.config, model=f"whisper:{name}", offline=True))
    try:
        return list(whisper.transcribe_samples(mono))
    finally:
        with contextlib.suppress(Exception):
            whisper.close()


# In this order, by how many of the words each brought back in the few recordings of this kind there
# are. Too few to be sure of: more are to be compared.
WAYS: tuple[tuple[str, Callable[[SegmentTranscriber, Any, Any], Results]], ...] = (
    ("whisper", lambda _transcribe, engine, mono: _whisper(engine, mono)),
    ("later", lambda transcribe, _engine, mono: _later(transcribe, mono)),
    ("in two", lambda transcribe, _engine, mono: _in_two(transcribe, mono)),
)


def _another_way(
    transcribe: SegmentTranscriber, engine: Any, mono: Any, speech: float
) -> tuple[str, Results] | None:
    """The first of WAYS that finds words, and enough of them for ``speech`` seconds of it; else
    the one that found the most. None when none finds any."""

    best: tuple[str, Results] | None = None
    for name, way in WAYS:
        try:
            found = way(transcribe, engine, mono)
        except Exception:  # noqa: BLE001 - the next way may do
            LOG.warning("The try %r failed for speech without words", name, exc_info=True)
            continue
        if _words(found) > (_words(best[1]) if best else 0):
            best = name, found
        if _words(found) >= THIN * speech:
            break
    if best is None:
        LOG.warning("No words for %.1f s of speech, whichever way it was tried", speech)
    else:
        LOG.info(
            "No words for %.1f s of speech at first; the try %r found %d",
            *(speech, best[0], _words(best[1])),
        )
    return best


def with_another_try(transcribe: SegmentTranscriber, engine: Any) -> SegmentTranscriber:
    """``transcribe`` for a dictation's pieces: one with speech and no words is tried each of
    WAYS. Only Parakeet: Whisper leaves out what its voice detector doesn't hear, however it is
    given the audio."""

    def hear(mono: Any) -> Results:
        found = transcribe(mono)
        if _words(found) or not is_parakeet(_model(engine)):
            return found
        speech = speech_seconds(mono)
        again = _another_way(transcribe, engine, mono, speech) if speech >= ENOUGH else None
        return again[1] if again else found

    return hear


def whole_file(engine: Any, path: Path) -> tuple[str, dict[str, Any]] | None:
    """The text of a recording whose transcription came back empty, tried every way left;
    ("", ...) when it holds speech all the same, None when it holds none."""

    from faster_whisper.audio import decode_audio

    try:
        mono = decode_audio(str(path), sampling_rate=RATE)
    except Exception:  # noqa: BLE001 - not audio that can be read: nothing to try
        return None
    speech = speech_seconds(mono)
    if speech < ENOUGH:
        return None
    samples = getattr(engine, "transcribe_samples", None)
    if samples is not None and is_parakeet(_model(engine)):
        again = _another_way(samples, engine, mono, speech)
        if again is not None:
            text = " ".join(str(result[2]).strip() for result in again[1])
            return text, {"second_try": again[0]}
    return "", {"speech_without_words": True}


def _model(engine: Any) -> str:
    return str(getattr(getattr(engine, "config", None), "model", "") or "")


def _words(found: Results) -> int:
    return sum(len(str(result[2]).split()) for result in found)
