"""Whether a recording holds as much sound as the time it took.

A recorder that loses sound leaves no trace of it: the file plays, the words are nearly right,
and nobody knows. On the Mac 11 to 13% of every recording went missing that way. So the audio's
length is compared with the clock at every stop, whichever recorder made it.

The clock starts when the first audio is in the file, not when the key goes down: a microphone
takes a moment to open, and a headset's seconds, which is no loss of this kind. Time paused
doesn't count, nor time asleep (time.monotonic() stands still then). A meeting whose microphone or
call ended by itself is left alone: the user has been told of that already. Any other recording ends
where its microphone did (``active.cut_short``), and the pill says that words may be missing.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

SHARE = 0.02  # missing, of the time recorded, before it is worth saying
SECONDS = 0.5  # and at the least: a buffer or two is always in flight at the stop
_HEADER_BYTES = 128  # no recorder's WAV header is longer


class CaptureClock:
    """How long a recording has been capturing, pauses and the opening left out."""

    POLL_SECONDS = 0.02

    def __init__(
        self,
        path: Path,
        *,
        sample_rate: int,
        channels: int,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = path
        self._rate = 2 * channels * sample_rate  # bytes a second
        self._now = now
        self._past = 0.0  # seconds captured in the parts before a pause
        self._heard = False
        self._lock = threading.Lock()
        self._part: _Part | None = None

    def start(self) -> None:
        """Capturing began: the recorder has just been started, on a new file. What is in the
        file by now was captured already."""

        self._begin(0)

    def restart(self) -> None:
        """The recorder has been started again on the same file, from its beginning: what was
        captured before is gone with it."""

        self.stop()
        self._past, self._heard = 0.0, False
        self._begin(0)

    def resume(self) -> None:
        """Capturing goes on after a pause, at the end of what the file holds."""

        self._begin(self._size())

    def _begin(self, base: int) -> None:
        with self._lock:
            if self._part is None:
                self._part = _Part(base)
                threading.Thread(
                    target=self._watch, args=(self._part,), name="talkies-clock", daemon=True
                ).start()

    def stop(self) -> None:
        """Capturing is about to end, or to pause. Again, or without a start: nothing."""

        with self._lock:
            part, self._part = self._part, None
            if part is None:
                return
            part.over.set()
            self._look(part)
            if part.seen is not None:
                at, held = part.seen
                self._past += held + self._now() - at
                self._heard = True

    pause = stop

    @property
    def seconds(self) -> float | None:
        """The seconds of audio there should be, once stopped; None when none ever came."""

        return self._past if self._heard else None

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def _look(self, part: _Part) -> bool:
        """Note when audio is first seen in the file, and how much of it there was by then."""

        if part.seen is None:
            size, at = self._size(), self._now()
            base = max(part.base, _HEADER_BYTES)
            if size > base:
                part.seen = (at, (size - base) / self._rate)
        return part.seen is not None

    def _watch(self, part: _Part) -> None:
        waited = 0.0
        while True:
            with self._lock:
                if part.over.is_set() or self._look(part):
                    return
            # A headset takes seconds, a permission prompt as long as the user does.
            pause = self.POLL_SECONDS if waited < 5 else 0.25
            waited += pause
            part.over.wait(pause)


class _Part:
    def __init__(self, base: int) -> None:
        self.base = base  # the file's size before it
        self.seen: tuple[float, float] | None = None  # (when, seconds of audio by then)
        self.over = threading.Event()


def missing(
    expected: float | None,
    audio: float | None,
    *,
    lost: float = 0.0,
    endings: list[dict[str, Any]] | None = None,
    stopped: bool = False,
) -> dict[str, float] | None:
    """What History keeps of a recording that is short, or None when it isn't.

    ``lost``: seconds the recorder says it wrote silence for, sound it never got to write.
    ``stopped``: its only microphone ended by itself. What is missing is then all at the end, and
    worth saying however long the rest is.
    """

    if expected is None or audio is None or (endings and not stopped):
        return None
    short = max(0.0, expected - audio) + lost
    if expected <= 0 or short <= (SECONDS if stopped else max(SECONDS, SHARE * expected)):
        return None
    return {
        "recorded_seconds": round(expected, 2),
        "missing_seconds": round(short, 2),
        "missing_percent": round(100 * short / expected, 1),
    }


def words(short: dict[str, float], *, ffmpeg_on_mac: bool) -> tuple[str, str]:
    """(title, text) of the one notification about it."""

    total = short["recorded_seconds"]
    got = max(0.0, total - short["missing_seconds"])
    text = f"Talkies captured {got:.0f} of {total:.0f} seconds, so some words may be missing. "
    if ffmpeg_on_mac:
        text += (
            "The ffmpeg program loses sound on a Mac: set Records with to Automatic in Settings."
        )
    else:
        text += "What was lost can’t be brought back; say it again if it matters."
    return "Part of that recording is missing", text


def check(
    service: Any,
    active: Any,
    audio: float | None,
    endings: list[dict[str, Any]],
    notify: Callable[..., Any] | None,
) -> dict[str, float] | None:
    """Look at a recording that was just stopped. Each that is short is logged, and returned for
    its row in History; the user is told of the first since Talkies started, with ``notify``. Of a
    microphone that stopped the pill tells, each time."""

    if active.clock is None:
        return None
    lost = getattr(service.recorder, "lost_seconds", 0.0)
    if audio is not None:
        audio -= active.pauses.joins  # silence between two parts would hide as much loss
    stopped = active.mode != "meeting" and (
        any(ending.get("input") == "microphone" for ending in endings)
        or getattr(service.recorder, "was_full", False)
    )
    short = missing(active.clock.seconds, audio, lost=lost, endings=endings, stopped=stopped)
    if short is None:
        return None
    LOG.warning(
        "Audio missing id=%s mode=%s recorder=%s recorded_s=%.2f missing_s=%.2f missing_pct=%.1f",
        active.capture_id,
        active.mode,
        type(service.recorder).__name__,
        short["recorded_seconds"],
        short["missing_seconds"],
        short["missing_percent"],
    )
    active.cut_short = stopped
    if notify is not None and not stopped and not service.shortfall_told:
        service.shortfall_told = True
        on_ffmpeg = IS_MACOS and type(service.recorder).__name__ == "AudioRecorder"
        notify(*words(short, ffmpeg_on_mac=on_ffmpeg))
    return short
