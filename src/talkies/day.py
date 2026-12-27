"""One day (or a week) as it was said: its meetings, notes and dictations in order, and an update
to paste into a stand-up.

No model writes any of it. The update's lines are the decisions of that day's meetings, the
to-dos ticked that day and those still open, in the words they were written down with, and each
says which meeting it is from. What was dictated stands beside it, to be added a line at a time.
What is private is counted, never quoted: an update is made to be shown to others.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime, time, timedelta
from typing import Any

from . import brief, found, meeting_recall, notefile

# Dictations into one app with no longer pause than this between them are one stretch of work.
SAME_STRETCH = timedelta(minutes=30)
LINE_CHARS = 140  # of a dictation, on the page and in an update
OPEN_LINES = 8  # more to-dos than this in an update is a list nobody reads out
_SENTENCE = re.compile(r"(?<=[.!?।])\s+")
# "You: send it" in one's own update is "Send it".
_YOURS = re.compile(
    r"^(?:you|me|i)\s*(?::\s*|\s+(?:to|will|should|must|needs? to)\s+)", re.IGNORECASE
)


def between(first: date, days: int) -> tuple[datetime, datetime]:
    """From midnight, where this computer is, to midnight after the last of ``days``."""

    since = datetime.combine(first, time()).astimezone()
    return since, datetime.combine(first + timedelta(days=days), time()).astimezone()


def said(
    rows: Iterable[dict[str, Any]],
    written: Sequence[dict[str, Any]],
    *,
    first: date,
    days: int = 1,
    own: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """``rows``: what History has of the period. ``written``: the meetings with a write-up of
    the last month (store.written_since), newest first, for what is still to do; ``own``: the
    to-dos the user added by hand (own_todos.items)."""

    since, until = between(first, days)
    items: list[dict[str, Any]] = []
    left_out = 0
    for row in sorted(rows, key=lambda row: (_at(row) or since, int(row["id"]))):
        at = _at(row)
        metadata = meeting_recall._metadata(row)
        text = " ".join(str(row.get("text") or "").split())
        if at is None or not since <= at < until or row.get("status") == "cancelled":
            continue
        if metadata.get("private"):
            left_out += 1
            continue
        if row["mode"] == "meeting":
            items.append(_meeting(row, metadata, at))
        elif not text:
            continue
        elif row["mode"] == "note":
            title = " ".join(str(metadata.get("title") or "").split())
            line = {"title": title} if title else {}
            items.append(
                {"kind": "note", "id": row["id"], "at": _iso(at), "text": brief_line(text), **line}
            )
        else:
            _add_dictation(items, row, text, at)
    todos = meeting_recall.todos(written, since=meeting_recall.period(until), own=own)
    ticked = [
        {**item, "text": _own(item["text"])}
        for item in todos
        if item["done"] and since <= (_when(item.get("ticked")) or until) < until
    ]
    still = [
        {**item, "text": _own(item["text"])}
        for item in todos
        if not item["done"] and item["whose"] == meeting_recall.YOU
    ]
    return {
        "first": first.isoformat(),
        "days": days,
        "items": items,
        "private": left_out,
        "words": sum(item.get("words", 0) for item in items),
        "update": _update(items, ticked, still),
    }


def _add_dictation(
    items: list[dict[str, Any]], row: dict[str, Any], text: str, at: datetime
) -> None:
    app = str(row.get("app_name") or "").strip() or "Copied"
    line = {"id": row["id"], "at": _iso(at), "text": brief_line(text)}
    words = int(row.get("word_count") or len(text.split()))
    last = items[-1] if items else None
    same = last is not None and last["kind"] == "said" and last["app"] == app
    if same and at - datetime.fromisoformat(last["until"]) <= SAME_STRETCH:
        last["lines"].append(line)
        last["until"] = _iso(at)
        last["words"] += words
        return
    items.append(
        {
            "kind": "said",
            "app": app,
            "at": _iso(at),
            "until": _iso(at),
            "words": words,
            "lines": [line],
        }
    )


def _meeting(row: dict[str, Any], metadata: dict[str, Any], at: datetime) -> dict[str, Any]:
    parts = brief.sections(str(metadata.get("summary") or ""))
    people = found.names(metadata) or found.invited(metadata)
    return {
        "kind": "meeting",
        "id": row["id"],
        "at": _iso(at),
        "title": meeting_recall._title(row, metadata),
        "minutes": round(float(row.get("duration_seconds") or 0) / 60),
        "people": people[:6],
        "failed": row.get("status") == "failed",
        "decisions": [text for text, _done in parts["decisions"]],
        **({"stale": True} if notefile.summary_is_stale(row, metadata) else {}),
    }


def _update(
    items: list[dict[str, Any]], ticked: list[dict[str, Any]], still: list[dict[str, Any]]
) -> dict[str, Any]:
    did = [
        {"text": decision, "from": item["title"], "id": item["id"], **_stale(item)}
        for item in items
        if item["kind"] == "meeting"
        for decision in item["decisions"]
    ]
    did += [
        {"text": item["text"], "from": item["title"], "id": item["meeting_id"], **_stale(item)}
        for item in ticked
    ]
    met = [
        {"text": f"Met: {item['title']}", "from": "", "id": item["id"]}
        for item in items
        if item["kind"] == "meeting" and not item["decisions"] and not item["failed"]
    ]
    # One the user added, of no meeting, stands before the first meeting's name.
    left = [
        {
            "text": item["text"],
            "from": item["title"],
            "id": item["meeting_id"],
            **({"due": item["due"]} if "due" in item else {}),
            **_stale(item),
        }
        for item in sorted(still, key=lambda item: bool(item["title"]))
    ]
    return {"did": did + met, "todo": left[:OPEN_LINES], "more": max(0, len(left) - OPEN_LINES)}


def _stale(item: dict[str, Any]) -> dict[str, bool]:
    """Kept with a line whose notes are from before a change to their meeting, to be said."""

    return {"stale": True} if item.get("stale") else {}


def dated(created_at: str | None) -> str:
    """The day of a row's time, where this computer is; "" for none."""

    at = _when(created_at)
    return at.date().isoformat() if at else ""


def brief_line(text: str) -> str:
    """How a dictation begins: its first sentences that fit, or as many words as do."""

    out = ""
    for sentence in _SENTENCE.split(text):
        if len(out) + len(sentence) + 1 > LINE_CHARS:
            break
        out = f"{out} {sentence}".strip()
    if out:
        return out
    cut = text[:LINE_CHARS].rsplit(" ", 1)[0] or text[:LINE_CHARS]
    return cut.rstrip(",;:") + "…"


def _own(text: str) -> str:
    plain = _YOURS.sub("", text, count=1)
    return plain[:1].upper() + plain[1:] if plain else text


def _when(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value or "")).astimezone()
    except ValueError:
        return None


def _at(row: dict[str, Any]) -> datetime | None:
    return _when(row.get("created_at"))


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds")
