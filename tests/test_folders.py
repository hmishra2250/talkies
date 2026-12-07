"""Folders: the store's migration on a database made before them, folders made, renamed and
deleted, items filed, History filtered by folder, and the "title contains" rule.

tests/fixtures/history-before-folders.sqlite3 was written by the store as it was before folders
(commit 56d5d1a), with invented demo data: six rows (an empty dictation and a failed one among
them), an edited dictation, a meeting with a write-up, a private meeting, and one voice sample.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from talkies.mcp import ReadOnlyStore
from talkies.store import SCHEMA_VERSION, TranscriptStore, meeting_title

FIXTURE = Path(__file__).with_name("fixtures") / "history-before-folders.sqlite3"


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "h.sqlite3")


def _old_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "history.sqlite3"
    shutil.copyfile(FIXTURE, copy)
    return copy


def _dump(path: Path, table: str) -> list[tuple]:
    with sqlite3.connect(path) as connection:
        return connection.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()


def test_the_fixture_is_from_before_folders() -> None:
    with sqlite3.connect(f"{FIXTURE.as_uri()}?mode=ro", uri=True) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    assert "folder_id" not in columns and "folders" not in tables and version == 0


def test_opening_an_old_database_adds_folders_and_keeps_every_row(tmp_path: Path) -> None:
    path = _old_copy(tmp_path)
    before = _dump(path, "transcripts")
    voices = _dump(path, "voice_samples")
    assert len(before) == 6

    store = TranscriptStore(path)

    after = _dump(path, "transcripts")
    # Every row as it was, with new last columns: in no folder, and its text folded for search.
    width = len(before[0])
    assert [row[:width] for row in after] == before
    assert all(row[width] is None for row in after)
    assert [row[width + 1] for row in after][0] == (
        "send the slides to the design team before lunch!\x1f"
        "send the slides to the design team before lunch."
    )
    assert _dump(path, "voice_samples") == voices
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert store.folders() == []
    # History reads as before: the empty dictation hidden, the edit kept.
    shown = store.search()
    assert [row["id"] for row in shown] == [6, 5, 4, 3, 1]
    assert shown[-1]["text"] == "Send the slides to the design team before lunch!"
    assert shown[-1]["folder_name"] is None

    # Opening it again changes nothing.
    TranscriptStore(path)
    assert _dump(path, "transcripts") == after


def test_an_older_talkies_can_still_read_a_database_with_folders(tmp_path: Path) -> None:
    path = _old_copy(tmp_path)
    store = TranscriptStore(path)
    work = store.create_folder("Work")
    store.move_to_folder([1, 4], int(work["id"]))
    # The queries the store before folders made: SELECT * and a fixed list of columns.
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM transcripts ORDER BY id DESC LIMIT 100")
        assert [row["id"] for row in rows] == [6, 5, 4, 3, 2, 1]
        connection.execute(
            """INSERT INTO transcripts
               (created_at, mode, text, audio_path, note_path, metadata_json,
                status, raw_text, duration_seconds, app_name)
               VALUES ('2026-12-01T10:00:00+00:00', 'dictation', 'hi', NULL, NULL, '{}',
                       'pasted', 'hi', 1.0, NULL)"""
        )
    assert store.get(7)["folder_id"] is None


def test_a_failed_migration_leaves_the_database_as_it_was(tmp_path: Path, monkeypatch) -> None:
    path = _old_copy(tmp_path)
    before = path.read_bytes()

    class Broken(TranscriptStore):
        def _connect(self) -> sqlite3.Connection:
            connection = super()._connect()
            return _FailOnFolders(connection)

    with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
        Broken(path)
    with sqlite3.connect(path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
    assert "folder_id" not in columns
    assert _dump(path, "transcripts") == _dump(FIXTURE, "transcripts")
    assert len(path.read_bytes()) == len(before)


class _FailOnFolders:
    """A connection that fails as the folders table is made, after the column was added."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def execute(self, sql: str, *args):
        if "CREATE TABLE IF NOT EXISTS folders" in sql:
            raise sqlite3.OperationalError("disk I/O error")
        return self._connection.execute(sql, *args)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, *exc):
        return self._connection.__exit__(*exc)


def test_folders_are_made_renamed_and_deleted(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "h.sqlite3")
    work = store.create_folder("  Work  ")
    assert work["name"] == "Work" and work["count"] == 0 and work["rule"] == ""
    with pytest.raises(ValueError, match="already a folder called Work"):
        store.create_folder("work")
    with pytest.raises(ValueError, match="Give the folder a name"):
        store.create_folder(" ")
    with pytest.raises(ValueError, match="at most 60"):
        store.create_folder("x" * 61)
    home = store.create_folder("Home", rule="family")
    assert [f["name"] for f in store.folders()] == ["Home", "Work"]
    renamed = store.update_folder(int(work["id"]), name="Clients")
    assert renamed["name"] == "Clients" and renamed["id"] == work["id"]
    with pytest.raises(ValueError, match="already a folder called Home"):
        store.update_folder(int(work["id"]), name="home")
    assert store.update_folder(int(home["id"]), rule=" ")["rule"] == ""
    assert store.folder("CLIENTS")["id"] == work["id"]
    assert store.folder(str(work["id"]))["name"] == "Clients"

    note = store.save(
        mode="note", text="call the plumber", audio_path=None, note_path=None, metadata={}
    )
    store.move_to_folder([note], int(home["id"]))
    assert store.delete_folder(int(home["id"])) == 1
    assert store.get(note)["folder_id"] is None  # the note stays, in no folder
    assert store.get(note)["text"] == "call the plumber"
    with pytest.raises(ValueError, match="no longer exists"):
        store.delete_folder(int(home["id"]))
    with pytest.raises(ValueError, match="no longer exists"):
        store.move_to_folder([note], int(home["id"]))


def test_history_is_filtered_by_folder(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "h.sqlite3")

    def save(mode: str, text: str) -> int:
        return store.save(mode=mode, text=text, audio_path=None, note_path=None, metadata={})

    a, b, c, d = (
        save("dictation", "alpha one"),
        save("note", "alpha two"),
        save("meeting", "beta three"),
        save("dictation", ""),
    )
    work = int(store.create_folder("Work")["id"])
    home = int(store.create_folder("Home")["id"])
    assert store.move_to_folder([a, c, d], work) == 3
    assert store.move_to_folder([b], home) == 1

    def ids(**filters) -> list[int]:
        return [int(row["id"]) for row in store.search(**filters)]

    assert ids(folder=work) == [c, a]  # the empty dictation stays hidden
    assert ids(folder=home) == [b]
    assert ids(folder=work, query="alpha") == [a]
    assert ids(folder=work, mode="meeting") == [c]
    assert ids(folder="none") == []
    store.move_to_folder([c], None)
    assert ids(folder="none") == [c]
    assert store.search(folder=work)[0]["folder_name"] == "Work"
    assert {f["name"]: f["count"] for f in store.folders()} == {"Home": 1, "Work": 1}


def test_meetings_are_filed_by_their_title(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "h.sqlite3")
    sales = store.create_folder("Sales", rule="acme")
    store.create_folder("Zoom calls", rule="zoom")

    def meeting(**kwargs) -> int:
        return store.save(mode="meeting", text="hello", audio_path=None, note_path=None, **kwargs)

    titled = meeting(metadata={"title": "Weekly sync with ACME Corp"})
    assert store.apply_folder_rules(titled)["name"] == "Sales"
    zoom = meeting(metadata={}, app_name="Zoom")
    assert meeting_title(store.get(zoom)) == "Zoom call"
    assert store.apply_folder_rules(zoom)["name"] == "Zoom calls"
    plain = meeting(metadata={})
    assert store.apply_folder_rules(plain) is None and meeting_title(store.get(plain)) == "Meeting"
    # Filed already, by hand: the rule leaves it there.
    filed = meeting(metadata={"title": "acme follow-up"})
    store.move_to_folder([filed], None)
    other = store.create_folder("Other")
    store.move_to_folder([filed], int(other["id"]))
    assert store.apply_folder_rules(filed) is None
    assert store.get(filed)["folder_id"] == other["id"]
    # Only meetings.
    note = store.save(
        mode="note", text="acme", audio_path=None, note_path=None, metadata={"title": "acme"}
    )
    assert store.apply_folder_rules(note) is None
    assert store.get(titled)["folder_id"] == sales["id"]


def test_a_read_only_reader_of_an_old_database_sees_no_folders(tmp_path: Path) -> None:
    path = _old_copy(tmp_path)
    reader = ReadOnlyStore(path)
    assert reader.folders() == []
    # Before folders, everything is in none (and still only what isn't private, for MCP).
    everything = [row["id"] for row in reader.search(include_private=False)]
    assert (
        everything
        and [row["id"] for row in reader.search(folder="none", include_private=False)] == everything
    )
    assert reader.search(folder=1) == []
    assert [row["id"] for row in reader.search(limit=2)] == [6, 5]
    assert "folder_name" not in reader.get(1)
    TranscriptStore(path).create_folder("Work")
    assert [f["name"] for f in ReadOnlyStore(path).folders()] == ["Work"]


def test_counts_for_an_assistant_leave_private_items_out(store: TranscriptStore) -> None:
    folder = store.create_folder("Work")
    shown = store.save(mode="note", text="a", audio_path=None, note_path=None, metadata={})
    hidden = store.save(
        mode="note", text="b", audio_path=None, note_path=None, metadata={"private": True}
    )
    store.move_to_folder([shown, hidden], int(folder["id"]))
    assert store.folders()[0]["count"] == 2
    assert store.folders(include_private=False)[0]["count"] == 1


def test_names_are_matched_as_they_are_kept_unique(store: TranscriptStore) -> None:
    straße = store.create_folder("Straße")
    strasse = store.create_folder("STRASSE")  # different to SQLite, so to Talkies as well
    assert store.folder("straße")["id"] == straße["id"]
    assert store.folder("strasse")["id"] == strasse["id"]
    assert store.folder(str(strasse["id"]))["id"] == strasse["id"]


def test_a_move_with_a_missing_item_moves_nothing(store: TranscriptStore) -> None:
    folder = store.create_folder("Work")
    item = store.save(mode="note", text="a", audio_path=None, note_path=None, metadata={})
    with pytest.raises(ValueError, match="No item 999 in History"):
        store.move_to_folder([item, 999], int(folder["id"]))
    assert store.get(item)["folder_id"] is None


def test_a_rule_doesnt_undo_a_move_by_hand(store: TranscriptStore, monkeypatch) -> None:
    by_rule = store.create_folder("Acme", rule="acme")
    by_hand = store.create_folder("Elsewhere")
    meeting = store.save(
        mode="meeting", text="x", audio_path=None, note_path=None, metadata={"title": "Acme sync"}
    )
    plain = store.folders

    def filed_meanwhile(**kwargs):  # the user files it while the rule is being checked
        store.move_to_folder([meeting], int(by_hand["id"]))
        return plain(**kwargs)

    monkeypatch.setattr(store, "folders", filed_meanwhile)
    assert store.apply_folder_rules(meeting) is None
    assert store.get(meeting)["folder_id"] == by_hand["id"] != by_rule["id"]
