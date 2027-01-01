"""A word fixed in a saved meeting, put in the line it was said in.

A meeting is kept twice: as one text, which the user corrects, and as timed lines, each with who
said it, which is what everybody reads (the page, assistants, the write-up, the exports). A fix of
a few words goes to their lines too, which keep their speaker and time. Then the lines go with the
text as it is now, and its fingerprint is kept to say so (``KEPT``).

Where it can't be told whose the new words are, or too much is new, nothing is guessed: the text
stays as the user left it, and is shown without lines.

The two are cleaned apart, the text as a whole and each line by itself, so a name said over the end
of a line is only found in the text. They are given the same words when a meeting is saved
(``agreed``), and one saved before that when a word is fixed in it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .notefile import fingerprint
from .text import changed_words, rewritten

KEPT = "lines_of"  # in the metadata: the fingerprint of the corrected text the lines go with
MOST = 20  # words typed in one place, about a sentence: more can be what several people said
ACROSS = 3  # words changed one for one where one person ends and another begins
NAME = 6  # words of a name, at most, that began in one person's line and ends in another's
MARKS = ".,;:!?…\"'“”‘’()"  # around a word: a line has its own, and its own capital at the start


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
    elif all(isinstance(line, dict) for line in lines):
        # From before the two were saved with the same words, or they'd be said to go together.
        lines, apart = _following(lines, shown, begun=NAME)
        if apart is None or apart:
            return {KEPT: None}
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
    return _with(lines, now) or None


def cleaned(line: dict[str, Any], text: str) -> dict[str, Any]:
    """Keep the word starts of a timed line when cleanup takes fillers out of it or makes one
    word of two ("lang chain", LangChain): that one begins where the first of them did."""

    result = {**line, "text": text}
    times = line.get("words")
    if not isinstance(times, list) or text == line.get("text"):
        return result
    before, after = _words(line), text.split()
    if len(times) == len(before) == len(after):
        return result
    # Without a time for each word, speaker assignment treats the entire line as one turn.
    # First the exact surviving words, with the same alignment from both ends.
    result.pop("words", None)
    if len(times) != len(before) or len(after) >= len(before):
        return result
    old, new = _plain(before), _plain(after)
    if len(old) != len(before) or len(new) != len(after):
        return result
    left, right = iter(range(len(old))), reversed(range(len(old)))
    first = [next((i for i in left if old[i] == word), -1) for word in new]
    last = [next((i for i in right if old[i] == word), -1) for word in reversed(new)]
    if -1 not in first and first == last[::-1]:
        result["words"] = [times[i] for i in first]
        return result
    # Then words that stand for others: each has the time of the first it stands for.
    changes = changed_words(old, new)
    if rewritten(changes, len(old)) or any(i1 == i2 for _tag, i1, i2, _j1, _j2 in changes):
        return result
    starts, at = [], 0
    for _tag, i1, i2, j1, j2 in changes:
        starts += times[at:i1]
        starts += times[i1:i2] if j2 - j1 == i2 - i1 else [times[i1]] * (j2 - j1)
        at = i2
    return {**result, "words": starts + times[at:]}


def agreed(lines: list[dict[str, Any]], text: str) -> tuple[list[dict[str, Any]], str]:
    """``lines``, each cleaned by itself, and their ``text``, cleaned as a whole, with the same
    words: a name said over the end of a line ("we use lang", "chain here") is only found in the
    text. One person's lines take the words of the text, a name in the line where it began. Where
    two people meet the text takes the lines': neither of them said the name."""

    lines, apart = _following(lines, text)
    stands = [found.span() for found in re.finditer(r"\S+", text)]
    for first, last, said in reversed(apart or []):
        if not said:
            continue  # words in no line: they aren't lost for that
        words = " ".join(said)
        if first < last:
            text = text[: stands[first][0]] + words + text[stands[last - 1][1] :]
        elif first < len(stands):
            text = f"{text[: stands[first][0]]}{words} {text[stands[first][0] :]}"
        else:
            text = f"{text} {words}".lstrip()
    return lines, text


def _following(
    lines: list[dict[str, Any]], text: str, *, begun: int = 0
) -> tuple[list[dict[str, Any]], list[tuple[int, int, list[str]]] | None]:
    """``lines`` with the words of ``text`` where theirs are others, and the places where they
    aren't given them: which words of the text, and what the lines have there. All of it is one
    (None) when they have little in common. Those are the places where two people meet, but for a
    name of up to ``begun`` words, which goes to who began it, and any with too much in it."""

    said = [(at, word) for at, line in enumerate(lines) for word in _words(line)]
    spoken, new = [word for _at, word in said], text.split()
    changes = []
    for tag, i1, i2, j1, j2 in changed_words(spoken, new):
        j1 = _past_a_name(spoken[i1:i2], new, j1, j2)
        if _plain(spoken[i1:i2]) != _plain(new[j1:j2]):
            changes.append((tag, i1, i2, j1, j2))
    if rewritten(changes, len(spoken)):
        return lines, None
    now = [[word] for word in spoken]
    apart = []
    for _tag, i1, i2, j1, j2 in changes:
        typed = new[j1:j2]
        places = range(i1, i2) if i1 < i2 else range(max(0, i1 - 1), min(i1 + 1, len(said)))
        people = {_who(lines[said[place][0]]) for place in places}
        most = MOST if len(people) == 1 else begun
        if max(i2 - i1, len(typed)) > most:
            apart.append((j1, j2, spoken[i1:i2]))
        elif i1 == i2:
            now[places[0]] = [*now[places[0]], *typed] if i1 else [*typed, *now[0]]
        elif len(typed) == i2 - i1:
            now[i1:i2] = [[word] for word in typed]
        else:
            now[i1:i2] = [typed, *([] for _ in range(i1 + 1, i2))]
    return _with(lines, now), apart


def _past_a_name(said: list[str], new: list[str], first: int, last: int) -> int:
    """Where what was said begins in ``new[first:last]``: after the name of who said it, which a
    text can have before their words ("Ines: Yes") and no line has."""

    if not any(word.endswith(":") for word in said):
        for at in range(last - 1, first - 1, -1):
            if new[at].endswith(":"):
                return at + 1
    return first


def _plain(words: list[str]) -> list[str]:
    return [plain for word in words if (plain := word.strip(MARKS).casefold())]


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


def _with(lines: list[dict[str, Any]], now: list[list[str]]) -> list[dict[str, Any]]:
    """``lines`` with the words that ``now`` stand for each of theirs, without any left empty."""

    fixed, first = [], 0
    for line in lines:
        last = first + len(_words(line))
        fixed.append(_line(line, now[first:last]))
        first = last
    return [line for line in fixed if _words(line)]


def _line(line: dict[str, Any], words: list[list[str]]) -> dict[str, Any]:
    """``line`` with ``words``, those that now stand for each one it had, and a time for each."""

    if all(len(now) == 1 for now in words) and [now[0] for now in words] == _words(line):
        return line
    fixed = {**line, "text": " ".join(word for now in words for word in now)}
    times = fixed.pop("words", None)
    if isinstance(times, list) and len(times) == len(words):
        fixed["words"] = [time for time, now in zip(times, words, strict=True) for _word in now]
    return fixed
