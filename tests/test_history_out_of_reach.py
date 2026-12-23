"""A dictation that can't be saved in History still reaches the user: a full disk, a folder that
can't be written to, another program holding the database. It is pasted by the same rules, once,
and one message says that it isn't in History and why."""

from __future__ import annotations

import errno
import json
import sqlite3
import threading
from pathlib import Path

import pytest
from test_edits import _edit_service, _say
from test_landing import SAID, _desk, _status

from talkies import finishing
from talkies.dashboard import _DashboardContext
from talkies.injector import COPIED_MEANWHILE, CopiedMeanwhile, InjectionError, NewerBeganThere

FULL = sqlite3.OperationalError("database or disk is full")
MOVED = ("77", "one", "body")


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
    assert pills[-1]["detail"] == "It’s on the clipboard"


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
    assert _unsaved(notices) == ["Not in History: Not pasted. The disk is full"]
    assert pills[-1]["detail"] == "Not pasted. The disk is full"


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
    """Whatever did would wait for it as long as the others do, and the words with it."""

    instance, desk, _pills, _notices = out
    monkeypatch.setattr(finishing, "SAVE_WAIT_SECONDS", 0.02)
    asked, locks = [], []
    connect, inject = instance.store._connect, desk.inject
    monkeypatch.setattr(instance.store, "_connect", lambda: (asked.append(1), connect())[1])

    def paste(text, **how):
        asked.append("pasted")
        locks[0].free()
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", paste)

    def meanwhile() -> None:
        locks.append(Lock(instance, "EXCLUSIVE"))  # not even read
        asked.clear()

    done, _path = _dictate(instance, meanwhile)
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
        (NewerBeganThere(), SAID, "Not pasted. The disk is full. The words are on the clipboard"),
        (
            InjectionError("Locked"),
            SAID,
            "Not pasted. The disk is full. The words are on the clipboard",
        ),
        (
            CopiedMeanwhile(),
            "",
            "Not pasted either: something else was copied just then. The disk is full",
        ),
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
    assert _unsaved(notices) == [f"Not in History: {said}. The sound is kept"]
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
