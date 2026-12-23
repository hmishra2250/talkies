"""Where a search in History found its words, so that a row can show why it is listed.

A row otherwise shows how its text begins, and in a meeting of an hour the match can be anywhere.
Looked for where a reader would first see it: the title, the people, the notes written up from it,
the user's own notes, then what was said. ``passage`` is the words around the match in three parts,
the second being the match as written; ``at`` is where opening the item brings the reader, as a
citation in Ask does.
"""

from __future__ import annotations

from typing import Any

from .fold import fold, fold_find, plain_lines
from .passages import Line, meeting_lines

# About two lines of a row. Few of them come before the match, or a narrow list would cut it off.
PASSAGE_CHARS = 100
BEFORE_CHARS = 36


def found(item: dict[str, Any], query: str) -> dict[str, Any] | None:
    """``item``: as the window gets it (dashboard.py). None if the query is nowhere in it."""

    query = " ".join(query.split())
    needle = fold(query)
    if not needle:
        return None
    metadata = item["metadata"]
    if item["mode"] == "meeting":
        title = _title(metadata)
        if spot := fold_find(title, query):
            return {"where": "title", "passage": _parts(title, *spot)}
        for name in _names(metadata):
            if spot := fold_find(name, query):
                lines = _timed(item)
                spoke = next((line for line in lines if line.speaker == name), None)
                return {"where": "name", "passage": _parts(name, *spot), **_at(spoke)}
    for where, notes in (("notes", metadata.get("summary")), ("mine", metadata.get("notes"))):
        for line in plain_lines(notes):
            if needle in fold(line) and (spot := fold_find(line, query)):
                at = {"kind": "notes", "quote": line}
                return {"where": where, "passage": around(line, *spot), "at": at}
    return _said(item, query, needle)


def _said(item: dict[str, Any], query: str, needle: str) -> dict[str, Any] | None:
    lines = _timed(item)
    for index, line in enumerate(lines):
        if needle not in fold(line.text):
            # Begun in one line and ended in the next, by the same person.
            after = lines[index + 1] if index + 1 < len(lines) else None
            if " " not in needle or after is None or after.speaker != line.speaker:
                continue
            line = Line(f"{line.text} {after.text}", "said", line.start, after.end, line.speaker)
            if needle not in fold(line.text) or needle in fold(after.text):
                continue
        if spot := fold_find(line.text, query):
            return {"where": "words", "passage": around(line.text, *spot), **_at(line)}
    if passage := _in_text(item["text"], query, needle):
        # In a meeting with times only what stands before the words is left: "Them", "12:40".
        at = {} if lines else {"at": {"kind": "text", "quote": passage[1]}}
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


def _timed(item: dict[str, Any]) -> list[Line]:
    """A meeting's lines as the window marks them, or none if it shows the text alone."""

    if item["mode"] != "meeting" or item["edited"]:
        return []
    lines = meeting_lines({}, item["metadata"])
    return [line for line in lines if line.start is not None]


def _at(line: Line | None) -> dict[str, Any]:
    if line is None:
        return {}
    at = {"kind": "said", "start": line.start, "end": line.end, "speaker": line.speaker}
    return {"at": at}


def _title(metadata: dict[str, Any]) -> str:
    calendar = metadata.get("calendar")
    event = calendar.get("title") if isinstance(calendar, dict) else ""
    return " ".join(str(metadata.get("title") or event or "").split())


def _names(metadata: dict[str, Any]) -> list[str]:
    voices = metadata.get("voices")
    known = voices.values() if isinstance(voices, dict) else ()
    names = [str(one.get("name") or "").strip() for one in known if isinstance(one, dict)]
    return [name for name in names if name]
