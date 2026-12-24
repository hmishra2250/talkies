"""Whether a recording holds as much sound as the time it took.

A recorder that loses sound leaves no trace of it: the file plays, the words are nearly right,
and nobody knows. On the Mac 11 to 13% of every recording went missing that way. So the audio's
length is compared with the clock at every stop, whichever recorder made it.

The clock starts when the first audio is in the file, not when the key goes down: a microphone
takes a moment to open, and a headset's seconds, which is no loss of this kind. Time paused
doesn't count, nor time asleep (time.monotonic() stands still then). A meeting whose microphone or
call ended by itself is left alone: the user has been told of that already. Any other recording ends
where its microphone did (``active.cut_short``), and the pill says that words may be missing.

A microphone can also fail and stay open. One that delivers nothing more leaves a file that had
stopped growing by the stop. One that delivers exact zeros leaves those at the end: a microphone in
a quiet room is never that quiet. One muted by its switch is, and looks the same: what was said to
it is missing just as well, and only its user knows whether that was anything, so it is said to be
missing maybe. But a microphone that suppresses noise also makes zeros of every pause. There are
some between the words then, and those at the end are its user's silence. A phrase may be too short
to have any, so a microphone once found to make them is remembered until Talkies restarts.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .live import wav_data_offset
from .platform import IS_MACOS
from .wavparts import JOIN_SECONDS

LOG = logging.getLogger(__name__)

SHARE = 0.02  # missing, of the time recorded, before it is worth saying
SECONDS = 0.5  # and at the least: a buffer or two is always in flight at the stop
# Of exact zeros at the end, before they are a microphone that failed or was muted. Longer than a
# lost ending: somebody who mutes a headset as the last word is over lacks nothing.
ZEROS_SECONDS = 1.0
OPENING_SECONDS = 1.0  # what a microphone may take to open again after a pause
_GATE_SECONDS = 0.1  # of zeros between two words: this microphone makes them of silence
_GATE_LOOK_SECONDS = 60.0  # how far back such a pause is looked for
_GATE_GLANCE_SECONDS = 10.0  # and in a recording that doesn't end in zeros: the words wait for it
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
        self.idle = 0.0  # seconds the file hadn't grown for when a part ended, the longest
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
        self._past, self._heard, self.idle = 0.0, False, 0.0
        self._begin(0)

    def resume(self) -> None:
        """Capturing goes on after a pause, at the end of what the file holds."""

        self._begin(self._size())

    def _begin(self, base: int) -> None:
        with self._lock:
            if self._part is None:
                self._part = _Part(base, self._now())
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
                with contextlib.suppress(OSError):
                    self.idle = max(self.idle, time.time() - self.path.stat().st_mtime)
            elif part.base and (waited := self._now() - part.began) > OPENING_SECONDS:
                # Nothing at all came after the pause, and somebody may have spoken: the user of
                # a recording that has begun counts on it.
                self._past += waited
                self.idle = max(self.idle, waited)

    pause = stop

    def place(self) -> float:
        """Where in the file what is said now goes, in seconds. The file itself is a buffer or two
        behind."""

        with self._lock:
            part = self._part
            if part is None or not self._look(part) or part.seen is None:
                return max(0, self._size() - _HEADER_BYTES) / self._rate
            at, held = part.seen
            before = max(part.base, _HEADER_BYTES) - _HEADER_BYTES
            return before / self._rate + held + self._now() - at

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


@dataclass(slots=True)
class Growth:
    """Whether a recording's file grows as it should while it records, looked at now and then.
    All of these are seconds: ``written`` of audio, ``elapsed`` of recording."""

    STILL_SECONDS = 2.5  # with nothing new in the file, and the microphone has failed

    _part: int = 0  # the pauses before the part looked at
    _from: tuple[float, float] = (0.0, 0.0)  # written and elapsed as that part was first seen
    _grew: tuple[float, float] = (0.0, 0.0)  # written, and elapsed when that was new

    def stalled(self, written: float, elapsed: float, *, part: int, grace: float) -> bool:
        """``grace``: how long a microphone may take to open."""

        if part != self._part:
            # What a part before the pause lacked (the disk was full) isn't this one's fault.
            self._part, self._from = part, (written, elapsed)
        if written != self._grew[0]:
            self._grew = (written, elapsed)
        since = elapsed - self._from[1]
        if since < grace:
            return False
        least = (since - grace + self.STILL_SECONDS) * 0.4
        return written - self._from[0] < least or elapsed - self._grew[1] >= max(
            grace, self.STILL_SECONDS
        )


class _Part:
    def __init__(self, base: int, began: float) -> None:
        self.base = base  # the file's size before it
        self.began = began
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


def zeros_at_end(path: Path, since: float = 0.0, until: float | None = None) -> tuple[float, bool]:
    """(the seconds of exact zeros a recording ends in, when sound had come; whether there are some
    between the words too, so that its microphone makes them of silence and they are no fault).
    ``since`` and ``until``: of one part of it, between two pauses."""

    import numpy as np

    try:
        with path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
            if found is None:
                return 0.0, False
            offset, channels, rate = found
            frame = 2 * channels
            whole = (handle.seek(0, 2) - offset) // frame
            if until is not None:
                whole = min(whole, round(until * rate))
            first = min(whole, round(since * rate))

            def samples(begin: int, end: int) -> Any:
                handle.seek(offset + begin * frame)
                return np.frombuffer(handle.read((end - begin) * frame), dtype="<i2").reshape(
                    -1, channels
                )

            end, sound = whole, None  # the frames up to the last that isn't zero
            while end > first and sound is None:
                begin = max(first, end - 10 * rate)
                loud = np.flatnonzero(samples(begin, end).any(axis=1))
                end, sound = (begin + int(loud[-1]) + 1, True) if len(loud) else (begin, None)
            zeros = (whole - end) / rate
            if zeros < ZEROS_SECONDS or (sound is None and not first):
                zeros = 0.0
            back = _GATE_LOOK_SECONDS if zeros else _GATE_GLANCE_SECONDS
            look = samples(max(first, end - round(back * rate)), end)
    except (OSError, ValueError):
        return 0.0, False
    between = np.diff(np.flatnonzero(look.any(axis=1)))
    return zeros, bool(len(between) and between.max() > _GATE_SECONDS * rate)


def _failed_silently(service: Any, active: Any, lost: float) -> float:
    """The seconds of a recording for which its microphone sent only zeros and had failed, or was
    muted; 0.0 for one that makes them of silence."""

    if active.mode == "meeting":  # whose silent side is told of as it records
        return 0.0
    zeros, begin, makes_them = 0.0, 0.0, False
    for end in [*(gap["at"] for gap in active.pauses.gaps if gap["at"]), None]:
        ending, between = zeros_at_end(active.path, begin, end)
        zeros, makes_them = zeros + ending, makes_them or between
        begin = (end or 0.0) + JOIN_SECONDS
    microphone = getattr(getattr(service.recorder, "config", None), "microphone", "")
    if makes_them and not lost:  # the recorder writes zeros for what it lost, too
        service.gating_microphones.add(microphone)
    return 0.0 if makes_them or microphone in service.gating_microphones else zeros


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
    zeros = _failed_silently(service, active, lost)
    if audio is not None:
        audio -= active.pauses.joins + zeros  # silence between two parts would hide as much loss
    no_room = active.disk_filled or getattr(service.recorder, "was_full", False)
    stopped = active.mode != "meeting" and (
        no_room
        or any(ending.get("input") == "microphone" for ending in endings)
        or active.clock.idle > SECONDS
        or zeros > 0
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
    if no_room:
        active.cut_by = "the disk was full"
    if notify is not None and not stopped and not service.shortfall_told:
        service.shortfall_told = True
        on_ffmpeg = IS_MACOS and type(service.recorder).__name__ == "AudioRecorder"
        notify(*words(short, ffmpeg_on_mac=on_ffmpeg))
    return short
