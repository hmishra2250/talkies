"""A call missed from start to end: 44 minutes in a browser on Linux, and nothing noticed.

Each test plays a whole call to the watcher. The shapes of the streams are those real browsers
gave PulseAudio with an invented call page; which of these the missed call was isn't known.
"""

from __future__ import annotations

import json

import pytest

from talkies import meetings
from talkies.call_signs import CallSigns
from talkies.meetings import MeetingWatcher, MicUser

MINUTES = 44
ROOM = "Meet - Weekly sync"


def _noticed(monkeypatch, users_at) -> list[tuple[float, str]]:
    """What the watcher says about a call, and when, polled every 3 s from its start to its end."""

    now = [0.0]
    monkeypatch.setattr(meetings, "microphone_users", lambda: users_at(now[0]))
    watcher = MeetingWatcher(clock=lambda: now[0])
    events = []
    while now[0] < MINUTES * 60:
        if event := watcher.poll():
            events.append((now[0], event.kind))
        now[0] += 3
    return events


def test_a_call_in_a_named_room_is_noticed(monkeypatch) -> None:
    stream = {
        "properties": {
            "application.process.id": "8",
            "application.process.binary": "firefox",
            "media.name": ROOM,
        }
    }
    users = meetings._linux_microphone_users(json.dumps([stream]))
    assert _noticed(monkeypatch, lambda _now: users) == [(6.0, "started")]


@pytest.mark.parametrize("title", ["Meet - abc-defg-hij - Chromium", f"{ROOM} - Chromium"])
def test_a_call_whose_tab_goes_to_the_back_at_once_is_noticed(monkeypatch, title) -> None:
    def users(now: float) -> list[MicUser]:
        return [MicUser(8, "chromium", (title if now < 4 else "Inbox (3) - Mail - Chromium",))]

    assert _noticed(monkeypatch, users) == [(6.0, "started")]


@pytest.mark.parametrize(
    ("user", "why"),
    [
        (
            MicUser(8, "chromium", ("Secret plans",), plays=True),
            "1 title, none of a call; it plays",
        ),
        (MicUser(8, "chromium"), "no window title could be read; it plays nothing"),
        (MicUser(8, "com.google.Chrome", (ROOM,)), "a Meet title, but no sign"),
        (MicUser(8, "com.google.Chrome", (ROOM,), "prejoin"), "in a Meet lobby"),
        (MicUser(8, "chrome", ("How to Meet people",)), "a title that mentions Meet"),
        (MicUser(8, "obs"), "not an app known for calls"),
    ],
)
def test_the_log_says_why_it_was_no_call_and_never_a_title(user, why) -> None:
    said = meetings.why_not(user)
    assert said.startswith(why)
    assert not any(title in said for title in user.titles)


def test_not_being_able_to_look_is_said_once(caplog) -> None:
    """It was only a debug line: a call during it left no trace at all."""

    caplog.set_level("INFO", logger="talkies.call_signs")
    works = [False, False, True, True]

    def users() -> list[MicUser]:
        if not works.pop(0):
            raise TimeoutError("pactl took too long")
        return []

    signs = CallSigns(users=users)
    for _ in range(4):
        assert signs.sense() is None
    assert [record.getMessage() for record in caplog.records] == [
        "Can't tell what uses the microphone: TimeoutError",
        "Can tell what uses the microphone again",
    ]
