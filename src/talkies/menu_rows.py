"""The menu bar's live rows: what is being recorded, what was said last, and the next meeting.

The service puts them together (``Rows``) for a menu that asks (``{"command": "status", "menu":
true}``); nobody else who asks how Talkies is doing gets the user's words. The app asks twice a
second and draws the menu from its last answer, so the menu opens at once. History is read again
only when its file has changed.

With "Hides my words in the menu" on, or for a private one, the words don't leave the service.
"""

from __future__ import annotations

import math
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .stepback import whereabouts

AT_MOST = 10  # the last one, and nine more
CUT = 30  # characters of a text or a title, about
EVER = datetime(1970, 1, 1, tzinfo=UTC)

Read = Callable[[datetime, int], list[dict[str, Any]]]


def cut(text: str, room: int = CUT) -> str:
    """The first ``room`` characters or so, ending in a whole word where there is one."""

    text = " ".join(text.split())
    if len(text) <= room:
        return text
    head = text[:room]
    if not text[room].isspace() and " " in head[room // 2 :]:
        head = head[: head.rindex(" ")]
    return head.rstrip(" ,.;:–—-") + "…"


# ---- the service's side --------------------------------------------------------------------------


class Rows:
    def __init__(self, database: Path, read: Read, *, is_private: Callable[..., bool]) -> None:
        self._database, self._read, self._is_private = database, read, is_private
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None  # the file as it was when last read
        self._rows: list[dict[str, Any]] = []

    def now(
        self,
        now: datetime,
        *,
        hidden: bool,
        recording: dict[str, Any] | None = None,
        private: bool = False,
        upcoming: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``recording``: the calendar event of the meeting under way; ``private``: that meeting is
        kept private, so its name is too. ``upcoming``: the next event (calendars.as_meta)."""

        same = recording and upcoming and _event(recording) == _event(upcoming)
        title = " ".join(str((recording or {}).get("title") or "").split())
        return {
            "said": [self._said(row, now, hidden) for row in self._recent()],
            "recording": "" if private else cut(title),
            "next": None
            if upcoming is None or same
            else {
                "title": cut(str(upcoming.get("title") or "")) or "Your meeting",
                "event": _event(upcoming),
                "start": upcoming.get("start"),
                "join": bool(upcoming.get("link")),
            },
        }

    def _recent(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                file = self._database.stat()
                seen = (file.st_mtime_ns, file.st_size)
                if seen != self._seen:
                    keys = ("id", "text", "app_name", "created_at", "metadata_json")
                    self._rows = [
                        {key: row.get(key) for key in keys}
                        for row in self._read(EVER, AT_MOST)
                        if row.get("status") != "cancelled"  # discarded: out of sight here too
                    ]
                    self._seen = seen
            except (OSError, sqlite3.Error):
                pass  # busy, or out of reach: what was read last, and again at the next look
            return self._rows

    def _said(self, row: dict[str, Any], now: datetime, hidden: bool) -> dict[str, Any]:
        text = str(row["text"])
        if self._is_private(row):
            shown = "Private dictation"
        elif hidden:
            count = len(text.split())
            shown = "1 word" if count == 1 else f"{count} words"
        else:
            shown = f"“{cut(text)}”"
        return {"id": row["id"], "text": shown, "where": whereabouts(row, now)}


def _event(meta: dict[str, Any]) -> str:
    """One occurrence of an event, to ask for it by."""

    return f"{meta.get('start') or ''} {meta.get('uid') or meta.get('title') or ''}"


def is_event(event: Any, asked: str) -> bool:
    """Whether a calendar's event is the one a row was about."""

    start = event.start.isoformat(timespec="seconds")
    return _event({"start": start, "uid": event.uid, "title": event.title}) == asked


# ---- the menu's side -----------------------------------------------------------------------------


def next_label(event: dict[str, Any], now: datetime | None = None) -> str:
    title = str(event.get("title") or "")
    try:
        start = datetime.fromisoformat(str(event.get("start")))
    except ValueError:
        return f"Next: {title}"
    seconds = (start - (now or datetime.now(start.tzinfo))).total_seconds()
    if seconds <= 0:
        return f"Now: {title}"
    return f"Next: {title} in {math.ceil(seconds / 60)} min"


def recording_label(title: str, name: str, *, paused: bool) -> str:
    """The first row while something is recorded: ``name`` is the meeting's, ``title`` what the
    menu says without one."""

    if paused:  # nothing is recorded now, and nothing says it is
        return f"Paused: {name}" if name else title
    return f"● Recording {name}" if name else f"● {title}"


def paste_request(transcript_id: str | None) -> dict[str, Any]:
    return {"command": "paste_said", "transcript_id": int(transcript_id or 0), "or_copy": True}


def agent_request(number: str | None) -> dict[str, Any]:
    return {"command": "go_to_agent", "id": int(number or 0)}


def join_request(event: str | None) -> dict[str, Any]:
    return {"command": "join_meeting", "event": event or ""}
