"""Pausing a meeting, a voice note or a hands-free dictation, and going on with it.

Paused, nothing is captured: the recorder lets go of the microphone and of the call's sound
(audio.AudioRecorder.pause), and the file stops growing. The next part goes on at the end of the
same file (wavparts.py), so a line's time is still its place in the recording. What the file
can't say is how long the user was away; that is kept here, and shown between the two lines
the pause falls between. A dictation is one text: its parts are joined into it (seams.py).
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from .wavparts import JOIN_SECONDS

LOG = logging.getLogger(__name__)

# These, and a dictation recorded hands-free. One whose key is held is over in seconds, and
# letting go of the key ends it.
PAUSABLE = ("meeting", "note")
REMIND_SECONDS = 300.0  # paused this long, the user is told once that nothing is recorded
# The clock is taken to have been set, or the computer to have slept, when it and a clock that only
# counts on come this far apart during a recording.
JUMP_SECONDS = 2.0
STILL_PAUSED = "Still paused. Your words are safe."  # a dictation's reminder, on the pill


@dataclass(slots=True)
class Pauses:
    """One recording's pauses: those over (``gaps``, as History keeps them) and the one under
    way, if there is one."""

    # {"at": seconds into the recording, "seconds": how long, "from": ISO time, "to": ISO time}.
    # A call that dropped and came back leaves the same, with "why": "call" (History joins the
    # two parts).
    gaps: list[dict[str, Any]] = field(default_factory=list)
    since: datetime | None = None  # when the pause under way began
    at: float = 0.0  # and how much had been recorded by then
    reminded: bool = False
    over: bool = False  # the recording is being stopped: there is nothing left to pause
    # Held while a pause or a resume is carried out: two clicks are one after the other.
    changing: Any = field(default_factory=threading.Lock, repr=False, compare=False)
    # The two clocks as the recording began, and the pauses by the one that only counts on: it
    # doesn't run while the computer sleeps, when nothing is recorded either.
    _began: tuple[float, float] = field(
        default_factory=lambda: (time.time(), time.monotonic()), repr=False, compare=False
    )
    _since: float = field(default=0.0, repr=False, compare=False)
    _away: float = field(default=0.0, repr=False, compare=False)

    def begin(self, at: float, now: datetime | None = None) -> None:
        self.since = now or datetime.now().astimezone()
        self._since = time.monotonic()
        self.at, self.reminded = round(at, 2), False

    def end(self, now: datetime | None = None) -> None:
        if self.since is None:
            return
        self.gaps.append(self._gap(now or datetime.now().astimezone()))
        self._away += time.monotonic() - self._since
        self.since = None

    def _gap(self, now: datetime) -> dict[str, Any]:
        assert self.since is not None
        return {
            "at": self.at,
            "seconds": round(max(0.0, (now - self.since).total_seconds()), 1),
            "from": self.since.isoformat(timespec="seconds"),
            "to": now.isoformat(timespec="seconds"),
        }

    def away(self, now: datetime | None = None) -> float:
        """Seconds not recorded so far, the pause under way included."""

        now = now or datetime.now().astimezone()
        current = max(0.0, (now - self.since).total_seconds()) if self.since else 0.0
        return sum(float(gap["seconds"]) for gap in self.gaps) + current

    def recorded(self, started_at: datetime, now: datetime | None = None) -> float:
        """Seconds recorded since ``started_at``: the time passed, less the pauses. A clock that
        was set meanwhile, by the user or by itself, changes nothing."""

        if now is None:
            now = datetime.now().astimezone()
            wall, steady = self._began
            jumped = (time.time() - wall) - (time.monotonic() - steady)
            if abs(jumped) >= JUMP_SECONDS:
                paused = self._away + (time.monotonic() - self._since if self.since else 0.0)
                return max(0.0, (now - started_at).total_seconds() - jumped - paused)
        return max(0.0, (now - started_at).total_seconds() - self.away(now))

    @property
    def joins(self) -> float:
        """Seconds of silence in the file that nobody recorded: where its parts meet."""

        return JOIN_SECONDS * sum(1 for gap in self.gaps if gap["at"])

    def finish(self, started_at: datetime) -> float:
        """The recording is being stopped, which ends a pause it was in: the seconds recorded.
        A resume under way is let through first, as the recorder couldn't be stopped before."""

        with self.changing:
            self.over = True
            self.end()
            return self.recorded(started_at)


def spoken_length(seconds: float) -> str:
    """ "40 seconds", "5 minutes", "1 hour 5 minutes"."""

    if seconds < 59.5:
        count = max(1, round(seconds))
        return f"{count} second{'' if count == 1 else 's'}"
    hours, minutes = divmod(round(seconds / 60), 60)
    parts = [f"{hours} hour{'' if hours == 1 else 's'}"] if hours else []
    if minutes:
        parts.append(f"{minutes} minute{'' if minutes == 1 else 's'}")
    return " ".join(parts)


def gap_line(segment: dict[str, Any]) -> str:
    """What stands above a line ``marked`` with a gap before it, or "" for any other."""

    if not (away := segment.get("after_pause")):
        return ""
    what = "The call dropped" if segment.get("after_pause_why") == "call" else "Recording paused"
    return f"[{what} for {spoken_length(float(away))}]"


def marked(
    segments: list[dict[str, Any]],
    gaps: Any,
    *,
    whole: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """``segments`` with ``after_pause`` (the seconds away) on the first line after each pause,
    which is where a transcript shows it (live.format_segments, the window's lines), and
    ``after_pause_why`` "call" when it was only the call that dropped.

    ``whole`` is the transcript ``segments`` are a part of (the lines since an assistant last
    looked): a pause is shown only with the line that really came first after it.
    """

    if not gaps or not isinstance(gaps, list):
        return segments
    lines = segments if whole is None else whole
    starts = [float(_field(line, "start")) for line in lines]
    away: dict[float, float] = {}  # a line's start -> the pauses just before it
    paused: set[float] = set()  # those of them the user asked for
    for gap in gaps:
        if not isinstance(gap, dict) or not gap.get("at"):
            continue  # paused before anything was recorded: no line comes before it
        # Half way into the silence that joins the two parts: a recogniser's times can be a
        # little early or late.
        at = float(gap["at"]) + JOIN_SECONDS / 2
        first = min((start for start in starts if start >= at), default=None)
        if first is not None:
            away[first] = away.get(first, 0.0) + float(gap.get("seconds") or 0.0)
            if gap.get("why") != "call":
                paused.add(first)
    out = []
    for segment in segments:
        start = float(segment["start"])
        seconds = away.pop(start, None)
        if seconds is not None:
            why = {} if start in paused else {"after_pause_why": "call"}
            segment = {**segment, "after_pause": seconds, **why}
        out.append(segment)
    return out


def _field(line: Any, name: str) -> Any:
    return line[name] if isinstance(line, dict) else getattr(line, name)


def can_pause(active: Any) -> bool:
    """Whether this recording can be paused, or gone on with. Takes no lock: the Mac's event tap
    asks, to know whose the pause key is."""

    if active is None or active.pauses.over:
        return False
    return active.mode in PAUSABLE or active.mode == "dictation" and active.hands_free


def is_paused(active: Any) -> bool:
    return active is not None and active.pauses.since is not None


def pill(active: Any, clock: str, key: str = "") -> dict[str, Any]:
    """What the pill shows while ``active`` is paused at ``clock``. A dictation's buttons are
    words: there is a sentence to go on with, and what ends it also pastes it. ``key``: the pause
    key as it is written (⌃⌘P), "" without one."""

    if active.mode != "dictation":
        return {"kind": "paused", "message": "Paused", "detail": clock, "side": "resume"}
    return {
        "kind": "paused",
        "message": STILL_PAUSED if active.pauses.reminded else "Paused",
        "detail": clock,
        "action": "resume",
        "second_action": "stop",
        "key": key,
    }


# ---- the service's part ----------------------------------------------------------------------
#
# Neither waits for the service's operation lock: a History entry being transcribed again holds
# it for as long as that takes, and a pause asked for now means now. Both hold its capture lock,
# as a start and a stop do, so one follows the other.


def pause(service: Any, publish: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Stop capturing, and keep the recording open."""

    active = _pausable(service)
    with _in_turn(active):
        if active.pauses.since is None:
            at = _stop_capturing(service, active)
            active.pauses.begin(at)
            LOG.info("Capture paused id=%s audio_s=%.1f", active.capture_id, at)
            if active.live is not None:
                active.live.end_part(at)  # the last words are written now, not at Resume
            # Nothing listens, so nothing is silent or unheard.
            active.warning, active.remote_silent = None, False
            if active.hearing is not None:
                active.hearing.pause(kept=at > 0)
            service._write_sidecar(active)
            publish(service._recording_state())
    return service.status()


def resume(
    service: Any,
    publish: Callable[[dict[str, Any]], None],
    notify: Callable[..., None],
) -> dict[str, Any]:
    """Go on recording. It stays paused when no microphone can be opened."""

    active = _pausable(service)
    with _in_turn(active):
        if active.pauses.since is not None:
            try:
                microphone = _capture_again(service, active, notify)
            except Exception as exc:
                LOG.warning("Couldn't resume id=%s: %s", active.capture_id, exc)
                # Said wherever it was asked from: the user believes it is recording again.
                notify("Still paused", f"The recording couldn’t go on: {exc}", urgency="critical")
                raise
            if active.clock is not None:
                active.clock.resume()
            active.pauses.end()
            away = active.pauses.gaps[-1]["seconds"]
            LOG.info("Capture resumed id=%s away_s=%.1f", active.capture_id, away)
            service._write_sidecar(active)
            if active.hearing is not None:
                active.hearing.resume(microphone)  # the pill says so once there is sound again
            else:
                publish(service._recording_state())
    return service.status()


def toggle(
    service: Any,
    publish: Callable[[dict[str, Any]], None],
    notify: Callable[..., None],
) -> dict[str, Any]:
    """The pause key: pause, or go on with what is paused."""

    if is_paused(_pausable(service)):
        return resume(service, publish, notify)
    return pause(service, publish)


def _stop_capturing(service: Any, active: Any) -> float:
    """Let go of the microphone and the call's sound: the seconds recorded so far."""

    if active.clock is not None:
        active.clock.pause()  # first, or it counts the moment the recorder takes to stop
    try:
        return service.recorder.pause()
    except Exception as exc:
        if not service.recorder.paused:
            if active.clock is not None:
                active.clock.resume()
            raise
        # Nothing is captured any more, whatever went wrong after (a full disk, as the file's
        # part was finished). To go on saying that it records would be the worse mistake.
        LOG.warning("Paused id=%s, but: %s", active.capture_id, exc)
        from .store import _wav_seconds

        return _wav_seconds(active.path) or 0.0


def _pausable(service: Any) -> Any:
    active = service.active
    if active is None:  # what was stopped before it may still be transcribed: no matter
        raise ValueError("Nothing is being recorded")
    if active.mode == "dictation" and not active.hands_free:
        raise ValueError("Letting go of the key ends this dictation. Pause one that is hands-free")
    if active.mode not in PAUSABLE and active.mode != "dictation":
        raise ValueError("Only a meeting, a voice note or a dictation can be paused")
    return active


@contextlib.contextmanager
def _in_turn(active: Any) -> Iterator[None]:
    """After the pause, resume or stop asked for before; nothing is done after a stop."""

    with active.pauses.changing:
        if active.pauses.over:
            raise ValueError("Nothing is being recorded")
        yield


def _capture_again(service: Any, active: Any, notify: Callable[..., None]) -> str:
    """Open the microphone a recording started now would open, at the rate the file has; the
    system's own when that one was unplugged meanwhile, as at the start. Which it was."""

    from .audio import DEFAULT_MICROPHONE, AudioError  # not for whoever only reads transcripts

    recorder = service.recorder
    saved = getattr(recorder, "config", None)

    def on(microphone: str) -> None:
        if saved is not None:
            recorder.config = replace(
                service.config.audio,
                microphone=microphone,
                sample_rate=active.sample_rate,
                channels=active.channels,
            )
        try:
            recorder.resume()
        finally:
            if saved is not None:
                recorder.config = saved

    microphone = service._recording_microphone()
    try:
        on(microphone)
        return microphone
    except AudioError:
        if not service._microphone_gone(microphone):
            raise
        on(DEFAULT_MICROPHONE)
        LOG.warning("%s isn't connected; recording with the system default", microphone)
        notify("Using the system default microphone", f"{microphone} isn’t connected")
        return DEFAULT_MICROPHONE


def remind(
    active: Any,
    now: float,
    notify: Callable[..., None],
    show: Callable[[], None] = lambda: None,
) -> None:
    """Say once that a recording is still paused: a call can go on unrecorded for an hour
    because someone forgot. The service calls it about once a second while it is paused.
    ``show`` puts the pill up again, which says so for a dictation: that one is waiting on it."""

    pauses = active.pauses
    if pauses.since is None or pauses.reminded:
        return
    away = now - pauses.since.timestamp()
    if away < REMIND_SECONDS:
        return
    pauses.reminded = True
    if active.mode == "dictation":
        show()
        return
    what = "voice note" if active.mode == "note" else "meeting"
    notify(
        f"Your {what} is still paused",
        f"Nothing has been recorded for {spoken_length(away)}. Resume it, or stop to save it.",
    )
