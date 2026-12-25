"""A word fixed in a saved meeting, put in the line it was said in.

A meeting is kept twice: as one text, which the user corrects, and as timed lines, each with who
said it, which is what everybody reads (the page, assistants, the write-up, the exports). A fix of
a few words goes to their lines too, which keep their speaker and time. Then the lines go with the
text as it is now, and its fingerprint is kept to say so (``KEPT``).

Where it can't be told whose the new words are, or too much is new, nothing is guessed: the text
stays as the user left it, and is shown without lines.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .notefile import fingerprint
from .text import changed_words, rewritten

KEPT = "lines_of"  # in the metadata: the fingerprint of the corrected text the lines go with
MOST = 20  # words typed in one place, about a sentence: more can be what several people said
ACROSS = 3  # words changed one for one where one person ends and another begins
NEXT = 6  # words on each side of where a line ends, in which a word can go on in the next one


def text_only(edited: Any, text: Any, metadata: Mapping[str, Any]) -> bool:
    """Whether a transcript was corrected (``edited``: when, or that it was) and its lines are not:
    then its text is all there is to show."""

    return bool(edited) and metadata.get(KEPT) != fingerprint(text)


def after_fix(row: Mapping[str, Any], metadata: Mapping[str, Any], text: str) -> dict[str, Any]:
    """What changes in a meeting's metadata when the user leaves its text as ``text``: its lines
    with the same fix, or that they don't go with it (None)."""

    lines = metadata.get("segments")
    if not isinstance(lines, list) or not lines:
        return {}
    shown = str(row.get("text") or "")
    if text_only(row.get("edited_at"), shown, metadata):
        shown = None  # what was typed before is in no line: they are compared with all of it
    fixed = mended(lines, shown, text)
    return {KEPT: None} if fixed is None else {"segments": fixed, KEPT: fingerprint(text)}


def mended(lines: list[Any], before: str | None, after: str) -> list[dict[str, Any]] | None:
    """``lines`` with what changed from ``before`` (None: their own words) to ``after``, or None
    where that can't be told for certain. A line left without words is gone."""

    if not all(isinstance(line, dict) for line in lines):
        return None
    said = [(at, word) for at, line in enumerate(lines) for word in _words(line)]
    whose = [at for at, _word in said]
    spoken = [word for _at, word in said]
    old, new = spoken if before is None else before.split(), after.split()
    changes = changed_words(old, new)
    if rewritten(changes, len(old)) or sum(b - a for _tag, a, b, *_ in changes) == len(old):
        return None
    places = _places(old, spoken)
    if places is None:
        return None
    now = [[word] for word in spoken]
    for _tag, i1, i2, j1, j2 in changes:
        typed = new[j1:j2]
        if len(typed) > MOST:
            return None
        if i1 < i2:
            found = [place for place in places[i1:i2] if place is not None]
            if len(found) < i2 - i1:
                return None  # a speaker's name written in the text, say: in no line
            people = {_who(lines[whose[place]]) for place in found}
            if typed and len(people) > 1 and not len(typed) == len(found) <= ACROSS:
                return None
            for place in found:
                now[place] = []
            for at, word in enumerate(typed):
                now[found[min(at, len(found) - 1)]].append(word)
            continue
        left = places[i1 - 1] if i1 else None
        right = places[i1] if i1 < len(old) else None
        ends = [place for place in (left, right) if place is not None]
        if len({_who(lines[whose[place]]) for place in ends}) > 1:
            return None
        if left is not None:
            now[left] = [*now[left], *typed]
        elif right is not None:
            now[right] = [*typed, *now[right]]
        else:
            return None
    fixed, first = [], 0
    for line in lines:
        last = first + len(_words(line))
        fixed.append(_line(line, now[first:last]))
        first = last
    return [line for line in fixed if _words(line)] or None


def across(lines: list[dict[str, Any]], clean: Callable[[str], str]) -> list[dict[str, Any]]:
    """``lines``, each already as ``clean`` writes it, with what it writes otherwise once two of
    one person's are read on: a name said over the end of a line ("we use lang", "chain here").
    The text, which is cleaned as a whole, has it so already. The name goes to the first line."""

    done: list[dict[str, Any]] = []
    for line in lines:
        if done and _who(done[-1]) == _who(line):
            ends, starts = _words(done[-1])[-NEXT:], _words(line)[:NEXT]
            apart = (" ".join(ends), " ".join(starts))
            said = " ".join(apart)
            now = clean(said)
            # Not what only comes of reading less than a whole line.
            if now.split() != said.split() and all(clean(one) == one for one in apart):
                before, rest = _words(done[-1])[: -len(ends)], _words(line)[len(starts) :]
                whole = " ".join([*before, *now.split(), *rest])
                done[-1:] = mended([done[-1], line], None, whole) or [done[-1], line]
                continue
        done.append(line)
    return done


def _words(line: Mapping[str, Any]) -> list[str]:
    return str(line.get("text") or "").split()


def _who(line: Mapping[str, Any]) -> tuple[Any, Any]:
    return line.get("speaker"), line.get("voice")


def _places(old: list[str], spoken: list[str]) -> list[int | None] | None:
    """Where each word of the text stands among those of the lines; None for one in no line, and
    for all when the two have little in common. They can differ a little: the text of a call was
    cleaned as a whole, and one that was imported can have the names in it."""

    places: list[int | None] = []
    ahead = 0  # how much further the lines are
    changes = changed_words(old, spoken)
    for _tag, i1, i2, _j1, j2 in changes:
        places += [at + ahead for at in range(len(places), i1)]
        places += [None] * (i2 - i1)
        ahead = j2 - i2
    places += [at + ahead for at in range(len(places), len(old))]
    return places if 2 * places.count(None) <= len(old) else None


def _line(line: dict[str, Any], words: list[list[str]]) -> dict[str, Any]:
    """``line`` with ``words``, those that now stand for each one it had, and a time for each."""

    if all(len(now) == 1 for now in words) and [now[0] for now in words] == _words(line):
        return line
    fixed = {**line, "text": " ".join(word for now in words for word in now)}
    times = fixed.pop("words", None)
    if isinstance(times, list) and len(times) == len(words):
        fixed["words"] = [time for time, now in zip(times, words, strict=True) for _word in now]
    return fixed
