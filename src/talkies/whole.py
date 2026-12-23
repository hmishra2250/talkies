"""A dictation's text from the whole recording, where that adds no wait anyone would notice.

A dictation is transcribed in pieces while it is spoken (live.LiveTranscript), so that only its
last few seconds are left when the key is let go. But a speech model hears less around each cut:
on the user's own dictations the whole recording gave 3.4% word errors against 4.9% for the joined
pieces with Whisper small.en on Linux, and 2.7% against 3.4% with Parakeet on the Mac (52 and 41
dictations of December 2026, against another model's transcripts, not a person's).

So once the key is up the whole recording is transcribed instead of its last piece, if this
computer is expected to be quick enough about it: at most BUDGET seconds longer than the last
piece alone would take. What to expect comes from how long its last few pieces took, most of them
of this very dictation, so a busy or hot computer is seen as it is. Otherwise, and whenever the
whole comes back with less than the pieces had, the pieces are the text, as before.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .live import LiveTranscript, Segment, SegmentTranscriber, wav_data_offset
from .nano import is_nano
from .qwen import is_qwen

LOG = logging.getLogger(__name__)

# The wait the better text may add, in seconds. Half of the user's dictations took 0.35 s or less
# from the key to the paste on the Mac (0.75 s logged, 0.40 of it putting the clipboard back after
# the text was in): 0.3 more keeps the usual wait well under a second, where a pause is noticed
# but doesn't break the thought. Chosen from those times; not yet from a trial with the setting on.
BUDGET = 0.3
# A pass over some audio costs about what this many seconds more of it would: 269 ms for 8 s, 433
# for 12, 593 for 24 (Parakeet on a busy M5). From a short piece to a long recording this expects
# too much rather than too little.
OVERHEAD = 8.0
RECENT = 3  # passes looked back on; the slowest of them counts
# The whole is not used when it has fewer than this share of the words the pieces had: Parakeet
# now and then leaves a sentence out.
ENOUGH_WORDS = 0.75


def suits(engine: Any) -> bool:
    """Whether the whole recording was compared with the pieces for ``engine``'s kind of model:
    Whisper and Parakeet. Nano and Qwen3-ASR are left as they are."""

    model = getattr(getattr(engine, "config", None), "model", None)
    return bool(model) and not is_nano(model) and not is_qwen(model)


class Pace:
    """How long this computer has been taking to transcribe, in its last few passes."""

    def __init__(self) -> None:
        self._engine: tuple[str, str] | None = None
        self._recent: deque[tuple[float, float]] = deque(maxlen=RECENT)

    def timed(self, engine: Any) -> SegmentTranscriber:
        """``engine.transcribe_samples``, each pass noted (but not one that loads the model)."""

        def transcribe(samples: Any) -> list[tuple[float, float, str]]:
            loaded = bool(engine.loaded)
            began = time.monotonic()
            found = engine.transcribe_samples(samples)
            if loaded:
                self.note(engine, len(samples) / 16000, time.monotonic() - began)
            return found

        return transcribe

    def note(self, engine: Any, seconds: float, took: float) -> None:
        if self._engine != _identity(engine):
            self._engine = _identity(engine)
            self._recent.clear()
        self._recent.append((seconds, took))

    def expected(self, engine: Any, seconds: float) -> float | None:
        """How long ``seconds`` of audio should take now; None when nothing says."""

        recent = tuple(self._recent)
        if not recent or self._engine != _identity(engine):
            return None
        return max(took * (OVERHEAD + seconds) / (OVERHEAD + heard) for heard, took in recent)


def _identity(engine: Any) -> tuple[str, str]:
    return str(getattr(getattr(engine, "config", None), "model", "")), str(engine.backend)


class WholeTranscript(LiveTranscript):
    """A LiveTranscript of one person dictating that ends with the whole recording, in budget."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        expected: Callable[[float], float | None],
        **options: Any,
    ) -> None:
        super().__init__(path, transcribe, **options)
        self._expected = expected  # seconds of audio -> seconds it should take
        self.way = "pieces"  # ... or "whole": where the text came from

    def finish(self) -> list[Segment]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self.error is None:
            try:
                with self._working:
                    self._read_new()
                    if self._segments:  # nothing said before now: the last piece is the whole
                        self._hear_whole()
            except Exception:  # noqa: BLE001 - the pieces are still there
                LOG.warning("Couldn't transcribe the whole dictation; joining its pieces")
        return super().finish()

    def _hear_whole(self) -> None:
        """Put the whole recording's text in place of the pieces', if it is expected in time and
        comes back whole. Then nothing is left pending for the last piece."""

        rest = self._pending
        left = 0.0 if rest is None or self._silent(rest) else len(rest) / self.rate
        samples = self._recording()
        seconds = len(samples) / self.rate
        wait = self._expected(seconds)
        alone = self._expected(left) if left else 0.0
        if wait is None or alone is None or wait - alone > BUDGET:
            LOG.info(
                "Dictation of %.1f s joined from its pieces: the whole was expected to take %s, "
                "%s alone for the last %.1f s",
                seconds,
                _seconds(wait),
                _seconds(alone),
                left,
            )
            return
        began = time.monotonic()
        found = self._mixed(samples, 0.0)
        took = time.monotonic() - began
        words, before = _words(found), _words(self._segments)
        if words < ENOUGH_WORDS * before:
            LOG.warning(
                "Dictation of %.1f s joined from its pieces: transcribed whole it had %d words "
                "where its pieces already had %d",
                *(seconds, words, before),
            )
            return
        with self._lock:
            self._segments = found
        self.seams = []
        self._pending = None
        self.way = "whole"
        LOG.info(
            "Dictation of %.1f s transcribed whole in %.2f s (expected %.2f s, %.2f s alone for "
            "the last %.1f s)",
            *(seconds, took, wait, alone, left),
        )

    def _recording(self) -> Any:
        """All of the recording read so far, a row for each frame."""

        import numpy as np

        with self.path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
            assert found is not None  # its pieces came from it
            offset, channels, _rate = found
            handle.seek(offset)
            data = handle.read(self._read_bytes)
        frames = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
        return frames.astype(np.float32) / 32768.0


def _words(segments: list[Segment]) -> int:
    return sum(len(segment.text.split()) for segment in segments)


def _seconds(value: float | None) -> str:
    return "an unknown time" if value is None else f"{value:.2f} s"
