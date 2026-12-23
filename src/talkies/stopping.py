"""A hands-free dictation that ends when you stop talking (Settings, "Finishes when you stop
talking"; [behavior] finish_when_quiet).

While it records, the voice detector the speech model comes with listens along (Silero, as
heard.py and chunks.py use it), never loudness alone: a fan is loud and says nothing, and a quiet
voice is hardly louder than the room. After a rest without speech the ring round the pill's
microphone begins to empty, any speech fills it at once, and when it is empty the dictation ends as
if its key had been pressed: the same last look, the same paste, and Return only if "press enter"
was said. Before the first words, after a pause and after a key was locked, there are START seconds
to begin in; a microphone that heard nothing at all by then is closed, and nothing is transcribed,
since a model makes a word of an empty room now and then.

In doubt it goes on: the time is counted in sound that has been listened to, not by the clock, and
without a voice detector nothing ends by itself. Only for a dictation without a key held. A voice
note is for thinking aloud, a meeting has others in it, and the answer to a coding agent's
question is sent the moment it ends, so ending that is left to the user.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import chunks, heard

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

OFF = "off"


@dataclass(frozen=True, slots=True)
class Length:
    """Seconds without speech before the ring begins to empty, and until it is empty."""

    rest: float
    ring: float

    @property
    def whole(self) -> float:
        return self.rest + self.ring


LENGTHS = {"short": Length(1.0, 1.5), "normal": Length(1.5, 2.0), "long": Length(2.5, 3.5)}
START = 6.0  # seconds to begin in

RATE = 16000  # the voice detector's only one
WINDOW = 2.0  # seconds listened to at a time: the detector needs what came before to judge by
FIRST_WINDOW = 60.0  # and at the first look: a key locked late has words before it
EVERY = 0.25  # between two looks (6 ms of one core each)
EVERY_EMPTYING = 0.1  # while the ring empties, so that speaking fills it at once
# A frame (32 ms) is speech from this chance on, and speech is this many of them close together.
# Lower than the detector's usual 0.5: a word missed cuts somebody off, one too many only keeps the
# microphone on a moment longer. Of 180 short things said ("um", "okay", "let me think") by four
# synthetic voices after a rest, at three levels in a quiet room, beside a fan, a loud fan and a
# keyboard, it missed 5, all of the quietest voice beside the loud fan or the keyboard; and it
# took none of the four rooms alone for speech.
CHANCE = 0.35
FRAMES = 3
WITHIN = 5
# A voice is brought to this level for the detector, which misses quiet ones; never by more than
# LOUDER, or the room itself would be made a voice.
SPOKEN = 0.05
LOUDER = 12.0


def _read(path: Path, seconds: float) -> tuple[Any, float] | None:
    """The last ``seconds`` of a recording, at RATE, and how long all of it is."""

    import numpy as np

    found = heard.tail(path, seconds)
    if found is None:
        return None
    samples, rate, written = found
    if rate != RATE and len(samples):
        # Each new sample is the mean of those it stands for.
        summed = np.concatenate(([0.0], np.cumsum(samples, dtype=np.float64)))
        cuts = np.arange(int(len(samples) * RATE / rate) + 1) * rate / RATE
        samples = np.diff(np.interp(cuts, np.arange(len(summed)), summed)) * RATE / rate
    return samples, written


class Ear:
    """Where in a recording the last speech was, told a stretch of it at a time."""

    def __init__(self, chances: Callable[[Any], Any]) -> None:
        self._chances = chances
        self.heard = 0.0  # seconds of the recording listened to
        self.spoke: float | None = None  # where its last speech ended, None before any

    def listen(self, samples: Any, written: float) -> None:
        """``samples`` (mono, at RATE) are the last of the ``written`` seconds there are."""

        import numpy as np

        self.heard = written
        if not len(samples):
            return
        mono = np.asarray(samples, dtype=np.float32)
        mono = mono - mono.mean()  # the microphone's offset, made louder, would drown the rest
        size = chunks.FRAME
        count = len(mono) // size
        if not count:
            return
        mono = mono[len(mono) - count * size :]  # whole frames, counted back from the end
        levels = np.sqrt((mono.reshape(count, size) ** 2).mean(axis=1))
        gain = min(LOUDER, max(1.0, SPOKEN / max(1e-6, float(np.percentile(levels, 95)))))
        chances = np.asarray(self._chances(np.clip(mono * gain, -1, 1)))[:count]
        speech = (chances >= CHANCE).astype(int)
        near = np.convolve(speech, np.ones(WITHIN, dtype=int))[: len(speech)]
        ends = np.flatnonzero((near >= FRAMES) & (speech == 1))
        if len(ends):
            end = written - (count - 1 - int(ends[-1])) * size / RATE
            self.spoke = max(self.spoke or 0.0, end)


def wanted(service: TalkiesService, active: ActiveRecording) -> Length | None:
    """The length chosen, when this recording is one that ends by itself."""

    if active.mode != "dictation" or not active.hands_free or active.question is not None:
        return None
    return LENGTHS.get(service.config.behavior.finish_when_quiet)


class Stopping:
    """Listens along with one hands-free dictation, on a thread of its own, and ends it."""

    def __init__(
        self,
        service: TalkiesService,
        active: ActiveRecording,
        length: Length,
        publish: Callable[[dict[str, Any]], None],
        *,
        chances: Callable[[Any], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        engine = active.transcriber or service.transcriber
        asked = chances or getattr(engine, "speech_chances", None) or chunks.speech_chances
        self._service, self._active, self.length = service, active, length
        self._publish, self._clock = publish, clock
        self._ear = Ear(asked)
        self._since: float | None = None  # what the START seconds count from, in the recording
        self._emptying = False
        self._looked: float | None = None  # when it last listened to something new
        self.working = True  # False once it can't tell speech: the user ends this one

    def start(self) -> None:
        threading.Thread(target=self._run, name="talkies-stopping", daemon=True).start()

    def afresh(self) -> None:
        """The user is about to speak, having just done something else: START seconds again."""

        self._since = None

    # ---- one look ----------------------------------------------------------------------------

    def look(self) -> bool:
        """Listen to what is new, show the ring, and end the dictation once it is empty. Whether
        there is more to look at."""

        active = self._active
        if self._service.active is not active or active.mode != "dictation":
            return False  # over, or a voice note now
        if active.pauses.since is not None:
            self._since = None  # begun again, from where it goes on
            self._emptying = False  # the paused pill has no ring
            return True
        if active.hearing is not None and not active.hearing.opened:
            return True  # nobody is heard before the microphone opens
        read_at = self._clock()
        since_last = read_at - self._looked if self._looked is not None else FIRST_WINDOW
        found = _read(active.path, min(FIRST_WINDOW, WINDOW + since_last))
        if found is None or found[1] <= self._ear.heard:
            return True
        self._looked = read_at
        self._ear.listen(*found)
        if self._since is None:
            self._since = found[1]
        quiet, whole = self._quiet()
        left = whole - quiet
        if left <= 0 and self._end():
            return False
        if left < self.length.ring:
            if not self._emptying:
                self._emptying = True
                self._show(max(0.0, left - (self._clock() - read_at)))
        elif self._emptying:
            self._emptying = False
            self._show(None)
        return True

    def _quiet(self) -> tuple[float, float]:
        """How long nothing has been said, and how long that may be."""

        spoke, since = self._ear.spoke, self._since or 0.0
        if spoke is not None and spoke > since:
            return self._ear.heard - spoke, self.length.whole
        return self._ear.heard - since, max(START, self.length.whole)

    def _show(self, left: float | None) -> None:
        with self._service._pill_lock:
            if self._service.active is self._active and self._active.pauses.since is None:
                self._publish(ring(left, self.length.ring))

    def _end(self) -> bool:
        """Whether it has ended: a recorder that couldn't be stopped goes on, and so does this,
        with as long to go as at the start."""

        active, service = self._active, self._service
        active.unsaid = self._ear.spoke is None
        LOG.info(
            "Dictation id=%s ends by itself: %s",
            active.capture_id,
            "nothing was said" if active.unsaid else "the speaker is quiet",
        )
        service.begin({"command": "stop", "source": "quiet", "recording": active.capture_id})
        if service.active is not active:
            return True
        active.unsaid, self._since = False, self._ear.heard
        return False

    def _run(self) -> None:
        try:
            while self.look():
                time.sleep(EVERY_EMPTYING if self._emptying else EVERY)
        except Exception:  # noqa: BLE001 - no voice detector: ended by the key or the pill, as ever
            LOG.warning("Can't tell when this dictation goes quiet", exc_info=True)
            self.working = False
            with self._service._pill_lock:
                if self._service.active is self._active:
                    self._publish(self._service._recording_state())  # without its ring


def begin(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    """``active`` records without a key held, from its start or from now on."""

    length = wanted(service, active)
    if length is not None and active.stopping is None:
        active.stopping = Stopping(service, active, length, publish)
        active.stopping.start()


def shown(active: ActiveRecording) -> dict[str, Any]:
    """What a recording's state on the pill has of this: that there is a ring."""

    on = active.stopping is not None and active.stopping.working and active.mode == "dictation"
    return {"ring": True} if on else {}


# ---- what the pill is told -----------------------------------------------------------------------

RING_KIND = "ring"


def ring(left: float | None, of: float) -> dict[str, Any]:
    """The ring empties, with ``left`` of its ``of`` seconds to go; None: it is full again. The
    pill moves it from there by itself."""

    return {"kind": RING_KIND, "left": left, "of": of}
