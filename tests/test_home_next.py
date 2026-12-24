"""Home's next meeting and what wasn't written, as the service gives them (window_home.py)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from test_service import service

from talkies import calendars, meeting_recall, store
from talkies.ics import Attendee, Event
from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 23, 12, 0).astimezone()


COMING = {
    "you": "Sam Rivera",
    "attendees": [{"name": "Priya Raman"}, {"name": "Leo Brandt"}],
}


def brief_with(*actions: str, decided: tuple[str, ...] = ()) -> dict:
    def item(text: str) -> dict:
        return {"text": text, "meeting_id": 9, "title": "Planning"}

    return {"actions": [item(a) for a in actions], "decisions": [item(d) for d in decided]}


@pytest.mark.parametrize(
    ("given", "says"),
    [
        (brief_with("You: test it", "You: send Priya the runbook"), "You owe Priya the runbook"),
        (brief_with("You: write one page on sign-on"), "You said you’d write one page on sign-on"),
        (brief_with("You: the budget"), "Still open for you: the budget"),
        (brief_with("Priya: send the numbers"), "Priya was going to send the numbers"),
        (brief_with("Maya: send the numbers"), None),  # she won't be there
        (
            brief_with(decided=("Launch stays on January 20.",)),
            "Decided last time: Launch stays on January 20",
        ),
        (brief_with(), None),
    ],
)
def test_the_one_line_worth_reading_before_a_meeting(given, says) -> None:
    line = meeting_recall.worth_knowing(given, COMING)
    assert (line and line["text"]) == says
    if line:
        assert line["meeting_id"] == 9  # what it is from can be opened


def expecting(instance, monkeypatch) -> tuple[dict, list[str]]:
    """The service with a call five minutes from now in its calendar, and what it opens."""

    now = datetime.now().astimezone().replace(microsecond=0)
    call = Event(
        uid="u1",
        title="Design review",
        start=now + timedelta(minutes=5),
        end=now + timedelta(minutes=35),
        url="https://meet.google.com/abc-defg-hij",
        attendees=(Attendee(name="Priya Raman", email="priya@example.com"),),
    )
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    instance.config.behavior.calendar_names = True
    instance.calendar.next_meetings = lambda _now, _within: [call]
    instance.calendar.cached_events = lambda: [call]
    instance.check_calendar(announce=False)
    return instance.handle({"command": "home_recall"})["next"], opened


@pytest.mark.parametrize("join", [True, False])
def test_the_next_meeting_is_recorded_from_home_and_joined_only_when_asked(
    tmp_path, monkeypatch, join: bool
) -> None:
    instance = service(tmp_path, monkeypatch)
    coming, opened = expecting(instance, monkeypatch)
    assert coming["title"] == "Design review" and coming["people"] == ["Priya Raman"]
    assert coming["call"] is True
    asked = {"command": "home_next", "uid": coming["uid"], "start": coming["start"]}
    done = instance.handle({**asked, "join": join})
    try:
        assert done["ok"], done
        assert opened == (["https://meet.google.com/abc-defg-hij"] if join else [])
        assert instance.active.mode == "meeting"
        # Under way, it no longer leads: the recording does.
        assert instance.handle({"command": "home_recall"})["next"] is None
    finally:
        instance.handle({"command": "cancel"})


def test_a_meeting_taken_out_of_the_calendar_since_is_not_recorded(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    coming, opened = expecting(instance, monkeypatch)
    instance.calendar.cached_events = lambda: []
    done = instance.handle({"command": "home_next", "uid": coming["uid"], "start": coming["start"]})
    assert not done["ok"] and "no longer in your calendar" in done["error"]
    assert instance.active is None and opened == []


def save(
    kept: TranscriptStore, days_ago: float, folder, *, sound: bool = True, status: str = "failed"
) -> int:
    path = None
    if sound:
        path = folder / f"{days_ago}-{status}.wav"
        path.write_bytes(b"0" * 4000)
    return kept.save(
        text="" if status == "failed" else "hello there",
        mode="dictation",
        status=status,
        duration_seconds=4,
        app_name="Mail",
        audio_path=path,
        note_path=None,
        metadata={},
        created_at=NOW - timedelta(days=days_ago),
    )


def test_only_a_recent_failure_whose_sound_is_kept_asks_for_anything(tmp_path) -> None:
    kept = TranscriptStore(tmp_path / "t.db")
    assert kept.to_retry(NOW) is None
    save(kept, 0.2, tmp_path, status="pasted")
    save(kept, 0.3, tmp_path, sound=False)
    save(kept, 30, tmp_path)
    assert kept.to_retry(NOW) is None
    older, newest = save(kept, 3, tmp_path), save(kept, 1, tmp_path)
    found = kept.to_retry(NOW)
    assert found["count"] == 2 and found["id"] == newest != older
    assert found["app_name"] == "Mail" and found["mode"] == "dictation"


@pytest.mark.parametrize(
    ("days", "spans"),
    [(7, 7), (31, 31), (60, None), (400, None)],
)
def test_the_charts_bars_cover_every_day_of_the_range_once(days: int, spans: int | None) -> None:
    today = date(2026, 12, 24)
    start = today - timedelta(days=days - 1)
    entries = [
        {"day": start + timedelta(days=n), "words": 1, "mode": "note" if n == 0 else "dictation"}
        for n in range(days)
    ]
    bars = store._bars(entries, start, today)
    assert bars[0]["from"] == start.isoformat() and bars[-1]["to"] == today.isoformat()
    for one, following in zip(bars, bars[1:], strict=False):
        assert date.fromisoformat(following["from"]) == date.fromisoformat(one["to"]) + timedelta(
            days=1
        )
    assert sum(bar["words"] for bar in bars) == days
    assert bars[0]["notes"] == 1 and len(bars) <= 31
    if spans:
        assert len(bars) == spans


def test_the_brief_of_the_next_meeting_is_on_home_without_the_reminder(
    tmp_path, monkeypatch
) -> None:
    """Settings says that the calendar alone shows what was decided last time."""

    instance = service(tmp_path, monkeypatch)
    instance.store.save(
        text="hello",
        mode="meeting",
        status="saved",
        duration_seconds=60,
        audio_path=None,
        note_path=None,
        metadata={
            "calendar": {"title": "Design review"},
            "summary": "## Decisions\n- The launch stays on January 20.",
        },
        created_at=datetime.now().astimezone() - timedelta(days=7),
    )
    instance.config.behavior.meeting_brief = False
    coming, _opened = expecting(instance, monkeypatch)
    assert coming["line"]["text"] == "Decided last time: The launch stays on January 20"


def test_the_next_call_is_found_hours_before_with_its_brief(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    ask = {"command": "next_call"}
    assert instance.handle(ask) == {"ok": True, "state": "off"}  # and no calendar was read
    now = datetime.now().astimezone().replace(microsecond=0)
    call = Event(
        uid="u1",
        title="Design review",
        start=now + timedelta(hours=5),
        end=now + timedelta(hours=6),
        attendees=(Attendee(name="Priya Raman", email="priya@example.com"),),
    )
    instance.config.behavior.calendar_names = True
    instance.calendar.system = lambda _start, _end: [call]
    found = instance.handle(ask)
    assert found["event"]["title"] == "Design review" and found["brief"]["meetings"] == []
    assert (
        instance.handle({"command": "home_recall"})["next"] is None
    )  # hours away: not on Home yet
    instance.calendar.forget()
    instance.calendar.system = lambda _start, _end: []
    assert instance.handle(ask)["event"] is None

    def refused(_start, _end):
        raise calendars.CalendarError("Talkies needs access", "permission")

    instance.calendar.forget()
    instance.calendar.system = refused
    assert instance.handle(ask)["state"] == "permission"


def test_home_has_the_next_meeting_as_soon_as_it_was_asked_for(tmp_path, monkeypatch) -> None:
    """The calendar is looked at once a minute: turned on just before a call, Home hadn't it."""

    instance = service(tmp_path, monkeypatch)
    now = datetime.now().astimezone().replace(microsecond=0)
    soon = now + timedelta(minutes=4)
    call = Event(
        uid="u1",
        title="Stand-up",
        start=soon,
        end=soon + timedelta(minutes=15),
        attendees=(Attendee(name="Priya Raman", email="priya@example.com"),),
    )
    instance.config.behavior.calendar_names = instance.config.behavior.meeting_brief = True
    instance.calendar.system = lambda _start, _end: [call]
    assert instance.handle({"command": "home_recall"})["next"] is None
    instance.handle({"command": "next_call"})
    assert instance.handle({"command": "home_recall"})["next"]["title"] == "Stand-up"
    assert not instance._briefed  # it is still announced, by the look that does that


def ended(**metadata) -> dict:
    began = NOW - timedelta(minutes=metadata.pop("ago", 50))
    return {
        "id": metadata.pop("id", 7),
        "mode": "meeting",
        "status": metadata.pop("status", "saved"),
        "app_name": "Zoom",
        "created_at": began.isoformat(),
        "duration_seconds": 1800,
        "metadata_json": json.dumps(metadata),
    }


def test_a_meeting_that_just_ended_says_what_it_needs() -> None:
    voices = {"them-1": {"name": None}, "them-2": {"name": "Priya"}, "them-3": {"name": ""}}
    rows = [ended(voices=voices), ended(id=8, voices=voices, summary="## Summary\nIt went well.")]
    first, second = meeting_recall.ended(rows, now=NOW)
    assert (first["title"], first["unnamed"], first["written"]) == ("Zoom call", 2, False)
    assert datetime.fromisoformat(first["ended_at"]) == NOW - timedelta(minutes=20)
    assert second["written"] is True
    # While the voices are still being told apart there is nobody to name yet.
    busy = ended(voices=voices, voices_status="working")
    assert meeting_recall.ended([busy], now=NOW)[0]["unnamed"] == 0


@pytest.mark.parametrize(
    "row",
    [
        ended(ago=26 * 60),  # more than a day since it ended
        ended(ago=10),  # it hasn't ended: its start and length say it goes on
        ended(private=True),
        ended(status="failed"),  # said by its own line
        ended(status="cancelled"),
        ended(file="talk.m4a"),  # a file that was added
    ],
)
def test_what_is_no_call_that_just_ended_is_not_on_home(row) -> None:
    assert meeting_recall.ended([row], now=NOW) == []
