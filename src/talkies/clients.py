"""Calls by client: what a folder's own part of the Meetings page says over its meetings, and the
people a voice can be named after.

A folder is a client's page: what is still open from its meetings and what was decided last, read
from their write-ups as Home reads them (meeting_recall.py), with the to-dos added by hand
(own_todos.py). No model, and nothing is stored.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from . import brief, due, meeting_recall, own_todos, window_proof
from .store import TranscriptStore

# Longer than Home looks back: some clients are met once a month, and what is open is wanted then.
OPEN_DAYS = 90
MAX_DECISIONS = 3
NAMED_IN = 500  # meetings, the newest: whoever was in none of those is not suggested


def folder_page(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """What is open in a folder, what is due first, and what its last meetings decided."""

    folder_id = int(request.get("id") or 0)
    if service.store.folder(folder_id) is None:
        raise ValueError("That folder no longer exists")
    written = service.store.written_since(None, folder=folder_id)
    since = datetime.now().astimezone() - timedelta(days=OPEN_DAYS)
    own = [row for row in own_todos.rows(service.store) if row["folder_id"] == folder_id]
    listed = meeting_recall.todos(written, since=since, own=own_todos.items(own, private=True))
    still = [item for item in window_proof.grouped(listed) if not item["done"]]
    still.sort(key=due.first)  # stable: the rest stays newest first
    return {"ok": True, "id": folder_id, "todos": still, "decisions": _decided(written)}


def _decided(written: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    said: set[str] = set()
    for row in written:
        metadata = meeting_recall._metadata(row)
        for text, _done in brief.sections(str(metadata.get("summary") or ""))["decisions"]:
            if text.casefold() not in said:
                said.add(text.casefold())
                found.append({"text": text, **meeting_recall._source(row, metadata)})
            if len(found) == MAX_DECISIONS:
                return found
    return found


def people(store: TranscriptStore) -> list[dict[str, Any]]:
    """Everybody the user named in a meeting, was invited with or whose voice is remembered:
    {"name", "meetings"}, those in the most meetings first. ``meetings`` counts those they were
    named in. Spelled as in the newest one."""

    found: dict[str, dict[str, Any]] = {}

    def add(name: Any, times: int) -> None:
        clean = " ".join(str(name or "").split())[:60]
        if clean and "@" not in clean:
            found.setdefault(clean.casefold(), {"name": clean, "meetings": 0})["meetings"] += times

    you: set[str] = set()
    with store._connect() as connection:
        rows = connection.execute(
            f"""SELECT (SELECT json_group_array(json_extract(value, '$.name'))
                        FROM json_each(metadata_json, '$.voices')),
                       json_extract(metadata_json, '$.calendar')
                FROM transcripts
                WHERE mode = 'meeting' AND {store._NOT_DISCARDED} AND json_valid(metadata_json)
                ORDER BY julianday(created_at) DESC, id DESC LIMIT ?""",
            (NAMED_IN,),
        ).fetchall()
    for named, calendar in rows:
        for name in {str(name) for name in json.loads(named or "[]") if name}:
            add(name, 1)
        invitation = json.loads(calendar or "{}") or {}
        you.add(" ".join(str(invitation.get("you") or "").split()).casefold())
        for person in invitation.get("attendees") or []:
            add(person.get("name") if isinstance(person, dict) else person, 0)
    for sample in [*store.voice_samples("them"), *store.voice_samples("room")]:
        add(sample["name"], 0)
    known = [person for key, person in found.items() if key not in you | {"you"}]
    return sorted(known, key=lambda person: (-person["meetings"], person["name"].casefold()))


def _people(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "people": people(service.store)}


READS = {
    # A folder on the Meetings page: ?id=3.
    "/api/meetings/folder": "folder_page",
    # Whom a voice can be named after (names.js).
    "/api/people/known": "known_people",
}
WRITES: dict[str, Any] = {}
COMMANDS = {"folder_page": folder_page, "known_people": _people}
