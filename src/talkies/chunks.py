"""Where long audio is cut for a recognizer, and how the pieces' words are joined again.

Parakeet attends over its whole input at once, so audio over 25 s goes in pieces. Every
sample goes into some piece. The voice detector (Silero) only helps choose where to cut; it
never decides what is left out. It used to: long audio went in the stretches it heard as
speech and the rest was dropped. Silero hears almost nothing in whispered or very quiet
speech, so on 9 of 11 whispered dictations over 25 s less than half the audio reached the
model, and every recognizer tried scored about 79% WER there.

Each cut is the quietest moment (and the least like speech) in the 5 s before a piece would
pass 25 s. In a pause the pieces simply meet there. Where no pause can be found, each piece
runs on a second past the cut, so a word cut in two is heard whole by one of them; the words
heard twice are then dropped by when they start, and where the two pieces heard the same word
near the cut, the seam goes there.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

SAMPLE_RATE = 16000
MAX_SECONDS = 25.0
SEARCH_SECONDS = 5.0  # each cut is looked for in this last stretch before a piece is too long
OVERLAP_SECONDS = 1.0  # a cut outside a pause: each piece runs this far past it
PAUSE_SECONDS = 0.3  # the audio around a cut that is judged quiet or not
PAUSE_RATIO = 0.2  # a pause is at most this share of the piece's median level
STEP_SECONDS = 0.05  # cuts are tried this far apart
# A piece no louder than this in every quarter second is silence, and isn't transcribed (the
# level live.py skips silent chunks at).
SILENCE_RMS = 0.004
SILENCE_WINDOW_SECONDS = 0.25
# Two pieces heard the same word near a cut when it starts this close in both.
SAME_WORD_SECONDS = 0.3
ANCHOR_SECONDS = 0.6  # ... and that close to the cut
# Parakeet now and then writes nothing for a whole piece of clear speech (20 s of read speech
# came back empty; the same audio cut a second earlier or later was transcribed), or skips a
# sentence. A stretch of a piece this long without a word, about as loud as where it heard
# words, is transcribed again by itself (in pieces half as long, with beam search), and the
# words found there go in.
HOLE_SECONDS = 3.0
HOLE_LEVEL = 0.5  # "about as loud": at least this share of the level where words were heard
HOLE_MAX_SECONDS = MAX_SECONDS / 2
HOLE_PAD_SECONDS = 0.3  # transcribed with this much audio either side, so its words are whole
HOLE_DIP_SECONDS = 1.0  # quieter moments this short (between words, a breath) are part of it
# Whisper: stretches quieter than SILENCE_RMS this long are skipped; what is kept has this
# much padding (faster-whisper's own voice-detector defaults).
WHISPER_GAP_SECONDS = 2.0
WHISPER_PAD_SECONDS = 0.4

# A recognizer result: (start, end, text, when each word starts or None), in seconds.
Result = tuple[float, float, str, "list[float] | None"]


@dataclass(frozen=True, slots=True)
class Piece:
    start: int  # the first sample given to the recognizer
    end: int  # one past the last
    keep_from: float  # the words starting from here (seconds) ...
    keep_to: float  # ... and before here are this piece's

    @property
    def overlaps(self) -> bool:
        """Whether this piece runs past its cut on either side."""

        return (
            self.start / SAMPLE_RATE < self.keep_from - 1e-9
            or self.end / SAMPLE_RATE > self.keep_to + 1e-9
        )


def plan(samples: Any, max_seconds: float = MAX_SECONDS, *, overlap: bool = True) -> list[Piece]:
    """The pieces ``samples`` (mono, 16 kHz) is transcribed in: together they hold all of it.

    Audio up to ``max_seconds`` is one piece, as it always was. Without ``overlap`` (a
    recognizer that can't say when its words start) pieces only meet, wherever they are cut.
    """

    total = len(samples)
    limit = int(max_seconds * SAMPLE_RATE)
    if total <= limit:
        return [Piece(0, total, 0.0, math.inf)]
    pieces = []
    start, keep_from = 0, 0.0
    while total - start > limit:
        cut, pause = _cut(samples, start, max_seconds, overlap)
        run_on = 0 if pause or not overlap else int(OVERLAP_SECONDS * SAMPLE_RATE)
        pieces.append(Piece(start, min(total, cut + run_on), keep_from, cut / SAMPLE_RATE))
        start, keep_from = max(0, cut - run_on), cut / SAMPLE_RATE
    pieces.append(Piece(start, total, keep_from, math.inf))
    return pieces


def _cut(samples: Any, start: int, max_seconds: float, overlap: bool) -> tuple[int, bool]:
    """Where the piece starting at ``start`` ends, and whether that is in a pause.

    A pause is looked for up to the 25 s limit; a cut outside one (when no pause can be found)
    leaves room for the piece to run on a second past it."""

    import numpy as np

    half = int(PAUSE_SECONDS * SAMPLE_RATE) // 2
    step = int(STEP_SECONDS * SAMPLE_RATE)
    limit = start + int(max_seconds * SAMPLE_RATE)
    earliest = limit - int((OVERLAP_SECONDS + SEARCH_SECONDS) * SAMPLE_RATE)
    region = np.asarray(samples[earliest - half : limit], dtype=np.float64)
    energy = np.concatenate(([0.0], np.cumsum(region**2)))
    centres = np.arange(half, len(region) - half + 1, step)
    rms = np.sqrt((energy[centres + half] - energy[centres - half]) / (2 * half))
    speech = _speech_near(region, centres, half)
    cost = rms * (1.0 + 2.0 * speech)
    level = _median_level(samples[start:limit], 2 * half)
    pauses = (rms <= PAUSE_RATIO * level) & (speech < 0.5)
    if pauses.any():
        allowed = pauses
    elif overlap:
        allowed = earliest - half + centres <= limit - int(OVERLAP_SECONDS * SAMPLE_RATE)
    else:
        allowed = np.ones(len(cost), dtype=bool)
    candidates = np.where(allowed, cost, np.inf)
    best = len(cost) - 1 - int(np.argmin(candidates[::-1]))  # the latest of equals
    return earliest - half + int(centres[best]), bool(pauses[best])


def _median_level(samples: Any, window: int) -> float:
    import numpy as np

    count = len(samples) // window
    if not count:
        return 0.0
    blocks = np.asarray(samples[: count * window], dtype=np.float64).reshape(count, window)
    return float(np.median(np.sqrt((blocks**2).mean(axis=1))))


def _speech_near(region: Any, centres: Any, half: int) -> Any:
    """Silero's speech probability around each of ``centres`` in ``region`` (zeros when the
    voice detector can't run: the cut is then chosen by loudness alone)."""

    import numpy as np

    frame = 512  # what Silero takes at 16 kHz
    try:
        from faster_whisper.vad import get_vad_model

        padded = np.pad(region.astype(np.float32), (0, -len(region) % frame))
        probability = np.asarray(get_vad_model()(padded), dtype=np.float64).reshape(-1)
    except Exception:  # noqa: BLE001 - no voice detector: loudness alone
        return np.zeros(len(centres))
    first = np.clip((centres - half) // frame, 0, len(probability) - 1)
    last = np.clip((centres + half) // frame, 0, len(probability) - 1)
    total = np.concatenate(([0.0], np.cumsum(probability)))
    return (total[last + 1] - total[first]) / (last - first + 1)


def silent(samples: Any) -> bool:
    """Whether no quarter second of ``samples`` rises above silence."""

    return not loud_windows(samples).any()


def loud_windows(samples: Any) -> Any:
    """For each quarter second of ``samples``, whether it is above silence."""

    import numpy as np

    window = int(SILENCE_WINDOW_SECONDS * SAMPLE_RATE)
    audio = np.asarray(samples, dtype=np.float64)
    whole = len(audio) // window
    power = (audio[: whole * window].reshape(whole, window) ** 2).mean(axis=1)
    if len(audio) > whole * window:  # the last, shorter window over its own samples
        power = np.append(power, (audio[whole * window :] ** 2).mean())
    return np.sqrt(power) >= SILENCE_RMS


def loud_spans(samples: Any) -> list[tuple[float, float]]:
    """(start, end) in seconds of the parts of ``samples`` that aren't silence: what Whisper
    is given with ``vad_filter`` on. Only stretches silent for 2 s or more are left out."""

    loud = loud_windows(samples)
    window = SILENCE_WINDOW_SECONDS
    duration = len(samples) / SAMPLE_RATE
    spans: list[list[float]] = []
    for index, on in enumerate(loud):
        if not on:
            continue
        begin, end = index * window, (index + 1) * window
        if spans and begin - spans[-1][1] < WHISPER_GAP_SECONDS:
            spans[-1][1] = end
        else:
            spans.append([begin, end])
    if spans and spans[0][0] < WHISPER_GAP_SECONDS:  # nor a shorter silence at either end
        spans[0][0] = 0.0
    if spans and duration - spans[-1][1] < WHISPER_GAP_SECONDS:
        spans[-1][1] = duration
    return [
        (max(0.0, begin - WHISPER_PAD_SECONDS), min(duration, end + WHISPER_PAD_SECONDS))
        for begin, end in spans
    ]


def holes(
    samples: Any, start: float, end: float, results: list[Result]
) -> list[tuple[float, float]]:
    """The stretches of ``samples`` (the whole audio) from ``start`` to ``end`` that a piece's
    ``results`` leave without a word for HOLE_SECONDS or more, though they are about as loud as
    where it heard words: (from, to) in seconds, the words to take from them when transcribed
    again. None are found without word times."""

    import numpy as np

    times: list[float] = []
    for _start, _end, text, starts in results:
        if str(text).split() and not (starts and len(starts) == len(str(text).split())):
            return []
        times += [float(t) for t in starts or []]
    times.sort()
    window = int(SILENCE_WINDOW_SECONDS * SAMPLE_RATE)
    first, last = max(0, int(start * SAMPLE_RATE)), min(len(samples), int(end * SAMPLE_RATE))
    count = (last - first) // window
    if count <= 0:
        return []
    audio = np.asarray(samples[first : first + count * window], dtype=np.float64)
    rms = np.sqrt((audio.reshape(count, window) ** 2).mean(axis=1))

    def index(time: float) -> int:
        return int(np.clip(round((time - start) / SILENCE_WINDOW_SECONDS), 0, count))

    heard = [rms[index(t) : index(t) + 2] for t in times]
    speech = float(np.median(np.concatenate(heard))) if times else float(np.median(rms))
    loud = rms >= max(SILENCE_RMS, HOLE_LEVEL * speech)
    dip = round(HOLE_DIP_SECONDS / SILENCE_WINDOW_SECONDS)
    found = []
    edges = [None, *times, None]
    for before, after in zip(edges, edges[1:], strict=False):
        # From half a second after the word before it (that word's own sound) to the next word.
        lo = start if before is None else before + 2 * SILENCE_WINDOW_SECONDS
        hi = end if after is None else after
        if hi - lo < HOLE_SECONDS:
            continue
        runs: list[list[int]] = []
        for number in range(index(lo), index(hi)):
            if not loud[number]:
                continue
            if runs and number - runs[-1][1] <= dip:  # a short pause doesn't end it
                runs[-1][1] = number + 1
            else:
                runs.append([number, number + 1])
        for run_start, run_end in runs:
            if (run_end - run_start) * SILENCE_WINDOW_SECONDS < HOLE_SECONDS:
                continue
            # The words to take: not one heard where a word was already heard either side.
            take_from = start if before is None else before + SAME_WORD_SECONDS
            take_to = end if after is None else after - SAME_WORD_SECONDS
            found.append(
                (
                    max(take_from, start + run_start * SILENCE_WINDOW_SECONDS - HOLE_PAD_SECONDS),
                    min(take_to, start + run_end * SILENCE_WINDOW_SECONDS + HOLE_PAD_SECONDS),
                )
            )
    return found


def split_at(results: list[Result], times: list[float]) -> list[Result]:
    """``results`` with each one cut between two of its words wherever one of ``times`` falls
    between them (so words found there can go in between)."""

    out: list[Result] = []
    for start, end, text, starts in results:
        texts = str(text).split()
        if not starts or len(starts) != len(texts):
            out.append((start, end, text, starts))
            continue
        bounds = [0]
        for k in range(1, len(texts)):
            if any(starts[k - 1] < t < starts[k] for t in times):
                bounds.append(k)
        bounds.append(len(texts))
        for number, (a, b) in enumerate(zip(bounds, bounds[1:], strict=False)):
            out.append(
                (
                    start if number == 0 else starts[a],
                    end if b == len(texts) else starts[b],
                    " ".join(texts[a:b]),
                    list(starts[a:b]),
                )
            )
    return out


def within(results: list[Result], start: float, end: float) -> list[Result]:
    """``results`` cut down to the words that start from ``start`` and before ``end``."""

    heard = _words(results)
    first = next((k for k, w in enumerate(heard) if w.time >= start), len(heard))
    last = next((k for k, w in enumerate(heard) if w.time >= end), len(heard))
    return _rebuild(results, heard, first, max(first, last))


# ---- joining ----------------------------------------------------------------------------


def _bare(word: str) -> str:
    return re.sub(r"[^\w']", "", word.casefold())


@dataclass(slots=True)
class _Word:
    time: float
    text: str
    segment: int  # which of the piece's results it is from
    index: int  # which word of that result (-1: a result without word times, whole)


def _words(results: list[Result]) -> list[_Word]:
    words = []
    for number, (start, end, text, starts) in enumerate(results):
        texts = str(text).split()
        if starts and len(starts) == len(texts):
            words += [
                _Word(float(t), w, number, k)
                for k, (t, w) in enumerate(zip(starts, texts, strict=True))
            ]
        else:
            words.append(_Word((float(start) + float(end)) / 2, str(text), number, -1))
    return words


def join(pieces: list[Piece], results: list[list[Result]]) -> list[Result]:
    """The pieces' results (timed from the start of the whole audio) as one transcript: each
    word once, from the piece that heard it whole."""

    if len(pieces) == 1:
        return list(results[0])
    words = [_words(found) for found in results]
    bounds = []
    for piece, heard in zip(pieces, words, strict=True):
        first = next((k for k, w in enumerate(heard) if w.time >= piece.keep_from), len(heard))
        last = next((k for k, w in enumerate(heard) if w.time >= piece.keep_to), len(heard))
        bounds.append([first, max(first, last)])
    for number in range(1, len(pieces)):
        before, after = pieces[number - 1], pieces[number]
        if before.end <= after.start:  # cut in a pause: the pieces only meet
            continue
        _seam(words[number - 1], words[number], before.keep_to, bounds[number - 1], bounds[number])
    joined: list[Result] = []
    for found, heard, (first, last) in zip(results, words, bounds, strict=True):
        joined += _rebuild(found, heard, first, last)
    return joined


def _seam(
    left: list[_Word], right: list[_Word], cut: float, left_bound: list[int], right_bound: list[int]
) -> None:
    """Move the seam between two overlapping pieces to a word both heard near ``cut``: the
    pair whose times agree best, then the one nearest the cut. Without one the cut stands,
    except that words only one piece heard near it are kept from that piece, and a word heard
    at the end of the first and again at the start of the second is kept once."""

    best = None
    for a in range(left_bound[0], len(left)):
        word = left[a]
        if abs(word.time - cut) > ANCHOR_SECONDS or not _bare(word.text):
            continue
        for b in range(0, right_bound[1]):
            other = right[b]
            if (
                abs(other.time - cut) <= ANCHOR_SECONDS
                and abs(other.time - word.time) <= SAME_WORD_SECONDS
                and _bare(other.text) == _bare(word.text)
            ):
                key = (abs(other.time - word.time), abs((word.time + other.time) / 2 - cut))
                if best is None or key < best[0]:
                    best = (key, a, b)
    if best is not None:
        _key, a, b = best
        left_bound[1] = max(left_bound[0], a)
        right_bound[0] = b
        return
    near = OVERLAP_SECONDS + ANCHOR_SECONDS
    left_after = [k for k in range(left_bound[1], len(left)) if left[k].time < cut + near]
    right_before = [k for k in range(right_bound[0]) if right[k].time > cut - near]
    if (
        not left_after
        and right_before
        and not any(cut - near < w.time < cut for w in left[left_bound[0] : left_bound[1]])
    ):
        right_bound[0] = right_before[0]  # the first piece heard nothing there
    elif (
        not right_before
        and left_after
        and not any(cut <= w.time < cut + near for w in right[right_bound[0] : right_bound[1]])
    ):
        left_bound[1] = left_after[-1] + 1  # the second piece heard nothing there
    if left_bound[1] > left_bound[0] and right_bound[1] > right_bound[0]:
        last, first = left[left_bound[1] - 1], right[right_bound[0]]
        if (
            _bare(last.text)
            and _bare(last.text) == _bare(first.text)
            and abs(first.time - last.time) <= SAME_WORD_SECONDS
        ):
            right_bound[0] += 1


def _rebuild(found: list[Result], heard: list[_Word], first: int, last: int) -> list[Result]:
    """The results of one piece cut down to its words ``heard[first:last]``."""

    kept: dict[int, list[_Word]] = {}
    for word in heard[first:last]:
        kept.setdefault(word.segment, []).append(word)
    out: list[Result] = []
    for number, (start, end, text, starts) in enumerate(found):
        mine = kept.get(number)
        if not mine:
            continue
        if mine[0].index < 0 or len(mine) == len(str(text).split()):
            out.append((start, end, text, starts))
            continue
        after = [w for w in heard if w.segment == number and w.index > mine[-1].index]
        out.append(
            (
                start if mine[0].index == 0 else mine[0].time,
                after[0].time if after else end,
                " ".join(word.text for word in mine),
                [word.time for word in mine],
            )
        )
    return out
