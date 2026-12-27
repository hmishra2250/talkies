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

import logging
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .spoken_numbers import SPOKEN_DIGITS

LOG = logging.getLogger(__name__)

Chances = Callable[[Any], Any]  # as speech_chances

SAMPLE_RATE = 16000
MAX_SECONDS = 25.0
SEARCH_SECONDS = 5.0  # each cut is looked for in this last stretch before a piece is too long
OVERLAP_SECONDS = 1.0  # a cut outside a pause: each piece runs this far past it
PAUSE_SECONDS = 0.3  # the audio around a cut that is judged quiet or not
PAUSE_RATIO = 0.2  # a pause is at most this share of the piece's median level
STEP_SECONDS = 0.05  # cuts are tried this far apart
FRAME = 512  # samples that Silero takes at a time, at 16 kHz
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

# A recognizer result: (start, end, text, when each word starts or None), in seconds.
Result = tuple[float, float, str, "list[float] | None"]


class WordStarts(list[float]):
    """One timestamp per word, plus decoder evidence inside a word for gap detection.

    Only word starts go into alignment, subtitles and the saved transcript.
    """

    def __init__(self, starts: Iterable[float], inner: Iterable[float] = ()):
        super().__init__(starts)
        self.inner = list(inner)


def _kept_times(starts: list[float] | None, kept: list[float], end: float) -> list[float]:
    if kept and isinstance(starts, WordStarts):
        return WordStarts(kept, (t for t in starts.inner if kept[0] <= t < end))
    return kept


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


def within_audio(start: float, end: float, duration: float) -> tuple[float, float]:
    """Keep decoder padding out of a saved timeline, without throwing away final words."""

    # The shortest representable subtitle interval is one millisecond.
    start = max(0.0, min(start, duration - 0.001))
    return start, min(duration, max(start + 0.001, end))


def hear(
    samples: Any,
    recognise: Callable[[Any, bool], list[Result]],
    timed: Callable[[], bool],
    *,
    careful: bool = False,
    chances: Chances | None = None,
) -> list[Result]:
    """``samples`` of any length, heard a piece at a time and joined. A silent piece isn't asked
    about, and speech a piece gave no words for is heard again by itself, carefully.

    ``recognise`` hears one piece, carefully or not, and times it from its own start. ``timed``
    says whether it gives word times. It is asked again after each piece, as a model can fail to:
    all is then heard once more, in pieces that only meet, since without word times neither an
    overlap nor a stretch heard again can be placed among the words. ``chances``: as in plan()."""

    overlap = timed()
    pieces = plan(samples, overlap=overlap, chances=chances)
    if len(pieces) == 1:
        return _from(0.0, recognise(samples, careful))
    results: list[list[Result]] = []
    for piece in pieces:
        part = samples[piece.start : piece.end]
        if silent(part):
            results.append([])
            continue
        begin, end = piece.start / SAMPLE_RATE, piece.end / SAMPLE_RATE
        found = _from(begin, recognise(part, careful))
        gaps = holes(samples, begin, end, found, chances=chances) if timed() else []
        for gap in gaps:
            extra = _heard_again(samples, recognise, *gap, chances)
            if extra and not _repeats_code(found, extra):
                found += extra
        if overlap and not timed():
            return hear(samples, recognise, timed, careful=careful, chances=chances)
        if gaps:
            found = split_at(found, [start for start, _end in gaps])
            found.sort(key=lambda result: result[3][0] if result[3] else result[0])
        results.append(found)
    return join(pieces, results)


def _heard_again(
    samples: Any,
    recognise: Callable[[Any, bool], list[Result]],
    start: float,
    end: float,
    chances: Chances | None = None,
) -> list[Result]:
    """The words of the hole from ``start`` to ``end`` (seconds). Carefully (with beam search,
    where the model has it): decoded greedily again, the same audio is often skipped again."""

    LOG.info("No words for %.1f s of speech; transcribing it again", end - start)
    first = max(0, int((start - HOLE_PAD_SECONDS) * SAMPLE_RATE))
    part = samples[first : int((end + HOLE_PAD_SECONDS) * SAMPLE_RATE)]
    offset = first / SAMPLE_RATE
    pieces = plan(part, HOLE_MAX_SECONDS, chances=chances)
    results = []
    for piece in pieces:
        audio = part[piece.start : piece.end]
        skip = len(pieces) > 1 and silent(audio)
        shift = offset + piece.start / SAMPLE_RATE
        results.append([] if skip else _from(shift, recognise(audio, True)))
    timed_from_all = [
        Piece(p.start, p.end, p.keep_from + offset, p.keep_to + offset) for p in pieces
    ]
    return within(join(timed_from_all, results), start, end)


def _from(offset: float, results: list[Any]) -> list[Result]:
    """A piece's results with words in them, timed from ``offset``. A model without word times
    may leave their place out."""

    moved: list[Result] = []
    for start, end, text, *more in results:
        if text.strip():
            starts = [offset + time for time in more[0]] if more and more[0] else None
            if starts and isinstance(more[0], WordStarts):
                starts = WordStarts(starts, [offset + t for t in more[0].inner])
            moved.append((offset + start, offset + end, text.strip(), starts))
    return moved


def plan(
    samples: Any,
    max_seconds: float = MAX_SECONDS,
    *,
    overlap: bool = True,
    chances: Chances | None = None,
) -> list[Piece]:
    """The pieces ``samples`` (mono, 16 kHz) is transcribed in: together they hold all of it.

    Audio up to ``max_seconds`` is one piece, as it always was. Without ``overlap`` (a
    recognizer that can't say when its words start) pieces only meet, wherever they are cut.
    ``chances``: what to ask instead of ``speech_chances`` here (EngineProcess.speech_chances).
    """

    total = len(samples)
    limit = int(max_seconds * SAMPLE_RATE)
    if total <= limit:
        return [Piece(0, total, 0.0, math.inf)]
    pieces = []
    start, keep_from = 0, 0.0
    while total - start > limit:
        cut, pause = _cut(samples, start, max_seconds, overlap, chances)
        run_on = 0 if pause or not overlap else int(OVERLAP_SECONDS * SAMPLE_RATE)
        pieces.append(Piece(start, min(total, cut + run_on), keep_from, cut / SAMPLE_RATE))
        start, keep_from = max(0, cut - run_on), cut / SAMPLE_RATE
    pieces.append(Piece(start, total, keep_from, math.inf))
    return pieces


def _cut(
    samples: Any, start: int, max_seconds: float, overlap: bool, chances: Chances | None = None
) -> tuple[int, bool]:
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
    speech = _speech_near(region, centres, half, chances)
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


def speech_chances(samples: Any) -> Any:
    """Silero's speech probability for each FRAME samples (mono, 16 kHz), the last ones filled up
    with silence."""

    import numpy as np
    from faster_whisper.vad import get_vad_model

    padded = np.pad(np.asarray(samples, dtype=np.float32), (0, -len(samples) % FRAME))
    return np.asarray(get_vad_model()(padded), dtype=np.float64).reshape(-1)


def _speech_near(region: Any, centres: Any, half: int, chances: Chances | None = None) -> Any:
    """Silero's speech probability around each of ``centres`` in ``region`` (zeros when the
    voice detector can't run: the cut is then chosen by loudness alone)."""

    import numpy as np

    try:
        probability = (chances or speech_chances)(region)
    except Exception:  # noqa: BLE001 - no voice detector: loudness alone
        return np.zeros(len(centres))
    first = np.clip((centres - half) // FRAME, 0, len(probability) - 1)
    last = np.clip((centres + half) // FRAME, 0, len(probability) - 1)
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


def _repeats_code(results: list[Result], extra: list[Result]) -> bool:
    """A long identifier has only one word start. Retrying the apparent gap
    inside it can add the very same letters or digits spelled out. Keep a
    retry with any other words, or a repetition outside the original timing.
    """

    letters = []
    for _, _, text, _ in extra:
        for word in text.split():
            part = _bare(word)
            if part in {"dash", "hyphen"}:
                continue
            part = SPOKEN_DIGITS.get(part, part)
            if len(part) != 1 and not (
                part.isdigit() or (any(c.isdigit() for c in part) and "-" in word)
            ):
                return False
            letters.append(part)
    if len("".join(letters)) < 4:
        return False
    # A spoken O inside a code can be the letter or a zero. Match either only
    # against a known identifier in the same audio span.
    spelling = "".join("[o0]" if part == "o" else re.escape(part) for part in letters)
    first, last = extra[0][0], extra[-1][1]
    words = extra[-1][2].split()
    starts = extra[-1][3]
    if starts and len(starts) == len(words):
        # Decoder padding can put the segment end beyond the next word even
        # when the last recovered token starts inside the original identifier.
        last = starts[-1]
    for _, end, text, starts in results:
        words = text.split()
        if not starts or len(starts) != len(words):
            continue
        for word, begin, stop in zip(words, starts, [*starts[1:], end], strict=True):
            if (
                begin <= first
                and last <= stop + SAME_WORD_SECONDS
                and ("-" in word or any(c.isdigit() for c in word))
                and re.search(spelling + "$", _bare(word)) is not None
            ):
                return True
    return False


def holes(
    samples: Any, start: float, end: float, results: list[Result], *, chances: Chances | None = None
) -> list[tuple[float, float]]:
    """The stretches of ``samples`` (the whole audio) from ``start`` to ``end`` that a piece's
    ``results`` leave without a word for HOLE_SECONDS or more, though they are about as loud as
    where it heard words or the detector confirms quieter speech. The times are those to take
    from them when transcribed again. None are found without word times."""

    import numpy as np

    times: list[float] = []
    inner: list[float] = []
    for _start, _end, text, starts in results:
        words = str(text).split()
        if words and not (starts and len(starts) == len(words)):
            return []
        times += [float(t) for t in starts or []]
        if isinstance(starts, WordStarts):
            inner.extend(t for t in starts.inner if start <= t < end)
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
    # A long ID or amount can have several seconds of tokens after its only
    # word start. Retry only uncovered speech, keeping the word-based level.
    edges = [None, *sorted(times + inner), None]
    for before, after in zip(edges, edges[1:], strict=False):
        # From half a second after the word before it (that word's own sound) to the next word.
        lo = start if before is None else before + 2 * SILENCE_WINDOW_SECONDS
        hi = end if after is None else after
        if hi - lo < HOLE_SECONDS:
            continue
        # A quieter person may be below half the first speaker's level. Only
        # add windows above the silence floor that the detector hears as speech.
        a, b = index(lo), index(hi)
        present = loud[a:b].copy()
        quiet = ~present & (rms[a:b] >= SILENCE_RMS)
        if quiet.any():
            region = audio[a * window : b * window]
            centres = np.flatnonzero(quiet) * window + window // 2
            present[quiet] = _speech_near(region, centres, window // 2, chances) >= 0.7
        runs: list[list[int]] = []
        for number, heard_here in enumerate(present, start=a):
            if not heard_here:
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
            stop = end if b == len(texts) else starts[b]
            out.append(
                (
                    start if number == 0 else starts[a],
                    stop,
                    " ".join(texts[a:b]),
                    _kept_times(starts, starts[a:b], stop),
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
    """Join two overlapping pieces near ``cut``: the first piece's words up to some point, then
    the second's from some point. Words both heard (the same word, or a different one, at about
    the same time) are kept once, from the piece whose side of the cut they are on; a word only
    one piece heard is kept if it is on that piece's side of the cut, or if the other piece
    heard nothing near it. Of the ways to join, the one that does this best is used."""

    near = OVERLAP_SECONDS + ANCHOR_SECONDS
    low = left_bound[0]
    while low < len(left) and left[low].time <= cut - near:
        low += 1
    high = right_bound[1]
    while high > 0 and right[high - 1].time >= cut + near:
        high -= 1
    ours, theirs = range(low, len(left)), range(high)
    pairs = _pairs(left, right, ours, theirs)
    # The words each piece heard that the other didn't.
    only_left = [a for a in ours if not any(a in mine for mine, _theirs in pairs)]
    only_right = [b for b in theirs if not any(b in other for _mine, other in pairs)]

    def alone(words: list[_Word], among: list[int], time: float) -> bool:
        return not any(abs(words[k].time - time) <= ANCHOR_SECONDS for k in among)

    # Whether each of those should be kept: yes on its piece's side of the cut, or where the
    # other piece heard nothing else.
    keep_left = {a: left[a].time < cut or alone(right, only_right, left[a].time) for a in only_left}
    keep_right = {
        b: right[b].time >= cut or alone(left, only_left, right[b].time) for b in only_right
    }
    best = None
    for stop in range(low, len(left) + 1):
        for start in range(high + 1):
            wrong = side = 0
            for mine, other in pairs:
                from_left = [a < stop for a in mine]
                from_right = [b >= start for b in other]
                if all(from_left) == any(from_left) != any(from_right) == all(from_right):
                    middle = (left[mine[0]].time + right[other[0]].time) / 2
                    side += from_left[0] != (middle < cut)
                else:
                    wrong += 1  # lost, kept twice, or kept in part
            wrong += sum((a < stop) != keep_left[a] for a in only_left)
            wrong += sum((b >= start) != keep_right[b] for b in only_right)
            moved = abs(stop - left_bound[1]) + abs(start - right_bound[0])
            key = (wrong, side, moved)
            if best is None or key < best[0]:
                best = (key, stop, start)
    assert best is not None
    left_bound[1], right_bound[0] = best[1], best[2]


def _pairs(
    left: list[_Word], right: list[_Word], ours: range, theirs: range
) -> list[tuple[list[int], list[int]]]:
    """The words (by index) both pieces heard, in order: the same word at about the same time
    (or one piece's word as two of the other's, "ice-cream" and "ice cream"), or else another
    word in its place. Found as an edit distance: a word left unpaired costs 2, a different
    word in its place 3, the same word nothing; between equals, the times that agree best."""

    def same(first: list[_Word], second: list[_Word]) -> bool:
        text = "".join(_bare(word.text) for word in first)
        return bool(text) and text == "".join(_bare(word.text) for word in second)

    rows, columns = len(ours), len(theirs)
    unreachable = (math.inf, math.inf)
    best = [[unreachable] * (columns + 1) for _ in range(rows + 1)]
    step: list[list[tuple[int, int] | None]] = [[None] * (columns + 1) for _ in range(rows + 1)]
    best[0][0] = (0, 0.0)
    for i in range(rows + 1):
        for j in range(columns + 1):
            options = []
            if i:
                options.append(((best[i - 1][j][0] + 2, best[i - 1][j][1]), (1, 0)))
            if j:
                options.append(((best[i][j - 1][0] + 2, best[i][j - 1][1]), (0, 1)))
            for di, dj in ((1, 1), (1, 2), (2, 1)):
                if i < di or j < dj:
                    continue
                mine = [left[ours[k]] for k in range(i - di, i)]
                other = [right[theirs[k]] for k in range(j - dj, j)]
                drift = abs(mine[0].time - other[0].time)
                if drift > SAME_WORD_SECONDS:
                    continue
                if (di, dj) != (1, 1) and (
                    # Two words for one: both of them words, and said within one word's time.
                    not all(_bare(word.text) for word in mine + other)
                    or max(word.time for word in mine + other) - mine[0].time > ANCHOR_SECONDS
                ):
                    continue
                if same(mine, other):
                    cost = 0
                elif (di, dj) == (1, 1):
                    cost = 3
                else:
                    continue
                before = best[i - di][j - dj]
                options.append(((before[0] + cost, before[1] + drift), (di, dj)))
            if options:
                best[i][j], step[i][j] = min(options, key=lambda option: option[0])
    pairs = []
    i, j = rows, columns
    while i or j:
        move = step[i][j]
        assert move is not None
        di, dj = move
        if di and dj:
            pairs.append(
                ([ours[k] for k in range(i - di, i)], [theirs[k] for k in range(j - dj, j)])
            )
        i, j = i - di, j - dj
    return pairs[::-1]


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
        stop = after[0].time if after else end
        out.append(
            (
                start if mine[0].index == 0 else mine[0].time,
                stop,
                " ".join(word.text for word in mine),
                _kept_times(starts, [word.time for word in mine], stop),
            )
        )
    return out
