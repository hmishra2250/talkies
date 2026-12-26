"""A change in Settings that only keeps more on this computer is made at once and holds for words
already spoken; one that lets more leave waits until they are done. No real model or network."""

from __future__ import annotations

import json
import threading

import pytest
from mac_keyboard import eventually
from test_llm import claude_result, fake_cli
from test_overlapping import START, STOP, dictate, talkies  # noqa: F401

from talkies import destinations, ledger, outbound
from talkies.audio import AudioError
from talkies.llm import ClaudeCLI
from talkies.store import is_private
from talkies.transforms import SENDING_OFF

BUSY = {"ok": False, "error": "Talkies is busy"}


def put(key: str, value: object) -> dict:
    return {"command": "set_option", "key": key, "value": value}


NEVER, HERE = put("never_send", True), put("edit_provider", "local")
either = pytest.mark.parametrize("change", [NEVER, HERE], ids=["never_send", "edits_here"])


@pytest.fixture
def cloud(talkies, tmp_path, monkeypatch):  # noqa: F811
    """Dictations are rewritten by a (fake) Claude Code, which notes what it was given."""

    executable, talkies.given = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result("Rewritten.")
    )
    talkies.config.behavior.edit_provider = "claude-cli"
    talkies.config.behavior.check_edits = False  # or this answer is no edit of what was said
    talkies.config.transforms = {"Mail": "Make it polite"}
    monkeypatch.setattr("talkies.daemon.cloud_editor", lambda *_a, **_k: ClaudeCLI(executable))
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: object())
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Mail")
    return talkies


def test_without_a_change_they_go_where_the_user_chose(cloud) -> None:
    dictate(cloud)
    cloud.transcriber.go.set()
    assert eventually(lambda: cloud.idle, 60)
    assert cloud.pasted == ["Rewritten."] and cloud.given.exists()


@either
def test_words_that_have_not_left_yet_stay_here(cloud, change) -> None:
    dictate(cloud)
    dictate(cloud)  # one is being transcribed, and one waits for its turn
    assert eventually(lambda: cloud.transcriber.heard)
    assert cloud.handle(change)["ok"]
    cloud.transcriber.go.set()
    assert eventually(lambda: cloud.idle, 60)
    assert cloud.pasted == ["old words 1", "old words 2"]  # as cleaned, without the model
    assert not cloud.given.exists()
    assert "sent" not in {trip["state"] for trip in ledger.trips()} - {"blocked"}


@either
def test_one_being_sent_is_stopped(cloud, monkeypatch, change) -> None:
    monkeypatch.setenv("FAKE_SLEEP", "120")
    monkeypatch.setenv("FAKE_OUT", "")  # it has the words, and hasn't answered
    dictate(cloud)
    cloud.transcriber.go.set()
    assert eventually(cloud.given.exists, 60)
    assert cloud.handle(change)["ok"]
    assert eventually(lambda: cloud.idle, 60)  # not after two minutes
    assert cloud.pasted == ["old words 1"]
    kept = json.loads(cloud.store.recent(1)[0]["metadata_json"])["transform"]
    assert change is HERE or kept["fallback"] == SENDING_OFF


@either
def test_one_just_about_to_be_sent_is_not(cloud, monkeypatch, change) -> None:
    """The program has started and passed every check, and hasn't been given the words."""

    add, answers = ledger.add, []

    def late(**trip):
        row = add(**trip)
        if not answers:
            answers.append(None)
            answers[0] = cloud.handle(change)
        return row

    monkeypatch.setattr(ledger, "add", late)
    dictate(cloud)
    cloud.transcriber.go.set()
    assert eventually(lambda: cloud.idle, 60)
    assert answers[0]["ok"] and cloud.pasted == ["old words 1"]
    assert not cloud.given.exists()


def test_what_lets_more_leave_waits_until_the_words_are_done(cloud) -> None:
    assert cloud.handle(NEVER)["ok"]
    dictate(cloud)
    more = [
        put("never_send", False),
        put("edit_provider", "codex-cli"),
        put("notes_provider", "claude-cli"),
        put("shadow_provider", "claude"),
        put("mcp_ask_by_voice", True),
        put("check_for_updates", True),
        put("calendar_ics", "https://example.com/calendar.ics"),
    ]
    assert [cloud.handle(change) for change in more] == [BUSY] * len(more)
    assert outbound.never()
    cloud.transcriber.go.set()
    assert eventually(lambda: cloud.idle, 60)
    assert cloud.pasted == ["old words 1"] and not cloud.given.exists()
    assert cloud.handle(put("never_send", False))["ok"] and not outbound.never()


def test_what_lets_less_leave_is_never_refused(cloud) -> None:
    behavior = cloud.config.behavior
    behavior.notes_provider, behavior.shadow_provider = "codex-cli", "claude"
    behavior.mcp_ask_by_voice = behavior.check_for_updates = True
    dictate(cloud)
    for key, value in (
        ("edit_provider", "local"),
        ("notes_provider", "local"),
        ("shadow_provider", ""),
        ("mcp_ask_by_voice", False),
        ("check_for_updates", False),
        ("calendar_names", False),
        ("calendar_ics", ""),
    ):
        assert cloud.handle(put(key, value))["ok"], key
        assert getattr(behavior, key) == value
    # What changes nothing about it waits, as any setting does.
    assert cloud.handle(put("shadow_provider", "local")) == BUSY
    assert cloud.handle(put("paste", False)) == BUSY
    cloud.transcriber.go.set()
    assert eventually(lambda: cloud.idle, 60)


def test_a_switch_that_cannot_be_saved_is_not_called_on(cloud, monkeypatch) -> None:
    def full(*_args) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("talkies.daemon.save_setting", full)
    assert "The disk is full" in cloud.handle(NEVER)["error"]
    assert cloud.config.behavior.never_send is False


@pytest.mark.parametrize("fails", [False, True], ids=["transcribed", "kept for retry"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_private_reaches_a_meeting_as_it_is_being_saved(
    talkies,  # noqa: F811
    monkeypatch,
    when,
    fails,
) -> None:
    """Whatever reads its row once Private has answered finds it private."""

    talkies.handle({"command": "record_meeting"})
    named = {"started_at": talkies.active.started_at.isoformat()}
    store, save, put = talkies.store, talkies.store.save, talkies._put_in_history
    talkies.transcriber.fails = {1} if fails else set()
    seen: list[tuple[bool, bool]] = []

    def press() -> None:
        answer = talkies.handle({"command": "set_private", "private": True, **named})
        rows = store.recent(1)
        seen.append((answer["ok"], not rows or is_private(rows[0])))

    pressing = threading.Thread(target=press)

    def putting(*args, **row):  # all that is known about it has been gathered
        if when == "before":
            press()
        return put(*args, **row)

    def saving(**row):
        key = save(**row)
        if when == "before":
            assert is_private(store.get(key))  # from the start
        else:  # the row is there, and Talkies hasn't noted yet that it is
            pressing.start()
            assert eventually(lambda: talkies._privacy_lock.locked() or seen, 60)
        return key

    monkeypatch.setattr(talkies, "_put_in_history", putting)
    monkeypatch.setattr(store, "save", saving)
    talkies.transcriber.go.set()
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle and seen, 60)
    assert seen == [(True, True)]
    row = store.recent(1)[0]
    assert is_private(row) and row["status"] == ("failed" if fails else "saved")


def test_private_as_it_is_saved_stops_its_write_up(talkies, monkeypatch) -> None:  # noqa: F811
    """Its row is there and has just been handed to a cloud program, and the window still names
    the recording by its start."""

    assert talkies.handle({"command": "record_meeting"})["ok"]
    named = {"started_at": talkies.active.started_at.isoformat()}
    filed, seen = talkies._file_meeting, []

    def after_saving(transcript_id) -> None:
        filed(transcript_id)
        stopped: list[int] = []
        release = talkies._send_gate([transcript_id], lambda: None)(lambda: stopped.append(1))
        answer = talkies.handle({"command": "set_private", "private": True, **named})
        seen.append((answer["ok"], len(stopped)))  # by the time it is answered
        release()

    monkeypatch.setattr(talkies, "_file_meeting", after_saving)
    talkies.transcriber.go.set()
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle, 60)
    assert seen == [(True, 1)]
    assert json.loads(talkies.store.recent(1)[0]["metadata_json"])["private"] is True


def test_private_is_not_taken_off_a_meeting_until_it_is_saved(talkies) -> None:  # noqa: F811
    talkies.handle({"command": "record_meeting"})
    named = {"started_at": talkies.active.started_at.isoformat()}
    assert talkies.handle({"command": "set_private", "private": True, **named})["ok"]
    talkies.begin(STOP)
    assert eventually(lambda: talkies.transcriber.heard)
    off = {"command": "set_private", "private": False}
    assert talkies.handle({**off, **named}) == BUSY
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle, 60)
    row = talkies.store.recent(1)[0]
    assert json.loads(row["metadata_json"])["private"] is True
    assert talkies.handle({**off, "transcript_id": row["id"]})["ok"]


def test_the_switch_does_not_wait_for_a_recording_that_is_starting(cloud) -> None:
    """Nor for any lock another thread has."""

    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with cloud._operation_lock, cloud._capture_lock:
            held.set()
            done.wait(60)

    holding = threading.Thread(target=hold)
    holding.start()
    assert held.wait(60)
    answers: list[dict] = []
    asking = threading.Thread(target=lambda: answers.append(cloud.handle(NEVER)), daemon=True)
    asking.start()
    asking.join(30)
    done.set()
    holding.join(60)
    assert answers and answers[0]["ok"]
    assert cloud.handle(START)["ok"] and cloud.recorder.recording


@pytest.fixture
def stalled(talkies):  # noqa: F811
    """A meeting's notes on their way to Slack, on a network that has gone away."""

    going, go = threading.Event(), threading.Event()

    def opener(_method, _url, _headers, _body, _timeout, start):
        with start():
            going.set()
            go.wait(120)
        return 200, "OK", b"ok"

    place = destinations.Destination(
        id="x", name="Slack", kind="slack", url="https://hooks.slack.com/services/T0/B0/x"
    )
    notes = destinations.Item(
        id=1,
        kind="meeting",
        title="Plan",
        created_at="2026-12-23T10:00:00+05:30",
        duration_seconds=60.0,
        folder=None,
        notes="Ship it",
        my_notes="",
        transcript="",
    )
    out = destinations.build(place, notes, ["notes"])
    sending = threading.Thread(
        target=lambda: destinations.deliver(out, opener=opener, guard=lambda: talkies._privacy_lock)
    )
    sending.start()
    assert going.wait(60)
    yield sending
    go.set()
    sending.join(60)


def test_a_paste_does_not_wait_for_a_send_that_is_stalled(talkies, stalled) -> None:  # noqa: F811
    talkies.transcriber.go.set()
    dictate(talkies)
    assert eventually(lambda: talkies.pasted == ["old words 1"], 60)
    assert stalled.is_alive() and talkies._privacy_lock.locked()


def test_nor_does_the_talk_key_when_nothing_was_recorded(talkies, stalled, monkeypatch) -> None:  # noqa: F811
    assert talkies.handle({"command": "record_note"})["ok"]
    path, stop = talkies.active.path, talkies.recorder.stop

    def nothing():
        monkeypatch.setattr(talkies.recorder, "stop", stop)
        stop()
        path.write_bytes(b"")
        raise AudioError("The recording was empty")

    monkeypatch.setattr(talkies.recorder, "stop", nothing)
    answers: list[dict] = []

    def again() -> None:
        talkies.begin(STOP)
        answers.append(talkies.handle(START))

    pressing = threading.Thread(target=again, daemon=True)
    pressing.start()
    pressing.join(60)
    assert answers and answers[0]["ok"]
    assert stalled.is_alive() and talkies._privacy_lock.locked()


def test_a_value_that_is_no_value_is_refused_in_words(talkies) -> None:  # noqa: F811
    for key in ("notes_provider", "edit_provider", "shadow_provider", "never_send"):
        answer = talkies.handle(put(key, ["claude-cli"]))
        assert answer["ok"] is False and answer["error"], key
