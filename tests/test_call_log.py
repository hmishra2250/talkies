"""The log of what became of each call: plain words, and never a title (call_log.py)."""

from __future__ import annotations

import logging
import stat
from datetime import datetime, timedelta, timezone

import pytest

from talkies.call_log import KEPT, CallLog

FIREFOX = ("Firefox", "2 titles, none of a call; it plays sound")
START = datetime(2026, 12, 23, 19, 31, tzinfo=timezone(timedelta(hours=1)))


@pytest.fixture(autouse=True)
def _utc_plus_one(monkeypatch):
    import time

    monkeypatch.setenv("TZ", "Etc/GMT-1")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


class Now:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at

    def later(self, **delta) -> None:
        self.at += timedelta(**delta)


@pytest.fixture
def now() -> Now:
    return Now()


@pytest.fixture
def log(tmp_path, now) -> CallLog:
    return CallLog(tmp_path / "state" / "calls.json", now=now)


def said(log: CallLog) -> list[str]:
    return [entry["text"] for entry in log.recent()]


def test_an_offer_nobody_took_is_told_as_one(log, now) -> None:
    log.seen("Zoom")
    log.decided("Zoom", "offered")
    assert said(log) == ["Zoom call at 19:31: offered, not recorded yet"]
    now.later(minutes=17)
    log.ended("Zoom", "window", 2.4)
    assert said(log) == ["Zoom call at 19:31: offered, not recorded"]


def test_who_recorded_it_from_when_and_why_it_ended(log, now) -> None:
    log.decided("Zoom", "offered")
    now.later(minutes=4)
    log.taken("Zoom")
    log.decided("Zoom", "offered")  # a late reminder never undoes what was recorded
    now.later(minutes=20)
    log.ended("Zoom", "sound", 2.0)
    now.later(hours=1)
    log.decided("Google Meet", "recording")
    now.later(minutes=5)
    log.ended("Google Meet", "left", 0.0)
    assert said(log) == [
        "Google Meet call at 20:55: recorded by itself, until 21:00, when you left the call",
        "Zoom call at 19:31: you recorded it from 19:35, until 19:55, when its sound stopped",
    ]


def test_a_call_that_waited_and_one_that_was_too_short(log, now) -> None:
    log.decided("Slack", "waiting", "a dictation was running")
    assert said(log) == ["Slack call at 19:31: recorded once Talkies is free"]
    log.ended("Slack", "closed", 0)
    log.seen("Webex")
    now.later(seconds=4)
    log.dropped()
    assert said(log) == [
        "Webex used the microphone at 19:31 for a moment: not counted as a call",
        "Slack call at 19:31: not recorded: Talkies was busy",
    ]


def test_an_app_that_shows_no_call_is_told_once_it_has_gone_on(log, now) -> None:
    """What a call Talkies missed looks like."""

    log.strangers([FIREFOX])
    now.later(seconds=20)
    log.strangers([FIREFOX])
    assert said(log) == []
    now.later(seconds=60)
    log.strangers([FIREFOX])
    now.later(minutes=43)
    log.strangers([])
    assert said(log) == [
        "Firefox used the microphone at 19:31 for 44 minutes: Talkies saw no call in it"
    ]
    log.strangers([FIREFOX])  # a voice search
    now.later(seconds=5)
    log.strangers([])
    assert len(said(log)) == 1


def test_it_outlasts_a_restart_in_a_file_only_the_user_can_read(log, now, tmp_path) -> None:
    log.decided("Zoom", "offered")
    log.taken("Zoom")
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600
    again = CallLog(log.path, now=now)
    assert said(again)[0].startswith("Zoom call at 19:31: you recorded it")
    assert again.accepted == {"Zoom": 1}
    now.later(days=1)
    assert "19:31 yesterday" in said(again)[0]
    now.later(days=20)
    again.decided("Slack", "offered")
    assert len(again.entries) == 1  # kept for two weeks
    log.path.write_text("not json")
    assert CallLog(log.path, now=now).recent() == []


def test_it_stays_small(log, now) -> None:
    for _ in range(KEPT + 10):
        log.decided("Zoom", "offered")
        log.ended("Zoom", "closed", 0)
        now.later(minutes=1)
    assert len(log.entries) == KEPT


def test_always_is_asked_once_after_two_offers_taken(log) -> None:
    log.taken("Zoom")
    assert not log.ask_always("Zoom")
    log.ended("Zoom", "closed", 0)
    log.taken("Zoom")
    assert log.ask_always("Zoom") and not log.ask_always("Slack")
    log.asked_always("Zoom")
    assert not log.ask_always("Zoom")
    assert not CallLog(log.path).ask_always("Zoom")


def test_every_decision_is_one_line_in_the_log(log, now, caplog) -> None:
    caplog.set_level(logging.INFO, logger="talkies.call_log")
    log.seen("Zoom")
    log.seen("Zoom")
    log.decided("Zoom", "offered")
    log.decided("Zoom", "offered")
    log.taken("Zoom")
    log.ended("Zoom", "window", 2.4)
    assert [record.getMessage() for record in caplog.records] == [
        "Call seen: Zoom",
        "Call offered: Zoom",
        "Call recording: Zoom (you)",
        "Call ended: Zoom, 2.4 s after it was last seen, as its window closed",
    ]


def test_a_missed_call_leaves_what_it_looked_like(log, now, caplog) -> None:
    caplog.set_level(logging.INFO, logger="talkies.call_log")
    log.strangers([FIREFOX, ("OBS", "not an app known for calls")])
    now.later(seconds=90)
    log.strangers([FIREFOX])
    log.strangers([("Firefox", "no window title could be read; it plays nothing")])
    log.strangers([])
    assert [record.getMessage() for record in caplog.records] == [
        "Not a call: OBS uses the microphone (not an app known for calls)",
        "Not a call: Firefox uses the microphone (2 titles, none of a call; it plays sound)",
        "Not a call: OBS used the microphone for 90 s",
        "Not a call: Firefox uses the microphone (no window title could be read; it plays nothing)",
        "Not a call: Firefox used the microphone for 90 s",
    ]
    assert CallLog(log.path, now=now).entries[-1]["why"].startswith("no window title")
