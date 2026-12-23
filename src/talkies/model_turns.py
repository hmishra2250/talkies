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
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import chunks
from .live import wav_data_offset
from .transcriber import in_language, keep_heard, whisper_language

LOG = logging.getLogger(__name__)

TURN_SECONDS = 0.05  # how often it is looked whether the work may go on
REST_MAX_SECONDS = 10.0
RATE = chunks.SAMPLE_RATE
PIECE = int(chunks.MAX_SECONDS * RATE)
SURE = 0.5  # of a language, from 0 to 1: under it faster-whisper would look further too
READ_FRAMES = 60 * RATE
# Between two stretches of speech (live.find_speech): half a second of silence parts them, less a
# tenth that each is given at either end.
PARTED_SECONDS = 0.3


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

    def wait(self) -> None:
        """Until a piece could be asked for: for work that isn't the speech model's."""

        with self.turn():
            pass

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


def hears_the_language(engine: Any) -> bool:
    """Whether Settings leave the language to the model."""

    return whisper_language(getattr(getattr(engine, "config", None), "language", None)) is None


def one_language(
    engine: Any, stretches: Iterable[Any], turn: Callable[[], AbstractContextManager[Any]]
) -> tuple[str, float] | None:
    """The language of a recording heard in pieces, and how sure the model is of it. Decided once,
    as for a recording given whole: left to itself a Whisper would hear a language in each piece,
    and could write the middle of a recording in another, or translate it.

    From the first of ``stretches`` with speech in it, and from the next one too if the model isn't
    sure of the first. None if there is nothing to decide: Settings or the mode name a language, the
    model knows only one, or it hears the language for itself as Parakeet does."""

    ask = getattr(engine, "spoken_language", None)
    if ask is None or not hears_the_language(engine):
        return None
    unsure = None
    for stretch in stretches:
        if chunks.silent(stretch):
            continue
        with turn():
            heard = ask(stretch)
        if heard is None:
            return None
        if not heard[0]:  # no speech in it
            continue
        if unsure is None and heard[1] < SURE:
            unsure = heard
            continue
        return max(unsure or heard, heard, key=lambda found: found[1])
    return unsure


class InTurns:
    """A speech model that waits its turn before each piece of a recording. The pieces are cut
    and joined as Parakeet does it with a long recording (chunks.hear); they are only asked for
    one at a time. A Whisper, which would take the recording whole, gets the same pieces.
    ``turn`` is held for each (ModelTurns.turn), and for each question to the voice detector in the
    model's process, which a dictation would wait for too. All else is the model's own."""

    def __init__(self, engine: Any, turn: Callable[[], AbstractContextManager[Any]]) -> None:
        self._engine = engine
        self._turn = turn
        self._language: tuple[str, float] | None = None  # heard, where that was left to it

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    @property
    def transcribe_words(self) -> Any:
        """As the model's own: None for a Whisper, which gives no word times."""

        return self._words if getattr(self._engine, "transcribe_words", None) else None

    @property
    def transcribe_samples(self) -> Any:
        return self._segments if getattr(self._engine, "transcribe_samples", None) else None

    @property
    def speech(self) -> Any:
        """As the model's own (live.speech_finder): None where it has no process to ask."""

        return self._speech if getattr(self._engine, "speech", None) else None

    def _speech(self, samples: Any, rate: int) -> list[tuple[float, float]]:
        """Asked about a piece at a time: one side of a meeting can be without words for long."""

        found: list[tuple[float, float]] = []
        for first in range(0, len(samples), PIECE):
            at = first / rate
            heard = self._ask(self._engine.speech, samples[first : first + PIECE], rate)
            spans = [(at + start, at + end) for start, end in heard]
            if found and spans and spans[0][0] - found[-1][1] < PARTED_SECONDS:
                spans[0] = (found.pop()[0], spans[0][1])  # the cut was in the middle of it
            found += spans
        return found

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, Any]]:
        hear = self.transcribe_words or self.transcribe_samples
        samples = _more_than_a_piece(audio_path) if hear else None
        if samples is None:
            return self._ask(self._engine.transcribe, audio_path)
        text = " ".join(str(result[2]) for result in hear(samples))
        config = getattr(self._engine, "config", None)
        language, sure = self._language or (getattr(self._engine, "language", None), None)
        return text.strip(), {
            "language": language or getattr(config, "language", None),
            **({"language_probability": sure} if sure is not None else {}),
            "duration": round(len(samples) / RATE, 2),
            "model": getattr(config, "model", None),
            "backend": self._engine.backend,
        }

    def _ask(self, call: Callable[..., Any], *args: Any) -> Any:
        with self._turn():
            return call(*args)

    def _segments(self, samples: Any) -> list[tuple[Any, ...]]:
        # By its word times where it has them, as the model joins a long recording itself.
        timed = self.transcribe_words is not None
        return [result[:3] for result in self._hear(samples, words=timed)]

    def _words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        return self._hear(samples, words=True, careful=careful)

    def _hear(self, samples: Any, *, words: bool, careful: bool = False) -> list[chunks.Result]:
        engine = self._engine
        if len(samples) > PIECE:  # else it is one piece, as if it were given whole
            parts = (samples[at : at + PIECE] for at in range(0, len(samples), PIECE))
            self._language = one_language(engine, parts, self._turn)
        if self._language is not None:  # a Whisper, which has no word times
            engine, words = in_language(engine, self._language[0]), False
        timed = words

        def recognise(audio: Any, careful: bool) -> list[Any]:
            nonlocal timed
            if not words:
                return self._ask(engine.transcribe_samples, audio)
            options = {"careful": True} if careful else {}
            found = self._ask(functools.partial(engine.transcribe_words, **options), audio)
            if found and not any(more and more[0] for _start, _end, _text, *more in found):
                timed = False  # a Whisper has the meetings or stands in, or none came this time
            return found

        ask = getattr(engine, "speech_chances", None)
        chances = functools.partial(self._ask, ask) if ask is not None else None
        found = chunks.hear(samples, recognise, lambda: timed, careful=careful, chances=chances)
        # As the model does for a whole recording: a line made up in piece after piece.
        heard, _dropped = keep_heard([SimpleNamespace(text=r[2], result=r) for r in found])
        return [segment.result for segment in heard]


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
            part = _mix(handle.read(min(READ_FRAMES, len(mixed) - first) * size), channels)
            mixed[first : first + len(part)] = part
    return mixed


def stretches(path: Path) -> Iterator[Any]:
    """The sound of a 16 kHz WAV, mono, as much at a time as a piece may be long."""

    with path.open("rb") as handle:
        found = wav_data_offset(handle.read(4096))
        if found is None:
            return
        offset, channels, _rate = found
        handle.seek(offset)
        while sound := handle.read(PIECE * 2 * channels):
            yield _mix(sound, channels)


def _mix(sound: bytes, channels: int) -> Any:
    import numpy as np

    samples = np.frombuffer(sound[: len(sound) - len(sound) % (2 * channels)], dtype="<i2")
    return (samples.astype(np.float32) / 32768.0).reshape(-1, channels).mean(axis=1)
