"""A history file that can't be read any more, as Talkies starts.

It is kept under a dated name, never deleted, and a new one is begun with whatever can still be read
from it, so that Talkies starts and records. Only damage counts: a history that another program
holds, or that Talkies may not open, is left as it is (``damaged``). So is a damaged one while the
disk has no room for the new: Talkies says so instead of starting, and brings it over at the next
start. The new history remembers where the old one is until the person has seen it (``trouble``,
``seen``).

Recordings whose rows are gone come back as every recording without one does, to be transcribed
again (TranscriptStore.recover_orphaned_audio), as private ones: whether they were can't be told.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import sqlite3
import time
from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import state_dir
from .platform import disk_full, tilde
from .store import BEGUN_ANEW, RECORDING_MODES, TranscriptStore, as_text, keep_in_memory

LOG = logging.getLogger(__name__)
SET_ASIDE = "set_aside"  # meta: the old file, when, and how many recordings came over
# Folders first: a recording says which one it is in.
_TABLES = ("folders", "transcripts", "voice_samples", "own_todos")
_WORKED_OUT = {"search_text", "word_count"}  # by Talkies, from the rest
_FARTHEST = 2**40  # further on than any row
_AT_ONCE = 200
_SPARE = 20_000_000  # bytes left free beside the new history
LOOK_SECONDS = 3.0
# What reading a broken page or row ends in: damage, a disk that can't read it, a length that was
# never written.
_UNREADABLE = {
    sqlite3.SQLITE_CORRUPT,
    sqlite3.SQLITE_NOTADB,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_TOOBIG,
}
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
    anew = database.with_name("history.anew.sqlite3")
    if anew.exists() and not database.exists():
        _finish(anew, database)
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
    aside = _free_name(database)
    _remove(anew)  # one that was cut short
    try:
        if shutil.disk_usage(database.parent).free < database.stat().st_size + _SPARE:
            raise _no_room(database)
        fresh = TranscriptStore(anew)
        anew.chmod(0o600)
        brought = _bring_over(database, fresh)
        with contextlib.closing(fresh._connect()) as connection, connection:
            about = {"file": str(aside), "brought": brought, "folders": _folders_again(connection)}
            connection.executemany(
                "INSERT OR REPLACE INTO meta VALUES (?, ?)",
                [
                    (SET_ASIDE, json.dumps(about)),
                    (BEGUN_ANEW, datetime.now().astimezone().isoformat()),
                ],
            )
    except (sqlite3.Error, OSError) as exc:
        # Not all of it came over: the old one stays where it is, for the next start.
        _remove(anew)
        if disk_full(exc):
            raise _no_room(database) from exc
        raise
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
    return TranscriptStore(database)


def _finish(anew: Path, database: Path) -> None:
    """On a disk without links the old one was renamed, and Talkies cut off before the new one took
    its name: a whole one, which says where the old one is, takes it now."""

    with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(anew)) as made:
        if made.execute("SELECT 1 FROM meta WHERE key = ?", (SET_ASIDE,)).fetchone():
            os.replace(anew, database)


def _remove(database: Path) -> None:
    for name in (database, *(Path(f"{database}{end}") for end in _BESIDE)):
        name.unlink(missing_ok=True)


def _no_room(database: Path) -> OSError:
    needed = (database.stat().st_size + _SPARE) // 1_000_000 + 1
    return OSError(
        f"Talkies’ history is damaged, and to save what can still be read it needs {needed:,} MB "
        "free on the disk. Nothing was changed. Make room, then start Talkies again."
    )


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
    # All that is wrong with the pages is one row of many lines, under a heading ("*** in database
    # main ***"). The pages that a broken one led to are unused now, and come last.
    lines = (line for one in found for line in one.splitlines())
    wrong = (line for line in lines if line != "ok" and not line.startswith("***"))
    return next((line for line in wrong if not line.endswith(HARMLESS)), "")


def _free_name(database: Path) -> Path:
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    names = (f"{stamp}{more}" for more in ("", *(f"-{n}" for n in range(2, 1000))))
    paths = (database.with_name(f"{database.stem}.damaged-{name}.sqlite3") for name in names)
    return next(path for path in paths if not path.exists())


def _bring_over(database: Path, fresh: TranscriptStore) -> int:
    """What can still be read, into the new history, under the same numbers; how many recordings.
    New ones are numbered well after them: a number means one recording to the rest of Talkies.
    Only what can't be read is stepped over: an error of the new history is raised."""

    counted = 0
    last = database.stat().st_size // 200  # more than the rows it can have held
    with (
        contextlib.closing(sqlite3.connect(database, timeout=5)) as old,
        contextlib.closing(fresh._connect()) as new,
    ):
        old.text_factory = as_text
        try:
            keep_in_memory(old)
            old.execute("PRAGMA query_only = ON")
            # SQLite's own way to read a file that is shorter than it says it is.
            old.execute("PRAGMA writable_schema = ON")
        except sqlite3.Error as exc:
            if not _unreadable(exc):
                raise
        for table in _TABLES:
            number = _bring_table(old, new, table, last)
            if table == "transcripts":
                counted = number
        _bring_receipts(old, new, last)
        (top,) = new.execute("SELECT coalesce(max(id), 0) FROM transcripts").fetchone()
        new.execute(
            "INSERT OR REPLACE INTO meta VALUES ('last_number', ?)", (max(top, last) + 1000,)
        )
        new.commit()
    return counted


def _bring_table(old: sqlite3.Connection, new: sqlite3.Connection, table: str, last: int) -> int:
    here = {row[1] for row in new.execute(f"PRAGMA table_info({table})")} - _WORKED_OUT
    columns = [name for name in _columns(old, table) if name in here and name != "id"]
    if not columns:
        LOG.warning("Nothing of %s could be read from the damaged history", table)
        return 0
    brought = 0
    for row in _rows(old, table, columns, last):
        values = dict(zip(["id", *columns], row, strict=True))
        if table == "transcripts" and not _recording(values):
            continue
        # What couldn't be read of it is as in a new row.
        kept = {name: value for name, value in values.items() if value is not None}
        into = f"INSERT OR IGNORE INTO {table} ({', '.join(kept)})"
        with contextlib.suppress(sqlite3.IntegrityError):  # half a row
            brought += new.execute(
                f"{into} VALUES ({', '.join('?' * len(kept))})", tuple(kept.values())
            ).rowcount
            if brought % _AT_ONCE == 0:
                new.commit()
    new.commit()
    return brought


def _folders_again(new: sqlite3.Connection) -> list[str]:
    """A folder for the recordings of each one that is lost, with the same number, so that they
    aren't in the next one that is made: that may be another client's. Their names."""

    made = []
    lost = new.execute(
        """SELECT DISTINCT folder_id FROM transcripts WHERE typeof(folder_id) = 'integer'
           AND folder_id > 0 AND folder_id NOT IN (SELECT id FROM folders) ORDER BY folder_id"""
    )
    for (number,) in lost.fetchall():
        name = f"Recovered folder {number}"
        while new.execute(
            "SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone():
            name += " again"
        when = datetime.now().astimezone().isoformat(timespec="seconds")
        new.execute(
            "INSERT INTO folders (id, name, created_at) VALUES (?, ?, ?)", (number, name, when)
        )
        made.append(name)
    return made


def _bring_receipts(old: sqlite3.Connection, new: sqlite3.Connection, last: int) -> None:
    """Which files the recording folder brought in: one deleted since isn't brought in again."""

    if _columns(old, "recording_inbox"):
        new.execute("CREATE TABLE IF NOT EXISTS recording_inbox (sha256 TEXT PRIMARY KEY)")
        for _, digest in _rows(old, "recording_inbox", ["sha256"], last):
            if isinstance(digest, str):
                new.execute("INSERT OR IGNORE INTO recording_inbox VALUES (?)", (digest,))


def _columns(old: sqlite3.Connection, table: str) -> list[str]:
    try:
        return [row[1] for row in old.execute(f"PRAGMA table_info({table})")]
    except sqlite3.Error as exc:
        if not _unreadable(exc):
            raise
        return []


def _recording(row: dict[str, Any]) -> bool:
    """Whether the row is one still; whatever told that it is private may be what is broken."""

    try:
        datetime.fromisoformat(str(row["created_at"]))
        if not 0 < row["id"] < _FARTHEST:
            return False
        if row["mode"] not in RECORDING_MODES or not isinstance(row["text"], str):
            return False
    except (KeyError, ValueError):
        return False
    try:
        metadata = json.loads(row["metadata_json"])
    except (KeyError, TypeError, ValueError):
        metadata = None
    if not isinstance(metadata, dict):
        metadata = {"private": True}
        row["metadata_json"] = json.dumps(metadata)
    # SQLite can pad a truncated final page with zeros while still returning a row.
    # Keep the readable prefix, but never treat it as a complete or shareable transcript.
    if row["text"].endswith("\0"):
        row["text"] = row["text"].rstrip("\0")
        metadata.update(private=True, history_partial=True)
        row["metadata_json"] = json.dumps(metadata)
    return True


def _unreadable(exc: sqlite3.Error) -> bool:
    return (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in _UNREADABLE


def _rows(
    old: sqlite3.Connection, table: str, columns: Sequence[str], last: int
) -> Iterator[tuple[Any, ...]]:
    """Every row that can be read, its number first. Read on from one to the next while that goes;
    where it ends in a broken page, number by number: SQLite gives up the good rows beside such a
    page together with it. A number read from the damage is never counted up to, or gone by."""

    select = f"SELECT rowid, {', '.join(columns)} FROM {table}"
    at = 0
    done: set[int] = set()
    numbers: Iterator[int] | None = None
    while True:
        try:
            for row in old.execute(f"{select} WHERE rowid > ? ORDER BY rowid", (at,)):
                yield row
                at = int(row[0])
                done.add(at)
            return
        except sqlite3.Error as exc:
            if not _unreadable(exc):
                raise
        if numbers is None:
            numbers = _numbers(old, table, at, last)
        tried = (_row(old, table, columns, one) for one in numbers if one not in done)
        found = next((row for row in tried if row is not None), None)
        if found is None:
            return
        yield found
        at = int(found[0])
        done.add(at)


def _row(
    old: sqlite3.Connection, table: str, columns: Sequence[str], number: int
) -> tuple[Any, ...] | None:
    """One row. Of a long one, whose words and lines take many pages, what can be read of it: the
    rest is None."""

    def read(what: str) -> tuple[Any, ...] | None:
        return old.execute(f"SELECT {what} FROM {table} WHERE rowid = ?", (number,)).fetchone()

    try:
        return read(f"rowid, {', '.join(columns)}")
    except sqlite3.Error as exc:
        if not _unreadable(exc):
            raise
    row: list[Any] = [number]
    for column in columns:
        try:
            row.append((read(column) or (None,))[0])
        except sqlite3.Error as exc:
            if not _unreadable(exc):
                raise
            if len(row) == 1:  # not even how it begins: its own page is broken
                return None
            row.append(None)
    return tuple(row)


def _numbers(old: sqlite3.Connection, table: str, at: int, last: int) -> Iterator[int]:
    """The numbers a row may have, to be asked for one by one. An index has them too, on pages of
    its own: one that can be read to its end says which is the last. Else as many as there can be,
    and those further on that an index names (a rescue before this one left some out)."""

    most = 2 * last + 2000
    named: set[int] = set()
    ends = []
    with contextlib.suppress(sqlite3.Error):
        for index in [str(row[1]) for row in old.execute(f"PRAGMA index_list({table})")]:
            with contextlib.suppress(sqlite3.Error):
                listed = set()
                for (one,) in old.execute(f'SELECT +rowid FROM {table} INDEXED BY "{index}"'):
                    listed.add(int(one))
                    named.add(int(one))
                ends.append(max((one for one in listed if one <= most), default=0))
    end = max(ends, default=most)
    yield from range(1, end + 1)
    yield from sorted(one for one in named if one > end)
    if not ends and at > most:
        yield from range(at + 1, at + most + 1)


def trouble(store: TranscriptStore) -> dict[str, Any] | None:
    """What there is to say about the old history (as settings_file.trouble), until it was seen."""

    try:
        with contextlib.closing(store._connect(waits=0)) as connection:
            row = connection.execute("SELECT value FROM meta WHERE key = ?", (SET_ASIDE,))
            found = row.fetchone()
        about = json.loads(found[0]) if found else None
        aside, brought = str(about["file"]), int(about["brought"])  # type: ignore[index]
        folders = [f"“{name}”" for name in about.get("folders") or []]  # type: ignore[union-attr]
    except (sqlite3.Error, TypeError, KeyError, ValueError):
        return None
    if brought:
        came = f"the {brought} recordings" if brought > 1 else "the one recording"
        what = f"Talkies began a new one with {came} that could still be read."
    else:
        what = "Talkies began a new one, as nothing in it could be read."
    if folders:
        lost = "The names of some folders are" if len(folders) > 1 else "The name of a folder is"
        what += f" {lost} lost: what was in there is in {', '.join(folders)}, to be renamed."
    return {
        "kind": "history",
        "file": aside,
        "line": 0,
        "short": "Your history was damaged",
        "text": (
            f"Your history was damaged. {what} The old file is kept, with all that was in it: "
            f"{tilde(aside)}. Delete it once you don’t need it. Sound whose words were lost is "
            "in History, to be transcribed again. To go back to a backup of history.sqlite3, quit "
            "Talkies, move the one that is there to another folder and put the backup in its "
            "place. The two aren’t joined: what you recorded since the backup is only in the one "
            "you moved."
        ),
    }


def seen(store: TranscriptStore) -> None:
    """The person has read it: not said again. The old file stays."""

    with store._connect() as connection:
        connection.execute("DELETE FROM meta WHERE key = ?", (SET_ASIDE,))
