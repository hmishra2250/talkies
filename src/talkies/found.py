"""Where a search in History found its words, so that a row can show why it is listed.

A row otherwise shows how its text begins, and in a meeting of an hour the match can be anywhere.
Looked for where a reader would first see it: the title, the people (those who spoke, then those
invited), the notes written up from it, the user's own notes, then what was said. ``passage`` is
the words around the match in three parts, the second being the match as written; ``at`` is where
opening the item brings the reader, as a citation in Ask does.

A search of several words (looking.py) shows them where they stand together. Where they never do,
it shows the line that holds most of them, each one marked: the passage then goes on in pairs, a
match and what follows it.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from itertools import accumulate, pairwise
from typing import Any

from .fixed_lines import text_only
from .fold import fold, fold_find, plain_lines
from .live import speaker_label
from .passages import Line, meeting_lines

# About two lines of a row. Few of them come before the match, or a narrow list would cut it off.
PASSAGE_CHARS = 100
BEFORE_CHARS = 36
# So many segments either side of a match hold the line it is in.
NEAR = 12


def found(item: dict[str, Any], query: str) -> dict[str, Any] | None:
    """``item``: as the window gets it (dashboard.py). None if the query is nowhere in it."""

    query = " ".join(query.split())
    needle = fold(query)
    if not needle:
        return None
    metadata = item["metadata"]
    if item["mode"] in ("meeting", "note"):
        called = title(metadata)
        if spot := fold_find(called, query):
            return {"where": "title", "passage": _parts(called, *spot)}
    if item["mode"] == "meeting":
        for name in names(metadata):
            if spot := fold_find(name, query):
                spoke = _first_said(item, name)
                return {"where": "name", "passage": _parts(name, *spot), **_at(spoke)}
        for name in invited(metadata):
            if spot := fold_find(name, query):
                return {"where": "invited", "passage": _parts(name, *spot)}
    for where, notes in (("notes", metadata.get("summary")), ("mine", metadata.get("notes"))):
        for line in plain_lines(notes):
            if needle in fold(line) and (spot := fold_find(line, query)):
                at = {"kind": "notes", "quote": line}
                return {"where": where, "passage": around(line, *spot), "at": at}
    return _said(item, query, needle)


def found_all(item: dict[str, Any], words: Sequence[str]) -> dict[str, Any] | None:
    """Where the row holds ``words``: together, else the first of the lines with most of them."""

    if not words:
        return None
    if together := found(item, " ".join(words)):
        return together
    if len(words) == 1:
        return None
    needles = [fold(word) for word in words]
    best: tuple[int, dict[str, Any]] | None = None
    for text, where, at in _places(item):
        folded = fold(text)
        held = sum(needle in folded for needle in needles)
        if held > (best[0] if best else 0):
            passage = around_all(text, words)
            if at is None:  # a text without times: opened at its first word found
                at = {"kind": "text", "quote": passage[1::2]} if where == "words" else {}
            best = (held, {"where": where, "passage": passage, **({"at": at} if at else {})})
            if held == len(needles):
                break
    return best[1] if best else None


def to_word_ends(found: dict[str, Any] | None) -> dict[str, Any] | None:
    """Found by the start of a word (looking.other_forms): the whole word is marked."""

    if not found or "passage" not in found:
        return found
    passage = list(found["passage"])
    for i in range(1, len(passage) - 1, 2):
        rest = re.match(r"\w*", passage[i + 1])
        ends = rest.group() if rest else ""
        passage[i], passage[i + 1] = passage[i] + ends, passage[i + 1][len(ends) :]
    at = found.get("at")
    if isinstance(at, dict) and isinstance(at.get("quote"), list):
        at = {**at, "quote": passage[1::2]}
    return {**found, "passage": passage, **({"at": at} if at else {})}


def _places(item: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any] | None]]:
    """What can be shown of an item, line by line, in the order ``found`` looks through it."""

    metadata = item["metadata"]
    if item["mode"] in ("meeting", "note"):
        yield title(metadata), "title", {}
    if item["mode"] == "meeting":
        for name in names(metadata):
            yield name, "name", _at(_first_said(item, name)).get("at", {})
    for where, notes in (("notes", metadata.get("summary")), ("mine", metadata.get("notes"))):
        for line in plain_lines(notes):
            yield line, where, {"kind": "notes", "quote": line}
    if segments := _segments(item):
        for line in _lines(item, segments):
            yield line.text, "words", _at(line)["at"]
        return
    for text, where in ((item["text"], "words"), (item.get("raw_text") or "", "heard")):
        # Whole: a dictation is short, and what is marked in it should show together.
        yield " ".join(str(text).split()), where, None if where == "words" else {}


def around_all(text: str, words: Sequence[str]) -> list[str]:
    """``around`` the first of ``words`` in ``text``, with every one that shows there marked."""

    spots: list[tuple[int, int]] = []
    for word in words:
        begins = 0
        while spot := fold_find(text[begins:], word):
            spots.append((spot[0] + begins, spot[1] + begins))
            begins = spots[-1][1]
    if not spots:
        return ["", "", text]
    spots.sort()
    first = _closest(spots, len(words))
    before, match, after = around(text, *first)
    parts, shown, ends = [before, match], after, first[1]
    for start, end in spots:
        if start < ends:
            continue
        if end - ends > len(shown):
            break
        parts += [shown[: start - ends], shown[start - ends : end - ends]]
        shown, ends = shown[end - ends :], end
    return [*parts, shown]


def _closest(spots: list[tuple[int, int]], several: int) -> tuple[int, int]:
    """The match to begin at: the one with most others in the line or two that are shown."""

    def near(at: int) -> int:
        begins = spots[at][0]
        return min(several, sum(begins <= start < begins + PASSAGE_CHARS for start, _ in spots))

    return spots[max(range(len(spots)), key=lambda at: (near(at), -at))]


def _said(item: dict[str, Any], query: str, needle: str) -> dict[str, Any] | None:
    segments = _segments(item)
    # Looked for in all of them at once; only the lines about a match are put together, as those
    # of an hour take longer than the search itself.
    folded = [fold(" ".join(str(segment.get("text") or "").split())) for segment in segments]
    begins = list(accumulate((len(text) + 1 for text in folded), initial=0))
    whole = " ".join(folded)
    spot = whole.find(needle)
    while spot >= 0:
        first = bisect_right(begins, spot) - 1
        line = _line_with(item, segments[max(0, first - NEAR) : first + NEAR], needle)
        if line and (traced := fold_find(line.text, query)):
            return {"where": "words", "passage": around(line.text, *traced), **_at(line)}
        spot = whole.find(needle, spot + 1)  # that one began with one person, ended with another
    if passage := _in_text(item["text"], query, needle):
        # In a meeting with times only what stands before the words is left: "Them", "12:40".
        at = {} if segments else {"at": {"kind": "text", "quote": passage[1]}}
        return {"where": "words", "passage": passage, **at}
    if passage := _in_text(item.get("raw_text") or "", query, needle):
        return {"where": "heard", "passage": passage}
    return None


def _in_text(text: str, query: str, needle: str) -> list[str] | None:
    """The passage in a text without times. Only the line with the match is traced letter by
    letter, which takes far longer than folding it."""

    if needle not in fold(text):
        return None
    begins = 0
    for raw in text.splitlines(keepends=True):
        line = " ".join(raw.split())
        if needle in fold(line) and (spot := fold_find(line, query)):
            before = " ".join(text[:begins].split())
            offset = len(before) + 1 if before else 0
            flat = " ".join(text.split())
            return around(flat, spot[0] + offset, spot[1] + offset)
        begins += len(raw)
    return None


def around(text: str, start: int, end: int) -> list[str]:
    """The words of ``text`` around ``start`` to ``end``, cut between words."""

    first = max(0, start - BEFORE_CHARS)
    if first and (space := text.find(" ", first - 1, start)) >= 0:
        first = space + 1
    last = min(len(text), max(end, first + PASSAGE_CHARS))
    if last < len(text) and (space := text.rfind(" ", end, last + 1)) >= 0:
        last = space
    before, match, after = _parts(text[:last], start, end)
    return [
        ("…" if first else "") + before[first:],
        match,
        after + ("…" if last < len(text) else ""),
    ]


def _parts(text: str, start: int, end: int) -> list[str]:
    return [text[:start], text[start:end], text[end:]]


def _segments(item: dict[str, Any]) -> list[dict[str, Any]]:
    """What was said in a meeting, with its times, or none if the window shows its text alone."""

    segments = item["metadata"].get("segments")
    corrected = text_only(item["edited"], item["text"], item["metadata"])
    if item["mode"] != "meeting" or corrected or not isinstance(segments, list):
        return []
    said = (segment for segment in segments if isinstance(segment, dict))
    return [segment for segment in said if str(segment.get("text") or "").strip()]


def _lines(item: dict[str, Any], segments: list[dict[str, Any]]) -> list[Line]:
    said = {"segments": segments, "voices": item["metadata"].get("voices")}
    return [line for line in meeting_lines({}, said) if line.start is not None]


def _line_with(item: dict[str, Any], near: list[dict[str, Any]], needle: str) -> Line | None:
    """The line the window marks for a match, or two of one person's that it goes over."""

    lines = _lines(item, near)
    for line in lines:
        if needle in fold(line.text):
            return line
    for line, after in pairwise(lines):
        text = f"{line.text} {after.text}"
        if line.speaker == after.speaker and needle in fold(text):
            return Line(text, "said", line.start, after.end, line.speaker)
    return None


def _first_said(item: dict[str, Any], name: str) -> Line | None:
    segments, voices = _segments(item), item["metadata"].get("voices")
    for index, segment in enumerate(segments):
        if speaker_label(segment, voices) == name:
            lines = _lines(item, segments[index : index + NEAR])
            if spoken := next((line for line in lines if line.speaker == name), None):
                return spoken
    return None


def _at(line: Line | None) -> dict[str, Any]:
    if line is None:
        return {}
    at = {"kind": "said", "start": line.start, "end": line.end, "speaker": line.speaker}
    return {"at": at}


def title(metadata: dict[str, Any]) -> str:
    """The title the user gave it, else its calendar event's."""

    calendar = metadata.get("calendar")
    event = calendar.get("title") if isinstance(calendar, dict) else ""
    return " ".join(str(metadata.get("title") or event or "").split())


def invited(metadata: dict[str, Any]) -> list[str]:
    """Who the meeting's calendar event invited, by name. A calendar can give an address as the
    name: never an address."""

    calendar = metadata.get("calendar")
    people = calendar.get("attendees") if isinstance(calendar, dict) else None
    people = people if isinstance(people, list) else ()
    called = [str(one.get("name") or "").strip() for one in people if isinstance(one, dict)]
    return [name for name in called if name and "@" not in name]


def names(metadata: dict[str, Any]) -> list[str]:
    """Those who spoke, where the user gave them a name."""

    voices = metadata.get("voices")
    known = voices.values() if isinstance(voices, dict) else ()
    called = [str(one.get("name") or "").strip() for one in known if isinstance(one, dict)]
    return [name for name in called if name]
