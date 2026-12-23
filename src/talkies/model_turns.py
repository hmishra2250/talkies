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

import contextlib
import functools
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from . import chunks
from .live import wav_data_offset

LOG = logging.getLogger(__name__)

TURN_SECONDS = 0.05  # how often it is looked whether the work may go on
REST_MAX_SECONDS = 10.0
RATE = chunks.SAMPLE_RATE
READ_FRAMES = 60 * RATE


class ModelTurns:
    """The one line for pieces that no key is held for: a file and a recording transcribed again
    may run at the same time, and never have two pieces out between them."""

    def __init__(self, service: Any) -> None:
        self._service = service
        self._line: list[object] = []  # who asks, in the order they came
        self._lock = threading.Lock()
        self._rest_until = 0.0  # after the last piece, whoever it was for

    @contextlib.contextmanager
    def turn(self, check: Callable[[], None] = lambda: None) -> Iterator[float]:
        """Have the model for one piece, once it is this one's turn: how long that took to come.
        ``check`` raises when the work is no longer wanted."""

        mine = object()
        came = time.monotonic()
        with self._lock:
            self._line.append(mine)
        try:
            while True:
                check()
                with self._lock:
                    first = self._line[0] is mine
                if first and self._free():  # and it stays first until its piece is done
                    break
                time.sleep(TURN_SECONDS)
            began = time.monotonic()
            try:
                yield began - came
            finally:
                ended = time.monotonic()
                self._rest_until = ended + min(ended - began, REST_MAX_SECONDS)
        finally:
            with self._lock:
                self._line.remove(mine)

    def _free(self) -> bool:
        """No dictation is under way, and a meeting or voice note has had its half."""

        service = self._service
        active = service.active  # looked at first: as it ends it is in the next two
        # Words already spoken come first: a recording being ended, or waiting for its turn.
        if service._ending or service._finishing:
            return False
        if active is None:
            return not service._operation_lock.locked()
        if active.mode not in ("meeting", "note"):
            return False
        return active.pauses.since is not None or time.monotonic() >= self._rest_until


class InTurns:
    """A speech model that waits its turn before each piece of a recording. The pieces are cut
    where Parakeet cuts a long recording itself (chunks.py); they are only asked for one at a
    time. A Whisper, which would take the recording whole, gets the same pieces. ``turn`` is held
    for each (ModelTurns.turn). All else is the model's own."""

    def __init__(self, engine: Any, turn: Callable[[], AbstractContextManager[Any]]) -> None:
        self._engine = engine
        self._turn = turn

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
        with self._turn():
            return call(*args)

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
        return _mono(path, offset, channels)
    except Exception as exc:  # noqa: BLE001 - the model takes the file whole, or says what is wrong
        LOG.warning("Couldn't take a recording in pieces: %s", type(exc).__name__)
        return None


def _mono(path: Path, offset: int, channels: int) -> Any:
    """The channels of a 16-bit WAV mixed into one, a part at a time: an hour in stereo would
    take 1.4 GB for a moment at once, and 230 MB as it is returned."""

    import numpy as np

    size = 2 * channels
    mixed = np.zeros((path.stat().st_size - offset) // size, dtype=np.float32)
    with path.open("rb") as handle:
        handle.seek(offset)
        for first in range(0, len(mixed), READ_FRAMES):
            sound = handle.read(min(READ_FRAMES, len(mixed) - first) * size)
            part = np.frombuffer(sound[: len(sound) - len(sound) % size], dtype="<i2")
            part = (part.astype(np.float32) / 32768.0).reshape(-1, channels).mean(axis=1)
            mixed[first : first + len(part)] = part
    return mixed
