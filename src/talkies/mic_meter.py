"""How loud the microphone is right now, for the level bar in setup, and nothing else.

Choosing a microphone needs an answer to "does it hear me?" before the first dictation. This
opens the chosen microphone, turns each fraction of a second of sound into one number and drops
the sound: no file is written, nothing is transcribed, and only the last number is kept.

It runs only while somebody is looking. The page asks for the level several times a second while
its microphone step is on screen; a second and a half without being asked closes the microphone,
as do the page saying it is done, a recording starting, and three minutes in any case (a window
left open on the step must not leave the microphone on).
"""

from __future__ import annotations

import array
import contextlib
import logging
import os
import select
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from .audio import AudioError, FfmpegMissing, _input_args, recorder_kind
from .config import AudioConfig
from .overlay import mic_level
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

RATE = 16000
UNASKED_SECONDS = 1.5
LONGEST_SECONDS = 180.0
# Loud enough, for long enough, to be somebody speaking rather than a knock on the desk.
HEARD_LEVEL = 0.3
HEARD_SECONDS = 0.4
# Not one sample other than zero for this long: a muted input, or macOS sending silence because
# the microphone isn't allowed. A quiet room is never exactly zero.
SILENT_SECONDS = 2.5
FALL_PER_SECOND = 2.5  # how fast the bar falls after a loud moment


class Source(Protocol):
    def read(self) -> bytes | None:
        """Some 16-bit mono sound; b"" when there is none yet, None when the device ended."""

    def close(self) -> None: ...


class _FfmpegSource:
    """The microphone through the ffmpeg program, as recordings use it, into a pipe."""

    def __init__(self, device: str) -> None:
        command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
        command += [*_input_args(device, IS_MACOS), "-ac", "1", "-ar", str(RATE)]
        command += ["-f", "s16le", "-flush_packets", "1", "pipe:1"]
        try:
            self._process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
        except FileNotFoundError as exc:
            raise FfmpegMissing from exc

    def read(self) -> bytes | None:
        assert self._process.stdout is not None
        ready, _, _ = select.select([self._process.stdout], [], [], 0.2)
        if not ready:
            return b""
        return os.read(self._process.stdout.fileno(), 8192) or None

    def problem(self) -> str:
        """What ffmpeg said as it ended, in one line."""

        assert self._process.stderr is not None
        with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):
            self._process.wait(timeout=1)
            said = self._process.stderr.read().decode("utf-8", errors="replace").strip()
            return said.splitlines()[-1][:200] if said else ""
        return ""

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(timeout=2)
        for stream in (self._process.stdout, self._process.stderr):
            if stream is not None:
                stream.close()


def open_microphone(device: str, config: AudioConfig) -> Source:
    """The device a recording would open, with the recorder a recording would use."""

    kind = recorder_kind(config)
    if kind == "ffmpeg":
        return _FfmpegSource(device)
    from .capture import DeviceSource

    def through_pyav() -> Source:
        return DeviceSource(device, sample_rate=RATE, channels=1)

    if kind == "native":  # a Mac, which may have no ffmpeg program at all
        from . import mic

        if (helper := mic.ready()) is not None:
            with contextlib.suppress(OSError):  # it can't be run at all
                return mic.start(helper, device, sample_rate=RATE, instead=through_pyav)
    return through_pyav()


def peak_of(pcm: bytes) -> float:
    """The loudest sample, 0..1 of full scale."""

    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return max((abs(sample) for sample in samples), default=0) / 32768


def what_failed(exc: Exception) -> dict[str, str]:
    """Why there is no level: ``error`` for the log, and ``says`` for the page when the reason is
    in Talkies' own words (it has a title, as for a notification), not a library's."""

    error = str(exc) or type(exc).__name__
    return {"error": error, "says": error} if hasattr(exc, "title") else {"error": error}


class MicMeter:
    """The level of one microphone at a time, while somebody asks for it."""

    def __init__(
        self,
        open_source: Callable[[str], Source],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._open = open_source
        self._clock = clock
        self._lock = threading.Lock()
        self._run: _Run | None = None
        self._closing: list[_Run] = []

    def read(self, device: str) -> dict[str, Any]:
        """The level now, opening ``device`` if it isn't the one being listened to."""

        now = self._clock()
        with self._lock:
            run = self._run
            if run is not None and (run.device != device or run.ended_unasked):
                run.stop()
                self._closing = [old for old in self._closing if old.thread.is_alive()]
                self._closing.append(run)
                run = None
            if run is None:
                run = self._run = _Run(device, self._open, self._clock, now)
                run.start()
            run.asked = now
            return run.reading()

    def stop(self) -> None:
        """Close the microphone. Returns at once: a recording about to start doesn't wait."""

        with self._lock:
            run, self._run = self._run, None
            self._closing = [old for old in self._closing if old.thread.is_alive()]
            if run is not None:
                self._closing.append(run)
        if run is not None:
            run.stop()

    @property
    def running(self) -> bool:
        run = self._run
        return run is not None and run.thread.is_alive()

    @property
    def in_use(self) -> bool:
        """An input is still opening, reading, or closing on a meter worker."""

        with self._lock:
            self._closing = [old for old in self._closing if old.thread.is_alive()]
            return bool(self._closing) or self.running


class _Run:
    """One stretch of listening to one microphone, on a thread of its own."""

    def __init__(
        self,
        device: str,
        open_source: Callable[[str], Source],
        clock: Callable[[], float],
        now: float,
    ) -> None:
        self.device = device
        self.asked = now
        self.ended_unasked = False
        self._open = open_source
        self._clock = clock
        self._started = now
        self._stop = threading.Event()
        self._state = "opening"
        self._error: dict[str, str] = {}
        self._level = 0.0
        self._level_at = now
        self._loud = 0.0
        self._listening_since: float | None = None
        self._sound = False
        self.thread = threading.Thread(target=self._listen, name="talkies-mic-meter", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def reading(self) -> dict[str, Any]:
        now = self._clock()
        since = self._listening_since
        silent = since is not None and not self._sound and now - since >= SILENT_SECONDS
        return {
            "state": self._state,
            "level": round(max(0.0, self._level - (now - self._level_at) * FALL_PER_SECOND), 3),
            "heard": self._loud >= HEARD_SECONDS,
            "silent": silent,
            **self._error,
        }

    def _done(self) -> bool:
        now = self._clock()
        if self._stop.is_set():
            return True
        if now - self.asked > UNASKED_SECONDS:
            self.ended_unasked = True  # asked again later, it starts afresh
            return True
        if now - self._started > LONGEST_SECONDS:
            self._state = "resting"  # until somebody presses Listen again (stop, then read)
            return True
        return False

    def _listen(self) -> None:
        source: Source | None = None
        try:
            source = self._open(self.device)
            while not self._done():
                pcm = source.read()
                if pcm is None:
                    problem = getattr(source, "problem", None)
                    raise AudioError((problem() if problem else "") or "The microphone stopped")
                if not pcm:
                    time.sleep(0.01)  # a device read without blocking has nothing new yet
                    continue
                self._measure(pcm)
        except Exception as exc:  # noqa: BLE001 - said on the page; the meter is a courtesy
            if not self._stop.is_set():
                LOG.info("The microphone level can't be read: %s", exc)
                self._state, self._error = "failed", what_failed(exc)
        finally:
            if source is not None:
                with contextlib.suppress(Exception):
                    source.close()

    def _measure(self, pcm: bytes) -> None:
        now = self._clock()
        if self._listening_since is None:
            self._listening_since = now
        self._state = "listening"
        peak = peak_of(pcm)
        self._sound = self._sound or peak > 0
        level = mic_level(peak)
        fallen = self._level - (now - self._level_at) * FALL_PER_SECOND
        self._level, self._level_at = max(level, fallen, 0.0), now
        if level >= HEARD_LEVEL:
            self._loud += len(pcm) / 2 / RATE
