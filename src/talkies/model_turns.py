"""Whose turn it is at the speech model: dictation first.

The model works on one piece of audio at a time. Work that nobody holds a key for (a file added in
the window, a recording transcribed again) shares it with dictation, so what matters is never to
have more than one piece in front of a dictation: each piece is asked for by itself, and none from
the moment a dictation starts until its words are pasted. The most a dictation can wait is what was
left of one piece when its key went down, and that passes while the user speaks. While a meeting or
a voice note records, whose live transcript needs the model every few seconds, such work takes at
most half of the time.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import chunks
from .live import wav_data_offset

LOG = logging.getLogger(__name__)

TURN_SECONDS = 0.05  # how often it is looked whether the work may go on
REST_MAX_SECONDS = 10.0
RATE = chunks.SAMPLE_RATE


def wait(service: Any, last: float, check: Callable[[], None]) -> float:
    """Wait until the model may be asked for a piece; how long that was. ``last`` is how long the
    last piece took. ``check`` raises when the work is no longer wanted."""

    began = time.monotonic()
    rest_until = began + min(last, REST_MAX_SECONDS)
    while True:
        check()
        active = service.active  # looked at first: as it ends it is in the next two
        # Words already spoken come first: a recording being ended, or waiting for its turn.
        if service._ending or service._finishing:
            pass
        elif active is not None and active.mode in ("meeting", "note"):
            if active.pauses.since is not None or time.monotonic() >= rest_until:
                break
        elif active is None and not service._operation_lock.locked():
            break
        time.sleep(TURN_SECONDS)
    return time.monotonic() - began


class InTurns:
    """A speech model that waits its turn before each piece of a recording. The pieces are cut
    where Parakeet cuts a long recording itself (chunks.py); they are only asked for one at a
    time. A Whisper, which would take the recording whole, gets the same pieces. ``turn`` waits,
    given how long the last piece took. All else is the model's own."""

    def __init__(self, engine: Any, turn: Callable[[float], Any]) -> None:
        self._engine = engine
        self._turn = turn
        self._last = 0.0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    @property
    def transcribe_words(self) -> Any:
        """As the model's own: None for a Whisper, which gives no word times."""

        return self._words if getattr(self._engine, "transcribe_words", None) else None

    @property
    def transcribe_samples(self) -> Any:
        return self._segments if getattr(self._engine, "transcribe_samples", None) else None

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, Any]]:
        hear = self.transcribe_words or self.transcribe_samples
        samples = _more_than_a_piece(audio_path) if hear else None
        if samples is None:
            return self._ask(self._engine.transcribe, audio_path)
        text = " ".join(str(result[2]) for result in hear(samples))
        config = getattr(self._engine, "config", None)
        return text.strip(), {
            "language": getattr(config, "language", None),
            "duration": round(len(samples) / RATE, 2),
            "model": getattr(config, "model", None),
            "backend": self._engine.backend,
        }

    def _ask(self, call: Callable[..., Any], *args: Any) -> Any:
        self._turn(self._last)
        began = time.monotonic()
        try:
            return call(*args)
        finally:
            self._last = time.monotonic() - began

    def _segments(self, samples: Any) -> list[tuple[Any, ...]]:
        found = self._in_pieces(self._engine.transcribe_samples, samples, timed=False)
        return [tuple(result[:3]) for result in found]

    def _words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        return self._in_pieces(self._hearing(careful), samples, timed=True)

    def _hearing(self, careful: bool) -> Callable[..., Any]:
        words = self._engine.transcribe_words
        return functools.partial(words, careful=True) if careful else words

    def _in_pieces(
        self, hear: Callable[..., Any], samples: Any, *, timed: bool
    ) -> list[chunks.Result]:
        """As ParakeetTranscriber takes a long recording: pieces that overlap where no pause was
        found, and the speech a piece left without words heard again, carefully."""

        pieces = chunks.plan(samples, overlap=timed)
        if len(pieces) == 1:
            return [_from(0.0, result) for result in self._ask(hear, samples)]
        results: list[list[chunks.Result]] = []
        for piece in pieces:
            begin, end = piece.start / RATE, piece.end / RATE
            part = samples[piece.start : piece.end]
            silent = chunks.silent(part)
            found = [] if silent else [_from(begin, result) for result in self._ask(hear, part)]
            if timed and found and not any(starts for _start, _end, _text, starts in found):
                # No word times after all (another model stands in): pieces that only meet.
                return self._in_pieces(hear, samples, timed=False)
            gaps = chunks.holes(samples, begin, end, found) if timed and not silent else []
            for gap in gaps:
                found += self._heard_again(samples, *gap)
            if gaps:
                found = chunks.split_at(found, [start for start, _end in gaps])
                found.sort(key=lambda result: result[3][0] if result[3] else result[0])
            results.append(found)
        return chunks.join(pieces, results)

    def _heard_again(self, samples: Any, start: float, end: float) -> list[chunks.Result]:
        first = max(0, int((start - chunks.HOLE_PAD_SECONDS) * RATE))
        part = samples[first : int((end + chunks.HOLE_PAD_SECONDS) * RATE)]
        pieces = chunks.plan(part, chunks.HOLE_MAX_SECONDS)
        hear = self._hearing(careful=True)
        results = [
            [_from(piece.start / RATE, r) for r in self._ask(hear, part[piece.start : piece.end])]
            for piece in pieces
        ]
        found = [_from(first / RATE, result) for result in chunks.join(pieces, results)]
        return chunks.within(found, start, end)


def _from(offset: float, result: Any) -> chunks.Result:
    """A result timed from ``offset``, with a place for word times whether it has them or not."""

    start, end, text, *more = result
    starts = [offset + time for time in more[0]] if more and more[0] else None
    return (offset + start, offset + end, str(text), starts)


def _more_than_a_piece(path: Path) -> Any:
    """The sound of a recording too long to be one piece, mono at 16 kHz; None for a shorter
    one, or a file only the model can say something about."""

    try:
        with path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
        if found is None:
            return None
        offset, channels, rate = found
        if path.stat().st_size - offset <= chunks.MAX_SECONDS * rate * 2 * channels:
            return None
        if rate != RATE:
            from faster_whisper.audio import decode_audio

            return decode_audio(str(path), sampling_rate=RATE)
        import numpy as np

        sound = path.read_bytes()[offset:]
        frames = np.frombuffer(sound[: len(sound) - len(sound) % (2 * channels)], dtype="<i2")
        return (frames.astype(np.float32) / 32768.0).reshape(-1, channels).mean(axis=1)
    except Exception as exc:  # noqa: BLE001 - the model takes the file whole, or says what is wrong
        LOG.warning("Couldn't take a recording in pieces: %s", type(exc).__name__)
        return None
