"""Another way to transcribe speech that came back without a word.

Parakeet now and then returns nothing at all for ordinary speech, and does so again each time it
is given the same audio. So the same audio is not tried twice: it is given to the model again a
little differently.

Only where the voice detector hears speech: a model pressed to find words in a fan's hum finds
some. And only for dictations, whose text someone is waiting for: so all the tries for one share a
limit, and end when it is cancelled. When no way finds words the recording is kept and the pill
says that it failed (finishing.keep_for_retry): it never ends in silence.

Whisper, where it is downloaded, finds words more often than either way here. It isn't asked yet:
a second model beside Parakeet needs a look at the memory left, a process of its own and the
recording's own language first.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .heard import for_detector
from .live import SegmentTranscriber, speech_finder
from .parakeet import is_parakeet

LOG = logging.getLogger(__name__)

RATE = 16000
ENOUGH = 0.3  # seconds of speech, by the voice detector, that ought to have given words
LEAD = 0.5  # seconds of silence for "later"
HALVES_FROM = 3.0  # seconds of audio worth cutting in two
# Words for each second of speech, pauses left out: with fewer a try may have come back half empty
# too, and the next is asked as well. Few complete transcripts of ordinary English have fewer; one
# that does only costs another try. Not yet checked with the voice detector's own seconds.
THIN = 2.2
# Seconds all the tries for one recording may take together. None is begun after that; one under
# way can't be stopped, so the wait can be longer by one pass over a piece. Waiting for the model
# while it transcribes something else counts too.
LIMIT = 5.0
# Seconds of speech without words in one piece from which Talkies says that words may be missing.
# Under this it is as likely a cough or a breath, and several of those in a long dictation don't
# add up to a word. Chosen, not measured.
WORTH_SAYING = 1.0

Results = list[tuple[Any, ...]]


def speech_seconds(mono: Any, engine: Any) -> float:
    try:
        return sum(end - start for start, end in speech_finder(engine)(mono, RATE))
    except Exception:  # noqa: BLE001 - no voice detector: nothing to go by
        LOG.warning("Couldn't look for speech in audio without words", exc_info=True)
        return 0.0


class _Over(Exception):
    """No time is left for another pass, or nobody waits for it any more."""

    found: Results = []  # what a way had found by then ...
    left: Any = None  # ... and the audio it had not come to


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
    try:
        rest = transcribe(mono[cut:])
    except _Over as over:
        over.found, over.left = found, mono[cut:]
        raise
    return found + [(a + after, b + after, text) for a, b, text, *_ in rest]


# In this order, by how many of the words each brought back in the few recordings of this kind there
# are. Too few to be sure of: more are to be compared.
WAYS: tuple[tuple[str, Callable[[SegmentTranscriber, Any], Results]], ...] = (
    ("later", _later),
    ("in two", _in_two),
)


class Tries:
    """The tries for one recording. Only Parakeet's: Whisper leaves out what its voice detector
    doesn't hear, however it is given the audio."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self._left = LIMIT
        self._cancelled = threading.Event()
        self.unheard = 0.0  # seconds of speech that no way found words in
        self.missing = 0.0  # ... of which in pieces with WORTH_SAYING of it: only this is told

    def give_up(self) -> None:
        """The recording was cancelled: no more tries, once the pass under way is over."""

        self._cancelled.set()

    def noted(self) -> dict[str, float]:
        """What the recording's details say of the speech without words, in seconds: with it the
        pill and History say so, and History offers to transcribe the recording again."""

        return {"words_missing": round(self.missing, 1)} if self.missing else {}

    def again(self, transcribe: SegmentTranscriber, mono: Any) -> tuple[str, Results] | None:
        """Which of WAYS found words in ``mono``, for which ``transcribe`` gave none, and what:
        the first that finds enough for the speech in it, else the one that finds the most. None
        when there is no speech, or no way finds words."""

        if not is_parakeet(_model(self._engine)) or self._cancelled.is_set():
            return None
        speech = speech_seconds(mono, self._engine)
        if speech < ENOUGH:
            return None

        def limited(part: Any) -> Results:
            if self._left <= 0 or self._cancelled.is_set():
                raise _Over
            began = time.monotonic()
            try:
                return list(transcribe(part))
            finally:
                self._left -= time.monotonic() - began

        best: tuple[str, Results] | None = None
        missed = 0.0  # seconds of speech in audio that ``best`` had not come to
        for name, way in WAYS:
            try:
                found = way(limited, mono)
            except _Over as over:
                if _words(over.found) > (_words(best[1]) if best else 0):
                    best, missed = (name, over.found), speech_seconds(over.left, self._engine)
                break
            except Exception:  # noqa: BLE001 - the next way may do
                LOG.warning("The try %r failed for speech without words", name, exc_info=True)
                continue
            if _words(found) > (_words(best[1]) if best else 0):
                best = name, found
            if _words(found) >= THIN * speech:
                break
        missed = missed if best else speech
        self.unheard += missed
        self.missing += missed if missed >= WORTH_SAYING else 0.0
        if best is None:
            LOG.warning("No words for %.1f s of speech, whichever way it was tried", speech)
        else:
            LOG.info(
                "No words for %.1f s of speech at first; the try %r found %d (%.1f s not tried)",
                *(speech, best[0], _words(best[1]), missed),
            )
        return best

    def whole_file(self, path: Path) -> tuple[str, dict[str, Any]] | None:
        """The text of a recording whose transcription came back empty; ("", ...) when it holds
        speech all the same, None when it holds none. Its pieces, once tried, aren't again."""

        if self.unheard:
            return "", {"speech_without_words": True}
        try:
            mono = for_detector(path)
        except Exception:  # noqa: BLE001 - not audio that can be read: nothing to try
            return None
        samples = getattr(self._engine, "transcribe_samples", None)
        again = self.again(samples, mono) if samples is not None else None
        if again is not None:
            text = " ".join(str(result[2]).strip() for result in again[1])
            return text, {"second_try": again[0], **self.noted()}
        if self.unheard or speech_seconds(mono, self._engine) >= ENOUGH:
            return "", {"speech_without_words": True}
        return None


def _model(engine: Any) -> str:
    return str(getattr(getattr(engine, "config", None), "model", "") or "")


def _words(found: Results) -> int:
    return sum(len(str(result[2]).split()) for result in found)
