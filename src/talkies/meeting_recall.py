"""What recent meetings decided and left to do, for Home.

Read from the write-ups already in History with the same parser as the brief before a meeting
(brief.sections): no model runs, and nothing is stored again. Private meetings are left out, as
they are from the brief and from Ask about your meetings; so are discarded ones. An action item
ticked in the write-up is done and left out; ticking one on Home (brief.tick) changes that one
line of the write-up, so the meeting, its Markdown note and later briefs all agree.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from . import brief

# Older than this, a decision is history rather than news, and an item nobody ticked is noise.
RECENT_DAYS = 30
MAX_DECISIONS = 5
MAX_ACTIONS = 6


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


def recall(rows: Iterable[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    """Decisions and open action items of the meetings in ``rows`` (history rows, newest first).

    ``meetings`` and ``written`` say what there was to read, so an empty Home can tell "no
    meetings yet" from "none written up" from "nothing decided". They count shareable meetings
    only: that a private one exists isn't said either.
    """

    since = (now or datetime.now().astimezone()) - timedelta(days=RECENT_DAYS)
    decisions: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    open_actions = meetings = written = 0
    latest: dict[str, Any] | None = None
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if row.get("mode") != "meeting" or row.get("status") in {"cancelled", "failed"}:
            continue
        metadata = _metadata(row)
        if metadata.get("private"):
            continue
        meetings += 1
        source = {
            "meeting_id": int(row.get("id") or 0),
            "title": _title(row, metadata),
            "created_at": str(row.get("created_at") or ""),
        }
        summary = str(metadata.get("summary") or "")
        if latest is None:
            latest = {**source, "written": bool(summary)}
        when = _when(row)
        if not summary or when is None or when < since:
            continue
        written += 1
        parts = brief.sections(summary)
        for text, _done in parts["decisions"]:
            key = ("decision", text.casefold())
            if key not in seen and len(decisions) < MAX_DECISIONS:
                decisions.append({"text": text, **source})
            seen.add(key)
        for text, done in parts["actions"]:
            key = ("action", text.casefold())
            if done or key in seen:
                seen.add(key)  # done in a newer meeting: not still open from an older one
                continue
            seen.add(key)
            open_actions += 1
            if len(actions) < MAX_ACTIONS:
                actions.append({"text": text, **source})
    return {
        "decisions": decisions,
        "actions": actions,
        "open_actions": open_actions,
        "meetings": meetings,
        "written": written,
        "latest": latest,
        "days": RECENT_DAYS,
    }
