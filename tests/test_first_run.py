"""Setting Talkies up: the microphone's level, the talk key coming back, and how far one got."""

from __future__ import annotations

import json
import struct
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from test_service import service

from talkies import agent_todos, daemon, first_run, window_home
from talkies.audio import FfmpegMissing
from talkies.config import state_dir
from talkies.hotkeys import KEY_PRESS, KEY_RELEASE, HotkeyListener, KeyEvent
from talkies.mic_meter import RATE, MicMeter, peak_of


def tone(seconds: float, peak: int) -> bytes:
    return struct.pack("<h", peak) * int(RATE * seconds)


class FakeSource:
    """A microphone that gives ``pcm`` again and again, a twentieth of a second at a time."""

    def __init__(self, pcm: bytes | None = tone(0.05, 8000)) -> None:
        self.pcm = pcm
        self.closed = threading.Event()

    def read(self) -> bytes | None:
        time.sleep(0.005)
        return self.pcm

    def close(self) -> None:
        self.closed.set()


def until(condition, seconds: float = 3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := condition():
            return value
        time.sleep(0.01)
    raise AssertionError("it never happened")


# --- the level bar -----------------------------------------------------------------------------


def test_peak_of_a_chunk_is_a_share_of_full_scale() -> None:
    assert peak_of(tone(0.01, 16384)) == 0.5
    assert peak_of(tone(0.01, -32768)) == 1.0
    assert peak_of(b"") == 0.0
    assert peak_of(b"\x01") == 0.0  # half a sample


def test_the_meter_hears_a_voice_and_writes_nothing(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    source = FakeSource()
    meter = MicMeter(lambda _device: source)
    reading = until(lambda: r if (r := meter.read("auto"))["heard"] else None)
    assert reading["state"] == "listening" and reading["level"] > 0.5
    assert reading["silent"] is False
    meter.stop()
    assert source.closed.wait(2)
    assert not meter.running
    assert list(tmp_path.iterdir()) == []


def test_the_microphone_closes_when_nobody_asks() -> None:
    now = [100.0]
    opened: list[FakeSource] = []

    def open_source(_device: str) -> FakeSource:
        opened.append(FakeSource())
        return opened[-1]

    meter = MicMeter(open_source, clock=lambda: now[0])
    until(lambda: meter.read("auto")["state"] == "listening")
    now[0] += 1.0
    meter.read("auto")
    now[0] += 1.0  # asked a second ago: still open
    time.sleep(0.05)
    assert not opened[0].closed.is_set()
    now[0] += 5.0
    assert opened[0].closed.wait(2)
    until(lambda: meter.read("auto")["state"] == "listening")  # the step is opened again
    assert len(opened) == 2
    meter.stop()


def test_a_step_left_open_does_not_leave_the_microphone_on() -> None:
    now = [0.0]
    source = FakeSource()
    meter = MicMeter(lambda _device: source, clock=lambda: now[0])
    until(lambda: meter.read("auto")["state"] == "listening")
    for _ in range(200):  # the page goes on asking
        now[0] += 1.0
        meter.read("auto")
    assert source.closed.wait(2)
    assert until(lambda: meter.read("auto")["state"] == "resting")
    assert not meter.running


def test_another_microphone_is_opened_when_chosen() -> None:
    sources: dict[str, FakeSource] = {}
    meter = MicMeter(lambda device: sources.setdefault(device, FakeSource()))
    until(lambda: meter.read("desk")["state"] == "listening")
    until(lambda: meter.read("headset")["state"] == "listening")
    assert sources["desk"].closed.wait(2)
    meter.stop()


def test_a_muted_microphone_and_one_that_fails_are_told_apart() -> None:
    now = [0.0]
    muted = MicMeter(lambda _device: FakeSource(tone(0.05, 0)), clock=lambda: now[0])
    until(lambda: muted.read("auto")["state"] == "listening")
    now[0] += 1.0
    assert muted.read("auto")["silent"] is False  # too soon to say
    now[0] += 1.0
    muted.read("auto")
    now[0] += 1.0
    reading = muted.read("auto")
    assert reading["silent"] is True and reading["heard"] is False
    muted.stop()

    def broken(_device: str) -> FakeSource:
        raise RuntimeError("no such device")

    failed = MicMeter(broken)
    reading = until(lambda: r if (r := failed.read("auto"))["state"] == "failed" else None)
    assert reading["error"] == "no such device" and "says" not in reading  # a library's words

    def missing(_device: str) -> FakeSource:
        raise FfmpegMissing

    failed = MicMeter(missing)
    reading = until(lambda: r if (r := failed.read("auto"))["state"] == "failed" else None)
    assert reading["says"] == str(FfmpegMissing())  # Talkies' own: the page shows them


def test_a_recording_takes_the_microphone_from_the_meter(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    source = FakeSource()
    instance.first_run.meter = MicMeter(lambda _device: source)
    live = {"command": "setup_live", "meter": True}
    until(lambda: instance.handle(live)["meter"]["state"] == "listening")
    assert instance.handle({"command": "start", "mode": "note"})["ok"]
    assert source.closed.wait(2)
    assert instance.handle(live)["meter"]["state"] == "busy"
    assert not instance.first_run.meter.running
    instance.handle({"command": "cancel"})


def test_the_meter_runs_only_when_asked_for(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    opened: list[str] = []
    instance.first_run.meter = MicMeter(lambda device: opened.append(device) or FakeSource())
    assert "meter" not in instance.handle({"command": "setup_live", "key": True})
    assert "meter" not in instance.handle({"command": "setup_live", "meter": "yes"})
    assert opened == []


# --- the talk key ------------------------------------------------------------------------------


def pressed(instance) -> HotkeyListener:
    """A listener whose presses the service gets as from the daemon's. Not started: what the keys
    say is done when the test hands it over."""

    def callback(command: str) -> bool:
        mode = "note" if command == "record_note" else "dictation"
        return instance.begin({"command": command, "mode": mode, "source": "hotkey"})["ok"]

    instance.hotkeys = HotkeyListener(callback, hold_key="Control_R")
    return instance.hotkeys


def test_the_key_step_lights_the_keycap_and_records_nothing(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    listener = pressed(instance)
    machine = listener.machine
    assert instance.handle({"command": "setup_live", "key": True})["key_down"] is False
    machine.feed(KeyEvent(KEY_PRESS, "Control_R", 10.0))
    listener._emit(machine.tick(11.0))
    assert instance.active is None and machine.recording is False
    shown = instance.handle({"command": "setup_live", "key": True})
    assert shown["key_down"] is True and shown["key_presses"] == 1
    # Letting go does nothing more, and the next press begins afresh.
    assert machine.feed(KeyEvent(KEY_RELEASE, "Control_R", 12.0)) == []
    assert instance.handle({"command": "setup_live"})["key_down"] is False
    machine.feed(KeyEvent(KEY_PRESS, "Control_R", 20.0))
    listener._emit(machine.tick(21.0))  # the page asks no more: this one records
    assert instance.active is not None
    instance.handle({"command": "cancel"})


def test_a_press_made_while_the_one_before_is_still_a_try_is_not_lost(
    tmp_path, monkeypatch
) -> None:
    """The keys are heard while what they said waits its turn: so the answer to the press that
    was a try can come when the next one, a real one, is already down."""

    instance = service(tmp_path, monkeypatch)
    listener = pressed(instance)
    machine = listener.machine
    instance.handle({"command": "setup_live", "key": True})
    machine.feed(KeyEvent(KEY_PRESS, "Control_R", 10.0))
    tried = machine.tick(11.0)
    tried += machine.feed(KeyEvent(KEY_RELEASE, "Control_R", 12.0))
    machine.feed(KeyEvent(KEY_PRESS, "Control_R", 20.0))
    real = machine.tick(21.0)
    listener._emit(tried)
    assert instance.active is None
    instance.handle({"command": "setup_live"})  # the step was left meanwhile
    listener._emit(real)
    assert instance.active is not None
    released = machine.feed(KeyEvent(KEY_RELEASE, "Control_R", 25.0))
    assert [action.command for action in released] == ["stop"]
    instance.handle({"command": "cancel"})


def test_the_key_records_again_once_the_step_is_left(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    press = {"command": "start", "mode": "dictation", "source": "hotkey"}
    instance.handle({"command": "setup_live", "key": True})
    assert instance.handle(press).get("trying")
    # A click on a button of Talkies' own is not the key being tried.
    assert instance.handle({"command": "start", "mode": "note"})["ok"]
    instance.handle({"command": "cancel"})
    instance.handle({"command": "setup_live"})  # said by the page as it leaves
    assert instance.handle(press)["ok"] and instance.active is not None
    instance.handle({"command": "cancel"})
    instance.handle({"command": "setup_live", "key": True})
    instance.first_run._trying_until = time.monotonic() - 1  # it was closed without a word
    assert instance.handle(press)["ok"] and instance.active is not None
    instance.handle({"command": "cancel"})


def stand_in(**listener) -> SimpleNamespace:
    calls: list[int] = []
    return SimpleNamespace(
        config=SimpleNamespace(behavior=SimpleNamespace(hold_hotkey=True, paste=True)),
        active=None,
        hotkeys=SimpleNamespace(**{"running": False, **listener}),
        listen_again=lambda: calls.append(1),
        calls=calls,
    )


def test_the_talk_key_comes_back_when_it_is_allowed() -> None:
    allowed = [False, False]
    talkies = stand_in()
    recovery = first_run.TalkKeyRecovery(lambda: tuple(allowed), lambda: (False, False))
    for now in range(0, 40, 4):  # nothing allowed: nothing to try
        assert recovery.check(talkies, now) is False
    allowed[0] = True
    assert recovery.check(talkies, 38) is False  # looked a moment ago
    assert recovery.check(talkies, 44) is True
    assert recovery.check(talkies, 48) is False  # tried once with this, not again and again
    assert recovery.needs_restart is False  # the other permission may be what it wants
    allowed[1] = True
    assert recovery.check(talkies, 52) is True
    assert recovery.check(talkies, 56) is False
    assert recovery.needs_restart is True  # all allowed and still no key: only a new process
    talkies.hotkeys = SimpleNamespace(running=True)
    recovery.check(talkies, 60)
    assert recovery.needs_restart is False
    assert len(talkies.calls) == 2


def test_the_lesser_listener_is_replaced_once_accessibility_is_allowed() -> None:
    allowed = [False, True]
    talkies = stand_in(running=True, tap_listen_only=True)
    recovery = first_run.TalkKeyRecovery(lambda: tuple(allowed), lambda: (False, False))
    assert recovery.check(talkies, 0) is False
    allowed[0] = True
    assert recovery.check(talkies, 4) is True


def test_recovery_leaves_a_recording_and_a_choice_alone() -> None:
    talkies = stand_in()
    allowed = [False]
    recovery = first_run.TalkKeyRecovery(lambda: tuple(allowed), lambda: (False, False))
    recovery.check(talkies, 0)
    allowed[0] = True
    talkies.active = object()
    assert recovery.check(talkies, 4) is False
    talkies.active = None
    talkies.config.behavior.hold_hotkey = False  # turned off in Settings
    assert recovery.check(talkies, 8) is False
    xorg = first_run.TalkKeyRecovery(tuple, lambda: (False, False))
    assert xorg.check(stand_in(), 0) is False and xorg.needs_restart is False
    assert talkies.calls == []


def test_a_permission_macos_keeps_from_this_process_calls_for_a_new_one() -> None:
    late: list[bool] = []
    recovery = first_run.TalkKeyRecovery(lambda: (False, True), lambda: (bool(late), False))
    talkies = stand_in(running=True, tap_state="partly")
    recovery.check(talkies, 0)
    assert recovery.allowed_since is False and recovery.needs_restart is False
    late.append(True)
    talkies.config.behavior.hold_hotkey = False  # pasting needs it without a talk key as well
    recovery.check(talkies, 4)
    assert recovery.allowed_since is True and recovery.needs_restart is True
    recovery.check(talkies, 8)
    assert recovery.allowed_since is True and talkies.calls == []


def test_a_permission_never_given_is_looked_for_less_often_in_time() -> None:
    asked: list[int] = []
    recovery = first_run.TalkKeyRecovery(lambda: (False,), lambda: (bool(asked.append(1)), False))
    for look in range(first_run.OFTEN + 100):
        recovery.check(stand_in(tap_state="off"), look * first_run.RECOVERY_SECONDS)
    assert len(asked) == first_run.OFTEN + 10


@pytest.fixture
def late(tmp_path, monkeypatch):
    """24 December 2026: Accessibility was switched on, and the window went on asking for it. The
    service, and what goes round in its loop, ``seconds`` after the time before."""

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    monkeypatch.setattr(first_run, "IS_MACOS", True)
    monkeypatch.setattr(
        daemon, "_mac_permissions", lambda: {"accessibility": False, "input_monitoring": True}
    )
    monkeypatch.setattr(
        "talkies.macos.permission_state",
        lambda _listener: {
            **dict.fromkeys(("microphone", "input_monitoring"), "granted"),
            "accessibility": "missing",
        },
    )
    app = SimpleNamespace(running=True)
    monkeypatch.setattr(window_home, "_app_running", lambda: app.running)
    server = daemon.Daemon.__new__(daemon.Daemon)
    server.service, server.running = instance, True
    recovery = instance.first_run.recovery = first_run.TalkKeyRecovery(
        tuple, lambda: (False, False)
    )

    def round_(seconds: float) -> None:
        instance.first_run.recovery._checked -= seconds
        if instance.starting_again:
            instance.starting_again -= seconds
        server._listen_again()
        server._end_for_setup()

    return SimpleNamespace(service=instance, server=server, recovery=recovery, app=app, go=round_)


def test_talkies_starts_again_by_itself_and_says_so_first(late) -> None:
    late.go(4)
    health = late.service.handle({"command": "status"})
    assert "starting_again" not in health and health["permissions"]["accessibility"] is False
    late.recovery._since = lambda: (True, False)
    late.go(4)
    assert late.server.running  # the window looks every four seconds, and has yet to hear of it
    health = late.service.handle({"command": "status"})
    assert health["starting_again"] is True and health["permissions"]["accessibility"] is True
    rows = {row["key"]: row["state"] for row in late.service.first_run.status()["access"]}
    assert rows["accessibility"] == "allowed"
    late.go(6)
    assert late.server.running is False


def test_that_restart_waits_for_a_recording_and_then_comes_by_itself(late) -> None:
    late.recovery._since = lambda: (True, False)
    assert late.service.handle({"command": "start", "mode": "note"})["ok"]
    for _ in range(4):
        late.go(6)
    assert late.server.running and late.service.active  # not cut short
    late.service.handle({"command": "cancel"})
    late.go(1)
    assert late.server.running is False


def test_that_restart_is_not_promised_where_nothing_starts_talkies_again(late) -> None:
    late.recovery._since, late.app.running = (lambda: (True, False)), False
    late.go(6)
    late.go(6)
    assert late.server.running and not late.service.starting_again
    assert late.service.first_run.status()["talk_key"]["needs_restart"] is True
    health = late.service.handle({"command": "status"})  # the window has a button for it
    assert health["needs_restart"] is True and "starting_again" not in health


def test_it_does_not_go_on_starting_again_for_ever(late, monkeypatch) -> None:
    """Were macOS to tell the new process no all the same."""

    clock = SimpleNamespace(time=lambda: 1000.0, monotonic=time.monotonic)
    monkeypatch.setattr(window_home, "time", clock)

    def ended() -> bool:
        late.service.first_run.recovery = first_run.TalkKeyRecovery(tuple, lambda: (True, False))
        late.service.starting_again, late.service.restart_requested = 0.0, False
        late.service._held_until, late.server.running = 0.0, True
        late.go(4)
        late.go(6)
        return not late.server.running

    assert [ended() for _ in range(5)] == [True, True, True, False, False]
    assert late.service.handle({"command": "status"})["needs_restart"] is True
    clock.time = lambda: 1601.0
    assert ended()


def test_a_listener_that_mends_itself_is_left_to_it() -> None:
    allowed = [True, False]
    talkies = stand_in(tap_state="off")
    recovery = first_run.TalkKeyRecovery(lambda: tuple(allowed), lambda: (False, False))
    assert recovery.check(talkies, 0) is False and recovery.needs_restart is False
    allowed[1] = True
    recovery.check(talkies, 4)
    assert recovery.needs_restart is False  # it may be taking it up this moment
    recovery.check(talkies, 8)
    assert recovery.needs_restart is True
    talkies.hotkeys.tap_state = "working"
    recovery.check(talkies, 12)
    assert recovery.needs_restart is False and talkies.calls == []


def test_a_permission_for_some_apps_only_is_not_shown_as_allowed(tmp_path, monkeypatch) -> None:
    now = {
        "microphone": "unknown",
        "accessibility": "limited",
        "input_monitoring": "missing",
        "talk_key": "off",
        "detail": "Pick Override System Protections.",
    }
    monkeypatch.setattr("talkies.macos.permission_state", lambda _listener: now)
    monkeypatch.setattr(first_run, "IS_MACOS", True)
    instance = service(tmp_path, monkeypatch)
    assert instance.first_run._access_rows() == [
        {"key": "input_monitoring", "state": "needed"},
        {"key": "accessibility", "state": "limited", "detail": now["detail"]},
        {"key": "microphone", "state": "unasked"},
    ]
    now.update(accessibility="granted", input_monitoring="granted", microphone="denied")
    states = [row["state"] for row in instance.first_run._access_rows()]
    assert states == ["allowed", "allowed", "needed"]


# --- how far the user got ----------------------------------------------------------------------


def test_progress_is_kept_and_only_for_steps_there_are(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "IS_MACOS", False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    status = instance.handle({"command": "setup_status"})
    assert status["state"] == "" and status["steps"] == [] and status["access"] == []
    instance.handle({"command": "setup_mark", "state": "started"})
    instance.handle({"command": "setup_mark", "step": "try"})
    assert instance.handle({"command": "setup_mark", "step": "microphone"})["steps"] == [
        "microphone",
        "try",
    ]
    assert instance.handle({"command": "setup_mark", "step": "rm"})["ok"] is False
    assert instance.handle({"command": "setup_mark", "state": "over"})["ok"] is False
    again = first_run.Progress()  # after a restart
    assert again.read() == {"state": "started", "steps": ["microphone", "try"]}
    assert again.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("kept", ["", "[]", '{"state": 4, "steps": "all"}', "not json"])
def test_a_damaged_progress_file_starts_afresh(kept: str) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    progress = first_run.Progress()
    progress.path.write_text(kept)
    assert progress.read() == {"state": "", "steps": []}
    assert progress.mark(step="key")["steps"] == ["key"]
    assert json.loads(progress.path.read_text())["steps"] == ["key"]


def test_wayland_says_which_of_its_two_things_is_missing(tmp_path, monkeypatch) -> None:
    from talkies import evdev_keys, wayland

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "session_type", lambda env=None: wayland.WAYLAND)
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: [])
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: True)
    monkeypatch.setattr(wayland, "in_input_group", lambda: False)
    monkeypatch.setattr(
        wayland, "portal_status", lambda: {"ok": True, "session": True, "clipboard": True}
    )
    keyboards, paste = instance.handle({"command": "setup_status"})["access"]
    assert keyboards["state"] == "needed" and keyboards["log_in_again"] is True
    assert keyboards["command"] == wayland.INPUT_GROUP_COMMAND
    assert paste["state"] == "allowed"
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: ["/dev/input/e1"])
    monkeypatch.setattr(wayland, "portal_status", lambda: {"ok": False, "error": "refused"})
    keyboards, paste = instance.handle({"command": "setup_status"})["access"]
    assert keyboards["state"] == "allowed" and keyboards["log_in_again"] is False
    assert paste["state"] == "needed" and paste["error"] == "refused"


@pytest.mark.parametrize(
    ("session", "clipboard", "fallback", "expected"),
    [
        (True, False, False, "limited"),
        (True, False, True, "allowed"),
        (True, True, False, "allowed"),
        (False, False, True, "needed"),
    ],
)
def test_wayland_paste_requires_a_keyboard_grant_and_clipboard_route(
    tmp_path, monkeypatch, session, clipboard, fallback, expected
) -> None:
    from talkies import evdev_keys, wayland

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "is_wayland", lambda: True)
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda: ["/dev/input/e1"])
    monkeypatch.setattr(
        wayland,
        "portal_status",
        lambda: {"session": session, "clipboard": clipboard, "clipboard_fallback": fallback},
    )
    paste = instance.first_run._access_rows()[1]
    assert paste["state"] == expected
    if expected == "limited":
        assert "clipboard is not" in paste["detail"] and "Ask again" in paste["detail"]
    else:
        assert "detail" not in paste


def test_a_restart_waits_for_what_is_under_way(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "_app_running", lambda: True)
    restart = {"command": "restart_service"}
    assert instance.handle({"command": "start", "mode": "note"})["ok"]
    assert "recording" in instance.handle(restart)["error"]
    instance.handle({"command": "cancel"})
    instance._separating.add(7)
    assert "meeting" in instance.handle(restart)["error"]
    assert instance.restart_requested is False
    instance._separating.clear()
    instance._retrying.add(7)  # no lock is held while a recording is transcribed again
    assert "transcribing a recording again" in instance.handle(restart)["error"]
    instance._retrying.clear()
    for download in (instance.download, instance.meaning.download):
        monkeypatch.setattr(download, "state", "downloading")
        assert "still downloading" in instance.handle(restart)["error"]
        monkeypatch.setattr(download, "state", None)
    monkeypatch.setattr(instance.questions, "_current", object())
    assert "coding agent" in instance.handle(restart)["error"]
    monkeypatch.setattr(instance.questions, "_current", None)
    with monkeypatch.context() as adding:
        adding.setattr(type(instance.files), "busy", True)
        assert "transcribing a file" in instance.handle(restart)["error"]
    assert instance.handle(restart)["ok"] and instance.restart_requested


def test_a_restart_is_dropped_when_something_began_meanwhile(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "_app_running", lambda: True)
    assert window_home.ends_now(instance) is False  # nobody asked
    assert instance.handle({"command": "restart_service"})["ok"]
    assert instance.handle({"command": "start", "mode": "note"})["ok"]
    assert window_home.ends_now(instance) is False
    instance.handle({"command": "cancel"})
    assert window_home.ends_now(instance) is False  # not by itself, whenever that ends
    assert instance.handle({"command": "restart_service"})["ok"]
    assert window_home.ends_now(instance) is True
    # And from then on none begins, which would be cut off when Talkies ends.
    late = instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    assert late == {"ok": False, "error": "Talkies is restarting"} and instance.active is None


def test_a_restart_waits_for_a_recording_being_ended_or_finished(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "_app_running", lambda: True)
    restart = {"command": "restart_service"}
    # Two said one after the other, waiting to be transcribed: nobody has a lock.
    instance._finishing.extend([object(), object()])
    assert "transcribing" in instance.handle(restart)["error"]
    instance._finishing.pop()
    assert "transcribing" in instance.handle(restart)["error"]
    instance._finishing.clear()
    assert instance.handle(restart)["ok"]
    # One being ended at this moment, on the keys' thread: in neither place yet.
    held, let_go = threading.Event(), threading.Event()

    def ending() -> None:
        with instance._capture_lock:
            held.set()
            let_go.wait(10)

    thread = threading.Thread(target=ending)
    thread.start()
    assert held.wait(5)
    try:
        assert window_home.ends_now(instance) is False and instance.restart_requested is False
        assert "recording" in window_home.busy_with(instance)
    finally:
        let_go.set()
        thread.join(5)


def test_a_restart_is_refused_where_nothing_would_start_talkies_again(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "_app_running", lambda: False)
    refused = instance.handle({"command": "restart_service"})
    assert "talkies restart" in refused["error"] and instance.restart_requested is False


def test_a_press_answers_a_waiting_question_even_on_the_talk_key_step(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.first_run._trying_until = time.monotonic() + 60
    press = {"command": "start", "mode": "dictation", "source": "hotkey"}
    assert instance.first_run.trying_key(press) is True
    monkeypatch.setattr(instance.questions, "_current", object())
    assert instance.first_run.trying_key(press) is False


def test_every_command_of_the_page_has_a_function() -> None:
    asked = {*window_home.READS.values(), *(command for command, _ in window_home.WRITES.values())}
    # The panel's and the look-over card's go to the service itself; "proofs" takes a list, which
    # its route reads; "add_words" is for assistants (talkies mcp), not the page.
    panel = {"panel", "panel_view", "panel_find", "panel_paste", "panel_join", "look_paste"}
    panel |= {"dictate_to_agents"}  # Settings' choice, which the service takes as it does a mode
    others = {"proofs", "add_words", *agent_todos.COMMANDS}  # a terminal's and an assistant's
    assert asked - panel == set(window_home.COMMANDS) - panel - others


def test_the_page_reaches_them_with_its_key_and_only_the_fields_they_take(
    tmp_path, monkeypatch
) -> None:
    from test_dashboard import TOKEN, _read_json, _send_json

    from talkies.dashboard import start_dashboard

    instance = service(tmp_path, monkeypatch)
    asked: list[dict] = []
    handled = instance.handle
    monkeypatch.setattr(
        instance, "handle", lambda request: asked.append(request) or handled(request)
    )
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:
        assert _read_json(f"{window.url}api/home")["decisions"] == []
        live = _send_json(f"{window.url}api/setup/live", "POST", {"key": True, "mode": "note"})
        assert live["key_down"] is False
        assert asked[-1] == {"command": "setup_live", "key": True}
        with pytest.raises(HTTPError) as refused:
            _send_json(f"{window.url}api/retention", "POST", {"preset": "none of these"})
        assert refused.value.code == 400
        with pytest.raises(HTTPError) as refused:
            _send_json(f"{window.url}api/setup/restart", "POST", {}, {"X-Talkies-Token": "wrong"})
        assert refused.value.code in (401, 403) and instance.restart_requested is False
    finally:
        window.shutdown()


def test_a_late_grant_is_checked_again_while_restart_waits() -> None:
    allowed = [True]
    recovery = first_run.TalkKeyRecovery(lambda: (False, True), lambda: (allowed[0], False))
    talkies = stand_in(running=True, tap_state="partly")
    recovery.check(talkies, 0)
    assert recovery.allowed_since and recovery.needs_restart
    allowed[0] = False
    recovery.check(talkies, 4)
    assert not recovery.allowed_since and not recovery.needs_restart
    assert talkies.calls == []


def test_revoking_a_late_grant_cancels_automatic_restart_and_allowed_status(late) -> None:
    assert late.service.handle({"command": "start", "mode": "note"})["ok"]
    late.recovery._since = lambda: (True, False)
    late.go(4)
    assert late.service.starting_again
    late.recovery._since = lambda: (False, False)
    late.go(4)
    health = late.service.handle({"command": "status"})
    assert not late.recovery.allowed_since
    assert not late.service.starting_again
    assert health["permissions"]["accessibility"] is False
    rows = {row["key"]: row["state"] for row in late.service.first_run.status()["access"]}
    assert rows["accessibility"] == "needed"
    late.service.handle({"command": "cancel"})
    late.go(6)
    assert late.server.running


def test_a_running_deaf_listener_is_not_evidence_of_input_monitoring(late, monkeypatch) -> None:
    late.service.hotkeys = SimpleNamespace(running=True, tap_state="off")
    monkeypatch.setattr(
        daemon, "_mac_permissions", lambda: {"accessibility": False, "input_monitoring": False}
    )
    assert late.service._permissions()["input_monitoring"] is False
    late.service.hotkeys.tap_state = "partly"
    assert late.service._permissions()["input_monitoring"] is True


def test_late_input_monitoring_grant_restarts_without_claiming_accessibility(late, monkeypatch):
    monkeypatch.setattr(
        daemon, "_mac_permissions", lambda: {"accessibility": False, "input_monitoring": False}
    )
    monkeypatch.setattr(
        "talkies.macos.permission_state",
        lambda _listener: {
            "microphone": "granted",
            "accessibility": "missing",
            "input_monitoring": "missing",
        },
    )
    late.recovery._since = lambda: (False, True)
    late.go(4)
    assert late.recovery.needs_restart and late.service.starting_again
    health = late.service.handle({"command": "status"})
    assert health["permissions"] == {"accessibility": False, "input_monitoring": True}
    states = {row["key"]: row["state"] for row in late.service.first_run.status()["access"]}
    assert states["input_monitoring"] == "allowed" and states["accessibility"] == "needed"
    late.go(6)
    assert not late.server.running


def test_revoking_late_input_monitoring_cancels_pending_restart(late):
    assert late.service.handle({"command": "start", "mode": "note"})["ok"]
    late.recovery._since = lambda: (False, True)
    late.go(4)
    assert late.service.starting_again and late.recovery.listening_since
    late.recovery._since = lambda: (False, False)
    late.go(4)
    assert not late.service.starting_again and not late.recovery.listening_since
    assert not late.recovery.needs_restart
    late.service.handle({"command": "cancel"})
    late.go(6)
    assert late.server.running


def test_new_input_monitoring_does_not_restart_when_hold_key_is_off():
    talkies = stand_in()
    talkies.config.behavior.hold_hotkey = False
    recovery = first_run.TalkKeyRecovery(lambda: (False, False), lambda: (False, True))
    recovery.check(talkies, 0)
    assert not recovery.listening_since and not recovery.needs_restart
    assert talkies.calls == []


def test_accessibility_alone_is_enough_to_recover_a_failed_tap():
    talkies = stand_in(tap_state="off")
    recovery = first_run.TalkKeyRecovery(lambda: (True, False), lambda: (False, False))
    recovery.check(talkies, 0)
    assert not recovery.needs_restart
    recovery.check(talkies, 4)
    assert recovery.needs_restart


def test_no_keyboard_access_or_restart_when_key_and_paste_disabled(late):
    behavior = late.service.config.behavior
    behavior.hold_hotkey = behavior.paste = False
    late.recovery._since = lambda: (True, True)
    late.go(4)
    assert not late.recovery.needs_restart and not late.service.starting_again
    assert [r["key"] for r in late.service.first_run.status()["access"]] == ["microphone"]
    behavior.paste = True
    assert [r["key"] for r in late.service.first_run.status()["access"]] == [
        "accessibility",
        "microphone",
    ]
