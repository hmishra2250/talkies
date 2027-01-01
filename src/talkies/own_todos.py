"""To-dos the user adds by hand: typed in To-dos, or made of a line somebody said.

A write-up's to-dos live in the write-up (meeting_recall.py). These have a table of their own
(own_todos, in store.py), so that a call without notes can have some, and a new write-up leaves
them as they are. One made of a line belongs to its meeting and keeps the moment, to be heard; it
goes with the meeting when that is deleted for good (a trigger of the database). One typed in
To-dos belongs to none.

They are listed among the others, as items of the same kind with ``own``, their number. What the
user adds is the user's to do, unless it begins with somebody's name ("Priya: send it"). One of a
private meeting is shown in the window alone, where it was asked for: never copied with the list,
put in a day's update, or given to an assistant.

An assistant the user lets make changes can add one and tick one too (agent_todos.py). Its name is
kept with what it did, ``added_by`` and ``done_by``, and shown wherever the to-do is.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from . import due, meeting_recall
from .live import speaker_label
from .store import TranscriptStore, is_private

MAX_CHARS = 500
BY_CHARS, NOTE_CHARS = 60, 300  # an assistant's name, and what it says of one it ticked
_BY = ("added_by", "done_by", "done_note")
_COLUMNS = "transcript_id, text, start, end, done_at, due, created_at, added_by, done_by, done_note"


def rows(
    store: TranscriptStore, *, meeting_id: int | None = None, number: int | None = None
) -> list[dict[str, Any]]:
    """Every one, newest first, each with its meeting's row but for what was said there. Those of
    a discarded meeting are left out, as its write-up's are."""

    which, asked = "", []
    if meeting_id is not None:
        which, asked = "AND own.transcript_id = ?", [meeting_id]
    elif number is not None:
        which, asked = "AND own.id = ?", [number]
    with store._connect() as connection:
        # Read by an assistant, a history may be one no Talkies with these has opened yet.
        has = {row[1] for row in connection.execute("PRAGMA table_info(own_todos)")}
        if not has:
            return []
        by = ", ".join(f"own.{name}" if name in has else f"NULL AS {name}" for name in _BY)
        connection.row_factory = sqlite3.Row
        found = connection.execute(
            f"""SELECT own.id AS own, own.transcript_id, own.text, own.start, own.end,
                       own.done_at, own.due, own.created_at AS added_at, {by},
                       t.id, t.folder_id, t.app_name, t.created_at, t.duration_seconds,
                       CASE WHEN json_valid(t.metadata_json)
                       THEN json_remove(t.metadata_json, '$.segments', '$.before')
                       ELSE t.metadata_json END AS metadata_json
                FROM own_todos AS own LEFT JOIN transcripts AS t ON t.id = own.transcript_id
                WHERE coalesce(t.status, '') != 'cancelled' {which}
                ORDER BY own.id DESC""",
            asked,
        ).fetchall()
    return [dict(row) for row in found]


def items(
    found: Iterable[dict[str, Any]],
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    today: date | None = None,
    private: bool = False,
) -> list[dict[str, Any]]:
    """``rows`` as meeting_recall.todos has its items, with ``own``. An open one is listed however
    old it is, as nobody but the user put it there; one done before ``since`` is not. ``private``:
    those of private meetings too, marked so."""

    today = today or datetime.now().astimezone().date()
    found = list(found)
    metadatas = {row["own"]: meeting_recall._metadata(row) for row in found}
    names = meeting_recall.your_names(metadatas.values())
    listed = []
    for row in found:
        metadata = metadatas[row["own"]]
        hidden = is_private(row)
        done, added = _when(row["done_at"]), _when(row["added_at"])
        if (hidden and not private) or (done and since and done < since):
            continue
        if until and added and added >= until:
            continue
        owner = meeting_recall.whose(row["text"], names, meeting_recall.people(metadata))
        owner = owner if owner == meeting_recall.OTHERS else meeting_recall.YOU
        yours = owner == meeting_recall.YOU
        item = {
            "own": row["own"],
            "text": row["text"],
            "say": meeting_recall.without_you(row["text"], names) if yours else row["text"],
            "done": bool(row["done_at"]),
            "whose": owner,
            "meeting_id": int(row["id"] or 0),
            "title": meeting_recall._title(row, metadata) if row["id"] else "",
            "created_at": str(row["created_at"] or row["added_at"]),
        }
        if row["added_by"]:
            item["added_by"] = row["added_by"]
        if hidden:
            item["private"] = True
        if row["done_at"]:
            item["ticked"] = row["done_at"]
            item |= {key: row[key] for key in ("done_by", "done_note") if row[key]}
        elif when := due_of(row):
            item["due"] = due.shown(when, today)
        listed.append(item)
    return listed


def due_of(row: dict[str, Any]) -> due.Due | None:
    """The day set for it, else the one its words name, counted from when they were said: in the
    meeting, or as it was added."""

    if row["due"] is not None:
        try:
            return due.Due(date.fromisoformat(row["due"]))
        except ValueError:
            return None  # "": taken away
    saved = _when(row["created_at"]) if row["start"] is not None else None
    if saved:
        held = saved - timedelta(seconds=float(row["duration_seconds"] or 0))
        return due.read(row["text"], held, saved)
    added = _when(row["added_at"])
    return due.read(row["text"], added) if added else None


def among(written: list[dict[str, Any]], own: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of the write-ups and these in one list, newest first. What a later write-up of
    the same meeting says in the same words is one thing to do: the user's own."""

    own = list(own)
    if not own:
        return written
    said = {(item["meeting_id"], _plain(item["say"])) for item in own}
    kept = [item for item in written if (item["meeting_id"], _plain(item["say"])) not in said]
    long_ago = datetime.fromtimestamp(0).astimezone()
    return sorted(
        [*own, *kept], key=lambda item: _when(item["created_at"]) or long_ago, reverse=True
    )


def _plain(text: str) -> str:
    return " ".join(text.split()).rstrip(".").casefold()


def _when(stamp: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(stamp or "")).astimezone()
    except ValueError:
        return None


# ---- where it was said ---------------------------------------------------------------------------


def places(row: dict[str, Any], owned: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For a meeting's row, those of it (``owned``) that keep a moment, as proof.for_window gives
    the lines of a write-up: the same button plays them, and the same card has the words."""

    metadata = meeting_recall._metadata(row)
    segments = [one for one in metadata.get("segments") or [] if isinstance(one, dict)]
    voices = metadata.get("voices") or {}
    lines = []
    for own in owned:
        if own["start"] is None:
            continue
        start, end = float(own["start"]), float(own["end"] or own["start"])
        turns: list[dict[str, Any]] = []
        for one in segments:
            if not (float(one["start"]) < end and start < float(one["end"])):
                continue
            who = speaker_label(one, voices)
            if turns and turns[-1]["speaker"] == who:
                turns[-1]["text"] += f" {one['text']}"
                turns[-1]["end"] = one["end"]
            else:
                keys = ("start", "end", "text")
                turns.append({"speaker": who, **{key: one[key] for key in keys}})
        if turns:
            place = {"start": start, "end": end, "from": turns[0]["start"], "to": turns[-1]["end"]}
            place |= {"speaker": turns[0]["speaker"], "turns": turns}
            lines.append(
                {"line": -1, "raw": "", "item": own["text"], "sure": True, "places": [place]}
            )
    return lines


# ---- added, ticked, given a day, taken away ------------------------------------------------------


def add(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """A new one: {"text"}, with {"meeting_id", "start", "end"} where it was said, and, for one put
    back (⌘Z), what it had: {"done_at", "day", "added_at"}, who added and ticked it, and its
    number, {"own"}, as the steps before it go by that."""

    text = " ".join(str(request.get("text") or "").split())
    if not text:
        raise ValueError("Write what there is to do")
    if len(text) > MAX_CHARS:
        raise ValueError(f"A to-do is at most {MAX_CHARS} characters")
    meeting_id = int(request.get("meeting_id") or 0) or None
    start = end = None
    if meeting_id and request.get("start") is not None:
        start = max(0.0, float(request["start"]))
        end = max(start, float(request.get("end") or start))
    done, added = _when(request.get("done_at")), _when(request.get("added_at"))
    now = datetime.now().astimezone()
    number = int(request.get("own") or 0) or None
    if number and rows(service.store, number=number):
        raise ValueError("That to-do is there already")
    values = (
        number,
        meeting_id,
        text,
        start,
        end,
        done.isoformat(timespec="seconds") if done else None,
        _day(request["day"]) if request.get("day") is not None else None,
        (added or now).isoformat(timespec="seconds"),
        line(request.get("added_by"), BY_CHARS),
        *(_by(request) if done else (None, None)),
    )
    with service.store._connect() as connection:
        if meeting_id:
            # The transcript and any tasks linked to its lines are removed in
            # one write. No later add or Undo may restore a task from those lines.
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT mode, status, json_extract(metadata_json, '$.redacted') "
                "FROM transcripts WHERE id = ?",
                (meeting_id,),
            ).fetchone()
            if row is None or row[0] != "meeting":
                raise ValueError("That meeting is no longer in History")
            if row[1] == "cancelled":
                raise ValueError("That meeting is discarded. Put it back first")
            if row[2]:
                raise ValueError("These lines were removed. Add a new task in To-dos instead")
        number = connection.execute(
            f"INSERT INTO own_todos (id, {_COLUMNS}) VALUES ({', '.join('?' * 11)})", values
        ).lastrowid
    return {"ok": True, "item": _item(service, number)}


def tick(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Done, or not after all; ``at``: when, for a tick put back, with who did it (``done_by``,
    ``done_note``) when that was an assistant. As window_home's own does.

    One that is there only as an assistant ticked a line nobody had written up (agent_todos.add)
    goes with its tick, as it was no to-do before. ``was`` is then what add() needs."""

    done = request.get("done", True) is not False
    row = _row(service, request)
    was = {"at": row["done_at"], "done_by": row["done_by"], "done_note": row["done_note"]}
    if not done and row["done_by"] and not row["added_by"] and row["added_at"] == row["done_at"]:
        was |= {"was": remove(service, request)["was"]}
        return {"ok": True, "done": False, **{key: value for key, value in was.items() if value}}
    when = _when(request.get("at")) or datetime.now().astimezone()
    by, note = _by(request) if done else (None, None)
    stamp = when.isoformat(timespec="seconds") if done else None
    _change(service, request, done_at=stamp, done_by=by, done_note=note)
    return {"ok": True, "done": done, **{key: value for key, value in was.items() if value}}


def line(value: Any, most: int) -> str | None:
    """What an assistant wrote, as one line of at most ``most`` characters; None for nothing."""

    return "".join(c for c in " ".join(str(value or "").split()) if c.isprintable())[:most] or None


def _by(request: dict[str, Any]) -> tuple[str | None, str | None]:
    by = line(request.get("done_by"), BY_CHARS)
    return by, line(request.get("done_note"), NOTE_CHARS) if by else None


def done_by(request: dict[str, Any]) -> dict[str, str]:
    """The assistant a tick is from, and its note: {"done_by", "done_note"}; {} for the user's."""

    by, note = _by(request)
    return {key: value for key, value in (("done_by", by), ("done_note", note)) if value}


def set_day(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """The day it is due, "" for none whatever its words say."""

    _row(service, request)
    _change(service, request, due=_day(request.get("day")))
    row = _row(service, request)
    when = due_of(row)
    today = datetime.now().astimezone().date()
    return {"ok": True, "due": due.shown(when, today) if when else None}


def remove(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Taken out of the list for good; ``was``: what add() needs to put it back."""

    row = _row(service, request)
    with service.store._connect() as connection:
        connection.execute("DELETE FROM own_todos WHERE id = ?", (row["own"],))
    keys = ("text", "start", "end", "done_at", "added_at", *_BY)
    was = {key: row[key] for key in ("own", *keys)}
    was |= {"meeting_id": row["transcript_id"], "day": row["due"]}
    return {"ok": True, "was": was}


def _day(value: Any) -> str:
    day = str(value or "").strip()
    try:
        wanted = date.fromisoformat(day) if day else None
    except ValueError:
        wanted = None
    if day and (wanted is None or not 2000 <= wanted.year < 2200):
        raise ValueError("Write the day as 2026-12-31")
    return wanted.isoformat() if wanted else ""


def _row(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    found = rows(service.store, number=int(request.get("own") or 0))
    if not found:
        raise ValueError("That to-do is no longer there")
    return found[0]


def _change(service: Any, request: dict[str, Any], **columns: str | None) -> None:
    sets = ", ".join(f"{name} = ?" for name in columns)
    with service.store._connect() as connection:
        connection.execute(
            f"UPDATE own_todos SET {sets} WHERE id = ?", (*columns.values(), int(request["own"]))
        )


def _item(service: Any, number: int) -> dict[str, Any]:
    return items(rows(service.store, number=number), private=True)[0]


READS: dict[str, str] = {}
WRITES = {
    # Added by hand, or put back: see add().
    "/api/todos/own": (
        "own_todo_add",
        ("text", "meeting_id", "start", "end", "day", "done_at", "added_at", "own", *_BY),
    ),
    "/api/todos/own/remove": ("own_todo_remove", ("own",)),
}
COMMANDS = {"own_todo_add": add, "own_todo_remove": remove}
