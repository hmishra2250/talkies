"""The calendar in the service: meeting names, invitees as speaker names, briefs, Settings."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from test_service import service

from talkies import name_cues
from talkies.calendars import CalendarReader, FeedCache
from talkies.config import config_dir, load_config
from talkies.ics import Attendee, Event

ANA = Attendee("Ana Lopez", "ana@example.com")
BEN = Attendee("Ben Okafor", "ben@example.com")

ACTIONS = "**Decisions**\n- Ship on Friday\n\n**Action items**\n- [ ] Ana: draft the post\n"


def sync_event(start: datetime) -> Event:
    return Event(
        uid="sync@example.com",
        title="Launch sync",
        start=start,
        end=start + timedelta(minutes=30),
        url="https://meet.google.com/abc-defg-hij",
        attendees=(ANA, BEN),
    )


def with_calendar(instance, events: list[Event], calls: list[object] | None = None) -> None:
    def system(start: datetime, end: datetime) -> list[Event]:
        if calls is not None:
            calls.append((start, end))
        return events

    instance.calendar = CalendarReader(
        lambda: instance.config.behavior, cache=FeedCache(Path("/nonexistent")), system=system
    )


def wait_for(condition, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_a_meeting_is_named_after_its_calendar_event(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.live_transcription = False
    instance.config.behavior.calendar_names = True
    instance.config.behavior.meeting_brief = True
    earlier = instance.store.save(
        mode="meeting",
        text="last week",
        audio_path=None,
        note_path=None,
        metadata={
            "calendar": {"title": "Launch sync", "uid": "sync@example.com"},
            "summary": ACTIONS,
        },
        created_at=datetime.now().astimezone() - timedelta(days=7),
    )
    with_calendar(instance, [sync_event(datetime.now().astimezone() - timedelta(minutes=1))])
    instance.handle({"command": "record_meeting"})
    active = instance.active
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Launch sync"
    assert [person["name"] for person in active.calendar["attendees"]] == [
        "Ana Lopez",
        "Ben Okafor",
    ]
    assert active.brief["meetings"][0]["id"] == earlier
    assert [item["text"] for item in active.brief["actions"]] == ["Ana: draft the post"]
    wait_for(lambda: states and states[-1].get("message") == "Launch sync")
    live = instance.live_transcript()
    assert live["active"] is False  # live transcription is off in this test
    instance.active.live = None
    saved = instance.handle({"command": "stop"})
    metadata = json.loads(instance.store.get(saved["transcript_id"])["metadata_json"])
    assert metadata["calendar"]["title"] == "Launch sync"
    assert metadata["calendar"]["source"] in {"eventkit", "eds"}
    note = Path(saved["note_path"]).read_text()
    assert note.startswith("# Launch sync\n")
    assert "- Invited: Ana Lopez, Ben Okafor\n" in note


def test_the_calendar_is_not_read_while_it_is_off(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.live_transcription = False
    calls: list[object] = []
    with_calendar(instance, [sync_event(datetime.now().astimezone())], calls)
    instance.handle({"command": "record_meeting"})
    time.sleep(0.1)
    assert instance.active.calendar is None
    assert instance.check_calendar() is None
    assert calls == []
    assert "upcoming" not in instance.live_transcript()


def test_the_brief_is_announced_once_shortly_before(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, body="", **_: notes.append((title, body))
    )
    instance.config.behavior.calendar_names = True
    instance.config.behavior.meeting_brief = True
    instance.store.save(
        mode="meeting",
        text="last week",
        audio_path=None,
        note_path=None,
        metadata={
            "calendar": {"title": "Launch sync", "uid": "sync@example.com"},
            "summary": ACTIONS,
        },
        created_at=datetime.now().astimezone() - timedelta(days=7),
    )
    now = datetime.now().astimezone()
    with_calendar(instance, [sync_event(now + timedelta(minutes=20))])
    coming = instance.check_calendar(now)
    assert coming["event"]["title"] == "Launch sync" and coming["brief"]["actions"]
    assert notes == []  # 20 minutes ahead: on the Meetings page, not announced yet
    assert instance.live_transcript()["upcoming"]["event"]["title"] == "Launch sync"
    instance.calendar.forget()
    with_calendar(instance, [sync_event(now + timedelta(minutes=4))])
    instance.check_calendar(now)
    instance.check_calendar(now + timedelta(minutes=1))
    assert notes == [("Up next: Launch sync", "1 earlier meeting, 1 open action item")]
    assert states[-1]["message"] == "Launch sync" and states[-1]["kind"] == "info"
    # Without the brief switch: the next meeting, no brief, nothing announced.
    instance.config.behavior.meeting_brief = False
    assert "brief" not in instance.check_calendar(now)


def test_invitees_are_offered_as_speaker_names(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = instance.store.save(
        mode="meeting",
        text="Hi. Morning.",
        audio_path=None,
        note_path=None,
        metadata={
            "segments": [
                {"start": 0, "end": 2, "text": "Hi.", "speaker": "them", "voice": "them-1"},
                {"start": 2, "end": 4, "text": "Morning.", "speaker": "them", "voice": "them-2"},
            ],
            "voices": {
                "them-1": {"name": "Ana Lopez", "seconds": 40.0, "embedding": None},
                "them-2": {"name": None, "seconds": 20.0, "embedding": None},
            },
            "calendar": {
                "title": "Launch sync",
                "attendees": [{"name": "Ana Lopez"}, {"name": "Ben Okafor"}],
            },
        },
    )
    listed = instance.handle({"command": "voices", "transcript_id": meeting})
    assert listed["invited"] == ["Ben Okafor"]
    assert [voice.get("invited") for voice in listed["voices"]] == [None, "Ben Okafor"]


def test_names_said_in_the_meeting_are_offered_with_why(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)

    def line(start: float, voice: str, text: str) -> dict:
        return {"start": start, "end": start + 2, "text": text, "speaker": "them", "voice": voice}

    meeting = instance.store.save(
        mode="meeting",
        text="...",
        audio_path=None,
        note_path=None,
        metadata={
            "segments": [
                line(0, "them-1", "Rahul, can you take us through the numbers?"),
                line(3, "them-2", "Sure. We're up four percent."),
                line(6, "them-3", "Hi, this is Meera, joining late."),
            ],
            "voices": {
                key: {"name": None, "seconds": 60.0, "embedding": None}
                for key in ("them-1", "them-2", "them-3")
            },
            "calendar": {
                "title": "Numbers review",
                "attendees": [
                    {"name": "Meera Iyer"},
                    {"name": "Rahul Mehta"},
                    {"name": "Priya Nair"},
                ],
            },
        },
    )
    listed = instance.handle({"command": "voices", "transcript_id": meeting})
    hints = {voice["voice"]: voice.get("hint") for voice in listed["voices"]}
    assert hints == {
        "them-1": {"name": "Priya Nair", "why": name_cues.ELIMINATED},
        "them-2": {"name": "Rahul Mehta", "why": "was asked a question by name"},
        "them-3": {"name": "Meera Iyer", "why": "introduced themselves"},
    }
    # The one invited person left is "invited", as before.
    assert [voice.get("invited") for voice in listed["voices"]] == ["Priya Nair", None, None]
    # Naming a voice keeps the meeting's suggestions in step, for the window.
    instance.handle(
        {"command": "name_voice", "transcript_id": meeting, "voice": "them-3", "name": "Priya"}
    )
    kept = json.loads(instance.store.get(meeting)["metadata_json"])["voice_hints"]
    assert "them-3" not in kept
    assert kept["them-2"]["offer"]["name"] == "Rahul Mehta"
    # Priya was taken: with Meera and one voice left, that pair.
    assert kept["them-1"]["offer"] == {"name": "Meera Iyer", "why": name_cues.ELIMINATED}


def test_calendar_settings_are_checked_and_saved(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    refused = instance.handle(
        {"command": "set_option", "key": "calendar_ics", "value": "http://example.com/a.ics"}
    )
    assert refused["ok"] is False and "https" in refused["error"]
    secret = "https://calendar.example.com/ical/private-abc123/basic.ics"
    saved = instance.handle({"command": "set_option", "key": "calendar_ics", "value": secret})
    assert saved["ok"] and saved["value"] == "https://calendar.example.com/…"
    assert instance.handle({"command": "set_option", "key": "calendar_source", "value": "ics"})[
        "ok"
    ]
    assert (
        instance.handle({"command": "set_option", "key": "calendar_source", "value": "outlook"})[
            "ok"
        ]
        is False
    )
    assert instance.handle({"command": "set_option", "key": "meeting_brief", "value": True})["ok"]
    assert (
        instance.handle({"command": "set_option", "key": "calendar_names", "value": "yes"})["ok"]
        is False
    )
    behavior = load_config(config_dir() / "config.toml").behavior
    assert (behavior.calendar_ics, behavior.calendar_source, behavior.meeting_brief) == (
        secret,
        "ics",
        True,
    )
    assert behavior.calendar_names is False
    status = instance.handle({"command": "calendar_status"})
    assert (
        status["ok"]
        and status["state"] == "off"
        and status["address"] == "https://calendar.example.com/…"
    )
    assert "private-abc123" not in json.dumps(status)


def test_the_next_meeting_on_request(tmp_path: Path, monkeypatch) -> None:
    notes: list[str] = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: notes.append(title))
    refused = instance.handle({"command": "calendar_next"})
    assert refused["ok"] is False and "Settings" in refused["error"]
    instance.config.behavior.calendar_names = True
    instance.config.behavior.meeting_brief = True
    with_calendar(instance, [sync_event(datetime.now().astimezone() + timedelta(minutes=2))])
    answer = instance.handle({"command": "calendar_next"})
    assert answer["next"]["event"]["title"] == "Launch sync"
    assert answer["next"]["brief"]["headline"].startswith("No earlier meetings")
    assert notes == []  # asking never announces


def test_a_meeting_made_private_leaves_the_brief_at_once(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.notify", lambda *_a, **_k: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.calendar_names = True
    instance.config.behavior.meeting_brief = True
    earlier = instance.store.save(
        mode="meeting", text="last week", audio_path=None, note_path=None,
        metadata={"calendar": {"title": "Launch sync", "uid": "sync@example.com"},
                  "summary": ACTIONS},
        created_at=datetime.now().astimezone() - timedelta(days=7),
    )  # fmt: skip
    with_calendar(instance, [sync_event(datetime.now().astimezone() + timedelta(minutes=20))])
    instance.check_calendar(announce=False)
    before = instance.handle({"command": "live_transcript"})["upcoming"]["brief"]
    assert before["meetings"][0]["id"] == earlier and before["actions"]
    instance.handle({"command": "set_private", "private": True, "transcript_id": earlier})
    after = instance.handle({"command": "live_transcript"})["upcoming"]["brief"]
    assert after["meetings"] == [] and after["actions"] == [] and after["decisions"] == []
    assert after["headline"].startswith("No earlier meetings")
