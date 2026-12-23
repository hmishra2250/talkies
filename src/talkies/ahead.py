"""A dictation's last words, transcribed at the pause before the key is let go.

``live.LiveTranscript`` leaves the last 12 seconds or less for when the key is let go, and the
paste waits for them: 0.2 to 0.4 s as a rule, seconds on a busy computer. But people stop
speaking a moment before they let go. So at each pause the audio not yet transcribed is
transcribed as it stands, by the same model in the same way, and the result put aside. If
nothing more is said by the time the key comes up, that result is the end of the dictation and
there is nothing left to wait for.

It is used only when all that came after it is as quiet as the pause it was made in. Any sound
since, however short, and the audio is transcribed again whole, as if this had never run. A
result whose audio is followed by more speech is thrown away, or, once 12 seconds have
gathered, becomes the next piece of the transcript: the piece then ends in a pause known to be
one.

The words never leave this module before the key is let go: nothing here is shown, logged or
saved.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .live import CUT_WINDOW_SECONDS, SILENCE_RMS, LiveTranscript, Segment, SegmentTranscriber
from .nano import is_nano
from .qwen import is_qwen

LOG = logging.getLogger(__name__)

POLL = 0.1  # how often the recording is looked at for a pause
FRAME = 0.02  # loudness is judged over windows this long
PAUSE = 0.2  # quiet for this long is a pause (between words it is rarely over 0.15)
# Quiet: below this share of the loud parts of the speech, or below what counts as silence.
QUIET_RATIO = 0.06
# What follows is "as quiet as the pause" up to this many times its loudest moment: a room's
# noise wavers, a whispered word is well above it.
AS_QUIET = 2.0
NOISE_FLOOR = 0.0005  # ... and never held to less than this (a muted room is nearly zeros)
LEAD_IN = 0.1  # of the pause, left for the next piece to begin with
# After a pass that took t seconds the next waits 2t: at most a third of the model's time.
REST = 2.0


def suits(engine: Any) -> bool:
    """Whether the last words are worth hearing ahead with ``engine``: Whisper and Parakeet, for
    which the text was compared with today's. Nano and Qwen3-ASR take far longer over each pass,
    and Nano's counts, kept with the dictation, would take in the passes thrown away."""

    model = getattr(getattr(engine, "config", None), "model", None)
    return bool(model) and not is_nano(model) and not is_qwen(model)


@dataclass(frozen=True, slots=True)
class Heard:
    """The audio waiting at a pause, transcribed."""

    start: float  # the recording time it starts at
    count: int  # how many samples of it there were
    speech_end: int  # one past the last sample that wasn't quiet
    level: float  # the pause's loudest moment
    segments: list[Segment]


class AheadTranscript(LiveTranscript):
    """A LiveTranscript of one person dictating that has the last words ready at each pause."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        *,
        ready: Callable[[], bool] = lambda: True,
        poll_seconds: float = POLL,
        **options: Any,
    ) -> None:
        super().__init__(path, transcribe, poll_seconds=poll_seconds, **options)
        self._ready = ready  # the model is loaded: a pass never waits for that
        self._heard_ahead: Heard | None = None
        self._rest_until = float("-inf")
        self.passes = 0  # audio transcribed at a pause
        self.used = 0  # ... whose result went into the transcript

    # LiveTranscript.step calls this when no piece was due: the moment to look for a pause.
    def _update_preview(self) -> None:
        pending = self._pending
        if self._stop.is_set() or pending is None or time.monotonic() < self._rest_until:
            return
        levels = self._levels(pending)
        tail = round(PAUSE / FRAME)
        if len(levels) <= tail:
            return
        quiet = self._quiet(levels)
        if not quiet[-tail:].all():
            return  # still speaking
        loud = (~quiet).nonzero()[0]
        if not len(loud):
            return  # nothing said yet
        speech_end = (int(loud[-1]) + 1) * self._frame
        ahead = self._heard_ahead
        if (
            ahead is not None
            and ahead.start == self._pending_start
            and speech_end <= ahead.count
            and self._still_quiet(pending, ahead)
        ):
            return  # nothing said since
        if not self._ready() or self._stop.is_set():
            return
        chunk, start = pending, self._pending_start
        began = time.monotonic()
        # An error ends live transcription, as it does for a piece: the file is transcribed whole.
        found = [] if self._silent(chunk) else self._mixed(chunk, start)
        self._rest_until = time.monotonic() + REST * (time.monotonic() - began)
        self.passes += 1
        self._heard_ahead = Heard(start, len(chunk), speech_end, float(levels[-tail:].max()), found)

    def _take_chunk(self, final: bool) -> tuple[Any, float] | None:
        """A piece that is due ends in the last pause transcribed, when that is near its end."""

        pending, ahead = self._pending, self._heard_ahead
        if (
            not final
            and pending is not None
            and ahead is not None
            and ahead.start == self._pending_start
            and len(pending) >= self.chunk_seconds * self.rate
            and ahead.count >= (self.chunk_seconds - CUT_WINDOW_SECONDS) * self.rate
        ):
            cut = max(ahead.speech_end, ahead.count - round(LEAD_IN * self.rate))
            self._pending = pending[cut:]
            self._pending_start = ahead.start + cut / self.rate
            return pending[:cut], ahead.start
        return super()._take_chunk(final)

    def _transcribe_chunk(self, chunk: Any, start: float) -> None:
        ahead, self._heard_ahead = self._heard_ahead, None
        if (
            ahead is None
            or ahead.start != start
            or len(chunk) < ahead.speech_end
            or not self._still_quiet(chunk, ahead)
        ):
            super()._transcribe_chunk(chunk, start)
            return
        self.used += 1
        self.chunks += 1
        with self._lock:
            self._segments.extend(ahead.segments)

    # ---- quiet --------------------------------------------------------------------------

    @property
    def _frame(self) -> int:
        return max(1, round(FRAME * self.rate))

    def _levels(self, samples: Any) -> Any:
        """The loudness of each whole FRAME of ``samples``, over all its channels."""

        import numpy as np

        count = len(samples) // self._frame
        if not count:
            return np.zeros(0, dtype=np.float32)
        frames = samples[: count * self._frame].reshape(count, -1)
        return np.sqrt((frames**2).mean(axis=1))

    @staticmethod
    def _quiet(levels: Any) -> Any:
        import numpy as np

        return levels < max(SILENCE_RMS, QUIET_RATIO * float(np.percentile(levels, 95)))

    def _still_quiet(self, samples: Any, ahead: Heard) -> bool:
        """Whether what came after ``ahead`` is no louder than the pause it was made in."""

        after = samples[ahead.count :]
        if not len(after):
            return True
        limit = max(NOISE_FLOOR, AS_QUIET * ahead.level)
        levels = self._levels(after)
        # The last part-frame too: a word may have begun in it.
        rest = after[len(levels) * self._frame :]
        loudest = float(levels.max()) if len(levels) else 0.0
        if len(rest):
            loudest = max(loudest, float((rest**2).mean()) ** 0.5)
        return loudest <= limit
