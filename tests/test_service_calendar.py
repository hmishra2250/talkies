"""The calendar in the service: meeting names, invitees as speaker names, briefs, Settings."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_service import service

from talkies import name_cues
from talkies.calendars import CalendarError, CalendarReader, FeedCache
from talkies.config import config_dir, load_config
from talkies.ics import Attendee, Event
from talkies.meeting_time import dated_title
from talkies.meetings import MeetingSignal, MeetingWatcher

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
    assert note.startswith(f"# {dated_title('Launch sync', active.started_at)}\n")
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
    # The pill drops its detail first when out of room: its label says what it is by itself.
    assert states[-1]["message"] == "Up next: Launch sync" and states[-1]["kind"] == "info"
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
    assert behavior.meeting_reminder is True  # on by default, doing nothing while it is off
    reminder = {"command": "set_option", "key": "meeting_reminder"}
    assert instance.handle({**reminder, "value": "no"})["ok"] is False
    assert instance.handle({**reminder, "value": False})["ok"]
    assert load_config(config_dir() / "config.toml").behavior.meeting_reminder is False
    status = instance.handle({"command": "calendar_status"})
    assert status["reminder"] is False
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


# ---- calls the calendar confirms -----------------------------------------------------------------


class Call:
    """The call on the microphone, as the meeting watcher senses it."""

    def __init__(self, signal: MeetingSignal | None) -> None:
        self.signal = signal

    def __call__(self) -> MeetingSignal | None:
        return self.signal


MEET = MeetingSignal("Google Meet", "com.google.Chrome", 11, "Meet - abc-defg-hij")
WHATSAPP = MeetingSignal("WhatsApp", "net.whatsapp.WhatsApp", 12)


def detecting(tmp_path: Path, monkeypatch, mode: str, events: list[Event], *, calendar=True):
    """A service watching for calls in ``mode``, its calendar holding ``events``, read once (as
    check_calendar does every minute). The watcher keeps the service's own calendar check."""

    states: list[dict[str, object]] = []
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, body="", **_: notes.append((title, body))
    )
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance.config.behavior.meeting_detection = mode
    instance.config.behavior.live_transcription = False
    instance.config.behavior.calendar_names = calendar
    with_calendar(instance, events)
    instance.check_calendar()
    call, clock = Call(None), [0.0]
    instance.meeting_watcher = MeetingWatcher(
        sense=call,
        holds=lambda _call: False,
        clock=lambda: clock[0],
        end_after=0,
        confirm=instance.meeting_watcher.confirm,
    )
    return instance, call, clock, states, notes


def test_a_call_in_the_calendar_is_offered_by_its_name_and_sooner(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, states, notes = detecting(
        tmp_path, monkeypatch, "notify", [sync_event(now - timedelta(minutes=1))]
    )
    call.signal = MEET
    assert instance.check_meetings() is None  # just appeared
    clock[0] = 3.0  # the next poll: the calendar confirms it, so 6 s aren't needed
    event = instance.check_meetings()
    assert event is not None and event.kind == "started"
    assert instance.active is None  # offered only
    assert states[-1]["message"] == "Launch sync"
    assert states[-1]["action"] == "record_meeting" and states[-1]["detail"] == "Google Meet call"
    assert notes[-1][0] == "Record “Launch sync”?"
    instance.handle({"command": "record_meeting"})  # the pill's Record
    active = instance.active
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Launch sync" and active.calendar["matched_by"] == "link"


def test_a_call_the_calendar_doesnt_know_is_offered_as_before(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, states, _notes = detecting(
        tmp_path, monkeypatch, "notify", [sync_event(now - timedelta(minutes=1))]
    )
    call.signal = MeetingSignal("Zoom", "us.zoom.xos", 10)  # the event's link is a Meet one
    instance.check_meetings()
    clock[0] = 3.0
    assert instance.check_meetings() is None  # no calendar meeting on Zoom: 6 s, as before
    clock[0] = 6.0
    assert instance.check_meetings() is not None
    assert states[-1]["message"] == "Zoom call" and states[-1]["detail"] == "Record this meeting?"


def test_calendar_mode_records_calendar_meetings_and_offers_other_calls(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, states, _notes = detecting(
        tmp_path, monkeypatch, "calendar", [sync_event(now - timedelta(minutes=1))]
    )
    call.signal = MEET
    instance.check_meetings()
    clock[0] = 3.0
    instance.check_meetings()
    active = instance.active
    assert active is not None and active.mode == "meeting"  # recorded, as "auto" would
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Launch sync"
    call.signal = None  # the call ends: the recording stops with it, and is saved
    clock[0] = 30.0
    instance.check_meetings()
    instance.check_meetings()
    assert instance.active is None
    wait_for(lambda: instance.store.search(mode="meeting"))  # saved in its turn, a moment later
    saved = instance.store.search(mode="meeting")
    assert json.loads(saved[0]["metadata_json"])["calendar"]["title"] == "Launch sync"
    # A personal call: not in the calendar, so only offered.
    call.signal = WHATSAPP
    instance.check_meetings()
    clock[0] = 40.0
    assert instance.check_meetings() is not None
    assert instance.active is None
    assert states[-1]["message"] == "WhatsApp call" and states[-1]["action"] == "record_meeting"


def test_a_personal_call_during_an_in_person_meeting_is_only_offered(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    review = Event(
        uid="review@example.com",
        title="Design review",
        start=now - timedelta(minutes=5),
        end=now + timedelta(minutes=25),
        location="Room 4",
        attendees=(ANA, BEN),
    )
    instance, call, clock, states, _notes = detecting(tmp_path, monkeypatch, "calendar", [review])
    call.signal = WHATSAPP
    instance.check_meetings()
    clock[0] = 6.0
    instance.check_meetings()
    assert instance.active is None  # the calendar matches it by time alone: not confirmed
    assert states[-1]["message"] == "WhatsApp call"


def test_calendar_mode_offers_every_call_without_the_calendar(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, states, _notes = detecting(
        tmp_path, monkeypatch, "calendar", [sync_event(now - timedelta(minutes=1))], calendar=False
    )
    call.signal = MEET
    instance.check_meetings()
    clock[0] = 6.0
    instance.check_meetings()
    assert instance.active is None  # exactly as "notify"
    assert states[-1]["message"] == "Google Meet call"


def test_calendar_mode_offers_every_call_when_the_calendar_cant_be_read(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, states, _notes = detecting(
        tmp_path, monkeypatch, "calendar", [sync_event(now - timedelta(minutes=1))]
    )

    def refused(start: datetime, end: datetime) -> list[Event]:
        raise CalendarError("Talkies needs access to your calendars", "permission")

    instance.calendar.system = refused
    instance.calendar.forget()
    instance.check_calendar()
    call.signal = MEET
    instance.check_meetings()
    clock[0] = 6.0
    instance.check_meetings()
    assert instance.active is None
    assert states[-1]["message"] == "Google Meet call"


def test_choosing_calendar_mode_keeps_a_calendar_meeting_waiting_to_be_recorded(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, _states, _notes = detecting(
        tmp_path, monkeypatch, "auto", [sync_event(now - timedelta(minutes=1))]
    )
    instance.handle({"command": "start", "mode": "dictation"})
    call.signal = MEET
    instance.check_meetings()
    clock[0] = 3.0
    instance.check_meetings()  # the call starts mid-dictation: waiting to be recorded
    assert instance._auto_start_pending
    answer = instance.handle(
        {"command": "set_option", "key": "meeting_detection", "value": "calendar"}
    )
    assert answer["ok"] and instance._auto_start_pending  # a calendar meeting: still recorded
    instance.handle({"command": "stop"})
    instance.check_meetings()
    assert instance.active is not None and instance.active.mode == "meeting"


# ---- the calendar's offers: Join and record, and meetings in person --------------------------


def in_person(start: datetime, **extra: object) -> Event:
    fields: dict[str, object] = {
        "uid": "review@example.com",
        "location": "Room 4",
        "attendees": (ANA, BEN),
    }
    fields.update(extra)
    return Event(
        title="Design review",
        start=start,
        end=start + timedelta(minutes=30),
        **fields,  # type: ignore[arg-type]
    )


def offering(tmp_path: Path, monkeypatch, events: list[Event], mode: str = "notify"):
    """A service whose calendar holds ``events``; links it opens are kept, never opened."""

    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    instance, call, _clock, states, notes = detecting(tmp_path, monkeypatch, mode, events)
    return instance, call, states, notes, opened


def test_join_and_record_is_offered_once_a_minute_before(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now().astimezone()
    instance, _call, states, notes, opened = offering(
        tmp_path, monkeypatch, [sync_event(now + timedelta(seconds=50))]
    )
    assert instance.check_calendar_offers(now - timedelta(minutes=2)) is None  # too early
    assert instance.check_calendar_offers(now) == "join"
    assert states[-1] == {
        "kind": "info",
        "message": "In 1 min: Launch sync",
        "detail": "Join and record",
        "action": "join_meeting",
        "auto_hide_ms": 20000,
    }
    assert notes[-1] == ("Launch sync starts in a minute", "Join and record it from the pill.")
    assert instance.check_calendar_offers(now + timedelta(seconds=5)) is None  # once
    assert opened == [] and instance.active is None  # nothing until the click
    answer = instance.handle({"command": "join_meeting"})  # the pill's Join
    assert answer["ok"] and answer["joined"]
    assert opened == ["https://meet.google.com/abc-defg-hij"]
    active = instance.active
    assert active is not None and active.mode == "meeting"
    assert instance._detected_recording is False  # the user's click: stops as theirs do
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Launch sync" and active.calendar["matched_by"] == "offer"


def test_a_meeting_recorded_from_the_menu_isnt_named_after_the_one_to_join(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    # Under way for another five minutes, overlapping the next one.
    under_way = in_person(now - timedelta(minutes=25), uid="earlier@example.com")
    instance, _call, _states, _notes, opened = offering(
        tmp_path, monkeypatch, [under_way, sync_event(now + timedelta(seconds=50))]
    )
    assert instance.check_calendar_offers(now) == "join"
    instance.handle({"command": "record_meeting"})  # the menu: the meeting under way
    active = instance.active
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Design review" and opened == []
    assert instance.handle({"command": "join_meeting"})["ok"] is False  # it was set aside


def test_join_needs_an_offer(tmp_path: Path, monkeypatch) -> None:
    instance, _call, _states, _notes, opened = offering(tmp_path, monkeypatch, [])
    assert instance.handle({"command": "join_meeting"}) == {
        "ok": False,
        "error": "No meeting to join now",
    }
    assert opened == [] and instance.active is None


def test_declined_all_day_and_cancelled_meetings_are_not_offered(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    soon = now + timedelta(seconds=30)
    events = [
        replace(sync_event(soon), uid="a", declined=True),
        replace(sync_event(soon), uid="b", all_day=True),
        replace(sync_event(soon), uid="c", status="cancelled"),
        in_person(now, uid="d", declined=True),
        in_person(now, uid="e", attendees=()),  # nobody else: a focus block
    ]
    instance, _call, _states, _notes, _opened = offering(tmp_path, monkeypatch, events)
    assert instance.check_calendar_offers(now) is None


def test_nothing_is_offered_over_a_recording_or_a_call(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now().astimezone()
    instance, call, _states, _notes, _opened = offering(
        tmp_path, monkeypatch, [sync_event(now + timedelta(seconds=50))]
    )
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.check_calendar_offers(now) is None  # never over a dictation...
    instance.handle({"command": "stop"})
    call.signal = MEET
    instance.check_meetings()  # a call on the microphone: its own offer says what to record
    assert instance.check_calendar_offers(now) is None
    call.signal = None
    instance.check_meetings()
    assert instance.check_calendar_offers(now) == "join"  # ...but once it is over
    instance.handle({"command": "join_meeting"})
    later = replace(sync_event(now + timedelta(seconds=50)), uid="next@example.com")
    with_calendar(instance, [later])
    instance.check_calendar()
    assert instance.check_calendar_offers(now) is None  # a meeting records already


@pytest.mark.parametrize("mode", ["notify", "calendar", "auto"])
def test_a_meeting_in_person_is_offered_as_it_starts_never_recorded_by_itself(
    tmp_path: Path, monkeypatch, mode: str
) -> None:
    now = datetime.now().astimezone()
    instance, _call, states, notes, _opened = offering(
        tmp_path, monkeypatch, [in_person(now + timedelta(seconds=30))], mode
    )
    assert instance.check_calendar_offers(now) is None  # not before it starts
    assert instance.check_calendar_offers(now + timedelta(seconds=40)) == "record"
    assert states[-1]["message"] == "Design review"
    assert states[-1]["action"] == "record_meeting"
    assert notes[-1] == (
        "Your meeting with Ana Lopez and Ben Okafor is starting",
        "Design review. Record it from the pill or the menu bar.",
    )
    assert instance.check_calendar_offers(now + timedelta(seconds=50)) is None  # once
    instance.check_meetings()
    assert instance.active is None  # whatever the mode: only with a click
    instance.handle({"command": "record_meeting"})  # the pill's Record
    active = instance.active
    wait_for(lambda: active.calendar is not None)
    assert active.calendar["title"] == "Design review"


def test_a_meeting_in_person_is_offered_only_in_its_first_minutes(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, _call, _states, _notes, _opened = offering(
        tmp_path, monkeypatch, [in_person(now - timedelta(minutes=3))]
    )
    assert instance.check_calendar_offers(now) is None


def test_no_offers_without_the_calendar_or_the_reminder(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now().astimezone()
    instance, _call, states, _notes, _opened = offering(
        tmp_path, monkeypatch, [sync_event(now + timedelta(seconds=50)), in_person(now)]
    )
    instance.config.behavior.meeting_reminder = False
    assert instance.check_calendar_offers(now) is None
    instance.config.behavior.meeting_reminder = True
    instance.config.behavior.calendar_names = False
    assert instance.check_calendar_offers(now) is None
    assert states == []


def test_turning_the_calendar_off_drops_a_meeting_waiting_to_be_recorded(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, clock, _states, _notes = detecting(
        tmp_path, monkeypatch, "calendar", [sync_event(now - timedelta(minutes=1))]
    )
    instance.handle({"command": "start", "mode": "dictation"})
    call.signal = MEET
    instance.check_meetings()
    clock[0] = 3.0
    instance.check_meetings()  # a calendar meeting starts mid-dictation: waiting to be recorded
    assert instance._auto_start_pending
    answer = instance.handle({"command": "set_option", "key": "calendar_names", "value": False})
    assert answer["ok"]
    instance.handle({"command": "stop"})
    instance.check_meetings()
    assert instance.active is None  # the calendar is off: no longer recorded by itself
    assert not instance._auto_start_pending


def test_a_second_meeting_waits_until_the_first_ones_offer_has_gone(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    start = now + timedelta(seconds=50)
    vendor = Event(
        uid="vendor@example.com",
        title="Vendor call",
        start=start,
        end=start + timedelta(minutes=30),
        location="https://us02web.zoom.us/j/123?pwd=A%2BB",
        attendees=(ANA,),
    )
    instance, _call, states, _notes, opened = offering(
        tmp_path, monkeypatch, [sync_event(start), vendor]
    )
    assert instance.check_calendar_offers(now) == "join"
    assert states[-1]["message"] == "In 1 min: Launch sync"
    # Its pill is still up: the next poll doesn't put the other meeting's Join in its place,
    # so the Join on screen still joins the meeting it names.
    assert instance.check_calendar_offers(now + timedelta(seconds=3)) is None
    assert instance._offer is not None and instance._offer.event.title == "Launch sync"
    # Once that pill has gone, the other meeting is offered, and its Join joins it.
    instance._offer = replace(instance._offer, at=instance._offer.at - 21)
    assert instance.check_calendar_offers(now + timedelta(seconds=24)) == "join"
    assert states[-1]["message"] == "In 1 min: Vendor call"
    assert instance.handle({"command": "join_meeting"})["ok"]
    assert opened == ["https://us02web.zoom.us/j/123?pwd=A%2BB"]


def test_an_offer_never_covers_a_recording_started_at_that_moment(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, _call, states, notes, _opened = offering(
        tmp_path, monkeypatch, [sync_event(now + timedelta(seconds=50))]
    )

    pressed: list[bool] = []

    def publishing(state: dict[str, object]) -> None:
        states.append(state)
        if state.get("action") == "join_meeting" and not pressed:
            pressed.append(True)
            instance.handle({"command": "start", "mode": "dictation"})  # the talk key, just then

    monkeypatch.setattr("talkies.daemon.publish", publishing)
    assert instance.check_calendar_offers(now) is None
    assert states[-1]["kind"] == "live"  # the dictation's pill is back
    assert not [title for title, _body in notes if "starts in a minute" in title]
    instance.handle({"command": "stop"})
    # Not used up: offered once the dictation is done.
    assert instance.check_calendar_offers(now + timedelta(seconds=5)) == "join"


def test_no_offer_comes_during_a_call_even_with_call_detection_off(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime.now().astimezone()
    instance, call, _states, _notes, _opened = offering(
        tmp_path, monkeypatch, [sync_event(now + timedelta(seconds=50))], "off"
    )
    call.signal = WHATSAPP  # on another call already
    assert instance.check_calendar_offers(now) is None
    call.signal = None
    assert instance.check_calendar_offers(now + timedelta(seconds=5)) == "join"
