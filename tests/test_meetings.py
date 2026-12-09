import json

from talkies import meetings
from talkies.meetings import (
    MeetingSignal,
    MeetingWatcher,
    MicUser,
    classify,
    current_meeting,
    still_capturing,
)

ZOOM = MeetingSignal("Zoom", "us.zoom.xos", 10)


def test_call_apps_count_and_browsers_need_a_call_title() -> None:
    assert classify(MicUser(10, "us.zoom.xos")) == ZOOM
    assert classify(MicUser(11, "com.google.Chrome", ("Inbox - Gmail",))) is None
    meet = classify(MicUser(11, "com.google.Chrome", ("Inbox", "Meet - abc-defg-hij")))
    assert meet == MeetingSignal("Google Meet", "com.google.Chrome", 11, "Meet - abc-defg-hij")
    assert classify(MicUser(12, "com.apple.Terminal")) is None  # dictation, a recorder, ...


def test_a_call_app_wins_over_a_browser_tab() -> None:
    users = [
        MicUser(11, "com.google.Chrome", ("Microsoft Teams | Chat",)),
        MicUser(10, "us.zoom.xos"),
    ]
    assert current_meeting(users) == ZOOM
    assert current_meeting([]) is None


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_watcher_debounces_start_and_end() -> None:
    clock = Clock()
    seen: list[MeetingSignal | None] = [ZOOM]
    watcher = MeetingWatcher(
        sense=lambda: seen[0], holds=lambda _call: False, clock=clock, start_after=6, end_after=15
    )
    assert watcher.poll() is None  # just appeared
    clock.now = 3
    assert watcher.poll() is None
    clock.now = 6
    started = watcher.poll()
    assert started and started.kind == "started" and started.signal == ZOOM
    clock.now = 9
    assert watcher.poll() is None  # reported once
    seen[0] = None  # muted, or switching devices
    clock.now = 10
    assert watcher.poll() is None
    seen[0] = ZOOM
    clock.now = 20
    assert watcher.poll() is None  # came back in time: still the same meeting
    seen[0] = None
    clock.now = 21
    assert watcher.poll() is None
    clock.now = 36
    ended = watcher.poll()
    assert ended and ended.kind == "ended" and watcher.current is None


def test_a_brief_microphone_use_is_not_a_meeting() -> None:
    clock = Clock()
    seen: list[MeetingSignal | None] = [ZOOM]
    watcher = MeetingWatcher(
        sense=lambda: seen[0], holds=lambda _call: False, clock=clock, start_after=6
    )
    watcher.poll()
    clock.now = 2
    seen[0] = None  # a sound check in Zoom's settings
    assert watcher.poll() is None
    seen[0] = ZOOM
    clock.now = 4
    assert watcher.poll() is None  # the clock starts again
    clock.now = 9
    assert watcher.poll() is None
    clock.now = 10
    assert watcher.poll() is not None


def test_switching_away_from_the_meet_tab_does_not_end_the_call() -> None:
    clock = Clock()
    chrome = "com.google.Chrome"
    users = [MicUser(11, chrome, ("Meet - abc-defg-hij",))]

    def sense() -> MeetingSignal | None:
        return current_meeting(users)

    watcher = MeetingWatcher(
        sense=sense, holds=lambda call: still_capturing(call, users), clock=clock, end_after=15
    )
    watcher.poll()
    clock.now = 6
    started = watcher.poll()
    assert started and started.signal.app == "Google Meet"
    users[:] = [MicUser(11, chrome, ("Inbox - Gmail",))]  # another tab; Meet keeps the mic
    clock.now = 10
    assert watcher.poll() is None
    clock.now = 60
    assert watcher.poll() is None and watcher.current == started.signal
    users[:] = []  # left the call: Chrome lets go of the microphone
    clock.now = 61
    assert watcher.poll() is None
    clock.now = 76
    ended = watcher.poll()
    assert ended and ended.kind == "ended"


def test_a_different_call_app_taking_over_is_a_new_meeting() -> None:
    clock = Clock()
    teams = MeetingSignal("Microsoft Teams", "com.microsoft.teams2", 20)
    seen: list[MeetingSignal | None] = [ZOOM]
    watcher = MeetingWatcher(
        sense=lambda: seen[0], holds=lambda _call: False, clock=clock, start_after=6, end_after=15
    )
    watcher.poll()
    clock.now = 6
    assert watcher.poll().kind == "started"
    seen[0] = teams  # Zoom hung up, Teams joined right away
    clock.now = 10
    assert watcher.poll() is None
    clock.now = 25
    ended = watcher.poll()
    assert ended and ended.kind == "ended" and ended.signal == ZOOM
    clock.now = 26
    started = watcher.poll()  # Teams has held the microphone for 16 s already
    assert started and started.kind == "started" and started.signal == teams


def test_still_capturing_matches_the_app_process() -> None:
    meet = MeetingSignal("Google Meet", "com.google.Chrome", 11, "Meet - abc")
    assert still_capturing(meet, [MicUser(11, "com.google.Chrome")])
    assert not still_capturing(meet, [MicUser(12, "com.google.Chrome")])
    assert not still_capturing(meet, [])


def test_linux_source_outputs(monkeypatch) -> None:
    monkeypatch.setattr(meetings, "_parent_pid", lambda pid: 4242 if pid == 99 else 1)
    monkeypatch.setattr(meetings.os, "getpid", lambda: 4242)
    listing = json.dumps(
        [
            {"properties": {"application.process.id": "77", "application.process.binary": "zoom"}},
            {
                "properties": {
                    "application.process.id": "99",  # Talkies' own ffmpeg
                    "application.process.binary": "ffmpeg",
                }
            },
            {
                "corked": True,
                "properties": {
                    "application.process.id": "5",
                    "application.process.binary": "slack",
                },
            },
            {
                "properties": {
                    "application.process.id": "8",
                    "application.process.binary": "firefox",
                    "media.name": "Meet - xyz",
                }
            },
        ]
    )
    users = meetings._linux_microphone_users(listing)
    assert users == [MicUser(77, "zoom"), MicUser(8, "firefox", ("Meet - xyz",))]
    assert current_meeting(users) == MeetingSignal("Zoom", "zoom", 77)
    assert meetings._linux_microphone_users("not json") == []


def test_a_title_that_merely_mentions_a_word_is_not_a_call() -> None:
    chrome = "com.google.Chrome"
    assert classify(MicUser(1, chrome, ("Around the World in 80 Days - YouTube",))) is None
    assert classify(MicUser(1, chrome, ("Discord | #general",))) is None
    assert classify(MicUser(1, chrome, ("Huddle notes - Google Docs",))) is None
    huddle = classify(MicUser(1, chrome, ("Huddle in #design - Acme - Slack",)))
    assert huddle is not None and huddle.app == "Slack"


def test_a_call_the_calendar_confirms_counts_sooner() -> None:
    clock = Clock()
    seen: list[MeetingSignal | None] = [ZOOM]
    asked: list[MeetingSignal] = []

    def confirm(signal: MeetingSignal) -> bool:
        asked.append(signal)
        return True

    watcher = MeetingWatcher(
        sense=lambda: seen[0], holds=lambda _call: False, clock=clock, confirm=confirm
    )
    assert watcher.poll() is None and watcher.sensing  # just appeared: not asked yet
    assert asked == []
    clock.now = 1
    assert watcher.poll() is None
    clock.now = 2
    started = watcher.poll()
    assert started and started.kind == "started" and asked == [ZOOM]


def test_a_call_the_calendar_doesnt_confirm_waits_as_before() -> None:
    clock = Clock()

    def broken(_signal: MeetingSignal) -> bool:
        raise RuntimeError("the calendar went away")

    for confirm in (lambda _signal: False, broken):
        clock.now = 0
        watcher = MeetingWatcher(
            sense=lambda: ZOOM, holds=lambda _call: False, clock=clock, confirm=confirm
        )
        watcher.poll()
        clock.now = 3
        assert watcher.poll() is None
        clock.now = 6
        assert watcher.poll() is not None
    assert not MeetingWatcher(sense=lambda: None).sensing
