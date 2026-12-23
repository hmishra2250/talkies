"""Cue words: speaking through a short list ("Goal, What I see, Leave alone, Done when").

A mode (modes.py) can have three to six of them, and none has any to begin with. While a hands-free
dictation runs in such a mode, the pill shows the present cue and, dim, the next one. Tab goes to
the next, Shift and Tab back to the one before (a Mac; ``takes``), as does ``talkies cue`` anywhere;
and "next", said by itself between two pauses, goes on too (``Listener``). What was said is pasted
with each cue as a short heading over its own words, in the list's order. Cues nothing was said
for are left out, and with one or none used it is a dictation like any other.

Which words are a cue's is decided by the moment the key was pressed and nothing else. Where the
speech model says when each word starts (Parakeet), the text is cut between two of its words, so
that every word is in one part, whatever the cut (``by_words``). Where it doesn't (a Whisper), the
recording is cut in the quiet nearest the key and each piece transcribed by itself (``by_sound``);
should that come back with fewer words than the whole had, the whole is pasted without headings.

Each part is cleaned, and rewritten, by itself: no model ever sees two, so none can move a word
from one to the other.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import blocks, chunks, heard, modes, transforms, while_talking
from .platform import IS_MACOS
from .text import apply_backtrack
from .transforms import Rewrite

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .finishing import Capture, Finish, Words
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

# What the key listener calls the two, and how far each goes.
ACTIONS = {"cue_next": 1, "cue_back": -1}
KEY = "⇥"  # as the pill shows it

# Two presses this close together skip a cue: nothing said between them was meant for it.
QUICK = 0.8
# Pressed late: this long after the first word for the next cue began, with a pause of at least
# PAUSE before that word and none (under FLUENT) after it.
LATE = 0.5
SOON = 0.4  # or a moment early, over the last word
BREATH = 0.25  # the shortest quiet a press beside it is taken to
OUT = 0.45  # how far out the model's word times are at a pause
PAUSE = 0.35
FLUENT = 0.2
# Without word times. How far from the key the recording may be cut, and the least quiet to cut in.
REACH = 0.6
QUIET = 0.15
ENOUGH = 0.8  # of the words the whole had, or it is left whole


# ---- while it records --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Move:
    """From one cue to another, ``at`` seconds into the recording's file."""

    at: float
    to: int
    said: tuple[float, float] | None = None  # from when to when "next" was said, if it was


class Cueing:
    """The cues of one dictation, and where in them the speaker is."""

    def __init__(self, names: Sequence[str], clock: Callable[[], float]) -> None:
        self.names = tuple(names)
        self._clock = clock
        self._lock = threading.Lock()
        self._moves: list[Move] = []
        self.present = 0

    @property
    def moves(self) -> list[Move]:
        with self._lock:
            return list(self._moves)

    def move(self, by: int) -> bool:
        """The key: whether there was somewhere to go."""

        with self._lock:
            to = self.present + by
            if not 0 <= to < len(self.names):
                return False
            self._moves.append(Move(round(self._clock(), 3), to))
            self.present = to
            return True

    def say_next(self, start: float, end: float) -> bool:
        """ "Next" was said by itself. With the key pressed at the same time, it is one move. At
        the last cue it is a word like any other."""

        with self._lock:
            last = self._moves[-1] if self._moves else None
            if last is not None and last.said is None and last.at >= start - TOGETHER:
                self._moves[-1] = replace(last, said=(start, end))
                return False
            if self.present + 1 >= len(self.names):
                return False
            self.present += 1
            self._moves.append(Move(round(start, 3), self.present, (start, end)))
            return True


def begin(service: TalkiesService, active: ActiveRecording) -> None:
    """``active``, a dictation, has just started: in a mode with cues it gets them."""

    names = active.chosen.mode.cues if active.chosen is not None else ()
    if not names or active.mode != "dictation" or active.question is not None or active.correct:
        return
    active.cues = Cueing(names, lambda: position(active))


def position(active: ActiveRecording) -> float:
    """Where in the recording's file what is said now goes: a place among the words' own times,
    with the wait for the microphone and every pause left out."""

    if active.clock is not None:
        return active.clock.place()
    return active.pauses.recorded(active.started_at) + active.pauses.joins


def running(active: ActiveRecording | None) -> bool:
    """Whether the cues are up: only without a key held, since a held one is over in seconds."""

    return bool(
        active is not None
        and active.cues is not None
        and active.mode == "dictation"
        and active.hands_free
        and active.pauses.since is None
        and (active.hearing is None or active.hearing.opened)
    )


def takes(service: TalkiesService) -> bool:
    """Whether Tab is Talkies' now. The Mac's event tap asks: no lock, nothing slow."""

    return running(service.active)


def go(
    service: TalkiesService, action: str, publish: Callable[[dict[str, Any]], None]
) -> dict[str, Any]:
    active = service.active
    if not running(active):
        return {"ok": False, "error": "No cues are up"}
    if active.cues.move(ACTIONS[action]):
        _show(service, active, publish)
    return {"ok": True, "cue": active.cues.names[active.cues.present]}


def _show(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    if active.stopping is not None:
        active.stopping.afresh()  # somebody who has just moved on is about to speak
    with service._pill_lock:
        if service.active is active and running(active):
            publish(service._recording_state())


def shown(active: ActiveRecording) -> dict[str, Any]:
    """What a recording's state on the pill has of this. A warning is worth more than a cue."""

    if active.warning or not running(active):
        return {}
    names, present = active.cues.names, active.cues.present
    after = names[present + 1] if present + 1 < len(names) else ""
    return {
        "message": names[present],
        "next": f"{KEY} {after}" if after and IS_MACOS else after,
    }


# ---- "next", said by itself ----------------------------------------------------------------------

EVERY = 0.2  # seconds between two looks
WINDOW = 4.0  # of the recording, each time
BEFORE, AFTER = 0.5, 0.6  # quiet on each side of the word
SHORTEST, LONGEST = 0.12, 0.9  # and how long it may be
DIP = 0.12  # quiet inside a word: the "k" and "t" of "next"
AROUND = 0.2  # given to the model on each side of it
TOGETHER = 1.0  # the key pressed as the word was said


class Listener:
    """Listens for it, on a thread of its own. Certain, or nothing: a short sound with quiet on
    both sides, which the speech model, given that sound alone, writes as "next" and no more."""

    def __init__(
        self,
        service: TalkiesService,
        active: ActiveRecording,
        publish: Callable[[dict[str, Any]], None],
    ) -> None:
        self._service, self._active, self._publish = service, active, publish
        self._judged = 0.0  # the recording up to here has been looked at

    def start(self) -> None:
        threading.Thread(target=self._run, name="talkies-cues", daemon=True).start()

    def look(self) -> bool:
        """One look. Whether to go on."""

        active = self._active
        if self._service.active is not active or active.mode != "dictation":
            return False
        if not running(active):
            return True
        found = heard.tail(active.path, WINDOW)
        if found is None or found[1] != chunks.SAMPLE_RATE:
            return found is None  # the model takes no other rate
        mono, rate, written = found
        burst = alone(heard.levels(mono, rate), heard.FRAME)
        if burst is None:
            return True
        first = written - len(mono) / rate
        start, end = first + burst[0], first + burst[1]
        if start <= self._judged:
            return True
        self._judged = end
        engine = active.transcriber or self._service.transcriber
        if not getattr(engine, "loaded", False):
            return True
        part = mono[max(0, round((burst[0] - AROUND) * rate)) : round((burst[1] + AROUND) * rate)]
        text = " ".join(str(segment[2]) for segment in engine.transcribe_samples(part))
        if _plain(text) == "next" and active.cues.say_next(start, end):
            LOG.info("Next cue, said")
            _show(self._service, active, self._publish)
        return True

    def _run(self) -> None:
        try:
            while self.look():
                time.sleep(EVERY)
        except Exception as exc:  # noqa: BLE001 - the key still goes on
            LOG.warning("Can't listen for the next cue: %s", type(exc).__name__)


def alone(levels: Any, frame: float) -> tuple[float, float] | None:
    """The last sound, from when to when, if it is as short as a word and quiet on both sides."""

    runs = _loud(levels, frame, DIP)
    if not runs:
        return None
    start, end = runs[-1]
    before = runs[-2][1] if len(runs) > 1 else None
    whole = len(levels) * frame
    if not SHORTEST <= end - start <= LONGEST or whole - end < AFTER:
        return None
    # At the start of what was looked at, what came before it isn't known, but for a recording
    # that began there.
    if start - (before if before is not None else 0.0) < BEFORE:
        return None
    return start, end


def _loud(levels: Any, frame: float, dip: float) -> list[tuple[float, float]]:
    """Where there is sound, in seconds; quiet shorter than ``dip`` doesn't part two."""

    import numpy as np

    if not len(levels):
        return []
    loudest = float(np.percentile(levels, 95))
    room = float(np.percentile(levels, 20))
    loud = np.flatnonzero(levels >= max(heard.FAINT, min(0.12 * loudest, 4 * room)))
    runs: list[list[float]] = []
    for index in loud:
        at = float(index) * frame
        if runs and at - runs[-1][1] < dip:
            runs[-1][1] = at + frame
        else:
            runs.append([at, at + frame])
    return [(start, end) for start, end in runs]


def listen(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    if active.cues is not None:
        Listener(service, active, publish).start()


# ---- where to cut ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cut:
    """One or more moves close together: from the ``first`` press to the ``last``."""

    first: float
    last: float
    to: int
    said: tuple[tuple[float, float], ...] = ()


def settled(moves: Sequence[Move]) -> list[Cut]:
    """The moves that part one thing said from another. Two presses at once are one; there and
    back again is none."""

    cuts: list[Cut] = []
    for move in moves:
        said = (move.said,) if move.said else ()
        if cuts and move.at - cuts[-1].last < QUICK:
            before = cuts[-1]
            cuts[-1] = replace(before, last=move.at, to=move.to, said=before.said + said)
        else:
            cuts.append(Cut(move.at, move.at, move.to, said))
    out: list[Cut] = []
    present = 0
    for cut in cuts:
        if cut.to != present or cut.said:
            out.append(cut)
            present = cut.to
    return out


@dataclass(frozen=True, slots=True)
class Part:
    """What was said for one cue."""

    cue: int
    name: str
    raw: str
    text: str = ""
    latest: bool = False  # the end of it was said last: a closing "press enter" is there
    heading: str = ""  # as it stands in the text
    start: float | None = None  # in the recording, where it was said in one go
    end: float | None = None


def _plain(word: str) -> str:
    return re.sub(r"[\W_]+", "", word).casefold()


def _lasts(word: str) -> float:
    """About how long a word takes to say: only when each starts is known."""

    return min(0.9, 0.12 + 0.065 * len(_plain(word)))


def _ends(word: str) -> bool:
    return word.rstrip("\"'”’)").endswith((".", "?", "!", "…"))


def pause_at(pauses: Sequence[tuple[float, float]], at: float) -> tuple[float, float] | None:
    """The quiet a press belongs to: the one it was made in; else the nearest that ended up to
    LATE before it (the next thing was begun, then the key pressed), or begins up to SOON after
    it (pressed over the last word)."""

    near = None
    for start, end in pauses:
        if start <= at <= end:
            return start, end
        away = at - end if at > end else start - at
        within = LATE if at > end else SOON
        if end - start >= BREATH and away <= within and (near is None or away < near[0]):
            near = (away, start, end)
    return near[1:] if near else None


def across(words: Sequence[str], starts: Sequence[float], pause: tuple[float, float]) -> int:
    """The first word after a pause. The model's times are up to 0.4 s out there: it has a word
    begin in the quiet before it. So each word close by goes to the side it is nearer to, and
    a sentence rather ends at the pause than next to it."""

    start, end = pause
    first = next((n for n, at in enumerate(starts) if at >= start - OUT), len(starts))
    last = next((n for n, at in enumerate(starts) if at >= end + OUT), len(starts))

    def wrong(index: int) -> float:
        before = sum(max(0.0, at - start) for at in starts[first:index])
        after = sum(max(0.0, end - at) for at in starts[index:last])
        stop = words[index - 1] if index else ""
        return before + after - (0.15 if _ends(stop) else 0.1 if stop.endswith(",") else 0.0)

    return min(range(first, last + 1), key=wrong)


def edge(words: Sequence[str], starts: Sequence[float], cut: Cut) -> int:
    """The first word of the next cue. The word being said as the key went down is the last of the
    one before. Pressed a moment late, with the first word already begun after a pause, that word
    is the next one's."""

    def pause(index: int) -> float:
        before = starts[index - 1]
        gap = starts[index] - min(starts[index], before + _lasts(words[index - 1]))
        return gap + (FLUENT if _ends(words[index - 1]) else 0.0)

    after = next((n for n, start in enumerate(starts) if start >= cut.first), len(starts))
    if not 0 < after < len(starts) or pause(after) >= FLUENT:
        return after
    for index in range(after - 1, 0, -1):
        if starts[index] < cut.first - LATE:
            break
        if pause(index) >= PAUSE:
            return index
        if pause(index) >= FLUENT:
            break
    return after


def by_words(
    text: str,
    segments: Sequence[Any],
    cuts: Sequence[Cut],
    pauses: Sequence[tuple[float, float]] = (),
) -> list[tuple[int, str, float | None, float | None]] | None:
    """``text`` cut between its words: (cue, words, from, to) for each stretch, in the order said.
    ``pauses`` are where the recording is quiet. None when it isn't known when each was said."""

    words: list[str] = []
    starts: list[float] = []
    end = 0.0
    for segment in segments:
        said = str(segment.get("text") or "").split()
        times = segment.get("words")
        if not said:
            continue
        if not isinstance(times, list | tuple) or len(times) != len(said):
            return None
        words += said
        starts += [float(at) for at in times]
        end = max(end, float(segment.get("end") or 0.0), starts[-1])
    if not words:
        return None
    heard_words = list(words)
    joined = text.split()
    if len(joined) == len(words):
        words = joined  # the same words, with the pieces they were heard in made one text
    edges: list[tuple[int, int]] = []  # where a stretch ends, and where the next one begins
    for cut in cuts:
        spoken = [found for one in cut.said if (found := _said_at(heard_words, starts, one)) >= 0]
        if spoken:
            first, then = spoken[0], spoken[-1] + 1
        elif (quiet := pause_at(pauses, cut.first)) is not None:
            first = then = across(heard_words, starts, quiet)
        else:
            first = then = edge(heard_words, starts, cut)
        at_least = edges[-1][1] if edges else 0
        edges.append((max(first, at_least), max(then, at_least)))
    out = []
    begins = [0, *(then for _first, then in edges)]
    ends = [*(first for first, _then in edges), len(words)]
    cues = [0, *(cut.to for cut in cuts)]
    for cue, first, last in zip(cues, begins, ends, strict=True):
        part = words[first:last]
        if not part:
            continue
        # At a cut a sentence ends: as it was heard, not as it was joined to the other.
        part[0], part[-1] = heard_words[first], heard_words[last - 1]
        until = starts[last] if last < len(starts) else end
        out.append((cue, " ".join(part), starts[first], until))
    return out


def _said_at(words: Sequence[str], starts: Sequence[float], said: tuple[float, float]) -> int:
    """Which word is the "next" that was said then, or -1: anything else stays in the text."""

    near = [
        index
        for index, start in enumerate(starts)
        if said[0] - 0.4 <= start <= said[1] + 0.2 and _plain(words[index]) == "next"
    ]
    return min(near, key=lambda index: abs(starts[index] - said[0]), default=-1)


def by_sound(
    mono: Any, rate: int, engine: Any, cuts: Sequence[Cut]
) -> list[tuple[int, str, float | None, float | None]]:
    """The recording cut in the quiet nearest each press, and each piece transcribed."""

    levels = heard.levels(mono, rate)
    whole = len(mono) / rate
    edges = []
    for cut in cuts:
        if cut.said:
            edges.append((cut.said[0][0] - 0.1, cut.said[-1][1] + 0.1))
        else:
            spot = quiet_near(levels, heard.FRAME, cut.first)
            edges.append((spot, spot))
    out = []
    begins = [0.0, *(then for _first, then in edges)]
    ends = [*(first for first, _then in edges), whole]
    cues = [0, *(cut.to for cut in cuts)]
    for cue, first, last in zip(cues, begins, ends, strict=True):
        piece = mono[max(0, round(first * rate)) : max(0, round(last * rate))]
        if heard.longest_sound(piece, rate) < heard.LASTS or chunks.silent(piece):
            continue  # a model makes a word of an empty room now and then
        text = " ".join(str(found[2]).strip() for found in engine.transcribe_samples(piece))
        if text.strip():
            out.append((cue, text.strip(), max(0.0, first), min(whole, last)))
    return out


def pauses_of(levels: Any, frame: float) -> list[tuple[float, float]]:
    """Where it is quiet for QUIET or more, before the first sound and after the last included."""

    runs = _loud(levels, frame, QUIET)
    edges = [0.0, *(time for run in runs for time in run), len(levels) * frame]
    pairs = zip(edges[::2], edges[1::2], strict=True)
    return [(start, end) for start, end in pairs if end - start >= QUIET]


def quiet_near(levels: Any, frame: float, at: float) -> float:
    """Where to cut for a key pressed ``at``: in the quiet it was pressed in, else in the nearest
    within REACH, else at the quietest moment there."""

    import numpy as np

    whole = len(levels) * frame
    best = None
    for start, end in pauses_of(levels, frame):
        margin = min(0.1, (end - start) / 2)
        spot = min(max(at, start + margin), end - margin)
        if abs(spot - at) <= REACH and (best is None or abs(spot - at) < abs(best - at)):
            best = spot
    if best is not None:
        return best
    first = max(0, round((at - REACH / 2) / frame))
    near = levels[first : max(first + 1, round((at + REACH / 2) / frame))]
    return (first + int(np.argmin(near)) + 0.5) * frame if len(near) else min(at, whole)


# ---- in a dictation's stages (finishing.py) ----------------------------------------------------


def divide(run: Finish, capture: Capture, words: Words) -> Words:
    """What was said for each cue, once two have words. Else nothing changes."""

    cueing = run.active.cues
    if cueing is None:
        return words
    segments = words.metadata.get("segments") or ()
    words = replace(words, metadata=_without_times(words.metadata))
    if run.mode != "dictation" or not words.raw.strip():
        return words
    cuts = settled(cueing.moves)
    if not cuts:
        return words
    if run.profile.backtrack and not apply_backtrack(words.raw):
        return words  # "... never mind": all of it
    began = time.perf_counter()
    engine = run.active.transcriber
    found = parted(words.raw, segments, capture.path, engine, cueing.names, cuts)
    run.timing["cues"] = time.perf_counter() - began
    if found is None:
        return words
    raw, parts = found
    if words.named is not None:
        parts = _after_name(parts, len(words.raw.split()) - len(words.named.text.split()))
    if len(parts) < 2:
        return words
    LOG.info("Cues: %d moves, %d with words", len(cueing.moves), len(parts))
    record = {"names": list(cueing.names), "cuts": [_cut_record(cut) for cut in cuts]}
    return replace(words, raw=raw, cued=tuple(parts)).noting(cues=record)


def _without_times(metadata: dict[str, Any]) -> dict[str, Any]:
    """History keeps a dictation's lines, not when each word was said."""

    segments = metadata.get("segments")
    if not segments:
        return metadata
    plain = [{key: value for key, value in one.items() if key != "words"} for one in segments]
    return {**metadata, "segments": plain}


def parted(
    raw: str,
    segments: Sequence[Any],
    path: Path | None,
    engine: Any,
    names: Sequence[str],
    cuts: Sequence[Cut],
) -> tuple[str, list[Part]] | None:
    """The words of the whole, and each cue's, in the list's order; None when they can't be told
    apart without a risk to them."""

    try:
        sound = heard.tail(path, None) if path is not None else None
        pauses = pauses_of(heard.levels(*sound[:2]), heard.FRAME) if sound is not None else []
        found = by_words(raw, segments, cuts, pauses)
        if found is None:
            if sound is None or sound[1] != chunks.SAMPLE_RATE:
                return None
            mono, rate, _seconds = sound
            timed = getattr(engine, "transcribe_words", None)
            if timed is not None:
                again = [
                    {"text": one[2], "end": one[1], "words": one[3] if len(one) > 3 else None}
                    for one in timed(mono)
                ]
                found = by_words(raw, again, cuts, pauses)
            if found is None:
                found = by_sound(mono, rate, engine, cuts)
            if sum(len(one[1].split()) for one in found) < ENOUGH * len(raw.split()):
                LOG.warning("Cues: words were missing once it was cut, so it is left whole")
                return None
            raw = " ".join(one[1] for one in found)
    except Exception as exc:  # noqa: BLE001 - the words are there, without headings
        LOG.warning("Cues: couldn't tell the parts apart: %s", type(exc).__name__)
        return None
    parts = []
    for cue in sorted({one[0] for one in found}):
        mine = [one for one in found if one[0] == cue]
        whole = len(mine) == 1
        parts.append(
            Part(
                cue,
                names[cue],
                " ".join(one[1] for one in mine),
                latest=mine[-1] is found[-1],
                start=mine[0][2] if whole else None,
                end=mine[0][3] if whole else None,
            )
        )
    return raw, parts


def _after_name(parts: list[Part], count: int) -> list[Part]:
    """Without the first words, "Type in Slack": they were said for Talkies."""

    out = []
    for part in parts:
        left = part.raw.split()[count:] if part.cue == 0 and count > 0 else part.raw.split()
        if left:
            out.append(replace(part, raw=" ".join(left)))
    return out


def each(words: Words, change: Callable[[str], str], *, raw: bool = False) -> Words:
    """``change`` made to each part by itself: its words as recognised (``raw``) or as they are."""

    parts = tuple(replace(one, text=change(one.raw if raw else one.text)) for one in words.cued)
    return replace(words, cued=parts, text="\n\n".join(one.text for one in parts if one.text))


def closing(words: Words, take: Callable[[str], tuple[str, bool]]) -> tuple[Words, bool]:
    """A closing "press enter" taken off what was said last, which is under its own heading."""

    asked = False
    parts = []
    for one in words.cued:
        if one.latest:
            text, asked = take(one.text)
            one = replace(one, text=text)
        parts.append(one)
    return each(replace(words, cued=tuple(parts)), str), asked


def headed(words: Words, app: str | None) -> Words:
    """The text with each cue as a heading, as the app in front takes them. With fewer than two
    left once cleaned, it is the words alone."""

    if not words.cued:
        return words
    parts = [one for one in words.cued if one.text.strip()]
    if len(parts) < 2:
        text = parts[0].text if parts else ""
        metadata = {key: value for key, value in words.metadata.items() if key != "cues"}
        return replace(words, cued=(), text=text, metadata=metadata)
    marked = in_markdown(app)
    parts = [replace(one, heading=heading(one.name, marked)) for one in parts]
    text = put_together(parts)
    kept = [{"heading": one.heading, "start": one.start, "end": one.end} for one in parts]
    record = {**words.metadata.get("cues", {}), "parts": kept}
    return replace(words, cued=tuple(parts), text=text).noting(cues=record)


# Assistants of their own, besides modes.KINDS' "code": what is pasted there is read as Markdown.
ASSISTANTS = frozenset({"chatgpt", "gemini", "perplexity", "obsidian"})


def in_markdown(app: str | None) -> bool:
    """Whether headings are Markdown's in ``app``: in terminals, editors and coding agents. Chat,
    mail and all else get a plain line."""

    name = (app or "").strip().casefold()
    return modes.kind_of(name) == "code" or name in ASSISTANTS


def heading(name: str, marked: bool) -> str:
    return f"## {name}" if marked else f"{name}:"


def put_together(parts: Sequence[Part]) -> str:
    return "\n\n".join(f"{one.heading}\n{one.text.strip()}" for one in parts)


def split(text: str, headings: Sequence[str]) -> list[str] | None:
    """The words under each of ``headings`` in ``text``, or None when they aren't all there, in
    order: somebody has changed it since."""

    spots = []
    at = 0
    for number, one in enumerate(headings):
        mark = f"{one}\n" if number == 0 else f"\n\n{one}\n"
        found = text.find(mark, at)
        if found < 0 or (number == 0 and found != 0):
            return None
        spots.append((found, found + len(mark)))
        at = found + len(mark) - 1  # one with nothing under it: its line end is the next one's
    ends = [start for start, _after in spots[1:]] + [len(text)]
    return [text[after:end] for (_start, after), end in zip(spots, ends, strict=True)]


def rewritten(
    words: Words, asked: tuple[str, str, dict[str, Any]] | None, ask: Callable[..., Rewrite | None]
) -> Rewrite | None:
    """Each part rewritten by itself and put back under its heading; all as spoken if one fails.
    An instruction that asks for something new ("Write a reply") gets the whole, headings and all:
    its answer is no edit of what was said."""

    keep = while_talking.markers(words.copies)
    headings = [one.heading for one in words.cued]
    parts = split(words.text, headings)
    if asked is None or parts is None or _writes_new(asked):
        return ask(words.text, keep=keep)
    done: list[str] = []
    seconds = 0.0
    last: Rewrite | None = None
    for part in parts:
        last = ask(part.strip(), keep=tuple(mark for mark in keep if mark in part))
        if last is None:
            return None
        seconds += float(last.metadata.get("seconds") or 0.0)
        failed = last.fallback is not None or not last.text.strip()
        if failed:
            reason = last.fallback or transforms.NO_ANSWER
            record = {**last.metadata, "original": words.text, "seconds": round(seconds, 3)}
            return Rewrite(words.text, {**record, "fallback": reason}, reason)
        done.append(last.text.strip())
    assert last is not None
    text = "\n\n".join(f"{one}\n{part}" for one, part in zip(headings, done, strict=True))
    record = {**last.metadata, "original": words.text, "seconds": round(seconds, 3)}
    return Rewrite(text, record)


def _writes_new(asked: tuple[str, str, dict[str, Any]]) -> bool:
    _app, instruction, extra = asked
    if extra.get("kind") == "polish":
        return False
    return (extra.get("writes") or transforms.guess(instruction)) == "new"


# ---- afterwards: Transcribe again, and looking it over -----------------------------------------


def _cut_record(cut: Cut) -> dict[str, Any]:
    said = {"said": [list(one) for one in cut.said]} if cut.said else {}
    return {"first": cut.first, "last": cut.last, "to": cut.to, **said}


def _kept(metadata: dict[str, Any]) -> tuple[list[str], list[Cut]] | None:
    """The cues and the cuts of a dictation in History, or None for one without."""

    record = metadata.get("cues")
    if not isinstance(record, dict):
        return None
    try:
        names = [str(name) for name in record["names"]]
        cuts = [
            Cut(
                float(one["first"]),
                float(one["last"]),
                int(one["to"]),
                tuple((float(a), float(b)) for a, b in one.get("said") or ()),
            )
            for one in record["cuts"]
        ]
    except (KeyError, TypeError, ValueError):
        return None
    return (names, cuts) if all(0 <= cut.to < len(names) for cut in cuts) else None


def again(
    raw: str,
    metadata: dict[str, Any],
    path: Path,
    engine: Any,
    clean: Callable[[str], str],
    app: str | None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Transcribe again, of a dictation with cues: its words as heard now, the text with its
    headings, and what to keep of them. None: as any other."""

    kept = _kept(metadata)
    if kept is None:
        return None
    names, cuts = kept
    found = parted(raw, (), path, engine, names, cuts)
    if found is None:
        return None
    raw, parts = found
    parts = [replace(one, text=clean(one.raw).strip()) for one in parts]
    parts = [one for one in parts if one.text]
    if len(parts) < 2:
        return None
    marked = in_markdown(app)
    parts = [replace(one, heading=heading(one.name, marked)) for one in parts]
    record = {
        **metadata["cues"],
        "parts": [{"heading": one.heading, "start": one.start, "end": one.end} for one in parts],
    }
    return raw, put_together(parts), record


def rewrite_again(
    text: str,
    record: dict[str, Any],
    asked: tuple[str, str, dict[str, Any]] | None,
    ask: Callable[..., Rewrite | None],
    copies: Sequence[while_talking.Copied],
) -> Rewrite | None:
    """The same rewrite as ``rewritten``, for a row of History."""

    from .finishing import Words

    parts = tuple(Part(0, "", "", heading=str(one["heading"])) for one in record["parts"])
    words = Words("", {}, text=text, cued=parts, copies=tuple(copies))
    return rewritten(words, asked, ask)


def in_blocks(
    text: str, metadata: dict[str, Any], segments: Sequence[dict[str, Any]] | None
) -> list[blocks.Block]:
    """A dictation as blocks to look over (look_over.py): one for each cue, its heading the title.
    Without cues, or once they have been changed by hand, as blocks.py finds them."""

    record = metadata.get("cues")
    parts = record.get("parts") if isinstance(record, dict) else None
    if isinstance(parts, list) and len(parts) > 1:
        headings = [str(one.get("heading") or "") for one in parts if isinstance(one, dict)]
        if len(headings) == len(parts) and split(text, headings) is not None:
            found = []
            under = split(text, headings) or []
            for one, title, rest in zip(parts, headings, under, strict=True):
                inside = [piece for block in blocks.split(rest) for piece in block.sentences]
                first = f"{title}\n{inside[0].text if inside else ''}".rstrip()
                pieces = [blocks.Sentence(first, len(title), one.get("start")), *inside[1:]]
                pieces[-1] = replace(pieces[-1], end=one.get("end"))
                found.append(blocks.Block(f"{title}\n{rest}", title, rest, tuple(pieces)))
            return found
    return blocks.split(text, segments)


def sentence_shown(piece: blocks.Sentence, metadata: dict[str, Any]) -> tuple[str, int]:
    """A sentence to look over as it is drawn, and how many of its letters are a title: a cue's
    heading without its marks."""

    if not metadata.get("cues") or not piece.text[piece.title :].startswith("\n"):
        return piece.text, piece.title
    head = title(piece.text[: piece.title])
    return head + piece.text[piece.title :], len(head)


def title(heading_line: str) -> str:
    """A block's title as it is shown: the cue, without the marks of the app it was for."""

    return heading_line.removeprefix("## ").removesuffix(":")
