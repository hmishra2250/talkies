"""Only what is in some folders: history as one client's assistant may read it (``talkies mcp
--folder``), and as a question asked within a folder is answered from (daemon.ask_meetings).

What is outside isn't filtered by each reader, where the next one could forget it: every
connection opens with views that have the names of the history's own tables and hold only these
folders' rows. Whatever is read by the store, or by a module that uses its connection, stops at
them, and a recording outside is one that doesn't exist. A table no view is known for reads as
empty. The folders are looked up at every read, by name: once renamed or deleted, nothing is in
them. The file is opened read-only.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from .store import TranscriptStore, as_text, keep_in_memory


class ReadOnlyStore(TranscriptStore):
    """The history opened read-only. TranscriptStore() brings an older database's tables up to
    date as it opens it; this one only reads, so it leaves that to Talkies itself, and a
    database Talkies has not updated yet is reported as unreadable rather than changed."""

    # Rows not folded or counted yet are worked out as they are read, never written back.
    read_only = True

    def __init__(self, database: Path) -> None:
        self.database = database  # no schema set-up: that writes

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.database.resolve().as_uri()}?mode=ro", uri=True)
        connection.text_factory = as_text
        keep_in_memory(connection)
        return connection


class Walled(ReadOnlyStore):
    def __init__(
        self, database: Path, names: Iterable[str] = (), *, number: int | None = None
    ) -> None:
        """The folders called ``names``, or the one with this ``number``. Neither: nothing."""

        super().__init__(database)
        self.names = list(dict.fromkeys(" ".join(str(name).split()) for name in names))
        self._number = number

    def _connect(self) -> sqlite3.Connection:
        connection = super()._connect()
        columns = {
            str(table): {row[1] for row in connection.execute(f'PRAGMA main.table_info("{table}")')}
            for (table,) in connection.execute(
                "SELECT name FROM main.sqlite_master WHERE type = 'table'"
            ).fetchall()
            if not str(table).startswith("sqlite_")
        }
        filed = "folders" in columns and "folder_id" in columns.get("transcripts", ())
        for table, has in columns.items():
            if not filed:  # a history from before folders: nothing is in one
                inside = "0"
            elif table == "folders":
                inside = self._these(connection)
            elif table == "transcripts":
                inside = "folder_id IN (SELECT id FROM temp.folders)"
            elif "transcript_id" in has:
                inside = "transcript_id IN (SELECT id FROM temp.transcripts)"
            else:
                inside = "0"
            connection.execute(
                f'CREATE TEMP VIEW "{table}" AS SELECT * FROM main."{table}" WHERE {inside}'
            )
        return connection

    def _these(self, connection: sqlite3.Connection) -> str:
        if self._number is not None:
            return f"id = {int(self._number)}"
        # A view takes no parameters, so SQLite writes the names as literals of its own. In any
        # case, as folders are told apart (store.folder), but a number is a name here too.
        quoted = [
            connection.execute("SELECT quote(?)", (name,)).fetchone()[0] for name in self.names
        ]
        return f"name COLLATE NOCASE IN ({', '.join(quoted)})"

    def missing(self) -> list[str]:
        """Those of ``names`` that no folder has now."""

        with contextlib.closing(self._connect()) as connection:
            if not self._has_folders(connection):
                return list(self.names)
            there = "SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE"
            return [
                name for name in self.names if not connection.execute(there, (name,)).fetchone()
            ]

    def will_hold(self, title: str) -> bool:
        """Whether a meeting with this title goes in one of these by the folder rules. Those of
        every folder count: the first that fits takes it, and may be another."""

        folder = ReadOnlyStore(self.database).folder_by_rule(title)
        return folder is not None and any(one["id"] == folder["id"] for one in self.folders())
