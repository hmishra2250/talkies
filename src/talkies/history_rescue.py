"""A history file that can't be read any more, as Talkies starts.

It is kept under a dated name, never deleted, and a new one is begun with whatever can still be read
from it, so that Talkies starts and records. Only damage counts: a history that another program
holds, or that Talkies may not open, is left as it is (``damaged``). The new history remembers
where the old one is until the person has seen it (``trouble``, ``seen``).

Recordings whose rows are gone come back as every recording without one does, to be transcribed
again (TranscriptStore.recover_orphaned_audio), as private ones: whether they were can't be told.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import state_dir
from .platform import tilde
from .store import RECORDING_MODES, TranscriptStore, keep_in_memory

LOG = logging.getLogger(__name__)
SET_ASIDE = "set_aside"  # meta: the old file, when, and how many recordings came over
# Folders first: a recording says which one it is in.
_TABLES = ("folders", "transcripts", "voice_samples", "own_todos")
_WORKED_OUT = {"search_text", "word_count"}  # by Talkies, from the rest
_FARTHEST = 2**40  # further on than any row
_AT_ONCE = 200
LOOK_SECONDS = 3.0
# Room in the file that nothing uses: every row can be read.
HARMLESS = ("never used",)
_BESIDE = ("-journal", "-wal", "-shm")  # what SQLite puts next to a database


def damaged(error: BaseException) -> bool:
    """Whether the file itself is broken ("file is not a database", "database disk image is
    malformed"), not locked, out of reach or on a full disk."""

    if not isinstance(error, sqlite3.DatabaseError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}


def opened(database: Path | None = None) -> TranscriptStore:
    """The history. A damaged one is set aside, and a new one begun with what can be read."""

    database = database or state_dir() / "history.sqlite3"
    try:
        store = TranscriptStore(database)
        with contextlib.closing(store._connect(waits=0)) as connection:
            why = broken(connection)
        if not why:
            return store
    except sqlite3.DatabaseError as exc:
        if not damaged(exc):
            raise
        why = str(exc)
    LOG.error("The history is damaged (%s): keeping it aside and beginning a new one", why)
    anew = database.with_name("history.anew.sqlite3")
    for name in (anew, *(Path(f"{anew}{end}") for end in _BESIDE)):
        name.unlink(missing_ok=True)  # one that was cut short
    fresh = TranscriptStore(anew)
    anew.chmod(0o600)
    brought = _bring_over(database, fresh)
    aside = _free_name(database)
    with fresh._connect() as connection:
        about = {"file": str(aside), "brought": brought}
        connection.execute(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)", (SET_ASIDE, json.dumps(about))
        )
    # The old one has its new name before the new one takes its place: cut off anywhere here,
    # nothing is lost, and the next start does it again. What SQLite left beside the old one would
    # be read as the new one's, and goes with it.
    with contextlib.suppress(OSError):  # a disk without links: moved, below
        os.link(database, aside)
    for end in _BESIDE:
        with contextlib.suppress(FileNotFoundError):
            os.replace(f"{database}{end}", f"{aside}{end}")
    if not aside.exists():
        os.replace(database, aside)
    os.replace(anew, database)
    LOG.warning("Began a new history with %d recording(s) of the damaged one", brought)
    store = TranscriptStore(database)
    store.begun_anew = True
    return store


def broken(connection: sqlite3.Connection) -> str:
    """What SQLite finds wrong with the file's pages, "" for nothing: opening it reads few of them,
    and one that is broken would only be met by the page that lists what is in it. 0.05 s for a
    history of 100 MB; one that takes longer than LOOK_SECONDS is taken as sound."""

    until = time.monotonic() + LOOK_SECONDS
    connection.set_progress_handler(lambda: time.monotonic() > until, 10_000)
    try:
        found = [str(row[0]) for row in connection.execute("PRAGMA quick_check(20)")]
    except sqlite3.OperationalError:  # taking too long, or in use: opened a moment ago
        return ""
    finally:
        connection.set_progress_handler(None, 0)
    wrong = [one for one in found if one != "ok" and not any(one.endswith(e) for e in HARMLESS)]
    return wrong[0].splitlines()[0] if wrong else ""


def _free_name(database: Path) -> Path:
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    names = (f"{stamp}{more}" for more in ("", *(f"-{n}" for n in range(2, 1000))))
    paths = (database.with_name(f"{database.stem}.damaged-{name}.sqlite3") for name in names)
    return next(path for path in paths if not path.exists())


def _bring_over(database: Path, fresh: TranscriptStore) -> int:
    """What can still be read, into the new history, under the same numbers; how many recordings.
    New ones are numbered well after them: a number means one recording to the rest of Talkies."""

    counted = 0
    last = database.stat().st_size // 200  # more than the rows it can have held
    try:
        with (
            contextlib.closing(sqlite3.connect(database, timeout=5)) as old,
            contextlib.closing(fresh._connect()) as new,
        ):
            keep_in_memory(old)
            old.execute("PRAGMA query_only = ON")
            # SQLite's own way to read a file that is shorter than it says it is.
            old.execute("PRAGMA writable_schema = ON")
            old.text_factory = lambda data: data.decode("utf-8", "replace")
            for table in _TABLES:
                try:
                    number = _bring_table(old, new, table)
                except sqlite3.DatabaseError as exc:
                    if not (damaged(exc) or "no such table" in str(exc)):
                        raise
                    LOG.warning("Nothing of %s could be read from the damaged history", table)
                    continue
                if table == "transcripts":
                    counted = number
            (top,) = new.execute("SELECT coalesce(max(id), 0) FROM transcripts").fetchone()
            new.execute(
                "INSERT OR REPLACE INTO meta VALUES ('last_number', ?)", (max(top, last) + 1000,)
            )
            new.commit()
    except sqlite3.Error:  # a full disk, say: what came over until then is there
        LOG.exception("Reading the damaged history stopped")
    return counted


def _bring_table(old: sqlite3.Connection, new: sqlite3.Connection, table: str) -> int:
    there = [row[1] for row in old.execute(f"PRAGMA table_info({table})")]
    here = {row[1] for row in new.execute(f"PRAGMA table_info({table})")} - _WORKED_OUT
    columns = [name for name in there if name in here and name != "id"]
    if not columns:
        return 0
    names = ", ".join(["id", *columns])
    into = f"INSERT OR IGNORE INTO {table} ({names}) VALUES ({', '.join('?' * (len(columns) + 1))})"
    brought = 0
    for row in _rows(old, f"SELECT {names} FROM {table}"):
        values = dict(zip(["id", *columns], row, strict=True))
        if table == "transcripts" and not _recording(values):
            continue
        with contextlib.suppress(sqlite3.IntegrityError):  # half a row
            brought += new.execute(into, tuple(values.values())).rowcount
            if brought % _AT_ONCE == 0:
                new.commit()
    new.commit()
    return brought


def _recording(row: dict[str, Any]) -> bool:
    """Whether the row is one still; whatever told that it is private may be what is broken."""

    try:
        datetime.fromisoformat(str(row["created_at"]))
        if row["mode"] not in RECORDING_MODES or not isinstance(row["text"], str):
            return False
    except (KeyError, ValueError):
        return False
    try:
        sound = isinstance(json.loads(row["metadata_json"]), dict)
    except (KeyError, TypeError, ValueError):
        sound = False
    if not sound:
        row["metadata_json"] = json.dumps({"private": True})
    return True


def _rows(old: sqlite3.Connection, select: str) -> Iterator[tuple[Any, ...]]:
    """Every row that can be read, by number, stepping over the pages that can't."""

    at = 0
    while True:
        try:
            for row in old.execute(f"{select} WHERE id > ? ORDER BY id", (at,)):
                yield row
                at = int(row[0])
            return
        except sqlite3.DatabaseError as exc:
            if not damaged(exc):
                raise
        step = 1
        while not _readable(old, select, at + step):
            step *= 2
            if step > _FARTHEST:
                return
        low, high = step // 2, step  # the first that can be read again is between the two
        while high - low > 1:
            middle = (low + high) // 2
            if _readable(old, select, at + middle):
                high = middle
            else:
                low = middle
        at += high


def _readable(old: sqlite3.Connection, select: str, after: int) -> bool:
    try:
        old.execute(f"{select} WHERE id > ? ORDER BY id LIMIT 1", (after,)).fetchone()
    except sqlite3.DatabaseError as exc:
        if not damaged(exc):
            raise
        return False
    return True


def trouble(store: TranscriptStore) -> dict[str, Any] | None:
    """What there is to say about the old history (as settings_file.trouble), until it was seen."""

    try:
        with contextlib.closing(store._connect(waits=0)) as connection:
            row = connection.execute("SELECT value FROM meta WHERE key = ?", (SET_ASIDE,))
            found = row.fetchone()
        about = json.loads(found[0]) if found else None
        aside, brought = str(about["file"]), int(about["brought"])  # type: ignore[index]
    except (sqlite3.Error, TypeError, KeyError, ValueError):
        return None
    if brought:
        came = f"the {brought} recordings" if brought > 1 else "the one recording"
        what = f"Talkies began a new one with {came} that could still be read."
    else:
        what = "Talkies began a new one, as nothing in it could be read."
    return {
        "kind": "history",
        "file": aside,
        "line": 0,
        "short": "Your history was damaged",
        "text": (
            f"Your history was damaged. {what} The old file is kept, with all that was in it: "
            f"{tilde(aside)}. Delete it once you don’t need it. If you have a backup of "
            "history.sqlite3, quit Talkies and put it back in the same folder. Sound whose words "
            "were lost is in History, to be transcribed again."
        ),
    }


def seen(store: TranscriptStore) -> None:
    """The person has read it: not said again. The old file stays."""

    with store._connect() as connection:
        connection.execute("DELETE FROM meta WHERE key = ?", (SET_ASIDE,))
