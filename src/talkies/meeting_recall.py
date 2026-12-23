"""What recent meetings decided and left to do, for Home.

Read from the write-ups already in History with the same parser as the brief before a meeting
(brief.sections): no model runs, and nothing is stored again. Private meetings are left out, as
they are from the brief and from Ask about your meetings; so are discarded ones. An action item
ticked in the write-up is done and left out; ticking one on Home (brief.tick) changes that one
line of the write-up, so the meeting, its Markdown note and later briefs all agree.

Whose an item is comes from its own words: "You: send it", as write-ups call whoever records, or
the user's name, where a calendar said which of those invited they are. One that begins with
nobody's name is nobody's here: Talkies doesn't guess.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from . import brief

# Older than this, a decision is history rather than news, and an item nobody ticked is noise.
RECENT_DAYS = 30
MAX_DECISIONS = 5
MAX_ACTIONS = 6

YOU, OTHERS, NOBODY = "you", "others", ""
_YOU = {"you", "me", "i", "myself"}
_AND = re.compile(r"\s*(?:[,/&+]|\band\b)\s*")
# "You to send it", "You will send it": an owner without a colon.
_TO_DO_IT = r"(?:to|will|should|must|needs? to|(?:is|are) to)\b"


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _title(row: dict[str, Any], metadata: dict[str, Any]) -> str:
    calendar = metadata.get("calendar")
    named = metadata.get("title") or (calendar.get("title") if isinstance(calendar, dict) else "")
    title = " ".join(str(named or "").split())
    return title or (f"{row['app_name']} call" if row.get("app_name") else "Meeting")


def _when(row: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(row.get("created_at") or "")).astimezone()
    except ValueError:
        return None


def period(now: datetime | None = None) -> datetime:
    """Since when Home looks: RECENT_DAYS before ``now``."""

    return (now or datetime.now().astimezone()) - timedelta(days=RECENT_DAYS)


def _calendar(metadata: dict[str, Any]) -> dict[str, Any]:
    calendar = metadata.get("calendar")
    return calendar if isinstance(calendar, dict) else {}


def _name(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def people(metadata: dict[str, Any]) -> set[str]:
    """Everybody a meeting names: invited, or a voice in it."""

    _emails, names = brief.people_of(metadata)
    return names


def your_names(metadatas: Iterable[dict[str, Any]]) -> set[str]:
    """The user's full names, as their calendar gave them for these meetings (calendars.as_meta).
    None where it didn't say which of those invited is the user."""

    names = {_name(_calendar(metadata).get("you")) for metadata in metadatas}
    return {name for name in names if name and "@" not in name}


def whose(text: str, names: set[str], others: set[str]) -> str:
    """YOU, OTHERS or NOBODY, from how an item begins. ``names``: the user's; a first name alone
    is theirs unless one of ``others``, the people of that meeting, has it too."""

    taken = {name.split()[0] for name in others - names if name}
    yours = _YOU | names | ({name.split()[0] for name in names} - taken)
    label, colon, _rest = text.partition(":")
    if colon and (brief.is_name(label) or re.fullmatch(r"Speaker \d+", label)):
        owners = [_name(re.sub(r"\([^)]*\)", "", one)) for one in _AND.split(label)]
        return YOU if yours.intersection(owners) else OTHERS
    begins = "|".join(re.escape(name) for name in sorted(yours, key=len, reverse=True))
    return YOU if re.match(rf"(?:{begins}) {_TO_DO_IT}", _name(text)) else NOBODY


def _shareable(rows: Iterable[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The meetings among history rows that may be shown here, each with its metadata."""

    found = []
    for row in rows:
        if row.get("mode") != "meeting" or row.get("status") in {"cancelled", "failed"}:
            continue
        metadata = _metadata(row)
        if not metadata.get("private"):
            found.append((row, metadata))
    return found


def _source(row: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "meeting_id": int(row.get("id") or 0),
        "title": _title(row, metadata),
        "created_at": str(row.get("created_at") or ""),
    }


def todos(
    rows: Iterable[dict[str, Any]], *, since: datetime, until: datetime | None = None
) -> list[dict[str, Any]]:
    """Every action item of the meetings in ``rows`` (history rows, newest first) from ``since``
    on, in that order: {"text", "done", "whose", "meeting_id", "title", "created_at"}. One that
    several meetings have is the newest's: done there, it isn't still open from an older one."""

    meetings = _shareable(rows)
    names = your_names(metadata for _row, metadata in meetings)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row, metadata in meetings:
        when = _when(row)
        summary = str(metadata.get("summary") or "")
        if not summary or when is None or when < since or (until and when >= until):
            continue
        others = people(metadata)
        ticked = metadata.get("ticked")
        ticked = ticked if isinstance(ticked, dict) else {}
        for text, done in brief.sections(summary)["actions"]:
            if text.casefold() in seen:
                continue
            seen.add(text.casefold())
            owner = whose(text, names, others)
            item = {"text": text, "done": done, "whose": owner, **_source(row, metadata)}
            if done and ticked.get(text):
                item["ticked"] = ticked[text]
            items.append(item)
    return items


def recall(rows: Iterable[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    """Decisions and open action items of the meetings in ``rows`` (history rows, newest first):
    the user's own items first, then the others, each newest first.

    ``meetings`` and ``written`` say what there was to read, so an empty Home can tell "no
    meetings yet" from "none written up" from "nothing decided". They count shareable meetings
    only: that a private one exists isn't said either.
    """

    since = period(now)
    rows = list(rows)
    meetings = _shareable(rows)
    decisions: list[dict[str, Any]] = []
    written = 0
    seen: set[str] = set()
    for row, metadata in meetings:
        summary = str(metadata.get("summary") or "")
        when = _when(row)
        if not summary or when is None or when < since:
            continue
        written += 1
        for text, _done in brief.sections(summary)["decisions"]:
            if text.casefold() not in seen and len(decisions) < MAX_DECISIONS:
                decisions.append({"text": text, **_source(row, metadata)})
            seen.add(text.casefold())
    actions = [item for item in todos(rows, since=since) if not item["done"]]
    actions.sort(key=lambda item: item["whose"] != YOU)  # stable: each still newest first
    latest = None
    if meetings:
        row, metadata = meetings[0]
        latest = {**_source(row, metadata), "written": bool(metadata.get("summary"))}
    return {
        "decisions": decisions,
        "actions": actions[:MAX_ACTIONS],
        "open_actions": len(actions),
        "meetings": len(meetings),
        "written": written,
        "latest": latest,
        "days": RECENT_DAYS,
    }
