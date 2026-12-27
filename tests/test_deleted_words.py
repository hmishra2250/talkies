"""What is deleted from History is no longer in its database's files: looked for as bytes, in all
of them, since a query would only show that SQLite doesn't find it."""

from __future__ import annotations

import contextlib
import gc
import os
import random
import re
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from talkies import mcp, wall
from talkies import store as store_module
from talkies.store import TranscriptStore


@pytest.fixture(autouse=True)
def sqlite_as_most_build_it(monkeypatch) -> None:
    """Debian and Ubuntu build SQLite so that it writes over what is deleted without being asked.
    Elsewhere it has to be asked, so here too: these tests could not fail there otherwise."""

    connect = sqlite3.connect

    def unasked(*args, **kwargs) -> sqlite3.Connection:  # noqa: ANN002, ANN003
        connection = connect(*args, **kwargs)
        connection.execute("PRAGMA secure_delete = OFF")
        return connection

    monkeypatch.setattr(sqlite3, "connect", unasked)


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _files(store: TranscriptStore) -> bytes:
    """The database and whatever SQLite left beside it (-journal, -wal, -shm)."""

    name = store.database.name
    return b"".join(path.read_bytes() for path in sorted(store.database.parent.glob(f"{name}*")))


def _marks(store: TranscriptStore) -> set[str]:
    """The invented words below (mark12x3y) that are in any of the files, whatever holds them."""

    return {mark.decode().lower() for mark in re.findall(rb"(?i)mark\d+x\d+y", _files(store))}


def _words(item: int, version: int, count: int = 12) -> str:
    return " ".join([f"Mark{item}x{version}y"] * count)


def _save(store: TranscriptStore, item: int, *, mode: str = "meeting", count: int = 12) -> int:
    return store.save(
        mode=mode,
        text=_words(item, 0, count),
        raw_text=_words(item, 1, count),
        audio_path=None,
        note_path=None,
        metadata={"notes": _words(item, 2, 3), "title": _words(item, 3, 1)},
        app_name=_words(item, 4, 1),
    )


def _delete(store: TranscriptStore, row: int) -> None:
    store.set_status(row, "cancelled")
    assert store.delete_discarded(row)


def _of(marks: set[str], item: int) -> set[str]:
    return {mark for mark in marks if mark.startswith(f"mark{item}x")}


# Longer than a page of the file (4,096 bytes), and a meeting of an hour.
@pytest.mark.parametrize("count", [12, 700, 9000])
@pytest.mark.parametrize("mode", ["dictation", "note", "meeting"])
def test_an_item_deleted_in_history_leaves_no_word_in_the_files(
    store: TranscriptStore, mode: str, count: int
) -> None:
    for item in range(1, 6):
        _save(store, item)
    row = _save(store, 7, mode=mode, count=count)
    _save(store, 8)
    store.search(query="mark", limit=50)  # the folded copy is made
    assert len(_of(_marks(store), 7)) == 5
    _delete(store, row)
    assert not _of(_marks(store), 7)
    assert len(_marks(store)) == 6 * 5  # and nothing else went


def test_without_the_setting_they_would_stay(store: TranscriptStore, monkeypatch) -> None:
    monkeypatch.setattr(store, "_connect", lambda: sqlite3.connect(store.database))
    row = _save(store, 7, count=700)
    _delete(store, row)
    assert _of(_marks(store), 7)


@pytest.mark.parametrize(
    ("change", "gone"),
    [
        (lambda store, row: store.update_metadata(row, {"notes": ""}), "2"),
        (lambda store, row: store.update_metadata(row, {}, drop=("notes",)), "2"),
        (lambda store, row: store.update_metadata(row, {"title": "Weekly"}), "3"),
        (lambda store, row: store.update_text(row, "Nothing of it."), "0"),
    ],
    ids=["notes emptied", "notes dropped", "another title", "text corrected"],
)
def test_what_is_emptied_or_replaced_is_gone_from_the_files(
    store: TranscriptStore, change: Callable, gone: str
) -> None:
    rows = [_save(store, item, count=300) for item in range(1, 6)]
    store.search(query="mark", limit=50)
    change(store, rows[2])
    store.search(query="mark", limit=50)
    left = _of(_marks(store), 3)
    assert f"mark3x{gone}y" not in left and len(left) == 4


def test_a_voices_name_taken_back_is_gone_from_the_files(store: TranscriptStore) -> None:
    rows = [_save(store, item) for item in range(1, 4)]
    for item, row in enumerate(rows, start=1):
        for voice in (0, 1):
            store.remember_voice(
                name=f"Mark{item + 10}x{voice}y",
                transcript_id=row,
                voice=f"them-{voice}",
                seconds=40.0,
                embedding=[0.123456789 * item] * 192,
                source="named",
            )
    assert {"mark11x0y", "mark11x1y", "mark12x0y"} <= _marks(store)
    store.forget_voice(rows[0], "them-0")  # the name taken off a voice in the meeting
    assert not {"mark11x0y"} & _marks(store) and "mark11x1y" in _marks(store)
    assert store.forget_person("mark12x0y") == 1  # Forget, in Settings
    assert "mark12x0y" not in _marks(store) and "mark12x1y" in _marks(store)


def test_what_a_meeting_is_searched_by_goes_with_it(store: TranscriptStore) -> None:
    """Its title, names, write-up and notes have a folded copy of their own (search_about)."""

    def folded() -> set[str]:  # only that copy has these in small letters
        return {found.decode() for found in re.findall(rb"mark\d+x[2356]y", _files(store))}

    rows = [_save(store, item) for item in range(1, 6)]
    for item, row in enumerate(rows, start=1):
        voices = {"them-0": {"name": f"Mark{item}x5y"}}
        store.update_metadata(row, {"voices": voices, "summary": _words(item, 6, 700)})
    while store.fill_about():
        pass
    every = {f"mark{item}x{part}y" for item in range(1, 6) for part in (2, 3, 5, 6)}
    assert folded() == every
    _delete(store, rows[1])
    assert not _of(_marks(store), 2)
    changes = {"title": "Weekly", "notes": "", "voices": {}, "summary": "Nothing of it."}
    store.update_metadata(rows[3], changes)
    assert _of(_marks(store), 4) == {"mark4x0y", "mark4x1y", "mark4x4y"}
    assert store.clear_remains(lambda: False) == ""  # the copies of the others stay
    assert folded() == {mark for mark in every if mark[4] in "135"}


def test_a_folders_name_and_rule_go_with_it(store: TranscriptStore) -> None:
    folders = [store.create_folder(f"Mark{n}x0y", f"mark{n}x1y") for n in range(1, 6)]
    store.update_folder(int(folders[1]["id"]), name="Mark9x0y", rule="")
    store.delete_folder(int(folders[3]["id"]))
    left = {f"mark{n}x{part}y" for n in (1, 3, 5) for part in (0, 1)} | {"mark9x0y"}
    assert _marks(store) == left


def test_the_numbers_of_finding_by_meaning_go_too(store: TranscriptStore) -> None:
    kept = []
    for item in range(1, 4):
        row = store.get(_save(store, item))
        assert store.keep_vectors(row, "a model", "a key", f"mark{item}x7y".encode() * 5000)
        kept.append(int(row["id"]))
    _delete(store, kept[0])
    store.update_metadata(kept[1], {"private": True})
    assert {mark for mark in _marks(store) if mark.endswith("x7y")} == {"mark3x7y"}
    store.forget_vectors()  # the setting turned off
    assert not {mark for mark in _marks(store) if mark.endswith("x7y")}


def test_everything_deleted_leaves_nothing(store: TranscriptStore) -> None:
    pick = random.Random(4)
    rows = [
        _save(store, item, mode=pick.choice(["dictation", "note", "meeting"]), count=count)
        for item, count in enumerate((pick.choice([3, 40, 900]) for _ in range(120)), start=1)
    ]
    store.search(query="mark", limit=200)
    assert len(_marks(store)) == 120 * 5
    pick.shuffle(rows)
    for row in rows:
        _delete(store, row)
    assert not _marks(store)


@pytest.mark.parametrize("seed", range(4))
def test_no_mix_of_changes_leaves_an_old_word(store: TranscriptStore, seed: int) -> None:
    """SQLite moves rows between pages as they grow and go. A copy left behind by a move would
    outlive the row, so what the files hold is compared with what the rows hold."""

    pick = random.Random(seed)
    rows: dict[int, int] = {}
    version = 10
    for item in range(1, 260):
        doing = pick.random()
        if doing < 0.55 or len(rows) < 5:
            count = pick.choice([1, 5, 30, 120, 500])
            rows[item] = _save(store, item, mode=pick.choice(["dictation", "meeting"]), count=count)
        elif doing < 0.75:
            _delete(store, rows.pop(pick.choice(list(rows))))
        else:
            version += 1
            words = _words(item, version, pick.choice([0, 1, 8, 90, 400]))
            row = pick.choice(list(rows.values()))
            if pick.random() < 0.5:
                store.update_text(row, words)
            else:
                store.update_metadata(row, {"notes": words})
        if pick.random() < 0.2:
            store.search(query="mark", limit=5)
    with store._connect() as connection:
        held = " ".join(
            str(value)
            for row in connection.execute("SELECT * FROM transcripts").fetchall()
            for value in row
        )
    del connection
    held = {mark.lower() for mark in re.findall(r"(?i)mark\d+x\d+y", held)}
    assert _marks(store) - held == set()
    assert held <= _marks(store)


def test_a_log_another_program_turned_on_is_turned_off_with_what_it_holds(
    tmp_path: Path, monkeypatch
) -> None:
    """Talkies keeps no write-ahead log, where a deleted word would stay until SQLite empties it.
    Once turned on, by a tool that opened the history, one stays on."""

    store = TranscriptStore(tmp_path / "history.sqlite3")
    tool = sqlite3.connect(store.database)
    assert tool.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    rows = [_save(store, item, count=700) for item in range(1, 4)]
    tool.execute("BEGIN")  # and it reads: it stays on, and Talkies starts without waiting for it
    tool.execute("SELECT count(*) FROM transcripts").fetchone()
    waits, connect = [], sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(
            sqlite3,
            "connect",
            lambda *a, **kw: waits.append(kw.get("timeout")) or connect(*a, **kw),
        )
        TranscriptStore(store.database)
    assert waits[0] == 0
    tool.rollback()
    assert tool.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    tool.close()
    gc.collect()  # Talkies was started again

    store = TranscriptStore(store.database)
    assert [path.name for path in tmp_path.iterdir()] == [store.database.name]
    _delete(store, rows[1])
    assert not _of(_marks(store), 2) and len(_marks(store)) == 10


def _nameless() -> dict[tuple[int, int], int]:
    """The files this process has open that are in no folder any more, and their sizes. SQLite
    takes the name off its temporary files as soon as it has made them."""

    found = {}
    for number in range(3, 1024):
        with contextlib.suppress(OSError):
            about = os.fstat(number)
            if stat.S_ISREG(about.st_mode) and about.st_nlink == 0:
                found[about.st_dev, about.st_ino] = about.st_size
    return found


@pytest.mark.parametrize("kept", [True, False], ids=["as it is", "as SQLite would"])
def test_no_word_is_written_outside_the_historys_folder(
    store: TranscriptStore, monkeypatch, kept: bool
) -> None:
    """Neither as the file is written anew nor as a long list or a search is put in order."""

    for item in range(60):
        _save(store, item, count=9000)
    if not kept:
        for module in (store_module, wall):
            monkeypatch.setattr(module, "keep_in_memory", lambda _connection: None)
    others, seen, connect = _nameless(), [], sqlite3.connect  # pytest has some of its own

    def look() -> bool:
        seen.extend(size for file, size in _nameless().items() if file not in others)
        return False

    def looking(*args, **kwargs) -> sqlite3.Connection:  # noqa: ANN002, ANN003
        connection = connect(*args, **kwargs)
        connection.set_progress_handler(look, 20)
        return connection

    monkeypatch.setattr(sqlite3, "connect", looking)
    reads = (
        lambda: store.search(limit=500),
        lambda: store.search(query="mark", limit=500),
        lambda: mcp.ReadOnlyStore(store.database).search(query="mark", limit=500),
        lambda: store.clear_remains(look),
    )
    for read in reads:
        seen.clear()
        read()
        assert (max(seen, default=0) > 100_000) != kept


def test_no_journal_stays_after_a_change(store: TranscriptStore) -> None:
    _delete(store, _save(store, 1))
    with store._connect() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert [path.name for path in store.database.parent.iterdir()] == [store.database.name]
