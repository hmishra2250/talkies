"""A dictation's text from the whole recording, where that adds no wait anyone would notice.

A dictation is transcribed in pieces while it is spoken (live.LiveTranscript), so that only its
last few seconds are left when the key is let go. But a speech model hears less around each cut:
in a comparison on real dictations the whole recording had fewer word errors than the joined
pieces, with Whisper small.en and with Parakeet (counted against another model's transcripts, not
a person's).

So once the key is up the whole recording is transcribed instead of its last piece, if this
computer is expected to be quick enough about it: at most BUDGET seconds longer than the last
piece alone would take. What to expect comes from how long its last few pieces took, most of them
of this very dictation, so a busy or hot computer is seen as it is. Otherwise, and whenever the
whole comes back with less than the pieces had, the pieces are the text, as before. A quick
computer also makes them longer (LONG_PIECE), so that a dictation up to that length is one piece
and heard once, and a longer one has fewer cuts.
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .chunks import PAUSE_SECONDS, STEP_SECONDS
from .heard import CLICK, QUIET_RATIO, levels, longest_sound
from .live import (
    CHUNK_SECONDS,
    MAX_CHUNK_SECONDS,
    SILENCE_RMS,
    LiveTranscript,
    Segment,
    SegmentTranscriber,
    wav_data_offset,
)
from .nano import is_nano
from .platform import IS_MACOS
from .qwen import is_qwen

LOG = logging.getLogger(__name__)

# The wait the better text may add, in seconds. Chosen to be hardly noticed.
BUDGET = 0.3
# A pass over some audio costs about what this many seconds more of it would. A rough fit to
# Parakeet's passes over one clip of a published data set, cut to between 2 and 24 s, on a busy
# M5: from a short piece to a longer recording it can expect a quarter too little. To be timed
# again on a quiet computer.
OVERHEAD = 8.0
# Whisper's encoder hears 30 seconds at a time, however little is said in them, and the larger
# the model the more of a pass that is. On an RTX 4070 laptop: large-v3-turbo 0.35 s for 6 s of
# speech, 0.58 s for 29 s and 0.89 s for 35 s; small.en 0.21, 0.68 and 0.71 s.
WINDOW = 30.0
WINDOW_OVERHEAD = {"large-v3-turbo": 25.0}
RECENT = 3  # passes looked back on; the slowest of them counts
# A dictation too long for that is still joined from pieces: of this length and not of 12 seconds,
# where one so long is also heard within BUDGET, and each cut in the quietest PAUSE_SECONDS of its
# last CUT_WITHIN. The fewer the cuts and the clearer the pauses, the fewer the words misheard.
LONG_PIECE = 24.0
CUT_WITHIN = 8.0
# Parakeet now and then leaves a sentence out. The whole is not used when it has fewer than this
# share of the words that the pieces lead one to expect, or when this much sound, in seconds,
# comes after the end of its last words.
ENOUGH_WORDS = 0.75
AFTER_THE_END = 1.0

# ---- for ReadyAtPauses
SETTLE = MAX_CHUNK_SECONDS  # what was said longer ago than this is not transcribed again
POLL = 0.1  # how often the recording is looked at for a pause
FRAME = 0.02  # loudness is judged over windows this long
PAUSE = 0.2  # quiet for this long is a pause; chosen, not measured
# What follows is "as quiet as the pause" up to this many times the pause's own level: a room's
# noise wavers, a whispered word is well above it.
AS_QUIET = 2.0
NOISE_FLOOR = 0.0005  # ... and never held to less than this (a muted room is nearly zeros)
LEAD_IN = 0.1  # of the pause, left for the next piece to begin with
# After a pass that took t seconds the next waits 2t: at most a third of the model's time.
REST = 2.0
# Passes at pauses cost at most this many times what transcribing in pieces does, so that a
# dictation full of short pauses doesn't drain the battery. In 105 public recordings replayed
# without a model, everything sent to one came to 1.5 to 2.3 times today's; at 1.5 here, the text
# was ready far less often (half of the time and not four fifths, let go 0.7 s after the end).
EXTRA = 2.5


def choices() -> list[str]:
    """What behavior.dictation_text may be here. At pauses only on Linux: on the Mac a pass is
    quick already, and the key often comes up too soon after the last word for one to be over."""

    return ["pieces", "whole", *([] if IS_MACOS else ["pauses"])]


def suits(engine: Any) -> bool:
    """Whether the whole recording was compared with the pieces for ``engine``'s kind of model:
    Whisper and Parakeet. Nano and Qwen3-ASR are left as they are."""

    model = getattr(getattr(engine, "config", None), "model", None)
    return bool(model) and not is_nano(model) and not is_qwen(model)


class Pace:
    """How long this computer has been taking to transcribe, in its last few passes."""

    def __init__(self) -> None:
        self._engine: tuple[str, str] | None = None
        self._recent: deque[tuple[float, float]] = deque(maxlen=RECENT)

    def timed(self, engine: Any, *, words: bool = False) -> SegmentTranscriber:
        """``engine.transcribe_samples``, each pass noted (but not one that loads the model).
        ``words``: with when each word was said, from a model that says."""

        with_words = getattr(engine, "transcribe_words", None) if words else None

        def transcribe(samples: Any) -> list[tuple[float, float, str]]:
            loaded = bool(engine.loaded)
            began = time.monotonic()
            found = (with_words or engine.transcribe_samples)(samples)
            if loaded:
                self.note(engine, len(samples) / 16000, time.monotonic() - began)
            return found

        return transcribe

    def note(self, engine: Any, seconds: float, took: float) -> None:
        if self._engine != _identity(engine):
            self._engine = _identity(engine)
            self._recent.clear()
        self._recent.append((seconds, took))

    def expected(self, engine: Any, seconds: float) -> float | None:
        """How long ``seconds`` of audio should take now; None when nothing says."""

        recent = tuple(self._recent)
        if not recent or self._engine != _identity(engine):
            return None
        model = _identity(engine)[0]
        return max(took * _cost(model, seconds) / _cost(model, heard) for heard, took in recent)


def _cost(model: str, seconds: float) -> float:
    """What a pass over ``seconds`` of audio costs, in seconds of audio."""

    overhead = WINDOW_OVERHEAD.get(model)
    if overhead is None:
        return OVERHEAD + seconds
    return overhead * max(1, math.ceil(seconds / WINDOW)) + seconds


def _identity(engine: Any) -> tuple[str, str]:
    return str(getattr(getattr(engine, "config", None), "model", "")), str(engine.backend)


class WholeTranscript(LiveTranscript):
    """A LiveTranscript of one person dictating that ends with the whole recording, in budget."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        expected: Callable[[float], float | None],
        **options: Any,
    ) -> None:
        super().__init__(path, transcribe, **options)
        self._expected = expected  # seconds of audio -> seconds it should take
        self._short_piece = self.chunk_seconds
        self.way = "pieces"  # ... or "whole": where the text came from

    def _take_chunk(self, final: bool) -> tuple[Any, float] | None:
        if not final and self._short_piece < LONG_PIECE:
            long, short = self._expected(LONG_PIECE), self._expected(self._short_piece)
            quick = long is not None and short is not None and long - short <= BUDGET
            self.chunk_seconds = LONG_PIECE if quick else self._short_piece
        return super()._take_chunk(final)

    def _cut_point(self, mono: Any) -> int:
        """In the quietest PAUSE_SECONDS near its end, where that is quietest: a tenth of a second
        alone, as a meeting is cut by, is as quiet inside a word."""

        import numpy as np

        half, step = round(PAUSE_SECONDS * self.rate) // 2, max(1, round(STEP_SECONDS * self.rate))
        begin = max(0, len(mono) - round(min(CUT_WITHIN, self.chunk_seconds / 3) * self.rate))
        tail = np.asarray(mono[begin:], dtype=np.float64)
        if len(tail) < 4 * half:
            return super()._cut_point(mono)
        energy = np.concatenate(([0.0], np.cumsum(tail**2)))
        centres = np.arange(half, len(tail) - half + 1, step)
        loud = sum(
            (energy[centres + each] - energy[centres - each]) / each for each in (half, half // 3)
        )
        latest = len(loud) - 1 - int(np.argmin(loud[::-1]))
        return begin + int(centres[latest])

    def finish(self) -> list[Segment]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self.error is None:
            try:
                with self._working:
                    self._read_new()
                    self._settle()
            except Exception:  # noqa: BLE001 - the pieces are still there
                LOG.warning("Couldn't transcribe the whole dictation; joining its pieces")
        return super().finish()

    def _settle(self) -> None:
        """Decide where the text comes from, the key being up. What is left pending after this
        is transcribed as the last piece."""

        if self._segments:  # nothing said before now: the last piece is the whole
            self._hear_whole(self._pending)

    def _hear_whole(self, rest: Any) -> None:
        """Put the whole recording's text in place of the pieces', if it is expected in time and
        comes back whole. Then nothing is left pending for the last piece. ``rest`` is the audio
        that has to be transcribed now either way."""

        left = 0.0 if rest is None or self._silent(rest) else len(rest) / self.rate
        samples = self._recording()
        seconds = len(samples) / self.rate
        wait = self._expected(seconds)
        alone = self._expected(left) if left else 0.0
        if wait is None or alone is None or wait - alone > BUDGET:
            LOG.info(
                "Dictation of %.1f s joined from its pieces: the whole was expected to take %s, "
                "%s alone for the last %.1f s",
                seconds,
                _seconds(wait),
                _seconds(alone),
                left,
            )
            return
        began = time.monotonic()
        found = self._mixed(samples, 0.0, again=False)  # empty: the pieces are there
        took = time.monotonic() - began
        # What came after the pieces ought to have as many words for each second of sound.
        sounding = self._sounding(samples)
        covered = float(sounding[: round(self._pending_start / FRAME)].sum())
        words, before = _words(found), _words(self._segments)
        ought = before * float(sounding.sum()) / covered if covered else before
        end = max((segment.end for segment in found), default=0.0)
        after = float(sounding[round(end / FRAME) :].sum()) * FRAME
        if words < ENOUGH_WORDS * ought or after >= AFTER_THE_END:
            LOG.warning(
                "Dictation of %.1f s joined from its pieces: transcribed whole it had %d words "
                "of about %.0f, and %.1f s of sound after the last",
                *(seconds, words, ought, after),
            )
            return
        with self._lock:
            self._segments = found
        self.seams = []
        self._pending = None
        self.way = "whole"
        LOG.info(
            "Dictation of %.1f s transcribed whole in %.2f s (expected %.2f s, %.2f s alone for "
            "the last %.1f s)",
            *(seconds, took, wait, alone, left),
        )

    def _sounding(self, samples: Any) -> Any:
        """For each FRAME of ``samples``, whether it is louder than a pause."""

        import numpy as np

        found = levels(samples, self.rate, FRAME)
        if not len(found):
            return np.zeros(0, dtype=bool)
        return found >= max(SILENCE_RMS, QUIET_RATIO * float(np.percentile(found, 95)))

    def _recording(self) -> Any:
        """All of the recording read so far, a row for each frame."""

        import numpy as np

        with self.path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
            assert found is not None  # its pieces came from it
            offset, channels, _rate = found
            handle.seek(offset)
            data = handle.read(self._read_bytes)
        frames = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
        return frames.astype(np.float32) / 32768.0


@dataclass(frozen=True, slots=True)
class Heard:
    """The audio pending at a pause, transcribed."""

    start: float  # the recording time it starts at
    count: int  # how many samples of it there were
    speech_end: int  # one past the last sample that wasn't quiet
    quiet: float  # what is no louder than this is as quiet as the pause it ended in
    segments: list[Segment]


class ReadyAtPauses(WholeTranscript):
    """A WholeTranscript that has the text ready at each pause.

    People stop speaking a moment before they let go of the key. So at a pause everything said so
    far is transcribed as it stands, in place of the 12 second pieces, and the result put aside:
    if nothing more is said by the time the key is up, it is the text, and nothing is left to
    wait for. If more is said, everything is transcribed again at the next pause or at the end;
    or, where that would add more than BUDGET, only what came after the last pause.

    "Nothing more" means that all that came after is as quiet as the pause was, but for clicks
    too short to be a word (the talk key coming up). Any longer sound since, however soft, and it
    is transcribed. Past SETTLE seconds what was said up to the last pause is fixed, and
    "everything so far" starts from there.

    The words put aside are never shown, logged or saved while the key is down.
    """

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        expected: Callable[[float], float | None],
        *,
        ready: Callable[[], bool] = lambda: True,
        poll_seconds: float = POLL,
        **options: Any,
    ) -> None:
        options = {"chunk_seconds": SETTLE, "max_chunk_seconds": SETTLE, **options}
        super().__init__(path, transcribe, expected, poll_seconds=poll_seconds, **options)
        self._ready = ready  # the model is loaded: a pass never waits for that
        self._heard_so_far: Heard | None = None
        self._rest_until = float("-inf")
        self._spent = 0.0  # on passes at pauses, in seconds of audio (see OVERHEAD)
        self.passes = 0

    def step(self, *, final: bool = False) -> None:
        super().step(final=final)  # what is due to be fixed
        if not final:
            with self._working:
                self._hear_so_far()

    def _hear_so_far(self) -> None:
        import numpy as np

        pending = self._pending
        if pending is None or self._stop.is_set() or time.monotonic() < self._rest_until:
            return
        found = levels(pending, self.rate, FRAME)
        tail = round(PAUSE / FRAME)
        if len(found) <= tail:
            return
        limit = max(SILENCE_RMS, QUIET_RATIO * float(np.percentile(found, 95)))
        loud = np.flatnonzero(found >= limit)
        if not len(loud) or loud[-1] >= len(found) - tail:
            return  # nothing said yet, or still speaking
        speech_end = (int(loud[-1]) + 1) * round(FRAME * self.rate)
        heard = self._heard_here()
        if heard and self._nothing_since(pending, heard):
            return
        cost = OVERHEAD + len(pending) / self.rate
        if self._spent and self._spent + cost > self._allowance():
            return
        if not self._ready() or self._stop.is_set():
            return
        began = time.monotonic()
        # An error ends live transcription, as it does for a piece: the file is transcribed whole.
        said: list[Segment] = []
        if not self._silent(pending):
            said = self._mixed(pending, self._pending_start, again=False)
        self._rest_until = time.monotonic() + REST * (time.monotonic() - began)
        self._spent += cost
        self.passes += 1
        # By the quieter part of the pause: a breath in it must not hide a soft word after it.
        room = float(np.percentile(found[-tail:], 25))
        quiet = min(limit, max(NOISE_FLOOR, AS_QUIET * room))
        self._heard_so_far = Heard(self._pending_start, len(pending), speech_end, quiet, said)

    def _allowance(self) -> float:
        """What passes at pauses may have cost by now: EXTRA times what the 12 second pieces of
        this much audio would."""

        seconds = self._read_bytes / (2 * self.channels * self.rate)
        return EXTRA * (seconds + OVERHEAD * math.ceil(seconds / CHUNK_SECONDS))

    def _take_chunk(self, final: bool) -> tuple[Any, float] | None:
        """A piece that is due ends in the last pause heard, when that isn't long ago."""

        heard = self._heard_here()
        due = self._pending is not None and len(self._pending) >= self.chunk_seconds * self.rate
        if not final and due and heard is not None and heard.count >= CHUNK_SECONDS * self.rate:
            return self._cut_after(heard)
        return super()._take_chunk(final)

    def _cut_after(self, heard: Heard) -> tuple[Any, float]:
        """Everything up to the pause ``heard`` ends in; the rest, with a little of the pause,
        is left pending."""

        cut = max(heard.speech_end, heard.count - round(LEAD_IN * self.rate))
        chunk, start = self._pending[:cut], self._pending_start
        self._pending = self._pending[cut:]
        self._pending_start = start + cut / self.rate
        return chunk, start

    def _transcribe_chunk(self, chunk: Any, start: float) -> None:
        heard = self._heard_so_far
        if (
            heard is None
            or not heard.segments  # no words: once more, with the other ways to try
            or heard.start != start
            or len(chunk) < heard.speech_end
            or not self._nothing_since(chunk, heard)
        ):
            super()._transcribe_chunk(chunk, start)
            return
        self.chunks += 1
        with self._lock:
            if self._segments and heard.segments:
                self.seams.append(len(self._segments))
            self._segments.extend(heard.segments)

    def _settle(self) -> None:
        heard, pending = self._heard_here(), self._pending
        if heard is None or not heard.segments:
            super()._settle()
            return
        if self._nothing_since(pending, heard):
            self.way = "ready"
            LOG.info("The last %.1f s were ready before the key was up", len(pending) / self.rate)
            return  # _transcribe_chunk uses it
        rest = pending[heard.speech_end :]
        if self._segments:
            self._hear_whole(rest)
            if self.way == "whole":
                return
        wait, alone = (
            self._expected(len(pending) / self.rate),
            self._expected(len(rest) / self.rate),
        )
        if wait is not None and alone is not None and wait - alone > BUDGET:
            LOG.info(
                "Transcribing only the %.1f s after the last pause: with what came before it was "
                "expected to take %.2f s, not %.2f s",
                *(len(rest) / self.rate, wait, alone),
            )
            self._transcribe_chunk(*self._cut_after(heard))
        elif not self._segments:
            self.way = "whole"  # as the last piece, which is all of it

    def _heard_here(self) -> Heard | None:
        """What was heard of the audio now pending, if anything was."""

        heard = self._heard_so_far
        return heard if heard is not None and heard.start == self._pending_start else None

    def _nothing_since(self, samples: Any, heard: Heard) -> bool:
        """Whether no word can have come after the audio ``heard``: only quiet, and clicks."""

        return longest_sound(samples[heard.count :], self.rate, heard.quiet) < CLICK


def _words(segments: list[Segment]) -> int:
    return sum(len(segment.text.split()) for segment in segments)


def _seconds(value: float | None) -> str:
    return "an unknown time" if value is None else f"{value:.2f} s"
