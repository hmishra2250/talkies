"""What macOS says of the keyboard and of Talkies' permissions, asked of a made-up Mac."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest
from mac_keyboard import FakeMac

from talkies import mac_keys, macos
from talkies.held_keys import HoldWatch

pytestmark = pytest.mark.macos

COMMAND, LEFT, RIGHT = 0x100000, 0x8, 0x10


@pytest.fixture
def mac(monkeypatch) -> FakeMac:
    return FakeMac().install(monkeypatch)


def test_each_side_of_a_modifier_is_told_apart() -> None:
    assert mac_keys.modifier_down(COMMAND | LEFT, COMMAND, LEFT)
    assert not mac_keys.modifier_down(COMMAND | RIGHT, COMMAND, LEFT)
    assert not mac_keys.modifier_down(LEFT, COMMAND, LEFT)
    # Flags that name no side (a remote keyboard): the modifier is down, on either.
    assert mac_keys.modifier_down(COMMAND, COMMAND, LEFT)


def test_a_key_never_seen_down_is_never_said_to_be_let_go() -> None:
    watch = HoldWatch(lambda _code: False)
    assert [watch.look({63}) for _ in range(5)] == [set()] * 5
    assert watch.after_gap({63}) == (set(), {63})


def test_one_stray_reading_does_not_end_a_hold() -> None:
    states = iter([True, False, True, False, False])
    watch = HoldWatch(lambda _code: next(states))
    assert [watch.look({61}) for _ in range(5)] == [set(), set(), set(), set(), {61}]


def test_a_new_press_is_judged_afresh() -> None:
    state = {"down": True}
    watch = HoldWatch(lambda _code: state["down"])
    watch.look({61})
    watch.look(set())  # let go, as heard
    state["down"] = False
    assert watch.after_gap({61}) == (set(), {61})  # pressed again, not yet seen down


def test_when_macos_answers_nothing_nothing_is_concluded() -> None:
    watch = HoldWatch(lambda _code: None)
    assert watch.look({61}) == set() == watch.look({61})
    silence = mac_keys.SilentTap(lambda: None)
    assert not silence.deaf() and not silence.deaf()


@pytest.mark.parametrize(
    "accessibility, asks_every_app, every_app, answer, posts",
    [
        (True, False, True, "granted", True),
        (False, False, True, "missing", False),
        (True, True, True, "granted", True),
        (True, True, False, "limited", False),  # 27.3's Choose Apps
        (False, True, False, "missing", False),
    ],
)
def test_control_of_only_some_apps_is_not_taken_for_all(
    mac, monkeypatch, accessibility, asks_every_app, every_app, answer, posts
) -> None:
    mac.accessibility, mac.every_app = accessibility, every_app
    option = ("which app", "every app") if asks_every_app else None
    services = mac.application_services()
    services.AXIsProcessTrustedWithOptions = lambda options: (
        accessibility and (every_app or options != {"which app": "every app"})
    )
    assert mac_keys.control_access(services, every_app=lambda: option) == answer
    monkeypatch.setattr(mac_keys, "control_access", lambda *_a: answer)
    assert mac_keys.can_post_keys() is posts
    assert macos.permissions()["accessibility"] is posts  # what every paste asks first


@pytest.mark.parametrize(
    "tap, control, monitoring, talk_key, listening, words",
    [
        ("working", "granted", True, "working", "granted", ""),
        ("partly", "missing", False, "partly", "granted", "can't paste"),
        ("off", "missing", False, "off", "missing", "Allow Input Monitoring"),
        ("off", "limited", True, "off", "granted", "Override System Protections"),
        ("unknown", "granted", False, "unknown", "granted", ""),
    ],
)
def test_the_state_of_each_permission_is_said_as_it_is(
    mac, monkeypatch, tap, control, monitoring, talk_key, listening, words
) -> None:
    mac.input_monitoring = monitoring
    monkeypatch.setattr(mac_keys, "control_access", lambda *_a: control)
    monkeypatch.setattr(mac_keys, "microphone_access", lambda: "granted")
    listener = SimpleNamespace(tap_state=tap, tap_error="Allow Input Monitoring for Talkies")
    state = macos.permission_state(listener)
    assert state.pop("detail").count(words)
    assert state == {
        "microphone": "granted",
        "accessibility": control,
        "input_monitoring": listening,
        "talk_key": talk_key,
    }
    assert mac.asked == []  # looking never prompts


@pytest.mark.skipif(sys.platform != "darwin", reason="asks macOS itself")
def test_the_new_process_says_what_macos_says(monkeypatch) -> None:
    here = mac_keys.control_access() != "missing"
    monkeypatch.setattr(mac_keys, "control_access", lambda *_a: "missing")
    assert mac_keys.keyboard_allowed_since()[0] is here


def test_asking_for_a_permission_asks_for_that_one(mac) -> None:
    macos.request_permission("input_monitoring")
    assert mac.asked == ["input_monitoring"]
    macos.request_permission("accessibility")
    assert mac.asked == ["input_monitoring", "accessibility", "post"]
    with pytest.raises(ValueError):
        macos.request_permission("camera")


@pytest.mark.parametrize(
    "control, listening, expected",
    [
        (False, False, []),
        (False, True, [("Session", "ListenOnly")]),
        (True, False, [("HID", "Default")]),
        (True, True, [("HID", "Default")]),
    ],
)
def test_event_taps_only_attempt_already_allowed_access(mac, control, listening, expected):
    mac.accessibility, mac.input_monitoring = control, listening
    listener = macos.MacHotkeyListener(lambda _command: None)
    listener._make_tap(sys.modules["Quartz"])
    assert mac.made == expected
    assert mac.asked == []


@pytest.mark.parametrize(
    "control,listening,stdout,expected",
    [
        ("missing", False, "0\n0\n", (False, False)),
        ("missing", False, "1\n0\n", (True, False)),
        ("missing", False, "0\n1\n", (False, True)),
        ("missing", False, "1\n1\n", (True, True)),
        ("missing", True, "1\n1\n", (True, False)),
        ("limited", False, "1\n1\n", (False, True)),
        ("missing", False, "1\n", (False, False)),
        ("missing", False, "wrong", (False, False)),
        ("missing", False, "", (False, False)),
        ("granted", False, "", (False, False)),
    ],
)
def test_passive_fresh_keyboard_checks_share_one_bounded_process(
    monkeypatch, control, listening, stdout, expected
):
    monkeypatch.setattr(mac_keys, "control_access", lambda: control)
    monkeypatch.setattr(mac_keys, "listening_access", lambda: listening)
    calls = []

    def run(command, **options):
        calls.append(command)
        assert options["timeout"] == 5 and options["check"] is False
        script = command[-1]
        assert "CGPreflightListenEventAccess" in script
        assert "CGRequest" not in script and "AXIsProcessTrustedWithOptions" not in script
        return SimpleNamespace(stdout=stdout, returncode=0)

    assert mac_keys.keyboard_allowed_since(run) == expected
    assert len(calls) == (control != "granted")

    def fails(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("python", 5)

    assert mac_keys.keyboard_allowed_since(fails) == (False, False)


def test_an_unsuccessful_passive_probe_never_promises_a_grant(monkeypatch):
    monkeypatch.setattr(mac_keys, "control_access", lambda: "missing")
    monkeypatch.setattr(mac_keys, "listening_access", lambda: False)

    def run(*_args, **_kwargs):
        return SimpleNamespace(stdout="1\n1\n", returncode=1)

    assert mac_keys.keyboard_allowed_since(run) == (False, False)
