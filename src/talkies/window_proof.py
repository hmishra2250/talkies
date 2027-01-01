"""What Home, To-dos and a meeting's write-up ask for to let their lines be heard (proof.py), and
the to-do list: whose each one is, which are older, when one is due (due.py), and the list as text
to paste elsewhere.

``window_home`` lists the commands; they run outside the service's lock on recordings.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import agent_todos, brief, due, meeting_recall, own_todos, proof
from .store import has_recording

MOST_MEETINGS = 12  # in one request: the page asks for the rest after it
OLDER_DAYS = 7  # an open to-do from before that is folded away
# "Team: test it" and "Speaker 2: send it" don't say who that is.
_NOBODY_SURE = re.compile(
    r"(?:the )?(?:all|both|each|everybody|everyone|group|team|us|we|others|speaker \d+)", re.I
)
_LABEL = re.compile(r"([^:]{1,40}):\s+(?=\S)")
_SEVERAL = re.compile(r",|&|/|\band\b", re.I)
DUE_NOW = "Due now"
HEADINGS = (
    (meeting_recall.YOU, "You said you would"),
    (meeting_recall.OTHERS, "You’re waiting for"),
    (meeting_recall.NOBODY, "Everybody’s"),
)


def proofs(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Where the lines of these meetings' write-ups were said, and whether their sound is kept."""

    asked = request.get("ids")
    ids = [int(one) for one in asked] if isinstance(asked, list) else []
    found = []
    for ident in ids[:MOST_MEETINGS]:
        row = service.store.get(ident)
        if row is not None and row.get("mode") in {"meeting", "note"}:
            audio = bool(has_recording(row.get("audio_path")))
            shown = proof.for_window(row)
            _add_due(shown["lines"], row)
            shown["lines"] += own_todos.places(row, own_todos.rows(service.store, meeting_id=ident))
            found.append({**shown, "audio": audio})
    return {"ok": True, "meetings": found}


def _add_due(lines: list[dict[str, Any]], row: dict[str, Any]) -> None:
    """To the lines of a write-up that are open to-dos: the day each is due, in words."""

    metadata = meeting_recall._metadata(row)
    today = datetime.now().astimezone().date()
    items = brief.sections(str(metadata.get("summary") or ""))["actions"]
    for line in lines:
        if (line.get("item"), False) in items and (found := due.of(line["item"], row, metadata)[0]):
            line["due"] = due.shown(found, today)


def set_due(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """The day a to-do is due, as the user says; "" for none, whatever its words say. Kept with
    its meeting, as its tick is, and the write-up stays as it was written."""

    if request.get("own"):
        return own_todos.set_day(service, request)
    meeting_id = int(request.get("meeting_id") or 0)
    text, day = str(request.get("text") or "").strip(), str(request.get("day") or "").strip()
    try:
        wanted = date.fromisoformat(day) if day else None
    except ValueError:
        wanted = None
    if day and (wanted is None or not 2000 <= wanted.year < 2200):
        raise ValueError("Write the day as 2026-12-31")
    row = service.store.get(meeting_id)
    if row is None or row.get("mode") != "meeting":
        raise ValueError("That meeting is no longer in History")
    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    if text not in [
        one for one, _done in brief.sections(str(metadata.get("summary") or ""))["actions"]
    ]:
        raise ValueError("Its write-up has changed since: open the meeting to see it")
    kept = wanted.isoformat() if wanted else ""
    service.store.update_metadata_entry(meeting_id, "due", text, kept)
    today = datetime.now().astimezone().date()
    return {"ok": True, "due": due.shown(due.Due(wanted), today) if wanted else None}


def grouped(items: Iterable[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """The to-dos (meeting_recall.todos), each with its ``group``, YOU, OTHERS or NOBODY; what to
    ``say`` there, where "You:" goes without saying; and whether it is ``older``."""

    since = (now or datetime.now(UTC)) - timedelta(days=OLDER_DAYS)
    found = []
    for item in items:
        group, say = item["whose"], item["text"]
        label = _LABEL.match(say)
        unsure = label and _NOBODY_SURE.fullmatch(label[1].strip())
        # "Speaker 3: find them", which the user added, is somebody they wait for.
        if unsure and group == meeting_recall.OTHERS and not item.get("own"):
            group = meeting_recall.NOBODY
        if label and group == meeting_recall.YOU and not _SEVERAL.search(label[1]):
            say = say[label.end() :]
            say = say[:1].upper() + say[1:]
        when = _when(item["created_at"])
        # One the user added is in sight until it is done.
        older = when is not None and when < since and not item.get("own")
        found.append({**item, "group": group, "say": say, "older": older})
    return found


def _when(stamp: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def as_text(items: Iterable[dict[str, Any]]) -> str:
    """The list as it is pasted: under the headings of the page, each with its meeting and the
    day it is due."""

    items = list(items)
    now = sorted((item for item in items if is_now(item)), key=now_first)
    items = [item for item in items if not is_now(item)]
    parts = ["\n".join([DUE_NOW, *map(_line, now)])] if now else []
    for older in (False, True):
        for group, heading in HEADINGS:
            lines = [
                _line(item) for item in items if item["group"] == group and item["older"] == older
            ]
            if lines:
                parts.append("\n".join([heading + (", older" if older else ""), *lines]))
    return "\n\n".join(parts)


def is_now(item: dict[str, Any]) -> bool:
    """Due today, or late."""

    return not due.first(item)[0]


def now_first(item: dict[str, Any]) -> tuple[bool, tuple[bool, int]]:
    """The order of what is due now: the user's own, today's, then the latest that is late."""

    return item["group"] != meeting_recall.YOU, due.first(item)


def _line(item: dict[str, Any]) -> str:
    says = str((item.get("due") or {}).get("says") or "")
    about = [part for part in (item["title"], f"{says[:1].lower()}{says[1:]}") if part]
    return f"- {item['say']}" + (f" ({', '.join(about)})" if about else "")


def copy_todos(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Put the open to-dos, or the finished ones, on the clipboard. None is from a private
    meeting: those aren't in the list (meeting_recall), and one the user made of a line there,
    which is in sight on the page, isn't copied with it."""

    done = request.get("done") is True
    since = meeting_recall.period()
    own = own_todos.items(own_todos.rows(service.store), since=since)
    items = meeting_recall.todos(service.store.written_since(since), since=since, own=own)
    items = agent_todos.with_ticked(service.store, items)
    shown = [item for item in grouped(items) if bool(item["done"]) == done]
    if not shown:
        raise ValueError("There is nothing in the list to copy")
    service.injector.inject(as_text(shown), paste=False)
    return {"ok": True, "copied": len(shown)}
