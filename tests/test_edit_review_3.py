"""The fourth review of edit targeting: each finding as a test (everything faked, as in
test_edit_targeting.py: no real clipboard, keyboard or accessibility)."""

from __future__ import annotations

import subprocess
import types

import pytest
from test_ai_editing import _local
from test_clipboard_restore import RICH, _mac_board, _wayland
from test_edit_targeting import AtspiWorld, AXWorld, X11World, _mac
from test_injector import _FakeItem
from test_service import service

from talkies import injector, macos, wayland

PLAIN = "public.utf8-plain-text"


def ok(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")


def test_x11_command_mode_sends_nothing_copied_from_a_field_visited_meanwhile(
    tmp_path, monkeypatch
) -> None:
    # The keyboard goes to field B before Ctrl+C and is back in A by the time Talkies looks
    # again: B's words were copied, and must not reach the model.
    instance = service(tmp_path, monkeypatch)
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    atspi = AtspiWorld(":1.40/win/1", ":1.40/text/A", (10, 7)).install(monkeypatch)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "gedit")
    instance.injector = injector.TextInjector(restore_delay_ms=0)
    real = x11.run
    state = {"keyed": False}

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"] and command[-1] in ("ctrl+c", "ctrl+shift+c"):
            x11.clipboard = {"UTF8_STRING": b"words in field B"}
            atspi.move(":1.40/win/1", ":1.40/text/A", (10, 7))  # back in A
            state["keyed"] = True
            return ok()
        if command[-1] == "-in" and not state["keyed"]:
            atspi.move(":1.40/win/1", ":1.40/text/B", (10, 7))  # in B as Ctrl+C is sent
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    asked = _local(monkeypatch, "Formal.")
    instance.transcriber.transcribe = lambda _path: ("make it formal", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert asked == [] and done["ok"] is False
    assert "ctrl+v" not in x11.keys


def test_x11_selection_read_leaves_a_screenshot_copied_meanwhile(monkeypatch) -> None:
    # Ctrl+C copies no text; a screenshot is copied while Talkies waits: it stays.
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    real = x11.run
    polls = {"keyed": False, "reads": 0}

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            polls["keyed"] = True
            return ok()  # nothing selected: nothing copied
        if polls["keyed"] and command[-1] == "-o" and "-t" not in command:
            polls["reads"] += 1
            if polls["reads"] == 2:
                x11.clipboard = {"image/png": b"\x89PNG screenshot"}
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    assert injector.TextInjector().copy_selection() is None
    assert x11.clipboard == {"image/png": b"\x89PNG screenshot"}


def test_x11_text_copied_as_the_selection_read_finishes_is_kept(monkeypatch) -> None:
    # The user copies new text just after Talkies' last look at the targets: the old text
    # must not be written over it.
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    real = x11.run
    seen = {"picked": 0, "fired": False}

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            x11.clipboard = {"UTF8_STRING": b"picked"}
            return ok()
        answer = real(command, input_text=input_text)
        if command[-1] == "-o" and "-t" not in command and answer.stdout == "picked":
            seen["picked"] += 1
        if command[-3:] == ["-t", "TARGETS", "-o"] and seen["picked"] >= 2 and not seen["fired"]:
            seen["fired"] = True
            x11.clipboard = {"UTF8_STRING": b"the user's new copy"}
        return answer

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    injector.TextInjector().copy_selection()
    assert x11.clipboard == {"UTF8_STRING": b"the user's new copy"}


def test_a_rich_x11_selection_without_the_gtk_helper_still_puts_back_the_text(
    monkeypatch,
) -> None:
    before = {"UTF8_STRING": b"older copy", "text/html": b"<b>older copy</b>"}
    x11 = X11World(clipboard=before).install(monkeypatch)
    real = x11.run

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            x11.clipboard = {"UTF8_STRING": b"picked", "text/html": b"<i>picked</i>"}
            return ok()
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "_own_clipboard", lambda *_a, **_k: False)  # no GTK 4
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    assert injector.TextInjector().copy_selection() == "picked"
    assert x11.text() == b"older copy"


class PlainAndHtmlOwner(X11World):
    """Offers text/plain and text/html, refuses xclip's default text, and times out on its
    text/plain."""

    def text(self) -> bytes | None:
        return self.clipboard.get("UTF8_STRING")

    def run_bytes(self, command, *, data=None):
        if data is None and command[command.index("-t") + 1] == "text/plain":
            return None  # timed out
        return super().run_bytes(command, data=data)


def test_an_x11_text_type_that_times_out_stops_the_paste(monkeypatch) -> None:
    held = {"text/plain": b"plan", "text/html": b"<b>plan</b>"}
    x11 = PlainAndHtmlOwner(clipboard=held).install(monkeypatch)
    with pytest.raises(injector.InjectionError, match="clipboard"):
        injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.keys == [] and x11.clipboard == held


def test_a_mac_paste_is_not_sent_after_focus_moves_during_the_clipboard_check(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    _local(monkeypatch, "Formal.")
    board = seen["board"]
    calls = {"after_copy": 0}
    count = type(board).changeCount

    def change_count(self):
        if seen["clipboard"]:
            calls["after_copy"] += 1
            if calls["after_copy"] == 2:  # the check just before Command+V
                world.move("B", 2, "B-body", (10, 7))
        return count(self)

    monkeypatch.setattr(type(board), "changeCount", change_count)
    instance.handle({"command": "transform", "name": "Make it formal"})
    assert seen["pastes"] == 0


def test_a_mac_paste_that_focus_left_during_is_reported_and_kept(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    world = AXWorld("A", 1, "A-body", (10, 7))
    world.install(monkeypatch)
    paste = macos.send_paste

    def moved_as_it_pasted() -> None:
        paste()
        world.move("B", 2, "B-body", (10, 7))

    monkeypatch.setattr(macos, "send_paste", moved_as_it_pasted)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    paster = injector.TextInjector()
    start = paster.capture_destination("42")
    with pytest.raises(injector.InjectionError, match="may have gone"):
        paster.inject("hello there", target_window_id="42", same_target=True, destination=start)
    assert seen["pastes"] == 1
    assert [item.kinds for item in board.items] == [{PLAIN: b"hello there"}]  # not restored


# --- the fifth review (high severity) ----------------------------------------------------------


def test_x11_text_copied_as_talkies_writes_is_neither_pasted_nor_erased(monkeypatch) -> None:
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    real = x11.run

    def run(command, *, input_text=None):
        answer = real(command, input_text=input_text)
        if command[-1] == "-in" and input_text == "hello there":
            x11.clipboard = {"UTF8_STRING": b"a private copy"}  # another app, right after
        return answer

    monkeypatch.setattr(injector, "_run", run)
    with pytest.raises(injector.InjectionError):
        injector.TextInjector().inject("hello there", target_window_id="10")
    assert "ctrl+v" not in x11.keys
    assert x11.clipboard == {"UTF8_STRING": b"a private copy"}


def _copied_meanwhile(board) -> None:
    board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
    board.count += 1


def test_a_mac_copy_made_during_the_last_field_check_is_not_pasted(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    AXWorld("A", 1, "A-body", (10, 7)).install(monkeypatch)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    paster = injector.TextInjector()
    start = paster.capture_destination("42")
    confirm = injector.TextInjector.confirm_destination

    def check(self, where, **kw):
        if board.items and board.items[0].kinds.get(PLAIN) == b"hello there":
            _copied_meanwhile(board)
        return confirm(self, where, **kw)

    monkeypatch.setattr(injector.TextInjector, "confirm_destination", check)
    with pytest.raises(injector.InjectionError):
        paster.inject("hello there", target_window_id="42", same_target=True, destination=start)
    assert seen["pastes"] == 0
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def _mac_copier(monkeypatch, board, after_copy) -> None:
    def copy() -> None:
        after_copy()
        board.count += 1

    monkeypatch.setattr(injector, "_post_mac_copy", copy)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)


def test_a_mac_copy_made_during_the_check_after_reading_the_selection_is_kept(
    monkeypatch,
) -> None:
    board, _seen = _mac_board(monkeypatch, RICH)
    AXWorld("A", 1, "A-body", (10, 7)).install(monkeypatch)
    _mac_copier(monkeypatch, board, lambda: setattr(board, "items", [_FakeItem({PLAIN: "picked"})]))
    paster = injector.TextInjector()
    start = paster.capture_destination("42")
    calls = {"n": 0}
    confirm = injector.TextInjector.confirm_destination

    def check(self, where, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # the check right after the copy
            _copied_meanwhile(board)
        return confirm(self, where, **kw)

    monkeypatch.setattr(injector.TextInjector, "confirm_destination", check)
    paster.copy_selection(start)
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def test_a_mac_selection_read_that_copies_an_image_leaves_it(monkeypatch) -> None:
    # As on Linux: an image can't be told from a screenshot copied meanwhile.
    board, _seen = _mac_board(monkeypatch, RICH)
    picture = {"public.png": b"\x89PNG"}
    _mac_copier(monkeypatch, board, lambda: setattr(board, "items", [_FakeItem(picture)]))
    assert injector.TextInjector().copy_selection() is None
    assert [item.kinds for item in board.items] == [picture]


def test_a_wayland_helper_that_stops_during_the_snapshot_stops_the_paste(monkeypatch) -> None:
    fake = _wayland(monkeypatch, {"image/png": b"\x89PNG screenshot"})
    request = fake.request

    def stopped(op, timeout=None, **fields):
        if op == "get_clipboard" and fields.get("all"):
            raise wayland.HelperError("The Wayland helper stopped", "unavailable")
        return request(op, timeout=timeout, **fields)

    fake.request = stopped
    with pytest.raises(injector.InjectionError, match="clipboard"):
        injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.pressed == [] and fake.held == {"image/png": b"\x89PNG screenshot"}


def test_a_wayland_screenshot_copied_just_before_the_restore_is_kept(monkeypatch) -> None:
    fake = _wayland(monkeypatch, {"text/plain;charset=utf-8": b"before"})
    request = fake.request

    def screenshot_first(op, timeout=None, **fields):
        restoring = op == "set_clipboard" and fields.get("text") == "before"
        if restoring:
            fake.held = {"image/png": b"\x89PNG screenshot"}  # between the check and the write
        return request(op, timeout=timeout, **fields)

    fake.request = screenshot_first
    injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.held == {"image/png": b"\x89PNG screenshot"}


def test_the_wayland_helper_writes_only_over_what_was_expected() -> None:
    from talkies import wayland_helper

    class Portal:
        own = False
        offered = None

        def get_clipboard_all(self):
            return {"image/png": b"\x89PNG screenshot"}

        def set_clipboard(self, offer) -> None:
            self.offered = offer

    portal = Portal()
    focus = types.SimpleNamespace()
    reply = wayland_helper.handle(
        portal, focus, {"op": "set_clipboard", "text": "before", "expect": {"text": "hello there"}}
    )
    assert reply["ok"] is False and reply["kind"] == "changed" and portal.offered is None


def test_the_xwayland_fallback_restores_only_over_the_expected_text(monkeypatch) -> None:
    x11 = X11World(clipboard={"UTF8_STRING": b"a newer copy"}).install(monkeypatch)
    monkeypatch.setattr(wayland, "_xclip_ready", lambda: True)

    class Down:
        def request(self, *_a, **_k):
            raise wayland.HelperError("no portal", "unavailable")

    monkeypatch.setattr(wayland, "helper", lambda: Down())
    wayland.clipboard_restore(("text", "before"), expect=("text", "hello there"))
    assert x11.clipboard == {"UTF8_STRING": b"a newer copy"}


def test_a_spoken_replacement_pastes_only_into_the_field_it_selected(monkeypatch) -> None:
    from test_edits import _Mac

    mac = _Mac(monkeypatch, "Dear Sam, meet Tuesday.")
    handed = {}
    monkeypatch.setattr(
        injector.TextInjector, "inject", lambda _self, text, **kw: handed.update(kw) or False
    )
    injector.TextInjector().replace_typed("meet Tuesday.", "meet Wednesday.", target="42")
    assert handed["same_target"] is True
    assert handed["destination"].field == mac.element
    assert handed["destination"].span == (10, 13)
