from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import threading
import wave
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from . import fixed_lines, notefile
from .config import data_dir, state_dir
from .fold import fold, plain_lines
from .looking import Looking
from .meeting_time import dated_title
from .recording_health import inspect_audio

LOG = logging.getLogger(__name__)

MIN_WPM_SAMPLE_SECONDS = 1.0
MAX_PLAUSIBLE_WPM = 350
RECORDING_MODES = {"dictation", "note", "meeting"}
BEGUN_ANEW = "begun_anew"  # meta: when this history took a damaged one's place (history_rescue.py)
EMPTY_WAV_BYTES = 44
# "Time saved" compares each dictation with typing it at this speed, a common average for adults
# (the typing_wpm setting changes it).
TYPING_WPM = 40
INSIGHT_DAYS = 30
INSIGHT_WEEKS = 12
INSIGHT_APPS = 6
RETRY_DAYS = 7  # how long a recording that wasn't written asks to be tried again
HOME_PINS = 8
VOICE_NOTES_APP = "Voice notes"
# PRAGMA user_version once the folders below are in place. Each step only adds (a table, a
# column, an index) in one transaction, so a database is never left half changed, and an older
# Talkies can still open it: it reads the columns it knows and never sees the rest.
SCHEMA_VERSION = 4
MAX_FOLDER_NAME = 60
MAX_FOLDER_RULE = 100
# What tells whether an item's text was changed: a correction sets edited_at. When it was made too:
# the number of an item deleted for good can be given to a new one.
TEXT_COLUMNS = ("text", "raw_text", "edited_at", "created_at")
SPARE_BYTES = 200_000_000  # left free on the disk when the history's file is written anew
# Of SQLite's, between looks at whether to break that off. It takes about five for a row, however
# long: with 10,000 a history of 300 long meetings was written anew without one look.
PROGRESS_STEPS = 100
# Waited at most for that to end, as the next dictation may be waiting too: 20,000 entries took 5.
CLEARING_SECONDS = 10.0
SEARCH_SEPARATOR = "\x1f"  # between a row's folded text and raw text in search_text


def _redacted_audio_key(path: str | Path) -> str:
    # Recordings have unique timestamped names. Moving the data folder changes
    # their parent but must not turn a failed unlink into a new transcription.
    return "redacted_audio:" + hashlib.sha256(os.fsencode(Path(path).name)).hexdigest()


def protect_redacted_audio(connection: sqlite3.Connection, paths: list[str]) -> None:
    """Mark these files in the same transaction that unlinks them from History.

    A crash or permissions error can leave the sound behind even after the user
    deletes the redacted row. Never offer those recordings for automatic recovery.
    """

    connection.executemany(
        "INSERT OR IGNORE INTO meta(key, value) VALUES (?, '1')",
        [(_redacted_audio_key(path),) for path in paths],
    )


def has_recording(value: object) -> bool:
    """Exclude missing files and empty WAV containers. Keep uncertain formats accessible."""
    if not value:
        return False
    path = Path(str(value))
    try:
        return path.is_file() and path.stat().st_size > EMPTY_WAV_BYTES and _wav_seconds(path) != 0
    except (OSError, ValueError):
        return False


def _memory_to_use() -> int:
    """Bytes of memory that can be taken for some seconds: what Linux says is available. A Mac
    doesn't say, so there an eighth of all it has."""

    with contextlib.suppress(OSError, ValueError, IndexError):
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 8


def keep_in_memory(connection: sqlite3.Connection) -> None:
    """What SQLite makes for a moment, it makes in memory. It would write it to a file in the
    system's temporary folder (/var/tmp on Linux), which may be on a disk that isn't encrypted
    though the home folder is: the whole history as it is written anew, and some megabytes of
    words each time a long list or search is put in order."""

    connection.execute("PRAGMA temp_store = MEMORY")


class ImportedRow(NamedTuple):
    id: int
    mode: str
    worked_on: bool


def as_imported(text: str, metadata: dict[str, Any]) -> str:
    """A mark of what an import saved in a row, kept with it. The whole of it, not a list of the
    changes a user can make: one added to Talkies later must not count as no change."""

    said = {key: value for key, value in metadata.items() if value and key != "imported_as"}
    whole = json.dumps([text, said], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(whole.encode("utf-8", "replace")).hexdigest()


def _worked_on(row: sqlite3.Row) -> bool:
    """Whether an imported row is no longer as it was imported: corrected, titled, in a folder,
    given notes or a write-up, made private, or anything else that changes what it holds."""

    if "folder_id" in row.keys() and row["folder_id"] is not None:  # noqa: SIM118
        return True
    metadata = json.loads(row["metadata_json"])
    return as_imported(row["text"], metadata) != metadata.get("imported_as")


class TranscriptStore:
    def __init__(self, database: Path | None = None) -> None:
        self.database = database or state_dir() / "history.sqlite3"
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._not_clearing = threading.Event()  # unset only while clear_remains holds the file
        self._not_clearing.set()
        # What term_counts counted, and of which texts (their number, last, length and edit).
        self._counted: tuple[tuple[object, ...] | None, dict[str, int]] = (None, {})
        # Talkies keeps no write-ahead log. A tool that opened the history may have turned one on:
        # that lasts, and holds what is deleted until SQLite next empties it. Turned off again; if
        # another program has the history open now, that is left for the next start, unwaited for.
        with (
            contextlib.suppress(sqlite3.OperationalError),
            contextlib.closing(sqlite3.connect(self.database, timeout=0)) as connection,
        ):
            connection.execute("PRAGMA journal_mode = DELETE")
        # Only looked through first: with nothing to change, as at nearly every start, nothing is
        # written, and Talkies starts on a full disk too.
        try:
            self._set_up(look=True)
        except sqlite3.OperationalError as exc:
            if _primary(exc) != sqlite3.SQLITE_READONLY:
                raise
            self._set_up()
        # The history kept so far, folded and counted now rather than when first needed.
        with self._connect() as connection:
            self._fold_unfolded(connection, batches=1_000_000)
            self._words(connection, batches=1_000_000)

    def _set_up(self, *, look: bool = False) -> None:
        """The tables, indexes and triggers as this Talkies has them. With ``look`` nothing is
        written: the first thing that isn't so yet raises SQLITE_READONLY."""

        with self._connect() as connection:
            if look:
                connection.execute("PRAGMA query_only = ON")
            # All of it or none of it: a crash part way leaves the database as it was.
            connection.execute("BEGIN" if look else "BEGIN IMMEDIATE")
            known = connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'transcripts'")
            new = known.fetchone() is None
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS transcripts (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    text TEXT NOT NULL,
                    audio_path TEXT,
                    note_path TEXT,
                    metadata_json TEXT NOT NULL
                )
                """
            )
            columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
            additions = {
                "status": "TEXT NOT NULL DEFAULT 'saved'",
                "raw_text": "TEXT",
                "duration_seconds": "REAL",
                "app_name": "TEXT",
                "edited_at": "TEXT",
                # The folder it is filed in (folders.id), or NULL: in none.
                "folder_id": "INTEGER",
                # text and raw_text folded as search compares them (fold.py), or NULL until
                # folded: a row saved or changed since is folded when next searched.
                "search_text": "TEXT",
                # How many words text holds (as str.split counts them), or NULL until counted:
                # the stats the window polls add these up rather than reading every text.
                "word_count": "INTEGER",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.execute(f"ALTER TABLE transcripts ADD COLUMN {name} {definition}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS transcripts_created_idx ON transcripts(created_at)"
            )
            # Voices the user named in a meeting (and ones recognised from them), so later
            # meetings can name them too. One row per voice per meeting; a person's voice is the
            # average of their rows. Never leaves this machine.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_samples (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    side TEXT NOT NULL,
                    transcript_id INTEGER NOT NULL,
                    voice TEXT NOT NULL,
                    seconds REAL NOT NULL,
                    embedding TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (transcript_id, voice)
                )
                """
            )
            # Finding by meaning (meaning.py): what each line of a meeting is about, as numbers.
            # Only filled where the user asked for it. A meeting's go with it when it is
            # deleted, made private or discarded, or its words change, whichever Talkies or
            # tool does that: the triggers are the database's own.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS line_vectors (
                    transcript_id INTEGER PRIMARY KEY,
                    model TEXT NOT NULL,
                    lines_key TEXT NOT NULL,
                    vectors BLOB NOT NULL
                )
                """
            )
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_deleted_vectors AFTER DELETE ON transcripts
                   BEGIN DELETE FROM line_vectors WHERE transcript_id = old.id; END""",
            )
            _trigger(
                connection,
                f"""CREATE TRIGGER transcripts_changed_vectors
                    AFTER UPDATE OF text, status, edited_at, metadata_json ON transcripts
                    WHEN EXISTS (SELECT 1 FROM line_vectors WHERE transcript_id = new.id)
                     AND (new.text IS NOT old.text OR new.edited_at IS NOT old.edited_at
                          OR NOT EXISTS (SELECT 1 FROM transcripts
                                         WHERE id = new.id AND {self._ASKABLE})
                          OR (new.metadata_json IS NOT old.metadata_json AND
                              CASE WHEN json_valid(new.metadata_json)
                                        AND json_valid(old.metadata_json)
                                   THEN json_extract(new.metadata_json, '$.segments')
                                        IS NOT json_extract(old.metadata_json, '$.segments')
                                   ELSE 1 END))
                    BEGIN DELETE FROM line_vectors WHERE transcript_id = new.id; END""",
            )
            # What is searched of a meeting or note beside its words: its title, who took part and
            # its notes, folded (_about). Worked out when Talkies is idle or next searched, and
            # gone as soon as any of it changes or the item is deleted, whichever Talkies or tool
            # does that. A table and not a column: metadata_json can be a megabyte, and filling a
            # column would write the whole row again, reading one would go through all of it.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS search_about (
                    transcript_id INTEGER PRIMARY KEY,
                    words TEXT NOT NULL
                )
                """
            )
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_deleted_about AFTER DELETE ON transcripts
                   BEGIN DELETE FROM search_about WHERE transcript_id = old.id; END""",
            )
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_changed_about
                   AFTER UPDATE OF metadata_json, mode ON transcripts
                   WHEN new.metadata_json IS NOT old.metadata_json OR new.mode IS NOT old.mode
                   BEGIN DELETE FROM search_about WHERE transcript_id = new.id; END""",
            )
            # Folders the user files dictations, notes and meetings in. ``rule``: meetings whose
            # title contains it (any case) are filed here when saved, if not filed already.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS folders (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    rule TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS folders_name_idx ON folders(name COLLATE NOCASE)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS transcripts_folder_idx ON transcripts(folder_id)"
            )
            # To-dos the user added by hand (own_todos.py), of a meeting or of none. ``start`` and
            # ``end``: the moment it was said. ``due``: the day set for it, "" for none; NULL: as
            # its words say. A meeting's go with it, whichever Talkies or tool deletes it. No number
            # is given twice: a step to take back (⌘Z) goes by it.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS own_todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transcript_id INTEGER,
                    text TEXT NOT NULL,
                    start REAL,
                    end REAL,
                    done_at TEXT,
                    due TEXT,
                    created_at TEXT NOT NULL,
                    added_by TEXT,
                    done_by TEXT,
                    done_note TEXT
                )
                """
            )
            # The assistant that added or ticked it, and its note (agent_todos.py); NULL: the user.
            has = {row[1] for row in connection.execute("PRAGMA table_info(own_todos)")}
            for name in ("added_by", "done_by", "done_note"):
                if name not in has:
                    connection.execute(f"ALTER TABLE own_todos ADD COLUMN {name} TEXT")
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_deleted_todos AFTER DELETE ON transcripts
                   BEGIN DELETE FROM own_todos WHERE transcript_id = old.id; END""",
            )
            # Keep identities only: Home reads today's title and text, never a second copy.
            connection.execute(
                """CREATE TABLE IF NOT EXISTS home_pins (
                    transcript_id INTEGER PRIMARY KEY,
                    transcript_created_at TEXT NOT NULL,
                    pinned_at TEXT NOT NULL
                )"""
            )
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_deleted_pins AFTER DELETE ON transcripts
                   BEGIN DELETE FROM home_pins WHERE transcript_id = old.id; END""",
            )
            # Privacy and discard undo must not silently restore a pin. Redaction removes it
            # too; the user can explicitly pin the cleaned recording again afterwards.
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_hidden_pins
                   AFTER UPDATE OF created_at, mode, status, metadata_json ON transcripts
                   WHEN new.created_at IS NOT old.created_at
                     OR new.mode NOT IN ('dictation', 'note', 'meeting')
                     OR new.status NOT IN ('saved', 'pasted')
                     OR CASE WHEN json_valid(new.metadata_json) THEN
                       json_type(new.metadata_json) != 'object'
                       OR coalesce(json_type(new.metadata_json, '$.private'), 'null')
                         NOT IN ('null', 'false')
                       OR coalesce(json_type(new.metadata_json, '$.guard'), 'null')
                         NOT IN ('null', 'false')
                       OR (coalesce(json_extract(new.metadata_json, '$.transform.fallback'), '')
                             != ''
                           AND coalesce(json_type(new.metadata_json, '$.transform.guard'), 'null')
                             NOT IN ('null', 'false'))
                       OR json_extract(new.metadata_json, '$.redacted') IS NOT
                         CASE WHEN json_valid(old.metadata_json)
                           THEN json_extract(old.metadata_json, '$.redacted') END
                     ELSE 1 END
                   BEGIN DELETE FROM home_pins WHERE transcript_id = old.id; END""",
            )
            # Text changed (by this Talkies or an older one, which knows nothing of the folded
            # copy or the count): folded and counted again when next needed. Plain SQL, so any
            # SQLite can run it.
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_text_changed
                   AFTER UPDATE OF text, raw_text ON transcripts
                   BEGIN
                     UPDATE transcripts SET search_text = NULL, word_count = NULL
                     WHERE id = new.id;
                   END""",
            )
            # The rows still to fold or count, found without reading the table. Meetings' words
            # are never counted: no number adds them up.
            connection.execute(
                "CREATE INDEX IF NOT EXISTS transcripts_unfolded_idx ON transcripts(id) "
                "WHERE search_text IS NULL"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS transcripts_uncounted_idx ON transcripts(id) "
                f"WHERE {self._UNCOUNTED}"
            )
            # The stats the window polls count meetings and notes from this, not their rows.
            connection.execute(
                "CREATE INDEX IF NOT EXISTS transcripts_mode_status_idx "
                "ON transcripts(mode, status)"
            )
            # Since when everything deleted is written over (_connect): from the start, or once
            # what an earlier Talkies had only let go of is cleared (remains.py).
            connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            # SQLite gives the next row a deleted one's number when that was the last: the record of
            # what left, a chat or an undo would then mean another recording than it did. _NUMBER
            # goes on from here instead.
            _trigger(
                connection,
                """CREATE TRIGGER transcripts_deleted_number AFTER DELETE ON transcripts
                   WHEN old.id > coalesce((SELECT max(id) FROM transcripts), 0)
                   BEGIN
                       INSERT INTO meta (key, value) VALUES ('last_number', old.id)
                       ON CONFLICT (key) DO UPDATE
                           SET value = max(CAST(value AS INTEGER), old.id);
                   END""",
            )
            if new:
                connection.execute(
                    "INSERT OR IGNORE INTO meta VALUES ('written_over_since', ?)",
                    (date.today().isoformat(),),
                )
            since = connection.execute("SELECT 1 FROM meta WHERE key = 'written_over_since'")
            self.has_remains = since.fetchone() is None
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version < 4:  # folded without a voice note's title (_about)
                connection.execute("DELETE FROM search_about")
            if version < SCHEMA_VERSION:
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _connect(self, waits: float | None = None) -> sqlite3.Connection:
        if waits is None:
            waits = self._waits if self._not_clearing.is_set() else CLEARING_SECONDS
        connection = sqlite3.connect(self.database, timeout=waits)
        # What is deleted, or replaced by a correction, is written over in the file. SQLite would
        # only let go of it: words, names and notes could be read there until something else
        # needed the room. It holds for one connection, so each has to ask. (The journal holds
        # them during a change and is deleted as it ends.)
        connection.execute("PRAGMA secure_delete = ON")
        connection.text_factory = as_text
        keep_in_memory(connection)
        return connection

    # Whether the file still holds what an earlier Talkies deleted.
    has_remains = False
    # Seconds a connection waits for another's change to end; for Talkies' own clearing, which
    # does end, CLEARING_SECONDS.
    _waits = 5.0

    def wait_for_clearing(self) -> bool:
        """Wait until Talkies' own clearing (clear_remains) has let go of the file, if it is at
        it; False when it still hasn't after CLEARING_SECONDS. Another program that holds the file
        isn't waited for here."""

        return self._not_clearing.wait(CLEARING_SECONDS)

    def clear_remains(self, stop: Callable[[], bool]) -> str:
        """Write the history's file anew, without what was deleted from it before. Why it didn't,
        or "". ``stop`` is asked throughout, and ends it at once while the new file is being
        made; the copying over the old one, the shorter part, is not broken off. Tried once a
        day: that is written down first, so that one that ends Talkies isn't begun again. Locked
        (sqlite3.OperationalError), as someone has the history open, it wasn't tried."""

        today = date.today().isoformat()
        with self._connect() as connection:
            tried = connection.execute("SELECT value FROM meta WHERE key = 'remains_tried'")
            if tried.fetchone() == (today,):
                return "it was tried today"
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('remains_tried', ?)", (today,))
        if not self._room_to_clear():
            return "the disk lacks the room"
        if _memory_to_use() < 2 * self.database.stat().st_size:  # 1.3 times, as measured
            return "the computer lacks the memory"
        connection = self._connect()
        try:
            # Someone has it open just now: later. Not waited for, so that the file is held
            # by this, and by nobody else, for as long as _not_clearing says so. SQLite doesn't
            # say when the copying begins; before that, a recording ends this in a tenth of a
            # second or so, with the longest meetings.
            connection.execute("PRAGMA busy_timeout = 0")
            connection.set_progress_handler(stop, PROGRESS_STEPS)
            self._not_clearing.clear()
            try:
                connection.execute("VACUUM")
            finally:
                self._not_clearing.set()
            connection.set_progress_handler(None, 0)
            connection.execute(f"PRAGMA busy_timeout = {int(self._waits * 1000)}")
            with connection:
                connection.execute("DELETE FROM meta WHERE key = 'remains_tried'")
                connection.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('written_over_since', ?)", (today,)
                )
        except sqlite3.OperationalError as exc:  # interrupted, locked, the disk full
            if not _busy(exc):
                return str(exc)
            with contextlib.suppress(sqlite3.OperationalError), self._connect() as other:
                other.execute("DELETE FROM meta WHERE key = 'remains_tried'")
            raise
        finally:
            connection.close()
        self.has_remains = False
        return ""

    def _room_to_clear(self) -> bool:
        """SQLite makes the new file in memory (keep_in_memory), then copies it over the old one,
        which it keeps in a journal beside it until that is done."""

        size = self.database.stat().st_size + SPARE_BYTES
        return shutil.disk_usage(self.database.parent).free >= size

    # A row as the window and assistants read it: with the name of its folder. A database not
    # brought up to date yet (opened read-only by the MCP server) has no folders to name.
    _WITH_FOLDER = (
        "SELECT *, (SELECT name FROM folders WHERE folders.id = transcripts.folder_id) "
        "AS folder_name FROM transcripts"
    )

    def _has_folders(self, connection: sqlite3.Connection) -> bool:
        known = getattr(self, "_folders_known", None)
        if known is None:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
            tables = {
                row[0]
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            known = "folder_id" in columns and "folders" in tables
            if known:  # once there, it stays; until then, look again next time
                self._folders_known = True
        return known

    def _select(self, connection: sqlite3.Connection) -> str:
        return self._WITH_FOLDER if self._has_folders(connection) else "SELECT * FROM transcripts"

    def _has_column(self, connection: sqlite3.Connection, name: str) -> bool:
        """Whether the history has this column yet (one opened read-only may be older)."""

        known: set[str] = getattr(self, "_columns_known", set())
        if name not in known:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
            if name not in columns:
                return False
            self._columns_known = known | {name}  # once there, it stays
        return True

    _UNCOUNTED = "word_count IS NULL AND mode != 'meeting'"
    # A batch is filled in its own short write transaction, so a transcript being saved meanwhile
    # waits at most one batch. A search or a stats poll fills a few; the rest are folded or
    # counted as read (see search and _words), and filled by the next.
    _FILL_BATCH = 100
    _FILL_BATCHES_WHEN_ASKED = 5
    # Set by a store that only reads (the MCP server's): it never writes what it works out.
    read_only = False

    def _words_sql(self, connection: sqlite3.Connection) -> str:
        """A row's words in a query: as counted, else counted as read (talkies_words)."""

        connection.create_function("talkies_words", 1, _of_bytes(_word_count), deterministic=True)
        if self._has_column(connection, "word_count"):
            return "coalesce(word_count, talkies_words(CAST(text AS BLOB)))"
        return "talkies_words(CAST(text AS BLOB))"  # a history not brought up to date (read-only)

    def _words(self, connection: sqlite3.Connection, *, batches: int | None = None) -> None:
        """Count the words of the dictations and notes saved or changed since last counted."""

        if self._has_column(connection, "word_count"):
            self._fill(
                connection,
                f"SELECT id, text, metadata_json FROM transcripts WHERE {self._UNCOUNTED}",
                "UPDATE transcripts SET word_count = ? WHERE id = ?",
                lambda row: _word_count(_said(row[1], row[2])),
                batches=batches or self._FILL_BATCHES_WHEN_ASKED,
            )

    def _fold_unfolded(self, connection: sqlite3.Connection, *, batches: int | None = None) -> None:
        """Fold the rows saved or changed since last folded, keeping the folded text."""

        if self._has_column(connection, "search_text"):
            self._fill(
                connection,
                "SELECT id, text, raw_text FROM transcripts WHERE search_text IS NULL",
                "UPDATE transcripts SET search_text = ? WHERE id = ?",
                lambda row: _folded(row[1], row[2]),
                batches=batches or self._FILL_BATCHES_WHEN_ASKED,
            )

    # The parts of a row _about reads, by SQLite: reading metadata_json here would take far longer.
    # As bytes, since Python refuses to read, or to be given, a text with half an emoji (_readable).
    _ABOUT_PARTS = """mode,
        CASE WHEN json_valid(metadata_json) THEN CAST(coalesce(
            nullif(trim(json_extract(metadata_json, '$.title')), ''),
            json_extract(metadata_json, '$.calendar.title')) AS BLOB) END,
        CASE WHEN json_valid(metadata_json) THEN CAST((
            SELECT group_concat(json_extract(value, '$.name'), char(10))
            FROM json_each(metadata_json, '$.voices') WHERE type = 'object') AS BLOB) END,
        CASE WHEN json_valid(metadata_json) THEN CAST((
            SELECT group_concat(json_extract(value, '$.name'), char(10))
            FROM json_each(metadata_json, '$.calendar.attendees')
            WHERE type = 'object') AS BLOB) END,
        CASE WHEN json_valid(metadata_json) THEN
            CAST(json_extract(metadata_json, '$.summary') AS BLOB) END,
        CASE WHEN json_valid(metadata_json) THEN
            CAST(json_extract(metadata_json, '$.notes') AS BLOB) END"""
    _NOT_ABOUT = (
        "mode IN ('meeting', 'note') AND id NOT IN (SELECT transcript_id FROM search_about)"
    )

    # A few at a time, as an hour's meeting takes some 6 ms, and a dictation being saved waits
    # for them. A search works out those changed since the last; a whole history is read while
    # Talkies is idle (daemon.py).
    _ABOUT_BATCH = 5
    # Whether some may be left, as at first. Until they are worked out a search doesn't find them
    # by these, only by their words.
    about_left = True

    def fill_about(self) -> bool:
        """Fold the titles, names and notes of a few more; whether to go on. Not where none could
        be kept, as on a full disk or while another program writes."""

        with self._connect() as connection:
            return self._fill_about(connection) and self.about_left

    def _has_search_about(self, connection: sqlite3.Connection) -> bool:
        """Whether the history has that table yet (one opened read-only may be older)."""

        there = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'search_about'"
        return connection.execute(there).fetchone() is not None

    def _fill_about(self, connection: sqlite3.Connection) -> bool:
        waiting = f"SELECT id FROM transcripts WHERE {self._NOT_ABOUT} ORDER BY id DESC"
        kept = self._fill(
            connection,
            # Which ones first: put in order with their parts, those of all would be read.
            f"SELECT id, {self._ABOUT_PARTS} FROM transcripts "
            f"WHERE id IN ({waiting} LIMIT {self._ABOUT_BATCH})",
            "INSERT INTO search_about (words, transcript_id) VALUES (?, ?)",
            lambda row: _about(*row[1:]),
            batches=1,
        )
        self.about_left = connection.execute(f"{waiting} LIMIT 1").fetchone() is not None
        return kept

    def _fill(
        self,
        connection: sqlite3.Connection,
        select: str,
        update: str,
        compute: Any,
        *,
        batches: int,
    ) -> bool:
        """Work out a derived column for the rows ``select`` finds, ``_FILL_BATCH`` at a time,
        each batch read and written in one transaction (a row changed meanwhile is not given a
        value worked out from its old text). Never on a read-only store; a busy database, or one
        that can't be written to now, is left for next time, and the answer is False."""

        if self.read_only:
            return False
        for _ in range(batches):
            if connection.execute(f"{select} LIMIT 1").fetchone() is None:
                return True
            try:
                connection.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if _busy(exc) or _no_writing(exc):
                    return False  # another writer: worked out as read this time
                raise
            try:
                rows = connection.execute(f"{select} LIMIT {self._FILL_BATCH}").fetchall()
                connection.executemany(update, [(compute(row), row[0]) for row in rows])
                connection.commit()
            except sqlite3.OperationalError as exc:
                connection.rollback()
                if _busy(exc) or _no_writing(exc):
                    return False
                raise
            except BaseException:
                connection.rollback()
                raise
        return True

    # The number of a new row: after every one there is or was.
    _NUMBER = """(SELECT 1 + max(
        coalesce((SELECT max(id) FROM transcripts), 0),
        coalesce((SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'last_number'), 0)))"""

    def save(
        self,
        *,
        mode: str,
        text: str,
        audio_path: Path | None,
        note_path: Path | None,
        metadata: dict[str, object],
        status: str = "saved",
        raw_text: str | None = None,
        duration_seconds: float | None = None,
        app_name: str | None = None,
        created_at: datetime | None = None,
        wait: float | None = None,
        again_since: datetime | None = None,
    ) -> int:
        """Add a row, and return its number. ``wait``: how many seconds at most for another
        program's change to end, whatever the others wait (sqlite3.OperationalError after).
        ``again_since``: this was tried then, and failed. If the row got there all the same, it is
        brought up to date, and there is no second one."""

        if status not in {"saved", "pasted", "cancelled", "failed"}:
            raise ValueError(f"Unknown transcript status: {status}")
        created = created_at or datetime.now().astimezone()
        with self._connect() as connection:
            if wait is not None:
                connection.execute(f"PRAGMA busy_timeout = {int(wait * 1000)}")
            if again_since is not None:
                there = connection.execute(
                    "SELECT id FROM transcripts WHERE created_at >= ? AND mode = ? AND text = ? "
                    "AND duration_seconds IS ?",
                    (again_since.isoformat(timespec="seconds"), mode, text, duration_seconds),
                ).fetchone()
                if there is not None:
                    connection.execute(
                        "UPDATE transcripts SET status = ?, metadata_json = ? "
                        "WHERE id = ? AND status != 'cancelled'",
                        (status, json.dumps(metadata, sort_keys=True), there[0]),
                    )
                    return int(there[0])
            cursor = connection.execute(
                f"""INSERT INTO transcripts
                   (id, created_at, mode, text, audio_path, note_path, metadata_json,
                    status, raw_text, duration_seconds, app_name)
                   VALUES ({self._NUMBER}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    created.isoformat(timespec="seconds"),
                    mode,
                    text,
                    str(audio_path) if audio_path else None,
                    str(note_path) if note_path else None,
                    json.dumps(metadata, sort_keys=True),
                    status,
                    raw_text,
                    duration_seconds,
                    app_name,
                ),
            )
            return int(cursor.lastrowid)

    # Dictations that heard nothing (saved by earlier versions): hidden from history and
    # insights. Failed ones stay visible, since their audio can be transcribed again.
    # Meetings and notes the user marked private: never handed to an AI assistant. Also where
    # SQLite can't read the JSON, as with a NaN in it: then by the mark as json.dumps writes it.
    _NOT_PRIVATE = (
        "NOT coalesce(CASE WHEN json_valid(metadata_json) "
        "THEN json_extract(metadata_json, '$.private') "
        "ELSE instr(metadata_json, '\"private\": true') END, 0)"
    )
    # Discarded (or a recording the user cancelled): kept for Restore, out of stats and Ask.
    _NOT_DISCARDED = "status != 'cancelled'"
    _NOT_EMPTY = "NOT (mode = 'dictation' AND status != 'failed' AND trim(coalesce(text, '')) = '')"

    def _not_empty(self, connection: sqlite3.Connection) -> str:
        """_NOT_EMPTY, deciding from the counted words where it can: a dictation with words is
        not empty, without its text being read. One with none counted (or not counted yet) is
        looked at as _NOT_EMPTY does (a tab alone has no words but isn't empty to trim)."""

        if not self._has_column(connection, "word_count"):
            return self._NOT_EMPTY
        return (
            "NOT (mode = 'dictation' AND status != 'failed' AND coalesce(word_count, 0) = 0 "
            "AND trim(coalesce(text, '')) = '')"
        )

    def recent(self, limit: int = 10) -> list[dict[str, object]]:
        return self.search(limit=limit)

    _PINNABLE = """mode IN ('dictation', 'note', 'meeting') AND status IN ('saved', 'pasted')
        AND CASE WHEN json_valid(metadata_json) THEN
          json_type(metadata_json) = 'object'
          AND coalesce(json_type(metadata_json, '$.private'), 'null') IN ('null', 'false')
          AND coalesce(json_type(metadata_json, '$.guard'), 'null') IN ('null', 'false')
          AND NOT (coalesce(json_extract(metadata_json, '$.transform.fallback'), '') != ''
                   AND coalesce(json_type(metadata_json, '$.transform.guard'), 'null')
                     NOT IN ('null', 'false'))
        ELSE 0 END"""

    def _home_pins(self, connection: sqlite3.Connection) -> list[dict[str, Any]]:
        # The small pin table drives this join, not the whole history. Read only the
        # current label fields, leaving a long recording's segments out of the response.
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"""SELECT transcripts.id, mode, created_at, substr(text, 1, 1024) AS text,
                       CASE WHEN json_type(metadata_json, '$.title') = 'text'
                         THEN substr(json_extract(metadata_json, '$.title'), 1, 1024) END AS title,
                       CASE WHEN json_type(metadata_json, '$.calendar.title') = 'text'
                         THEN substr(json_extract(metadata_json, '$.calendar.title'), 1, 1024)
                       END AS calendar_title
                FROM home_pins CROSS JOIN transcripts
                  ON transcripts.id = home_pins.transcript_id
                  AND transcripts.created_at = home_pins.transcript_created_at
                WHERE {self._PINNABLE}
                ORDER BY home_pins.pinned_at DESC, home_pins.transcript_id DESC LIMIT ?""",
            (HOME_PINS,),
        )
        pins = []
        for row in rows:
            label = next(
                (
                    " ".join(value.split())
                    for value in (row["title"], row["calendar_title"], row["text"])
                    if isinstance(value, str) and value.strip()
                ),
                {"dictation": "Dictation", "note": "Voice note", "meeting": "Meeting"}[row["mode"]],
            )
            pins.append(
                {
                    "id": row["id"],
                    "mode": row["mode"],
                    "created_at": row["created_at"],
                    "label": label[:96],
                }
            )
        return pins

    def home_pins(self) -> list[dict[str, Any]]:
        """The user's selected recordings, resolved against today's visibility and text."""
        with self._connect() as connection:
            # Read-only tools can open an older history without migrating it.
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'home_pins'"
            ).fetchone():
                return []
            return self._home_pins(connection)

    def set_home_pin(self, transcript_id: int, pinned: bool) -> list[dict[str, Any]]:
        if type(transcript_id) is not int or not 0 < transcript_id < 1 << 63:
            raise ValueError("Choose a recording by its positive whole-number id")
        if not isinstance(pinned, bool):
            raise ValueError("Choose whether the recording is pinned")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not pinned:
                connection.execute(
                    "DELETE FROM home_pins WHERE transcript_id = ?", (transcript_id,)
                )
                return self._home_pins(connection)
            row = connection.execute(
                f"SELECT created_at FROM transcripts WHERE id = ? AND {self._PINNABLE}",
                (transcript_id,),
            ).fetchone()
            if row is None:
                raise ValueError("That recording cannot be pinned. Choose a saved item in History")
            # External/older tools may not have installed the triggers, or may have reused
            # a deleted row's number. Clean only these chosen identities.
            connection.execute(
                f"""DELETE FROM home_pins WHERE NOT EXISTS (
                    SELECT 1 FROM transcripts WHERE transcripts.id = home_pins.transcript_id
                    AND created_at = home_pins.transcript_created_at AND {self._PINNABLE})"""
            )
            exists = connection.execute(
                "SELECT 1 FROM home_pins WHERE transcript_id = ?", (transcript_id,)
            ).fetchone()
            if not exists:
                if connection.execute("SELECT count(*) FROM home_pins").fetchone()[0] >= HOME_PINS:
                    raise ValueError(
                        "Home has 8 pinned recordings. Unpin one before adding another"
                    )
                connection.execute(
                    "INSERT INTO home_pins VALUES (?, ?, ?)",
                    (transcript_id, row[0], datetime.now(UTC).isoformat()),
                )
            return self._home_pins(connection)

    def pinned_text(self, transcript_id: int, created_at: str, shown: str) -> str:
        """Copy only the currently shown pin's current words, from one read snapshot."""
        if type(transcript_id) is not int or not 0 < transcript_id < 1 << 63:
            raise ValueError("Choose a recording by its positive whole-number id")
        stale = "This pin changed or was removed. Refresh Home and try again"
        if not isinstance(created_at, str) or not isinstance(shown, str):
            raise ValueError(stale)
        with self._connect() as connection:
            connection.execute("BEGIN")
            pin = next(
                (item for item in self._home_pins(connection) if item["id"] == transcript_id), None
            )
            if pin is None or pin["created_at"] != created_at or pin["label"] != shown:
                raise ValueError(stale)
            text = connection.execute(
                "SELECT text FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()[0]
            if not text or not text.strip():
                raise ValueError("That recording has no text to copy. Open it in History")
            return text

    # Only failures with retained audio need a transcription retry. Paste failures
    # already have a transcript. Check the actual file before offering playback.
    _RETRYABLE = """status = 'failed' AND audio_path IS NOT NULL
        AND (trim(coalesce(text, '')) = '' OR json_type(metadata_json, '$.recovery') = 'object')
        AND talkies_audio_exists(audio_path)"""
    # Explicitly recorded by the delivery stage. Its saved words can be copied even when
    # recognition or capture was partial. Such a recording still needs its audio protected.
    _DELIVERY_FAILED = """status = 'failed' AND mode = 'dictation'
        AND trim(coalesce(text, '')) != ''
        AND json_extract(metadata_json, '$.delivery.state') = 'failed'"""
    _DELIVERY_PARTIAL = """(
        coalesce(json_type(metadata_json, '$.recovery'), '') IN ('object', 'array')
        OR coalesce(json_extract(metadata_json, '$.words_missing'), 0) > 0
        OR coalesce(json_extract(metadata_json, '$.cut_short'), 0) != 0
        OR (coalesce(json_type(metadata_json, '$.inputs_ended'), '') = 'array'
            AND coalesce(json_array_length(metadata_json, '$.inputs_ended'), 0) > 0)
        OR coalesce(json_extract(metadata_json, '$.audio_missing.missing_seconds'), 0) > 0)"""
    _RECOVERY_GROUP = """CASE
        WHEN json_extract(metadata_json, '$.recovery.reason') = 'no_output'
          AND json_extract(metadata_json, '$.recovery.signal') = 'present' THEN 'signal'
        WHEN json_extract(metadata_json, '$.recovery.reason') = 'no_output'
          AND json_extract(metadata_json, '$.recovery.signal') IN ('silent','quiet') THEN 'quiet'
        ELSE 'error' END"""

    def recovery_counts(self) -> dict[str, int]:
        counts = dict.fromkeys(("signal", "quiet", "error"), 0)
        with self._connect() as connection:
            connection.create_function("talkies_audio_exists", 1, has_recording)
            counts.update(
                connection.execute(
                    f"SELECT {self._RECOVERY_GROUP}, count(*) FROM transcripts "
                    f"WHERE {self._RETRYABLE} GROUP BY 1"
                )
            )
        return {"all": sum(counts.values()), **counts}

    def to_retry(self, now: datetime | None = None) -> dict[str, object] | None:
        """What wasn't written although its sound was kept, in the last RETRY_DAYS: how many, and
        the newest. None when there is nothing. What Home and the sidebar's one number are about:
        an older one is still in History, but no longer asks for anything."""

        since = (now or datetime.now().astimezone()) - timedelta(days=RETRY_DAYS)
        with self._connect() as connection:
            connection.create_function("talkies_audio_exists", 1, has_recording)
            rows = connection.execute(
                f"""SELECT id, mode, created_at, app_name, duration_seconds FROM transcripts
                    WHERE {self._RETRYABLE} AND julianday(created_at) >= julianday(?)
                    ORDER BY julianday(created_at) DESC, id DESC""",
                (since.isoformat(),),
            ).fetchall()
        if not rows:
            return None
        names = ("id", "mode", "created_at", "app_name", "seconds")
        return {"count": len(rows), **dict(zip(names, rows[0], strict=True))}

    def to_copy(self, now: datetime | None = None) -> dict[str, object] | None:
        """A recent dictation whose words are saved but whose paste failed, without its text.

        Copying it, or a later successful dictation, ends the offer. Older ones stay in History.
        A private recording never appears in this Home reminder.
        """

        since = (now or datetime.now().astimezone()) - timedelta(days=RETRY_DAYS)
        with self._connect() as connection:
            # A success newer than the latest missed paste also clears every older one.
            # Choose that one candidate before checking for success, even after many failures.
            row = connection.execute(
                f"""WITH candidate AS (
                        SELECT id, created_at, app_name FROM transcripts
                        WHERE {self._DELIVERY_FAILED} AND {self._NOT_PRIVATE}
                          AND julianday(created_at) >= julianday(?)
                          AND json_extract(metadata_json, '$.delivery.copied_at') IS NULL
                        ORDER BY julianday(created_at) DESC, id DESC LIMIT 1
                    )
                    SELECT id, created_at, app_name FROM candidate
                    WHERE NOT EXISTS (
                        SELECT 1 FROM transcripts AS newer
                        WHERE newer.mode = 'dictation' AND newer.status != 'cancelled'
                          AND (julianday(newer.created_at), newer.id)
                            > (julianday(candidate.created_at), candidate.id)
                          AND (newer.status = 'pasted' OR json_extract(
                            newer.metadata_json, '$.delivery.copied_at') IS NOT NULL))""",
                (since.isoformat(),),
            ).fetchone()
        return dict(zip(("id", "created_at", "app_name"), row, strict=True)) if row else None

    def meetings_without_notes(self, *, include_private: bool = False) -> list[tuple[int, str]]:
        """All eligible saved meetings. Only their identities are retained by the queue.
        ``include_private``: for a model on this computer alone."""
        private = "1" if include_private else self._NOT_PRIVATE
        with self._connect() as connection:
            return connection.execute(
                f"""SELECT id, created_at FROM transcripts
                    WHERE mode = 'meeting' AND status = 'saved' AND {private}
                    AND trim(text, char(9) || char(10) || char(13) || ' ') != ''
                    AND CASE WHEN json_valid(metadata_json) THEN
                        coalesce(json_extract(metadata_json, '$.summary'), '') = ''
                        AND NOT coalesce(json_extract(metadata_json, '$.corrected'), 0)
                        ELSE 0 END
                    ORDER BY created_at DESC, id DESC"""
            ).fetchall()

    def search(
        self,
        *,
        limit: int = 100,
        query: str | None = "",
        status: str | None = "",
        recovery: str = "",
        before_id: int | None = None,
        before_at: str | None = None,
        mode: str | None = "",
        include_private: bool = True,
        folder: int | str | None = None,
        include_discarded: bool | None = None,
        about: bool = False,
        ids: Sequence[int] | None = None,
        brief: bool = False,
        looked: Looking | None = None,
    ) -> list[dict[str, object]]:
        """Newest first, by when each was said. ``before_id`` (and ``before_at``, its
        ``created_at``) is the row the last page ended with. ``folder``: a folder's id, or "none"
        for what is in no folder.

        ``include_private=False`` is a search for an assistant (Ask, MCP): what the user
        discarded is left out of it too, unless ``include_discarded`` says otherwise. History
        lists both, so a discarded item can be restored.

        ``about``: look through titles, the names of voices and of those invited, write-ups and
        the user's own notes too. A store that only reads folds those not kept yet as it reads
        them; any other finds these once they are kept (fill_about).

        ``ids``: only among these. ``brief``: all there are, whatever the limit, but only each
        one's id: a row holds its whole transcript.

        ``query`` is words that stand together, as written. ``looked`` is what the user typed in
        History, taken apart (looking.py): every word somewhere in the row, in any order."""

        clauses: list[str] = [self._NOT_EMPTY]
        parameters: list[object] = []
        if ids is not None:
            clauses.append(f"id IN ({', '.join('?' * len(ids))})")
            parameters.extend(ids)
        if recovery == "empty":
            clauses.append(
                "status = 'failed' AND "
                "json_extract(metadata_json, '$.recovery.reason') = 'empty_capture'"
            )
        elif recovery:
            clauses.append(self._RETRYABLE)
            if recovery != "all":
                clauses.append(f"({self._RECOVERY_GROUP}) = ?")
                parameters.append(recovery)
        if folder not in (None, ""):
            if folder == "none":
                clauses.append("folder_id IS NULL")
            else:
                clauses.append("folder_id = ?")
                parameters.append(int(folder))
        if not include_private:
            clauses.append(self._NOT_PRIVATE)
        if not (include_private if include_discarded is None else include_discarded):
            clauses.append(self._NOT_DISCARDED)
        if mode:
            clauses.append("mode = ?")
            parameters.append(mode)
        if query:
            clauses.append(self._holds(query, parameters, about=about))
        if looked is not None:
            self._looked(looked, clauses, parameters, about=about)
        words = bool(query or looked)
        if status:
            clauses.append("status = ?")
            parameters.append(status)
        if before_id is not None:
            # After the row the last page ended with, in the same order (below): at the date the
            # window sends back, as that row may be deleted by now; else at the date it has here
            # (and, deleted, by its id alone).
            if before_at:
                clauses.append("(julianday(created_at), id) < (julianday(?), ?)")
                parameters.extend([before_at, before_id])
            else:
                clauses.append(
                    "(julianday(created_at), id) < (coalesce("
                    "(SELECT julianday(page_end.created_at) FROM transcripts AS page_end"
                    " WHERE page_end.id = ?), julianday(created_at)), ?)"
                )
                parameters.extend([before_id, before_id])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.append(-1 if brief else max(1, min(limit, 500)))
        with self._connect() as connection:
            if recovery:
                connection.create_function("talkies_audio_exists", 1, has_recording)
            if words:
                self._fold_unfolded(connection)
                connection.create_function(
                    "talkies_fold", 2, _of_bytes(_folded), deterministic=True
                )
                connection.create_function("talkies_people", 6, _people, deterministic=True)
                if about and self.read_only:
                    connection.create_function("talkies_about", 6, _about, deterministic=True)
                    if not self._has_search_about(connection):
                        none = "FROM (SELECT 0 AS transcript_id, '' AS words LIMIT 0)"
                        clauses = [clause.replace("FROM search_about", none) for clause in clauses]
                elif about:
                    self._fill_about(connection)
                # A row not folded yet (read-only, or changed a moment ago) is folded as read.
                folded = (
                    f"coalesce(search_text, {_FOLDED_NOW})"
                    if self._has_column(connection, "search_text")
                    else _FOLDED_NOW
                )
                clauses = [clause.replace("{folded}", folded) for clause in clauses]
                where = " WHERE " + " AND ".join(clauses)
            if not self._has_folders(connection):
                if folder not in (None, "", "none"):
                    return []  # no folders yet, so nothing is in one
                # A database from before folders (read, not migrated): everything is in none.
                clauses = [clause for clause in clauses if clause != "folder_id IS NULL"]
                clauses = [clause.replace(self._IN_FOLDER, "0") for clause in clauses]
                where = " WHERE " + " AND ".join(clauses)
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                # By when it was said, not when it was added: an import from Wispr Flow and a
                # recording recovered later add old items with new ids. As UTC: julianday.
                f"{'SELECT id FROM transcripts' if brief else self._select(connection)}{where} "
                "ORDER BY julianday(created_at) DESC, id DESC LIMIT ?",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def titles(self, ids: Sequence[int]) -> dict[int, tuple[str, str]]:
        """What each of these is called (the user's title, else its calendar event's) and when it
        was, without reading its transcript. The date is in UTC, to sort by."""

        if not ids:
            return {}
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, coalesce(nullif(json_extract(metadata_json, '$.title'), ''), "
                "json_extract(metadata_json, '$.calendar.title'), ''), "
                "datetime(julianday(created_at)) FROM transcripts "
                f"WHERE id IN ({', '.join('?' * len(ids))})",
                list(ids),
            ).fetchall()
        return {int(row[0]): (str(row[1]), str(row[2] or "")) for row in rows}

    def _holds(self, words: str, parameters: list[object], *, about: bool) -> str:
        """The clause that a row holds ``words``, together and as written."""

        # Compared folded (fold.py): "elodie" finds "Élodie", "strasse" finds "Straße".
        needle = fold(words)
        if not needle or SEARCH_SEPARATOR in needle:
            return "0"  # nothing but accents (folded to nothing) finds nothing, not everything
        said = "instr({folded}, ?) > 0"
        parameters.append(needle)
        return f"({said}{self._or_about(needle, parameters)})" if about else f"({said})"

    def _or_about(self, needle: str, parameters: list[object]) -> str:
        said = " OR id IN (SELECT transcript_id FROM search_about WHERE instr(words, ?) > 0)"
        parameters.append(needle)
        if self.read_only:
            said += f" OR ({self._NOT_ABOUT} AND instr(talkies_about({self._ABOUT_PARTS}), ?) > 0)"
            parameters.append(needle)
        return said

    _IN_FOLDER = (
        "folder_id IN (SELECT id FROM folders WHERE instr(talkies_fold(name, NULL), ?) > 0)"
    )

    def _looked(
        self, looked: Looking, clauses: list[str], parameters: list[object], *, about: bool
    ) -> None:
        clauses.extend(self._holds(word, parameters, about=about) for word in looked.words)
        clauses.extend(
            f"NOT {self._holds(word, parameters, about=about)}" for word in looked.without
        )
        for person in looked.people:
            # Who spoke or was invited, or whom the title names: not whom its notes mention.
            clauses.append(
                f"(mode = 'meeting' AND instr(talkies_people({self._ABOUT_PARTS}), ?) > 0)"
            )
            parameters.append(fold(person))
        for place in looked.places:
            needle = fold(place)
            named = "instr(talkies_fold(coalesce(app_name, ''), NULL), ?) > 0"
            kind = {"voice notes": "note", "notes": "note", "meetings": "meeting"}.get(needle)
            clauses.append(f"({named} OR {self._IN_FOLDER}{' OR mode = ?' if kind else ''})")
            parameters.extend([needle, needle, *([kind] if kind else [])])
        for day, sign in ((looked.since, ">="), (looked.until, "<")):
            if day is not None:
                # Days are the user's own: from midnight where this computer is.
                midnight = datetime(day.year, day.month, day.day).astimezone()
                clauses.append(f"julianday(created_at) {sign} julianday(?)")
                parameters.append(midnight.isoformat())

    # What Ask may read: meetings that hold text, never a private or discarded one.
    _ASKABLE = f"mode = 'meeting' AND {_NOT_DISCARDED} AND {_NOT_PRIVATE} AND trim(text) != ''"

    _ASK_BATCH = 20

    def askable_texts(self, *, originals: bool = False) -> Iterator[tuple[int, str, str]]:
        """Every meeting Ask may read, newest first: its id, its text as search compares it
        (fold.py) with its title and the names of its voices, and with ``originals`` its text
        as written ("" without: twice as much to read). One pass over them all, so a question
        of eight words doesn't read the history eight times, and a word of two letters can be
        looked for as a word."""

        title, names = (
            "CASE WHEN json_valid(metadata_json) THEN coalesce("
            "json_extract(metadata_json, '$.title'), "
            "json_extract(metadata_json, '$.calendar.title')) END",
            "CASE WHEN json_valid(metadata_json) THEN ("
            "SELECT group_concat(json_extract(value, '$.name'), ' ') "
            "FROM json_each(metadata_json, '$.voices')) END",
        )
        with self._connect() as connection:
            self._fold_unfolded(connection)
            connection.text_factory = _readable
            connection.create_function("talkies_fold", 2, _of_bytes(_folded), deterministic=True)
            folded = (
                f"coalesce(search_text, {_FOLDED_NOW})"
                if self._has_column(connection, "search_text")
                else _FOLDED_NOW
            )
            newest_first = [
                meeting_id
                for (meeting_id,) in connection.execute(
                    f"SELECT id FROM transcripts WHERE {self._ASKABLE} "
                    "ORDER BY julianday(created_at) DESC, id DESC"
                )
            ]
            # A few at a time, each read whole before any is looked in: while a query is open, a
            # dictation can't be saved, and after five seconds of that its save fails.
            for first in range(0, len(newest_first), self._ASK_BATCH):
                ids = newest_first[first : first + self._ASK_BATCH]
                rows = {
                    row[0]: row[1:]
                    for row in connection.execute(
                        f"""SELECT id, {folded}, {title}, {names}, {"text" if originals else "''"}
                            FROM transcripts
                            WHERE id IN ({", ".join("?" * len(ids))}) AND {self._ASKABLE}""",
                        ids,
                    ).fetchall()
                }
                for meeting_id in ids:
                    if meeting_id in rows:
                        said, title_, names_, text = rows[meeting_id]
                        about = fold(f"{title_ or ''} {names_ or ''}").strip()
                        yield meeting_id, f"{about}\n{said}" if about else said, text

    def askable(self, meeting_ids: list[int]) -> list[dict[str, object]]:
        """These meetings, in this order, leaving out any that Ask may no longer read."""

        marks = ", ".join("?" for _ in meeting_ids)
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = {
                row["id"]: dict(row)
                for row in connection.execute(
                    f"{self._select(connection)} WHERE id IN ({marks}) AND {self._ASKABLE}",
                    meeting_ids,
                )
                # Again as every other reader asks it: SQLite can't read all the JSON Python can.
                if not is_private(dict(row))
            }
        return [rows[meeting_id] for meeting_id in meeting_ids if meeting_id in rows]

    def written_since(
        self,
        since: datetime | None,
        *,
        limit: int | None = None,
        folder: int | None = None,
        holding: str = "",
    ) -> list[dict[str, object]]:
        """The meetings saved since then (None: any) that aren't private or discarded, newest
        first, as Home reads them: what they are called, who was there and what was written up,
        without what was said, which is nearly all of an hour's row. Whether the write-up is
        older than that is answered here (``summary_stale``), as it can't be told without it.
        ``folder``: only its own. ``holding``: only those whose metadata has this key."""

        when = "" if since is None else "AND julianday(created_at) >= julianday(?)"
        when += "" if folder is None else " AND folder_id = ?"
        when += " AND instr(metadata_json, ?)" if holding else ""
        key = f'"{holding}":' if holding else None  # looked for as text: no row has to be parsed
        asked = [v for v in (since and since.isoformat(), folder, key) if v is not None]
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(
                f"""SELECT id, mode, status, app_name, created_at, duration_seconds,
                    CASE WHEN json_valid(metadata_json)
                    THEN json_remove(metadata_json, '$.segments', '$.before')
                    ELSE metadata_json END AS metadata_json,
                    text, edited_at, metadata_json AS whole
                    FROM transcripts
                    WHERE mode = 'meeting' AND {self._NOT_DISCARDED} AND {self._NOT_PRIVATE} {when}
                    ORDER BY julianday(created_at) DESC, id DESC LIMIT ?""",
                [*asked, -1 if limit is None else limit],
            )
            rows = []
            for row in map(dict, found):  # one at a time: only what is kept of each adds up
                said = (row.pop("text"), row.pop("edited_at"), row.pop("whole"))
                # Again as every other reader asks it: SQLite can't read all the JSON Python can.
                if not is_private(row):
                    rows.append({**row, "summary_stale": _summary_stale(*said)})
        return rows

    def said_next_to(self, day: date, *, before: bool = False) -> str | None:
        """When the first thing kept from the start of ``day`` on was said, or the last before."""

        midnight = datetime(day.year, day.month, day.day).astimezone().isoformat()
        sign, order = ("<", "DESC") if before else (">=", "ASC")
        with self._connect() as connection:
            row = connection.execute(
                f"""SELECT created_at FROM transcripts
                    WHERE {self._NOT_EMPTY} AND {self._NOT_DISCARDED}
                    AND julianday(created_at) {sign} julianday(?)
                    ORDER BY julianday(created_at) {order} LIMIT 1""",
                (midnight,),
            ).fetchone()
        return str(row[0]) if row else None

    # Finding by meaning (meaning.py). Every read and write of the numbers asks again whether
    # Ask may read the meeting: one made private while its lines were read is never kept.

    def _may_ask(self, connection: sqlite3.Connection, meeting_ids: list[int]) -> list[int]:
        """Those of ``meeting_ids`` that Ask may read, in their order. A few at a time, each
        read whole, as askable_texts does: no dictation is saved while a query is open."""

        allowed: set[int] = set()
        for first in range(0, len(meeting_ids), self._ASK_BATCH):
            some = meeting_ids[first : first + self._ASK_BATCH]
            rows = connection.execute(
                f"""SELECT id, CASE WHEN json_valid(metadata_json) THEN '' ELSE metadata_json END
                    FROM transcripts
                    WHERE id IN ({", ".join("?" * len(some))}) AND {self._ASKABLE}""",
                some,
            ).fetchall()
            # Again as every other reader asks it: SQLite can't read all the JSON Python can.
            allowed.update(row[0] for row in rows if not is_private({"metadata_json": row[1]}))
        return [meeting_id for meeting_id in meeting_ids if meeting_id in allowed]

    def may_ask(self, meeting_id: int) -> bool:
        """Whether Ask may read this meeting now."""

        with self._connect() as connection:
            return bool(self._may_ask(connection, [meeting_id]))

    # Of the last so many days; a row whose time can't be read counts as older.
    _SINCE = "coalesce(julianday(created_at), 0) >= julianday('now', ?)"

    def without_vectors(self, model: str, *, days: int | None = None) -> list[int]:
        """The meetings Ask may read whose lines ``model`` has not read yet, newest first; with
        ``days``, only those of the last so many."""

        recent, since = (f"AND {self._SINCE}", [f"-{days} days"]) if days else ("", [])
        with self._connect() as connection:
            waiting = [
                row[0]
                for row in connection.execute(
                    f"""SELECT id FROM transcripts WHERE mode = 'meeting' {recent} AND id NOT IN
                         (SELECT transcript_id FROM line_vectors WHERE model = ?)
                       ORDER BY julianday(created_at) DESC, id DESC""",
                    (*since, model),
                )
            ]
            return self._may_ask(connection, waiting)

    def older_without_vectors(self, model: str, days: int) -> tuple[int, float]:
        """How many meetings from before the last ``days`` Ask may read and ``model`` has not
        read, and the seconds of talk in them."""

        with self._connect() as connection:
            older = dict(
                connection.execute(
                    f"""SELECT id, coalesce(duration_seconds, 0) FROM transcripts
                        WHERE mode = 'meeting' AND NOT {self._SINCE} AND id NOT IN
                          (SELECT transcript_id FROM line_vectors WHERE model = ?)""",
                    (f"-{days} days", model),
                ).fetchall()
            )
            unread = self._may_ask(connection, list(older))
        return len(unread), float(sum(older[meeting_id] for meeting_id in unread))

    def keep_vectors(self, row: dict[str, object], model: str, key: str, vectors: bytes) -> bool:
        """Keep what ``model`` made of a meeting's lines, unless the meeting is not as ``row``
        any more (its words changed, it was made private): it is read again then, or never."""

        with self._connect() as connection:
            kept = connection.execute(
                f"""INSERT OR REPLACE INTO line_vectors (transcript_id, model, lines_key, vectors)
                    SELECT id, ?, ?, ? FROM transcripts
                    WHERE id = ? AND text = ? AND metadata_json = ? AND edited_at IS ?
                      AND {self._ASKABLE}""",
                (
                    model,
                    key,
                    vectors,
                    row["id"],
                    row["text"],
                    row["metadata_json"],
                    row.get("edited_at"),
                ),
            )
        return kept.rowcount > 0

    def line_vectors(self, model: str) -> Iterator[tuple[int, str, bytes]]:
        """What is kept of each meeting Ask may read: its id, its lines' key and vectors."""

        with self._connect() as connection:
            kept = [
                row[0]
                for row in connection.execute(
                    "SELECT transcript_id FROM line_vectors WHERE model = ?", (model,)
                )
            ]
            for first in range(0, len(kept), self._ASK_BATCH):
                some = self._may_ask(connection, kept[first : first + self._ASK_BATCH])
                yield from connection.execute(
                    f"""SELECT transcript_id, lines_key, vectors FROM line_vectors
                        WHERE model = ? AND transcript_id IN ({", ".join("?" * len(some))})""",
                    (model, *some),
                ).fetchall()

    def forget_vectors(self, transcript_id: int | None = None) -> int:
        """Delete one meeting's vectors, or every meeting's; how many meetings had some."""

        with self._connect() as connection:
            if transcript_id is None:
                return connection.execute("DELETE FROM line_vectors").rowcount
            return connection.execute(
                "DELETE FROM line_vectors WHERE transcript_id = ?", (transcript_id,)
            ).rowcount

    def last_dictation(self) -> dict[str, object] | None:
        """The newest non-empty dictation made in Talkies, cancelled or not.

        Rows imported from another app (Wispr Flow) are left out: an import adds old
        dictations with newer ids, and Paste Last must still paste what was said last here.
        """

        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """SELECT * FROM transcripts
                   WHERE mode = 'dictation' AND trim(coalesce(text, '')) != ''
                     AND NOT (json_valid(metadata_json)
                              AND json_extract(metadata_json, '$.source') IS NOT NULL)
                   ORDER BY id DESC LIMIT 1"""
            ).fetchone()
        return dict(row) if row else None

    def recent_dictations(
        self, since: datetime, limit: int, *, waits: float | None = None
    ) -> list[dict[str, object]]:
        """The last ``limit`` non-empty dictations made in Talkies since then, newest first,
        cancelled or not; the last one always, however old it is (``last_dictation``). ``waits``:
        seconds for another's change to end, for who can't wait as long as the others."""

        with self._connect(waits) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT * FROM transcripts
                   WHERE mode = 'dictation' AND trim(coalesce(text, '')) != ''
                     AND NOT (json_valid(metadata_json)
                              AND json_extract(metadata_json, '$.source') IS NOT NULL)
                   ORDER BY id DESC LIMIT ?""",
                (max(1, limit),),
            ).fetchall()
        then = [datetime.fromisoformat(str(row["created_at"])).astimezone() for row in rows]
        return [dict(row) for at, row in enumerate(rows) if not at or then[at] >= since]

    def get(self, transcript_id: int) -> dict[str, object] | None:
        if isinstance(transcript_id, int) and abs(transcript_id) >= 1 << 63:
            return None  # more than SQLite can be asked for
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                f"{self._select(connection)} WHERE id = ?", (transcript_id,)
            ).fetchone()
        return dict(row) if row else None

    # Folders -----------------------------------------------------------------------------------

    def folders(self, *, include_private: bool = True) -> list[dict[str, object]]:
        """Every folder, by name, with how many items are in it (as History counts them;
        without private ones, for an assistant, when ``include_private`` is False: a folder that
        holds nothing else is left out then, as its name may say what they are about)."""

        hidden = "" if include_private else f" AND {self._NOT_PRIVATE} AND {self._NOT_DISCARDED}"
        with self._connect() as connection:
            if not self._has_folders(connection):
                return []
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""SELECT f.id, f.name, f.rule, f.created_at,
                       (SELECT COUNT(*) FROM transcripts
                        WHERE folder_id = f.id AND {self._NOT_EMPTY}{hidden}) AS count,
                       (SELECT COUNT(*) FROM transcripts
                        WHERE folder_id = f.id AND mode = 'meeting' AND {self._NOT_DISCARDED}
                        AND {self._NOT_EMPTY}{hidden}) AS meetings,
                       EXISTS (SELECT 1 FROM transcripts WHERE folder_id = f.id) AS used
                    FROM folders f ORDER BY f.name COLLATE NOCASE"""
            ).fetchall()
        folders = [dict(row) for row in rows]
        shown = [f for f in folders if include_private or f["count"] or not f["used"]]
        return [{key: value for key, value in f.items() if key != "used"} for f in shown]

    def folder(self, key: int | str) -> dict[str, object] | None:
        """A folder by id, or by name in any case (as SQLite's NOCASE compares names, the
        same comparison that keeps names unique)."""

        if isinstance(key, str) and key.strip().isdigit():
            key = int(key.strip())
        with self._connect() as connection:
            if not self._has_folders(connection):
                return None
            if isinstance(key, int):
                found = connection.execute("SELECT id FROM folders WHERE id = ?", (key,))
            else:
                found = connection.execute(
                    "SELECT id FROM folders WHERE name = ? COLLATE NOCASE", (key.strip(),)
                )
            row = found.fetchone()
        if row is None:
            return None
        return next((f for f in self.folders() if f["id"] == row[0]), None)

    @staticmethod
    def _folder_name(name: object) -> str:
        clean = " ".join(str(name or "").split())
        if not clean:
            raise ValueError("Give the folder a name")
        if len(clean) > MAX_FOLDER_NAME:
            raise ValueError(f"A folder's name is at most {MAX_FOLDER_NAME} characters")
        return clean

    @staticmethod
    def _folder_rule(rule: object) -> str:
        clean = " ".join(str(rule or "").split())
        if len(clean) > MAX_FOLDER_RULE:
            raise ValueError(f"A rule is at most {MAX_FOLDER_RULE} characters")
        return clean

    def _taken(self, name: str) -> ValueError:
        existing = self.folder(name)
        return ValueError(
            f"There is already a folder called {existing['name'] if existing else name}"
        )

    def create_folder(self, name: object, rule: object = "") -> dict[str, object]:
        clean, clean_rule = self._folder_name(name), self._folder_rule(rule)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "INSERT INTO folders (name, rule, created_at) VALUES (?, ?, ?)",
                    (clean, clean_rule, datetime.now().astimezone().isoformat(timespec="seconds")),
                )
        except sqlite3.IntegrityError:
            raise self._taken(clean) from None
        made = self.folder(int(cursor.lastrowid))
        assert made is not None
        return made

    def update_folder(
        self, folder_id: int, *, name: object = None, rule: object = None
    ) -> dict[str, object]:
        """Rename a folder, or change its rule (None leaves either as it is)."""

        changes: dict[str, str] = {}
        if name is not None:
            changes["name"] = self._folder_name(name)
        if rule is not None:
            changes["rule"] = self._folder_rule(rule)
        if changes:
            sets = ", ".join(f"{key} = ?" for key in changes)
            try:
                with self._connect() as connection:
                    cursor = connection.execute(
                        f"UPDATE folders SET {sets} WHERE id = ?", (*changes.values(), folder_id)
                    )
            except sqlite3.IntegrityError:
                raise self._taken(changes["name"]) from None
            if not cursor.rowcount:
                raise ValueError("That folder no longer exists")
        folder = self.folder(folder_id)
        if folder is None:
            raise ValueError("That folder no longer exists")
        return folder

    def in_folder(self, folder_id: int) -> list[int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM transcripts WHERE folder_id = ? ORDER BY id", (folder_id,)
            )
            return [int(row[0]) for row in rows]

    def restore_folder(
        self, folder_id: int, name: object, rule: object, transcript_ids: Sequence[int]
    ) -> dict[str, object]:
        """A deleted folder as it was, by its own number, with what was in it: whatever hasn't
        been filed elsewhere since."""

        clean, clean_rule = self._folder_name(name), self._folder_rule(rule)
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT INTO folders (id, name, rule, created_at) VALUES (?, ?, ?, ?)",
                    (
                        folder_id,
                        clean,
                        clean_rule,
                        datetime.now().astimezone().isoformat(timespec="seconds"),
                    ),
                )
                connection.executemany(
                    "UPDATE transcripts SET folder_id = ? WHERE id = ? AND folder_id IS NULL",
                    [(folder_id, int(one)) for one in transcript_ids],
                )
        except sqlite3.IntegrityError:
            raise self._taken(clean) from None
        folder = self.folder(folder_id)
        assert folder is not None
        return folder

    def delete_folder(self, folder_id: int) -> int:
        """Delete a folder; what was in it stays in History, in no folder. How many items."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._unfile(connection, "folder_id = ?", (folder_id,))
            moved = connection.execute(
                "UPDATE transcripts SET folder_id = NULL WHERE folder_id = ?", (folder_id,)
            ).rowcount
            if not connection.execute("DELETE FROM folders WHERE id = ?", (folder_id,)).rowcount:
                raise ValueError("That folder no longer exists")
        return moved

    @staticmethod
    def _unfile(connection: sqlite3.Connection, where: str, values: Sequence[int]) -> None:
        """Note when these dictations leave their folder, just before they do: the time they are
        kept for (_OLD_DICTATION) starts anew."""

        connection.execute(
            "UPDATE transcripts SET metadata_json = json_set(metadata_json, '$.unfiled', ?) "
            f"WHERE {where} AND folder_id IS NOT NULL AND mode IN ('dictation', 'command') "
            "AND json_valid(metadata_json) AND json_type(metadata_json) = 'object'",
            (datetime.now().astimezone().isoformat(timespec="seconds"), *values),
        )

    def move_to_folder(self, transcript_ids: list[int], folder_id: int | None) -> int:
        """File these items in a folder (None: take them out of theirs). How many moved."""

        ids = sorted({int(item) for item in transcript_ids})
        if not ids:
            return 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if (
                folder_id is not None
                and not connection.execute(
                    "SELECT 1 FROM folders WHERE id = ?", (folder_id,)
                ).fetchone()
            ):
                raise ValueError("That folder no longer exists")
            marks = ", ".join("?" for _ in ids)
            found = {
                row[0]
                for row in connection.execute(
                    f"SELECT id FROM transcripts WHERE id IN ({marks})", ids
                )
            }
            if missing := [item for item in ids if item not in found]:
                # All or none: the window and the CLI say every item moved.
                raise ValueError(f"No item {', '.join(map(str, missing))} in History")
            if folder_id is None:
                self._unfile(connection, f"id IN ({marks})", ids)
            cursor = connection.execute(
                f"UPDATE transcripts SET folder_id = ? WHERE id IN ({marks})", (folder_id, *ids)
            )
        return cursor.rowcount

    def apply_folder_rules(self, transcript_id: int) -> dict[str, object] | None:
        """File a meeting by the folder rules ("title contains ..."), unless it is filed
        already: the folder it went in, or None. The first folder by name whose rule matches."""

        row = self.get(transcript_id)
        if row is None or row.get("mode") != "meeting" or row.get("folder_id") is not None:
            return None
        folder = self.folder_by_rule(meeting_title(row))
        if folder is None:
            return None
        with self._connect() as connection:
            # Only if still in no folder: a move by hand meanwhile wins.
            moved = connection.execute(
                "UPDATE transcripts SET folder_id = ? WHERE id = ? AND folder_id IS NULL"
                " AND EXISTS (SELECT 1 FROM folders WHERE id = ?)",
                (folder["id"], transcript_id, folder["id"]),
            ).rowcount
        return folder if moved else None

    def folder_by_rule(self, title: str) -> dict[str, object] | None:
        """The folder whose rule a meeting's title fits: the first by name."""

        title = title.casefold()
        for folder in self.folders():
            rule = str(folder["rule"] or "").casefold()
            if rule and rule in title:
                return folder
        return None

    def save_many(self, items: list[dict[str, Any]]) -> int:
        """Insert many finished transcripts in one transaction (an import). An ``audio_path``
        is of a recording already in Talkies' own folder."""

        with self._connect() as connection:
            connection.executemany(
                f"""INSERT INTO transcripts
                   (id, created_at, mode, text, audio_path, note_path, metadata_json,
                    status, raw_text, duration_seconds, app_name)
                   VALUES ({self._NUMBER}, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)""",
                [
                    (
                        item["created_at"].isoformat(timespec="seconds"),
                        item["mode"],
                        item["text"],
                        str(item["audio_path"]) if item.get("audio_path") else None,
                        json.dumps(item.get("metadata") or {}, sort_keys=True),
                        item.get("status", "saved"),
                        item.get("raw_text"),
                        item.get("duration_seconds"),
                        item.get("app_name"),
                    )
                    for item in items
                ],
            )
        return len(items)

    def imported_ids(self, source: str) -> set[str]:
        """The ids, in their own app, of transcripts imported from ``source``."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT metadata_json FROM transcripts WHERE metadata_json LIKE ?",
                (f'%"source": "{source}"%',),
            ).fetchall()
        ids = set()
        for (raw,) in rows:
            metadata = json.loads(raw or "{}")
            if metadata.get("source") == source and metadata.get("source_id"):
                ids.add(str(metadata["source_id"]))
        return ids

    # What `talkies import` and "Move from another app" added, which they mark "imported". What
    # `talkies import-wispr` added has only a source, and was never offered to be taken out.
    _IMPORTED = (
        "json_valid(metadata_json) AND json_extract(metadata_json, '$.source') = ? "
        "AND json_extract(metadata_json, '$.imported') IS NOT NULL"
    )

    def imported_rows(self, source: str) -> list[ImportedRow]:
        """The History rows an import from ``source`` added, each with whether the user has
        worked on it since. Every one is read whole: for when that is asked, not for a list."""

        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"SELECT * FROM transcripts WHERE {self._IMPORTED}", (source,)
            )
            return [ImportedRow(row["id"], row["mode"], _worked_on(row)) for row in rows]

    def delete_imported(
        self, source: str, ids: set[int], *, worked_on: bool = False
    ) -> list[dict[str, object]]:
        """Delete those of ``ids`` that an import from ``source`` added, with their voice
        samples, in one transaction; the rows as they were, for their files to be removed. One
        the user has worked on, even a moment ago, stays unless ``worked_on``."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.row_factory = sqlite3.Row
            rows = [
                row
                for row in connection.execute(
                    f"SELECT * FROM transcripts WHERE {self._IMPORTED}", (source,)
                )
                if row["id"] in ids and (worked_on or not _worked_on(row))
            ]
            gone = [(row["id"],) for row in rows]
            connection.executemany("DELETE FROM voice_samples WHERE transcript_id = ?", gone)
            connection.executemany("DELETE FROM transcripts WHERE id = ?", gone)
        return [dict(row) for row in rows]

    def update_text(
        self, transcript_id: int, text: str, *, by_user: bool = True
    ) -> dict[str, object] | None:
        """New text for a transcript. ``by_user``: a fix the user made, marked as edited (and
        learnt from), and put in a meeting's lines too (fixed_lines.py); a spoken edit is not
        one, and leaves the mark as it was."""

        with self._connect() as connection:
            if not by_user:
                result = connection.execute(
                    "UPDATE transcripts SET text = ? WHERE id = ?", (text, transcript_id)
                )
                return self.get(transcript_id) if result.rowcount else None
            connection.execute("BEGIN IMMEDIATE")
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            result = connection.execute(
                "SELECT mode, text, edited_at, metadata_json FROM transcripts WHERE id = ?",
                (transcript_id,),
            ).fetchone()
            if result is None:
                return None
            mode, shown, edited_at, kept = result
            if mode == "meeting":
                metadata = json.loads(kept or "{}")
                row = {"text": shown, "edited_at": edited_at}
                if changes := fixed_lines.after_fix(row, metadata, text):
                    metadata |= changes
                    metadata = {
                        k: v for k, v in metadata.items() if v is not None or k not in changes
                    }
                    kept = json.dumps(metadata, sort_keys=True)
            connection.execute(
                "UPDATE transcripts SET text = ?, edited_at = ?, metadata_json = ? WHERE id = ?",
                (text, now, kept, transcript_id),
            )
        return self.get(transcript_id)

    def redact_text(
        self,
        transcript_id: int,
        phrase: str,
        *,
        was: dict[str, Any],
        revision: str,
        files: list[str],
    ) -> dict[str, object]:
        """Replace all exact occurrences and forget every local source and derived text.

        The whole source row is checked inside the write transaction. Search caches may have
        been filled meanwhile, so only the user-visible source columns form that comparison.
        """

        from .redaction import source_key

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.row_factory = sqlite3.Row
            found = connection.execute(
                "SELECT * FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()
            if found is None or source_key(dict(found)) != source_key(was):
                raise ValueError("The meeting changed. Preview the removal again")
            row = dict(found)
            old = json.loads(str(row.get("metadata_json") or "{}"))
            audio = [str(path) for path in (row.get("audio_path"), old.get("voices_audio")) if path]
            protect_redacted_audio(connection, audio)
            about = {
                "private": bool(old.get("private")),
                "redacted": revision,
                "redaction_cleanup_error": True,
                "redaction_left": sorted(set([*files, *old.get("redaction_left", [])])),
            }
            chats = list(old.get("redaction_chats") or [])
            if old.get("chat_thread") and old["chat_thread"] not in chats:
                chats.append(old["chat_thread"])
            if chats:
                about["redaction_chats"] = chats
            connection.execute(
                """UPDATE transcripts SET text = ?, raw_text = NULL, metadata_json = ?,
                   audio_path = NULL, note_path = NULL, app_name = NULL, edited_at = ?
                   WHERE id = ?""",
                (
                    str(row["text"]).replace(phrase, "[removed]"),
                    json.dumps(about, sort_keys=True),
                    datetime.now().astimezone().isoformat(timespec="microseconds"),
                    transcript_id,
                ),
            )
            connection.execute(
                "DELETE FROM voice_samples WHERE transcript_id = ?", (transcript_id,)
            )
            connection.execute("DELETE FROM own_todos WHERE transcript_id = ?", (transcript_id,))
        return self.get(transcript_id)

    def swap_text(
        self,
        transcript_id: int,
        now: Mapping[str, object],
        was: Mapping[str, object],
        about: Callable[[dict[str, Any]], Mapping[str, object]],
        *,
        expected: Mapping[str, object] | None = None,
    ) -> bool:
        """Put an item's text back as it ``was`` (taking_back.py), with the entries of its
        metadata that belong to it (``about``, told the metadata as it is; None takes one out).
        False, and nothing changed, unless its text is still what it is ``now``.
        ``expected`` optionally guards the source identity and metadata in the same transaction."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json, text, raw_text, edited_at, mode, status, audio_path, "
                "created_at, note_path FROM transcripts WHERE id = ?",
                (transcript_id,),
            ).fetchone()
            if row is None or row[1:4] != (now["text"], now["raw_text"], now["edited_at"]):
                return False
            if expected is not None:
                keys = ("metadata_json", "mode", "status", "audio_path", "created_at", "note_path")
                values = (row[0], *row[4:])
                if any(
                    key in expected and expected[key] != value
                    for key, value in zip(keys, values, strict=True)
                ):
                    return False
            metadata = json.loads(row[0] or "{}")
            changes = about(metadata)
            metadata = {**metadata, **changes}
            metadata = {k: v for k, v in metadata.items() if v is not None or k not in changes}
            connection.execute(
                """UPDATE transcripts SET text = ?, raw_text = ?, edited_at = ?, metadata_json = ?
                   WHERE id = ?""",
                (
                    was["text"],
                    was["raw_text"],
                    was["edited_at"],
                    json.dumps(metadata, sort_keys=True),
                    transcript_id,
                ),
            )
        return True

    def record_spoken_edit(
        self, transcript_id: int, text: str | None, record: dict[str, object]
    ) -> dict[str, object] | None:
        """A spoken edit, in one transaction: the new text (None: deleted, kept as cancelled)
        and the record of the edits, which holds the text as first pasted. Not the user's own
        fix: the edited mark (which teaches the dictionary) is left as it was."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()
            if row is None:
                return None
            metadata = json.loads(row[0] or "{}")
            metadata["spoken_edit"] = record
            if text is None:
                connection.execute(
                    "UPDATE transcripts SET status = 'cancelled', metadata_json = ? WHERE id = ?",
                    (json.dumps(metadata, sort_keys=True), transcript_id),
                )
            else:
                connection.execute(
                    "UPDATE transcripts SET text = ?, metadata_json = ? WHERE id = ?",
                    (text, json.dumps(metadata, sort_keys=True), transcript_id),
                )
        return self.get(transcript_id)

    def update_metadata_entry(
        self, transcript_id: int, key: str, entry_key: str, value: object
    ) -> dict[str, object] | None:
        """Set one entry of a dictionary in a transcript's metadata (one destination's send
        result in ``sends``, say) in one write transaction, keeping the others."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()
            if row is None:
                return None
            metadata = json.loads(row[0] or "{}")
            entries = metadata.get(key) if isinstance(metadata.get(key), dict) else {}
            metadata[key] = {**entries, entry_key: value}
            connection.execute(
                "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
                (json.dumps(metadata, sort_keys=True), transcript_id),
            )
        return metadata

    def update_metadata(
        self,
        transcript_id: int,
        changes: Mapping[str, object] | Callable[[dict[str, Any]], Mapping[str, object]],
        *,
        drop: tuple[str, ...] = (),
        only_if: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, object] | None:
        """Merge changes into a transcript's metadata (a meeting's write-up, say).

        Read and written in one write transaction: another writer (Private switched on while
        the voices are told apart, say) cannot slip in between and have its change undone.
        The optional guard and any changes computed from the latest row share that transaction.
        """

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.row_factory = sqlite3.Row
            columns = "*" if only_if or callable(changes) else "metadata_json"
            row = connection.execute(
                f"SELECT {columns} FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()
            if row is None or (only_if and not only_if(dict(row))):
                return None
            metadata = json.loads(row["metadata_json"] or "{}")
            metadata.update(changes(dict(row)) if callable(changes) else changes)
            for key in drop:
                metadata.pop(key, None)
            connection.execute(
                "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
                (json.dumps(metadata, sort_keys=True), transcript_id),
            )
        return self.get(transcript_id)

    def rework_metadata(
        self, transcript_id: int, change: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """``update_metadata`` with what ``change`` makes of the metadata as it is, in one write
        transaction; None takes an entry out. The metadata before and after, or None if there is no
        such transcript. What ``change`` raises leaves it as it was."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json FROM transcripts WHERE id = ?", (transcript_id,)
            ).fetchone()
            if row is None:
                return None
            before = json.loads(row[0] or "{}")
            changes = change(json.loads(row[0] or "{}"))
            after = {**before, **changes}
            after = {k: v for k, v in after.items() if v is not None or k not in changes}
            if after != before:
                connection.execute(
                    "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
                    (json.dumps(after, sort_keys=True), transcript_id),
                )
        return before, after

    def remember_voice(
        self,
        *,
        name: str,
        transcript_id: int,
        voice: str,
        seconds: float,
        embedding: list[float],
        source: str,
    ) -> None:
        """Keep a named voice from a meeting ("named" by the user, or "matched" by voice)."""

        with self._connect() as connection:
            connection.execute(
                """INSERT INTO voice_samples
                   (name, side, transcript_id, voice, seconds, embedding, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (transcript_id, voice) DO UPDATE SET
                     name = excluded.name, seconds = excluded.seconds,
                     embedding = excluded.embedding, source = excluded.source""",
                (
                    name,
                    voice.rsplit("-", 1)[0],
                    transcript_id,
                    voice,
                    float(seconds),
                    json.dumps(embedding),
                    source,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                ),
            )

    def forget_voice(self, transcript_id: int, voice: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM voice_samples WHERE transcript_id = ? AND voice = ?",
                (transcript_id, voice),
            )

    def forget_person(self, name: str) -> int:
        """Every voice sample with this name (any case); how many there were."""

        with self._connect() as connection:
            # Match diarize.profiles, including names SQLite's ASCII lower() cannot fold.
            connection.create_function("voice_key", 1, _of_bytes(str.casefold), deterministic=True)
            cursor = connection.execute(
                "DELETE FROM voice_samples WHERE side != 'you' "
                "AND voice_key(CAST(name AS BLOB)) = ?",
                (name.strip().casefold(),),
            )
        return cursor.rowcount

    def forget_typed_name(self, name: str, transcript_id: int | None = None) -> int:
        """Mark this name, typed during a call, as forgotten in the meetings (or the one) whose
        voices weren't told apart since: the name stays there, but nobody is learned from it
        when they are. How many voices were marked."""

        folded = " ".join(name.split()).casefold()
        marked = 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """SELECT id, metadata_json FROM transcripts
                   WHERE mode = 'meeting' AND (? IS NULL OR id = ?)
                     AND CASE WHEN json_valid(metadata_json) THEN EXISTS (
                       SELECT 1 FROM json_each(metadata_json, '$.voices')
                       WHERE type = 'object' AND json_extract(value, '$.live')) END""",
                (transcript_id, transcript_id),
            ).fetchall()
            for number, kept in rows:
                metadata = json.loads(kept)
                found = [
                    voice
                    for voice in metadata["voices"].values()
                    if isinstance(voice, dict)
                    and voice.get("live")
                    and not voice.get("forgotten")
                    and str(voice.get("name") or "").casefold() == folded
                ]
                if not found:
                    continue
                for voice in found:
                    voice["forgotten"] = True
                marked += len(found)
                connection.execute(
                    "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
                    (json.dumps(metadata, sort_keys=True), number),
                )
        return marked

    def forget_own_voice(self) -> int:
        """Remove owner enrollments, including samples on discarded dictations."""

        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM voice_samples WHERE side = 'you'")
        return cursor.rowcount

    def voice_samples(self, side: str = "them") -> list[dict[str, object]]:
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            # A discarded meeting's voices stop counting (and count again if it is restored).
            rows = connection.execute(
                """SELECT v.* FROM voice_samples v JOIN transcripts t ON t.id = v.transcript_id
                   WHERE v.side = ? AND t.status != 'cancelled' ORDER BY v.id""",
                (side,),
            ).fetchall()
        return [{**dict(row), "embedding": json.loads(row["embedding"])} for row in rows]

    def set_status(self, transcript_id: int, status: str) -> dict[str, object] | None:
        if status not in {"saved", "pasted", "cancelled", "failed"}:
            raise ValueError(f"Unknown transcript status: {status}")
        with self._connect() as connection:
            result = connection.execute(
                "UPDATE transcripts SET status = ? WHERE id = ?", (status, transcript_id)
            )
        return self.get(transcript_id) if result.rowcount else None

    def set_delivery(self, transcript_id: int, status: str) -> bool:
        """How a paste went ("pasted", "failed"), unless the item was discarded or deleted in
        History meanwhile: that stands. In one step, so that no discard comes in between."""

        if status not in {"pasted", "failed"}:
            raise ValueError(f"Unknown delivery status: {status}")
        with self._connect() as connection:
            result = connection.execute(
                "UPDATE transcripts SET status = ?, metadata_json = json_set(metadata_json, "
                "'$.delivery', json_object('state', ?, 'at', ?)) "
                "WHERE id = ? AND status != 'cancelled'",
                (status, status, datetime.now().astimezone().isoformat(), transcript_id),
            )
        return bool(result.rowcount)

    def copied_delivery(self, transcript_id: int, at: str) -> bool:
        """A confirmed failed paste was explicitly copied. Its status still says not pasted."""

        with self._connect() as connection:
            result = connection.execute(
                "UPDATE transcripts SET metadata_json = json_set(metadata_json, "
                "'$.delivery.copied_at', ?) WHERE id = ? AND " + self._DELIVERY_FAILED,
                (at, transcript_id),
            )
        return bool(result.rowcount)

    def delete_discarded(self, transcript_id: int) -> dict[str, object] | None:
        """Delete a discarded item's row and its voice samples, in one transaction; the row as
        it was, for its files to be removed (notefile.delete_meeting_assets). None, and nothing
        deleted, if it isn't there or isn't discarded (restored meanwhile, say)."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM transcripts WHERE id = ? AND status = 'cancelled'", (transcript_id,)
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "DELETE FROM voice_samples WHERE transcript_id = ?", (transcript_id,)
            )
            connection.execute("DELETE FROM transcripts WHERE id = ?", (transcript_id,))
        return dict(row)

    def join(
        self,
        first_id: int,
        second_id: int,
        *,
        text: str,
        raw_text: str,
        metadata: dict[str, object],
        duration_seconds: float,
        unchanged: tuple[str, str],
    ) -> dict[str, object] | None:
        """Put the joined meeting (joining.py) in the first's row and delete the second's, in one
        transaction. None, and nothing changed, when either row's metadata isn't what it was
        when they were read (``unchanged``), or one is gone."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for row_id, before in zip((first_id, second_id), unchanged, strict=True):
                now = connection.execute(
                    "SELECT metadata_json FROM transcripts WHERE id = ? AND status = 'saved'",
                    (row_id,),
                ).fetchone()
                if now is None or now[0] != before:
                    return None
            connection.execute(
                """UPDATE transcripts SET text = ?, raw_text = ?, metadata_json = ?,
                          duration_seconds = ?, folder_id = COALESCE(folder_id,
                              (SELECT folder_id FROM transcripts WHERE id = ?))
                   WHERE id = ?""",
                (
                    text,
                    raw_text,
                    json.dumps(metadata, sort_keys=True),
                    duration_seconds,
                    second_id,
                    first_id,
                ),
            )
            connection.execute("DELETE FROM voice_samples WHERE transcript_id = ?", (second_id,))
            # Its to-dos added by hand, their moments moved as its lines are.
            connection.execute(
                """UPDATE own_todos SET transcript_id = ?1, start = start + ?3 -
                          (SELECT coalesce(duration_seconds, 0) FROM transcripts WHERE id = ?2),
                          end = end + ?3 -
                          (SELECT coalesce(duration_seconds, 0) FROM transcripts WHERE id = ?2)
                   WHERE transcript_id = ?2""",
                (first_id, second_id, duration_seconds),
            )
            connection.execute("DELETE FROM transcripts WHERE id = ?", (second_id,))
        return self.get(first_id)

    def outlines(self) -> list[dict[str, Any]]:
        """Every row History has something of, oldest first, without its words: what it is, how
        long its text is, and whether it is private or discarded. For saying what there is, and
        taking it out (takeout.py)."""

        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""SELECT id, mode, status, created_at, audio_path,
                       length(text) + length(coalesce(raw_text, '')) AS words,
                       length(metadata_json) AS about,
                       NOT {self._NOT_PRIVATE} AS private, NOT {self._NOT_DISCARDED} AS discarded
                    FROM transcripts WHERE {self._NOT_EMPTY} ORDER BY created_at, id"""
            ).fetchall()
        return [dict(row) for row in rows]

    def files_in_use(self) -> set[str]:
        """Every recording and note a History row names (with its voices audio): a file one
        row shares with another is never removed with it."""

        with self._connect() as connection:
            rows = connection.execute(
                """SELECT audio_path, note_path,
                          CASE WHEN json_valid(metadata_json)
                               THEN json_extract(metadata_json, '$.voices_audio') END
                   FROM transcripts"""
            ).fetchall()
        return {str(value) for row in rows for value in row if value}

    def update_transcription(
        self,
        transcript_id: int,
        *,
        text: str,
        raw_text: str,
        metadata: dict[str, object],
        status: str | None,
        note_path: Path | None,
        keep: tuple[str, ...] = (),
        was: dict[str, object] | None = None,
        edited_at: str | None = None,
    ) -> dict[str, object] | None:
        """A new transcription of a recording. ``keep``: metadata the user made (notes,
        Private...), taken from the row as it is now, not as it was when transcribing began.
        ``status``: None leaves it as it is now. ``was``: the row as it was when transcribing
        began; if it has been discarded, its text changed or its recording deleted since, nothing
        is saved (None).
        ``edited_at``: when the user corrected this text, for one that is put back."""

        if status not in {None, "saved", "pasted", "cancelled", "failed"}:
            raise ValueError(f"Unknown transcript status: {status}")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                f"SELECT metadata_json, status, audio_path, {', '.join(TEXT_COLUMNS)} "
                "FROM transcripts WHERE id = ?",
                (transcript_id,),
            ).fetchone()
            if row is None:
                return None
            if was is not None and (
                (row[1] == "cancelled" and was["status"] != "cancelled")
                or (was["audio_path"] and not row[2])
                or tuple(row[3:]) != tuple(was[key] for key in TEXT_COLUMNS)
            ):
                return None
            current = json.loads(row[0] or "{}")
            keep = (*keep, "unfiled")  # when it left its folder
            metadata = {key: value for key, value in metadata.items() if key not in keep}
            metadata.update({key: current[key] for key in keep if key in current})
            result = connection.execute(
                """UPDATE transcripts
                   SET text = ?, raw_text = ?, metadata_json = ?, status = COALESCE(?, status),
                       note_path = COALESCE(?, note_path), edited_at = ?
                   WHERE id = ?""",
                (
                    text,
                    raw_text,
                    json.dumps(metadata, sort_keys=True),
                    status,
                    str(note_path) if note_path else None,
                    edited_at,
                    transcript_id,
                ),
            )
        return self.get(transcript_id) if result.rowcount else None

    # The sound a meeting keeps only until its voices are told apart.
    _VOICES_AUDIO = """CASE WHEN mode = 'meeting' AND instr(metadata_json, '"voices_audio"') > 0
        AND json_valid(metadata_json) THEN json_extract(metadata_json, '$.voices_audio') END"""

    def find_moved(self, data: Path) -> int:
        """Point the history at its recordings and notes after it was copied together with them to
        another home folder: each row has their full paths. A file that isn't where its row says,
        and is at the same place within ``data``, Talkies' folder here, is that row's, unless
        another row has it already. Returns how many rows changed."""

        inside = f"{data}{os.sep}"
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""SELECT id, audio_path, note_path, {self._VOICES_AUDIO} AS voices
                    FROM transcripts
                    WHERE substr(audio_path, 1, :long) != :inside
                       OR substr(note_path, 1, :long) != :inside
                       OR substr(voices, 1, :long) != :inside""",
                {"inside": inside, "long": len(inside)},
            ).fetchall()
            here = _Moved(data)
            moved = {
                old: new
                for row in rows
                for old in (row["audio_path"], row["note_path"], row["voices"])
                if isinstance(old, str) and old and (new := here.to(old)) is not None
            }
            if not moved:
                return 0
            connection.execute("BEGIN IMMEDIATE")
            taken = {
                path
                for row in connection.execute(
                    f"SELECT audio_path, note_path, {self._VOICES_AUDIO} FROM transcripts"
                )
                for path in row
            }
            moved = {old: new for old, new in moved.items() if new not in taken}
            changed = 0
            for row in rows:
                found = False
                for column, new_value in (
                    ("audio_path", "?"),
                    ("note_path", "?"),
                    ("voices", "json_set(metadata_json, '$.voices_audio', ?)"),
                ):
                    if row[column] in moved:
                        name = "metadata_json" if column == "voices" else column
                        connection.execute(
                            f"UPDATE transcripts SET {name} = {new_value} WHERE id = ?",
                            (moved[row[column]], row["id"]),
                        )
                        found = True
                changed += found
            connection.commit()
        for row in rows:
            audio, note = row["audio_path"], row["note_path"]
            if audio in moved and note:
                notefile.moved_audio(Path(moved.get(note, note)), audio, moved[audio])
        return changed

    def release_redacted_audio(self, paths: list[str]) -> None:
        """Retire recovery exclusions only for files whose removal succeeded."""

        if paths:
            with self._connect() as connection:
                connection.executemany(
                    "DELETE FROM meta WHERE key = ?",
                    [(_redacted_audio_key(path),) for path in paths],
                )

    def recover_orphaned_audio(self, recordings: Path) -> list[int]:
        """Add history rows for recordings whose transcription never finished.

        A crash or restart during transcription leaves the WAV on disk with no row,
        which hides it from the dashboard. Recovered rows are marked failed so they
        can be retried. What the user set while recording (Private, typed notes), and the mode
        of a dictation, come from the recording's sidecar; a meeting or note without a readable
        one is kept private.
        One that can't be saved, on a full disk say, stays as it is for the next start, and
        its sidecar with it. Those older than a history begun anew (history_rescue.py) are all
        private: what said so is gone.
        """
        if not recordings.is_dir():
            return []
        with self._connect() as connection:
            known = {
                row[0]
                for row in connection.execute(
                    """SELECT audio_path FROM transcripts WHERE audio_path IS NOT NULL
                       UNION SELECT json_extract(metadata_json, '$.voices_audio')
                       FROM transcripts WHERE json_valid(metadata_json)
                         AND json_extract(metadata_json, '$.voices_audio') IS NOT NULL"""
                )
            }
            redacted = {
                row[0]
                for row in connection.execute(
                    "SELECT key FROM meta WHERE key GLOB 'redacted_audio:*'"
                )
            }
            row = connection.execute("SELECT value FROM meta WHERE key = ?", (BEGUN_ANEW,))
            begun = row.fetchone()
        begun_anew = datetime.fromisoformat(begun[0]) if begun else None
        recovered: list[int] = []
        waiting: dict[Path, Exception] = {}  # sidecars of those that couldn't be saved now
        for path in sorted(recordings.glob("*.wav")):
            if str(path) in known or (redacted and _redacted_audio_key(path) in redacted):
                continue
            try:
                # Once one has waited for another program in vain, the rest don't.
                added = self._recover(path, begun_anew, wait=0.0 if waiting else None)
            except Exception as exc:  # noqa: BLE001 - one is no reason to lose the others
                waiting[recording_sidecar(path)] = exc
                continue
            if added is not None:
                recovered.append(added)
        if waiting:
            LOG.warning(
                "%d recording(s) couldn't be put in History, and are tried again at the next "
                "start: %s",
                len(waiting),
                next(iter(waiting.values())),
            )
        for sidecar in recordings.glob("*.json"):
            if sidecar not in waiting:
                # Its recording is in history now (or gone): nothing left to recover it for.
                sidecar.unlink(missing_ok=True)
        return recovered

    def _recover(
        self, path: Path, begun_anew: datetime | None, *, wait: float | None
    ) -> int | None:
        """The recording's row, unless there is nothing in it."""

        if path.stat().st_size <= EMPTY_WAV_BYTES:
            return None
        created_at, mode = _recording_identity(path)
        lost = begun_anew is not None and created_at < begun_anew
        health = inspect_audio(path)
        if health["signal"] == "empty":
            return None
        metadata: dict[str, object] = {
            "error": "Its words were lost with the damaged history. Audio recovered."
            if lost
            else "Transcription was interrupted. Audio recovered.",
            "recovery": {**health, "reason": "interrupted", "wall_seconds": None},
        }
        if mode in {"note", "meeting"}:
            kept = read_sidecar(path)
            notes = str(kept.get("notes") or "").strip() if kept else ""
            if notes:
                metadata["notes"] = notes
                if isinstance(kept.get("note_times"), list):  # when each line was typed (typed.py)
                    metadata["note_times"] = kept["note_times"]
            # Fail closed: unknown means private, until the user says otherwise.
            metadata["private"] = kept.get("private") is not False if kept else True
            chat = str(kept.get("chat_thread") or "") if kept else ""
            if chat and all(ch in "0123456789abcdef" for ch in chat):
                metadata["chat_thread"] = chat  # its chat, to read on or clear
            if kept and isinstance(kept.get("pauses"), list) and kept["pauses"]:
                metadata["pauses"] = kept["pauses"]
        else:
            if lost:
                metadata["private"] = True
            made_in = (read_sidecar(path) or {}).get("dictation_mode")
            if isinstance(made_in, dict):
                # Cleaned in it when it is transcribed (modes.of_row).
                metadata["dictation_mode"] = made_in
        return self.save(
            mode=mode,
            text="",
            audio_path=path,
            note_path=None,
            metadata=metadata,
            status="failed",
            duration_seconds=health["audio_seconds"] or _wav_seconds(path),
            created_at=created_at,
            wait=wait,
        )

    def stats(self) -> dict[str, object]:
        """What the window polls every few seconds: counts, and the dictations' words and pace.
        Added up in SQL from each row's counted words, and the counts of everything but
        dictations from an index: no meeting's text is read (a dictation or note saved or
        changed since is counted once, here)."""

        now = datetime.now().astimezone()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week = now - timedelta(days=7)
        # As _valid_wpm_duration has it: at least a second, finite (9e999 is SQLite's infinity;
        # NaN is stored as NULL), at most MAX_PLAUSIBLE_WPM.
        timed = (
            f"words > 0 AND duration_seconds >= {MIN_WPM_SAMPLE_SECONDS} "
            "AND duration_seconds < 9e999 "
            f"AND words * 60.0 / duration_seconds <= {MAX_PLAUSIBLE_WPM}"
        )
        with self._connect() as connection:
            self._words(connection)
            words = self._words_sql(connection)
            not_empty = self._not_empty(connection)
            # Both counts from one snapshot of the history, not two moments apart.
            connection.execute("BEGIN")
            # Only dictations can be empty (_NOT_EMPTY): the rest are counted from the index.
            others = connection.execute(
                "SELECT mode, status, COUNT(*) FROM transcripts WHERE mode != 'dictation' "
                "GROUP BY mode, status"
            ).fetchall()
            dictations = connection.execute(
                f"""SELECT status, COUNT(*),
                          coalesce(sum(CASE WHEN julianday(created_at) >= julianday(?)
                                       THEN words END), 0),
                          coalesce(sum(CASE WHEN julianday(created_at) >= julianday(?)
                                       THEN words END), 0),
                          coalesce(sum(words), 0),
                          coalesce(sum(CASE WHEN {timed} THEN words END), 0),
                          coalesce(sum(CASE WHEN {timed} THEN duration_seconds END), 0.0)
                   FROM (SELECT status, created_at, duration_seconds, {words} AS words
                         FROM transcripts WHERE mode = 'dictation' AND {not_empty})
                   GROUP BY status""",
                (today.isoformat(), week.isoformat()),
            ).fetchall()
            connection.commit()
        by_status: dict[str, int] = {}
        by_mode: dict[str, int] = {}
        for mode, status, count in [*others, *(("dictation", *row[:2]) for row in dictations)]:
            by_status[status] = by_status.get(status, 0) + count
            by_mode[mode] = by_mode.get(mode, 0) + count
        # A failed dictation has no words to count; a discarded one is in History, to restore,
        # but no longer counts.
        counted = [row[2:] for row in dictations if row[0] not in {"failed", "cancelled"}]
        words_today, words_week, total_words, wpm_words = (
            sum(row[index] for row in counted) for index in range(4)
        )
        speaking_seconds = float(sum(row[4] for row in counted))
        average_wpm = round(wpm_words * 60 / speaking_seconds) if speaking_seconds else 0
        return {
            "words_today": words_today,
            "words_week": words_week,
            "speaking_seconds": round(speaking_seconds, 1),
            "average_wpm": average_wpm,
            "words_per_minute": average_wpm,
            "total_words": total_words,
            "by_status": by_status,
            "by_mode": by_mode,
            "count": sum(by_status.values()),
            "to_retry": (self.to_retry() or {"count": 0})["count"]
            if by_status.get("failed")
            else 0,
        }

    def spoken(self, now: datetime) -> list[dict[str, Any]]:
        """Every dictation and voice note kept: when, how many words, how long, into which app.
        Days and hours are ``now``'s timezone's."""

        with self._connect() as connection:
            self._words(connection)
            rows = connection.execute(
                f"""SELECT created_at, {self._words_sql(connection)}, duration_seconds, mode,
                          status, app_name, edited_at
                   FROM transcripts WHERE status NOT IN ('failed', 'cancelled')
                   AND mode IN ('dictation', 'note')
                   AND {self._not_empty(connection)}"""
            ).fetchall()
        entries = []
        for created, words, duration, mode, _status, app_name, edited_at in rows:
            stamp = _local_stamp(created, now)
            if stamp is None or stamp > now + timedelta(minutes=5):
                continue
            words = int(words or 0)
            entries.append(
                {
                    "stamp": stamp,
                    "day": stamp.date(),
                    "words": words,
                    "seconds": _valid_wpm_duration(duration, words),
                    "mode": mode,
                    "app": VOICE_NOTES_APP if mode == "note" else (app_name or "Other apps"),
                    "edited": bool(edited_at),
                }
            )
        return entries

    def meeting_times(self, now: datetime) -> list[tuple[date, float]]:
        """The day of every meeting kept, and how many seconds it was recorded for."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT created_at, duration_seconds FROM transcripts "
                f"WHERE mode = 'meeting' AND status NOT IN ('failed', 'cancelled') "
                f"AND {self._NOT_EMPTY}"
            ).fetchall()
        stamps = [(_local_stamp(created, now), seconds) for created, seconds in rows]
        return [(at.date(), float(seconds or 0)) for at, seconds in stamps if at is not None]

    def insights(
        self, days: int = 7, now: datetime | None = None, *, typing_wpm: int = TYPING_WPM
    ) -> dict[str, object]:
        """Aggregate history for the Home and Insights pages; everything stays on this device.

        ``days`` picks the range the headline numbers cover (0 means all time). The daily series
        always covers the last 30 days and the weekly series the last 12 rolling weeks, so the
        charts keep their shape whichever range is picked; ``bars`` follows the range (_bars).
        ``active_days`` counts dates with saved words, including imports and private recordings.
        ``latest_day`` leaves private recordings out because it opens an update to share.
        ``failed`` includes recognition and delivery problems. Time saved: each dictation
        in the range with a speaking time to measure, typed at ``typing_wpm`` against said in that
        time (never below nothing); voice notes are thinking aloud, not text that would be typed.
        ``meetings`` separately counts completed, nonprivate calls with a transcript and whether
        they have write-up notes. These calls never contribute to the dictation figures.
        """
        # Bucket days and hours in the caller's timezone (the machine's own when none is given).
        now = now if now is not None and now.tzinfo else (now or datetime.now()).astimezone()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        typing_wpm = typing_wpm if typing_wpm > 0 else TYPING_WPM
        entries = self.spoken(now)
        with self._connect() as connection:
            # Read only small flags, not transcript text or large meeting metadata. These
            # distinguish delivery from recognition and keep shared-day links privacy-aware.
            outcomes = connection.execute(
                f"""SELECT created_at, mode, status, {self._words_sql(connection)},
                           {self._NOT_PRIVATE},
                           CASE WHEN json_valid(metadata_json) THEN
                             json_extract(metadata_json, '$.source') IS NOT NULL ELSE 0 END,
                           CASE WHEN json_valid(metadata_json) THEN
                             ({self._DELIVERY_FAILED}) ELSE 0 END,
                           CASE WHEN json_valid(metadata_json) THEN
                             json_extract(metadata_json, '$.delivery.copied_at') IS NOT NULL
                             ELSE 0 END
                    FROM transcripts WHERE mode IN ('dictation', 'note')
                    AND status != 'cancelled'"""
            ).fetchall()
            meeting_rows = connection.execute(
                f"""SELECT created_at,
                           CASE WHEN json_valid(metadata_json) THEN
                             json_type(metadata_json, '$.summary') = 'text'
                             AND trim(coalesce(json_extract(metadata_json, '$.summary'), ''),
                                      char(9) || char(10) || char(13) || ' ') != ''
                           ELSE 0 END
                    FROM transcripts WHERE mode = 'meeting'
                    AND status IN ('saved', 'pasted') AND {self._NOT_PRIVATE}
                    AND trim(coalesce(text, ''), char(9) || char(10) || char(13) || ' ') != ''"""
            ).fetchall()
        dated = [
            (stamp.date(), *row[1:])
            for row in outcomes
            if (stamp := _local_stamp(row[0], now)) is not None
            and stamp <= now + timedelta(minutes=5)
        ]
        failed_days = [
            day for day, mode, status, *_ in dated if mode == "dictation" and status == "failed"
        ]
        first_day = min([entry["day"] for entry in entries] + failed_days, default=today.date())
        if days > 0:
            start = today.date() - timedelta(days=days - 1)
            previous = [e for e in entries if start - timedelta(days=days) <= e["day"] < start]
        else:
            start = first_day
            previous = []
        current = [entry for entry in entries if entry["day"] >= start]
        # An all-time meeting range must also include calls older than the first dictation.
        meetings = [
            bool(written)
            for created, written in meeting_rows
            if (stamp := _local_stamp(created, now)) is not None
            and stamp <= now + timedelta(minutes=5)
            and (days == 0 or stamp.date() >= start)
        ]
        words = sum(entry["words"] for entry in current)
        dictations = [entry for entry in current if entry["mode"] == "dictation"]
        current_outcomes = [row for row in dated if row[0] >= start]
        saved_outcomes = [row for row in current_outcomes if row[2] != "failed" and row[3] > 0]
        latest_day = max((row[0] for row in saved_outcomes if row[4]), default=None)
        # Pace is about dictation: voice notes include thinking pauses and would drag it down.
        wpm = _pace(dictations)
        saved_minutes = sum(
            max(0.0, entry["words"] / typing_wpm - float(entry["seconds"]) / 60)
            for entry in dictations
            if entry["seconds"]
        )

        daily_totals: dict[object, int] = {}
        for entry in entries:
            daily_totals[entry["day"]] = daily_totals.get(entry["day"], 0) + entry["words"]
        daily = []
        for offset in range(INSIGHT_DAYS - 1, -1, -1):
            day = today.date() - timedelta(days=offset)
            daily.append({"date": day.isoformat(), "words": daily_totals.get(day, 0)})

        weekly = []
        for index in range(INSIGHT_WEEKS - 1, -1, -1):
            week_end = today.date() - timedelta(days=7 * index)
            week_start = week_end - timedelta(days=6)
            week = [e for e in entries if week_start <= e["day"] <= week_end]
            week_dictations = [e for e in week if e["mode"] == "dictation"]
            weekly.append(
                {
                    "start": week_start.isoformat(),
                    "words": sum(e["words"] for e in week),
                    "wpm": _pace(week_dictations) or None,
                    "fixed_pct": (
                        round(
                            100 * sum(e["edited"] for e in week_dictations) / len(week_dictations),
                            1,
                        )
                        if week_dictations
                        else None
                    ),
                }
            )

        apps: dict[str, int] = {}
        hours = [[0] * 12 for _ in range(7)]
        for entry in current:
            apps[entry["app"]] = apps.get(entry["app"], 0) + entry["words"]
            hours[entry["stamp"].weekday()][entry["stamp"].hour // 2] += entry["words"]
        top_apps = sorted(apps.items(), key=lambda item: (-item[1], item[0]))[:INSIGHT_APPS]
        previous_wpm = _pace([entry for entry in previous if entry["mode"] == "dictation"])
        streak = _streaks({entry["day"] for entry in entries}, today.date())
        return {
            "days": days,
            "since": start.isoformat(),
            "until": today.date().isoformat(),
            "first_day": first_day.isoformat() if entries or failed_days else None,
            "words": words,
            "dictations": len(dictations),
            "active_days": len({entry["day"] for entry in current if entry["words"] > 0}),
            "latest_day": latest_day.isoformat() if latest_day else None,
            "imported": sum(bool(row[5]) for row in saved_outcomes),
            "private": sum(not row[4] for row in saved_outcomes),
            "delivery_failed": sum(bool(row[6]) for row in current_outcomes),
            "delivery_copied": sum(bool(row[6]) and bool(row[7]) for row in current_outcomes),
            "notes": len(current) - len(dictations),
            "meetings": {
                "count": len(meetings),
                "with_notes": sum(meetings),
                "without_notes": len(meetings) - sum(meetings),
            },
            "fixed": sum(entry["edited"] for entry in dictations),
            "wpm": wpm,
            "previous_wpm": previous_wpm or None,
            "typing_wpm": typing_wpm,
            "saved_minutes": round(max(0.0, saved_minutes), 1),
            "typing_minutes": round(
                sum(entry["words"] / typing_wpm for entry in dictations if entry["seconds"]), 1
            ),
            "seconds": round(sum(float(entry["seconds"] or 0) for entry in dictations), 1),
            "failed": sum(day >= start for day in failed_days),
            "bars": _bars(current, start, today.date()),
            "daily": daily,
            "weekly": weekly,
            "apps": [{"name": name, "words": total} for name, total in top_apps if total],
            "hours": hours,
            "streak": streak,
        }

    def dictated_apps(self, limit: int = 40) -> list[str]:
        """The apps dictated into, the most used first: Settings offers them by name."""

        with self._connect() as connection:
            rows = connection.execute(
                """SELECT app_name FROM transcripts
                   WHERE mode = 'dictation' AND trim(coalesce(app_name, '')) != ''
                   GROUP BY app_name ORDER BY COUNT(*) DESC, app_name LIMIT ?""",
                (limit,),
            ).fetchall()
        return [str(name) for (name,) in rows]

    def term_counts(self, terms: list[str]) -> dict[str, int]:
        """How many times each dictionary term appears in transcripts that were kept."""
        if not terms:
            return {}
        kept = "FROM transcripts WHERE status NOT IN ('failed', 'cancelled')"
        mark = f"SELECT count(*), max(id), sum(length(text)), max(edited_at) {kept}"
        with self._connect() as connection:

            def texts(after: int, last: int) -> Iterator[str]:
                between = f"SELECT text {kept} AND id > ? AND id <= ?"
                return (text for (text,) in connection.execute(between, (after, last)))

            # Settings asks with every change of one and after every dictation: what was said since
            # is counted on, and all of it again only when an earlier text has changed.
            now = tuple(connection.execute(mark).fetchone())
            last = now[1] or 0
            was, counts = self._counted
            if was != now:
                before = was[1] or 0 if was else 0
                earlier = connection.execute(f"{mark} AND id <= ?", (before,)).fetchone()
                if was == tuple(earlier):
                    more = _count_terms(texts(before, last), list(counts))
                    counts = {term: count + more[term] for term, count in counts.items()}
                else:
                    counts = {}
            missing = [term for term in terms if term not in counts]
            if missing:
                counts = counts | _count_terms(texts(0, last), missing)
        self._counted = (now, counts)
        return {term: counts[term] for term in terms}

    # Dictations and voice notes that Talkies itself heard. Not a meeting, which is mostly other
    # people's words, nor one brought over from another app, which misspells in its own way.
    _OWN_WORDS = (
        "mode IN ('dictation', 'note') AND status NOT IN ('failed', 'cancelled') "
        "AND trim(coalesce(text, '')) != '' "
        "AND (NOT json_valid(metadata_json) OR json_extract(metadata_json, '$.source') IS NULL)"
    )

    def own_words(self, limit: int = 5000) -> list[dict[str, object]]:
        """The latest dictations and notes, oldest first, as heard and as they read now: what
        the dictionary's suggestions are looked for in. Never a private or discarded one."""

        with self._connect() as connection:
            rows = connection.execute(
                f"""SELECT raw_text, text, created_at, edited_at, metadata_json FROM transcripts
                    WHERE {self._OWN_WORDS} AND {self._NOT_PRIVATE}
                    ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [
            {
                "heard": raw or text,
                "text": _said(text, kept),
                "day": str(at)[:10],
                "fixed": bool(edited),
            }
            for raw, text, at, edited, kept in reversed(rows)
        ]

    def words_mark(self) -> tuple[object, ...]:
        """Changes when own_words() does: something said, corrected, deleted, discarded or made
        private. Reads no text."""

        with self._connect() as connection:
            return tuple(
                connection.execute(
                    "SELECT count(*), max(id), max(edited_at) FROM transcripts "
                    "WHERE mode IN ('dictation', 'note') "
                    f"AND status NOT IN ('failed', 'cancelled') AND {self._NOT_PRIVATE}"
                ).fetchone()
            )

    def project_word_counts(self) -> dict[str, int]:
        """How often a project's names were of use: the dictations made with a project's names at
        hand, those with a name spelled from them, and how many names that was."""

        with self._connect() as connection:
            row = connection.execute(
                f"""SELECT count(*), coalesce(sum(names > 0), 0), coalesce(sum(names), 0) FROM (
                      SELECT json_array_length(metadata_json, '$.project_words') AS names
                      FROM transcripts
                      WHERE mode = 'dictation' AND json_valid(metadata_json)
                        AND json_type(metadata_json, '$.project_words') = 'array'
                        AND {self._NOT_DISCARDED})"""
            ).fetchone()
        return {"dictations": int(row[0]), "spelled": int(row[1]), "names": int(row[2])}

    # Audio that may go once it is old enough: of the mode asked for, with a transcript.
    # Recognition failures keep their audio. A confirmed paste failure already has complete
    # words, so its audio follows the user's retention choice just like a successful dictation.
    # As moments, not as text: a date has the time zone it was written in, and somebody who flew
    # east would lose a day's worth early.
    _PRUNABLE = f"""mode = ? AND julianday(created_at) < julianday(?) AND audio_path IS NOT NULL
            AND (status != 'failed' OR (({_DELIVERY_FAILED}) AND NOT {_DELIVERY_PARTIAL}))
            AND (trim(coalesce(text, '')) != '' OR trim(coalesce(raw_text, '')) != '')"""

    @staticmethod
    def _prune_cutoff(retention_days: int) -> str:
        return (datetime.now().astimezone() - timedelta(days=retention_days)).isoformat()

    def newest(self) -> datetime | None:
        """When the last recording was made; None when there is none."""

        with self._connect() as connection:
            (last,) = connection.execute("SELECT max(created_at) FROM transcripts").fetchone()
        try:
            made = datetime.fromisoformat(str(last))
        except ValueError:
            return None
        return made if made.tzinfo else made.astimezone()

    def count_prunable(self, retention_days: int, mode: str = "dictation") -> int:
        """How many recordings ``prune_audio`` would delete the audio of now."""

        if retention_days <= 0:
            return 0
        with self._connect() as connection:
            (count,) = connection.execute(
                f"SELECT COUNT(*) FROM transcripts WHERE {self._PRUNABLE}",
                (mode, self._prune_cutoff(retention_days)),
            ).fetchone()
        return int(count)

    def prune_audio(
        self, retention_days: int, mode: str = "dictation", *, busy: Collection[int] = ()
    ) -> int:
        """Delete audio of ``mode`` older than ``retention_days``, the text staying; 0 deletes
        nothing. ``busy``: ones Talkies is reading now (its voices being told apart, a new
        transcription), left for the next time."""

        if retention_days <= 0:
            return 0
        cutoff = self._prune_cutoff(retention_days)
        pruned = 0
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT id, audio_path, note_path FROM transcripts WHERE {self._PRUNABLE}",
                (mode, cutoff),
            ).fetchall()
            for transcript_id, audio_path, note_path in rows:
                if transcript_id in busy:
                    continue
                # Asked again as the row is changed: a retry may have failed it since.
                changed = connection.execute(
                    f"UPDATE transcripts SET audio_path = NULL WHERE id = ? AND {self._PRUNABLE}",
                    (transcript_id, mode, cutoff),
                ).rowcount
                if changed:
                    connection.commit()  # the row no longer names it before it is deleted
                    Path(audio_path).unlink(missing_ok=True)
                    if note_path:  # its Markdown note names the recording
                        notefile.forget_audio(Path(note_path), str(audio_path))
                    pruned += 1
        return pruned

    # Said into an app, or an instruction for a selection: not in a folder, which is where one is
    # put to be kept. One taken out of its folder is as old as that (_unfile), or deleting a folder
    # would delete within the hour what the window has just said stays.
    _OLD_DICTATION = """mode IN ('dictation', 'command') AND folder_id IS NULL
            AND julianday(created_at) < julianday(:cutoff)
            AND NOT (json_valid(metadata_json) AND coalesce(
                julianday(json_extract(metadata_json, '$.unfiled')) >= julianday(:cutoff), 0))"""

    def old_dictations(self, retention_days: int) -> list[int]:
        """Those that are to go, words and all, after so many days (retention.WORDS); 0: none."""

        if retention_days <= 0:
            return []
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT id FROM transcripts WHERE {self._OLD_DICTATION} ORDER BY id",
                {"cutoff": self._prune_cutoff(retention_days)},
            ).fetchall()
        return [int(row[0]) for row in rows]

    def delete_old_dictation(
        self, transcript_id: int, retention_days: int
    ) -> dict[str, object] | None:
        """Delete one of ``old_dictations``: the row as it was, for its files to be removed. None,
        and nothing deleted, if it isn't one any more (put in a folder meanwhile, say)."""

        if retention_days <= 0:
            return None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                f"SELECT * FROM transcripts WHERE id = :id AND {self._OLD_DICTATION}",
                {"id": transcript_id, "cutoff": self._prune_cutoff(retention_days)},
            ).fetchone()
            if row is None:
                return None
            connection.execute("DELETE FROM transcripts WHERE id = ?", (transcript_id,))
        return dict(row)

    # A dictation's shadow version (shadow.py): one with text, and no error.
    _SHADOWED = (
        "mode = 'dictation' AND json_valid(metadata_json) "
        "AND json_type(metadata_json, '$.shadow.text') = 'text' "
        "AND json_extract(metadata_json, '$.shadow.error') IS NULL"
    )

    def shadow_counts(self, since: str) -> dict[str, int]:
        """Dictations since ``since`` (ISO time) the shadow cleanup compared, how many of those
        it wrote differently, how many the edit check would have held back, and how many it
        couldn't (an error, or cut short). Counts only."""

        with self._connect() as connection:
            row = connection.execute(
                f"""SELECT
                      coalesce(sum(CASE WHEN {self._SHADOWED} THEN 1 END), 0),
                      coalesce(sum(CASE WHEN {self._SHADOWED}
                                   AND json_extract(metadata_json, '$.shadow.same') = 0
                                   THEN 1 END), 0),
                      coalesce(sum(CASE WHEN json_extract(metadata_json, '$.shadow.error')
                                   IS NOT NULL THEN 1 END), 0),
                      coalesce(sum(CASE WHEN json_extract(metadata_json, '$.shadow.guard.code')
                                   IS NOT NULL THEN 1 END), 0)
                   FROM transcripts
                   WHERE mode = 'dictation' AND julianday(created_at) >= julianday(?)
                     AND json_valid(metadata_json)
                     AND json_extract(metadata_json, '$.shadow') IS NOT NULL""",
                (since,),
            ).fetchone()
        return {
            "compared": int(row[0]),
            "different": int(row[1]),
            "failed": int(row[2]),
            "held": int(row[3]),
        }

    def shadowed(self, since: str | None = None) -> list[dict[str, object]]:
        """The dictations with a shadow version, oldest first, since ``since`` (ISO time) if
        given; never a private or discarded one."""

        clauses = [self._SHADOWED, self._NOT_PRIVATE, self._NOT_DISCARDED]
        parameters: list[object] = []
        if since:
            clauses.append("julianday(created_at) >= julianday(?)")
            parameters.append(since)
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT id, created_at, app_name, raw_text, text, metadata_json FROM transcripts "
                f"WHERE {' AND '.join(clauses)} ORDER BY id",
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def corrected_pairs(self) -> list[dict[str, str]]:
        """What the user corrected and still has the sound of, to measure a speech model on; never
        a private or discarded recording's (``corrected_kept_back`` counts those)."""

        return self._corrected(f"{self._NOT_PRIVATE} AND {self._NOT_DISCARDED}")

    def corrected_kept_back(self) -> int:
        """How many corrected recordings ``corrected_pairs`` leaves out, as private or discarded."""

        return len(self._corrected(f"NOT ({self._NOT_PRIVATE} AND {self._NOT_DISCARDED})"))

    def _corrected(self, which: str) -> list[dict[str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                f"""SELECT audio_path, text FROM transcripts
                   WHERE edited_at IS NOT NULL AND audio_path IS NOT NULL
                     AND status != 'failed' AND {which} ORDER BY id"""
            ).fetchall()
        return [
            {"audio": audio_path, "reference": text}
            for audio_path, text in rows
            if Path(audio_path).is_file() and text.strip()
        ]


def _busy(error: sqlite3.OperationalError) -> bool:
    return any(word in str(error).lower() for word in ("locked", "busy"))


def _primary(error: sqlite3.Error) -> int:
    return (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF  # without what narrows it down


def _no_writing(error: sqlite3.OperationalError) -> bool:
    """The disk is full (with nothing free at all, SQLite can't even open its journal), or the
    file or its folder can't be written to."""

    return _primary(error) in {
        sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_CANTOPEN,
        sqlite3.SQLITE_IOERR,
        sqlite3.SQLITE_READONLY,
    }


def _trigger(connection: sqlite3.Connection, sql: str) -> None:
    """The trigger that ``sql`` creates. One that is so already is left alone; another Talkies'
    is replaced."""

    name = sql.split()[2]
    there = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
    ).fetchone()
    if there != (sql,):
        connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        connection.execute(sql)


def _whole_words(corpus: str, term: str) -> int:
    """How often ``term`` stands in ``corpus`` as words of its own, both in small letters."""

    def in_word(at: int) -> bool:
        return 0 <= at < len(corpus) and (corpus[at].isalnum() or corpus[at] == "_")

    count = 0
    at = corpus.find(term) if term else -1
    while at >= 0:
        end = at + len(term)
        whole = not in_word(at - 1) and not in_word(end)
        count += whole
        at = corpus.find(term, end if whole else at + 1)
    return count


_WORDS = re.compile(r"\w+")


def _count_terms(texts: Iterable[str], terms: list[str]) -> dict[str, int]:
    """How often each of ``terms`` stands in ``texts`` as words of its own, in any case.

    Each text is gone through once: two thousand terms searched one after another in all the
    texts took 20 seconds. Single words are counted, and of the others only those are looked for
    whose first word is there."""

    wanted = {term: term.strip().lower() for term in terms}
    phrases: dict[str, list[str]] = {}
    for one in {one for one in wanted.values() if one and not _WORDS.fullmatch(one)}:
        # One without a letter ("->") is under "", and looked for in every text.
        first = _WORDS.search(one)
        phrases.setdefault(first.group() if first else "", []).append(one)
    counts: Counter[str] = Counter()
    for text in texts if any(wanted.values()) else ():
        folded = text.lower()
        words = _WORDS.findall(folded)
        counts.update(words)
        for word in phrases.keys() & {"", *words}:
            for phrase in phrases[word]:
                if phrase in folded:
                    counts[phrase] += _whole_words(folded, phrase)
    return {term: counts[one] for term, one in wanted.items()}


def _said(text: object, metadata: object) -> object:
    """A dictation's text without what was copied while it was said (while_talking.py): nobody
    said that."""

    if not text or '"copied"' not in str(metadata or ""):
        return text
    from .while_talking import split

    try:
        return split(str(text), json.loads(str(metadata)).get("copied"))[0]
    except (ValueError, AttributeError):
        return text


def _word_count(text: object) -> int:
    return len(str(text or "").split())


def as_text(data: bytes) -> str:
    """Text from the history: a byte that isn't UTF-8, as a disk may leave one, reads as "�". Python
    would refuse it, and with it the start of Talkies or every list that the recording is in. In
    the file it stays as it is until the user changes that text."""

    return data.decode("utf-8", "replace")


# A row's folded text where it isn't kept yet. As bytes: SQLite's functions are given none but
# sound text.
_FOLDED_NOW = "talkies_fold(CAST(text AS BLOB), CAST(raw_text AS BLOB))"


def _of_bytes(function: Callable[..., Any]) -> Callable[..., Any]:
    return lambda *given: function(
        *(as_text(one) if isinstance(one, bytes) else one for one in given)
    )


def _readable(data: bytes) -> str:
    """Text from SQLite without what isn't UTF-8. The metadata's JSON may hold half an emoji (a
    name cut in two), which json_extract hands on as it is and Python would refuse to read."""

    return data.decode("utf-8", "ignore")


def _folded(text: object, raw_text: object) -> str:
    """A row's text and the text first heard, as search compares them (fold.py)."""

    # Apart by a character no query has (a search is one line of text, and fold keeps control
    # characters as they are), so no match spans the end of one and the start of the other.
    folded = fold(str(text or ""))
    return folded + SEARCH_SEPARATOR + fold(str(raw_text)) if raw_text else folded


def _about(mode: str, *parts: bytes | None) -> str:
    """What a search finds a meeting or note by beside its words, folded: the parts the window
    shows (found.py; read by _ABOUT_PARTS), each line apart so that no match spans two."""

    title, names, invited, summary, notes = (_readable(part or b"") for part in parts)
    lines = [*plain_lines(summary), *plain_lines(notes)]
    lines = (_named(title, names, invited) if mode == "meeting" else [title]) + lines
    return SEARCH_SEPARATOR.join(fold(line) for line in lines)


def _named(title: str, names: str, invited: str) -> list[str]:
    # A calendar can give an address as the name: no address is shown or looked through.
    shown = [title, *names.splitlines()]
    shown += [name for name in invited.splitlines() if "@" not in name]
    return [" ".join(line.split()) for line in shown]


def _people(mode: str, *parts: bytes | None) -> str:
    """Who took part in a meeting, and its title, folded (read by _ABOUT_PARTS)."""

    del mode
    title, names, invited = (_readable(part or b"") for part in parts[:3])
    return SEARCH_SEPARATOR.join(fold(line) for line in _named(title, names, invited))


def _streaks(active: set[Any], today: Any) -> dict[str, int]:
    """Days in a row with something dictated: the current run and the longest.

    The current run counts back from today, or from yesterday when nothing is dictated yet
    today (the streak is still alive until the day ends).
    """

    current = 0
    day = today if today in active else today - timedelta(days=1)
    while day in active:
        current += 1
        day -= timedelta(days=1)
    longest = run = 0
    previous = None
    for day in sorted(active):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    return {"current": current, "longest": longest, "active_days": len(active)}


class _Moved:
    """Where files of Talkies' folder on another computer, or in another home, are in this one.
    Each folder is listed once: asking for every file of a long history takes many seconds."""

    def __init__(self, data: Path) -> None:
        self.data = data
        self._listed: dict[str, frozenset[str]] = {}

    def _names(self, folder: str) -> frozenset[str]:
        if folder not in self._listed:
            try:
                self._listed[folder] = frozenset(os.listdir(folder))
            except OSError:  # not here, or not to be looked into
                self._listed[folder] = frozenset()
        return self._listed[folder]

    def to(self, old: str) -> str | None:
        """None when it is still where it was, or isn't here."""

        folder, name = os.path.split(old)
        _, own, within = f"{folder}/".rpartition(f"/{self.data.name}/")
        if not own or ".." in folder.split("/"):
            return None
        new = os.path.join(self.data, within.rstrip("/"))
        if name in self._names(new) and name not in self._names(folder):
            return os.path.join(new, name)
        return None


def _recording_identity(path: Path) -> tuple[datetime, str]:
    stamp, _, mode = path.stem.rpartition("-")
    try:
        created_at = datetime.strptime(stamp, "%Y-%m-%d_%H-%M-%S-%f").astimezone()
    except ValueError:
        created_at = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    return created_at, mode if mode in RECORDING_MODES else "dictation"


WAV_HEADER_BYTES = 44  # the smallest header; a longer one only makes the bound a little loose


def _wav_seconds(path: Path) -> float | None:
    """The recording's length. A recording cut off before its header was finished (Talkies
    stopped, or the disk filled) claims far more frames than the file holds: a 9 s one read
    as 37 hours. Only the frames actually in the file count."""

    try:
        with path.open("rb") as source, wave.open(source) as audio:
            # Some interrupted writers leave a zero data length followed by real bytes.
            # Unknown is safer than discarding a potentially recoverable recording.
            if not audio.getnframes() and path.stat().st_size > source.tell():
                return None
            frame_bytes = audio.getnchannels() * audio.getsampwidth()
            held = max(0, path.stat().st_size - WAV_HEADER_BYTES) // frame_bytes
            return min(audio.getnframes(), held) / audio.getframerate()
    except (wave.Error, EOFError, OSError, ZeroDivisionError, RuntimeError):
        return None  # RuntimeError: a length in the header leads out of the file


def _local_stamp(value: object, now: datetime) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=now.tzinfo)
    return stamp.astimezone(now.tzinfo)


def _bars(entries: list[dict[str, Any]], start: date, today: date) -> list[dict[str, object]]:
    """The range's chart: a bar a day for up to a month, a week (from Monday) for up to half a
    year, then a month. Each with its first and last day, both in the range, so that it can be
    looked up in History, and how many dictations and notes it holds."""

    spans: list[tuple[date, date]] = []
    length = (today - start).days + 1
    first = start
    while first <= today:
        if length <= 31:
            last = first
        elif length <= 183:
            last = first + timedelta(days=6 - first.weekday())
        else:
            last = date(first.year + first.month // 12, first.month % 12 + 1, 1) - timedelta(days=1)
        spans.append((first, min(last, today)))
        first = last + timedelta(days=1)
    bars = [
        {"from": one.isoformat(), "to": end.isoformat(), "words": 0, "dictations": 0, "notes": 0}
        for one, end in spans
    ]
    begins = [one for one, _end in spans]
    for entry in entries:
        if entry["day"] > today:  # a clock put back since: not in any bar
            continue
        bar = bars[bisect_right(begins, entry["day"]) - 1]
        bar["words"] += entry["words"]
        bar["notes" if entry["mode"] == "note" else "dictations"] += 1
    return bars


def _pace(entries: list[dict[str, object]]) -> int:
    timed = [entry for entry in entries if entry["seconds"]]
    seconds = sum(float(entry["seconds"]) for entry in timed)
    if not seconds:
        return 0
    return round(sum(int(entry["words"]) for entry in timed) * 60 / seconds)


def _valid_wpm_duration(value: object, word_count: int) -> float | None:
    if word_count <= 0:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds < MIN_WPM_SAMPLE_SECONDS:
        return None
    if word_count * 60 / seconds > MAX_PLAUSIBLE_WPM:
        return None
    return seconds


def write_note(
    mode: str,
    text: str,
    audio_path: Path | None,
    started_at: datetime,
    *,
    notes: str = "",
    calendar: dict[str, Any] | None = None,
    model: str | None = None,
    title: str = "",
    file: str = "",
    recorded: bool = True,
    meeting_timezone: str = "",
) -> Path:
    """``title`` and ``file``: those of a file added in the window. ``recorded``: whether
    ``started_at`` is when it was recorded, rather than when it was added."""

    directory = data_dir() / ("meetings" if mode == "meeting" else "notes")
    stamp = started_at.astimezone().strftime("%Y-%m-%d_%H-%M-%S")
    title = title or ("Meeting transcript" if mode == "meeting" else "Voice note")
    event_title = " ".join(str((calendar or {}).get("title") or "").split())
    if mode == "meeting" and event_title:
        title = event_title  # named after the calendar event it was
    if mode == "meeting":
        title = dated_title(title, started_at, meeting_timezone)
    invited = [
        " ".join(str(person.get("name") or "").split())
        for person in (calendar or {}).get("attendees") or []
        if isinstance(person, dict)
    ]
    invited_line = (
        f"- Invited: {', '.join(name for name in invited if name)}\n" if any(invited) else ""
    )
    audio_line = f"- Audio: `{audio_path}`\n" if audio_path else ""
    # The speech model that transcribed it ("Parakeet v3"): Transcribe again keeps it current.
    model_line = f"{notefile.MODEL_FACT}{' '.join(model.split())}\n" if model else ""
    return notefile.create(
        directory,
        f"{stamp}-{mode}",
        f"# {notefile.as_words(title)}\n\n"
        f"- {'Recorded' if recorded else 'Added'}: "
        f"{started_at.astimezone().isoformat(timespec='seconds')}\n"
        + (f"- File: {notefile.as_words(file)}\n" if file else "")
        + f"{notefile.as_words(invited_line)}{audio_line}"
        f"{model_line}\n"
        # Typed notes are escaped like the transcript: a "## " line in them is not a section.
        + (f"## My notes\n\n{notefile.transcript_body(notes.strip())}\n\n" if notes.strip() else "")
        + f"{notefile.TRANSCRIPT_MARKER}"
        f"{notefile.transcript_body(notefile.as_words(text))}\n",
    )


def replace_note_transcript(path: Path, text: str) -> None:
    """Put a new transcript in a note written by write_note, keeping the rest of it.

    Only the transcript section changes: a section the user added after it (a "## Follow-up"
    heading in their editor) stays. See notefile.update, which every writer goes through.
    """

    notefile.update(path, transcript=text)


def recording_sidecar(audio: Path) -> Path:
    """Beside a recording: what its history row needs if Talkies quits before saving it."""

    return audio.with_suffix(".json")


def write_sidecar(
    audio: Path,
    *,
    private: bool,
    notes: str,
    chat_thread: str | None = None,
    pauses: list[dict[str, Any]] | None = None,
    note_times: list[Any] | None = None,
    dictation_mode: dict[str, Any] | None = None,
) -> None:
    path = recording_sidecar(audio)
    temporary = path.with_suffix(".json.tmp")
    kept: dict[str, Any] = {"private": private, "notes": notes}
    if chat_thread:
        kept["chat_thread"] = chat_thread
    if pauses:
        kept["pauses"] = pauses
    if note_times:
        kept["note_times"] = note_times
    if dictation_mode:
        kept["dictation_mode"] = dictation_mode
    try:
        temporary.write_text(json.dumps(kept), encoding="utf-8")
        temporary.replace(path)  # whole or not at all: a half-written one would read as unknown
    except OSError:
        with contextlib.suppress(OSError):  # nobody would look for these notes, or delete them
            temporary.unlink()
        raise


def sidecar_made_private(audio: Path) -> None:
    """For when there is no room to write it anew: said in the one that is there, as long as it
    was. Where not even that goes it is taken away, notes and all: without one, the recording is
    recovered as private."""

    path = recording_sidecar(audio)
    try:
        with path.open("r+b") as kept:
            if kept.read().startswith(b'{"private": false,'):
                kept.seek(0)
                kept.write(b'{"private": true ,')
                kept.flush()
                os.fsync(kept.fileno())
    except OSError:
        path.unlink(missing_ok=True)


def read_sidecar(audio: Path) -> dict[str, Any] | None:
    try:
        kept = json.loads(recording_sidecar(audio).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return kept if isinstance(kept, dict) else None


def meeting_title(row: dict[str, object]) -> str:
    """What a meeting is called: the title the user gave it, else the call it was ("Zoom
    call"), else "Meeting". A voice note is a "Voice note", a dictation a "Dictation"."""

    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        metadata = {}
    title = ""
    if isinstance(metadata, dict):
        calendar = metadata.get("calendar")
        event = calendar.get("title") if isinstance(calendar, dict) else ""
        # The title the user gave it, else its calendar event's.
        title = " ".join(str(metadata.get("title") or event or "").split())
    if title:
        return title
    if row.get("mode") == "note":
        return "Voice note"
    if row.get("mode") == "dictation":
        return "Dictation"  # its app is where the words went, not a call
    app = str(row.get("app_name") or "").strip()
    return f"{app} call" if app else "Meeting"


# Whether a write-up is older than its transcript, by what both were when that was worked out.
# Home asks for a month of meetings every time it is looked at, and an hour's turns take a while to
# read; as nothing but their text decides it, the answer holds until that changes.
_STALE: dict[int, bool] = {}
_STALE_KEPT = 4096


def _summary_stale(text: object, edited_at: object, metadata_json: object) -> bool:
    if '"summary_basis"' not in str(metadata_json):
        return False
    key = hash((text, edited_at, metadata_json))
    if key not in _STALE:
        if len(_STALE) >= _STALE_KEPT:
            _STALE.clear()
        _STALE[key] = notefile.summary_is_stale(
            {"text": text, "edited_at": edited_at, "metadata_json": metadata_json}
        )
    return _STALE[key]


def is_private(row: dict[str, object] | None) -> bool:
    """Whether the user marked this meeting or note private (kept away from AI assistants)."""

    if not row:
        return False
    try:
        return bool(json.loads(str(row.get("metadata_json") or "{}")).get("private"))
    except ValueError:
        return False
