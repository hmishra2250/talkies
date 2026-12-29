"""The talk key on a Mac when macOS gets in the way: a tap switched off, a permission given while
Talkies runs, leave to control only chosen apps. A made-up keyboard and tap (mac_keyboard)."""

from __future__ import annotations

import time

import pytest
from mac_keyboard import (
    BUTTON_DOWN,
    BUTTON_UP,
    ESCAPE,
    FLAGS_CHANGED,
    FN,
    GENERIC,
    KEY_DOWN,
    NOTE_N,
    OPTION_R,
    SPACE,
    FakeMac,
    eventually,
)

from talkies import mac_keys, macos

pytestmark = pytest.mark.macos


@pytest.fixture
def mac(monkeypatch) -> FakeMac:
    monkeypatch.setattr(macos.MacHotkeyListener, "LOOK_SECONDS", 0.02, raising=False)
    monkeypatch.setattr(macos.MacHotkeyListener, "RETRY_SECONDS", 0.05, raising=False)
    return FakeMac().install(monkeypatch)


@pytest.fixture
def listen(mac):
    """Start a listener and return it with the commands it gives."""

    started = []

    def start(**options):
        said: list[str] = []
        listener = macos.MacHotkeyListener(said.append, **options)
        listener.start()
        started.append(listener)
        assert eventually(listener._tap_ready.is_set)
        time.sleep(0.03)
        return listener, said

    yield start
    for listener in started:
        listener.stop()


# ---- a release the tap never heard -----------------------------------------------------------


@pytest.mark.parametrize("tells", [True, False])
@pytest.mark.parametrize("key, name", [(OPTION_R, "Alt_R"), (FN, "Fn")])
def test_a_key_let_go_while_the_tap_is_off_ends_the_recording(mac, listen, key, name, tells):
    _listener, said = listen(hold_key=name)
    mac.press(key)
    assert eventually(lambda: said == ["start"])
    time.sleep(0.06)  # held long enough to be seen held
    with mac.lock:
        mac.tap_off(tells=tells)
        mac.release(key)  # nobody hears this
    assert eventually(lambda: said == ["start", "stop"])
    mac.press(key)  # and the next press is a new dictation, not a repeat
    assert eventually(lambda: said == ["start", "stop", "start"])


def test_a_key_still_held_when_the_tap_comes_back_goes_on_recording(mac, listen):
    _listener, said = listen()
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    time.sleep(0.06)
    mac.tap_off()
    time.sleep(0.1)
    assert said == ["start"]
    mac.release(FN)
    assert eventually(lambda: said == ["start", "stop"])


def test_a_release_no_tap_was_told_of_is_noticed_too(mac, listen):
    _listener, said = listen(hold_key="Alt_R")
    mac.press(OPTION_R)
    assert eventually(lambda: said == ["start"])
    time.sleep(0.06)
    mac.down.discard(OPTION_R)  # let go behind a password field: no event at all
    assert eventually(lambda: said == ["start", "stop"])


def test_when_macos_cannot_say_the_recording_goes_on_hands_free(mac, listen):
    mac.shows_fn = False
    listener, said = listen()
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    time.sleep(0.06)
    assert said == ["start"]  # "up" from a Mac that never shows fn down means nothing
    with mac.lock:
        mac.tap_off()
        mac.release(FN)
    assert eventually(lambda: said == ["start", "hands_free"])
    assert listener.recording
    mac.press(FN)
    assert eventually(lambda: said == ["start", "hands_free", "stop"])


def test_a_key_held_all_along_still_ends_the_recording_when_let_go(mac, listen):
    mac.shows_fn = False
    _listener, said = listen()
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    mac.tap_off()
    assert eventually(lambda: said == ["start", "hands_free"])
    mac.release(FN)
    assert eventually(lambda: said == ["start", "hands_free", "stop"])


def test_a_release_lost_after_ending_hands_free_does_not_cost_the_next_press(mac, listen):
    mac.shows_fn = False
    _listener, said = listen()
    mac.press(FN)
    mac.press(SPACE)
    mac.release(SPACE)
    mac.release(FN)
    assert eventually(lambda: said and said[-1] in {"start", "hands_free"})
    said.clear()
    mac.press(FN)  # ends the hands-free recording, and is still held
    assert eventually(lambda: said == ["stop"])
    with mac.lock:
        mac.tap_off()
        mac.release(FN)  # nobody hears this, and macOS doesn't show fn
    time.sleep(0.1)
    mac.press(FN)
    assert eventually(lambda: said == ["stop", "start"])


def test_a_key_pressed_while_the_tap_is_off_is_heard_when_it_comes_back(mac, listen):
    _listener, said = listen(hold_key="Alt_R")
    with mac.lock:
        mac.tap_off(tells=False)
        mac.press(OPTION_R)
    assert eventually(lambda: said == ["start"])
    mac.release(OPTION_R)
    assert eventually(lambda: said == ["start", "stop"])
    with mac.lock:
        mac.tap_off(tells=False)
        mac.press(OPTION_R)
        mac.press(55)  # Command beside it: somebody's shortcut
    time.sleep(0.3)
    assert said == ["start", "stop"]


def test_a_hands_free_recording_is_not_ended_by_a_tap_switched_off(mac, listen):
    _listener, said = listen()
    mac.press(FN)
    mac.press(SPACE)
    mac.release(SPACE)
    mac.release(FN)
    assert eventually(lambda: said == ["start"] or said == ["start", "hands_free"])
    before = list(said)
    mac.tap_off()
    time.sleep(0.1)
    assert said == before


def test_a_tap_that_will_not_come_back_on_is_made_again(mac, listen):
    listener, said = listen()
    mac.stays_off = True
    mac.tap_off(tells=False)
    assert eventually(lambda: len(mac.taps) == 2 and listener.running)
    mac.press(FN)
    assert eventually(lambda: said == ["start"])


def test_missing_access_never_creates_a_tap_even_if_macos_would_make_one(mac, listen, caplog):
    """Without Input Monitoring: Talkies took it for allowed, and made and logged it for ever."""

    caplog.set_level("INFO", "talkies")
    mac.accessibility = mac.input_monitoring = False
    mac.makes_it_all_the_same = True
    listener, said = listen()
    assert eventually(lambda: "Input Monitoring" in (listener.tap_error or ""))
    seen = set()
    for _ in range(40):
        seen.add((listener.tap_state, listener.running))
        time.sleep(0.01)
    assert seen == {("off", False)}
    assert mac_keys.permission_state(listener)["input_monitoring"] == "missing"
    lines = [record.getMessage() for record in caplog.records]
    assert not mac.made and not mac.asked
    assert sum("as soon as it is made" in line for line in lines) == 0
    assert sum("turned the key event tap off" in line for line in lines) == 0
    assert sum("Key event tap at the" in line for line in lines) == 0
    mac.input_monitoring = True
    assert eventually(lambda: listener.tap_state == "partly" and listener.running)
    assert listener.tap_error is None
    mac.press(FN)
    assert eventually(lambda: said == ["start"])


def test_accessibility_given_after_such_a_tap_brings_the_whole_talk_key(mac, listen):
    mac.accessibility = mac.input_monitoring = False
    mac.makes_it_all_the_same = True
    listener, said = listen()
    assert eventually(lambda: listener.tap_state == "off" and listener.tap_error)
    mac.accessibility = True
    assert eventually(lambda: listener.tap_state == "working" and listener.tap_error is None)
    mac.press(FN)
    assert eventually(lambda: said == ["start"])


# ---- a Mac too busy to run Talkies at once ----------------------------------------------------


@pytest.mark.parametrize("unit", [1e-9, 125 / 3 * 1e-9])  # nanoseconds, or Apple silicon's ticks
def test_keys_heard_late_are_timed_by_when_they_were_pressed(mac, listen, unit):
    mac.stamp_unit = unit
    listener, said = listen()
    mac.busy(0.8)
    for wait in (0.4, 0.4):  # held twice for 0.35 s: no tap, and no double tap
        mac.press(FN)
        time.sleep(wait - 0.05)
        mac.release(FN)
        time.sleep(0.05)
    assert eventually(lambda: said == ["start", "stop", "start", "stop"])
    assert not listener.machine.recording


def test_a_double_tap_heard_late_still_begins_hands_free(mac, listen):
    listener, said = listen()
    mac.press(FN)
    time.sleep(0.05)
    mac.release(FN)
    mac.busy(0.6)  # the second tap is read long after the time for one is over
    time.sleep(0.05)
    mac.press(FN)
    time.sleep(0.05)
    mac.release(FN)
    # The first tap looked held while its release waited to be read, so it recorded a moment.
    assert eventually(lambda: said == ["start", "stop", "start"])
    assert listener.machine.locked


def test_a_talk_key_heard_late_is_logged_and_no_other_key_is(mac, listen, caplog):
    caplog.set_level("INFO", "talkies")
    listen()
    mac.busy(0.7)
    mac.press(NOTE_N)
    mac.release(NOTE_N)
    mac.press(FN)
    assert eventually(lambda: "heard" in caplog.text)
    late = [r.message for r in caplog.records if "late" in r.message]
    assert len(late) == 1 and late[0].startswith("The talk key was heard 0.")


@pytest.mark.parametrize("tells", [True, False])
def test_the_log_says_how_long_the_tap_was_off(mac, listen, caplog, tells):
    caplog.set_level("INFO", "talkies")
    began = time.monotonic()
    listen()
    mac.busy(0.4)
    mac.tap_off(tells=tells)
    assert eventually(lambda: "event tap off" in caplog.text)
    (said,) = [r.getMessage() for r in caplog.records if "event tap off" in r.message]
    seconds = float(said.split("at most ")[1].split()[0])
    assert 0.4 <= seconds <= time.monotonic() - began + 0.05  # rounded to a tenth
    assert ("didn't answer in time" in said) is tells


# ---- permissions given and taken while Talkies runs ------------------------------------------


def test_a_permission_given_while_talkies_runs_turns_the_talk_key_on(mac, listen):
    mac.accessibility = mac.input_monitoring = False
    listener, said = listen()
    assert eventually(lambda: listener.tap_error is not None)
    assert not listener.running and "Input Monitoring" in listener.tap_error
    mac.input_monitoring = True
    assert eventually(lambda: listener.running)
    assert listener.tap_error is None and listener.tap_listen_only
    mac.press(FN)
    assert eventually(lambda: said == ["start"])


def test_accessibility_given_later_keeps_space_from_the_app(mac, listen):
    mac.accessibility = False
    listener, said = listen()
    assert eventually(lambda: listener.running) and listener.tap_listen_only
    mac.accessibility = True
    assert eventually(lambda: listener.running and not listener.tap_listen_only)
    mac.press(FN)
    mac.press(SPACE)
    assert eventually(lambda: "start" in said)
    assert (KEY_DOWN, SPACE) not in mac.to_app


def test_a_tap_is_not_made_again_while_the_key_is_held(mac, listen):
    mac.accessibility = False
    listener, said = listen()
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    mac.accessibility = True
    time.sleep(0.15)
    assert said == ["start"] and listener.tap_listen_only
    mac.release(FN)
    assert eventually(lambda: said == ["start", "stop"])
    assert eventually(lambda: not listener.tap_listen_only)


def test_accessibility_taken_away_leaves_the_talk_key_listening(mac, listen):
    listener, said = listen()
    mac.accessibility = False
    assert eventually(lambda: listener.running and listener.tap_listen_only)
    mac.press(FN)
    assert eventually(lambda: said == ["start"])


# ---- a tap that hears nothing (macOS 27.3, Choose Apps: reported by others, not tested) ------


def test_a_tap_that_hears_nothing_is_not_called_working(mac, listen):
    mac.deaf_levels = {("HID", "Default"), ("Session", "Default"), ("Session", "ListenOnly")}
    listener, _said = listen()
    told: list[str] = []
    listener.trouble = told.append
    assert listener.running
    for _ in range(9):
        mac.press(OPTION_R)
        mac.release(OPTION_R)
        time.sleep(0.05)
    assert eventually(lambda: not listener.running)
    assert "every app" in listener.tap_error
    assert eventually(lambda: told == [listener.tap_error])  # said once, not at every key


def test_a_tap_that_hears_nothing_gives_way_to_one_that_listens(mac, listen):
    mac.deaf_levels = {("HID", "Default"), ("Session", "Default")}
    listener, said = listen()
    for _ in range(8):
        mac.press(OPTION_R)
        mac.release(OPTION_R)
        time.sleep(0.03)
    assert eventually(lambda: listener.running and listener.tap_listen_only)
    assert listener.tap_error is None
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    mac.release(FN)
    time.sleep(0.2)  # and it isn't given up again for one known to be deaf
    assert listener.tap_listen_only


@pytest.mark.parametrize("away", ["CGSSessionScreenIsLocked", "kCGSSessionSecureInputPID"])
def test_keys_typed_at_the_lock_screen_are_not_missed_ones(mac, listen, away):
    mac.deaf_levels = {("HID", "Default"), ("Session", "Default"), ("Session", "ListenOnly")}
    mac.session[away] = 321
    listener, _said = listen()
    for _ in range(5):
        mac.press(OPTION_R)
        mac.release(OPTION_R)
        time.sleep(0.03)
    assert listener.running


# ---- the mouse's side button -----------------------------------------------------------------


def test_the_side_button_talks_and_the_app_never_sees_it(mac, listen):
    _listener, said = listen(talk_button="back")
    mac.button(3, True)
    assert eventually(lambda: said == ["start"])
    mac.button(3, False)
    assert eventually(lambda: said == ["start", "stop"])
    mac.button(4, True)
    mac.button(4, False)
    assert eventually(lambda: mac.to_app == [(BUTTON_DOWN, 4), (BUTTON_UP, 4)])


def test_mouse_buttons_are_not_asked_for_unless_one_talks(mac, listen):
    listener, said = listen()
    mouse = 1 << BUTTON_DOWN | 1 << BUTTON_UP
    assert not mac.live()[0].mask & mouse
    listener.set_talk_button("forward")
    assert eventually(lambda: mac.live() and mac.live()[0].mask & mouse)
    mac.button(4, True)
    assert eventually(lambda: said == ["start"])


def test_space_and_escape_work_with_the_side_button_as_with_the_key(mac, listen):
    _listener, said = listen(talk_button="back")
    mac.button(3, True)
    assert eventually(lambda: said == ["start"])
    mac.press(SPACE)
    mac.release(SPACE)
    mac.button(3, False)
    assert eventually(lambda: said == ["start", "hands_free"])
    mac.press(ESCAPE)
    assert eventually(lambda: said == ["start", "hands_free", "cancel"])
    assert mac.to_app == []


def test_a_side_button_let_go_while_the_tap_is_off_ends_the_recording(mac, listen):
    _listener, said = listen(talk_button="back")
    mac.button(3, True)
    assert eventually(lambda: said == ["start"])
    time.sleep(0.06)
    with mac.lock:
        mac.tap_off()
        mac.button(3, False)
    assert eventually(lambda: said == ["start", "stop"])


def test_the_listener_rests_between_keys(mac, listen):
    listener, _said = listen()
    assert listener._until_tick() >= 0.5
    mac.press(FN)
    assert eventually(lambda: (FLAGS_CHANGED, FN) not in mac.to_app and listener.recording)


# ---- copying while the talk key is held (while_talking.py) -----------------------------------

COMMAND, SHIFT, KEY_C, KEY_X = 55, 56, 8, 7


def _to_app(mac, code: int) -> int:
    """The modifiers the app was given with the last press of ``code``."""

    assert eventually(lambda: (KEY_DOWN, code) in mac.to_app)
    last = max(i for i, sent in enumerate(mac.to_app) if sent == (KEY_DOWN, code))
    return mac.flags_to_app[last]


@pytest.mark.parametrize("key, name", [(OPTION_R, "Alt_R"), (FN, "Fn")])
def test_command_c_with_the_talk_key_held_is_a_plain_copy(mac, listen, key, name) -> None:
    listener, said = listen(hold_key=name)
    listener.copying = lambda: True
    mac.press(key)
    assert eventually(lambda: said == ["start"])
    mac.press(COMMAND)
    mac.press(KEY_C)
    assert _to_app(mac, KEY_C) & 0x9E0000 == 0x100000  # Command, and neither Fn nor Option
    mac.release(KEY_C)
    mac.press(KEY_X)
    assert _to_app(mac, KEY_X) & GENERIC[key]  # every other key is as it was pressed
    mac.release(KEY_X)
    mac.release(COMMAND)
    assert said == ["start"]  # and the dictation goes on
    mac.release(key)
    assert eventually(lambda: said == ["start", "stop"])


def test_command_c_is_as_pressed_when_copies_go_nowhere_or_shift_is_held(mac, listen) -> None:
    listener, said = listen(hold_key="Fn")
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
    mac.press(COMMAND)
    mac.press(KEY_C)
    assert _to_app(mac, KEY_C) & GENERIC[FN]
    mac.release(KEY_C)
    listener.copying = lambda: True
    mac.press(SHIFT)
    mac.to_app.clear()
    mac.flags_to_app.clear()
    mac.press(KEY_C)
    assert _to_app(mac, KEY_C) & GENERIC[FN]


def test_accessibility_granted_after_waiting_retries_the_strongest_tap(mac, listen):
    mac.accessibility = mac.input_monitoring = False
    listener, said = listen()
    assert not mac.made
    listener._weakest = 2  # a previous listener had fallen back to listen-only
    mac.accessibility = True
    assert eventually(lambda: listener.tap_state == "working")
    assert mac.made[0] == ("HID", "Default")
    mac.press(FN)
    assert eventually(lambda: said == ["start"])
