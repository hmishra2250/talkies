"""The X11 listener against a real X server of its own (Xvfb, no screen): the mouse's side button,
a release hidden by an app that grabs the keyboard, xinput started again. Skipped without Xvfb,
xinput and xdotool; the user's own display is never touched."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

import pytest

from talkies.hotkeys import KEY_PRESS, KEY_RELEASE, KeyEvent, XInputHotkeyListener

NEEDS = ("Xvfb", "xinput", "xdotool", "xmodmap", "xev")
with_x = pytest.mark.skipif(
    not all(shutil.which(name) for name in NEEDS), reason=f"needs {', '.join(NEEDS)}"
)


def eventually(true, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.01)
    return bool(true())


@pytest.fixture(scope="module")
def server():
    read, write = os.pipe()
    process = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "640x480x24", "-nolisten", "tcp"],
        pass_fds=(write,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(write)
    number = os.read(read, 32).decode().strip()
    os.close(read)
    assert number, "Xvfb did not start"
    yield f":{number}"
    process.terminate()
    process.wait(timeout=5)


@pytest.fixture
def display(server, monkeypatch):
    monkeypatch.setenv("DISPLAY", server)
    return server


@pytest.fixture
def listen(display):
    started = []

    def start(**options):
        said: list[str] = []
        listener = XInputHotkeyListener(said.append, **options)
        listener.start()
        started.append(listener)
        assert eventually(lambda: listener.running)
        time.sleep(0.2)
        return listener, said

    yield start
    for listener in started:
        listener.stop()


def do(*args: str) -> None:
    subprocess.run(["xdotool", *args], check=True, timeout=5)


@with_x
def test_the_hold_key_is_heard(listen) -> None:
    _listener, said = listen()
    do("keydown", "Control_R")
    assert eventually(lambda: said == ["start"])
    do("keyup", "Control_R")
    assert eventually(lambda: said == ["start", "stop"])


@with_x
def test_the_side_button_talks_and_no_window_gets_it(listen, display) -> None:
    _listener, said = listen(talk_button="back")
    window = subprocess.Popen(
        ["xev", "-event", "button", "-geometry", "640x480+0+0"], stdout=subprocess.PIPE
    )
    try:
        time.sleep(0.5)
        do("mousemove", "300", "200")
        do("mousedown", "8")
        assert eventually(lambda: said == ["start"])
        do("mouseup", "8")
        assert eventually(lambda: said == ["start", "stop"])
        do("click", "9")  # the other side button is still the apps'
        time.sleep(0.3)
    finally:
        window.terminate()
        seen = window.communicate(timeout=5)[0].decode()
    assert re.findall(r"ButtonPress event.*?button (\d+)", seen, re.S) == ["9"]


@with_x
def test_the_side_button_is_given_back_when_the_setting_is_turned_off(listen) -> None:
    from talkies.x11_keys import XKeys

    listener, _said = listen(talk_button="back")
    other = XKeys.open()
    assert other is not None
    assert not other.take_button(8)  # and being refused ends nothing
    listener.set_talk_button("off")
    assert eventually(lambda: other.take_button(8))
    other.close()


@with_x
def test_a_button_another_program_has_is_said(display) -> None:
    from talkies.x11_keys import XKeys

    other = XKeys.open()
    assert other is not None and other.take_button(9)
    told: list[str] = []
    listener = XInputHotkeyListener(lambda _command: None, talk_button="forward")
    listener.trouble = told.append
    listener.start()
    try:
        assert eventually(lambda: told)
        assert "Another program" in told[0]
    finally:
        listener.stop()
        other.close()


@with_x
def test_a_release_an_app_hides_ends_the_recording(listen) -> None:
    listener, said = listen()
    do("keydown", "Control_R")
    assert eventually(lambda: said == ["start"])
    os.kill(listener._process.pid, 19)  # xinput says nothing for a while, as under a grab
    try:
        do("keyup", "Control_R")
        assert eventually(lambda: said == ["start", "stop"])
    finally:
        os.kill(listener._process.pid, 18)


@with_x
def test_xinput_is_started_again(listen, monkeypatch) -> None:
    monkeypatch.setattr(XInputHotkeyListener, "RETRY_SECONDS", (0.1, 1.0))
    listener, said = listen()
    told: list[str] = []
    listener.trouble = told.append
    do("keydown", "Control_R")
    assert eventually(lambda: said == ["start"])
    first = listener._process.pid
    listener._process.kill()
    assert eventually(lambda: said == ["start", "stop"])  # nobody would hear the release
    assert eventually(lambda: listener.running and listener._process.pid != first)
    assert len(told) == 1 and "trying again" in told[0]
    do("keyup", "Control_R")
    time.sleep(0.3)
    do("keydown", "Control_R")
    assert eventually(lambda: said == ["start", "stop", "start"])
    do("keyup", "Control_R")


# ---- without an X server ---------------------------------------------------------------------


def test_a_keyboard_another_program_has_is_told_once(tmp_path, monkeypatch, caplog) -> None:
    # xinput lists the devices, then fails. Each try used to say the keys were heard again.
    tries = tmp_path / "tries"
    script = tmp_path / "xinput"
    script.write_text(
        f"#!/bin/sh\necho x >> {tries}\necho 'Virtual core pointer'\n"
        "echo 'X Error of failed request:  BadAccess' >&2\nexit 1\n"
    )
    script.chmod(0o755)
    monkeypatch.setattr(XInputHotkeyListener, "RETRY_SECONDS", (0.05, 0.05))
    listener = XInputHotkeyListener(lambda _command: None, xinput_command=(str(script),))
    told: list[str] = []
    listener.trouble = told.append
    with caplog.at_level("WARNING", logger="talkies"):
        listener.start()
        try:
            assert eventually(lambda: tries.exists() and tries.read_text().count("x") >= 4)
            assert not listener.running
        finally:
            listener.stop()
    assert len(told) == 1 and "another Talkies" in told[0]
    assert sum("xinput ended" in record.getMessage() for record in caplog.records) == 1


class Server:
    """What XKeys says, for the listener's own part."""

    def __init__(self) -> None:
        self.held: set[int] = set()
        self.moves: list[tuple[str, int]] = []

    def button_moves(self):
        moves, self.moves = self.moves, []
        return moves

    def down(self, keycode: int) -> bool:
        return keycode in self.held


def test_keys_the_server_says_are_up_are_let_go() -> None:
    from talkies.held_keys import HoldWatch

    said: list[str] = []
    listener = XInputHotkeyListener(said.append, hold_key="Control_R")
    listener._server = server = Server()
    watch = HoldWatch(server.down)
    now = time.monotonic()
    server.held = {105}
    listener._handle_event(KeyEvent(KEY_PRESS, "Control_R", now - 1, 105))
    listener._tick()
    listener._release_unheard(watch)
    assert said == ["start"]
    server.held = set()
    listener._release_unheard(watch)
    listener._release_unheard(watch)
    assert said == ["start", "stop"]


def test_a_release_hidden_after_a_shortcut_does_not_cost_the_next_dictation() -> None:
    """Ctrl+Alt+Left: the window manager grabs the keyboard, and Ctrl is let go unheard."""

    from talkies.held_keys import HoldWatch

    said: list[str] = []
    listener = XInputHotkeyListener(said.append, hold_key="Control_R")
    listener._server = server = Server()
    watch = HoldWatch(server.down)
    now = time.monotonic()
    server.held = {105, 64}
    for key, code in (("Control_R", 105), ("Alt_L", 64)):
        listener._handle_event(KeyEvent(KEY_PRESS, key, now - 60, code))
        listener._release_unheard(watch)
    server.held = set()
    for _ in range(3):
        listener._release_unheard(watch)
        listener._tick()
    assert said == [] and not listener.machine.holds_modifier  # nor does a paste wait for it
    server.held = {105}
    listener._handle_event(KeyEvent(KEY_PRESS, "Control_R", now - 1, 105))
    listener._tick()
    assert said == ["start"]


def test_the_taken_button_is_the_talk_key() -> None:
    said: list[str] = []
    listener = XInputHotkeyListener(said.append, talk_button="forward")
    listener._server, listener._taken = Server(), "Mouse_Forward"
    listener._server.moves = [(KEY_PRESS, 9)]
    listener._hear_button()
    listener._emit(listener.machine.tick(time.monotonic() + 1))
    listener._server.moves = [(KEY_RELEASE, 9)]
    listener._hear_button()
    assert said == ["start", "stop"]


def test_a_missing_xinput_is_not_tried_again() -> None:
    listener = XInputHotkeyListener(lambda _command: None, xinput_command=("no-such-program",))
    listener.start()
    assert eventually(lambda: not listener._thread.is_alive())
    assert not listener.running
