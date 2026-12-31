"""A brief before a meeting: what Talkies already knows from earlier meetings like it.

Built on this computer from the history database, with no model: earlier meetings with the same
calendar event (a recurring series), the same title, or the same people (invited, or named as
voices in the Speakers list), newest first; and the decisions and open action items in their
write-ups (the Markdown the write-up templates ask for: **Decisions**, **Action items** as a
"- [ ]" checklist, **Next steps**, **Commitments**; and what models make of that: a table, a
sentence, a heading per person). An action item ticked "- [x]" in the write-up is done and left
out. Private meetings are left out, as from Ask about your meetings.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

from . import notefile

MAX_MEETINGS = 3
MAX_DECISIONS = 6
MAX_ACTIONS = 8
# Sharing one person with a big meeting (an all-hands) says little about it.
SMALL_MEETING = 6
YOURSELF_MEETINGS, YOURSELF_SHARE = 3, 0.8

# The headings of the sections, without their numbers and what is in brackets (_kind).
_WHOSE = r"(?: (?:for|by|per) .+| (?:from|in|at|during) (?:the|this|today['’]s) .+)?"
_DECISIONS = re.compile(
    r"(?:(?:the|key|main|major|final|important|formal|new|our|summary of|list of) )*"
    r"(?:decisions?|agreements?|resolutions?)(?: (?:we )?(?:made|taken|reached|agreed|log))?"
    rf"(?: (?:on|about) .+)?{_WHOSE}"
    r"|(?:(?:what|things|points) )?(?:(?:that|we|we['’]ve|the team|was|were|have|has|been) )*"
    r"(?:decided|agreed)(?: (?:on|upon))?"
)
_ACTIONS = re.compile(
    r"(?:(?:the|key|main|open|new|our|your|my|immediate|outstanding|remaining|agreed|assigned"
    r"|summary of|list of|\w+['’]s) )*"
    r"(?:action (?:items?|points?|plan|list)|actions?|next (?:steps?|actions?)|follow[- ]?ups?"
    r"|to[- ]?dos?|tasks?|commitments?|assignments?|deliverables?)"
    rf"(?: (?:items?|actions?|tasks?|list|assigned|agreed|(?:we )?made))?{_WHOSE}"
    r"|who does what"
)
# Those of other sections. Any other heading under decisions or to-dos is a topic or a person
# among them: one too many is better than one lost.
_OTHERS = re.compile(
    r"(?:(?:the|key|main|open|general|other|additional|further|important|unresolved|pending"
    r"|outstanding|remaining|potential|possible|meeting|call|discussion|customer|more"
    r"|follow-?up) )*"
    r"(?:summary|overview|recap|tl;?dr|discussions?|topics?|points?|notes?|questions?|answers?"
    r"|risks?|concerns?|blockers?|issues?|problems?|background|context|agenda|attendees"
    r"|participants|highlights?|take-?aways?|feedback|strengths?|weaknesses|objections?|needs"
    r"|updates?|status|progress|conclusions?|insights?|themes?|observations?|quotes?"
    r"|parking lot|ideas?|suggestions?|items?|information|details|transcript|appendix|sentiment"
    r"|next (?:meeting|call)|decisions?)"
    r"(?: (?:asked|raised|discussed|covered|given|noted|notes?|points?|updates?|summary|needed"
    r"|pending|required|to (?:be )?(?:make|made|take|taken)))?(?: (?:on|about|of|for|from) .+)?"
    r"|(?:previous|past|earlier|completed|closed) (?:action|decision|task|to-?do|follow|meeting).*"
    r"|others?|misc(?:ellaneous)?|undecided|not (?:yet )?(?:decided|agreed|discussed)"
    r"|the next part of the call, written up by itself"  # joining.NEXT_WRITE_UP
)
# The heading joining.py puts over "- [ ]" lines that had none: only such lines are its items.
CHECKLIST = "To-dos (checklist)"
# "None noted", "No decisions were made", "There were no action items": not an item. "No deploys
# on Fridays" and "None of the old keys may be used" are, so all of the line has to say it.
_THINGS = (
    r"(?:(?:formal|explicit|specific|clear|firm|final|new|further|major|concrete|open|other"
    r"|outstanding|additional|particular|key|real|immediate) )*"
    r"(?:decisions?|agreements?|action (?:items?|points?)|actions?|tasks?|to[- ]?dos?"
    r"|next steps?|follow[- ]?ups?|commitments?|assignments?|items?)"
)
_FOUND = (
    r"(?:made|taken|noted|recorded|stated|discussed|decided|assigned|identified|mentioned"
    r"|reached|agreed(?: (?:on|upon|to))?|captured|given|set|raised|found|reported|specified"
    r"|listed|named|defined|finali[sz]ed|needed|required|confirmed|documented|established"
    r"|applicable|provided)"
)
_HOW = r"(?:explicitly|formally|clearly|specifically|actually|really|yet|so far)"
_NOTHING = re.compile(
    r"n/?a|nil|no"
    r"|(?:the \w+|we|they|there) (?:did|do|does|was|were|is|are)(?: not|n['’]t)(?: \w+)? any"
    rf" {_THINGS}(?: (?:or|and) {_THINGS})*(?: {_FOUND})?"
    r"|(?:there (?:were|are|was|is) |(?:we|they|the \w+) (?:made|took|reached|had|recorded) )?"
    rf"(?:none|nothing|not|no {_THINGS}(?:(?: or | and |/|, )(?:no )?{_THINGS})*)"
    r"(?: (?:were|was|are|is|have|has|had|been|could be))*"
    rf"(?: {_HOW})*(?: {_FOUND}|(?: to (?:report|note|add|record)))?(?: {_HOW})*"
    r"(?: (?:in|during|at|from|on|for|as of) (?:(?:the|this|that|today['’]s|our) )?"
    r"(?:(?:provided|given|whole|entire) )?(?:meeting|call|transcript|session|discussion"
    r"|conversation|recording|notes|time|point|now|today))?"
    # "No decisions were made about the price": whatever follows, none was.
    rf"|no {_THINGS} (?:were|was|have been|has been)(?: {_HOW})* {_FOUND}"
    r"(?: (?!(?:and|but|so|until|unless|before|while)\b)[^\s,;.:–—]+)*"
)
# What may follow it in the same line and is something after all.
_AFTER_ALL = re.compile(
    r"\b(?:but|except|however|although|though|will|should|must|needs?|to|agreed|decided)\b|['’]ll\b"
)
# A sentence that only leads to the list below it, or that the model says to its reader.
_LEADS_TO = re.compile(
    r"\b(?:following|below|these|decisions?|action items?|tasks?|next steps?|follow-ups?)\b", re.I
)
_TO_THE_READER = re.compile(
    r"(?:let me know|would you like|if you(?:['’]d| would| want| need)|feel free|i hope)\b", re.I
)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(.*)$")
_CHECKBOX = re.compile(r"^\[( ?|x|X)\]\s*(.*)$")
_BOLD_LINE = re.compile(r"(\*\*|__)(?:(?!\1).)+\1\s*(?:\([^)]*\))?\s*:?")
# What makes words bold, but not the "__" of a name in code: "__init__", "user__id".
_BOLD_MARKS = re.compile(r"\*\*|((?<!\w)__[a-z][a-z0-9_]*__(?!\w)|\w__\w)|__")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
_CELLS = re.compile(r"(?<!\\)\|")
_OWNER_COLUMN = re.compile(
    r"(?:(?:task|action) )?owners?|who|assignees?|assigned(?: to)?|person|name|responsible.*"
)
_DUE_COLUMN = re.compile(r"by|by when|when|due(?: date| by)?|deadline|date|target(?: date)?|eta")
_DONE = {"done", "complete", "completed", "closed", "finished", "✅", "✓", "✔"}


def normalise_title(title: str) -> str:
    """A title as compared: case, punctuation, dates and numbers ("#12", "Dec 7") left out."""

    text = title.casefold()
    text = re.sub(
        r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*\d{1,2}\b",
        " ",
        text,
    )
    text = re.sub(r"[\d#/.:-]+", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def _heading(line: str) -> tuple[str, str, int] | None:
    """(label, the rest of the line, how deep) for "## Decisions", "**Decisions:** ...",
    "Decisions:": as many as its "#", or 7 for the others, which are below all of those."""

    text = line.strip()
    marks = len(text) - len(text.lstrip("#"))
    text = text.lstrip("#").strip()
    whole = marks > 0 or _BOLD_LINE.fullmatch(text) is not None
    bold = text.startswith(("**", "__"))
    text = re.sub(r"^(\*\*|__)(.+?)(\*\*|__)", r"\2", text)
    label, colon, rest = text.partition(":")
    label = label.strip().strip("*_").strip()
    if not whole and not (colon and (bold or len(label) <= 40)) and not (bold and _kind(label)):
        return None
    return label, rest.strip().strip("*_").strip(), marks or 7


def _kind(label: str) -> str | None:
    """The section type, or None for a possible topic or person within a section."""

    label = re.sub(r"^[^\w(]*(?:\d+[.)]\s*)?[^\w(]*", "", label.casefold())
    label = re.sub(r"\s*\([^)]*\)$", "", label).strip(" *_.")
    # A model may put a checkbox on an uncertain quote. Keep it out of the fallback
    # that treats ungrouped checkboxes as tasks when there is no Action items section.
    if label in {"check recording", "check the recording"}:
        return "review"
    parts = [label, *re.split(r"\s*(?:[&+/,]|\band\b)\s*", label)]
    decisions = any(_DECISIONS.fullmatch(part) for part in parts)
    actions = any(_ACTIONS.fullmatch(part) for part in parts)
    if decisions or actions:
        return "both" if decisions and actions else "decisions" if decisions else "actions"
    if _OTHERS.fullmatch(label) or all(_OTHERS.fullmatch(part) for part in parts[1:]):
        return "others"
    return None


def is_name(text: str) -> bool:
    """Whether it may be who an item is for ("Ben", "You", "Ana Lopez and Ben"), not one itself."""

    words = re.sub(r"\([^)]*\)", "", text).split()
    return 0 < len(words) <= 5 and all(
        word[0].isupper() or word in {"and", "&", "+", "/", "the", "team"} for word in words
    )


def _clean(item: str) -> str:
    item = _BOLD_MARKS.sub(lambda found: found.group(1) or "", item)
    return " ".join(item.split())


def _is_nothing(text: str) -> bool:
    """Whether an item only says that there is none: "None", "(none)", "–", "Ben: none"."""

    label, colon, rest = text.partition(":")
    if colon and rest.strip() and is_name(label):
        text = rest
    text = text.casefold().strip(" .!*_()[]\"'“”–—-")
    if not re.search(r"\w", text) or _NOTHING.fullmatch(text):
        return True
    first, *more = re.split(r"\s*(?:[.,;:(]|\s[–—-]\s|—)\s*", text, maxsplit=1)
    return bool(more and _NOTHING.fullmatch(first) and not _AFTER_ALL.search(more[0]))


def _cells(row: str) -> list[str]:
    return [_clean(cell) for cell in _CELLS.split(row.strip().removeprefix("|").removesuffix("|"))]


def _row(columns: list[str], line: str) -> tuple[str, bool | None]:
    """A table's row as an item, "owner: task, by when", and whether it is ticked."""

    done, owner, due, texts = None, "", "", []
    cells = _cells(line)
    status = cells[columns.index("status")] if "status" in columns[: len(cells)] else ""
    if status:
        done = status.casefold() in _DONE
    if box := _CHECKBOX.match(cells[0]):  # where tick puts it
        done, cells[0] = box.group(1) in {"x", "X"}, box.group(2)
    for column, cell in zip(columns, cells, strict=False):
        if _is_nothing(cell) or column in {"#", "no", "no.", "id", "status"}:
            continue
        if _OWNER_COLUMN.fullmatch(column):
            owner = cell
        elif _DUE_COLUMN.fullmatch(column):
            due = cell if cell.casefold().startswith("by ") else f"by {cell}"
        else:
            texts.append(cell)
    if not texts:
        return "", done
    text = ", ".join([*texts, due] if due else texts)
    return f"{owner}: {text}" if owner else text, done


def _items(summary: str) -> Iterator[tuple[int, str | None, str, bool | None]]:
    """The items of a write-up, in order: (line number, section type, text, checkbox state).

    The type is "decisions", "actions", "review", or None for any other section.
    Checkbox state is None for a line without a checkbox.

    A section goes on under a heading that may be a topic or a person in it, and ends at one that
    is a section's own: by its name (_kind), or a "#" heading no deeper than the section's unless
    it comes straight after it. After a checklist only "- [ ]" lines count under such a heading,
    and those of to-dos under any that isn't another section's.
    The topic or person goes before the item's text, as does a bullet's that only names whose the
    ones under it are.
    """

    lines = summary.splitlines()
    kind: str | None = None  # of the section
    level = block = 0  # how deep its heading is; the first line under the last heading
    empty = checklist = False  # nothing in it so far; what has no box is no item of it
    owners: list[tuple[int, str]] = []  # the headings inside it, (how deep, the label)
    parents: list[tuple[int, str]] = []  # the bullets that name whose the ones under them are
    alone: tuple[int, str] | None = None  # a bold line with nothing under it so far
    columns: list[str] = []  # of the table being read
    in_bullet = listed = False  # the last item was in one; the section's heading is
    within = -1  # how far in that heading is, if the section is the bullets under it

    def item(text: str, done: bool | None) -> tuple[str | None, str]:
        found = kind
        if kind == "both":
            found = "decisions" if done is None else "actions"
        if checklist and done is None:
            found = None
        whose = [label for _depth, label in (*owners, *parents)]
        label, colon, _rest = text.partition(":")
        if found == "actions" and colon and is_name(label):
            whose = []  # it says so itself
        if whose and text.casefold().startswith(whose[-1].casefold()):
            whose.pop()
        return found, ": ".join([*whose, text])

    for number, line in enumerate([*lines, "#"]):  # the last: what ends the last section
        if not line.strip():
            columns = []
            continue
        follows = next((later for later in lines[number + 1 :] if later.strip()), "")
        indent = _indent(line)
        bullet = _BULLET.match(line)
        text, done = bullet.group(1).strip() if bullet else line.strip(), None
        box = _CHECKBOX.match(text)
        if box:
            done, text = box.group(1) in {"x", "X"}, box.group(2)
        row = bullet is None and "|" in line and (columns or _TABLE_RULE.fullmatch(follows))
        heading = None
        numbered = line.strip()[0].isdigit()
        if bullet and box is None and (kind is None or listed or numbered):
            heading = _listed_heading(line, text, follows)
        elif not (bullet or box or row):
            heading = _heading(line)
        if heading is not None and _is_nothing(heading[0]) and number < len(lines):
            alone, empty = None, False
            continue
        if heading is not None:
            label, rest, depth = heading
            named = _kind(label)
            if in_bullet and indent and bullet is None and named is None:
                continue  # more of the bullet above
            if alone:
                yield alone[0], *item(alone[1], None), None
            alone, parents, columns, in_bullet = None, [], [], False
            within = indent if bullet and _indent(follows) > indent else -1
            ends = depth <= level and depth < 7 and not empty
            if named or kind is None or (ends and kind != "actions"):
                kind, level, block = None if named == "others" else named, depth, number + 1
                empty, listed, checklist = True, bullet is not None, label == CHECKLIST
                whose = re.fullmatch(r"(\w+)['’]s .+|.+? for (.+)", label)
                name = (whose[1] or whose[2]) if whose else ""
                owners = [(0, name)] if is_name(name) else []
                rest = _clean(rest)
                if kind is not None and rest and not _is_nothing(rest):
                    yield number, *item(rest, None), None
                continue
            checklist = checklist or ends or (not owners and _is_checklist(lines[block:number]))
            owners = [owner for owner in owners if owner[0] < depth]
            if depth < 7 and empty:
                level = min(level, depth - 1)
            if not rest:
                empty, block = False, number + 1
                bold = _BOLD_LINE.fullmatch(text) is not None
                if bold or depth < 7 or len(label.split()) <= 3:  # not "Here is what we agreed:"
                    owners.append((depth, label))
                if bold and ":" not in text and not is_name(label):
                    owners.pop()
                    alone = number, label
                continue
        if bullet is not None:
            in_bullet = True
            if indent <= within:
                kind, within = None, -1
            parents = [parent for parent in parents if parent[0] < indent]
        elif box is None and (kind is None or (in_bullet and indent)):
            continue  # a sentence in another section, or more of the bullet above
        else:
            in_bullet, parents = False, []
        if row:
            if not columns:
                columns = [cell.casefold() for cell in _cells(line)]
                continue
            if _TABLE_RULE.fullmatch(line):
                continue
            text, done = _row(columns, line)
        elif bullet is None and box is None and _only_said(text, follows, lines[block:]):
            continue
        text = _clean(text)
        if alone:  # what is under it is about it
            owners.append((7, alone[1]))
        alone, empty = None, False
        if _is_nothing(text):
            continue
        if kind and bullet and _indent(follows) > indent and _BULLET.match(follows):
            name = text.rstrip(": ")
            if name and (text.endswith(":") or (box is None and is_name(name))):
                parents.append((indent, name))
                continue
        yield number, *item(text, done), done


def _indent(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def _listed_heading(line: str, text: str, follows: str) -> tuple[str, str, int] | None:
    """The heading of a section in a bullet: "2. Decisions", "- **Decisions**", "- Decisions:"."""

    label = _clean(text).rstrip(": ")
    # "1. Follow up" among others is an item.
    alone = line.strip()[0].isdigit() and not follows.strip()[:1].isdigit()
    marked = alone or text.endswith(":") or _BOLD_LINE.fullmatch(text)
    return (label, "", 7) if marked and _kind(label) else None


def _is_checklist(lines: list[str]) -> bool:
    """Whether the bullets up to the next heading all have a box, not only those ticked since: a
    ticked bullet has one too (tick)."""

    boxes = []
    for line in lines:
        bullet = _BULLET.match(line)
        if bullet is None and (line.startswith("#") or _BOLD_LINE.fullmatch(line.strip())):
            break
        if bullet and (not boxes or _indent(line) <= boxes[0][0]):
            box = _CHECKBOX.match(bullet.group(1).strip())
            boxes.append((_indent(line), box.group(1) if box else None))
    marks = [mark for _indented, mark in boxes]
    return None not in marks and any(mark not in {"x", "X"} for mark in marks)


def _only_said(text: str, follows: str, block: list[str]) -> bool:
    """Whether a sentence in a section is no item: it leads to the list below it, stands beside
    a checklist, is quoted, or is said to the reader."""

    if text.endswith(":") or text.startswith((">", "```")) or _TO_THE_READER.match(text):
        return True
    return bool(_BULLET.match(follows) and _LEADS_TO.search(text)) or _is_checklist(block)


def _actions(items: list[tuple[int, str | None, str, bool | None]]) -> list[tuple[int, str, bool]]:
    """The action items among ``_items``: those under a heading for them, or without one, any
    checklist line that isn't under Decisions."""

    under = [(number, text, bool(done)) for number, kind, text, done in items if kind == "actions"]
    return under or [
        (number, text, done)
        for number, kind, text, done in items
        if kind is None and done is not None
    ]


def actions(summary: str) -> list[tuple[int, str, bool]]:
    """The action items of a write-up, as ``sections`` has them, each with its line's number."""

    return _actions(list(_items(summary)))


def sections(summary: str) -> dict[str, list[tuple[str, bool]]]:
    """Decisions and action items in a write-up: {"decisions": [(text, done)], "actions": ...}.

    A heading is a Markdown heading, a bold line ("**Decisions**"), or a label line
    ("Decisions:"); the items are the bullets, table rows and sentences under it until the next
    section (_items). With no action items heading, ungrouped checklist lines count as tasks.
    """

    items = list(_items(summary))
    return {
        "decisions": [(text, bool(done)) for _n, kind, text, done in items if kind == "decisions"],
        "actions": [(text, done) for _n, text, done in _actions(items)],
    }


def tick(summary: str, text: str, done: bool = True) -> str | None:
    """The write-up with the action item ``text`` ticked, or unticked: "- [ ] Ana: send it"
    becomes "- [x] Ana: send it", and a plain bullet gains a box. So does a sentence, at its
    start, and a table's row, in its first cell. None when no line says it any more (the meeting
    was written up again since), or only the heading's own does."""

    lines = summary.splitlines(keepends=True)
    for number, item, _done in _actions(list(_items(summary))):
        line = lines[number].rstrip("\r\n")
        found = _BULLET.match(line) or re.match(r"\s*\|?\s*(.*)$", line)
        if found is None or item.casefold() != text.casefold():
            continue
        box = _CHECKBOX.match(found.group(1).strip())
        body = box.group(2) if box else found.group(1).strip()
        heading = None if box or _BULLET.match(line) else _heading(line)
        if heading and _kind(heading[0]):
            continue
        head, tail = lines[number][: found.start(1)], lines[number][found.end(1) :]
        lines[number] = f"{head}[{'x' if done else ' '}] {body}{tail}"
        return "".join(lines)
    return None


def people_of(metadata: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(emails, names) of the people in a meeting: invited, and named as voices."""

    calendar = metadata.get("calendar") or {}
    emails = {
        str(person.get("email") or "").casefold()
        for person in calendar.get("attendees") or []
        if person.get("email")
    }
    names = {
        " ".join(str(person.get("name") or "").split()).casefold()
        for person in calendar.get("attendees") or []
    }
    names |= {
        " ".join(str(voice.get("name") or "").split()).casefold()
        for voice in (metadata.get("voices") or {}).values()
        if isinstance(voice, dict)
    }
    return emails - {""}, names - {""}


def _shared(event: dict[str, Any], metadata: dict[str, Any]) -> list[str]:
    """The event's people who were in the meeting too, by address, full name or first name."""

    emails, names = people_of(metadata)
    firsts = {name.split()[0] for name in names if name}
    shared = []
    for person in event.get("attendees") or []:
        name = " ".join(str(person.get("name") or "").split())
        email = str(person.get("email") or "").casefold()
        key = name.casefold()
        if (email and email in emails) or (key and key in names):
            shared.append(name or email)
        elif key and key.split()[0] in names and key.split()[0] in firsts:
            shared.append(name)  # named "Ana" in an earlier meeting's Speakers list
    return shared


def _your_addresses(rows: list[dict[str, Any]]) -> set[str]:
    """The user's own address, guessed when the calendar doesn't say: on nearly every invitation.

    Needs at least three earlier meetings from the calendar with addresses, and exactly one
    address on nearly all of them (a weekly team meeting can put several there); else nothing.
    """

    counts: Counter[str] = Counter()
    meetings = 0
    for row in rows:
        attendees = (_metadata(row).get("calendar") or {}).get("attendees") or []
        emails = {str(p.get("email") or "").casefold() for p in attendees if p.get("email")}
        if emails:
            meetings += 1
            counts.update(emails)
    if meetings < YOURSELF_MEETINGS:
        return set()
    found = {email for email, seen in counts.items() if seen >= YOURSELF_SHARE * meetings}
    return found if len(found) == 1 else set()


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def build(
    event: dict[str, Any],
    rows: Iterable[dict[str, Any]],
    *,
    exclude: Iterable[int] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    """The brief for ``event`` (a meeting's calendar entry, calendars.as_meta) from past meetings.

    ``rows`` are history rows (store.search); meetings in ``exclude`` (the one being recorded),
    private ones and ones not yet saved are left out.
    """

    skip = set(exclude)
    rows = list(rows)
    title = normalise_title(str(event.get("title") or ""))
    uid = str(event.get("uid") or "")
    yourself = set() if event.get("self_known") else _your_addresses(rows)
    event = {
        **event,
        "attendees": [
            person
            for person in event.get("attendees") or []
            if str(person.get("email") or "").casefold() not in yourself
        ],
    }
    invited = len(event["attendees"])
    # One person in common is enough for a small meeting only when the user can't be that
    # person: an .ics lists the user among the invitees without saying which one.
    one_will_do = bool(event.get("self_known") or yourself) and invited <= SMALL_MEETING
    scored: list[tuple[int, str, dict[str, Any], dict[str, Any], str]] = []
    for row in rows:
        if row.get("mode") != "meeting" or row.get("status") == "cancelled":
            continue
        if int(row.get("id") or 0) in skip:
            continue
        metadata = _metadata(row)
        if metadata.get("private"):
            continue
        created = str(row.get("created_at") or "")
        if now is not None and created and created > now.isoformat():
            continue
        calendar = metadata.get("calendar") or {}
        score, why = 0, ""
        if uid and calendar.get("uid") == uid:
            score, why = 5, "Same meeting"
        elif title and normalise_title(str(calendar.get("title") or "")) == title:
            score, why = 3, "Same name"
        shared = _shared(event, metadata)
        if shared and (score or one_will_do or len(shared) >= 2):
            score += 1 + len(shared)
            why = why or "With " + _names(shared)
        if score:
            scored.append((score, created, row, metadata, why))
    scored.sort(key=lambda item: (item[0] >= 3, item[1], item[0]), reverse=True)
    meetings: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    for _score, created, row, metadata, why in scored[:MAX_MEETINGS]:
        summary = str(metadata.get("summary") or "")
        parts = sections(summary) if summary else {"decisions": [], "actions": []}
        meeting_id = int(row.get("id") or 0)
        open_items = [text for text, done in parts["actions"] if not done]
        meetings.append(
            {
                "id": meeting_id,
                "created_at": created,
                "title": str((metadata.get("calendar") or {}).get("title") or "")
                or (f"{row['app_name']} call" if row.get("app_name") else "Meeting"),
                "why": why,
                "written": bool(summary),
                **({"stale": True} if notefile.summary_is_stale(row, metadata) else {}),
                "decisions": len(parts["decisions"]),
                "actions": len(open_items),
            }
        )
        seen = {item["text"].casefold() for item in decisions}
        for text, _done in parts["decisions"]:
            if len(decisions) < MAX_DECISIONS and text.casefold() not in seen:
                decisions.append({"text": text, "meeting_id": meeting_id, "created_at": created})
                seen.add(text.casefold())
        seen = {item["text"].casefold() for item in actions}
        for text in open_items:
            if len(actions) < MAX_ACTIONS and text.casefold() not in seen:
                actions.append({"text": text, "meeting_id": meeting_id, "created_at": created})
                seen.add(text.casefold())
    return {
        "title": str(event.get("title") or ""),
        "start": event.get("start"),
        "attendees": [str(person.get("name") or "") for person in event.get("attendees") or []],
        "meetings": meetings,
        "decisions": decisions,
        "actions": actions,
        "headline": headline(meetings, actions),
    }


def _names(names: list[str]) -> str:
    if len(names) <= 2:
        return " and ".join(names)
    return f"{names[0]}, {names[1]} and {len(names) - 2} more"


def without(brief: dict[str, Any], meeting_ids: Iterable[int]) -> dict[str, Any]:
    """The brief with these meetings, and their decisions and action items, left out (made
    private or deleted since it was built)."""

    gone = set(meeting_ids)
    meetings = [meeting for meeting in brief["meetings"] if meeting["id"] not in gone]
    decisions = [item for item in brief["decisions"] if item.get("meeting_id") not in gone]
    actions = [item for item in brief["actions"] if item.get("meeting_id") not in gone]
    return {
        **brief,
        "meetings": meetings,
        "decisions": decisions,
        "actions": actions,
        "headline": headline(meetings, actions),
    }


def headline(meetings: list[dict[str, Any]], actions: list[dict[str, Any]]) -> str:
    """One line for a notification: "2 earlier meetings, 3 open action items"."""

    if not meetings:
        return "No earlier meetings with this name or these people"
    count = len(meetings)
    parts = [f"{count} earlier meeting{'s' if count != 1 else ''}"]
    if actions:
        parts.append(f"{len(actions)} open action item{'s' if len(actions) != 1 else ''}")
    elif not any(meeting["written"] for meeting in meetings):
        parts.append("no notes written up")
    return ", ".join(parts)
