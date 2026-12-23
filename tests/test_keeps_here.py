"""A change in Settings that only keeps more on this computer is made at once and holds for words
already spoken; one that lets more leave waits until they are done. No real model or network."""

from __future__ import annotations

import json
import threading

import pytest
from mac_keyboard import eventually
from test_llm import claude_result, fake_cli
from test_overlapping import START, STOP, dictate, talkies  # noqa: F401

from talkies import ledger, outbound
from talkies.llm import ClaudeCLI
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
    assert "No space left" in cloud.handle(NEVER)["error"]
    assert cloud.config.behavior.never_send is False


@pytest.mark.parametrize("when", ["before", "after"])
def test_private_reaches_a_meeting_as_it_is_being_saved(talkies, monkeypatch, when) -> None:  # noqa: F811
    talkies.handle({"command": "record_meeting"})
    named = {"started_at": talkies.active.started_at.isoformat()}
    private = {"command": "set_private", "private": True, **named}
    save, answers = talkies.store.save, []

    def saving(**row):
        if when == "before":
            answers.append(talkies.handle(private))
        key = save(**row)
        if when == "after":
            answers.append(talkies.handle(private))
        return key

    monkeypatch.setattr(talkies.store, "save", saving)
    talkies.transcriber.go.set()
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle, 60)
    assert [answer["ok"] for answer in answers] == [True]
    row = talkies.store.recent(1)[0]
    assert json.loads(row["metadata_json"])["private"] is True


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
