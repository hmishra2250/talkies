"""The second review of edit targeting and clipboard restoration: each finding as a test.

As in test_edit_targeting.py and test_clipboard_restore.py, Accessibility, AT-SPI, the
pasteboard and the Linux clipboard tools are faked: nothing here touches the real ones.
"""

from __future__ import annotations

import os
import subprocess
import sys
import types

import pytest
from test_ai_editing import _local
from test_clipboard_restore import RICH, X11_RICH, FakeHelper, _mac_board, _wayland
from test_edit_targeting import PLAIN, AXWorld, X11World, _copies, _mac
from test_injector import _FakeBoard, _FakeItem
from test_service import service

from talkies import injector, linux_clipboard, linux_context, macos, wayland, wayland_helper

# --- targeting ---------------------------------------------------------------------------------


def test_the_final_check_looks_at_the_window_after_reading_the_field(monkeypatch) -> None:
    # Focus moves to window 11 while the field is read: the field read still matches, but
    # Ctrl+V would go to window 11.
    x11 = X11World().install(monkeypatch)
    calls = {"count": 0}

    def focus(window=None, pid=None, **_k):
        calls["count"] += 1
        if calls["count"] == 2:
            x11.window = "11"
        return {"window": "w", "field": "f", "span": [3, 4]}

    monkeypatch.setattr(linux_context, "focus", focus)
    paster = injector.TextInjector()
    start = paster.capture_destination("10")
    assert paster.confirm_destination(start) is False


def test_command_mode_sends_nothing_once_the_keyboard_moved_while_copying(
    tmp_path, monkeypatch
) -> None:
    # The words copied may be another field's: they must not go to the model (a cloud one
    # would receive them).
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    asked = _local(monkeypatch, "Formal.")

    def copy() -> str:
        world.move("B", 2, "B-body", (10, 7))
        return "words in draft B"

    _copies(monkeypatch, "_copy_selection_macos", copy)
    instance.transcriber.transcribe = lambda _path: ("make it formal", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert asked == [] and seen["pastes"] == 0
    assert done["ok"] is False


def test_a_transform_at_a_bare_cursor_is_refused(tmp_path, monkeypatch) -> None:
    # VS Code copies the whole line when nothing is selected: that is not a selection.
    instance = service(tmp_path, monkeypatch)
    seen = _mac(monkeypatch, instance, AXWorld("A", 1, "A-body", (10, 0)), selected="a line")
    asked = _local(monkeypatch, "Formal.")
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] is False and asked == [] and seen["pastes"] == 0


def test_command_mode_at_a_bare_cursor_sends_no_copied_line(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    seen = _mac(monkeypatch, instance, AXWorld("A", 1, "A-body", (10, 0)), selected="a line")
    asked = _local(monkeypatch, "A polite no.")
    instance.transcriber.transcribe = lambda _path: ("write a polite no", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert asked and "a line" not in asked[0][1]
    assert done["status"] == "pasted" and seen["pastes"] == 1  # typed at the cursor


def test_the_selected_words_are_compared_last_before_the_paste(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    _mac(monkeypatch, instance, AXWorld("A", 1, "A-body", (10, 7)))
    _local(monkeypatch, "Formal.")
    order: list[str] = []
    confirm = injector.TextInjector.confirm_destination
    inject = injector.TextInjector.inject
    monkeypatch.setattr(
        injector.TextInjector,
        "confirm_destination",
        lambda self, start, **kw: order.append("field") or confirm(self, start, **kw),
    )
    _copies(monkeypatch, "_copy_selection_macos", lambda: order.append("words") or "send it")
    monkeypatch.setattr(
        injector.TextInjector,
        "inject",
        lambda self, text, **kw: order.append("inject") or inject(self, text, **kw),
    )
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] is True and done["status"] == "pasted"
    # The words are copied last, then the field is checked once more (evidence from after the
    # copy) before the paste.
    at = order.index("inject")
    assert order[at - 2 : at] == ["words", "field"]


# --- macOS clipboard ---------------------------------------------------------------------------


def test_a_mac_copy_made_as_talkies_writes_is_not_pasted(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    pbcopy = macos.write_clipboard

    def racing_write(text: str, *, temporary: bool = False) -> bool:
        pbcopy(text, temporary=temporary)
        board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
        board.count += 1
        return True

    monkeypatch.setattr(macos, "write_clipboard", racing_write)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    with pytest.raises(injector.InjectionError):
        injector.TextInjector().inject("hello there", target_window_id="42")
    assert seen["pastes"] == 0
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def test_a_mac_copy_made_while_the_clipboard_is_saved_is_kept(monkeypatch) -> None:
    board, _seen = _mac_board(monkeypatch, RICH)
    read = injector._mac_pasteboard_items

    def read_then_a_copy(the_board):
        saved = read(the_board)
        if the_board.count == 0:  # once: the first save
            board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
            board.count += 1
        return saved

    monkeypatch.setattr(injector, "_mac_pasteboard_items", read_then_a_copy)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def test_a_mac_selection_read_with_another_change_is_not_used(monkeypatch) -> None:
    # A clipboard manager changes the pasteboard too while Talkies waits for Command+C: what
    # is there is not known to be the selection, and is left alone.
    screenshot = {"public.png": b"\x89PNG"}
    board = _FakeBoard([_FakeItem(screenshot)])
    appkit = types.SimpleNamespace(
        NSPasteboard=types.SimpleNamespace(generalPasteboard=lambda: board),
        NSPasteboardTypeString=PLAIN,
        NSPasteboardItem=_FakeItem,
    )

    def copy() -> None:
        board.items = [_FakeItem({PLAIN: "from the clipboard manager"})]
        board.count += 2

    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": True})
    monkeypatch.setattr(injector, "_post_mac_copy", copy)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    assert injector.TextInjector().copy_selection() is None
    assert [item.kinds for item in board.items] == [{PLAIN: "from the clipboard manager"}]


# --- Linux clipboard ---------------------------------------------------------------------------


def test_x11_selection_that_changes_again_is_not_used(monkeypatch) -> None:
    # After Ctrl+C the clipboard changes once more (a clipboard manager): not the selection.
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    real_run = x11.run
    reads = {"count": 0}

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            x11.clipboard = {"UTF8_STRING": b"picked"}
            return result_ok()
        if command[-1] == "-o" and "-t" not in command and x11.text() == b"picked":
            reads["count"] += 1
            if reads["count"] > 1:
                x11.clipboard = {"UTF8_STRING": b"from the clipboard manager"}
        return real_run(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    assert injector.TextInjector().copy_selection() is None
    assert x11.clipboard == {"UTF8_STRING": b"from the clipboard manager"}


def result_ok() -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, stdout="", stderr="")


def test_an_x11_plain_copy_of_the_same_words_is_kept(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    newer = {"UTF8_STRING": b"hello there", "text/plain": b"hello there"}  # another app's
    x11.on_sleep = lambda: setattr(x11, "clipboard", dict(newer))
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard == newer


def test_a_wayland_copy_of_the_same_words_with_formatting_is_kept(monkeypatch) -> None:
    fake = _wayland(monkeypatch, {"text/plain;charset=utf-8": b"before"})
    newer = {"text/plain;charset=utf-8": b"hello there", "text/html": b"<i>hello there</i>"}
    fake.on_press = lambda: setattr(fake, "held", dict(newer))
    injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.held == newer


class OwningHelper(FakeHelper):
    """The helper saying whether Talkies' portal session still owns the clipboard."""

    def __init__(self, held) -> None:
        super().__init__(held)
        self.own = False

    def request(self, op, timeout=None, **fields):
        reply = super().request(op, timeout=timeout, **fields)
        if op == "set_clipboard":
            self.own = True
        if op == "get_clipboard":
            reply = {**reply, "own": self.own}
        return reply


def test_a_wayland_plain_copy_of_the_same_words_by_another_app_is_kept(monkeypatch) -> None:
    fake = OwningHelper({"text/plain;charset=utf-8": b"before"})
    _wayland(monkeypatch, {})
    monkeypatch.setattr(wayland, "helper", lambda: fake)

    def another_app_copies() -> None:
        fake.held, fake.own = {"text/plain;charset=utf-8": b"hello there"}, False

    monkeypatch.setattr(injector.time, "sleep", lambda _s: fake.on_press and fake.on_press())
    fake.on_press = another_app_copies
    injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.held == {"text/plain;charset=utf-8": b"hello there"} and fake.own is False


def test_the_x11_helper_is_told_what_must_still_be_there(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    handed = {}

    def own(types_, expect=None):
        handed["expect"] = expect
        x11.clipboard = {"UTF8_STRING": b"copied as the helper started"}
        return "changed"  # the helper looked, and found another copy

    monkeypatch.setattr(injector, "_own_clipboard", own)
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert handed["expect"]["text"] == "hello there"
    assert x11.clipboard == {"UTF8_STRING": b"copied as the helper started"}  # not replaced


def test_the_gtk_helper_checks_the_clipboard_before_taking_it() -> None:
    def run(command, **_kwargs):
        out = "TARGETS\nUTF8_STRING\n" if "TARGETS" in command else "hello there"
        return types.SimpleNamespace(returncode=0, stdout=out)

    expect = {"text": "hello there", "targets": ["TARGETS", "UTF8_STRING"]}
    assert linux_clipboard.still_expected(expect, run=run) is True
    assert linux_clipboard.still_expected({**expect, "text": "other"}, run=run) is False
    assert linux_clipboard.still_expected({**expect, "targets": ["text/html"]}, run=run) is False


def test_x11_clipboard_reads_give_up_on_an_owner_that_never_answers(monkeypatch) -> None:
    def run(command, **kwargs):
        if command[0] == "xclip" and "-in" not in command:
            assert kwargs.get("timeout"), command
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return result_ok()

    monkeypatch.setattr(injector.subprocess, "run", run)
    assert injector._x11_text() is None
    assert injector._x11_state() is None


def test_the_gtk_helper_starts_on_x11(monkeypatch) -> None:
    seen = {}

    class Process:
        def __init__(self, _command, **kwargs) -> None:
            seen.update(kwargs)
            self.stdin = self
            self.stdout = iter(["ready\n"])

        def write(self, _data) -> None:
            pass

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

        def poll(self):
            return None

    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: "/usr/bin/python3")
    assert linux_clipboard.own({"text/html": b"x"}, popen=Process) is not False
    assert seen["env"]["GDK_BACKEND"] == "x11"


class PlainTextOwner(X11World):
    """An owner offering its text only as text/plain (no UTF8_STRING for xclip's default)."""

    def text(self) -> bytes | None:
        return self.clipboard.get("UTF8_STRING")


def test_x11_text_offered_only_as_text_plain_is_put_back(monkeypatch) -> None:
    x11 = PlainTextOwner(clipboard={"text/plain": "café".encode()}).install(monkeypatch)
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.text() == "café".encode()


def test_wayland_text_in_a_declared_charset_is_read_as_text() -> None:
    class Portal:
        def get_clipboard(self):
            return ("text/plain;charset=UTF-8", b"plan")

    reply = wayland_helper.handle(Portal(), types.SimpleNamespace(), {"op": "get_clipboard"})
    assert reply == {"ok": True, "text": "plan"}
    latin = wayland_helper.held_reply({"text/plain;charset=iso-8859-1": b"caf\xe9"})
    assert latin == {"ok": True, "text": "café"}


def test_an_x11_image_that_can_t_be_read_stops_the_paste(monkeypatch) -> None:
    x11 = X11World(clipboard={"image/png": b"\x89PNG"}).install(monkeypatch)
    monkeypatch.setattr(injector, "_run_bytes", lambda command, *, data=None: None)
    with pytest.raises(injector.InjectionError, match="clipboard"):
        injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.keys == [] and x11.clipboard == {"image/png": b"\x89PNG"}


def test_a_wayland_clipboard_that_can_t_be_read_stops_the_paste(monkeypatch) -> None:
    fake = _wayland(monkeypatch, {"image/png": b"\x89PNG"})
    request = fake.request

    def unreadable(op, timeout=None, **fields):
        if op == "get_clipboard" and fields.get("all"):
            raise wayland.HelperError("The image couldn't be read", "unreadable")
        return request(op, timeout=timeout, **fields)

    fake.request = unreadable
    with pytest.raises(injector.InjectionError, match="clipboard"):
        injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.pressed == [] and fake.held == {"image/png": b"\x89PNG"}

    class Portal:
        def get_clipboard_all(self):
            raise wayland_helper.Unreadable("The image couldn't be read")

    reply = wayland_helper.handle(
        Portal(), types.SimpleNamespace(), {"op": "get_clipboard", "all": True}
    )
    assert reply["ok"] is False and reply["kind"] == "unreadable"


def test_a_password_manager_s_hint_is_kept(monkeypatch) -> None:
    names = ["TARGETS", "UTF8_STRING", "x-kde-passwordManagerHint"]
    for module in (linux_clipboard, wayland_helper):
        assert module.keep_types(names) == ["x-kde-passwordManagerHint"]
    x11 = X11World(
        clipboard={"UTF8_STRING": b"s3cret", "x-kde-passwordManagerHint": b"secret"}
    ).install(monkeypatch)
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard.get("x-kde-passwordManagerHint") == b"secret"


# --- the third review --------------------------------------------------------------------------


def test_command_mode_with_a_selection_it_couldn_t_read_sends_nothing(
    tmp_path, monkeypatch
) -> None:
    # The field shows 7 characters selected, but the copy came back empty (refused, or the
    # clipboard changed twice): the model would answer without them, and the paste would
    # replace words it never saw.
    instance = service(tmp_path, monkeypatch)
    seen = _mac(monkeypatch, instance, AXWorld("A", 1, "A-body", (10, 7)))
    asked = _local(monkeypatch, "Formal.")
    _copies(monkeypatch, "_copy_selection_macos", lambda: None)
    instance.transcriber.transcribe = lambda _path: ("make it formal", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert asked == [] and seen["pastes"] == 0 and done["ok"] is False


def test_an_x11_clipboard_whose_owner_never_answers_stops_the_paste(monkeypatch) -> None:
    x11 = X11World(clipboard={"image/png": b"\x89PNG"}).install(monkeypatch)
    real = x11.run

    def stuck(command, *, input_text=None):
        if command[0] == "xclip" and command[-1] == "-o":
            return subprocess.CompletedProcess(command, 124, stdout="", stderr="timed out")
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", stuck)
    with pytest.raises(injector.InjectionError, match="clipboard"):
        injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.keys == [] and x11.clipboard == {"image/png": b"\x89PNG"}


def test_wayland_ownership_is_read_after_the_clipboard() -> None:
    # Another app copies while the helper reads: the reply must not say Talkies still owns it.
    class Portal:
        own = True

        def get_clipboard_all(self):
            self.own = False  # SelectionOwnerChanged arrives as the data is read
            return {"text/plain;charset=utf-8": b"hello there"}

    reply = wayland_helper.handle(
        Portal(), types.SimpleNamespace(), {"op": "get_clipboard", "all": True}
    )
    assert reply["own"] is False


def test_x11_selection_read_that_copies_an_image_leaves_it(monkeypatch) -> None:
    # An image can't be told from a screenshot copied meanwhile (the fourth review): what is
    # there is not provably Talkies' own, so it is left, and the old clipboard isn't restored.
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    real = x11.run

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            x11.clipboard = {"image/png": b"\x89PNG selected picture"}
            return result_ok()
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    assert injector.TextInjector().copy_selection() is None
    assert x11.clipboard == {"image/png": b"\x89PNG selected picture"}


def test_a_wayland_clipboard_whose_text_can_t_be_read_is_not_half_kept(monkeypatch) -> None:
    class GLibError(Exception):
        pass

    glib = types.SimpleNamespace(Variant=lambda *_a: None, Error=GLibError)
    repository = types.ModuleType("gi.repository")
    repository.GLib = glib
    monkeypatch.setitem(sys.modules, "gi", types.ModuleType("gi"))
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    portal = wayland_helper.Portal.__new__(wayland_helper.Portal)
    portal.clipboard, portal.own, portal.session = True, False, "/s"
    portal.owned_types = ["text/plain;charset=utf-8", "text/html"]
    portal._again = lambda work: work()
    portal._fd_call = lambda _method, _args: _args
    fetched = iter([None, b"<b>plan</b>"])  # the text read fails, the HTML comes
    monkeypatch.setattr(wayland_helper, "_read_all", lambda _fd: next(fetched))
    with pytest.raises(wayland_helper.Unreadable):
        portal.get_clipboard_all()


def test_a_mac_copy_made_after_the_checks_is_not_pasted(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    current = macos.frontmost_app

    def a_copy_lands() -> tuple:
        board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
        board.count += 1
        return current()

    monkeypatch.setattr(macos, "frontmost_app", a_copy_lands)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    with pytest.raises(injector.InjectionError):
        injector.TextInjector().inject("hello there", target_window_id="42")
    assert seen["pastes"] == 0


def test_a_mac_paste_without_restoring_still_checks_the_clipboard(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    pbcopy = macos.write_clipboard

    def racing_write(text: str, *, temporary: bool = False) -> bool:
        pbcopy(text, temporary=temporary)
        board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
        board.count += 1
        return True

    monkeypatch.setattr(macos, "write_clipboard", racing_write)
    with pytest.raises(injector.InjectionError):
        injector.TextInjector(restore_clipboard=False).inject("hello there", target_window_id="42")
    assert seen["pastes"] == 0


def test_the_x11_selection_read_restores_with_what_must_still_be_there(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    handed = {}
    real = x11.run

    def run(command, *, input_text=None):
        if command[:2] == ["xdotool", "key"]:
            x11.clipboard = {"UTF8_STRING": b"picked"}
            return result_ok()
        return real(command, input_text=input_text)

    def own(types_, expect=None):
        handed["expect"] = expect
        return x11.own(types_)

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "_own_clipboard", own)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    assert injector.TextInjector().copy_selection() == "picked"
    assert handed["expect"]["text"] == "picked"


def test_an_image_on_the_clipboard_is_no_error_when_checked(tmp_path, monkeypatch) -> None:
    # xclip hands back PNG bytes for an image; reading them as text used to raise
    # UnicodeDecodeError, which failed Paste Last Transcript on Linux.
    xclip = tmp_path / "xclip"
    xclip.write_text(
        "#!/bin/sh\n"
        'case "$*" in *TARGETS*) echo image/png ;; '
        "*) printf '\\211PNG\\r\\n\\032\\n\\377\\376' ;; esac\n"
    )
    xclip.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    expect = {"text": "hello", "targets": ["image/png"]}
    assert linux_clipboard.still_expected(expect) is False
