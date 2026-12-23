"""The record of what left this computer, on this computer: the file behind outbound.py.

One row per trip: when, where to, why, what kind of thing and how many words, how it ended. Which
recording it was about is a reference (History's number and the time it was made, since numbers can
be used again), never a copy of what was said nor its title.

It is a file of its own beside History, not a table in it. Several processes write here (the
service, a terminal command, each assistant's MCP server), and a lock or damage here must never
hold up or lose a dictation; the MCP server also keeps opening History read-only.

Everything here raises on failure. outbound.py decides what that means: nothing leaves that could
not be written down first.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import locked_file, state_dir

LOG = logging.getLogger(__name__)

# How a trip ended. "going" is written before anything leaves.
GOING = "going"
DONE = "done"
FAILED = "failed"  # it left, and then something went wrong
UNSENT = "unsent"  # nothing left: it couldn't connect, or was stopped first
BLOCKED = "blocked"  # nothing left: "Never send anything" is on
UNKNOWN = "unknown"  # Talkies stopped while it was going: it may have left

# A recording an item stands for: (History's number, when it was made). The number is None until
# the recording has one, and the time is then when it started (see link).
Item = tuple[int | None, str]
LOST = 0  # the number of one that never got any: it couldn't be saved. History's begin at 1

WAIT_SECONDS = 3.0  # for another process writing at the same moment
SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    until TEXT NOT NULL,
    kind TEXT NOT NULL,
    who TEXT NOT NULL,
    via TEXT NOT NULL,
    why TEXT NOT NULL,
    what TEXT NOT NULL,
    words INTEGER NOT NULL,
    times INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL,
    pid INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    trip INTEGER NOT NULL,
    item INTEGER,
    made TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_trip ON items (trip);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def path() -> Path:
    return state_dir() / "left.sqlite3"


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _open(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):  # the owner's alone from the start
        os.close(os.open(database, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    connection = sqlite3.connect(database, timeout=WAIT_SECONDS)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
            connection.executescript(SCHEMA)
            with connection:
                connection.execute("INSERT OR IGNORE INTO meta VALUES ('since', ?)", (now(),))
            connection.execute("PRAGMA user_version = 1")
        # Damage often shows only when a page is read: found here, not halfway through a trip.
        connection.execute("SELECT max(id) FROM trips").fetchone()
    except BaseException:
        connection.close()
        raise
    return connection


def _damaged(exc: sqlite3.Error) -> bool:
    # "file is not a database", "database disk image is malformed": sqlite3 raises these as
    # DatabaseError itself. A lock or a full disk is an OperationalError, and passes.
    return type(exc) is sqlite3.DatabaseError


@contextlib.contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """The record, made when there is none. One that can't be read any more is set aside (kept,
    renamed) and a new one begun, which says so: see ``about``."""

    database = path()
    try:
        connection = _open(database)
    except sqlite3.Error as exc:
        if not _damaged(exc):
            raise
        LOG.error("The record of what left this computer is damaged (%s): starting a new one", exc)
        with locked_file(database):
            try:
                connection = _open(database)  # another process may have just done it
            except sqlite3.DatabaseError as still:
                if not _damaged(still):
                    raise
                aside = database.with_name(f"left.damaged-{datetime.now():%Y%m%d-%H%M%S}.sqlite3")
                os.replace(database, aside)
                Path(f"{database}-journal").unlink(missing_ok=True)
                connection = _open(database)
                with connection:
                    connection.execute("INSERT INTO meta VALUES ('set_aside', ?)", (aside.name,))
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def add(
    *,
    kind: str,
    who: str,
    via: str = "",
    why: str = "",
    what: str = "",
    words: int = 0,
    items: Iterable[Item] = (),
    state: str = GOING,
    daily: bool = False,
) -> int:
    """Write a trip down; its row. ``daily``: the same one again today is counted on its row."""

    at = now()
    with connect() as db:
        if daily:
            again = db.execute(
                "SELECT id FROM trips WHERE kind = ? AND who = ? AND via = ? AND why = ? "
                "AND what = ? AND state IN (?, ?) AND substr(at, 1, 10) = ? "
                "ORDER BY id DESC LIMIT 1",
                (kind, who, via, why, what, state, DONE if state == GOING else state, at[:10]),
            ).fetchone()
            if again:
                db.execute(
                    "UPDATE trips SET times = times + 1, words = words + ?, until = ?, "
                    "state = ?, pid = ? WHERE id = ?",
                    (words, at, state, os.getpid(), again[0]),
                )
                return int(again[0])
        row = db.execute(
            "INSERT INTO trips (at, until, kind, who, via, why, what, words, state, pid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (at, at, kind, who, via, why, what, int(words), state, os.getpid()),
        ).lastrowid
        db.executemany(
            "INSERT INTO items VALUES (?, ?, ?)", [(row, item, made) for item, made in items]
        )
    return int(row or 0)


def more(row: int, words: int, items: Iterable[Item] = ()) -> bool:
    """The same trip again (an assistant reading on): counted on ``row``, if it is there."""

    with connect() as db:
        found = db.execute(
            "UPDATE trips SET times = times + 1, words = words + ?, until = ? WHERE id = ?",
            (int(words), now(), row),
        ).rowcount
        known = set(db.execute("SELECT item, made FROM items WHERE trip = ?", (row,)))
        if found:
            db.executemany(
                "INSERT INTO items VALUES (?, ?, ?)",
                [(row, item, made) for item, made in items if (item, made) not in known],
            )
    return bool(found)


def end(row: int, state: str) -> None:
    with connect() as db:
        db.execute("UPDATE trips SET state = ?, until = ? WHERE id = ?", (state, now(), row))


def link(started: str, item: int, made: str) -> None:
    """The recording that began at ``started`` got its number in History, or LOST: the trips
    made about it before that point to it. To the second, as History keeps the start of one
    recovered after a crash; two never begin in the same one."""

    with connect() as db:
        db.execute(
            "UPDATE items SET item = ?, made = ? WHERE item IS NULL "
            "AND substr(made, 1, 19) = substr(?, 1, 19)",
            (item, made, started),
        )


def settle() -> None:
    """Trips a Talkies that is no longer running left "going": nobody knows how they ended."""

    if not path().exists():
        return
    with connect() as db:
        for row, pid in db.execute(
            "SELECT id, pid FROM trips WHERE state = ?", (GOING,)
        ).fetchall():
            if pid == os.getpid() or _running(pid):
                continue
            db.execute("UPDATE trips SET state = ? WHERE id = ?", (UNKNOWN, row))


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)  # asks whether it is there; sends nothing
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def about() -> dict[str, Any]:
    """Since when it has been kept, and how many trips went to each place: of your words
    (sent, handed over, read), of nothing of yours (fetched, opened), and those stopped."""

    with connect() as db:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        places = [
            {"who": who, "kind": kind, "stopped": bool(stopped), "count": count, "last": last}
            for who, kind, stopped, count, last in db.execute(
                "SELECT who, kind, state IN (?, ?) AS stopped, sum(times), max(until) "
                "FROM trips GROUP BY who, kind, stopped ORDER BY max(id) DESC",
                (BLOCKED, UNSENT),
            )
        ]
    return {"since": meta.get("since", ""), "set_aside": "set_aside" in meta, "places": places}


def trips(
    *, who: str = "", kinds: tuple[str, ...] = (), before: int = 0, limit: int = 100
) -> list[dict[str, Any]]:
    """Newest first; ``before`` a row, for the next page."""

    where, values = [], []
    if kinds:
        where.append(f"kind IN ({', '.join('?' * len(kinds))})")
        values.extend(kinds)
    if who:
        where.append("who = ?")
        values.append(who)
    if before:
        where.append("id < ?")
        values.append(before)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with connect() as db:
        db.row_factory = sqlite3.Row
        rows = [
            {key: value for key, value in dict(row).items() if key != "pid"}
            for row in db.execute(
                f"SELECT * FROM trips {clause} ORDER BY id DESC LIMIT ?", (*values, int(limit))
            )
        ]
        for row in rows:
            row["items"] = [
                {"id": item, "made": made}
                for item, made in db.execute(
                    "SELECT item, made FROM items WHERE trip = ?", (row["id"],)
                )
            ]
    return rows
