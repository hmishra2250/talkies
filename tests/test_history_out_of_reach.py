"""A dictation that can't be saved in History still reaches the user: a full disk, a folder that
can't be written to, another program holding the database. It is pasted by the same rules, once,
and one message says that it isn't in History and why."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from test_edits import _edit_service, _say
from test_landing import SAID, _desk, _status
from test_service import _write_wav, service

from talkies import finishing
from talkies.config import Config
from talkies.daemon import TalkiesService
from talkies.dashboard import _DashboardContext
from talkies.injector import (
    COPIED_MEANWHILE,
    PARTLY_COPIED,
    PARTLY_PASTED,
    PASTE_UNCERTAIN,
    AccessibilityRequired,
    CopiedMeanwhile,
    InjectionError,
    NewerBeganThere,
    PartlyPasted,
)
from talkies.store import TranscriptStore, is_private, recording_sidecar, write_sidecar

FULL = sqlite3.OperationalError("database or disk is full")
MOVED = ("77", "one", "body")
THEIRS = "what the user copied"
THERE = "the words, as the injector left them"


class Lock:
    """Another program's change to the database, which isn't finished until ``free``."""

    def __init__(self, instance, kind: str = "IMMEDIATE") -> None:
        self.held = sqlite3.connect(
            instance.store.database, isolation_level=None, check_same_thread=False
        )
        self.held.execute(f"BEGIN {kind}")

    def free(self) -> None:
        if self.held.in_transaction:
            self.held.execute("ROLLBACK")
        self.held.close()


@pytest.fixture
def out(tmp_path, monkeypatch):
    """The service, its desk, the pills, and what was said in notifications."""

    instance, desk, pills = _desk(tmp_path, monkeypatch, "follow")
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, text="", **_how: notices.append((title, text))
    )
    return instance, desk, pills, notices


def _unsaved(notices) -> list[str]:
    return [f"{title}: {text}" for title, text in notices if "not in history" in title.casefold()]


def _once_failing(monkeypatch, instance, *, after_the_row: bool = False) -> list[dict]:
    """The first try fails: before the row is written, or as it has been."""

    save, tries = instance.store.save, []

    def once(**row):
        tries.append(row)
        if len(tries) > 1:
            return save(**row)
        if after_the_row:
            save(**row)
        raise FULL

    monkeypatch.setattr(instance.store, "save", once)
    return tries


def _failing(monkeypatch, instance, exc: Exception) -> list[dict]:
    tries: list[dict] = []

    def save(**row):
        tries.append(row)
        raise exc

    monkeypatch.setattr(instance.store, "save", save)
    return tries


def _dictate(instance, meanwhile=lambda: None, move=None) -> tuple[dict, object]:
    """What stopping it was answered with, and its sound. ``meanwhile`` comes once it is said,
    before it is saved."""

    said = instance.transcriber.transcribe

    def transcribe(path):
        meanwhile()
        return said(path)

    instance.transcriber.transcribe = transcribe
    assert instance.handle({"command": "start", "mode": "dictation"})["ok"]
    path = instance.active.path
    if instance.active.place is not None:
        instance.active.place.result(timeout=5)
    if move is not None:
        instance.injector.at = move
    done = instance.handle({"command": "stop"})
    instance.transcriber.transcribe = said
    return done, path


@pytest.mark.parametrize(
    ("exc", "why"),
    [
        (FULL, "the disk is full"),
        (OSError(errno.ENOSPC, "No space left on device"), "the disk is full"),
        (
            sqlite3.OperationalError("attempt to write a readonly database"),
            "its folder can’t be written to",
        ),
        (sqlite3.DatabaseError("file is not a database"), "file is not a database"),
    ],
)
def test_it_is_pasted_and_the_user_is_told_once(out, monkeypatch, exc, why) -> None:
    instance, desk, pills, notices = out
    tries = _failing(monkeypatch, instance, exc)
    done, path = _dictate(instance)
    assert desk.text == {desk.at: SAID}  # once
    assert (done["ok"], done["status"], done["transcript_id"]) == (True, "pasted", None)
    why = why[:1].upper() + why[1:]
    assert _unsaved(notices) == [f"Pasted, but not in History: {why}. The sound is kept"]
    assert (pills[-1]["message"], pills[-1]["detail"]) == ("Pasted, but not in History", why)
    assert "Something went wrong" not in dict(notices)
    assert path.is_file() and len(tries) == 2
    # Undo has what it needs; a spoken edit would have to change the row too.
    assert instance._last_paste.transcript_id is None and instance._typed is None


def test_locked_for_longer_than_a_dictation_waits(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 0.02)
    monkeypatch.setattr(finishing, "SAVE_LATE_SECONDS", 0.03)
    save, waits, locks = instance.store.save, [], []
    monkeypatch.setattr(
        instance.store, "save", lambda **row: (waits.append(row.get("wait")), save(**row))[1]
    )
    try:
        done, path = _dictate(instance, lambda: locks.append(Lock(instance)))
    finally:
        locks[0].free()
    assert done["status"] == "pasted" and desk.text == {desk.at: SAID}
    assert waits == [0.02, 0.03]  # never SQLite's own, which can be a minute
    assert "Another program is using it" in _unsaved(notices)[0]
    assert path.is_file() and instance.store.search(limit=5) == []


def test_locked_until_it_is_pasted_it_is_saved_after(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    instance.config.behavior.keep_dictation_audio = False
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 0.02)
    monkeypatch.setattr(finishing, "SAVE_LATE_SECONDS", 30.0)
    locks, inject = [], desk.inject

    def free_then_paste(text, **how):
        locks[0].free()
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", free_then_paste)

    def meanwhile() -> None:
        locks.append(Lock(instance))
        instance._finishing[0].private = True  # and what it was set to goes along

    done, path = _dictate(instance, meanwhile)
    assert done["status"] == "pasted" and desk.text == {desk.at: SAID}
    (row,) = instance.store.search(limit=5)
    assert (row["id"], row["text"], row["status"]) == (done["transcript_id"], SAID, "pasted")
    metadata = json.loads(row["metadata_json"])
    assert metadata["private"] is True and metadata["timing"]["paste"] >= 0
    assert _unsaved(notices) == [] and not path.exists()  # as ever
    assert instance._last_paste.transcript_id == row["id"]


def test_locked_for_a_moment_it_is_saved_first_as_ever(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 30.0)
    inject, before = desk.inject, []

    def meanwhile() -> None:
        threading.Timer(0.1, Lock(instance).free).start()

    def paste(text, **how):
        before.extend(row["status"] for row in instance.store.search(limit=5))
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", paste)
    done, _path = _dictate(instance, meanwhile)
    assert before == ["saved"] and _status(instance, done["transcript_id"]) == "pasted"
    assert _unsaved(notices) == []


def test_one_held_for_the_pill_is_on_the_clipboard_too(out, monkeypatch) -> None:
    """The pill goes after a minute, and there is no History to find the words in."""

    instance, desk, pills, notices = out
    instance.config.behavior.paste_where = "ask"
    _failing(monkeypatch, instance, FULL)
    done, _path = _dictate(instance, move=MOVED)
    assert done["status"] == "held" and desk.text == {} and desk.clipboard == SAID
    assert pills[-1]["kind"] == "held"
    asks = "Not pasted: say where on the pill. The disk is full. The words are on the clipboard"
    assert _unsaved(notices) == [f"Not in History: {asks}. The sound is kept"]
    assert instance.handle({"command": "paste_here"})["ok"] and desk.text == {MOVED: SAID}
    assert not instance.handle({"command": "paste_here"})["ok"]  # once
    _dictate(instance, move=("42", "two", "body"))
    instance.handle({"command": "leave_held"})
    assert pills[-1]["detail"] == "Left on the clipboard"


def test_one_held_and_saved_after_can_be_discarded_in_history(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    instance.config.behavior.paste_where = "ask"
    _once_failing(monkeypatch, instance)
    done, _path = _dictate(instance, move=MOVED)
    assert done["status"] == "held" and _status(instance, done["transcript_id"]) == "saved"
    assert instance._held.transcript_id == done["transcript_id"] and desk.clipboard == ""
    _DashboardContext(instance, instance.store).set_status(done["transcript_id"], "cancelled")
    assert instance._held is None and _unsaved(notices) == []


def test_the_message_promises_only_what_is_there(out, monkeypatch) -> None:
    """No sound (the full disk took none), and a clipboard that can't be written either."""

    instance, desk, pills, notices = out
    _failing(monkeypatch, instance, FULL)
    paths = []

    def refused(_text, **_how):
        paths[0].unlink()
        raise InjectionError("No clipboard")

    monkeypatch.setattr(desk, "inject", refused)
    monkeypatch.setattr(Path, "unlink", lambda path, unlink=Path.unlink, **_how: unlink(path, True))
    done, path = _dictate(instance, lambda: paths.append(instance._finishing[0].path))
    assert not path.exists() and done["audio_path"] is None
    said = "Not pasted, nor copied: No clipboard. The disk is full"
    assert _unsaved(notices) == [f"Not in History: {said}"]
    assert pills[-1]["detail"] == "Not pasted, nor copied"


def test_a_held_one_that_couldnt_be_copied_doesnt_say_so(out, monkeypatch) -> None:
    instance, desk, pills, notices = out
    instance.config.behavior.paste_where = "ask"
    _failing(monkeypatch, instance, FULL)
    inject = desk.inject

    def no_clipboard(text, *, paste=True, **how):
        if not paste:
            raise InjectionError("No clipboard")
        return inject(text, paste=paste, **how)

    monkeypatch.setattr(desk, "inject", no_clipboard)
    _dictate(instance, move=MOVED)
    asks = "Not pasted, nor copied: say where on the pill. The disk is full. The sound is kept"
    assert _unsaved(notices) == [f"Not in History: {asks}"]
    desk.fail = InjectionError("No keys")
    assert not instance.handle({"command": "paste_here"})["ok"]
    assert (pills[-1]["message"], pills[-1]["detail"]) == ("Couldn’t paste", "Not in History")
    assert notices[-1] == ("Couldn’t paste", "It isn’t in History either")


@pytest.mark.parametrize("later", [True, False], ids=["then it is saved", "it never is"])
def test_no_app_took_it_as_it_was_being_saved_again(out, monkeypatch, later) -> None:
    """X11 tells a moment after the paste, which is during a long second try."""

    instance, _desk_, _pills, notices = out
    tries, save = [], instance.store.save

    def trying(**row):
        tries.append(row)
        if len(tries) == 2:
            instance._paste_unasked(instance._last_paste.at, True)
            if later:
                return save(**row)
        raise FULL

    monkeypatch.setattr(instance.store, "save", trying)
    done, _path = _dictate(instance)
    assert ("Couldn’t paste", "The words are on the clipboard") in notices
    if later:
        assert _status(instance, done["transcript_id"]) == "failed" and not _unsaved(notices)
    else:
        why = "Not pasted: no app took it. The disk is full. The sound is kept"
        assert _unsaved(notices) == [f"Not in History: {why}"]


def test_a_paste_without_a_row_never_gets_another_dictations(out, monkeypatch) -> None:
    """One pasted unsaved while the next was being said, which was then copied, not pasted."""

    instance, desk, _pills, _notices = out
    _once_failing(monkeypatch, instance)
    unsaved = finishing.remember_paste(instance, "Before.", None)
    inject = desk.inject

    def newer(text, *, paste=True, **how):
        instance._last_paste = unsaved
        if paste:
            raise NewerBeganThere()
        return inject(text, paste=False, **how)

    monkeypatch.setattr(desk, "inject", newer)
    done, _path = _dictate(instance)
    assert done["transcript_id"] is not None and unsaved.transcript_id is None


def test_a_first_try_that_wrote_the_row_makes_no_second(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    tries = _once_failing(monkeypatch, instance, after_the_row=True)
    done, _path = _dictate(instance)
    assert len(tries) == 2 and desk.text == {desk.at: SAID}
    (row,) = instance.store.search(limit=5)
    assert (row["id"], row["status"]) == (done["transcript_id"], "pasted")
    assert _unsaved(notices) == []
    # The same words said again are another dictation.
    assert _dictate(instance)[0]["transcript_id"] != row["id"]
    assert len(instance.store.search(limit=5)) == 2 and len(tries) == 3


def test_the_next_dictation_starts_and_stops_during_the_second_try(out, monkeypatch) -> None:
    instance, desk, _pills, _notices = out
    save, tries, answers = instance.store.save, [], []

    def next_one() -> None:
        answers.append(instance.begin({"command": "start", "mode": "dictation"})["ok"])
        answers.append(instance.begin({"command": "stop"}))

    def trying(**row):
        tries.append(row["text"])
        if len(tries) == 1:
            raise FULL
        if len(tries) == 2:  # as if it waited for a lock: the keys are answered meanwhile
            keys = threading.Thread(target=next_one, daemon=True)
            keys.start()
            keys.join(30)
            assert not keys.is_alive()
        return save(**row)

    monkeypatch.setattr(instance.store, "save", trying)
    _dictate(instance)
    assert answers[0] is True and answers[1]()["status"] == "pasted"
    assert desk.text == {desk.at: SAID * 2} and len(instance.store.search(limit=5)) == 2


def test_nothing_else_asks_a_locked_history_before_the_paste(out, monkeypatch) -> None:
    """Whatever did would wait for it as long as the others do, and the words with it: from the
    talk key on, whatever is switched on."""

    instance, desk, _pills, _notices = out
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 0.02)
    behavior = instance.config.behavior
    ours = {"screen_ocr", "sound_cues"}  # of this computer: neither is for a test
    for switch in {field.name for field in dataclasses.fields(behavior)} - ours:
        if getattr(behavior, switch) is False:
            setattr(behavior, switch, True)
    asked: list = []
    connect, inject = instance.store._connect, desk.inject
    monkeypatch.setattr(instance.store, "_connect", lambda: (asked.append(1), connect())[1])

    def paste(text, **how):
        asked.append("pasted")
        lock.free()
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", paste)
    lock = Lock(instance, "EXCLUSIVE")  # not even read
    done, _path = _dictate(instance)
    assert asked[:2] == [1, "pasted"] and _status(instance, done["transcript_id"]) == "pasted"


@pytest.mark.parametrize("said", ["undo that", "delete that", "change Tuesday to Friday"])
def test_a_spoken_edit_after_it_leaves_the_dictation_before_alone(
    tmp_path, monkeypatch, said
) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch)
    watched: list[str] = []
    monkeypatch.setattr(instance, "_watch_edits", lambda text, *_rest: watched.append(text))
    before = _say(instance, "Meet on Tuesday.")
    with monkeypatch.context() as patch:
        _failing(patch, instance, FULL)
        assert _say(instance, "Bring the Tuesday plan.")["transcript_id"] is None
    done = _say(instance, said)
    # Typed as it was said, or taken back by itself: never an edit of what is there.
    assert done["status"] in {"pasted", "empty"} and instance.injector.edits == []
    field = instance.injector.field
    assert field.startswith("Meet on Tuesday.Bring the Tuesday plan.")
    assert instance.store.get(before["transcript_id"])["text"] == "Meet on Tuesday."
    assert "Bring the Tuesday plan." not in watched  # nor is anything learnt from it


@pytest.mark.parametrize(
    ("exc", "copied", "said"),
    [
        (NewerBeganThere(), SAID, "Not pasted: you had begun another dictation"),
        (InjectionError("The screen is locked"), SAID, "Not pasted: The screen is locked"),
        (CopiedMeanwhile(), THEIRS, "Not pasted: something else was copied just then"),
        (
            PartlyPasted(PARTLY_COPIED),
            THEIRS,
            "Only the first part was pasted: something else was copied just then",
        ),
        (
            PartlyPasted(PARTLY_PASTED),
            THERE,
            "Only the first part was pasted: you moved just then",
        ),
        (InjectionError(PASTE_UNCERTAIN), THERE, "Check it was pasted: you moved just then"),
        (
            AccessibilityRequired("Pasting needs Accessibility permission for Talkies"),
            THERE,
            "Not pasted: that needs the Accessibility permission",
        ),
    ],
    ids=[
        "a newer dictation's app",
        "a locked screen",
        "the user copied something",
        "or did between two parts",
        "moved between two parts",
        "moved with the key",
        "no permission",
    ],
)
def test_one_that_cant_be_pasted_either(out, monkeypatch, exc, copied, said) -> None:
    """Whether it is on the clipboard is what is said, and what the user copied stays."""

    instance, desk, pills, notices = out
    desk.clipboard = copied if copied in {THEIRS, THERE} else ""
    _failing(monkeypatch, instance, FULL)
    inject = desk.inject

    def refused(text, *, paste=True, **how):
        if paste:
            raise exc
        return inject(text, paste=False, **how)

    monkeypatch.setattr(desk, "inject", refused)
    done, path = _dictate(instance)
    assert desk.text == {} and desk.clipboard == copied and path.is_file()
    where = "" if copied == THEIRS else ". The words are on the clipboard"
    assert _unsaved(notices) == [
        f"Not in History: {said}. The disk is full{where}. The sound is kept"
    ]
    allow = isinstance(exc, AccessibilityRequired)
    assert pills[-1].get("action") == ("open_permissions" if allow else None)
    assert [title for title, _text in notices if title.startswith(("Couldn", "Copied"))] == []
    assert done["transcript_id"] is None


def test_a_failed_paste_saved_after_is_told_as_ever(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    _once_failing(monkeypatch, instance)
    desk.fail = CopiedMeanwhile()
    done, _path = _dictate(instance)
    assert _status(instance, done["transcript_id"]) == "failed"
    assert ("Couldn’t paste", f"Saved in History. {COPIED_MEANWHILE}") in notices


def test_a_history_that_locks_after_the_paste_stops_nothing(out, monkeypatch) -> None:
    """Its audio, which isn't kept, was left lying there, and came back as a failure."""

    instance, desk, pills, notices = out
    instance.config.behavior.keep_dictation_audio = False
    asked = []

    def locked(*args, **_how):
        asked.append(args)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(instance.store, "set_delivery", locked)
    monkeypatch.setattr(instance.store, "update_metadata", locked)
    done, path = _dictate(instance)
    assert done["ok"] and done["status"] == "pasted" and desk.text == {desk.at: SAID}
    assert pills[-1]["kind"] == "done" and "Something went wrong" not in dict(notices)
    assert not path.exists()
    assert len(asked) == 1  # each would wait for the lock anew, and the next dictation with it


def test_a_cancelled_one_and_a_note_are_as_before(out, monkeypatch) -> None:
    """Nothing of theirs is pasted: what can't be saved is a failure, and the audio stays."""

    instance, desk, _pills, notices = out
    _failing(monkeypatch, instance, FULL)
    for command, mode in (("cancel", "dictation"), ("stop", "note")):
        assert instance.handle({"command": "start", "mode": mode})["ok"]
        path = instance.active.path
        assert not instance.handle({"command": command})["ok"]
        assert path.is_file() and desk.text == {}
    assert _unsaved(notices) == []


# ---- the next start ------------------------------------------------------------------------------


def _left_over(tmp_path) -> dict[str, Path]:
    """Recordings no row names, as a quit or a full disk leaves them."""

    folder = tmp_path / "data" / "talkies" / "recordings"
    folder.mkdir(parents=True, exist_ok=True)
    left = {}
    for hour, mode in enumerate(("dictation", "meeting", "note"), start=10):
        left[mode] = folder / f"2026-12-01_{hour}-00-00-000000-{mode}.wav"
        _write_wav(left[mode], seconds=2)
    write_sidecar(left["meeting"], private=True, notes="- the offer")
    write_sidecar(left["note"], private=False, notes="")
    return left


def test_talkies_starts_when_a_recording_cant_be_recovered(tmp_path, monkeypatch, caplog) -> None:
    service(tmp_path, monkeypatch)
    left, tries, save = _left_over(tmp_path), [], TranscriptStore.save

    def full_for_the_meeting(store, **row):
        tries.append((row["mode"], row.get("wait")))
        if row["mode"] == "meeting":
            raise FULL
        return save(store, **row)

    with monkeypatch.context() as patch:
        patch.setattr(TranscriptStore, "save", full_for_the_meeting)
        started = TalkiesService(Config())
    assert {row["mode"] for row in started.store.search(limit=9)} == {"dictation", "note"}
    assert left["meeting"].is_file() and recording_sidecar(left["meeting"]).is_file()
    assert not recording_sidecar(left["note"]).exists()
    # Another program's lock is waited for once, not by each.
    assert tries == [("dictation", None), ("meeting", None), ("note", 0.0)]
    said = [record.getMessage() for record in caplog.records if "disk is full" in record.message]
    assert len(said) == 1 and str(left["meeting"]) not in said[0]

    again = TalkiesService(Config())
    (row,) = again.store.search(limit=9, mode="meeting")
    metadata = json.loads(row["metadata_json"])
    assert row["audio_path"] == str(left["meeting"]) and is_private(row)
    assert metadata["notes"] == "- the offer"
    assert not recording_sidecar(left["meeting"]).exists()
    assert len(again.store.search(limit=9)) == 3


@pytest.mark.parametrize("what", ["prune_audio", "recover_orphaned_audio"])
def test_talkies_starts_when_history_refuses_what_a_start_does(tmp_path, monkeypatch, what) -> None:
    service(tmp_path, monkeypatch)
    left = _left_over(tmp_path)

    def refuse(*_args, **_how):
        raise FULL

    with monkeypatch.context() as patch:
        patch.setattr(TranscriptStore, what, refuse)
        assert TalkiesService(Config()).handle({"command": "status"})["ok"]
    assert all(path.is_file() for path in left.values())
    TalkiesService(Config())
    assert len(TranscriptStore().search(limit=9)) == 3


def test_nothing_is_touched_when_history_cant_say_what_it_has(tmp_path, monkeypatch) -> None:
    """Each kept sound would look like one never saved."""

    service(tmp_path, monkeypatch)
    left, store = _left_over(tmp_path), TranscriptStore()
    folder = left["meeting"].parent
    before = sorted(folder.iterdir())
    with monkeypatch.context() as patch:
        patch.setattr(store, "_connect", lambda: sqlite3.connect(store.database, timeout=0.02))
        lock = sqlite3.connect(store.database, isolation_level=None)
        lock.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError):
            store.recover_orphaned_audio(folder)
        lock.close()
    assert sorted(folder.iterdir()) == before and store.search(limit=9) == []


def test_a_sound_with_a_damaged_header_is_recovered_as_it_is(tmp_path, monkeypatch) -> None:
    """A part that says it is longer than the whole: Python's reader fell over that."""

    service(tmp_path, monkeypatch)
    left = _left_over(tmp_path)
    whole = left["dictation"].read_bytes()
    damaged = whole[:4] + (36).to_bytes(4, "little") + whole[8:36] + b"LIST" + whole[40:]
    left["dictation"].write_bytes(damaged)
    rows = {row["mode"]: row for row in TalkiesService(Config()).store.search(limit=9)}
    assert set(rows) == {"dictation", "meeting", "note"}
    assert rows["dictation"]["duration_seconds"] is None
    assert json.loads(rows["dictation"]["metadata_json"])["recovery"]["signal"] == "unknown"


def test_the_sound_of_one_not_saved_comes_back_whatever_is_kept(out, monkeypatch) -> None:
    """As every recording without a text: it is all there is."""

    instance, _desk_, _pills, _notices = out
    instance.config.behavior.keep_dictation_audio = False
    with monkeypatch.context() as patch:
        _failing(patch, instance, FULL)
        _done, path = _dictate(instance)
    _write_wav(path, seconds=2)
    (row,) = TalkiesService(instance.config).store.search(limit=9)
    assert (row["status"], row["audio_path"]) == ("failed", str(path)) and path.is_file()


def _full(connection: sqlite3.Connection) -> sqlite3.Connection:
    """As on a full disk: the database can't grow by a page."""

    pages = connection.execute("PRAGMA page_count").fetchone()[0]
    connection.execute(f"PRAGMA max_page_count = {pages}")
    return connection


def _unfolded(store) -> int:
    with sqlite3.connect(store.database) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM transcripts WHERE search_text IS NULL OR word_count IS NULL"
        ).fetchone()[0]


def _keep(store, text: str) -> None:
    store.save(mode="dictation", text=text, audio_path=None, note_path=None, metadata={})


def test_opening_history_again_writes_nothing(tmp_path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _keep(store, SAID)
    TranscriptStore(store.database)  # which folds and counts it
    before = store.database.read_bytes()
    another = sqlite3.connect(store.database, isolation_level=None)
    another.execute("BEGIN IMMEDIATE")  # nor does it wait to write
    assert TranscriptStore(store.database).search(query=SAID[:9])
    another.close()
    assert store.database.read_bytes() == before


def test_a_trigger_an_older_talkies_made_is_replaced(tmp_path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    name = "transcripts_text_changed"

    def held() -> list:
        with sqlite3.connect(store.database) as connection:
            return connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' ORDER BY name"
            ).fetchall()

    ours = held()
    assert len(ours) >= 3
    for older in (f"CREATE TRIGGER {name} AFTER DELETE ON transcripts BEGIN SELECT 1; END", ""):
        with sqlite3.connect(store.database) as connection:
            connection.execute(f"DROP TRIGGER {name}")
            if older:
                connection.execute(older)
        assert held() != ours
        TranscriptStore(store.database)
        assert held() == ours


def test_history_opens_with_no_room_to_fold_what_was_said(tmp_path, monkeypatch) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _keep(store, "The quarterly plan. " * 2000)
    connect = TranscriptStore._connect
    with monkeypatch.context() as patch:
        patch.setattr(TranscriptStore, "_connect", lambda store: _full(connect(store)))
        opened = TranscriptStore(store.database)
        assert len(opened.search(query="quarterly")) == 1 and opened.stats()
    assert _unfolded(store) == 1
    TranscriptStore(store.database)
    assert _unfolded(store) == 0


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="may write anywhere")
@pytest.mark.parametrize("what", ["the file", "its folder"])
def test_talkies_starts_when_history_cant_be_written_to(tmp_path, monkeypatch, what) -> None:
    service(tmp_path, monkeypatch)
    store = TranscriptStore()
    _keep(store, SAID)  # neither folded nor counted yet
    closed = store.database if what == "the file" else store.database.parent
    mode = closed.stat().st_mode
    monkeypatch.setattr("talkies.config._make_private", lambda _path: None)  # opens it again
    closed.chmod(mode & ~0o222)
    try:
        started = TalkiesService(Config())
        assert [row["text"] for row in started.store.search(query=SAID[:9])] == [SAID]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            _keep(started.store, "And another.")
    finally:
        closed.chmod(mode)
    assert _unfolded(store) == 1
    TalkiesService(Config())
    assert _unfolded(store) == 0


@pytest.fixture
def small_disk(tmp_path):
    """A disk of 4 MB, seen by nobody else. Only a Mac lets a user make one."""

    if sys.platform != "darwin":
        pytest.skip("needs a disk of its own")
    image, folder = tmp_path / "small.dmg", tmp_path / "small"
    folder.mkdir()
    make = ["hdiutil", "create", "-quiet", "-size", "4m", "-fs", "HFS+", str(image)]
    show = ["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(folder), str(image)]
    try:
        for command in (make, show):
            subprocess.run(command, check=True, timeout=60, capture_output=True)
        yield folder
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"no disk could be made: {exc}")
    finally:
        if os.path.ismount(folder):
            subprocess.run(
                ["hdiutil", "detach", "-quiet", "-force", str(folder)], check=False, timeout=60
            )


def test_talkies_starts_on_a_disk_with_nothing_free(tmp_path, monkeypatch, small_disk) -> None:
    service(tmp_path, monkeypatch)
    monkeypatch.setenv("XDG_STATE_HOME", str(small_disk / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(small_disk / "data"))
    _keep(TalkiesService(Config()).store, SAID)
    left = small_disk / "data" / "talkies" / "recordings" / "2026-12-01_10-00-00-000000-note.wav"
    _write_wav(left, seconds=1)
    write_sidecar(left, private=True, notes="- the offer")
    filler = small_disk / "filler"
    with filler.open("wb", buffering=0) as rest, contextlib.suppress(OSError):
        while True:
            rest.write(b"x" * 4096)
    assert shutil.disk_usage(small_disk).free < 4096

    started = TalkiesService(Config())
    assert [row["text"] for row in started.store.search(query=SAID[:9])] == [SAID]
    assert left.is_file() and recording_sidecar(left).is_file()
    filler.unlink()
    rows = TalkiesService(Config()).store.search(limit=5, mode="note")
    assert len(rows) == 1 and is_private(rows[0])
