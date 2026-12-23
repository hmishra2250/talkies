"""The two ends of a recording: when the microphone's sound first arrives, and when the last word
is over.

A recorder that has started isn't yet hearing: a Bluetooth headset can take a second to switch its
microphone on, and what is said meanwhile is lost whatever the screen says. Opening watches the
WAV as it grows and says when sound is in it, so "Listening" is shown and the start sound played
only then. And a key is often let go on the last syllable: last_word goes on recording for a
moment, until the speaker is quiet.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

# An opening longer than this is worth a word: which microphone is awaited, and another one.
SLOW_SECONDS = 0.3
# The longest a recording goes on after the key is let go. One Handy user who counted
# (cjpais/Handy issue 1983) lost the end of 1 in 20 dictations with 350 ms and most with none.
TAIL_SECONDS = 0.35
QUIET_SECONDS = 0.1  # this long without speech, and the last word is over
RESTED_SECONDS = 0.15  # quiet for this long when the key is let go: nothing to wait for
_BLOCK_SECONDS = 0.02
_LOOK_BACK_SECONDS = 5.0  # how much of the recording says what speech and quiet sound like here


class GrowingWav:
    """A 16-bit WAV read while it is being written."""

    def __init__(self, path: Path, *, sample_rate: int, channels: int) -> None:
        self.path = path
        self.bytes_per_second = 2 * channels * sample_rate
        self._start: int | None = None  # where the samples begin
        self._read = 0  # bytes of samples returned so far

    def new(self, *, last: float | None = None) -> bytes:
        """The samples written since the last call; only the ``last`` seconds of them if given."""

        try:
            with self.path.open("rb") as handle:
                if self._start is None:
                    found = handle.read(4096).find(b"data")
                    if found < 0:
                        return b""
                    self._start = found + 8
                size = handle.seek(0, 2) - self._start
                size -= size % 2
                begin = self._read
                if last is not None:
                    begin = max(begin, size - int(last * self.bytes_per_second / 2) * 2)
                if size <= begin:
                    return b""
                handle.seek(self._start + begin)
                data = handle.read(size - begin)
        except OSError:
            return b""
        self._read = begin + len(data)
        return data

    @property
    def seconds(self) -> float:
        """How much had been written at the last call of new()."""
        return self._read / self.bytes_per_second


class Opening:
    """Waits for a recording's first sound, on a thread of its own.

    ``heard`` is called once, with the seconds it took; ``slow`` once if that is over
    SLOW_SECONDS. Neither after stop(), which waits for one under way. The wait is also over once
    ``ended`` answers that no sound will come. Sound is a sample that
    isn't zero: a microphone being switched on, or muted by a switch, delivers exact zeros, and
    any other is never that quiet.
    """

    POLL_SECONDS = 0.01

    def __init__(
        self,
        wav: GrowingWav,
        *,
        heard: Callable[[float], None],
        slow: Callable[[], None],
        ended: Callable[[], bool] = lambda: False,
        began: float | None = None,
    ) -> None:
        self._wav = wav
        self._on_heard, self._on_slow, self._ended = heard, slow, ended
        self.began = time.monotonic() if began is None else began
        self.took: float | None = None  # seconds to the first sound, once it has come
        self.told = False  # heard() has been called
        self._stopped = threading.Event()
        self._telling = threading.RLock()  # held while something is said about the opening
        self._thread = threading.Thread(target=self._run, name="talkies-opening", daemon=True)

    def start(self) -> None:
        """Begin to wait. If sound has come already, ``heard`` is called before this returns."""

        if self.sounding():
            self._tell_heard()
        else:
            self._thread.start()

    def stop(self) -> None:
        """No more calls once this returns."""

        self._stopped.set()
        with self._telling:
            pass

    def unless_heard(self, say: Callable[[], None]) -> None:
        """Say something that is only true while nothing has been heard yet."""

        with self._telling:
            if self.took is None and not self._stopped.is_set():
                say()

    def _tell_heard(self) -> None:
        with self._telling:
            if not self._stopped.is_set():
                self.told = True
                self._on_heard(self.took or 0.0)

    def sounding(self) -> bool:
        """Whether sound has come, looking once more if it hadn't."""

        if self.took is None and self._wav.new().strip(b"\0"):
            self.took = time.monotonic() - self.began
        return self.took is not None

    def _run(self) -> None:
        told = False
        while not self._stopped.is_set():
            if self.sounding():
                self._tell_heard()
                return
            if self._ended():
                return
            waited = time.monotonic() - self.began
            if not told and waited >= SLOW_SECONDS:
                told = True
                self.unless_heard(self._on_slow)
            # A muted microphone may never sound: don't look 100 times a second for an hour.
            self._stopped.wait(self.POLL_SECONDS if waited < 3 else 0.1)


def last_word(
    wav: GrowingWav,
    *,
    hurry: Callable[[], bool] = lambda: False,
    longest: float = TAIL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Any] = time.sleep,
) -> float:
    """Let the recording go on until the speaker is quiet; the seconds that took.

    None at all when they had already stopped, and never more than ``longest``. ``hurry`` ends it
    at once (the key was pressed again). What the file holds is a little behind the microphone,
    so quiet counts only in audio that arrived after this began.
    """

    import numpy as np

    began = clock()
    block = max(1, int(wav.bytes_per_second * _BLOCK_SECONDS) // 2)

    def levels(pcm: bytes) -> Any:
        samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32)
        whole = len(samples) // block * block
        # Counted back from the end, so the last block is always a full one.
        rows = samples[len(samples) - whole :].reshape(-1, block)
        return 20 * np.log10(np.sqrt((rows**2).mean(axis=1)) + 0.5)

    heard = wav.new(last=_LOOK_BACK_SECONDS)
    before = levels(heard)
    if len(before) == 0:
        return 0.0  # nothing recorded yet: nothing to finish
    floor, speech = np.percentile(before, 10), np.percentile(before, 90)
    loud = floor + max(8.0, 0.4 * (speech - floor))
    if not (before[-round(RESTED_SECONDS / _BLOCK_SECONDS) :] > loud).any():
        return 0.0
    after = b""
    quiet = round(QUIET_SECONDS / _BLOCK_SECONDS)
    while (waited := clock() - began) < longest and not hurry():
        sleep(0.01)
        after += wav.new()
        fresh = levels(after)
        if len(fresh) >= quiet and not (fresh[-quiet:] > loud).any():
            break
    return waited
