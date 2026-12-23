"""A dictation that can't be saved in History still reaches the user: a full disk, a folder that
can't be written to, another program holding the database. It is pasted by the same rules, once,
and one message says that it isn't in History and why."""

from __future__ import annotations

import errno
import json
import sqlite3
import threading

import pytest
from test_landing import SAID, _desk, _status

from talkies import finishing
from talkies.dashboard import _DashboardContext
from talkies.injector import COPIED_MEANWHILE, CopiedMeanwhile, InjectionError, NewerBeganThere

FULL = sqlite3.OperationalError("database or disk is full")
MOVED = ("77", "one", "body")


class Lock:
    """Another program's change to the database, which isn't finished until ``free``."""

    def __init__(self, instance) -> None:
        self.held = sqlite3.connect(
            instance.store.database, isolation_level=None, check_same_thread=False
        )
        self.held.execute("BEGIN IMMEDIATE")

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
    return [text for title, text in notices if title == "Not in History"]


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
    assert _unsaved(notices) == [f"Pasted. It couldn’t be saved: {why}. The sound is kept"]
    assert pills[-1]["message"] == "Not in History"
    assert pills[-1]["detail"].casefold() == why.casefold()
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
    assert "another program is using it" in _unsaved(notices)[0]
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
    assert pills[-1]["kind"] == "held" and len(_unsaved(notices)) == 1
    assert instance.handle({"command": "paste_here"})["ok"] and desk.text == {MOVED: SAID}
    assert not instance.handle({"command": "paste_here"})["ok"]  # once
    _dictate(instance, move=("42", "two", "body"))
    instance.handle({"command": "leave_held"})
    assert pills[-1]["detail"] == "It’s on the clipboard"


def test_one_held_and_saved_after_can_be_discarded_in_history(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    instance.config.behavior.paste_where = "ask"
    save, tries = instance.store.save, []

    def once_full(**row):
        tries.append(row)
        if len(tries) == 1:
            raise FULL
        return save(**row)

    monkeypatch.setattr(instance.store, "save", once_full)
    done, _path = _dictate(instance, move=MOVED)
    assert done["status"] == "held" and _status(instance, done["transcript_id"]) == "saved"
    assert instance._held.transcript_id == done["transcript_id"] and desk.clipboard == ""
    _DashboardContext(instance, instance.store).set_status(done["transcript_id"], "cancelled")
    assert instance._held is None and _unsaved(notices) == []


@pytest.mark.parametrize(
    ("exc", "copied", "said"),
    [
        (NewerBeganThere(), SAID, "Not pasted: the words are on the clipboard"),
        (InjectionError("The Mac is locked"), SAID, "Not pasted: the words are on the clipboard"),
        (CopiedMeanwhile(), "", "Not pasted either: something else was copied just then"),
    ],
    ids=["a newer dictation's app", "no paste possible", "the user copied something"],
)
def test_one_that_cant_be_pasted_either(out, monkeypatch, exc, copied, said) -> None:
    instance, desk, _pills, notices = out
    _failing(monkeypatch, instance, FULL)
    inject = desk.inject

    def refused(text, *, paste=True, **how):
        if paste:
            raise exc
        return inject(text, paste=False, **how)

    monkeypatch.setattr(desk, "inject", refused)
    done, path = _dictate(instance)
    assert desk.text == {} and desk.clipboard == copied and path.is_file()
    assert [text.split(". It couldn’t")[0] for text in _unsaved(notices)] == [said]
    assert [title for title, _text in notices if title.startswith(("Couldn", "Copied"))] == []
    assert done["transcript_id"] is None


def test_a_failed_paste_saved_after_is_told_as_ever(out, monkeypatch) -> None:
    instance, desk, _pills, notices = out
    save, tries = instance.store.save, []

    def once_full(**row):
        tries.append(row)
        if len(tries) == 1:
            raise FULL
        return save(**row)

    monkeypatch.setattr(instance.store, "save", once_full)
    desk.fail = CopiedMeanwhile()
    done, _path = _dictate(instance)
    assert _status(instance, done["transcript_id"]) == "failed"
    assert ("Couldn’t paste", f"Saved in History. {COPIED_MEANWHILE}") in notices


def test_a_history_that_locks_after_the_paste_stops_nothing(out, monkeypatch) -> None:
    """Its audio, which isn't kept, was left lying there, and came back as a failure."""

    instance, desk, pills, notices = out
    instance.config.behavior.keep_dictation_audio = False

    def locked(*_args, **_how):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(instance.store, "set_delivery", locked)
    monkeypatch.setattr(instance.store, "update_metadata", locked)
    done, path = _dictate(instance)
    assert done["ok"] and done["status"] == "pasted" and desk.text == {desk.at: SAID}
    assert pills[-1]["kind"] == "done" and "Something went wrong" not in dict(notices)
    assert not path.exists()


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
