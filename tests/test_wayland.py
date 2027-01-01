import os
import struct
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import evdev_keys, injector, wayland, wayland_helper
from talkies.config import Config
from talkies.evdev_keys import EvdevHotkeyListener, KeyTracker, key_events, keyboard_devices
from talkies.hotkeys import KEY_PRESS, KEY_RELEASE

# --- which session ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":1"}, "x11"),
        ({"XDG_SESSION_TYPE": "x11"}, "none"),
        ({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}, "wayland"),
        ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, "wayland"),
        ({"DISPLAY": ":0"}, "x11"),
        ({"XDG_SESSION_TYPE": "tty"}, "none"),
        ({"XDG_SESSION_TYPE": "tty", "DISPLAY": ":0"}, "none"),  # as the X11 code had it
        ({}, "none"),
    ],
)
def test_session_type(env, expected) -> None:
    assert wayland.session_type(env) == expected


def test_x11_session_type_wins_over_a_stray_wayland_socket() -> None:
    assert (
        wayland.session_type(
            {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0"}
        )
        == "x11"
    )


def test_hold_key_advice_names_the_group_command(monkeypatch) -> None:
    monkeypatch.setattr(wayland, "in_input_group", lambda: False)
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: False)
    assert "sudo usermod -aG input $USER" in wayland.hold_key_advice()
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: True)
    assert "Log out and back in" in wayland.hold_key_advice()
    # Logged in again within seconds, the services keep the old groups: not the same words for ever.
    assert "restart the computer" in wayland.hold_key_advice()


def test_a_system_python_without_gi_is_told_what_to_install(tmp_path) -> None:
    """It said "The Wayland helper stopped", in setup and with each dictation that wasn't pasted."""

    for code, said in ((3, "sudo apt install python3-gi"), (1, "The Wayland helper stopped")):
        script = tmp_path / f"exits_{code}.py"
        script.write_text(f"import sys\nsys.stdin.readline()\nsys.exit({code})\n")
        helper = wayland.Helper(python=sys.executable, script=script)
        with pytest.raises(wayland.HelperError, match=said):
            helper.request("status")


@pytest.mark.parametrize("program", ["xfce4-terminal", "mate-terminal", "qterminal", "lxterminal"])
def test_a_terminal_known_under_x11_is_one_here_too(program) -> None:
    assert program in injector.TERMINAL_WINDOW_CLASSES
    assert wayland.is_terminal(f"wayland:7:{program}")


def test_targets_carry_the_app_name_and_pid() -> None:
    target = "wayland:4242:gnome-terminal-server"
    assert wayland.target_name(target) == "gnome-terminal-server"
    assert wayland.target_pid(target) == 4242
    assert wayland.is_terminal(target)
    assert not wayland.is_terminal("wayland:7:gnome-text-editor")
    assert wayland.target_name("12345") is None  # an X window id
    assert injector.window_app_name("wayland:7:gnome-text-editor") == "gnome-text-editor"


# --- the helper's pure parts ----------------------------------------------------------------


def test_helper_keysyms() -> None:
    assert wayland_helper.keysyms("ctrl+shift+v") == [0xFFE3, 0xFFE1, 0x76]
    assert wayland_helper.keysyms("Return") == [0xFF0D]
    with pytest.raises(ValueError):
        wayland_helper.keysyms("ctrl+q")


# Letters by layout, as xkeyboard-config has them: key 47 is V on a US keyboard.
LAYOUT_KEYS = {
    "us": {0x76: 47},
    "us+dvorak": {0x76: 52},
    "fr+bepo": {0x76: 22},
    "ru": {},
    "gr": {},
}


def find_letter(layout: str, keysym: int) -> int | None:
    return LAYOUT_KEYS[layout].get(keysym)


@pytest.mark.parametrize(
    ("layouts", "key"),
    [
        (["us"], None),  # by its keysym: GNOME finds the key itself
        (["us+dvorak", "ru"], None),
        (["fr+bepo"], None),
        (["ru", "us"], 47),  # no V in Russian: the key that is V in the user's other layout
        (["ru", "gr", "us+dvorak"], 52),
        (["ru"], 47),  # and a US keyboard's without one
        ([], None),  # an input method, or no GNOME settings
    ],
)
def test_a_layout_without_latin_letters_has_the_key_pressed_by_code(layouts, key) -> None:
    assert wayland_helper.letter_keycode("v", layouts, find_letter) == key


def test_the_layout_in_use_comes_first_and_an_input_method_is_left_to_gnome() -> None:
    us, russian, pinyin = ("xkb", "us"), ("xkb", "ru"), ("ibus", "libpinyin")
    order = wayland_helper.layouts_in_order
    assert order([], [us, russian]) == ["us"] + ["ru"]  # never switched: the first is in use
    assert order([russian, us], [us, russian]) == ["ru", "us"]
    assert order([russian, pinyin, us], [us, pinyin, russian]) == ["ru", "us"]
    assert order([pinyin, us], [us, pinyin]) == []
    assert order([], []) == []


class KeyPortal(wayland_helper.Portal):
    """Only the key presses of the real one."""

    def __init__(self) -> None:
        self.session, self.xkb, self.sent = "session", None, []
        self.asked, self.asked_at_offer, self.own = 0, 0, True

    def _call(self, _iface, method, args):
        self.sent.append((method, *args[1][2:]))

    def _again(self, work):
        return work()


def test_paste_in_a_russian_layout_presses_the_key_not_a_letter_it_lacks(monkeypatch) -> None:
    monkeypatch.setattr(wayland_helper, "KEY_GAP_SECONDS", 0)
    monkeypatch.setattr(wayland_helper, "XkbLayouts", lambda: SimpleNamespace(find=find_letter))
    monkeypatch.setattr(wayland_helper, "_gnome_layouts", lambda: ["ru", "us"])
    portal = KeyPortal()
    portal.keys("ctrl+v")
    assert portal.sent == [
        ("NotifyKeyboardKeysym", 0xFFE3, 1),
        ("NotifyKeyboardKeycode", 47, 1),
        ("NotifyKeyboardKeycode", 47, 0),
        ("NotifyKeyboardKeysym", 0xFFE3, 0),
    ]


@pytest.mark.parametrize(
    ("layouts", "key"),
    [
        (["us", "fr"], "Keysym"),  # GNOME finds the Z itself
        (["fr", "us"], "Keysym"),
        (["ru", "us"], "Keycode"),  # Z where every app looks for it
        (["ru"], "Keycode"),
        (["ru", "fr"], None),  # the French Z is a US keyboard's W
        (["ru", "us+dvorak"], None),
    ],
)
def test_an_undo_presses_nothing_when_apps_could_take_it_for_another_key(
    monkeypatch, layouts, key
) -> None:
    places = {"us": {0x7A: 44}, "fr": {0x7A: 17}, "us+dvorak": {0x7A: 53}, "ru": {}}
    monkeypatch.setattr(wayland_helper, "KEY_GAP_SECONDS", 0)
    monkeypatch.setattr(
        wayland_helper,
        "XkbLayouts",
        lambda: SimpleNamespace(find=lambda layout, sym: places[layout].get(sym)),
    )
    monkeypatch.setattr(wayland_helper, "_gnome_layouts", lambda: layouts)
    portal = KeyPortal()
    reply = wayland_helper.handle(portal, None, {"op": "keys", "combo": "ctrl+z"})
    if key is None:
        assert reply["kind"] == "no_key" and portal.sent == []
    else:
        assert reply == {"ok": True}
        assert portal.sent[1][0] == f"NotifyKeyboard{key}"


def test_an_undo_wayland_did_not_press_is_left_to_the_user(monkeypatch) -> None:
    FakeWayland(["wayland:7:gedit"]).install(monkeypatch)

    def refuse(combo):
        raise wayland.HelperError("The keyboard layout in use has no Z", "no_key")

    monkeypatch.setattr(wayland, "press", refuse)
    with pytest.raises(injector.UndoByHand, match=r"Press Ctrl\+Z yourself"):
        injector.TextInjector().undo()


def test_paste_goes_by_keysym_when_the_layout_cannot_be_read(monkeypatch, capsys) -> None:
    def missing():
        raise OSError("libxkbcommon.so.0: cannot open shared object file")

    monkeypatch.setattr(wayland_helper, "KEY_GAP_SECONDS", 0)
    monkeypatch.setattr(wayland_helper, "XkbLayouts", missing)
    portal = KeyPortal()
    portal.keys("ctrl+v")
    assert [method for method, *_key in portal.sent] == ["NotifyKeyboardKeysym"] * 4
    assert "Could not read the keyboard layout" in capsys.readouterr().err


def test_the_real_xkbcommon_finds_letters_in_real_layouts() -> None:
    try:
        layouts = wayland_helper.XkbLayouts()
        layouts._keymap("us")
    except (OSError, ValueError) as exc:
        pytest.skip(f"no libxkbcommon or its layouts here: {exc}")
    keys = {name: layouts.find(name, 0x76) for name in LAYOUT_KEYS}
    assert keys == {name: letters.get(0x76) for name, letters in LAYOUT_KEYS.items()}
    with pytest.raises(ValueError):
        layouts.find("no-such-layout", 0x76)


def test_helper_offers_text_under_every_text_type() -> None:
    offer = wayland_helper.text_offer("héllo")
    assert offer["text/plain;charset=utf-8"] == "héllo".encode()
    assert "UTF8_STRING" in offer  # for Xwayland apps


def test_helper_picks_text_then_an_image() -> None:
    assert wayland_helper.pick_type(["image/png", "text/plain"]) == "text/plain"
    assert wayland_helper.pick_type(["TARGETS", "image/png"]) == "image/png"
    assert wayland_helper.pick_type(["TARGETS"]) is None


def test_helper_answers_without_a_portal() -> None:
    class Focus:
        def focused(self):
            return {"pid": 3, "name": "gedit"}

    assert wayland_helper.handle(None, Focus(), {"op": "focused"}) == {
        "ok": True,
        "app": {"pid": 3, "name": "gedit"},
    }
    assert wayland_helper.handle(None, Focus(), {"op": "keys", "combo": "ctrl+v"})["kind"] == (
        "unavailable"
    )


def test_helper_reports_a_refusal() -> None:
    class Portal:
        def keys(self, combo):
            raise wayland_helper.Refused("Remote interaction was not allowed")

    reply = wayland_helper.handle(Portal(), None, {"op": "keys", "combo": "ctrl+v"})
    assert reply == {"ok": False, "error": "Remote interaction was not allowed", "kind": "refused"}


@pytest.mark.parametrize(
    ("clipboard", "ask", "renewed"),
    [(False, False, False), (True, True, False), (False, True, True)],
)
def test_only_an_explicit_request_renews_a_partial_portal_grant(clipboard, ask, renewed) -> None:
    class PartialPortal(wayland_helper.Portal):
        def __init__(self):
            self.session, self.clipboard, self.stopped = "/partial", clipboard, None
            self.lock = threading.Lock()
            self.calls = []

        def close(self):
            self.calls.append("close")
            self.session, self.clipboard = None, False

        def _start(self, *, restore=True):
            self.calls.append(("start", restore))
            self.session, self.clipboard = "/complete", True
            return self.status()

    portal = PartialPortal()
    reply = portal.start(ask=ask)
    assert reply["session"] is True
    assert reply["clipboard"] is (clipboard or renewed)
    assert portal.calls == (["close", ("start", False)] if renewed else [])


@pytest.mark.parametrize("restore", [False, True])
def test_a_fresh_portal_request_does_not_restore_partial_consent(monkeypatch, restore) -> None:
    monkeypatch.setitem(
        sys.modules,
        "gi.repository",
        SimpleNamespace(GLib=SimpleNamespace(Variant=lambda _signature, value: value)),
    )
    monkeypatch.setattr(wayland_helper.time, "sleep", lambda _seconds: None)
    portal = object.__new__(wayland_helper.Portal)
    portal.session, portal.clipboard, portal.stopped = "/new", False, None
    options = []
    monkeypatch.setattr(portal, "_call", lambda *_args: None)
    monkeypatch.setattr(portal, "_read_token", lambda: "partial-token")
    monkeypatch.setattr(portal, "_portal_owner", lambda: "owner")
    monkeypatch.setattr(portal, "_save_token", lambda _token: None)
    monkeypatch.setattr(portal, "_send", lambda *_args: None)

    def request(method, _signature, _args, choices, _timeout):
        if method == "SelectDevices":
            options.append(choices)
        return {"devices": wayland_helper.KEYBOARD, "clipboard_enabled": True}

    monkeypatch.setattr(portal, "_request", request)
    assert portal._finish_start("/new", restore=restore)["clipboard"] is True
    assert options[0].get("restore_token") == ("partial-token" if restore else None)


@pytest.mark.parametrize(
    ("display", "xclip", "ready"), [(True, True, True), (False, True, False), (True, False, False)]
)
def test_portal_status_reports_the_existing_xwayland_clipboard_fallback(
    monkeypatch, display, xclip, ready
) -> None:
    monkeypatch.setattr(
        wayland,
        "helper",
        lambda: SimpleNamespace(
            request=lambda _op: {"ok": True, "session": True, "clipboard": False}
        ),
    )
    monkeypatch.setenv("DISPLAY", ":0" if display else "")
    monkeypatch.setattr(wayland.shutil, "which", lambda _name: "/usr/bin/xclip" if xclip else None)
    assert wayland.portal_status()["clipboard_fallback"] is ready


# --- the helper process ----------------------------------------------------------------------

FAKE_HELPER = """
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "keys" and request["combo"] == "no":
        print(json.dumps({"ok": False, "error": "Remote interaction was not allowed",
                          "kind": "refused", "id": request["id"]}), flush=True)
        continue
    print(json.dumps({"ok": True, "echo": request, "id": request["id"]}), flush=True)
"""


def test_helper_client_round_trip_and_errors(tmp_path: Path) -> None:
    script = tmp_path / "helper.py"
    script.write_text(FAKE_HELPER)
    client = wayland.Helper(python=sys.executable, script=script)
    try:
        reply = client.request("keys", combo="ctrl+v")
        assert reply["echo"]["combo"] == "ctrl+v"
        with pytest.raises(wayland.HelperError) as refused:
            client.request("keys", combo="no")
        assert refused.value.kind == "refused"
        client.process.kill()  # it died: the next request starts it again
        client.process.wait()
        assert client.request("ping")["ok"]
    finally:
        client.close()


# --- the hold key from the keyboards' device files --------------------------------------------

DEVICES = """I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
H: Handlers=kbd event2
B: EV=3

I: Bus=0011 Vendor=0001 Product=0001 Version=ab83
N: Name="AT Translated Set 2 keyboard"
H: Handlers=sysrq kbd event3 leds
B: EV=120013

I: Bus=0018 Vendor=04ca Product=2642 Version=0100
N: Name="Touchpad"
H: Handlers=mouse0 event4
B: EV=1b
"""


def test_keyboard_devices_are_the_kbd_handlers() -> None:
    assert keyboard_devices(DEVICES) == ["/dev/input/event2", "/dev/input/event3"]


def raw(code: int, value: int, kind: int = 1) -> bytes:
    return struct.pack("llHHi", 0, 0, kind, code, value)


def test_key_events_skip_repeats_and_other_events() -> None:
    data = raw(97, 1) + raw(4, 458756, kind=4) + raw(97, 2) + raw(97, 0) + b"\x00\x01"
    assert key_events(data) == [(97, 1), (97, 0)]


def test_the_same_key_on_two_keyboards_counts_once() -> None:
    tracker = KeyTracker()
    assert tracker.feed("a", 97, 1) == KEY_PRESS
    assert tracker.feed("b", 97, 1) is None
    assert tracker.feed("a", 97, 0) is None
    assert tracker.feed("b", 97, 0) == KEY_RELEASE
    tracker.feed("b", 97, 1)
    assert tracker.remove("b") == [97]  # unplugged while held: released


def listener(captured: list[str], hold_key: str = "Control_R", **kwargs) -> EvdevHotkeyListener:
    clock = iter(x / 10 for x in range(1000))
    made = EvdevHotkeyListener(
        captured.append,
        hold_key=hold_key,
        keyboards=lambda: [],
        clock=lambda: next(clock),
        **kwargs,
    )
    made._keymap = evdev_keys.builtin_keymap()
    return made


def test_hold_right_ctrl_starts_and_stops() -> None:
    captured: list[str] = []
    keys = listener(captured)
    keys.feed("kbd", 97, 1)  # KEY_RIGHTCTRL
    keys._emit(keys.machine.tick(5))
    keys.feed("kbd", 97, 0)
    assert captured == ["start", "stop"]


def test_a_keycode_binding_matches_the_kernel_code_plus_eight() -> None:
    captured: list[str] = []
    keys = listener(captured, hold_key="keycode:105")
    keys.feed("kbd", 97, 1)
    keys._emit(keys.machine.tick(5))
    keys.feed("kbd", 97, 0)
    assert captured == ["start", "stop"]


def test_only_the_hold_key_is_named() -> None:
    keys = listener([])
    for code in (30, 16, 2, 57, 29, 193):  # a, q, 1, space, Left Ctrl, F23
        event = keys.event_for(code, KEY_PRESS, 0.0)
        assert event.key == evdev_keys.OTHER_KEY and event.keycode is None
    assert keys.event_for(97, KEY_PRESS, 0.0).key == "Control_R"


def test_other_keys_are_not_kept() -> None:
    keys = listener([])
    keys.feed("kbd", 30, 1)  # a, held
    assert keys._tracker.down == {} and keys._pressed == {"other": keys._pressed["other"]}
    keys.feed("kbd", 30, 0)
    keys.feed("kbd", 97, 1)
    assert keys._tracker.down == {"kbd": {97}}


def test_lost_events_release_the_hold_key() -> None:
    captured: list[str] = []
    keys = listener(captured)
    keys.feed("kbd", 97, 1)
    keys._emit(keys.machine.tick(5))
    keys.resync("kbd", set())  # the kernel says nothing is held: the release was lost
    assert captured == ["start", "stop"]


def test_syn_dropped_skips_to_the_next_report() -> None:
    dropped = raw(3, 0, kind=0)
    report = raw(0, 0, kind=0)
    data = raw(97, 1) + dropped + raw(30, 1) + report + raw(30, 0)
    assert key_events(data) == [(97, 1), (evdev_keys.DROPPED, 0), (30, 0)]
    assert key_events(raw(97, 1) + dropped) == [(97, 1), (evdev_keys.DROPPED, 0)]


def test_ctrl_shortcut_does_not_start_a_recording() -> None:
    captured: list[str] = []
    keys = listener(captured)
    keys.feed("kbd", 97, 1)
    keys.feed("kbd", 46, 1)  # c: an other key, so Ctrl+C is a shortcut, not a hold
    keys.feed("kbd", 46, 0)
    keys._emit(keys.machine.tick(5))
    keys.feed("kbd", 97, 0)
    assert captured == []


def test_a_mouse_side_button_talks_and_its_other_buttons_say_nothing() -> None:
    captured: list[str] = []
    keys = listener(captured, talk_button="back")
    keys.feed("mouse", 0x113, 1)  # BTN_SIDE
    keys._emit(keys.machine.tick(5))
    keys.feed("mouse", 0x110, 1)  # a click while talking is not a shortcut
    keys.feed("mouse", 0x110, 0)
    keys.feed("mouse", 0x114, 1)  # the other side button
    keys.feed("mouse", 0x113, 0)
    assert captured == ["start", "stop"]


def test_unplugging_the_mouse_lets_go_of_its_button() -> None:
    captured: list[str] = []
    keys = listener(captured, talk_button="forward")
    keys._open["mouse"] = os.open(os.devnull, os.O_RDONLY)
    keys.feed("mouse", 0x114, 1)
    keys._emit(keys.machine.tick(5))
    keys._drop("mouse")
    assert captured == ["start", "stop"]


def test_mice_are_opened_only_when_a_button_talks(tmp_path, monkeypatch) -> None:
    keyboard, mouse = tmp_path / "event3", tmp_path / "event5"
    keyboard.touch()
    mouse.touch()
    asked: list[tuple[int, ...]] = []
    monkeypatch.setattr(
        evdev_keys, "hear_only", lambda _fd, codes: asked.append(tuple(sorted(codes)))
    )
    keys = evdev_keys.EvdevHotkeyListener(
        lambda _command: None,
        keyboards=lambda: [str(keyboard)],
        mice=lambda: [str(keyboard), str(mouse)],
    )
    keys._rescan()
    assert set(keys._open) == {str(keyboard)} and asked == []
    keys.set_talk_button("back")
    keys._rescan()
    assert set(keys._open) == {str(keyboard), str(mouse)}
    assert asked == [(0x113, 0x114)]  # of the mouse: its side buttons, never its movement
    keys.set_talk_button("off")
    keys._rescan()
    assert set(keys._open) == {str(keyboard)}
    keys._drop(str(keyboard))


def test_mice_are_told_from_keyboards() -> None:
    text = (
        'N: Name="A keyboard"\nH: Handlers=sysrq kbd event3 leds\n\n'
        'N: Name="A mouse"\nH: Handlers=mouse0 event5\n\n'
        'N: Name="A receiver"\nH: Handlers=sysrq kbd mouse1 event7\n'
    )
    assert evdev_keys.keyboard_devices(text) == ["/dev/input/event3", "/dev/input/event7"]
    assert evdev_keys.mouse_devices(text) == ["/dev/input/event5", "/dev/input/event7"]


def test_capture_names_the_key_pressed() -> None:
    keys = listener([])
    keys.begin_capture()
    assert keys.event_for(30, KEY_PRESS, 0.0).key == "a"
    keys.feed("kbd", 88, 1)  # F12
    assert keys.capture_status() == {"state": "captured", "binding": "F12"}


def test_listener_opens_new_keyboards_and_drops_gone_ones(monkeypatch, tmp_path) -> None:
    present = [str(tmp_path / "event3")]
    (tmp_path / "event3").write_bytes(b"")
    (tmp_path / "event9").write_bytes(b"")
    keys = EvdevHotkeyListener(lambda _c: None, keyboards=lambda: list(present))
    keys._rescan()
    assert list(keys._open) == present
    present.append(str(tmp_path / "event9"))
    keys._rescan()
    assert len(keys._open) == 2
    keys._tracker.feed(present[0], 97, 1)
    present.pop(0)
    keys._rescan()
    assert list(keys._open) == [str(tmp_path / "event9")]
    assert keys._tracker.down == {}
    for fd in keys._open.values():
        import os

        os.close(fd)


def test_listener_runs_and_stops_on_a_pipe(monkeypatch, tmp_path) -> None:
    import os
    import time

    read_end, write_end = os.pipe()
    fifo = tmp_path / "event3"
    os.mkfifo(fifo)
    captured: list[str] = []
    keys = EvdevHotkeyListener(captured.append, keyboards=lambda: [str(fifo)])
    monkeypatch.delenv("DISPLAY", raising=False)
    keys.start()
    writer = os.open(fifo, os.O_WRONLY)
    os.write(writer, raw(97, 1))
    time.sleep(0.4)
    os.write(writer, raw(97, 0))
    time.sleep(0.2)
    keys.stop()
    os.close(writer)
    os.close(read_end)
    os.close(write_end)
    assert captured == ["start", "stop"]
    assert not keys.running


# --- pasting on Wayland ---------------------------------------------------------------------


class FakeWayland:
    def __init__(self, targets, clipboard=("text", "before"), refuse=False):
        self.targets = list(targets)
        self.clipboard = clipboard
        self.pressed: list[str] = []
        self.sets: list[object] = []
        self.refuse = refuse
        self.nobody_asks = False

    def install(self, monkeypatch):
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        monkeypatch.setattr(injector, "IS_MACOS", False)
        monkeypatch.setattr(wayland, "active_target", self.active_target)
        monkeypatch.setattr(wayland, "press", self.press)
        monkeypatch.setattr(wayland, "clipboard_get", lambda every=True: self.clipboard)
        monkeypatch.setattr(wayland, "clipboard_set", self.set)
        monkeypatch.setattr(wayland, "clipboard_restore", self.restore)
        monkeypatch.setattr(wayland, "unasked", lambda _seconds: self.nobody_asks)
        monkeypatch.setattr(wayland, "unnamed_terminal_runs", lambda: False)
        monkeypatch.setattr(evdev_keys, "modifiers_up", lambda _seconds: True)
        monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
        return self

    def active_target(self):
        return self.targets.pop(0) if len(self.targets) > 1 else self.targets[0]

    def press(self, combo):
        if self.refuse:
            raise wayland.HelperError("Remote interaction was not allowed", "refused")
        self.pressed.append(combo)

    def set(self, text, *, temporary=False, probe=False):
        self.sets.append(text)
        self.marked = temporary
        self.clipboard = ("text", text)

    def restore(self, saved, expect=None):
        self.sets.append(("restored", saved))


def test_wayland_paste_uses_the_portal_and_restores_the_clipboard(monkeypatch) -> None:
    fake = FakeWayland(["wayland:7:gnome-text-editor"]).install(monkeypatch)
    pressed = injector.TextInjector().inject(
        "Hello", target_window_id="wayland:7:gnome-text-editor", submit=True
    )
    assert pressed is True
    assert fake.pressed == ["ctrl+v", "return"]
    assert fake.sets == ["Hello", ("restored", ("text", "before"))]


def test_wayland_terminals_paste_with_shift(monkeypatch) -> None:
    fake = FakeWayland(["wayland:9:kgx"]).install(monkeypatch)
    injector.TextInjector().inject("ls", target_window_id="wayland:9:kgx")
    assert fake.pressed == ["ctrl+shift+v"]


def test_wayland_paste_without_a_known_target_still_pastes(monkeypatch) -> None:
    fake = FakeWayland([None]).install(monkeypatch)
    injector.TextInjector().inject("Hi", target_window_id=None, submit=True)
    assert fake.pressed == ["ctrl+v", "return"]


def test_wayland_with_no_app_named_and_such_a_terminal_open_pastes_as_terminals_do(
    monkeypatch,
) -> None:
    fake = FakeWayland([None]).install(monkeypatch)
    monkeypatch.setattr(wayland, "unnamed_terminal_runs", lambda: True)
    injector.TextInjector().inject("One.\n\nTwo.", target_window_id=None)
    assert fake.pressed == ["ctrl+shift+v"]
    assert fake.sets[0] == "One.\n\nTwo."  # it may be a browser: its paragraphs stay
    # An app with a name is known not to be one.
    fake = FakeWayland(["wayland:7:gedit"]).install(monkeypatch)
    monkeypatch.setattr(wayland, "unnamed_terminal_runs", lambda: True)
    injector.TextInjector().inject("Hi", target_window_id="wayland:7:gedit")
    assert fake.pressed == ["ctrl+v"]


def test_wayland_text_no_app_asked_for_stays_on_the_clipboard_and_is_said(monkeypatch) -> None:
    fake = FakeWayland([None]).install(monkeypatch)
    fake.nobody_asks = True
    told: list[bool] = []
    injector.TextInjector(on_unasked=lambda _at, there: told.append(there)).inject("Hi")
    assert told == [True]
    assert fake.clipboard == ("text", "Hi") and fake.marked is False
    assert not any(isinstance(done, tuple) for done in fake.sets)  # nothing put back over it
    # And Return isn't pressed on whatever is in front instead.
    fake.pressed.clear()
    assert injector.TextInjector().inject("Hi", submit=True) is False
    assert fake.pressed == ["ctrl+v"]


def test_an_undo_where_a_terminal_may_be_in_front_is_left_to_the_user(monkeypatch) -> None:
    fake = FakeWayland([None]).install(monkeypatch)
    injector.TextInjector().undo()
    assert fake.pressed == ["ctrl+z"]
    monkeypatch.setattr(wayland, "unnamed_terminal_runs", lambda: True)
    with pytest.raises(injector.UndoByHand, match=r"a terminal.*press Ctrl\+Z yourself"):
        injector.TextInjector().undo()
    assert fake.pressed == ["ctrl+z"]


def test_an_undo_waits_for_the_keys_of_its_shortcut(monkeypatch) -> None:
    """With Shift of Ctrl+Shift+U still down, Ctrl+Z was Redo."""

    fake = FakeWayland(["wayland:7:gedit"]).install(monkeypatch)
    waits: list[float] = []
    monkeypatch.setattr(injector.time, "sleep", waits.append)
    monkeypatch.setattr(evdev_keys, "modifiers_up", lambda _seconds: False)
    with pytest.raises(injector.UndoByHand, match="still held"):
        injector.TextInjector().undo("wayland:7:gedit")
    assert fake.pressed == []
    monkeypatch.setattr(evdev_keys, "modifiers_up", lambda _seconds: None)  # can't be read
    injector.TextInjector().undo("wayland:7:gedit")
    assert waits == [injector.UNSEEN_KEYS_SECONDS] and fake.pressed == ["ctrl+z"]
    # And another app may have come to the front meanwhile.
    fake.targets = ["wayland:8:gimp"]
    with pytest.raises(injector.FocusChanged, match="not in front"):
        injector.TextInjector().undo("wayland:7:gedit")
    assert fake.pressed == ["ctrl+z"]


def test_modifiers_are_up_once_no_keyboard_holds_one(monkeypatch, tmp_path) -> None:
    one, two = tmp_path / "event1", tmp_path / "event2"
    one.touch()
    two.touch()
    both = [str(one), str(two)]
    held = iter([{42, 22}, set(), {22}, set()])  # Shift and U, then U alone
    monkeypatch.setattr(evdev_keys, "keys_down", lambda _fd: next(held))
    assert evdev_keys.modifiers_up(5, both) is True
    assert next(held, None) is None
    monkeypatch.setattr(evdev_keys, "keys_down", lambda _fd: {125})
    assert evdev_keys.modifiers_up(0, both) is False
    monkeypatch.setattr(evdev_keys, "keys_down", lambda _fd: None)
    assert evdev_keys.modifiers_up(5, both) is None
    assert evdev_keys.modifiers_up(5, []) is None
    names = {evdev_keys.KERNEL_KEY_NAMES[code] for code in evdev_keys.MODIFIER_CODES}
    sides = ("Control", "Shift", "Alt", "Super")
    assert names == {f"{key}_{side}" for key in sides for side in "LR"}


def test_terminals_without_accessibility_are_found_by_their_processes(tmp_path) -> None:
    for pid, name in (("12", "bash"), ("13", "gnome-terminal-")):
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "comm").write_text(f"{name}\n")
    assert wayland.unnamed_terminal_runs(tmp_path) is False
    (tmp_path / "14").mkdir()
    (tmp_path / "14" / "comm").write_text("kitty\n")
    assert wayland.unnamed_terminal_runs(tmp_path) is True


def test_helper_knows_whether_an_app_asked_since_the_paste_key(monkeypatch) -> None:
    monkeypatch.setattr(wayland_helper.time, "sleep", lambda _s: None)
    portal = wayland_helper.Portal.__new__(wayland_helper.Portal)
    portal.session, portal.clipboard, portal.own = "/session", True, True
    portal.offer, portal.generation, portal.asked, portal.asked_at_paste = {}, 1, 0, None
    portal.asked_at_offer = 0
    portal.served = threading.Event()
    portal.served.wait = lambda _seconds: None
    monkeypatch.setattr(portal, "_call", lambda *_args: None)
    monkeypatch.setattr(wayland_helper, "_string_list", list)
    monkeypatch.setattr(portal, "_again", lambda work: work())
    monkeypatch.setattr(portal, "_keycode", lambda _name: None)
    monkeypatch.setattr(portal, "_send", lambda *_args: None)
    monkeypatch.setattr(portal, "_write", lambda *_args: None)

    def asked():
        return wayland_helper.handle(portal, SimpleNamespace(), {"op": "asked"})["asked"]

    def transfer():
        params = SimpleNamespace(unpack=lambda: ("/session", "text/plain", 1))
        portal._on_transfer(None, None, None, None, None, params, None)

    assert asked() is None  # nothing pasted yet
    transfer()  # GNOME's own copy of a new clipboard
    portal.keys("ctrl+v")
    assert asked() is False
    portal.keys("return")
    transfer()
    assert asked() is True
    # A program that reads every copy as it is made may paste what it has, and ask no more.
    portal.set_clipboard({"text/plain": b"Hi"})
    transfer()
    transfer()
    portal.keys("ctrl+v")
    assert asked() is None
    portal.set_clipboard({"text/plain": b"Hi"})
    transfer()
    portal.keys("ctrl+v")
    assert asked() is False
    portal.own = False  # something else was copied before any app had asked: it pasted that
    assert asked() is False
    portal.keys("ctrl+v")  # not this one's text (it is xclip's): nothing is known
    assert asked() is None


class HintPortal:
    """The desktop portal's clipboard, as the helper sees it."""

    def __init__(self, takes_the_mark: bool = True) -> None:
        self.offer: dict[str, bytes] = {"text/plain;charset=utf-8": b"before"}
        self.own, self.takes_the_mark = False, takes_the_mark
        self.offers: list[dict[str, bytes]] = []

    def paste_asked(self) -> bool:
        return True

    def set_clipboard(self, offer) -> None:
        if not self.takes_the_mark and "x-kde-passwordManagerHint" in offer:
            raise wayland_helper.PortalError("Invalid type")
        self.offer, self.own = dict(offer), True
        self.offers.append(self.offer)

    def get_clipboard_all(self):
        return dict(self.offer)


@pytest.mark.parametrize("takes_the_mark", [True, False])
def test_a_dictation_passing_through_is_marked_for_clipboard_managers(
    monkeypatch, takes_the_mark
) -> None:
    fake = FakeWayland(["wayland:7:gedit"])
    real = (wayland.clipboard_get, wayland.clipboard_set, wayland.clipboard_restore)
    fake.install(monkeypatch)
    for name, function in zip(
        ("clipboard_get", "clipboard_set", "clipboard_restore"), real, strict=True
    ):
        monkeypatch.setattr(wayland, name, function)
    monkeypatch.delenv("DISPLAY", raising=False)
    portal = HintPortal(takes_the_mark)

    class Helper:
        def request(self, op, timeout=None, **fields):
            reply = wayland_helper.handle(portal, SimpleNamespace(), {"op": op, **fields})
            if not reply.get("ok"):
                raise wayland.HelperError(reply["error"], reply["kind"])
            return reply

    monkeypatch.setattr(wayland, "helper", lambda: Helper())
    injector.TextInjector().inject("On my way.", target_window_id="wayland:7:gedit")
    dictated, back = portal.offers
    assert dictated["text/plain"] == b"On my way."
    assert dictated.get("x-kde-passwordManagerHint") == (b"secret" if takes_the_mark else None)
    # The user's own copy comes back over it, and without the mark.
    assert back["text/plain"] == b"before" and "x-kde-passwordManagerHint" not in back

    # Copied on purpose: an ordinary copy, for the clipboard's history too.
    injector.TextInjector().inject("Keep this", paste=False)
    assert "x-kde-passwordManagerHint" not in portal.offers[-1]


def test_wayland_focus_change_blocks_return_and_commands(monkeypatch) -> None:
    fake = FakeWayland(["wayland:8:firefox"]).install(monkeypatch)
    assert (
        injector.TextInjector().inject("Hi", target_window_id="wayland:7:gedit", submit=True)
        is False
    )
    assert fake.pressed == ["ctrl+v"]
    fake = FakeWayland(["wayland:8:firefox"]).install(monkeypatch)
    with pytest.raises(injector.FocusChanged):
        injector.TextInjector().inject("Hi", target_window_id="wayland:7:gedit", same_target=True)
    # Left on the clipboard, the second time as a copy like any other.
    assert fake.pressed == [] and fake.sets == ["Hi", "Hi"] and fake.marked is False


def test_wayland_refusal_leaves_the_text_on_the_clipboard(monkeypatch) -> None:
    fake = FakeWayland(["wayland:7:gedit"], refuse=True).install(monkeypatch)
    with pytest.raises(injector.PasteNotAllowed, match="on the clipboard"):
        injector.TextInjector().inject("Hi", target_window_id="wayland:7:gedit")
    assert fake.sets == ["Hi", "Hi"] and fake.marked is False  # not restored over, nor marked


def test_wayland_copy_only_does_not_press(monkeypatch) -> None:
    fake = FakeWayland(["wayland:7:gedit"]).install(monkeypatch)
    injector.TextInjector().inject("Hi", paste=False)
    assert fake.pressed == [] and fake.sets == ["Hi"]


def test_wayland_undo_and_selection(monkeypatch) -> None:
    fake = FakeWayland(["wayland:7:gedit"]).install(monkeypatch)
    injector.TextInjector().undo()
    assert fake.pressed == ["ctrl+z"]

    def copy(combo):
        fake.pressed.append(combo)
        fake.clipboard = ("text", "the selection")

    monkeypatch.setattr(wayland, "press", copy)
    assert injector.TextInjector().copy_selection() == "the selection"
    assert fake.pressed[-1] == "ctrl+c"
    fake = FakeWayland(["wayland:9:gnome-terminal-server"]).install(monkeypatch)
    with pytest.raises(injector.InjectionError, match="terminal"):
        injector.TextInjector().undo()
    # No app named, and foot is open: Ctrl+C would interrupt what runs there.
    fake = FakeWayland([None]).install(monkeypatch)
    monkeypatch.setattr(wayland, "press", copy)
    monkeypatch.setattr(wayland, "unnamed_terminal_runs", lambda: True)
    assert injector.TextInjector().copy_selection() == "the selection"
    assert fake.pressed == ["ctrl+insert"]


def test_wayland_clipboard_falls_back_to_xclip_through_xwayland(monkeypatch) -> None:
    commands = []

    class Broken:
        def request(self, op, **_fields):
            raise wayland.HelperError("not shared")

    monkeypatch.setattr(wayland, "helper", lambda: Broken())
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(wayland.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        injector,
        "_run",
        lambda command, input_text=None: (
            commands.append(command) or SimpleNamespace(returncode=0, stdout="", stderr="")
        ),
    )
    wayland.clipboard_set("Hi")
    assert commands == [["xclip", "-selection", "clipboard", "-in"]]
    monkeypatch.delenv("DISPLAY")
    with pytest.raises(wayland.HelperError):
        wayland.clipboard_set("Hi")


def test_a_desktop_that_cannot_paste_gets_the_text_on_its_own_clipboard(
    monkeypatch, tmp_path
) -> None:
    portal = wayland_helper.Portal.__new__(wayland_helper.Portal)
    portal.session = portal.stopped = None
    portal.lock = threading.Lock()
    tries = []

    def missing(method, *_args):
        tries.append(method)
        raise wayland_helper.PortalError(
            "GDBus.Error:org.freedesktop.DBus.Error.UnknownMethod: No such interface"
        )

    monkeypatch.setattr(portal, "_request", missing)
    monkeypatch.setitem(sys.modules, "gi", SimpleNamespace())
    variant = SimpleNamespace(GLib=SimpleNamespace(Variant=lambda *args: args))
    monkeypatch.setitem(sys.modules, "gi.repository", variant)
    portal.counter = 0

    class Helper:
        def request(self, op, timeout=None, **fields):
            reply = wayland_helper.handle(portal, SimpleNamespace(), {"op": op, **fields})
            if not reply["ok"]:
                raise wayland.HelperError(reply["error"], reply["kind"])
            return reply

    monkeypatch.setattr(wayland, "helper", lambda: Helper())
    with pytest.raises(injector.PasteNotAllowed, match="on the clipboard: paste it") as said:
        injector._wayland_press("ctrl+v")
    assert "DBus" not in str(said.value)
    assert tries == ["CreateSession"]  # no second try, which would hold every dictation up
    copied = tmp_path / "copied"
    (tmp_path / "wl-copy").write_text(f"#!/bin/sh\ncat >'{copied}'\n")
    (tmp_path / "wl-copy").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    wayland.clipboard_set("Grüße")
    assert copied.read_text(encoding="utf-8") == "Grüße"
    # A selection can't be copied there, and what the user copied isn't given up for trying.
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "active_target", lambda: None)
    monkeypatch.setattr(injector, "_wayland_saved", lambda every=True: ("text", "Grüße"))
    assert injector.TextInjector().copy_selection() is None
    assert copied.read_text(encoding="utf-8") == "Grüße"
    monkeypatch.setattr(wayland, "helper_loads", lambda python=None: True)
    monkeypatch.setattr(wayland, "desktop_can_paste", lambda: False)
    checks, advice = wayland.doctor_checks(hold_hotkey=False)
    assert checks["paste: the desktop's RemoteDesktop portal"] is False
    assert not any("GNOME asks once" in line for line in advice)


# --- the daemon -----------------------------------------------------------------------------


def test_daemon_uses_the_keyboards_on_wayland(monkeypatch) -> None:
    from talkies.daemon import Daemon

    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: ["/dev/input/event3"])
    service = SimpleNamespace(config=Config(), begin=lambda _r: None)
    made = Daemon(service=service)._create_hotkey_listener()
    assert isinstance(made, EvdevHotkeyListener)
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: [])
    assert Daemon(service=service)._create_hotkey_listener() is None


def test_daemon_keeps_xinput_on_x11(monkeypatch) -> None:
    from talkies.daemon import Daemon
    from talkies.hotkeys import XInputHotkeyListener

    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":1")
    service = SimpleNamespace(config=Config(), begin=lambda _r: None)
    assert isinstance(Daemon(service=service)._create_hotkey_listener(), XInputHotkeyListener)


def test_doctor_checks_on_wayland(monkeypatch) -> None:
    monkeypatch.setattr(evdev_keys, "find_keyboards", lambda: ["/dev/input/event3"])
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: [])
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: False)
    monkeypatch.setattr(wayland, "helper_loads", lambda python=None: True)
    monkeypatch.setattr(wayland, "desktop_can_paste", lambda: True)
    checks, advice = wayland.doctor_checks()
    assert not any(name.startswith("hold key") for name in checks)  # optional: advice
    assert checks["paste: Wayland helper (python3-gi)"] is True
    assert "paste: allowed in GNOME's dialog" not in checks  # advice, not a failure
    assert any("sudo usermod -aG input $USER" in line for line in advice)
    assert any(
        "GNOME asks once" in line and "talkies restart asks again" in line for line in advice
    )
    # Share can't be chosen before that switch is on.
    assert any("GNOME asks once" in line and "Turn on Allow Remote" in line for line in advice)
    wayland.token_path().parent.mkdir(parents=True, exist_ok=True)
    wayland.token_path().write_text("token")
    assert not any("GNOME asks once" in line for line in wayland.doctor_checks()[1])


def test_doctor_says_which_session_and_what_is_missing(monkeypatch, capsys) -> None:
    from talkies import cli

    reports = []
    monkeypatch.setattr(cli, "_doctor_report", lambda config, checks: reports.append(checks) or 0)
    monkeypatch.setattr(
        wayland, "doctor_checks", lambda hold=True: ({"hold key": False}, ["Run the command"])
    )
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    cli.doctor()
    out = capsys.readouterr().out
    assert "Session: Wayland" in out and "Run the command" in out
    assert reports[-1]["hold key"] is False and "xdotool" not in reports[-1]
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":1")
    cli.doctor()
    assert "Session: X11" in capsys.readouterr().out
    assert "xdotool" in reports[-1] and "X11 session" in reports[-1]


def test_doctor_names_the_packages_of_the_programs_it_misses(monkeypatch, capsys) -> None:
    """A cross beside "xprop" or "pactl" names no package anybody could install."""

    from talkies import cli

    monkeypatch.setattr(cli, "_doctor_report", lambda config, checks: 0)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":1")
    missing = {"xprop", "pactl"}
    monkeypatch.setattr(cli.shutil, "which", lambda name: None if name in missing else name)
    cli.doctor()
    assert "sudo apt install pulseaudio-utils x11-utils" in capsys.readouterr().out
    missing.clear()
    cli.doctor()
    assert "apt install" not in capsys.readouterr().out


def test_helper_reads_gnomes_wrapped_mime_types() -> None:
    assert wayland_helper.mime_types((["text/plain;charset=utf-8", "TEXT"],)) == [
        "text/plain;charset=utf-8",
        "TEXT",
    ]
    assert wayland_helper.mime_types(["image/png"]) == ["image/png"]
    assert wayland_helper.mime_types(None) == []


def test_settings_say_why_the_hold_key_is_off_on_wayland(monkeypatch) -> None:
    from talkies.daemon import TalkiesService

    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: False)
    fake = SimpleNamespace(config=Config(), hotkeys=None)
    info = TalkiesService.hotkey_info(fake)
    assert info["session"] == "wayland" and info["available"] is False
    assert "sudo usermod -aG input $USER" in info["recommendation_reason"]
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    info = TalkiesService.hotkey_info(fake)
    assert info["recommendation_reason"] == "The hold key is off, so Talkies can’t detect a key."


SLOW_HELPER = """
import json, sys, threading, time
def answer(request):
    if request["op"] == "start":
        time.sleep(1.5)  # GNOME's dialog, waiting for the user
    print(json.dumps({"ok": True, "op": request["op"], "id": request["id"]}), flush=True)
for line in sys.stdin:
    threading.Thread(target=answer, args=(json.loads(line),)).start()
"""


def test_a_quick_request_does_not_wait_behind_the_dialog(tmp_path: Path) -> None:
    import threading
    import time

    script = tmp_path / "helper.py"
    script.write_text(SLOW_HELPER)
    client = wayland.Helper(python=sys.executable, script=script)
    try:
        started = threading.Thread(target=client.request, args=("start",))
        started.start()
        time.sleep(0.2)
        began = time.monotonic()
        assert client.request("focused")["op"] == "focused"
        assert time.monotonic() - began < 1.0
        with pytest.raises(wayland.HelperError, match="in time"):
            client.request("start", timeout=0.2)
        started.join()
    finally:
        client.close()


def test_wayland_unknown_app_after_a_known_one_is_not_trusted(monkeypatch) -> None:
    fake = FakeWayland([None]).install(monkeypatch)
    typed = injector.TextInjector()
    assert typed.inject("Hi", target_window_id="wayland:7:gedit", submit=True) is False
    assert fake.pressed == ["ctrl+v"]  # pasted where the focus is, but no Return
    fake = FakeWayland([None]).install(monkeypatch)
    with pytest.raises(injector.FocusChanged):
        injector.TextInjector().inject("Hi", target_window_id="wayland:7:gedit", same_target=True)
    assert fake.pressed == []


def test_xwayland_terminals_copy_and_undo_safely(monkeypatch) -> None:
    fake = FakeWayland(["4242"]).install(monkeypatch)  # an X window id, through Xwayland
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+shift+v")
    with pytest.raises(injector.InjectionError, match="terminal"):
        injector.TextInjector().undo()
    injector.TextInjector().copy_selection()
    assert fake.pressed == ["ctrl+shift+c"]


def test_helper_pipes_give_up_on_a_stalled_app(monkeypatch) -> None:
    import os

    monkeypatch.setattr(wayland_helper, "PIPE_TIMEOUT_SECONDS", 0.2)
    read_end, write_end = os.pipe()
    os.write(write_end, b"half an ima")
    assert wayland_helper._read_all(read_end) is None  # no EOF: not a whole copy
    os.close(write_end)
    read_end, write_end = os.pipe()
    os.write(write_end, b"whole")
    os.close(write_end)
    assert wayland_helper._read_all(read_end) == b"whole"
    read_end, write_end = os.pipe()
    assert wayland_helper._write_all(write_end, b"x" * 1_000_000) is False  # nobody reads
    os.close(read_end)


def test_late_helper_exit_preserves_replacement_requests(monkeypatch) -> None:
    """An old reader can observe EOF just after a replacement accepts its first request."""
    import json

    client = wayland.Helper()
    old = SimpleNamespace(stdout=[], poll=lambda: 1)
    client.process = old
    writes = []
    new = SimpleNamespace(stdin=SimpleNamespace(write=writes.append, flush=lambda: None))
    monkeypatch.setattr(client, "_spawn", lambda: new)

    class Waiting:
        def wait(self, timeout):
            client._read(old)
            assert client.process is new
            ident = json.loads(writes[0])["id"]
            new.stdout = [json.dumps({"id": ident, "ok": True})]
            client._read(new)
            return True

        def set(self):
            pass

    monkeypatch.setattr(wayland, "threading", SimpleNamespace(Event=Waiting))
    assert client.request("ping")["ok"]
    assert not client.pending
