"""A brief before a meeting: what Talkies already knows from earlier meetings like it.

Built on this computer from the history database, with no model: earlier meetings with the same
calendar event (a recurring series), the same title, or the same people (invited, or named as
voices in the Speakers list), newest first; and the decisions and open action items in their
write-ups (the Markdown the write-up templates ask for: **Decisions**, **Action items** as a
"- [ ]" checklist, **Next steps**, **Commitments**). An action item ticked "- [x]" in the
write-up is done and left out. Private meetings are left out, as from Ask about your meetings.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

MAX_MEETINGS = 3
MAX_DECISIONS = 6
MAX_ACTIONS = 8
# Sharing one person with a big meeting (an all-hands) says little about it.
SMALL_MEETING = 6
YOURSELF_MEETINGS, YOURSELF_SHARE = 3, 0.8

DECISION_HEADINGS = {"decisions", "decisions made", "key decisions", "decided"}
ACTION_HEADINGS = {
    "action items",
    "action item",
    "actions",
    "next steps",
    "follow-ups",
    "follow ups",
    "follow-up",
    "to do",
    "todo",
    "to-dos",
    "commitments",
}
NOTHING = {"none", "n/a", "na", "none noted", "none.", "nothing", "no decisions", "no action items"}
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(.*)$")
_CHECKBOX = re.compile(r"^\[( |x|X)\]\s*(.*)$")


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


def _heading(line: str) -> tuple[str, str] | None:
    """(label, the rest of the line) for "## Decisions", "**Decisions:** ...", "Decisions:"."""

    text = line.strip()
    marked = text.startswith(("#", "**", "__"))
    text = re.sub(r"^(\*\*|__)(.+?)(\*\*|__)", r"\2", text.lstrip("#").strip())
    label, colon, rest = text.partition(":")
    label = label.strip().strip("*_").strip()
    if not marked and (not colon or len(label) > 40):
        return None
    return label.casefold(), rest.strip().strip("*_").strip()


def _clean(item: str) -> str:
    item = re.sub(r"(\*\*|__)", "", item).strip()
    return " ".join(item.split())


def _items(summary: str) -> Iterator[tuple[int, str | None, str, bool | None]]:
    """The items of a write-up, in order: (line number, "decisions" | "actions" | None for any
    other section, the text, whether it is ticked or None without a checkbox)."""

    current: str | None = None
    for number, line in enumerate(summary.splitlines()):
        if not line.strip():
            continue
        bullet = _BULLET.match(line)
        if bullet is None:
            heading = _heading(line)
            if heading is None:
                continue  # a sentence under a heading: only bullets are items
            label, rest = heading
            current = (
                "decisions"
                if label in DECISION_HEADINGS
                else "actions"
                if label in ACTION_HEADINGS
                else None
            )
            rest = _clean(rest)
            if current is not None and rest and rest.casefold().rstrip(".") not in NOTHING:
                yield number, current, rest, None
            continue
        item = bullet.group(1).strip()
        done = None
        box = _CHECKBOX.match(item)
        if box:
            done, item = box.group(1) in "xX", box.group(2)
        item = _clean(item)
        if not item or item.casefold().rstrip(".") in NOTHING or item.casefold() in NOTHING:
            continue
        yield number, current, item, done


def _actions(items: list[tuple[int, str | None, str, bool | None]]) -> list[tuple[int, str, bool]]:
    """The action items among ``_items``: those under a heading for them, or without one, any
    checklist line that isn't under Decisions."""

    under = [(number, text, bool(done)) for number, kind, text, done in items if kind == "actions"]
    return under or [
        (number, text, done)
        for number, kind, text, done in items
        if kind is None and done is not None
    ]


def sections(summary: str) -> dict[str, list[tuple[str, bool]]]:
    """Decisions and action items in a write-up: {"decisions": [(text, done)], "actions": ...}.

    A heading is a Markdown heading, a bold line ("**Decisions**"), or a label line
    ("Decisions:"); the items are the bullets under it until the next heading. With no action
    items heading, any "- [ ]" checklist line counts as one.
    """

    items = list(_items(summary))
    return {
        "decisions": [(text, bool(done)) for _n, kind, text, done in items if kind == "decisions"],
        "actions": [(text, done) for _n, text, done in _actions(items)],
    }


def tick(summary: str, text: str, done: bool = True) -> str | None:
    """The write-up with the action item ``text`` ticked, or unticked: "- [ ] Ana: send it"
    becomes "- [x] Ana: send it", and a plain bullet gains a box. None when no bullet says it
    any more (the meeting was written up again since)."""

    lines = summary.splitlines(keepends=True)
    for number, item, _done in _actions(list(_items(summary))):
        bullet = _BULLET.match(lines[number].rstrip("\r\n"))
        if bullet is None or item.casefold() != text.casefold():
            continue
        box = _CHECKBOX.match(bullet.group(1).strip())
        body = box.group(2) if box else bullet.group(1).strip()
        head, tail = lines[number][: bullet.start(1)], lines[number][bullet.end(1) :]
        lines[number] = f"{head}[{'x' if done else ' '}] {body}{tail}"
        return "".join(lines)
    return None


def _people_of(metadata: dict[str, Any]) -> tuple[set[str], set[str]]:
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

    emails, names = _people_of(metadata)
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
