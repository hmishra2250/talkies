"""Notes put right by hand on a meeting's page: a line of its write-up at a time
(web/js/writeup-edit.js), and the user's own notes as they are typed (web/js/my-notes.js).

A write-up is one Markdown text (``metadata["summary"]``), and much is read out of it: to-dos,
decisions and whose they are (brief.py), the day one is due (due.py), the moment a line rests on
(proof.py). So a line is changed as a line. Its mark, its box and its place in a list stay, what
the user types can't become something else by accident, and what is kept beside it by a to-do's
words goes along with them:

- ``ticked`` (when it was done) and ``due`` (the day the user set), also for the to-dos under a
  heading that is a person's name. A day set by hand goes when the new words name another one.
- ``reworded``: what a line said when it was written. The moment it rests on is where that was
  said, so long as it is much the same line; "" for one the user wrote.
- ``corrected``: when this last happened. Written up again, the corrections would be lost, so that
  asks first (daemon.write_up_meeting), and ⌘Z has them back (taking_back.py).

A change that would take another line out of the to-dos or decisions is refused.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from . import brief, due, notefile, proof, typed

WORDS_CHARS = 4_000
NOTES_CHARS = 100_000  # as for a meeting being recorded (daemon.MEETING_NOTES_CHARS)
MOST_LINES = 200  # pasted into one
ALIKE = 0.6  # a line changed no more than this is the same line, said better

CHANGED = "Its write-up has changed since: look at the line again"
GONE = "That meeting is no longer in History"
WRITING = "Talkies is writing this meeting up: try again when that’s done"
NOTES_CHANGED = "These notes were changed somewhere else meanwhile"

# Where Python ends a line and the page doesn't: brief.py and proof.py would count differently.
_BREAKS = re.compile(r"[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]|\r(?!\n)")
# What stands before the words of a line, and after them. writeup-edit.js has the same.
_MARK = re.compile(r"\s*(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]?\]\s*)?")
_HEAD = re.compile(r"\s*#{1,6}\s+")
_WHOLE = re.compile(r"(\s*(?:\*\*|__))((?:(?!\*\*|__).)+?)(:?(?:\*\*|__)\s*:?\s*)")
_SAID_OF_IT = re.compile(r"(_)(.+)(_)")  # "_Written from the later part only_"
_BOX = re.compile(r"\[( ?|x|X)\]\s*")
_NUMBER = re.compile(r"(\s*)(\d+)([.)]\s+)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
# At the start of a paragraph these would make something else of it, or of the note on disk.
_MAKES = re.compile(r"(?:#{1,6}\s+|[-*+•>|]\s*|`{3,}|~{3,})+")
_CELL = re.compile(r"(?<!\\)\|")


def split(line: str) -> tuple[str, str, str]:
    """A line of a write-up as its mark, its words, and what closes them."""

    line = line.rstrip()
    for pattern in (_MARK, _HEAD):
        if found := pattern.match(line):
            return line[: found.end()], line[found.end() :], ""
    if found := _WHOLE.fullmatch(line) or _SAID_OF_IT.fullmatch(line):
        return found[1], found[2], found[3]
    return "", line, ""


def _is_heading(line: str) -> bool:
    return bool(_HEAD.match(line) or _WHOLE.fullmatch(line.rstrip()))


def _indent(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def bold_again(words: str, was: str) -> str:
    """The page shows a line without the signs that make a part of it bold: those parts that are
    still there are bold again."""

    if "**" in words:
        return words
    if whole := re.fullmatch(r"\*\*([^*]+)\*\*", was):
        return f"**{words}**" if whole[1] else words
    for part in dict.fromkeys(_BOLD.findall(was)):
        if words.count(part) == 1:
            words = words.replace(part, f"**{part}**")
    return words


def _typed_lines(text: str) -> list[str]:
    """What was typed, a line at a time: a pasted list is several."""

    lines = [" ".join(line.split()) for line in re.split(r"[\r\n]+", text)]
    lines = [line for line in lines if line]
    return [_MARK.sub("", line, count=1) for line in lines] if len(lines) > 1 else lines


def _find(lines: list[str], number: int, was: str) -> int:
    """The line the page meant: at its number, or the only one with its words, should the lines
    above it have changed. A tick meanwhile leaves it the same line."""

    wanted = split(was)[1]
    if 0 <= number < len(lines) and split(lines[number])[1] == wanted and wanted:
        return number
    same = [at for at, line in enumerate(lines) if wanted and split(line)[1] == wanted]
    if len(same) != 1:
        raise ValueError(CHANGED)
    return same[0]


def _said(mark: str, words: str, was: str) -> str:
    """The new words of a line, as they can stand behind its mark."""

    plain = words
    if _HEAD.match(mark) or mark.strip() in {"**", "__"}:
        plain = re.sub(r"^#{1,6}\s+", "", plain).replace("**", "").strip()
    elif mark.strip() not in {"", "_"}:
        plain = re.sub(r"^[-*+•]\s+", "", plain)
        if box := _BOX.match(plain):  # "[ ] call Ana" makes a to-do of a line that was none
            rest = plain[box.end() :]
            if "[" in mark or not rest:
                plain = rest
    elif not was.startswith(">"):
        plain = _MAKES.sub("", plain)
    return bold_again(plain, was)


def _under(lines: list[str], at: int, todos: bool) -> tuple[int, str]:
    """Where a line added under ``at`` goes, and its mark: after what is listed under a line, and
    as the first of a heading's."""

    line = lines[at]
    if line.lstrip().startswith("|"):
        raise ValueError("Add it above or below the table")
    after = next((n for n in range(at + 1, len(lines)) if lines[n].strip()), len(lines))
    mark = _MARK.match(line)
    if mark:
        place = at + 1
        while place < len(lines) and lines[place].strip() and _indent(lines[place]) > _indent(line):
            place += 1
        return place, _BOX.sub("[ ] ", mark[0])
    if after < len(lines) and (first := _MARK.match(lines[after])):
        return after, _BOX.sub("[ ] ", first[0])
    if _is_heading(line):
        return at + 1, "- [ ] " if todos else "- "
    return at + 1, ""


def _numbered(lines: list[str], near: int) -> None:
    """The numbers of the list around ``near``, in order again."""

    near = min(near, len(lines) - 1)
    if near > 0 and not _NUMBER.match(lines[near]):
        near -= 1
    if near < 0 or not (one := _NUMBER.match(lines[near])):
        return
    first = near
    while first and lines[first - 1].strip() and _indent(lines[first - 1]) >= len(one[1]):
        first -= 1
    count = 0
    for at in range(first, len(lines)):
        if not lines[at].strip() or _indent(lines[at]) < len(one[1]):
            break
        if (found := _NUMBER.match(lines[at])) and found[1] == one[1]:
            count = count + 1 if count else int(found[2])
            lines[at] = f"{found[1]}{count}{found[3]}{lines[at][found.end() :]}"


def corrected(
    metadata: dict[str, Any],
    number: int,
    was: str,
    text: str,
    *,
    add: bool = False,
    row: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], int | None]:
    """What changes in ``metadata`` when the line ``number`` of its write-up, which read ``was``,
    now reads ``text``, or with ``add`` gets ``text`` as a line under it; and the number of the
    line that has it, None for one taken out. ValueError, for the user, when it can't be."""

    if len(text) > WORDS_CHARS * (10 if "\n" in text else 1):
        raise ValueError(f"A line can have {WORDS_CHARS:,} letters at most")
    before = _BREAKS.sub(" ", str(metadata.get("summary") or ""))
    lines = before.split("\n")
    at = _find(lines, number, was)
    said = _typed_lines(text)[:MOST_LINES]
    new: list[str] = [*lines]
    origins: list[int | None] = list(range(len(lines)))  # which line of ``before`` each one is

    def insert(place: int, mark: str, words: list[str]) -> None:
        some = [mark + _said(mark, one, "") for one in words]
        if not mark:  # paragraphs, each by itself
            some = [line for one in some for line in ("", one)]
        new[place:place] = some
        origins[place:place] = [None] * len(some)

    todos = {n for n, _text, _done in brief.actions(before)}
    line = lines[at]
    ending = "\r" if line.endswith("\r") else ""
    shown: int | None = at
    if add:
        if not said:
            raise ValueError("There is nothing to add")
        place, mark = _under(lines, at, _holds_todos(before, at))
        insert(place, mark, said)
        shown = place if mark else place + 1
    elif not said:
        if _is_heading(line) and _has_lines(lines, at):
            raise ValueError("Take out the lines under it first: they would go to the one above")
        del new[at], origins[at]
        shown = None
        # A paragraph leaves one empty line behind, not two.
        if 0 < at < len(new) and not new[at].strip() and not new[at - 1].strip():
            del new[at], origins[at]
    else:
        mark, words, close = split(line)
        if line.lstrip().startswith("|"):
            if len(said) > 1 or len(_CELL.findall(said[0])) != len(_CELL.findall(line)):
                raise ValueError("Leave the | between the columns as they are")
            new[at] = said[0]
        else:
            one = _said(mark, said[0], words)
            if not one:
                raise ValueError("There are no words in it")
            new[at] = f"{mark}{one}{close}"
        new[at] += ending
        if len(said) > 1:
            place, mark = _under(new, at, at in todos or _holds_todos(before, at))
            insert(place, mark, said[1:])
    _numbered(new, at)
    summary = "\n".join(new)
    _nothing_lost(before, summary, origins, at)
    changes: dict[str, Any] = {"summary": summary}
    if summary == str(metadata.get("summary") or ""):
        return {}, shown
    changes |= _beside(metadata, before, summary, origins, row or {})
    changes[proof.REWORDED] = _reworded(metadata, before, summary, origins, at)
    changes["corrected"] = (now or datetime.now()).astimezone().isoformat(timespec="seconds")
    return changes, shown


def _has_lines(lines: list[str], at: int) -> bool:
    after = next((line for line in lines[at + 1 :] if line.strip()), "")
    return bool(after) and not _is_heading(after)


def _holds_todos(summary: str, at: int) -> bool:
    """Whether a line added under the heading ``at`` is a to-do there."""

    lines = summary.split("\n")
    heading = brief._heading(lines[at])
    return bool(heading and brief._kind(heading[0]) in {"actions", "both"})


def _kinds(summary: str) -> dict[int, str]:
    """The to-dos and decisions among its lines."""

    found = {
        n: "decisions" for n, kind, _text, _done in brief._items(summary) if kind == "decisions"
    }
    return found | {n: "actions" for n, _text, _done in brief.actions(summary)}


def _nothing_lost(before: str, after: str, origins: list[int | None], at: int) -> None:
    """A heading given another name, or a line that reads as one now, must not make other to-dos
    or decisions into something else."""

    was, now = _kinds(before), _kinds(after)
    for place, origin in enumerate(origins):
        kind = was.get(origin) if origin is not None else None
        if kind is None or origin == at or now.get(place) == kind:
            continue
        what = "to-dos" if kind == "actions" else "decisions"
        name = "“To-dos”" if kind == "actions" else "“Decisions”"
        raise ValueError(f"The lines under it would no longer be {what}. Call it {name}, say")


def _beside(
    metadata: dict[str, Any],
    before: str,
    after: str,
    origins: list[int | None],
    row: dict[str, Any],
) -> dict[str, Any]:
    """``ticked``, ``ticked_by`` and ``due`` by the words the to-dos have now."""

    was = {n: text for n, text, _done in brief.actions(before)}
    now = {n: text for n, text, _done in brief.actions(after)}
    places = {origin: place for place, origin in enumerate(origins) if origin is not None}
    there, here = set(was.values()), set(now.values())
    pairs = [(text, now.get(places.get(n, -1))) for n, text in was.items()]
    out: dict[str, Any] = {}
    for key in ("ticked", "ticked_by", "due"):
        kept = metadata.get(key)
        if not isinstance(kept, dict):
            continue
        # Not those of a to-do an earlier write-up had, which a new one now has the words of.
        entries = {
            text: value
            for text, value in kept.items()
            if text in here & there or text not in here | there
        }
        for old, new in pairs:
            if new is None or new == old or old not in kept or new in there:
                continue
            if key == "due" and _names_another_day(old, new, row):
                continue
            entries.setdefault(new, kept[old])
        if entries != kept:
            out[key] = entries
    return out


def _names_another_day(old: str, new: str, row: dict[str, Any]) -> bool:
    said = due.of(new, row, {})[0]
    return said is not None and said != due.of(old, row, {})[0]


def _reworded(
    metadata: dict[str, Any],
    before: str,
    after: str,
    origins: list[int | None],
    at: int,
) -> dict[str, str]:
    """What each line that isn't as it was written first said."""

    kept = proof.first_words(metadata)
    was = [_words(one) for one in proof.lines(before) if one.line == at]
    out: dict[str, str] = {}
    for one in proof.lines(after):
        words = _words(one)
        if origins[one.line] not in (None, at):
            if words in kept:
                out[words] = kept[words]
            continue
        if words in was:  # another sentence of the paragraph
            if words in kept:
                out[words] = kept[words]
            continue
        nearest = max(was, key=lambda old: _alike(old, words), default="")
        first = kept.get(nearest, nearest) if origins[one.line] == at else ""
        if first and _alike(first, words) < ALIKE:
            first = ""
        if first != words:
            out[words] = first
    return out


def _words(one: proof.Written) -> str:
    return (one.item or one.raw).strip()


def _alike(one: str, other: str) -> float:
    return SequenceMatcher(None, one.casefold(), other.casefold(), autojunk=False).ratio()


# The window's commands ----------------------------------------------------------------------------


def _row(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    row = service.store.get(int(request.get("id") or 0))
    if row is None or row.get("mode") not in {"meeting", "note"}:
        raise ValueError(GONE)
    return row


def _change(
    service: Any,
    row: dict[str, Any],
    change: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    since: str = "",
) -> tuple[dict[str, Any], str]:
    """The metadata after ``change``, and the key ⌘Z puts it back with."""

    ident = int(row["id"])
    found = service.store.rework_metadata(ident, change)
    if found is None:
        raise ValueError(GONE)
    before, after = found
    return after, service.replaced.keep_notes(ident, before, after, since=since)


def correct(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """A line of a write-up as the user wants it: {"id", "line", "was", "text"}, and "add" for one
    under it. An empty text takes it out."""

    ident = int(request.get("id") or 0)
    number, was = int(request.get("line") or 0), str(request.get("was") or "")
    shown: int | None = None

    def change(metadata: dict[str, Any]) -> dict[str, Any]:
        nonlocal shown
        changes, shown = corrected(
            metadata, number, was, str(request.get("text") or ""), add=request.get("add") is True,
            row=row,
        )  # fmt: skip
        return changes

    # Under the lock a write-up begins with: one that began in between would lose the correction.
    with service._writing_lock:
        row = _row(service, request)
        if ident in service._writing_up:
            raise ValueError(WRITING)
        _after, key = _change(service, row, change)
    note_error = service._sync_note(ident)
    return {
        "ok": True,
        "undo": key,
        "line": shown,
        **({"note_error": note_error} if note_error else {}),
    }


def write_mine(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """The user's own notes, typed after the meeting: {"id", "text", "was"}. ``since``: the key of
    the last time they were saved from this field, as ⌘Z takes back all that was typed there."""

    text = str(request.get("text") or "")
    if len(text) > NOTES_CHARS:
        raise ValueError(f"Notes can have {NOTES_CHARS:,} letters at most; these were not saved")
    row = _row(service, request)

    def change(metadata: dict[str, Any]) -> dict[str, Any]:
        if metadata.get("redacted") != request.get("redacted"):
            raise ValueError("Words were removed from this meeting. Reopen it before adding notes")
        there = str(metadata.get("notes") or "")
        if "was" in request and str(request["was"] or "").strip() != there.strip():
            raise ValueError(NOTES_CHANGED)
        if text == there:
            return {}
        # When each line was typed is known of those typed during the meeting only.
        times = typed.timed(there, metadata.get(typed.KEPT), text, None)
        return {
            **notefile.summary_before_change(row, metadata),
            "notes": text,
            typed.KEPT: times if typed.known(times) else None,
        }

    before = str(json.loads(str(row.get("metadata_json") or "{}")).get("notes") or "")
    _after, key = _change(service, row, change, since=str(request.get("since") or ""))
    note_error = service.sync_my_notes(int(row["id"]), before)
    return {"ok": True, "undo": key, **({"note_error": note_error} if note_error else {})}


def rewritten(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """The key to the write-up a meeting had before it was written up again just now, once."""

    return {"ok": True, "undo": service.rewritten.pop(int(request.get("id") or 0), "")}


READS: dict[str, str] = {}
WRITES = {
    "/api/notes/line": ("correct_line", ("id", "line", "was", "text", "add")),
    "/api/notes/mine": ("write_my_notes", ("id", "text", "was", "since", "redacted")),
    "/api/notes/rewritten": ("rewritten_notes", ("id",)),
}
LIMITS = {"/api/notes/mine": 1_400_000}
COMMANDS = {
    "correct_line": correct,
    "write_my_notes": write_mine,
    "rewritten_notes": rewritten,
}
