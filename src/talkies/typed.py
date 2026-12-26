"""What the user typed during a call, in the write-up a model made of it.

The model writes from the transcript and from these lines, and says them its own way or leaves them
out. So our own code puts them back, word for word, and the model is never asked to: each typed line
stands above the line of the write-up it fits, by the words the two share and by what was being said
as it was typed. A line in the wrong place would be worse than one with no place, so what fits
nowhere is listed under "Also noted".

A line's time is kept beside the notes, ``metadata["note_times"]``: one for each line that isn't
empty, in order. Seconds into the recording when it was begun, None where that isn't known (a
meeting from before the times were kept, a line typed once the call was over), or ``ASSISTANT`` for
a line an assistant added, which is not the user's.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

from .proof import _facts, _tells
from .synonyms import others
from .terms import words

KEPT = "note_times"
ASSISTANT = "assistant"
HEARD_BEFORE = 20.0  # what was being said is played from this long before the line was begun
HEARD_AFTER = 10.0

# The share of a typed line's words, by what they are worth, that a line of the write-up holds; and
# the least of it where that line is about what was being said just then.
FITS, FITS_THEN = 0.6, 0.3
THEN = 0.4  # "about": this share of the write-up's line was said around the time
# Another word for the same thing (synonyms.py) is worth this much of the word itself.
OTHERWISE = 0.7
ALIKE = 0.6  # a line changed no more than this is the same line, and keeps its time

_BULLET = re.compile(r"^\s*[-*•]\s+(?=\S)")
_ITEM = re.compile(r"^(\s*)[-*] (\[[ xX]\] )?(.*)$")  # as the page draws them (writeups.js)

Time = float | str | None


def _lines(notes: str) -> list[str]:
    return [line.strip() for line in notes.split("\n") if line.strip()]


def _padded(notes: str, times: Any) -> list[Time]:
    """A time for each line of ``notes``, whatever was kept."""

    kept = [
        one if one == ASSISTANT or (type(one) in (int, float) and one >= 0) else None
        for one in (times if isinstance(times, list) else [])
    ]
    count = len(_lines(notes))
    return [*kept, *[None] * count][:count]


# While it is typed --------------------------------------------------------------------------------


def timed(before: str, times: Any, after: str, now: Time) -> list[Time]:
    """The times of ``after``, the notes as they are now: a line that was there keeps its own,
    also when words were added to it, and a new one gets ``now``."""

    old, new, kept = _lines(before), _lines(after), _padded(before, times)
    out: list[Time] = []
    for kind, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind == "equal":
            out += kept[a:b]
        elif kind in ("replace", "insert"):
            for at, line in enumerate(new[c:d]):
                was = old[a + at] if a + at < b else ""
                same = was and (line.startswith(was) or was.startswith(line) or _alike(was, line))
                out.append(kept[a + at] if same else now)
    return out


def _alike(one: str, other: str) -> bool:
    return SequenceMatcher(None, one, other, autojunk=False).ratio() >= ALIKE


def joined(one: dict[str, Any], two: dict[str, Any], offset: float) -> list[Time]:
    """The times of two parts of a call, the second's ``offset`` seconds later in the recording."""

    first, second = (_padded(str(m.get("notes") or ""), m.get(KEPT)) for m in (one, two))
    return [*first, *(t + offset if isinstance(t, int | float) else t for t in second)]


def known(times: Any) -> bool:
    return isinstance(times, list) and any(one is not None for one in times)


# Read back by an assistant ------------------------------------------------------------------------


def by_whom(notes: str, times: Any) -> tuple[str, str]:
    """The notes the user typed, and those an assistant added to them: read back to an assistant as
    the user's, its own words would count as theirs."""

    whose: tuple[list[str], list[str]] = ([], [])
    kept, added = iter(_padded(notes, times)), False
    for line in notes.split("\n"):
        if line.strip():
            added = next(kept) == ASSISTANT
        whose[added].append(line)  # an empty line stays with the one above it
    own, others = ("\n".join(lines).strip() for lines in whose)
    return own, others


def for_prompt(notes: str, times: Any) -> str:
    """The notes for a prompt that calls them the user's own ("My own notes")."""

    own, added = by_whom(notes, times)
    return "\n\n".join(
        filter(None, (own, added and f"(An assistant added this, not me:)\n{added}"))
    )


# In the write-up ----------------------------------------------------------------------------------


def _worth(text: str) -> frozenset[str]:
    """The words of a line that say what it is about, its numbers and its days."""

    said = {word.key for word in words(text) if _tells(word.key, word.plain)}
    facts = _facts(text)
    return frozenset(said | {f"#{one:g}" for one in facts.numbers} | {f"@{d}" for d in facts.dates})


def _holds(key: str, line: frozenset[str]) -> float:
    if key in line:
        return 1.0
    return OTHERWISE if any(all(k in line for k in way) for way in others((key,))) else 0.0


def _place(typed: str, around: str, lines: Sequence[tuple[int, frozenset[str]]]) -> int | None:
    """The number of the line of the write-up that ``typed`` belongs to, if there is one."""

    wanted = _worth(typed)
    if not wanted:
        return None
    # A word that is in half of the write-up says little about which line is meant.
    spread = {key: sum(1 for _, line in lines if _holds(key, line)) for key in wanted}
    weight = {key: math.log(1 + len(lines) / max(1, spread[key])) for key in wanted}
    then = _worth(around) if around else frozenset()
    best: tuple[float, int] | None = None
    for number, line in lines:
        held = {key: _holds(key, line) for key in wanted}
        share = sum(held[key] * weight[key] for key in wanted) / sum(weight.values())
        about = len(line & then) / len(line) if line else 0.0
        # A number the user wrote down that this line doesn't have: it is about something else.
        if any(key[0] == "#" and not held[key] for key in wanted) or not any(held.values()):
            continue
        several = sum(1 for one in held.values() if one) > 1
        alone = several or (len(wanted) == 1 and max(spread.values()) == 1)
        if not ((share >= FITS and alone) or (share >= FITS_THEN and about >= THEN)):
            continue
        score = share + about / 2
        if best is None or score > best[0]:
            best = (score, number)
    return best[1] if best else None


def _around(segments: Any, at: Time) -> str:
    if not isinstance(at, int | float) or not isinstance(segments, list):
        return ""
    return " ".join(
        str(one.get("text") or "")
        for one in segments
        if isinstance(one, dict)
        and isinstance(one.get("start"), int | float)
        and isinstance(one.get("end"), int | float)
        and one["end"] > at - 2 * HEARD_BEFORE
        and one["start"] < at + HEARD_AFTER
    )


@lru_cache(maxsize=256)
def _placed(summary: str, notes: str, times: str, around: tuple[str, ...]) -> tuple[Any, ...]:
    lines = [
        (number, _worth(match.group(3)))
        for number, line in enumerate(summary.split("\n"))
        if (match := _ITEM.match(line.rstrip())) and match.group(3).strip()
    ]
    found = []
    for line, at, said in zip(_lines(notes), json.loads(times), around, strict=True):
        if at == ASSISTANT:
            continue
        text = _BULLET.sub("", line)  # the list's own mark is drawn; the words are as typed
        found.append((text, at, _place(text, said, lines) if lines else None))
    return tuple(found)


def placed(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    """What the user typed, in order: ``text``, ``at`` (seconds, or None) and ``line``, the number
    of the line of the write-up it stands above, None for one that fits nowhere."""

    notes, summary = str(metadata.get("notes") or ""), str(metadata.get("summary") or "")
    if not notes.strip():
        return []
    times = _padded(notes, metadata.get(KEPT))
    around = tuple(_around(metadata.get("segments"), at) for at in times)
    return [
        {"text": text, "at": at, "line": line}
        for text, at, line in _placed(summary, notes, json.dumps(times), around)
    ]


def for_window(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    """``placed`` as the page draws it (typed.js), with the passage to play for each."""

    return [
        {
            **one,
            **(
                {"from": max(0.0, one["at"] - HEARD_BEFORE), "to": one["at"] + HEARD_AFTER}
                if one["at"] is not None
                else {}
            ),
        }
        for one in placed(metadata)
    ]
