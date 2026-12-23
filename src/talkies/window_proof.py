"""What Home, To-dos and a meeting's write-up ask for to let their lines be heard (proof.py), and
the to-do list: whose each one is, which are older, and the list as text to paste elsewhere.

``window_home`` lists the commands; they run outside the service's lock on recordings.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import meeting_recall, proof
from .store import has_recording

MOST_MEETINGS = 12  # in one request: the page asks for the rest after it
OLDER_DAYS = 7  # an open to-do from before that is folded away
# "Team: test it" and "Speaker 2: send it" don't say who that is.
_NOBODY_SURE = re.compile(
    r"(?:the )?(?:all|both|each|everybody|everyone|group|team|us|we|others|speaker \d+)", re.I
)
_LABEL = re.compile(r"([^:]{1,40}):\s+(?=\S)")
_SEVERAL = re.compile(r",|&|/|\band\b", re.I)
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
            found.append({**proof.for_window(row), "audio": audio})
    return {"ok": True, "meetings": found}


def grouped(items: Iterable[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """The to-dos (meeting_recall.todos), each with its ``group``, YOU, OTHERS or NOBODY; what to
    ``say`` there, where "You:" goes without saying; and whether it is ``older``."""

    since = (now or datetime.now(UTC)) - timedelta(days=OLDER_DAYS)
    found = []
    for item in items:
        group, say = item["whose"], item["text"]
        label = _LABEL.match(say)
        if label and group == meeting_recall.OTHERS and _NOBODY_SURE.fullmatch(label[1].strip()):
            group = meeting_recall.NOBODY
        if label and group == meeting_recall.YOU and not _SEVERAL.search(label[1]):
            say = say[label.end() :]
            say = say[:1].upper() + say[1:]
        when = _when(item["created_at"])
        older = when is not None and when < since
        found.append({**item, "group": group, "say": say, "older": older})
    return found


def _when(stamp: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def as_text(items: Iterable[dict[str, Any]]) -> str:
    """The list as it is pasted: under the headings of the page, each with its meeting."""

    items = list(items)
    parts = []
    for older in (False, True):
        for group, heading in HEADINGS:
            lines = [
                f"- {item['say']} ({item['title']})"
                for item in items
                if item["group"] == group and item["older"] == older
            ]
            if lines:
                parts.append("\n".join([heading + (", older" if older else ""), *lines]))
    return "\n\n".join(parts)


def copy_todos(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Put the open to-dos, or the finished ones, on the clipboard. None is from a private
    meeting: those aren't in the list (meeting_recall)."""

    done = request.get("done") is True
    since = meeting_recall.period()
    items = meeting_recall.todos(service.store.written_since(since), since=since)
    shown = [item for item in grouped(items) if bool(item["done"]) == done]
    if not shown:
        raise ValueError("There is nothing in the list to copy")
    service.injector.inject(as_text(shown), paste=False)
    return {"ok": True, "copied": len(shown)}
