"""Live transcription of a recording while it is still being written.

ffmpeg writes the recording as a plain PCM WAV file. A background thread reads the new audio
every couple of seconds and, once enough has gathered, transcribes it in chunks cut at the
quietest moment near the end, so words are rarely split across chunks. The segments it
produces are what the live meeting view, the "paste meeting context" shortcut and the MCP
server show while the meeting is still going; at the end only the unread tail is transcribed,
so stopping a long meeting is quick.

While the panel is visible it can also request replaceable captions before a chunk is ready.
These use the same worker and never enter final segments, saved text or assistant context.

Meetings are recorded in stereo, microphone on the left and the speaker output on the right.
Mixed to one (the default), words are labelled where one side consistently dominates the
signal. A word or two whose side is unclear goes with the line it is in; a longer stretch stays
unattributed. With ``by_channel`` (``behavior.separate_channels``)
each side is transcribed by itself, so its lines are "you" or "them". Against AMI's human
transcripts that kept more words said over someone else, but took about 1.6x the time. A mono
recording (voice
notes, a Linux meeting without the speakers' monitor) has no labels.
"""

from __future__ import annotations

import logging
import re
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .second_try import Tries

from .pauses import gap_line
from .text import UNSPACED_SCRIPT

LOG = logging.getLogger(__name__)

# A function that transcribes mono float32 samples at the recording's rate and returns
# (start, end, text) segments, timed from the start of the samples.
SegmentTranscriber = Callable[[Any], list[tuple[float, float, str]]]

CHUNK_SECONDS = 12.0  # transcribe once this much new audio has gathered
MAX_CHUNK_SECONDS = 25.0  # never let a chunk grow past this, even without a pause
CUT_WINDOW_SECONDS = 4.0  # look for the quietest moment in this final stretch of a chunk
# A live meeting can wait briefly for a breath. Drafts still show the entire pending phrase.
MEETING_GRACE_SECONDS = 4.0
QUIET_STEP_SECONDS = 0.1
POLL_SECONDS = 2.0
# Display-only hypotheses use the same worker as final chunks. A short first pass gets
# words onto the panel before a pause-aligned chunk is ready; subsequent passes are bounded
# in both context and frequency, and back off when inference is slow.
PREVIEW_MIN_SECONDS = 0.6
PREVIEW_INTERVAL_SECONDS = 0.65
PREVIEW_WINDOW_SECONDS = 12.0
PREVIEW_POLL_SECONDS = 0.25
# At most half of the worker's time goes to drafts. A four-times decode cooldown
# made a 2 s recognizer wait 8 s between drafts during uninterrupted speech.
PREVIEW_DUTY_FACTOR = 2.0
PREVIEW_DISPLAY_LEASE_SECONDS = 5.0
SILENCE_RMS = 0.004  # quiet throughout, subject to a final meeting speech check
SILENCE_WINDOW_SECONDS = 0.25  # judged over windows this short, on each channel by itself
QUIET_MEETING_GAIN = 32.0  # at most about 30 dB, only on a copy for speech detection and ASR
SPEAKER_RATIO = 1.6  # one side must be this much louder to name the speaker
REMOTE_ZERO_SECONDS = 12.0  # report a sustained digital-zero call track after it carried audio
UNHEARD_CALL_WORDS = 40  # and one that never did, once this much was said into the microphone
# Parakeet now and then leaves a whole sentence out of a chunk: its greedy decoding skips ahead
# several seconds, and which sentence depends on where the chunk starts. So in a meeting, where
# the voice detector hears speech that no word covers, that stretch is transcribed again by
# itself, with beam search, and its words go in. Measured on three 10-minute AMI calls at four
# chunk phases against Whisper large-v3-turbo: whole stretches of 5+ words Parakeet left out
# fell from 6.9 to 2.1 s per 10 minutes (6.3 to 0.8 s transcribing a file again), with no
# more words written twice, for 21% more transcription time, spread over the meeting.
HOLE_MIN_SECONDS = 1.0  # a shorter stretch without words is a pause, a laugh or a filler
HOLE_PAD_SECONDS = 0.3  # transcribed with this much audio either side, so its words are whole
# Without word times, retry only a substantial stretch after the final line. A short pause
# often includes a trailing syllable that would be written twice.
TAIL_SECONDS = 3.0
TAIL_SPEECH_SECONDS = 2.0
WORD_SECONDS = 1.0  # a word is taken to last at most this long after it starts
# A stretch heard again as only these (a laugh, "mm-hmm") was left out for a reason: not a
# sentence, so it stays out.
_SOUNDS = re.compile(r"(?:ha|he|hah|heh|hm+|mm+|m+-?hm+|mhm|h?uh+|um+|ah+|oh+|er+m*)")
# In a meeting each side is transcribed by itself, so when the user and someone on the call
# talk at once the quieter one is not lost under the louder one, as in the two mixed; the side
# also says who spoke. Measured on three 10-minute AMI calls (one person's headset as the
# microphone, the other three mixed as the call) at four chunk phases against Whisper
# large-v3-turbo on each side: of the moments where both talked, those where the quieter
# side's words were lost fell from 7.3 to 2.0 s per 10 minutes (its words lost, 5.8 to 2.6 s),
# and no run of 5+ words was left out (1.5 s before), for 31% more model time (39% with the
# voice detector) and 7% more words written twice.
#
# A side is transcribed only where it is heard by itself: in some quarter second above silence
# and at least OWN_RATIO as loud as the other side. What each side hears of the other (a
# headset's crosstalk, the call through laptop speakers) is quieter than that.
OWN_RATIO = 0.5
ECHO_SECONDS = 1.0  # the same word on both sides this close together was said once
ECHO_SHARE = 0.75  # a line mostly heard louder on the other side is that side's, heard again


@dataclass(frozen=True, slots=True)
class Segment:
    start: float  # seconds from the start of the recording
    end: float
    text: str
    speaker: str | None = None  # "you", "them", "mic" when remote is silent, or None when unknown
    voice: str | None = None  # "them-2": which voice on that side, once voices are told apart
    # When each word of ``text`` starts (seconds from the start of the recording), when the
    # transcriber says: so a line can be split where the speaker changes.
    words: tuple[float, ...] | None = None

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        if out["words"] is None:
            del out["words"]
        else:
            out["words"] = [round(start, 2) for start in out["words"]]
        return out


# A line is split where the speaker changes, but not for a word or two: a short run is more
# often the bleed of a loud word, a laugh or a mistimed word than a real turn. Measured on AMI
# calls (one person's headset as the user, the other three mixed as the call), scored word by
# word: splitting gave 1.2 points more words to the right person on ES2004a (91.5 -> 92.7%)
# and 2.1 on IS1009a (89.6 -> 91.7%); runs of 3 words / 1 s and 5 / 2 s did about as well,
# 1 / 0.3 s worse than not splitting.
SPLIT_MIN_WORDS = 5
SPLIT_MIN_SECONDS = 2.0


def split_segment(
    segment: dict[str, Any], labels: list[Any], *, smooth: bool = True
) -> list[tuple[dict[str, Any], Any]]:
    """A segment cut where the per-word ``labels`` change: (piece, label) for each piece.

    Words with no label (None) go with their neighbours, short runs join the longer neighbour,
    and each piece keeps its words' times. Without word times (or when they don't match the
    words) the segment stays whole, with the label heard over most of it. Not ``smooth``: a
    short run that has a label stays as it is, and so does a long one without. A word or two
    without one still goes with its neighbours: nobody's "try" in the middle of a sentence
    makes three lines of it.
    """

    words = segment.get("words")
    texts = str(segment.get("text") or "").split()
    if not words or len(words) != len(texts) or len(labels) != len(texts):
        known = [label for label in labels if label is not None]
        return [(dict(segment), max(set(known), key=known.count) if known else None)]
    end = float(segment["end"])
    times = [float(start) for start in words]
    lengths = [
        max(0.0, (times[i + 1] if i + 1 < len(times) else end) - times[i])
        for i in range(len(times))
    ]
    runs: list[list[Any]] = []  # [label, first word, last word + 1]
    for index, label in enumerate(labels):
        if runs and runs[-1][0] == label:
            runs[-1][2] = index + 1
        else:
            runs.append([label, index, index + 1])

    def size(run: list[Any]) -> tuple[int, float]:
        return run[2] - run[1], sum(lengths[run[1] : run[2]])

    def join(at: int) -> None:
        left = runs[at - 1] if at > 0 else None
        right = runs[at + 1] if at + 1 < len(runs) else None
        into = left if right is None or (left is not None and size(left) >= size(right)) else right
        into[1], into[2] = min(into[1], runs[at][1]), max(into[2], runs[at][2])
        del runs[at]
        for index in range(len(runs) - 1):  # neighbours now alike: one run
            if runs[index][0] == runs[index + 1][0]:
                runs[index][2] = runs[index + 1][2]
                del runs[index + 1]
                break

    while len(runs) > 1:
        short = [
            i
            for i, run in enumerate(runs)
            if size(run)[0] < SPLIT_MIN_WORDS or size(run)[1] < SPLIT_MIN_SECONDS
        ]
        unlabelled = [i for i in (range(len(runs)) if smooth else short) if runs[i][0] is None]
        if not smooth:
            short = []
        if unlabelled:
            join(unlabelled[0])
        elif short:
            join(min(short, key=lambda i: size(runs[i])))
        else:
            break
    pieces = []
    for number, (label, first, last) in enumerate(runs):
        piece = dict(segment)
        piece.update(
            start=float(segment["start"]) if number == 0 else times[first],
            end=end if last == len(times) else times[last],
            text=" ".join(texts[first:last]),
            words=times[first:last],
        )
        pieces.append((piece, label))
    return pieces


NEAR_SECONDS = 1.0  # words without a speaker this close to somebody's line are taken to be theirs


def with_neighbours(found: list[Segment], before: Segment | None = None) -> list[Segment]:
    """``found`` with the short lines nobody is named for given to the nearest line's speaker,
    ``before`` (the line said last) included; the earlier of two as near. A longer one stays
    without: it can be both sides at once."""

    out: list[Segment] = []
    for index, line in enumerate(found):
        short = len(line.text.split()) < SPLIT_MIN_WORDS
        if line.speaker is None and short:
            last = out[-1] if out else before
            after = next((s for s in found[index + 1 :] if s.speaker is not None), None)
            near = [
                (gap, side)
                for gap, side in (
                    (line.start - last.end, last.speaker) if last else (0.0, None),
                    (after.start - line.end, after.speaker) if after else (0.0, None),
                )
                if side is not None and gap <= NEAR_SECONDS
            ]
            if near:
                line = replace(line, speaker=min(near, key=lambda one: one[0])[1])
        out.append(line)
    return out


def _clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    return (
        f"{hours}:{rest // 60:02d}:{rest % 60:02d}"
        if hours
        else f"{rest // 60:02d}:{rest % 60:02d}"
    )


SPEAKER_NAMES = {"you": "You", "them": "Them", "mic": "Mic"}
MERGE_GAP_SECONDS = 20.0  # a longer pause starts a new line, even for the same speaker
MERGE_LINE_CHARS = 600


def speaker_label(segment: dict[str, Any], voices: dict[str, Any] | None = None) -> str:
    """ "Priya" once named, "Speaker 2" when a side has several voices, else "You" or "Them"."""

    speaker = str(segment.get("speaker") or "")
    voice = segment.get("voice")
    attribution = segment.get("attribution")
    if not voice and attribution in ("overlap", "uncertain"):
        label = "Overlapping voices" if attribution == "overlap" else "Speaker unclear"
        source = "call" if speaker == "them" else "mic" if speaker in {"mic", "you"} else ""
        return f"{label} ({source})" if source else label
    if voice and voices:
        name = str((voices.get(voice) or {}).get("name") or "").strip()
        if name:
            return name
        if str(voice).startswith("room-"):  # someone in the room, on the user's microphone
            if sum(1 for key in voices if key.startswith("room-")) > 1:
                return f"Room {str(voice).rsplit('-', 1)[-1]}"
            return "In the room"
        side = str(voice).rsplit("-", 1)[0]  # the lines of a file added have no side, only this
        if sum(1 for key in voices if key.startswith(f"{side}-")) > 1:
            return f"Speaker {str(voice).rsplit('-', 1)[-1]}"
    return SPEAKER_NAMES.get(speaker, "")


ASIDE_WORDS = 2
ASIDE_CHARACTERS = 4  # where no spaces show how many words it is: "对对", "そうだね"
ASIDE_GAP_SECONDS = 0.5
_SENTENCE_ENDS = re.compile(r"[.!?…।॥。！？][\"'”’)\]]*$")


def asides(segments: list[dict[str, Any]]) -> set[int]:
    """Which lines are a word or two nobody can be given, in the middle of one person's sentence
    (somebody's "mm-hm" over it): shown inside that line, marked, instead of cutting it in
    three. They stay lines of their own in what is saved. As meeting.js does (asidesOf)."""

    def whose(segment: dict[str, Any]) -> tuple[Any, Any] | None:
        unclear = not segment.get("voice") and segment.get("attribution")
        return None if unclear else (segment.get("speaker"), segment.get("voice"))

    def short(text: str) -> bool:
        if UNSPACED_SCRIPT.search(text):
            return len(text) <= ASIDE_CHARACTERS
        return len(text.split()) <= ASIDE_WORDS

    found = set()
    for at in range(1, len(segments) - 1):
        before, this, after = segments[at - 1 : at + 2]
        if (
            whose(this) is None
            and whose(before) is not None
            and whose(before) == whose(after)
            and this.get("speaker") == before.get("speaker")
            and short(str(this["text"]).strip())
            and not any(_SENTENCE_ENDS.search(str(one["text"]).strip()) for one in (before, this))
            and float(this["start"]) - float(before["end"]) <= ASIDE_GAP_SECONDS
            and float(after["start"]) - float(this["end"]) <= ASIDE_GAP_SECONDS
            and not this.get("after_pause")
            and not after.get("after_pause")
        ):
            found.add(at)
    return found


def _aside(segment: dict[str, Any]) -> str:
    return f"[{speaker_label({**segment, 'speaker': ''})}: {str(segment['text']).strip()}]"


def _segment_end(segment: Segment | dict[str, Any]) -> float:
    return float(segment["end"]) if isinstance(segment, dict) else float(segment.end)


def within_last(segments: list[Any], minutes: float) -> list[Any]:
    """The lines of the last ``minutes``, counted back from the newest line's end: what an
    assistant is handed as "the last 5 minutes" (companion.build_context), and what the live
    panel copies as them."""

    if not segments:
        return []
    horizon = max(_segment_end(segment) for segment in segments) - minutes * 60
    return [segment for segment in segments if _segment_end(segment) >= horizon]


def copy_text(
    segments: list[dict[str, Any]],
    voices: dict[str, Any] | None = None,
    *,
    minutes: float | None = None,
    span: tuple[float, float] | None = None,
) -> str:
    """A live transcript as plain text to copy, with the speakers' names: all of it so far or
    its last ``minutes``, as "[mm:ss] Priya: ..." lines (format_segments); or the one line the
    window shows from ``span``'s start to its end, as "Priya: ...". That line is the turn of one
    speaker, so another's words said over it (the other channel) are not in it."""

    if span is None:
        return format_segments(within_last(segments, minutes) if minutes else segments, voices)
    start, end = span
    inside = [
        (at, segment)
        for at, segment in enumerate(segments)
        if float(segment["start"]) >= start - 0.01 and float(segment["end"]) <= end + 0.01
    ]
    if not inside:
        return ""
    first, begun = inside[0]
    label = speaker_label(begun, voices)
    within = asides(segments) - {first}  # of all the lines: one can end the turn
    text = " ".join(
        _aside(segment) if at in within else str(segment["text"]).strip()
        for at, segment in inside
        if at in within or speaker_label(segment, voices) == label
    )
    return f"{label}: {text}" if label else text


def format_segments(
    segments: list[Segment] | list[dict[str, Any]],
    voices: dict[str, Any] | None = None,
    *,
    inside: bool = True,
) -> str:
    """Transcript lines: "[mm:ss] You: text", or "[mm:ss] Priya: text" once voices are named.

    Consecutive segments by the same speaker share a line while the pauses between them are
    short and the line stays readable; a long monologue still gets a timestamp now and then.
    A word nobody can be given in the middle of somebody's sentence stays in their line, marked:
    "I'll send the [Overlapping voices: signed] contract" (asides; not if ``inside`` is off).
    """

    lines: list[str] = []
    last_label: object = object()
    last_end = 0.0
    items = [raw.as_dict() if isinstance(raw, Segment) else raw for raw in segments]
    within = asides(items) if inside else set()
    for at, segment in enumerate(items):
        if at in within:
            lines[-1] += f" {_aside(segment)}"
            last_end = float(segment["end"])
            continue
        if gap := gap_line(segment):  # pauses.marked
            lines.append(gap)
            last_label = object()
        label = speaker_label(segment, voices)
        start, end = float(segment["start"]), float(segment["end"])
        same_turn = (
            lines
            and label == last_label
            and start - last_end <= MERGE_GAP_SECONDS
            and len(lines[-1]) < MERGE_LINE_CHARS
        )
        last_end = end
        if same_turn:
            lines[-1] += " " + segment["text"]
            continue
        prefix = f"{label}: " if label else ""
        lines.append(f"[{_clock(start)}] {prefix}{segment['text']}")
        last_label = label
    return "\n".join(lines)


def heard_spans(results: list[tuple[Any, ...]]) -> list[tuple[float, float]]:
    """The times a transcriber's (start, end, text[, word starts]) results have words in.

    A word lasts until the next one starts, but at most WORD_SECONDS: after the last word of a
    sentence the segment's end can lie well past it. Without word times, the whole segment.
    """

    spans = []
    for start, end, text, *more in results:
        words = more[0] if more and more[0] else None
        if not words or len(words) != len(str(text).split()):
            spans.append((float(start), float(end)))
            continue
        ends = [*words[1:], end]
        spans += [
            (float(word), min(float(after), float(word) + WORD_SECONDS))
            for word, after in zip(words, ends, strict=True)
        ]
    return sorted(spans)


def speech_holes(
    speech: list[tuple[float, float]],
    heard: list[tuple[float, float]],
    min_seconds: float = HOLE_MIN_SECONDS,
) -> list[tuple[float, float]]:
    """The parts of ``speech`` that no ``heard`` span covers, at least ``min_seconds`` long."""

    holes = []
    for begin, end in speech:
        cursor = begin
        for start, stop in heard:
            if stop <= cursor or start >= end:
                continue
            if start - cursor >= min_seconds:
                holes.append((cursor, start))
            cursor = max(cursor, stop)
            if cursor >= end:
                break
        if end - cursor >= min_seconds:
            holes.append((cursor, end))
    return holes


def _bare(word: str) -> str:
    """A word without case or the punctuation around it, to compare it with another."""

    return word.lower().strip(".,!?;:\"'()…-")


def find_speech(mono: Any, rate: int) -> list[tuple[float, float]]:
    """(start, end) of each stretch of speech, in seconds, by the Silero voice detector that
    ships with faster-whisper (the one parakeet.py splits long audio with)."""

    if rate != 16000:
        return []
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    spans = get_speech_timestamps(
        mono, VadOptions(min_silence_duration_ms=500, speech_pad_ms=100), sampling_rate=rate
    )
    return [(span["start"] / rate, span["end"] / rate) for span in spans]


def speech_finder(engine: Any) -> Callable[[Any, int], list[tuple[float, float]]]:
    """``find_speech`` for the service: asked of the speech model's own process where ``engine``
    has one (engine_process.py), so that the service itself loads no voice detector."""

    return getattr(engine, "speech", None) or find_speech


def _timed_words(result: tuple[Any, ...]) -> tuple[list[str], list[float] | None]:
    """A transcriber result's words, and when each starts (None without word times)."""

    _start, _end, text, *more = result
    words = str(text).split()
    times = more[0] if more and more[0] and len(more[0]) == len(words) else None
    return words, times


def _first_word(result: tuple[Any, ...]) -> float:
    """When a transcriber result's first word starts (its start, without word times)."""

    _words, times = _timed_words(result)
    return float(times[0]) if times else float(result[0])


def _split_at(result: tuple[Any, ...], cuts: list[float]) -> list[tuple[Any, ...]]:
    """A transcriber result cut between two of its words wherever one of ``cuts`` falls
    between them, each piece ending where the next begins (whole without word times)."""

    words, times = _timed_words(result)
    if times is None:
        return [result]
    bounds = [0]
    for k in range(1, len(words)):
        if any(times[k - 1] < cut < times[k] for cut in cuts):
            bounds.append(k)
    if len(bounds) == 1:
        return [result]
    bounds.append(len(words))
    pieces = []
    for number, (first, last) in enumerate(zip(bounds, bounds[1:], strict=False)):
        end = result[1] if last == len(words) else min(c for c in cuts if c > times[last - 1])
        pieces.append(
            (
                result[0] if number == 0 else times[first],
                end,
                " ".join(words[first:last]),
                list(times[first:last]),
            )
        )
    return pieces


def _overlap(ours: list[tuple[float, str]], theirs: list[tuple[float, str]]) -> int:
    """How many of the (start, bare word) ``ours`` begins with are the last of ``theirs``, word
    for word and each within WORD_SECONDS of it."""

    for size in range(min(len(ours), len(theirs)), 0, -1):
        if all(
            word == other and abs(start - when) < WORD_SECONDS
            for (start, word), (when, other) in zip(ours[:size], theirs[-size:], strict=True)
        ):
            return size
    return 0


def _level(audio: Any, side: int, begin: float, end: float, rate: int) -> float:
    """The mean power of one side of ``audio`` from ``begin`` to ``end`` seconds."""

    first = max(0, int(begin * rate))
    part = audio[first : max(first + 1, int(end * rate)), side]
    return float((part**2).mean()) if len(part) else 0.0


def acoustic_echo(
    audio: Any, rate: int, begin: float, end: float, *, threshold: float = 0.95
) -> bool:
    """Whether the channels carry a scaled copy of the same sound within 300 ms."""

    import numpy as np

    # Bound the work to two seconds. Text, timestamps and power alone cannot tell an
    # echo from two people saying "yes" simultaneously. Require a scaled copy of the
    # waveform, allowing the playback/capture delay and inverted microphone polarity.
    first = max(0, int(begin * rate))
    last = min(len(audio), int(end * rate), first + 2 * rate)
    part = np.asarray(audio[first:last], dtype=np.float64)
    minimum = max(2, int(0.08 * rate))
    if len(part) < minimum or not np.isfinite(part).all():
        return False
    x, y = part[:, 0], part[:, 1]
    count = len(x)
    lag = min(int(0.3 * rate), count - minimum)
    shifts = np.arange(-lag, lag + 1)
    x_start, x_end = np.maximum(0, -shifts), np.minimum(count, count - shifts)
    y_start, y_end = x_start + shifts, x_end + shifts
    lengths = x_end - x_start

    def sums(values: Any, start: Any, stop: Any) -> tuple[Any, Any]:
        total = np.concatenate(([0.0], np.cumsum(values)))
        squares = np.concatenate(([0.0], np.cumsum(values * values)))
        return total[stop] - total[start], squares[stop] - squares[start]

    sx, xx = sums(x, x_start, x_end)
    sy, yy = sums(y, y_start, y_end)
    size = 1 << (2 * count - 1).bit_length()
    cross = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(x, size)), size)
    covariance = cross[shifts % size] - sx * sy / lengths
    energy_x = np.maximum(0, xx - sx * sx / lengths)
    energy_y = np.maximum(0, yy - sy * sy / lengths)
    denominator = np.sqrt(energy_x * energy_y)
    # Silence and constant offsets provide no evidence of a shared voice.
    valid = denominator > lengths * 1e-12
    return bool(np.any(np.abs(covariance[valid]) >= threshold * denominator[valid]))


def drop_echoes(
    you: list[tuple[Any, ...]], them: list[tuple[Any, ...]], audio: Any, rate: int
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """The two sides' transcriber results with the words both heard kept once, on the side
    that was louder while they were said.

    Each side also hears the other a little (a headset's crosstalk, the call through the
    laptop's speakers), so the same words can come out of both. Two lines said at the same
    time are compared word by word; words they share (within ECHO_SECONDS of each other,
    when both have times) are left out of the quieter side's line only when the waveforms
    also match within 300 ms. A line left out mostly
    like that is left out whole: the rest of it is the other side, heard less well.
    """

    import difflib

    shared: dict[tuple[int, int], set[int]] = {}  # (side, line) -> words heard on the other
    for i, mine in enumerate(you):
        my_words, my_times = _timed_words(mine)
        for j, theirs in enumerate(them):
            begin, end = max(mine[0], theirs[0]), min(mine[1], theirs[1])
            if end <= begin:  # not said at the same time
                continue
            their_words, their_times = _timed_words(theirs)
            matcher = difflib.SequenceMatcher(
                None, [_bare(w) for w in my_words], [_bare(w) for w in their_words], autojunk=False
            )
            pairs = [
                (block.a + k, block.b + k)
                for block in matcher.get_matching_blocks()
                for k in range(block.size)
                if _bare(my_words[block.a + k])
                and (
                    my_times is None
                    or their_times is None
                    or abs(my_times[block.a + k] - their_times[block.b + k]) < ECHO_SECONDS
                )
            ]
            if not pairs or not acoustic_echo(audio, rate, begin, end):
                continue
            if _level(audio, 0, begin, end, rate) >= _level(audio, 1, begin, end, rate):
                shared.setdefault((1, j), set()).update(b for _a, b in pairs)
            else:
                shared.setdefault((0, i), set()).update(a for a, _b in pairs)

    def kept(side: int, results: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        out = []
        for index, result in enumerate(results):
            echoed = shared.get((side, index))
            if not echoed:
                out.append(result)
                continue
            words, times = _timed_words(result)
            if len(echoed) >= ECHO_SHARE * len(words):
                continue
            if times is None:  # can't tell where its words are: kept whole
                out.append(result)
                continue
            left = [
                (t, w) for k, (t, w) in enumerate(zip(times, words, strict=True)) if k not in echoed
            ]
            out.append(
                (
                    result[0] if 0 not in echoed else left[0][0],
                    result[1],
                    " ".join(w for _t, w in left),
                    [t for t, _w in left],
                )
            )
        return out

    return kept(0, you), kept(1, them)


def pause_interruptions(
    you: list[tuple[Any, ...]], them: list[tuple[Any, ...]], audio: Any, rate: int
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Place a short interruption before a resumed answer when word times and silence agree."""

    import numpy as np

    def timed(result: tuple[Any, ...]) -> bool:
        _words, times = _timed_words(result)
        return bool(
            times
            and np.isfinite([result[0], result[1], *times]).all()
            and result[0] <= times[0] <= times[-1] <= result[1]
            and all(a <= b for a, b in zip(times, times[1:], strict=False))
        )

    def split(
        side: int, ours: list[tuple[Any, ...]], theirs: list[tuple[Any, ...]]
    ) -> list[tuple[Any, ...]]:
        out = []
        for result in ours:
            if not timed(result):
                out.append(result)
                continue
            _words, times = _timed_words(result)
            cuts = []
            for other in theirs:
                if not timed(other) or not (result[0] < other[0] < other[1] < result[1]):
                    continue
                first = max(0, int(other[0] * rate))
                last = min(len(audio), int(other[1] * rate))
                step = max(1, int(0.02 * rate))
                sample = audio[first:last, side]
                frames = len(sample) // step
                if not frames:
                    continue
                levels = (sample[: frames * step].reshape(frames, step) ** 2).mean(axis=1)
                quiet = np.concatenate(([False], levels < (2 * SILENCE_RMS) ** 2, [False]))
                edges = np.diff(quiet.astype(np.int8))
                gaps = [
                    (a, b)
                    for a, b in zip(
                        np.flatnonzero(edges == 1), np.flatnonzero(edges == -1), strict=True
                    )
                    if (b - a) * step / rate >= 0.3
                ]
                if not gaps:
                    continue
                begin, end = max(gaps, key=lambda gap: gap[1] - gap[0])
                cut = first / rate + int(begin + end) * step / (2 * rate)
                if times and any(
                    a < cut < b and b - a >= 0.4 for a, b in zip(times, times[1:], strict=False)
                ):
                    cuts.append(cut)
            out.extend(_split_at(result, cuts))
        return out

    return split(0, you, them), split(1, them, you)


def wav_data_offset(header: bytes) -> tuple[int, int, int] | None:
    """(offset of the PCM data, channels, sample rate) of a 16-bit WAV header, if complete."""

    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        return None
    position, channels, rate = 12, 0, 0
    while position + 8 <= len(header):
        chunk, size = (
            header[position : position + 4],
            struct.unpack_from("<I", header, position + 4)[0],
        )
        body = position + 8
        if chunk == b"fmt " and body + 16 <= len(header):
            fmt, channels, rate = struct.unpack_from("<HHI", header, body)
            bits = struct.unpack_from("<H", header, body + 14)[0]
            if fmt not in (1, 0xFFFE) or bits != 16:
                return None
        elif chunk == b"data":
            return (body, channels, rate) if channels and rate else None
        # ffmpeg writes a placeholder size while recording; chunks before "data" are small.
        position = body + size + (size & 1)
    return None


class LiveTranscript:
    """Follows a growing 16-bit WAV file and transcribes it in pause-aligned chunks."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        *,
        chunk_seconds: float = CHUNK_SECONDS,
        max_chunk_seconds: float = MAX_CHUNK_SECONDS,
        poll_seconds: float = POLL_SECONDS,
        fill_holes: SegmentTranscriber | None = None,
        retry_tail: bool = False,
        speech: Callable[[Any, int], list[tuple[float, float]]] | None = None,
        by_channel: bool = False,
        adaptive_channels: bool = False,
        preview: SegmentTranscriber | None = None,
        read_seconds: float | None = None,
        parts: list[float] | None = None,
        tries: Tries | None = None,
        meeting: bool = False,
    ) -> None:
        self.path = path
        self.tries = tries  # other ways to hear a chunk with speech that came back without words
        # A file that is all there already (files.py) is read this much at a time: six hours
        # at once would be 1.4 GB.
        self._read_seconds = read_seconds
        # Where the recording was paused (pauses.py), in seconds: a chunk ends there, so no
        # line runs from before a pause to after it.
        self._parts = list(parts or [])
        # A stereo recording (a meeting) has each side transcribed by itself (see OWN_RATIO);
        # otherwise the channels are mixed and each line labelled by the side heard louder.
        self.by_channel = by_channel
        self.adaptive_channels = adaptive_channels
        self.adaptive_chunks = 0
        self.adaptive_echo = False
        self._transcribe = transcribe
        self._preview_transcribe = preview
        # Transcribes the stretches of speech the chunks were left without words in (None: they
        # stay as they are).
        self._fill = fill_holes
        self._retry_tail = meeting or retry_tail
        self._cancelled = threading.Event()
        self._speech = speech or find_speech  # where in some audio the voice detector hears speech
        self.chunk_seconds = chunk_seconds
        self.max_chunk_seconds = max(max_chunk_seconds, chunk_seconds)
        self._meeting = meeting
        self._deferred_seconds = 0.0
        self.poll_seconds = poll_seconds
        self._segments: list[Segment] = []
        self._preview: list[Segment] = []
        self._lock = threading.Lock()
        # Also protects callers of step() outside the worker: previews and final inference
        # must never enter the shared recognizer concurrently.
        self._working = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._read_bytes = 0  # PCM bytes read from the file so far
        self._format: tuple[int, int, int] | None = None
        self._pending: Any = None  # samples read but not yet transcribed, shape (frames, channels)
        self._pending_start = 0.0  # recording time of the first pending sample
        self.error: str | None = None
        self.seams: list[int] = []  # the segments a chunk after the first begins with
        self.chunks = 0
        self._unchecked = ""  # why quiet sound couldn't be checked for speech, when it couldn't
        self.silent_chunks = 0  # not transcribed, and not counted in ``chunks``
        self.holes = 0  # stretches of speech without words transcribed again
        self._preview_attempted = float("-inf")
        self._preview_audio_end = 0.0
        self._preview_cost = 0.0
        self._preview_runs = 0
        self._preview_failures = 0
        self._preview_visible_until = float("-inf")
        self._remote_seen = False  # its silence counts: it has been heard, or a call is on
        self._remote_heard = False
        self._remote_zero_from: float | None = None
        self._remote_gaps: list[list[float]] = []
        self._remote_gap_open = False
        self._remote_silent = False

    # ---- reading ------------------------------------------------------------------------

    @property
    def channels(self) -> int:
        return self._format[1] if self._format else 1

    @property
    def rate(self) -> int:
        return self._format[2] if self._format else 16000

    def _read_new(self) -> None:
        import numpy as np

        try:
            with self.path.open("rb") as handle:
                if self._format is None:
                    self._format = wav_data_offset(handle.read(4096))
                    if self._format is None:
                        return
                offset, channels, _rate = self._format
                frame_bytes = 2 * channels
                handle.seek(offset + self._read_bytes)
                most = self._read_seconds
                data = handle.read(int(most * _rate) * frame_bytes if most else -1)
        except FileNotFoundError:
            return
        usable = len(data) - len(data) % frame_bytes
        if not usable:
            return
        self._read_bytes += usable
        frames = np.frombuffer(data[:usable], dtype="<i2").reshape(-1, channels)
        samples = frames.astype(np.float32) / 32768.0
        self._track_remote(samples, (self._read_bytes - usable) / frame_bytes / self.rate)
        if self._pending is None or not len(self._pending):
            self._pending = samples
        else:
            self._pending = np.concatenate((self._pending, samples))

    def unread(self) -> bool:
        """Whether the file holds sound not read yet."""

        if self._format is None:
            return self._read_bytes == 0
        left = self.path.stat().st_size - self._format[0] - self._read_bytes
        return left >= 2 * self._format[1]

    def _track_remote(self, samples: Any, start: float) -> None:
        """Track observed digital silence. This cannot distinguish a mute from a lost tap."""
        import numpy as np

        if samples.shape[1] != 2 or not len(samples):
            return
        zero = samples[:, 1] == 0
        edges = [0, *(np.flatnonzero(zero[1:] != zero[:-1]) + 1), len(samples)]
        with self._lock:
            for left, right in zip(edges, edges[1:], strict=False):
                if zero[left]:
                    if self._remote_zero_from is None:
                        self._remote_zero_from = start + left / self.rate
                    end = start + right / self.rate
                    cutoff = self._remote_zero_from + REMOTE_ZERO_SECONDS
                    if self._remote_seen and end >= cutoff:
                        if self._remote_gap_open:
                            self._remote_gaps[-1][1] = end
                        else:
                            self._remote_gaps.append([cutoff, end])
                            self._remote_gap_open = True
                else:
                    self._remote_zero_from = None
                    self._remote_gap_open = False
                    remote = samples[left:right, 1]
                    if float((remote**2).mean()) ** 0.5 >= SILENCE_RMS:
                        self._remote_seen = self._remote_heard = True
            mic = samples[-self.rate :, 0]
            # Once said, it stands until the call is heard again: not for each pause in the talk.
            self._remote_silent = self._remote_gap_open and (
                self._remote_silent or float(((mic - mic.mean()) ** 2).mean()) ** 0.5 >= SILENCE_RMS
            )

    def call_began(self, at: float) -> None:
        """A call is on, from ``at`` seconds into the recording: its side counts as silent from
        there though nothing was heard on it yet (the call app's own volume at 0). Without a call,
        a meeting in a room, silence there says nothing and the microphone stays the user's."""

        with self._lock:
            if not self._remote_seen:
                self._remote_seen = True
                if self._remote_zero_from is not None:
                    self._remote_zero_from = max(self._remote_zero_from, at)

    def remote_silent(self) -> bool:
        """Whether the mic is active while the remote track, active before, is zero. In a call never
        heard at all only once people talk: before the others join, it is silent for good reason."""
        with self._lock:
            return self._remote_silent and (
                self._remote_heard
                or sum(len(s.text.split()) for s in self._segments if s.speaker == "mic")
                >= UNHEARD_CALL_WORDS
            )

    def remote_silent_seconds(self) -> float:
        """How long the call's side has been silent now, once it had been heard; else 0."""

        with self._lock:
            if not self._remote_gap_open:
                return 0.0
            begin, end = self._remote_gaps[-1]
            return end - begin + REMOTE_ZERO_SECONDS

    def _source_label(self, speaker: str | None, start: float) -> str | None:
        if speaker == "you":
            with self._lock:
                if any(begin <= start < end for begin, end in self._remote_gaps):
                    return "mic"
        return speaker

    # ---- chunking -----------------------------------------------------------------------

    def _cut_point(self, mono: Any) -> int:
        """The sample index to end this chunk at: the quietest moment near its end."""

        import numpy as np

        rate = self.rate
        step = max(1, int(QUIET_STEP_SECONDS * rate))
        window_start = max(0, len(mono) - int(CUT_WINDOW_SECONDS * rate))
        tail = mono[window_start:]
        blocks = len(tail) // step
        if blocks < 2:
            return len(mono)
        energy = (tail[: blocks * step].reshape(blocks, step) ** 2).mean(axis=1)
        quietest = int(np.argmin(energy))
        return window_start + quietest * step + step // 2

    @property
    def _deadline(self) -> float:
        return min(self.max_chunk_seconds, self.chunk_seconds + MEETING_GRACE_SECONDS)

    @property
    def _next_cut(self) -> float:
        if not self._meeting:
            return self.chunk_seconds
        return min(self._deadline, self.chunk_seconds + self._deferred_seconds)

    def _meeting_cut(self, pending: Any, final: bool) -> int | None:
        """Prefer a sustained break on both tracks. Keep every sample, even in noise.

        Search the same audio at one-second checkpoints regardless of polling cadence.
        Rechecking only after more audio arrives also bounds work on a stalled recording.
        """
        import numpy as np

        from .chunks import STEP_SECONDS

        step = max(1, round(STEP_SECONDS * self.rate))
        width = round(0.45 / STEP_SECONDS)
        first = max(0, round((self.chunk_seconds - CUT_WINDOW_SECONDS) / STEP_SECONDS))
        while len(pending) >= max(1, round(self._next_cut * self.rate)):
            size = max(1, round(self._next_cut * self.rate))
            count = size // step
            if count < first + width:
                return size
            # A stereo average can cancel out speech. Measure each side independently,
            # removing DC and estimating its own background and typical speaking level.
            frames = pending[: count * step].reshape(count, step, -1)
            levels = frames.std(axis=1, dtype=np.float64)
            floor, loud = np.percentile(levels, (2, 90), axis=0)
            active = loud > np.maximum(SILENCE_RMS, 1.35 * floor)
            if active.any():
                power = (levels[first:, active] - floor[active]) / (loud - floor)[active]
                level = np.maximum(0, power.max(axis=1))
            else:
                level = levels[first:].max(axis=1) / SILENCE_RMS
            # A single quiet consonant or a momentary dropout isn't a pause. On a
            # tie favour the later breath to avoid needlessly shortening each chunk.
            cost = np.convolve(level**2, np.ones(width) / width, mode="valid")
            best = len(cost) - 1 - int(np.argmin(cost[::-1]))
            if cost[best] <= 0.08**2 or self._next_cut >= self._deadline:
                return (first + best + width // 2) * step
            self._deferred_seconds += 1.0
        return len(pending) if final else None

    def _take_chunk(self, final: bool) -> tuple[Any, float] | None:
        pending = self._pending
        if pending is None or not len(pending):
            return None
        for part in self._parts:
            left = round((part - self._pending_start) * self.rate)
            if 0 < left <= len(pending):  # no more is coming before the pause: all of it, now
                pending, final = pending[:left], True
                break
        seconds = len(pending) / self.rate
        if not final and seconds < self.chunk_seconds:
            return None
        if self._meeting:
            cut = self._meeting_cut(pending, final)
            if cut is None:
                return None
            self._deferred_seconds = 0.0
        elif self._preview_transcribe is not None and seconds >= self.chunk_seconds:
            # The panel's work can shift a poll by a few hundred milliseconds.
            # Fix the pause search to audio time, including a stop mid-preview.
            window = pending[: max(1, round(self.chunk_seconds * self.rate))]
            cut = self._cut_point(window.mean(axis=1))
        elif final:
            cut = len(pending)
        else:
            window = pending[: int(self.max_chunk_seconds * self.rate)]
            cut = self._cut_point(window.mean(axis=1))
        chunk = pending[:cut]
        start = self._pending_start
        self._pending = self._pending[cut:]
        self._pending_start = start + cut / self.rate
        return chunk, start

    def _speaker(self, chunk: Any, start: float, end: float) -> str | None:
        """Name a side only when its signal dominates consistently while words were said.

        A single microphone bump must not outweigh a remote sentence. Quiet or balanced
        windows carry no identity, and a line spanning two turns stays unattributed when
        the recognizer supplies no word times to split it.
        """
        if chunk.shape[1] < 2:
            return None
        first = max(0, int(start * self.rate))
        last = max(first + 1, int(end * self.rate))
        part = chunk[first:last]
        if not len(part):
            return None
        import numpy as np

        step = max(1, int(QUIET_STEP_SECONDS * self.rate))
        durations = [0, 0, 0]  # microphone, remote, ambiguous active audio
        for begin in range(0, len(part), step):
            window = np.asarray(part[begin : begin + step], dtype=np.float64)
            if not np.isfinite(window).all():
                return None
            # A device's DC offset is not speech and cannot establish its speaker.
            levels = ((window - window.mean(axis=0)) ** 2).mean(axis=0) ** 0.5
            mic, speakers = levels[:2]
            if max(mic, speakers) < SILENCE_RMS:
                continue
            side = (
                0
                if mic > speakers * SPEAKER_RATIO
                else (1 if speakers > mic * SPEAKER_RATIO else 2)
            )
            durations[side] += len(window)
        total = sum(durations)
        if not total:
            return None
        if durations[0] >= 0.8 * total:
            return "you"
        if durations[1] >= 0.8 * total:
            return "them"
        return None

    def _silent(self, chunk: Any) -> bool:
        """Whether no channel rises above silence in any short window of the chunk.

        Not the whole chunk's level of the channels mixed: a quiet "yes" of half a second on
        one side of a 10 s chunk averages out below the threshold, and would never be heard.
        """

        if not len(chunk):
            return True
        step = max(1, int(SILENCE_WINDOW_SECONDS * self.rate))
        loudest = 0.0
        for begin in range(0, len(chunk), step):
            window = chunk[begin : begin + step]
            loudest = max(loudest, float((window**2).mean(axis=0).max()))
        return loudest**0.5 < SILENCE_RMS

    def _heard(self, mono: Any, *, again: bool = True) -> list[tuple[Any, ...]]:
        """What the transcriber hears in ``mono``, with the stretches it left without words
        transcribed again (when it can). ``again``: another way is tried when it hears nothing."""

        results = list(self._transcribe(mono))
        if again and self.tries is not None and not any(str(r[2]).strip() for r in results):
            found = self.tries.again(self._transcribe, mono)
            results = found[1] if found else results
        if self._fill is None and self._retry_tail and results and again:
            try:
                return results + self._missing_tail(mono, results)
            except Exception as exc:  # inference errors can contain private text
                LOG.warning(
                    "Could not recover the end of a speech segment (%s)", type(exc).__name__
                )
        if self._fill is not None:
            try:
                added = self._fill_holes(mono, results)
            except Exception:  # noqa: BLE001 - what was heard is kept; the holes stay holes
                LOG.warning("Couldn't transcribe the stretches without words again", exc_info=True)
                return results
            # Words found inside a line go between its words, not after the whole line; and a
            # line is placed by when its first word starts, which can be well after the line.
            cuts = [float(result[0]) for result in added]
            pieces = [piece for result in results for piece in _split_at(result, cuts)]
            results = sorted(pieces + added, key=_first_word)
        return results

    def _missing_tail(self, mono: Any, results: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        """Whisper sometimes stops several seconds before the audio ends. Ask it once
        about just the remaining speech, on this channel and within the same chunk."""

        from .text import is_hallucination

        last = max(results, key=lambda r: float(r[1]))
        end = float(last[1])
        first = round(end * self.rate)
        if (
            first <= 0
            or len(mono) - first < TAIL_SECONDS * self.rate
            or self._cancelled.is_set()
            or any(_timed_words(r)[1] for r in results)
        ):
            return []
        try:
            speech = self._speech(mono[first:], self.rate)
        except Exception as exc:
            LOG.warning("Could not check for trailing speech (%s)", type(exc).__name__)
            return []
        if sum(b - a for a, b in speech) < TAIL_SPEECH_SECONDS or self._cancelled.is_set():
            return []
        # A little context keeps the first syllable. Never extend a recovered line over
        # an earlier one, even if the recognizer timestamps the padding as speech.
        left = max(0, first + round((speech[0][0] - HOLE_PAD_SECONDS) * self.rate))
        right = min(len(mono), first + round((speech[-1][1] + HOLE_PAD_SECONDS) * self.rate))
        offset = left / self.rate
        added = []
        previous = _bare(str(last[2]).strip())
        for start, stop, text, *_ in self._transcribe(mono[left:right]):
            start, stop = offset + start, min(right / self.rate, offset + stop)
            phrase = str(text).strip()
            # Never erase a repeated phrase after a pause. Only discard a complete echo
            # of the last line if it begins inside the padding.
            if start < end and previous == _bare(phrase):
                continue
            start = max(start, end)
            if stop <= start or all(_SOUNDS.fullmatch(_bare(w)) for w in phrase.split()):
                continue
            added.append((start, stop, phrase))
            previous, end = _bare(phrase), stop
        if self._cancelled.is_set() or sum(len(row[2].split()) for row in added) < 2:
            return []
        if all(is_hallucination(row[2], retry=True) for row in added):
            return []
        return added

    def _by_channel(
        self, chunk: Any, start: float, *, interruptions: bool = False
    ) -> list[Segment]:
        """Each side of a stereo chunk transcribed by itself, its lines labelled by side."""

        import numpy as np

        sides: list[list[tuple[Any, ...]]] = []
        for side in (0, 1):
            samples = np.ascontiguousarray(chunk[:, side])
            # Not only where the voice detector hears speech: it misses quiet and whispered
            # speech, and the transcriber writes nothing for a fan or a hum anyway.
            sides.append(self._heard(samples) if self._own(chunk, side) else [])
        you, them = drop_echoes(sides[0], sides[1], chunk, self.rate)
        if interruptions:
            you, them = pause_interruptions(you, them, chunk, self.rate)
        found = []
        for speaker, results in (("you", you), ("them", them)):
            for seg_start, seg_end, text, *more in results:
                text = str(text).strip()
                if not text:
                    continue
                words = more[0] if more and more[0] else None
                found.append(
                    Segment(
                        start + seg_start,
                        start + seg_end,
                        text,
                        self._source_label(speaker, start + seg_start),
                        words=tuple(start + w for w in words) if words else None,
                    )
                )
        return sorted(found, key=lambda segment: segment.start)

    def _own(self, chunk: Any, side: int) -> bool:
        """Whether one side of a stereo chunk is heard by itself somewhere: above silence in a
        short window, and not much quieter there than the other side."""

        step = max(1, int(SILENCE_WINDOW_SECONDS * self.rate))
        for begin in range(0, len(chunk), step):
            levels = (chunk[begin : begin + step] ** 2).mean(axis=0) ** 0.5
            if levels[side] >= SILENCE_RMS and levels[side] >= OWN_RATIO * levels[1 - side]:
                return True
        return False

    def _quiet_meeting(self, chunk: Any) -> Any | None:
        """Give quiet voices one chance before discarding a whole meeting chunk.

        Keep the waveform, timing and channel balance of the recording intact.
        Only a positive speech detection permits decoding below the ordinary
        volume threshold. Never run this extra check on every preview poll.
        """
        if not self._meeting or self.rate != 16000 or not len(chunk):
            return None
        import numpy as np

        louder = chunk - chunk.mean(axis=0, dtype=np.float64).astype(chunk.dtype)
        peak = float(np.abs(louder).max())
        if not np.isfinite(peak) or peak * QUIET_MEETING_GAIN < SILENCE_RMS:
            return None
        louder *= min(QUIET_MEETING_GAIN, 0.5 / peak)

        def spoken(audio: Any) -> bool:
            try:
                return bool(self._speech(np.ascontiguousarray(audio), self.rate))
            except Exception:
                # The transcript is then incomplete, and the daemon retries the recording.
                raise RuntimeError("Could not check quiet meeting audio for speech") from None

        if self.by_channel and louder.shape[1] == 2:
            # Determine ownership before muting either side. A rejected track
            # must not turn its echo on the other track into a new speaker.
            keep = [self._own(louder, i) and spoken(louder[:, i]) for i in (0, 1)]
            if not any(keep):
                return None
            for i, confirmed in enumerate(keep):
                if not confirmed:
                    louder[:, i] = 0
        elif not spoken(louder.mean(axis=1)):
            return None
        return louder

    def _adaptive_channels(self, chunk: Any) -> bool:
        """Spend a second pass only on independent speech overlapping in a stereo meeting."""

        if (
            not self.adaptive_channels
            or not self._meeting
            or self.adaptive_echo
            or chunk.shape[1] != 2
        ):
            return False
        import numpy as np

        step = max(1, int(0.02 * self.rate))
        frames = len(chunk) // step
        if not frames or not np.isfinite(chunk).all():
            return False
        blocks = chunk[: frames * step].reshape(frames, step, 2)
        levels = np.sqrt((blocks**2).mean(axis=1))
        low, high = levels.min(axis=1), levels.max(axis=1)
        overlapping = (low >= 0.012) & (low >= 0.25 * high)
        if int(overlapping.sum()) * step / self.rate < 0.16:
            return False
        # Every half second is inspected using at most one second of audio. Once the
        # recording proves it carries playback echo, later chunks keep the mixed path.
        # The veto is intentionally stricter than removing recognized duplicate words.
        for begin in range(0, len(chunk), max(1, self.rate // 2)):
            if acoustic_echo(
                chunk, self.rate, begin / self.rate, (begin + self.rate) / self.rate, threshold=0.85
            ):
                self.adaptive_echo = True
                return False
        try:
            return all(
                bool(self._speech(np.ascontiguousarray(chunk[:, side]), self.rate))
                for side in (0, 1)
            )
        except Exception:
            LOG.warning("Could not check meeting overlap; keeping mixed audio", exc_info=True)
            return False

    def _transcribe_chunk(self, chunk: Any, start: float) -> None:
        if self._silent(chunk):
            try:
                chunk = self._quiet_meeting(chunk)
            except RuntimeError as exc:
                # The live transcript goes on without it; the whole file is transcribed at the
                # end, as somebody may have spoken there (finish).
                if not self._unchecked:
                    LOG.warning("%s; it is transcribed again at the end", exc)
                self._unchecked, chunk = str(exc), None
            else:
                self.silent_chunks += chunk is None
            if chunk is None:
                with self._lock:
                    self._preview = []
                return
        adaptive = not self.by_channel and self._adaptive_channels(chunk)
        if (self.by_channel or adaptive) and chunk.shape[1] == 2:
            found = self._by_channel(chunk, start, interruptions=adaptive)
            self.adaptive_chunks += int(adaptive)
        else:
            # Not across a pause: the line before it can be minutes older than the file says.
            resumed = any(abs(part - start) < 0.01 for part in self._parts)
            with self._lock:
                before = self._segments[-1] if self._segments and not resumed else None
            found = with_neighbours(self._mixed(chunk, start), before)
        self.chunks += 1
        with self._lock:
            if self._segments and found:
                self.seams.append(len(self._segments))
            self._segments.extend(found)
            self._preview = []

    def _mixed(self, chunk: Any, start: float, *, again: bool = True) -> list[Segment]:
        """The chunk's channels mixed and transcribed, each line labelled by the side heard
        louder while it was said (split where that changes)."""

        results = self._heard(chunk.mean(axis=1), again=again)
        found = []
        for seg_start, seg_end, text, *more in results:
            text = text.strip()
            if not text:
                continue
            words = more[0] if more and more[0] else None
            segment = {"start": seg_start, "end": seg_end, "text": text, "words": words}
            labels = []
            if words and len(words) == len(text.split()):
                ends = [
                    min(a + WORD_SECONDS, b)
                    for a, b in zip(words, [*words[1:], seg_end], strict=True)
                ]
                labels = [self._speaker(chunk, a, b) for a, b in zip(words, ends, strict=True)]
            # Source evidence comes from the capture tracks. A clear short reply must not
            # inherit the neighbouring speaker through smoothing.
            pieces = split_segment(segment, labels, smooth=False) if labels else [(segment, None)]
            for piece, speaker in pieces:
                if not labels:
                    speaker = self._speaker(chunk, piece["start"], piece["end"])
                found.append(
                    Segment(
                        start + piece["start"],
                        start + piece["end"],
                        piece["text"],
                        self._source_label(speaker, start + piece["start"]),
                        words=tuple(start + w for w in piece["words"]) if piece["words"] else None,
                    )
                )
        return found

    def _fill_holes(self, mono: Any, results: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        """Segments for the stretches of ``mono`` where the voice detector hears speech and
        ``results`` have no words, each transcribed again by itself."""

        # Where the transcriber's words start, by what they say: the times of one word can
        # differ by a few tenths of a second between two transcriptions.
        said: list[tuple[float, str]] = []
        for _start, _end, text, *more in results:
            words = more[0] if more and more[0] else None
            if words and len(words) == len(str(text).split()):
                said += [
                    (float(w), _bare(t)) for w, t in zip(words, str(text).split(), strict=True)
                ]
        # The voice detector only listens where there are no words: most of a chunk has them.
        heard = heard_spans(results)
        speech = []
        for gap_start, gap_end in speech_holes([(0.0, len(mono) / self.rate)], heard):
            first, last = int(gap_start * self.rate), int(gap_end * self.rate)
            speech += [
                (gap_start + start, gap_start + end)
                for start, end in self._speech(mono[first:last], self.rate)
            ]
        added: list[tuple[Any, ...]] = []
        for begin, end in speech_holes(speech, heard):
            self.holes += 1
            found = self._hole_words(mono, begin, end, said)
            for _start, _end, text, *more in found:  # nor twice across two stretches
                if more:
                    said += [(w, _bare(t)) for w, t in zip(more[0], text.split(), strict=True)]
            added += found
        return added

    def _hole_words(
        self, mono: Any, begin: float, end: float, said: list[tuple[float, str]]
    ) -> list[tuple[Any, ...]]:
        """The words heard from ``begin`` to ``end`` of ``mono``, transcribed again with a
        little of the audio either side, so the words at its edges are whole.

        Only words that start inside the stretch are kept, and not the words it begins or ends
        with when they are the words ``said`` just before or after it, in the same order and at
        about the same time: those are the padding heard again, a little earlier or later. (Not
        every word said nearby: "go, go" with only the second "go" heard keeps the first.) A
        segment without word times is kept when its middle is inside the stretch. Sounds alone
        (a laugh) are not.
        """

        assert self._fill is not None
        first = max(0, int((begin - HOLE_PAD_SECONDS) * self.rate))
        last = min(len(mono), int((end + HOLE_PAD_SECONDS) * self.rate))
        offset = first / self.rate
        replies = list(self._fill(mono[first:last]))
        timed: list[tuple[float, str]] = []  # (start, bare word) of each word heard again
        for result in replies:
            words, times = _timed_words(result)
            if times:
                timed += [(offset + float(t), _bare(w)) for t, w in zip(times, words, strict=True)]
        context = sorted(said)
        before = [word for word in context if word[0] < begin]
        after = [word for word in context if word[0] >= end]
        echoes = _overlap(timed, before)
        again = len(timed) - _overlap(timed[::-1], after[::-1])
        found: list[tuple[Any, ...]] = []
        index = 0  # of the next timed word in ``timed``
        for seg_start, seg_end, text, *more in replies:
            texts = str(text).split()
            words = more[0] if more and more[0] else None
            if not words or len(words) != len(texts):
                middle = offset + (seg_start + seg_end) / 2
                if begin <= middle < end and not all(_SOUNDS.fullmatch(_bare(t)) for t in texts):
                    found.append(
                        (
                            max(begin, offset + seg_start),
                            min(end, offset + seg_end),
                            str(text).strip(),
                        )
                    )
                continue
            kept = [
                (offset + word, texts[k])
                for k, word in enumerate(words)
                if begin <= offset + word < end and echoes <= index + k < again
            ]
            index += len(words)
            if kept and not all(_SOUNDS.fullmatch(_bare(word)) for _start, word in kept):
                found.append(
                    (
                        kept[0][0],
                        min(offset + seg_end, end),
                        " ".join(word for _start, word in kept),
                        [start for start, _word in kept],
                    )
                )
        return found

    def _update_preview(self) -> None:
        """Replace the display-only hypothesis, without consuming any pending samples.

        This runs on the final transcription's worker, never in another inference thread.
        A slow pass gets a longer cooldown and is skipped when a final chunk is nearly due.
        No hole filling, voice clustering or persisted result uses this provisional text.
        """

        transcribe = self._preview_transcribe
        pending = self._pending
        if transcribe is None or self._stop.is_set() or pending is None or not len(pending):
            return
        seconds = len(pending) / self.rate
        end = self._pending_start + seconds
        now = time.monotonic()
        with self._lock:
            if now >= self._preview_visible_until:
                self._preview = []
                return
        interval = max(PREVIEW_INTERVAL_SECONDS, self._preview_cost * PREVIEW_DUTY_FACTOR)
        if (
            seconds < PREVIEW_MIN_SECONDS
            or end - self._preview_audio_end < PREVIEW_MIN_SECONDS
            or now - self._preview_attempted < interval
            or seconds + max(0.2, self._preview_cost * 1.5) >= self._next_cut
        ):
            return
        window = self._deadline if self._meeting else PREVIEW_WINDOW_SECONDS
        count = min(len(pending), int(window * self.rate))
        chunk = pending[-count:]
        if self._silent(chunk):
            return
        start = end - count / self.rate
        # Capture first: neither failures nor empty hypotheses should trigger an immediate
        # retry of the same audio. Stopping does not start another request.
        self._preview_attempted = now
        self._preview_audio_end = end
        if self._stop.is_set():
            return
        try:
            results = list(transcribe(chunk.mean(axis=1)))
            found = []
            for begin, finish, text, *_more in results:
                text = str(text).strip()
                if text:
                    begin = max(0.0, min(float(begin), count / self.rate))
                    finish = max(begin, min(float(finish), count / self.rate))
                    found.append(
                        Segment(
                            start + begin,
                            start + finish,
                            text,
                            self._source_label(self._speaker(chunk, begin, finish), start + begin),
                        )
                    )
            with self._lock:
                self._preview_runs += 1
                if not self._stop.is_set() and time.monotonic() < self._preview_visible_until:
                    self._preview = found
        except Exception:  # noqa: BLE001 - preview failure must not stop final transcription
            # Exceptions may include model output. No draft text, even on failure, is logged.
            LOG.warning("Meeting caption preview failed; final transcription continues")
            with self._lock:
                self._preview_failures += 1
                self._preview = []
        finally:
            with self._lock:
                self._preview_cost = max(0.0, time.monotonic() - now)

    def step(self, *, final: bool = False) -> None:
        """Read new audio, prioritizing final chunks over an optional display-only preview."""

        with self._working:
            self._read_new()
            processed = False
            while (taken := self._take_chunk(final)) is not None:
                self._transcribe_chunk(*taken)
                processed = True
            if final:
                with self._lock:
                    self._preview = []
            elif self._meeting or not processed:
                # A final chunk can end before the last draft. That draft was
                # cleared, so let the remaining speech qualify again, subject
                # to the same visibility, minimum duration and CPU limits.
                if processed:
                    self._preview_audio_end = min(self._preview_audio_end, self._pending_start)
                self._update_preview()

    def end_part(self, at: float) -> None:
        """The recording was paused ``at`` seconds in: what was said by then is transcribed on
        the next poll, rather than once there is enough audio for a chunk."""

        self._parts = [*self._parts, at]

    # ---- thread -------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="talkies-live", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            try:
                self.step()
            except Exception as exc:  # keep recording; the full file is transcribed at the end
                LOG.exception("Live transcription failed; it stops until the recording ends")
                self.error = str(exc)
                with self._lock:
                    self._preview = []
                return

    def finish(self) -> list[Segment]:
        """Stop following the file (after the recorder has closed it) and transcribe the rest."""

        self._stop.set()
        with self._lock:
            self._preview = []
        if self._thread is not None:
            self._thread.join()
        if self.error is None:
            try:
                self.step(final=True)
            except Exception as exc:  # the daemon transcribes the whole file instead
                LOG.exception("Live transcription of the last chunk failed")
                self.error = str(exc)
        if self.error is None and self._unchecked:
            self.error = self._unchecked
        return self.segments()

    def cancel(self, *, wait: float = 60) -> None:
        """No more is transcribed. ``wait``: how many seconds at most for what is under way,
        which can't be broken off, and may itself be waiting for the model to load."""

        self._cancelled.set()
        self._stop.set()
        if self.tries is not None:
            self.tries.give_up()
        with self._lock:
            self._preview = []
        if self._thread is not None:
            self._thread.join(timeout=wait)

    # ---- reading results ----------------------------------------------------------------

    def segments(self, since_seconds: float | None = None) -> list[Segment]:
        with self._lock:
            segments = list(self._segments)
        if since_seconds is None or not segments:
            return segments
        horizon = max(segment.end for segment in segments) - since_seconds
        return [segment for segment in segments if segment.end >= horizon]

    def preview_segments(self) -> list[Segment]:
        """The replaceable caption hypothesis, excluded from all final transcript accessors."""

        with self._lock:
            return list(self._preview)

    def display_segments(self) -> tuple[list[Segment], list[Segment]]:
        """An atomic (final, provisional) snapshot, renewing the panel's preview lease.

        Only the visible panel should call this: history, assistants and other readers use
        segments(). If the panel stops polling, previews stop after five seconds.
        """

        with self._lock:
            self._preview_visible_until = time.monotonic() + PREVIEW_DISPLAY_LEASE_SECONDS
            return list(self._segments), list(self._preview)

    def preview_status(self) -> dict[str, bool | int | float]:
        """Content-free diagnostic counters and seconds, never a transcript or audio."""

        with self._lock:
            return {
                "enabled": self._preview_transcribe is not None,
                "display_active": time.monotonic() < self._preview_visible_until,
                "runs": self._preview_runs,
                "failures": self._preview_failures,
                "audio_end_seconds": round(self._preview_audio_end, 2),
                "decode_ms": round(self._preview_cost * 1000, 1),
                "interval_seconds": round(
                    max(PREVIEW_INTERVAL_SECONDS, self._preview_cost * PREVIEW_DUTY_FACTOR), 2
                ),
            }

    def pending_seconds(self) -> float:
        pending = self._pending
        return len(pending) / self.rate if pending is not None else 0.0

    @property
    def text(self) -> str:
        return " ".join(segment.text for segment in self.segments()).strip()

    @property
    def healthy(self) -> bool:
        return self.error is None


# ---- words as you speak ---------------------------------------------------------------------
#
# While a dictation records, the pill can show the words recognised so far (Settings, "Shows
# words as you speak"; [behavior] live_words). Every WORDS_INTERVAL_SECONDS the audio so far,
# or its last WORDS_WINDOW_SECONDS, goes through the same loaded model on a thread of its own.
# The paste must not wait for this: one partial runs at a time (the next is skipped while one
# is busy), none starts once the key is let go, and the final transcription waits only for the
# one already under way. The words go to the pill and nowhere else: never logged or saved.

WORDS_INTERVAL_SECONDS = 1.2
# The pill shows about 8 words (3 s of speech); 8 s gives them context. A partial costs about
# the same at 5, 8 or 20 s (150-180 ms on MLX, mostly fixed), but 8 s took 40 ms off the worst
# case, a key let go just as a partial begins (a 10 s dictation on Apple silicon).
WORDS_WINDOW_SECONDS = 8.0
WORDS_MIN_SECONDS = 0.6  # less audio than this has no words worth showing yet
WORDS_JOIN_SECONDS = 10.0  # how long stopping waits for a partial already under way


def read_tail(path: Path, seconds: float) -> tuple[Any, float] | None:
    """(the last ``seconds`` of a growing 16-bit WAV as mono float32, seconds written so far),
    or None while it has no complete header."""

    import numpy as np

    try:
        with path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
            if found is None:
                return None
            offset, channels, rate = found
            frame = 2 * channels
            size = handle.seek(0, 2) - offset
            size -= size % frame
            if size <= 0:
                return np.zeros(0, dtype=np.float32), 0.0
            want = min(size, int(seconds * rate) * frame)
            handle.seek(offset + size - want)
            data = handle.read(want)
    except OSError:
        return None
    data = data[: len(data) - len(data) % frame]
    samples = np.frombuffer(data, dtype="<i2").reshape(-1, channels).astype(np.float32) / 32768.0
    return samples.mean(axis=1), size / frame / rate


class LiveWords:
    """Shows the words of a dictation so far, every ``interval`` seconds, until stopped."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        show: Callable[[str], None],
        *,
        interval: float = WORDS_INTERVAL_SECONDS,
        window: float = WORDS_WINDOW_SECONDS,
        ready: Callable[[], bool] = lambda: True,
    ) -> None:
        self.path = path
        self._transcribe = transcribe
        self._show = show
        self.interval = interval
        self.window = window
        self._ready = ready
        self._stop = threading.Event()
        self._busy = threading.Lock()  # held while a partial transcribes
        self._showing = threading.Lock()  # a partial is shown, or stopping is, never both
        self._thread: threading.Thread | None = None
        self._heard = 0.0  # seconds of audio the last partial covered
        self._shown = ""
        self.runs = 0  # partials transcribed
        self.skipped = 0  # partials skipped because the last was still busy
        self.failed = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="talkies-words", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.tick()
            if self.failed:
                return

    def tick(self) -> bool:
        """Transcribe the audio so far and show its words; False when skipped or stopped."""

        if self._stop.is_set() or not self._ready():
            return False
        if not self._busy.acquire(blocking=False):
            self.skipped += 1
            return False
        try:
            if self._stop.is_set():
                return False
            tail = read_tail(self.path, self.window)
            if tail is None:
                return False
            samples, written = tail
            if written < WORDS_MIN_SECONDS or written <= self._heard:
                return False  # nothing new since the last partial
            self._heard = written
            if not len(samples) or float((samples**2).mean()) ** 0.5 < SILENCE_RMS:
                return False
            # The key may have been let go while the audio was read: then the final
            # transcription must not wait for a partial. Decided under the lock stop() takes, so
            # a stop either comes first and no partial starts, or after it has started.
            with self._showing:
                if self._stop.is_set():
                    return False
            text = " ".join(
                str(segment[2]).strip() for segment in self._transcribe(samples)
            ).strip()
            self.runs += 1
        except Exception:  # noqa: BLE001 - the words are a nicety: the paste goes on without
            # Not the text: what was said is never logged.
            LOG.warning("Words as you speak stopped for this dictation")
            self.failed = True
            return False
        finally:
            self._busy.release()
        with self._showing:
            if self._stop.is_set() or not text or text == self._shown:
                return False
            self._shown = text
            self._show(text)
        return True

    def stop(self) -> None:
        """Start no partial and show none from now on (returns at once)."""

        with self._showing:
            self._stop.set()

    def join(self, timeout: float = WORDS_JOIN_SECONDS) -> None:
        """Stop, and wait for a partial under way, so the final transcription has the model."""

        self.stop()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        # A tick called on another thread (tests) is waited for too.
        if self._busy.acquire(timeout=timeout):
            self._busy.release()
