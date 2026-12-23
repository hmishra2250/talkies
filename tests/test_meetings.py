import ctypes
import json

import pytest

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


def test_outer_browser_bundle_identifies_nested_audio_helper(tmp_path) -> None:
    import plistlib

    browser = tmp_path / "Chrome.app"
    helper = browser / "Contents/Frameworks/Chrome Helper.app"
    for path, bundle in [(browser, "com.google.Chrome"), (helper, "com.google.Chrome.helper")]:
        info = path / "Contents/Info.plist"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle}))
    assert meetings._bundle_id(str(helper / "Contents/MacOS/Chrome Helper")) == "com.google.Chrome"
    assert meetings._bundle_id(str(tmp_path / "plain-binary")) == ""


def test_browser_audio_helper_uses_only_its_own_browser_parent(monkeypatch) -> None:

    class Audio:
        SYSTEM_OBJECT = 1

        def ids(self, *_):
            return [10]

        def get(self, _obj, key, _kind):
            return 1 if key == "piri" else 11

        def responsible_pid(self, pid):
            return pid

        def executable(self, pid):
            return str(pid)

    audio = Audio()
    audio.ctypes = ctypes
    monkeypatch.setattr(meetings, "_core_audio", audio)
    monkeypatch.setattr(meetings.os, "getpid", lambda: 999)
    monkeypatch.setattr(
        meetings,
        "_bundle_id",
        lambda p: "com.google.Chrome" if p in {"11", "5"} else "com.apple.Terminal",
    )
    monkeypatch.setattr(meetings, "_process_ancestors", lambda pid: [5, 3])
    monkeypatch.setattr(
        meetings, "_ax_window_titles", lambda pid: ("Meet - abc-defg-hij",) if pid in {5, 3} else ()
    )
    users = meetings._macos_microphone_users()
    assert users == [MicUser(5, "com.google.Chrome", ("Meet - abc-defg-hij",))]
    assert current_meeting(users).app == "Google Meet"
    monkeypatch.setattr(
        meetings, "_bundle_id", lambda _p: "com.google.Chrome" if _p == "11" else "unrelated"
    )
    users = meetings._macos_microphone_users()
    assert [(user.pid, user.titles) for user in users] == [(11, ())]  # not its parent's titles
    assert classify(users[0]) is None


@pytest.mark.parametrize(
    ("executable", "recording", "app"),
    [
        ("/usr/libexec/avconferenced", 1, "FaceTime"),
        ("/usr/libexec/avconferenced", 0, None),  # ringing, or idle between calls
        ("/Users/someone/bin/avconferenced", 1, None),  # any program can have the name
        ("/usr/libexec/corespeechd", 1, None),
    ],
)
def test_a_facetime_call_is_seen_in_the_system_process_that_runs_it(
    monkeypatch, executable, recording, app
) -> None:
    class Audio:
        SYSTEM_OBJECT = 1

        def ids(self, *_):
            return [10]

        def get(self, _obj, key, _kind):
            return {"piri": recording, "piro": 1, "ppid": 780}[key]

        def responsible_pid(self, pid):
            return pid

        def executable(self, _pid):
            return executable

    audio = Audio()
    audio.ctypes = ctypes
    monkeypatch.setattr(meetings, "_core_audio", audio)
    found = current_meeting(meetings._macos_microphone_users())
    assert (found.app if found else None) == app


def test_linux_reads_titles_only_for_the_capturing_browser(monkeypatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setattr(meetings.shutil, "which", lambda _name: "/usr/bin/xprop")
    asked = []

    def run(command, **kwargs):
        asked.append(command)
        assert 0 < kwargs["timeout"] <= 0.5
        if command[1] == "-root":
            text = "_NET_CLIENT_LIST_STACKING(WINDOW): window id # 0x1, 0x2"
        elif command[3] == "_NET_WM_PID":
            text = "_NET_WM_PID(CARDINAL) = " + ("11" if command[2] == "0x1" else "22")
        else:
            assert command[2] == "0x1"
            text = (
                '_NET_WM_NAME(UTF8_STRING) = "Meet - abc-defg-hij - Chrome"\n'
                'WM_NAME(STRING) = "Meet - abc-defg-hij - Chrome"'
            )
        return SimpleNamespace(returncode=0, stdout=text)

    monkeypatch.setattr(meetings.subprocess, "run", run)
    assert meetings._linux_window_titles({11}) == ("Meet - abc-defg-hij - Chrome",)
    assert len(asked) == 4
    assert meetings._linux_window_titles({0}) == ()
    monkeypatch.delenv("DISPLAY")
    assert meetings._linux_window_titles({11}) == ()


def test_linux_generic_browser_stream_can_use_its_window_title(monkeypatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(meetings.shutil, "which", lambda _name: "pactl")
    monkeypatch.setattr(meetings, "_parent_pid", lambda _pid: 1)
    monkeypatch.setattr(meetings, "_process_ancestors", lambda _pid: [])
    calls = []
    monkeypatch.setattr(
        meetings,
        "_linux_window_titles",
        lambda owners: calls.append(owners) or ("Meet — abc-defg-hij",),
    )
    output = [
        {
            "properties": {
                "application.process.id": "11",
                "application.process.binary": "chrome",
                "media.name": "WebRTC VoiceEngine",
            }
        }
    ]
    monkeypatch.setattr(
        meetings.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=json.dumps(output)),
    )
    assert current_meeting(meetings._linux_microphone_users()).app == "Google Meet"
    assert calls == [{11}]
    calls.clear()
    output[0]["corked"] = True
    assert meetings._linux_microphone_users() == [] and calls == []
    output.clear()
    assert meetings._linux_microphone_users() == [] and calls == []


def test_linux_window_lookup_failure_is_not_a_meeting(monkeypatch) -> None:
    import subprocess

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setattr(meetings.shutil, "which", lambda _name: "xprop")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("xprop", kwargs["timeout"])

    monkeypatch.setattr(meetings.subprocess, "run", timeout)
    assert meetings._linux_window_titles({11}) == ()
    assert classify(MicUser(11, "chrome", ("WebRTC VoiceEngine",))) is None


def test_idle_meet_titles_and_other_microphone_apps_do_not_trigger_calls() -> None:
    for browser in ["com.google.Chrome", "company.thebrowser.Browser", "chrome"]:
        for title in [
            "Google Meet",
            "Google Meet - Google Chrome",
            "Google Meet Help - Chrome",
            "Google Meet - Google Search",
            "How to use Google Meet - Docs",
            "Meet - Home",
            "Meet - abc-defg-hij - Ready to join?",
            "Meet - abc-defg-hij - Meeting has ended",
            "Meet - abc-defg-hijx",
        ]:
            assert classify(MicUser(11, browser, (title,))) is None
        for separator in ["-", "–", "—"]:
            assert (
                classify(MicUser(11, browser, (f"Meet {separator} abc-defg-hij",))).app
                == "Google Meet"
            )
    assert current_meeting([MicUser(22, "audacity")]) is None


def test_explicit_browser_lobby_or_ended_controls_override_mic_use() -> None:
    signal = MeetingSignal("Google Meet", "com.google.Chrome", 11, "Meet - abc-defg-hij")
    for state in ["prejoin", "ended"]:
        user = MicUser(11, signal.app_id, (signal.title,), state)
        assert classify(user) is None
        assert not still_capturing(signal, [user])
    assert classify(MicUser(11, signal.app_id, (signal.title,), "active")) == signal


def test_mac_meet_controls_only_scan_room_windows_and_no_text_fields(monkeypatch) -> None:
    import sys
    from types import SimpleNamespace

    reads = []
    nodes = {
        "app": {"AXWindows": ["inbox", "room"]},
        "inbox": {"AXTitle": "Inbox", "AXChildren": ["unrelated"]},
        "room": {
            "AXTitle": "Meet - abc-defg-hij",
            "AXRole": "AXWindow",
            "AXChildren": ["field", "web"],
        },
        "field": {"AXRole": "AXTextField", "AXChildren": ["private"]},
        "web": {"AXRole": "AXWebArea", "AXChildren": ["join"]},
        "join": {"AXRole": "AXButton", "AXDescription": "Ask to join"},
    }

    def read(node, name, _):
        assert name != "AXValue"
        assert node not in {"private", "unrelated"}
        reads.append((node, name))
        return 0, nodes[node].get(name)

    fake = SimpleNamespace(
        AXUIElementCreateApplication=lambda _pid: "app",
        AXUIElementCopyAttributeValue=read,
        AXUIElementSetMessagingTimeout=lambda node, seconds: None,
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", fake)
    assert meetings._ax_meet_state(11) == "prejoin"
    assert ("inbox", "AXChildren") not in reads
    assert ("field", "AXChildren") not in reads
    nodes["join"]["AXDescription"] = "Join with a companion device"
    assert meetings._ax_meet_state(11) == "prejoin"
    nodes["join"]["AXDescription"] = "Leave call"
    assert meetings._ax_meet_state(11) == "active"
    for title in ["Meet - Project sync", "Google Meet - Project sync"]:
        nodes["room"]["AXTitle"] = title
        assert meetings._ax_meet_state(11) == "active"
    nodes["join"]["AXDescription"] = "Return to home screen"
    assert meetings._ax_meet_state(11) == "ended"
    nodes["join"]["AXDescription"] = "Unknown translated control"
    assert meetings._ax_meet_state(11) is None
    nodes["web"]["AXChildren"] = ["web"]  # malformed accessibility cycle is bounded
    assert meetings._ax_meet_state(11) is None
    monkeypatch.setattr(fake, "AXUIElementCopyAttributeValue", lambda *args: (-1, None))
    assert meetings._ax_meet_state(11) is None


def test_named_meet_windows_require_positive_joined_controls() -> None:
    for title in ["Meet - Project sync", "Google Meet - Project sync"]:
        assert classify(MicUser(11, "com.google.Chrome", (title,))) is None
        assert classify(MicUser(11, "com.google.Chrome", (title,), "prejoin")) is None
        active = classify(MicUser(11, "com.google.Chrome", (title,), "active"))
        assert active and active.app == "Google Meet"
    assert classify(MicUser(11, "com.google.Chrome", ("Inbox - Gmail",), "active")) is None


def test_mac_output_only_meet_requires_joined_controls(monkeypatch) -> None:

    class Audio:
        SYSTEM_OBJECT = 1

        def ids(self, *_):
            return [10]

        def get(self, _obj, key, _kind):
            return {"piri": 0, "piro": 1, "ppid": 11}[key]

        def responsible_pid(self, pid):
            return pid

        def executable(self, _pid):
            return "browser"

    audio = Audio()
    audio.ctypes = ctypes
    monkeypatch.setattr(meetings, "_core_audio", audio)
    monkeypatch.setattr(meetings.os, "getpid", lambda: 999)
    monkeypatch.setattr(meetings, "_bundle_id", lambda _p: "com.google.Chrome")
    monkeypatch.setattr(meetings, "_ax_window_titles", lambda _pid: ("Meet - Project sync",))
    monkeypatch.setattr(meetings, "_ax_meet_state", lambda _pid: "active")
    users = meetings._macos_microphone_users()
    assert users == [MicUser(11, "com.google.Chrome", ("Meet - Project sync",), "active")]
    signal = current_meeting(users)
    assert signal and signal.app == "Google Meet"
    assert still_capturing(signal, users)
    for state in [None, "prejoin", "ended"]:
        monkeypatch.setattr(meetings, "_ax_meet_state", lambda _pid, state=state: state)
        assert meetings._macos_microphone_users() == []
    monkeypatch.setattr(meetings, "_ax_meet_state", lambda _pid: "active")
    monkeypatch.setattr(meetings, "_ax_window_titles", lambda _pid: ("Inbox - Gmail",))
    assert meetings._macos_microphone_users() == []
    monkeypatch.setattr(meetings, "_bundle_id", lambda _p: "us.zoom.xos")
    assert meetings._macos_microphone_users() == []  # Zoom ringtone is not a joined meeting
