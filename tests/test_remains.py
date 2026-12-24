"""Clearing, once, what earlier versions of Talkies deleted from History and left in its file."""

from __future__ import annotations

import builtins
import contextlib
import io
import os
import re
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from test_deleted_words import _delete, _marks, _of, _save, sqlite_as_most_build_it  # noqa: F401
from test_history_out_of_reach import _dictate, _unsaved, out  # noqa: F401
from test_landing import SAID
from test_service import service

from talkies import daemon, finishing, remains
from talkies import store as store_module
from talkies.remains import Remains
from talkies.store import TranscriptStore

ITEMS = 40


@pytest.fixture
def old(tmp_path: Path) -> Path:
    """A history as an earlier Talkies left it: every other item deleted, and only let go of."""

    database = tmp_path / "history.sqlite3"
    store = TranscriptStore(database)
    store._connect = lambda: sqlite3.connect(database)  # which asked for nothing
    rows = [_save(store, item, count=300) for item in range(1, ITEMS + 1)]
    store.create_folder("Clients")
    for row in rows[::2]:
        _delete(store, row)
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE meta")
    connection.close()
    assert _of(_marks(store), 1) and _of(_marks(store), 2)
    return database


def _rows(database: Path) -> dict[str, list]:
    """Everything the history holds but the notes it keeps about itself."""

    connection = sqlite3.connect(database)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        tables = "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'meta'"
        return {
            name: sorted(connection.execute(f"SELECT * FROM {name}").fetchall(), key=repr)
            for (name,) in connection.execute(tables).fetchall()
        }
    finally:
        connection.close()


def _deleted(store: TranscriptStore) -> set[str]:
    marks = _marks(store)
    return set().union(*(_of(marks, item) for item in range(1, ITEMS + 1, 2)))


def test_it_is_cleared_once_and_everything_else_stays(old: Path, monkeypatch) -> None:
    monkeypatch.setattr(remains, "QUIET_SECONDS", 0.0)
    store = TranscriptStore(old)
    before = _rows(old)
    assert store.has_remains and _deleted(store)

    job = Remains(store, idle=lambda: True, mains=lambda: True)
    job.tick()
    assert job.wait(30)

    assert not _deleted(store) and not store.has_remains
    assert _rows(old) == before and len(before["transcripts"]) == ITEMS / 2
    assert [path.name for path in old.parent.iterdir()] == [old.name]
    monkeypatch.setattr(store, "clear_remains", lambda _stop: pytest.fail("once is enough"))
    job._next = float("-inf")
    job.tick()
    assert job.wait(30)
    assert not TranscriptStore(old).has_remains


def test_a_new_history_has_nothing_to_clear(tmp_path: Path) -> None:
    assert not TranscriptStore(tmp_path / "history.sqlite3").has_remains
    assert not TranscriptStore(tmp_path / "history.sqlite3").has_remains


def test_it_waits_until_nothing_has_been_under_way_for_a_while(old: Path, monkeypatch) -> None:
    clock, idle, asked = [1000.0], [True], []
    monkeypatch.setattr(remains.time, "monotonic", lambda: clock[0])
    store = TranscriptStore(old)
    monkeypatch.setattr(store, "clear_remains", lambda _stop: asked.append(clock[0]) or "no room")
    job = Remains(store, idle=lambda: idle[0], mains=lambda: True)
    for second in range(0, 1100, 10):  # a dictation at 500 s: nor in the minutes after the start
        clock[0], idle[0] = 1000.0 + second, second != 500
        job.tick()
        assert job.wait(30)
    assert not asked
    clock[0] = 1000.0 + 1100
    job.tick()
    assert job.wait(30) and asked == [2100.0]
    clock[0] += 60  # given up: not again at once
    job.tick()
    assert job.wait(30) and len(asked) == 1


def test_on_a_battery_it_waits_for_the_charger_not_for_another_day(old: Path, monkeypatch) -> None:
    clock, mains = [1000.0], [False]
    monkeypatch.setattr(remains.time, "monotonic", lambda: clock[0])
    store = TranscriptStore(old)
    job = Remains(store, idle=lambda: True, mains=lambda: mains[0])
    clock[0] += 600
    job.tick()
    assert job.wait(30) and store.has_remains and _deleted(store)
    clock[0], mains[0] = clock[0] + 600, True
    job.tick()
    assert job.wait(30) and not store.has_remains and not _deleted(store)


def test_on_the_services_loop_it_opens_no_file_and_no_database(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    clock, started = [time.monotonic()], []
    instance.store.has_remains = True

    class Thread:
        def __init__(self, **said: object) -> None:
            started.append(said["name"])

        def start(self) -> None:
            pass

        def join(self, _timeout: float | None = None) -> None:
            pass

        def is_alive(self) -> bool:
            return False

    def opened(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"opened on the loop: {args}")

    with monkeypatch.context() as patch:
        patch.setattr(remains.threading, "Thread", Thread)
        patch.setattr(remains.time, "monotonic", lambda: clock[0])
        for owner, name in (
            (sqlite3, "connect"),
            (subprocess, "Popen"),
            (builtins, "open"),
            (io, "open"),
            *((os, name) for name in ("open", "stat", "listdir", "scandir")),
        ):
            patch.setattr(owner, name, opened)
        for _ in range(3):  # too soon, due, begun
            instance.remains.tick()
            clock[0] += remains.QUIET_SECONDS + 1
        patch.setattr(instance, "active", object())
        instance.remains.tick()
    assert started == ["talkies-remains"] * 2


def test_the_services_loop_never_waits_for_it(old: Path, monkeypatch) -> None:
    monkeypatch.setattr(remains, "QUIET_SECONDS", 0.0)
    store = TranscriptStore(old)
    began, go_on, threads = threading.Event(), threading.Event(), []

    def held(_stop: object) -> str:
        threads.append(threading.current_thread())
        began.set()
        go_on.wait(20)
        return ""

    monkeypatch.setattr(store, "clear_remains", held)
    job = Remains(store, idle=lambda: True, mains=lambda: True)
    job.tick()
    assert began.wait(20) and not job.wait(0)
    job._next = float("-inf")
    job.tick()  # and doesn't begin a second
    go_on.set()
    assert job.wait(20)
    assert [thread is threading.current_thread() for thread in threads] == [False]


def test_a_recording_that_begins_ends_it_at_once_until_another_day(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    before, asked = _rows(old), []

    def begins() -> bool:
        asked.append(True)
        return len(asked) >= 3

    monkeypatch.setattr(store_module, "PROGRESS_STEPS", 50)  # a small history is soon written
    assert store.clear_remains(begins) == "interrupted"
    assert len(asked) == 3 and store.has_remains and _rows(old) == before
    _save(store, 90)  # the dictation is saved
    assert _of(_marks(store), 90) and _deleted(store)

    assert "today" in store.clear_remains(lambda: False) and _deleted(store)
    assert "today" in TranscriptStore(old).clear_remains(lambda: False)  # started again

    class Tomorrow(date):
        @classmethod
        def today(cls) -> date:
            return date.fromordinal(date.today().toordinal() + 1)

    monkeypatch.setattr(store_module, "date", Tomorrow)
    assert store.clear_remains(lambda: False) == ""
    assert not _deleted(store) and _of(_marks(store), 90)


def test_a_history_of_some_hundred_items_is_broken_off_too(old: Path) -> None:
    """With the number of steps the app has. They are counted by the row, not by its length."""

    with sqlite3.connect(old) as connection:
        connection.executemany(
            "INSERT INTO transcripts (created_at, mode, text, metadata_json) VALUES (?, ?, ?, ?)",
            [("2026-12-01T10:00:00+00:00", "meeting", "word " * 2000, "{}")] * 300,
        )
    connection.close()
    store, asked = TranscriptStore(old), []
    before = _rows(old)

    def begins() -> bool:
        asked.append(True)
        return len(asked) >= 3

    assert store.clear_remains(begins) == "interrupted"
    assert len(asked) == 3 and store.has_remains and _rows(old) == before


def test_it_needs_room_for_the_file_once_more(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    size, spare = old.stat().st_size, store_module.SPARE_BYTES
    usage = shutil.disk_usage(old.parent)
    free = [size + spare - 1]
    monkeypatch.setattr(
        store_module.shutil, "disk_usage", lambda _folder: usage._replace(free=free[0])
    )
    assert "room" in store.clear_remains(lambda: pytest.fail("begun")) and _deleted(store)
    free[0] += 100_000
    assert store._room_to_clear()


def test_it_needs_the_memory_for_the_new_file(old: Path, monkeypatch) -> None:
    assert store_module._memory_to_use() > 50_000_000  # of the computer these tests run on
    store = TranscriptStore(old)
    monkeypatch.setattr(store_module, "_memory_to_use", lambda: 2 * old.stat().st_size - 1)
    assert "memory" in store.clear_remains(lambda: pytest.fail("begun")) and _deleted(store)


def test_without_the_memory_after_all_the_log_does_not_say_it_is_done(
    old: Path, monkeypatch, caplog
) -> None:
    monkeypatch.setattr(remains, "QUIET_SECONDS", 0.0)
    store = TranscriptStore(old)

    def lacking(_stop: object) -> str:
        raise MemoryError

    monkeypatch.setattr(store, "clear_remains", lacking)
    job = Remains(store, idle=lambda: True, mains=lambda: True)
    with caplog.at_level("INFO", logger=remains.LOG.name):
        job.tick()
        assert job.wait(30)
    assert [record.getMessage().split(": ")[-1] for record in caplog.records] == ["MemoryError"]


def test_a_history_another_program_is_reading_is_left_for_later(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    monkeypatch.setattr(store, "_waits", 0.1)
    before = _rows(old)
    other = sqlite3.connect(old)
    other.execute("BEGIN")
    other.execute("SELECT count(*) FROM transcripts").fetchone()
    # It can't even write down that it tried.
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        store.clear_remains(lambda: False)
    other.close()
    assert store.has_remains and _rows(old) == before
    assert store.clear_remains(lambda: False) == "" and not _deleted(store)


def test_a_disk_that_fills_up_leaves_the_history_as_it_was(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    for item in range(100, 110):
        _save(store, item, count=20000)
    store = TranscriptStore(old)
    before = _rows(old)
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)

    def fills_up() -> bool:  # while the new file is made: no file can be written past this
        resource.setrlimit(resource.RLIMIT_FSIZE, (200_000, limits[1]))
        return False

    monkeypatch.setattr(store_module, "PROGRESS_STEPS", 50)
    try:
        given_up = store.clear_remains(fills_up)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert re.search("full|I/O", given_up) and store.has_remains
    assert _rows(old) == before
    _save(store, 93)
    assert _of(_marks(store), 93)


def test_a_dictation_saved_meanwhile_waits_and_is_kept(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    monkeypatch.setattr(store_module, "PROGRESS_STEPS", 50)
    began, saved = threading.Event(), []

    def dictate() -> None:
        assert began.wait(20)
        saved.append(_save(store, 91, mode="dictation"))

    def stop() -> bool:  # never: as if the recording had begun as the copying did
        if not began.is_set() and held():
            began.set()
        time.sleep(0.01)
        return False

    def held() -> bool:  # SQLite reads the tables' names first: one that saves then comes first
        try:
            with contextlib.closing(sqlite3.connect(old, timeout=0)) as probe:
                probe.execute("SELECT count(*) FROM transcripts").fetchone()
        except sqlite3.OperationalError:
            return True
        return False

    other = threading.Thread(target=dictate)
    other.start()
    given_up = store.clear_remains(stop)
    other.join(60)
    assert given_up == "" and not _deleted(store)
    assert store.get(saved[0])["text"].startswith("Mark91x0y")


CLEAR = """
import sys
from pathlib import Path
from talkies.store import TranscriptStore
store = TranscriptStore(Path(sys.argv[1]))
print("ready", flush=True)
print(repr(store.clear_remains(lambda: False)), flush=True)
"""


@pytest.mark.parametrize("moment", ["making the new file", "copying it over the old one"])
def test_killed_part_way_it_harms_nothing(old: Path, moment: str) -> None:
    store = TranscriptStore(old)
    for item in range(100, 125):  # long enough to be caught at it
        _save(store, item, count=20000)
    store = TranscriptStore(old)  # the folded copies are made
    before = _rows(old)
    journal = old.with_name(f"{old.name}-journal")
    command = [sys.executable, "-c", CLEAR, str(old)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as clearing:
        assert clearing.stdout.readline() == "ready\n"
        until = time.monotonic() + 20
        while clearing.poll() is None and time.monotonic() < until:
            # The journal of the day's note is a page or two; the copying's grows with the file.
            if moment.startswith("making") or (journal.exists() and _size(journal) > 100_000):
                break
        clearing.send_signal(signal.SIGKILL)
        clearing.wait()
    if clearing.returncode != -signal.SIGKILL or (
        moment.startswith("copying") and not _size(journal)
    ):
        pytest.skip("it was over before it could be killed")
    store = TranscriptStore(old)  # SQLite puts back what the journal holds
    assert _rows(old) == before
    _save(store, 92)
    assert _of(_marks(store), 92) and _of(_marks(store), 2)


QUIT = """
import sys, threading, time
from pathlib import Path
from talkies import remains, store
moment = sys.argv[2]
remains.QUIET_SECONDS = 0.0
store.PROGRESS_STEPS = 50  # a small history is soon written
if moment == "copying, with no time left":
    remains.ENDING_SECONDS = 0.0
making = threading.Event()

def idle():
    if threading.current_thread().name == "talkies-remains":
        making.set()
        while moment == "making the new file" and not job._ended:
            time.sleep(0.01)
    return True

job = remains.Remains(store.TranscriptStore(Path(sys.argv[1])), idle=idle, mains=lambda: True)
job.tick()
making.wait(60)
print("making", flush=True)
sys.stdin.readline()
print("over" if job.wait(0) else "under way", flush=True)
job.close()
"""


@pytest.mark.parametrize(
    "moment", ["making the new file", "copying it over the old one", "copying, with no time left"]
)
def test_quit_part_way_it_harms_nothing(old: Path, moment: str) -> None:
    """As Quit and a restart end it, and with that the process and its threads."""

    store = TranscriptStore(old)
    for item in range(100, 125):
        _save(store, item, count=20000)
    store = TranscriptStore(old)  # the folded copies are made
    before = _rows(old)
    journal = old.with_name(f"{old.name}-journal")
    command = [sys.executable, "-c", QUIT, str(old), moment]
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "text": True}
    with subprocess.Popen(command, **pipes) as talkies:
        assert talkies.stdout.readline() == "making\n"
        until = time.monotonic() + 20
        while moment.startswith("copying") and time.monotonic() < until:
            if _size(journal) > 100_000 or talkies.poll() is not None:
                break
        said, _ = talkies.communicate("quit\n", timeout=60)
    assert talkies.returncode == 0
    if said != "under way\n":
        pytest.skip("it was over before Talkies could be quit")
    left = sorted(path.name for path in old.parent.iterdir())
    if moment != "copying, with no time left":
        assert left == [old.name]  # no journal, and no half of a new file
    elif not _size(journal):
        pytest.skip("it was over before the process was")
    store = TranscriptStore(old)
    assert _rows(old) == before
    assert store.has_remains == (moment != "copying it over the old one") == bool(_deleted(store))
    _save(store, 92)
    assert _of(_marks(store), 92) and _of(_marks(store), 2)
    # A journal cut off before its first sync, when the history hasn't been touched yet, is none
    # to SQLite: it goes with the next change, not with the opening.
    assert [path.name for path in old.parent.iterdir()] == [old.name]


def test_talkies_ends_it_when_it_ends(monkeypatch) -> None:
    ending = MagicMock()
    monkeypatch.setattr(daemon, "stop_overlay", ending.stop_overlay)
    monkeypatch.setattr(daemon, "wayland", ending.wayland)
    daemon.Daemon._stop_companions(ending)
    assert ending.mock_calls[-2:] == [call.stop_overlay(), call.service.remains.close()]


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def test_it_is_for_when_nothing_at_all_is_under_way(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.remains.idle()
    for busy in ("_writing_up", "_separating", "_retrying"):
        getattr(instance, busy).add(7)
        assert not instance.remains.idle(), busy
        getattr(instance, busy).clear()
    with instance._operation_lock:
        assert not instance.remains.idle()
    instance._finishing.append(object())  # stopped, and not saved yet
    assert not instance.remains.idle()
    instance._finishing.clear()
    instance.meeting_watcher.current = object()  # a call, recorded or not
    assert not instance.remains.idle()
    instance.meeting_watcher.current = None
    assert instance.remains.idle()
    monkeypatch.setattr(instance, "active", object())
    assert not instance.remains.idle()


def test_a_meeting_about_to_start_ends_it(tmp_path: Path, monkeypatch) -> None:
    """It reads the voices remembered before it is under way, and would wait for the clearing."""

    instance, idle = service(tmp_path, monkeypatch), []
    monkeypatch.setattr(instance, "_start", lambda *_, **__: idle.append(instance.remains.idle()))
    instance.start("meeting")
    assert idle == [False] and instance.remains.idle()


def test_the_log_says_once_why_it_is_not_done(old: Path, monkeypatch, caplog) -> None:
    clock = [1000.0]
    monkeypatch.setattr(remains.time, "monotonic", lambda: clock[0])
    store = TranscriptStore(old)
    given_up = ["interrupted", *["it was tried today"] * 5, "the disk lacks the room", ""]
    monkeypatch.setattr(store, "clear_remains", lambda _stop: given_up.pop(0))
    job = Remains(store, idle=lambda: True, mains=lambda: True)
    with caplog.at_level("INFO", logger=remains.LOG.name):
        while given_up:
            clock[0] += 600
            job.tick()
            assert job.wait(30)
    said = [record.getMessage().split(": ")[-1] for record in caplog.records]
    assert said[:3] == ["interrupted", "it was tried today", "the disk lacks the room"]
    assert len(said) == 4 and said[3].startswith("Cleared")


def _held_copying(monkeypatch, instance, until: threading.Event, after: Callable) -> Callable:
    """Clear the service's history, with the copying held until ``until``; call it to wait for the
    end. Never broken off: the recording begins as the copying does."""

    connect, copying, given_up = sqlite3.connect, threading.Event(), []

    class Held(sqlite3.Connection):
        def execute(self, sql: str, *rest: object) -> sqlite3.Cursor:
            if sql != "VACUUM":
                return super().execute(sql, *rest)
            super().execute("BEGIN EXCLUSIVE")  # as the copying has it: not even read
            copying.set()
            until.wait(60)
            after()
            return super().execute("ROLLBACK")

    def clear() -> None:
        given_up.append(instance.store.clear_remains(lambda: False))

    def ended() -> bool:
        clearing.join(60)
        return given_up == [""]

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, **{"factory": Held, **k}))
    clearing = threading.Thread(target=clear, daemon=True)
    clearing.start()
    assert copying.wait(60)
    return ended


def test_a_dictation_during_the_copying_is_pasted_first(out, monkeypatch) -> None:  # noqa: F811
    """The copying is held until the words are pasted, and a while after: the second try comes
    when it is over, the dictation has its one row, and the user sees what they always see."""

    instance, desk, pills, notices = out
    _dictate(instance)
    usual = notices.copy(), [pill.get("kind") for pill in pills]
    notices.clear()
    pills.clear()
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(finishing, "SAVE_LATE_SECONDS", 60.0)
    monkeypatch.setattr(store_module, "CLEARING_SECONDS", 60.0)
    pasted, order = threading.Event(), []
    inject, save = desk.inject, instance.store.save

    def paste(text: str, **how: object) -> object:
        order.append("pasted")
        pasted.set()
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", paste)
    monkeypatch.setattr(instance.store, "save", lambda **row: (order.append("try"), save(**row))[1])
    ended = _held_copying(
        monkeypatch, instance, pasted, lambda: (time.sleep(1), order.append("copied"))
    )
    done, _path = _dictate(instance)
    assert ended() and order == ["try", "pasted", "copied", "try"]
    assert desk.text == {desk.at: SAID * 2}
    row, _first = instance.store.search(limit=5)
    assert (row["id"], row["text"], row["status"]) == (done["transcript_id"], SAID, "pasted")
    assert (notices, [pill.get("kind") for pill in pills]) == usual


def test_a_copying_that_takes_too_long_is_not_waited_out(out, monkeypatch) -> None:  # noqa: F811
    """The next dictation waits for this one's turn to end. What the user is told is true."""

    instance, desk, pills, notices = out
    for owner, name in (
        (finishing, "SAVE_WAIT_SECONDS"),
        (finishing, "SAVE_LATE_SECONDS"),
        (store_module, "CLEARING_SECONDS"),
    ):
        monkeypatch.setattr(owner, name, 0.1)
    answered = threading.Event()
    ended = _held_copying(monkeypatch, instance, answered, lambda: None)
    done, path = _dictate(instance)
    answered.set()
    why = "Talkies was tidying up its History"
    assert done["status"] == "pasted" and desk.text == {desk.at: SAID}
    assert _unsaved(notices) == [f"Pasted, but not in History: {why}. The sound is kept"]
    assert pills[-1]["detail"] == why and path.is_file()
    assert ended() and instance.store.search(limit=5) == []


def test_only_its_own_clearing_is_waited_for_longer(old: Path, monkeypatch) -> None:
    store = TranscriptStore(old)
    connect, waits = sqlite3.connect, []

    def noting(*args: object, **how: object) -> sqlite3.Connection:
        waits.append(how["timeout"])
        return connect(*args, **how)

    def meanwhile() -> bool:
        store._connect().close()
        return False

    monkeypatch.setattr(sqlite3, "connect", noting)
    monkeypatch.setattr(store_module, "PROGRESS_STEPS", 50)
    assert store.clear_remains(meanwhile) == ""
    store._connect().close()
    own = store_module.CLEARING_SECONDS
    assert waits[:2] == [5.0, 5.0] and waits[-1] == 5.0  # to write down the day, to clear, after
    assert len(waits) > 3 and set(waits[2:-1]) == {own}


def test_while_another_program_has_it_open_it_tries_every_hour(old: Path, monkeypatch) -> None:
    """Not another day, or a window left open could put it off for weeks. And nobody waits longer
    for that program than ever."""

    clock, tries, since = [1000.0], [], []
    monkeypatch.setattr(remains.time, "monotonic", lambda: clock[0])
    store = TranscriptStore(old)
    before, connect = _rows(old), store._connect
    other = sqlite3.connect(old, check_same_thread=False)

    def begins_to_read() -> bool:  # once the day is written down, just before the clearing
        tries.append(clock[0])
        if len(tries) < 3:
            other.execute("BEGIN")
            other.execute("SELECT count(*) FROM transcripts").fetchone()
            since.clear()
        return True

    def connecting() -> sqlite3.Connection:
        if other.in_transaction:
            since.append("the clearing" if not since else "the day taken back")
            if len(since) == 2:
                assert store._not_clearing.is_set() and _rows(old) == before
                other.rollback()
        return connect()

    monkeypatch.setattr(store, "_room_to_clear", begins_to_read)
    monkeypatch.setattr(store, "_connect", connecting)
    job = Remains(store, idle=lambda: True, mains=lambda: True)
    for second in range(0, 12_000, 60):
        clock[0] = 1000.0 + second
        job.tick()
        assert job.wait(60) and store.has_remains == (len(tries) < 3)
    other.close()
    assert tries == [1600.0, 5200.0, 8800.0]
    assert not _deleted(store) and _rows(old) == before


def test_the_words_of_the_rows_are_all_that_is_left(old: Path) -> None:
    store = TranscriptStore(old)
    assert store.clear_remains(lambda: False) == ""
    held = set(re.findall(r"mark\d+x\d+y", repr(_rows(old)).lower()))
    assert _marks(store) == held
