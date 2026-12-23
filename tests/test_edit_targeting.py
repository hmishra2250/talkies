"""An AI edit of a selection lands only in the field it started in: not in another document,
another field of the window, or another place in the field with the same words selected.

The Mac's Accessibility API, AT-SPI and the X11 tools are faked here: no test touches the
real clipboard or another app.
"""

from __future__ import annotations

import logging
import sys
import types

import pytest
from test_ai_editing import LOCAL, _local
from test_injector import _FakeBoard, result
from test_service import service

from talkies import context, injector, linux_context, macos

PLAIN = "public.utf8-plain-text"
HTML = "public.html"
RTF = "public.rtf"


# --- a fake Accessibility world (macOS) ---------------------------------------------------------


class _Element:
    """An AXUIElement as PyObjC hands one out: a new object each time, equal by what it is."""

    def __init__(self, key: str) -> None:
        self.key = key


class AXWorld:
    """What has the keyboard focus in the app in front: its window (and window number), the
    field, and the field's selected range. A test moves it while the model works."""

    def __init__(self, window: str, number: int, field: str, span: tuple[int, int]) -> None:
        self.move(window, number, field, span)
        self.exposed = True  # False: an app that shows nothing through Accessibility

    def move(self, window: str, number: int, field: str, span: tuple[int, int]) -> None:
        self.window, self.number, self.field, self.span = window, number, field, span

    def install(self, monkeypatch) -> AXWorld:
        world = self

        def copy(element, attribute, _none):
            if not world.exposed:
                return (-25212, None)  # kAXErrorNoValue
            key = getattr(element, "key", "")
            if key == "app" and attribute == "AXFocusedUIElement":
                return (0, _Element(world.field))
            if attribute in {"AXWindow", "AXFocusedWindow"}:
                return (0, _Element(world.window))
            if attribute == "AXSelectedTextRange" and key == world.field:
                return (0, ("range", world.span))
            if attribute == "AXTitle":
                return (0, f"Draft {world.window}")
            if attribute == "AXRole":
                return (0, "AXWindow" if key == world.window else "AXTextArea")
            return (-25212, None)

        ax = types.SimpleNamespace(
            kAXFocusedUIElementAttribute="AXFocusedUIElement",
            kAXWindowAttribute="AXWindow",
            kAXFocusedWindowAttribute="AXFocusedWindow",
            kAXMainWindowAttribute="AXMainWindow",
            kAXSelectedTextRangeAttribute="AXSelectedTextRange",
            kAXSelectedTextAttribute="AXSelectedText",
            kAXValueAttribute="AXValue",
            kAXTitleAttribute="AXTitle",
            kAXRoleAttribute="AXRole",
            kAXSubroleAttribute="AXSubrole",
            kAXErrorSuccess=0,
            kAXErrorCannotComplete=-25204,
            kAXValueCFRangeType=4,
            AXIsProcessTrusted=lambda: True,
            AXUIElementCreateApplication=lambda _pid: _Element("app"),
            AXUIElementSetMessagingTimeout=lambda _element, _seconds: 0,
            AXUIElementCopyAttributeValue=copy,
            AXValueGetValue=lambda value, _kind, _none: (True, value[1]),
        )
        cf = types.SimpleNamespace(CFEqual=lambda a, b: a.key == b.key)
        monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
        monkeypatch.setitem(sys.modules, "CoreFoundation", cf)
        monkeypatch.setattr(context, "front_window", lambda _pid: world.number)
        return self


def _copies(monkeypatch, platform: str, copy) -> None:
    """The copy keystroke of ``platform`` (_copy_selection_macos, _copy_selection_x11) faked:
    ``copy()`` is what it copies (and may move the keyboard). The checks around it, right
    before the key and right after the copy, are the real ones."""

    def copied(_self, unmoved):
        unmoved()
        text = copy()
        unmoved()
        return text

    monkeypatch.setattr(injector.TextInjector, platform, copied)


def _mac(monkeypatch, instance, world: AXWorld, *, selected: str = "send it") -> dict:
    """The service with the real injector on a faked Mac: TextEdit (pid 42) in front, ``selected``
    selected wherever the focus is. Returns what happened: pastes and clipboard writes."""

    seen: dict = {"pastes": 0, "clipboard": []}
    board = _FakeBoard([])  # pbcopy moves its change count by one, as the real one does
    seen["board"] = board

    def pbcopy(text: str, *, temporary: bool = False) -> bool:
        seen["clipboard"].append(text)
        board.count += 1
        return True

    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(injector, "_general_pasteboard", lambda: board)
    monkeypatch.setattr(macos, "permissions", lambda prompt=False: {"accessibility": True})
    monkeypatch.setattr(macos, "frontmost_app", lambda: ("42", "TextEdit"))
    monkeypatch.setattr(macos, "write_clipboard", pbcopy)
    monkeypatch.setattr(macos, "send_paste", lambda: seen.update(pastes=seen["pastes"] + 1))
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "TextEdit")
    real = injector.TextInjector(restore_clipboard=False, restore_delay_ms=0)
    # The same words, wherever they are selected.
    _copies(monkeypatch, "_copy_selection_macos", lambda: selected)
    instance.injector = real
    world.install(monkeypatch)
    return seen


def _moves_while_the_model_works(monkeypatch, world: AXWorld, *where) -> None:
    from talkies import daemon

    def chat(_model, _system, _prompt, **_kwargs):
        world.move(*where)  # the user clicks elsewhere while the model works
        return "Send it today, please."

    monkeypatch.setattr(daemon, "find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr(daemon, "chat", chat)


SAME_TEXT_ELSEWHERE = {
    # Draft A and draft B both have "send it" selected at the same place; B is clicked.
    "another document": ("B", 2, "B-body", (10, 7)),
    "another field in the window": ("A", 1, "A-subject", (10, 7)),
    "another place in the field": ("A", 1, "A-body", (31, 7)),
}


@pytest.mark.parametrize("where", SAME_TEXT_ELSEWHERE.values(), ids=SAME_TEXT_ELSEWHERE)
def test_a_mac_transform_is_not_pasted_into_another_field(tmp_path, monkeypatch, where) -> None:
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    _moves_while_the_model_works(monkeypatch, world, *where)
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["text"] == "Send it today, please."
    assert seen["pastes"] == 0  # draft B (or the other field, or place) left as it was
    assert seen["clipboard"] == ["Send it today, please."]  # the result is on the clipboard
    assert done["status"] == "saved"
    assert instance.store.get(done["transcript_id"])["status"] == "saved"


def test_a_mac_transform_still_replaces_the_selection_it_started_with(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    _moves_while_the_model_works(monkeypatch, world, "A", 1, "A-body", (10, 7))
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] and done["status"] == "pasted"
    assert seen["pastes"] == 1


def test_a_mac_app_that_shows_nothing_is_edited_as_before_and_logged(
    tmp_path, monkeypatch, caplog
) -> None:
    # No focused element, window or range through Accessibility: only the app and the words
    # can be checked, as before; the log says the field was not checked.
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    world.exposed = False
    monkeypatch.setattr(context, "front_window", lambda _pid: None)
    _local(monkeypatch, "Send it today, please.")
    with caplog.at_level(logging.INFO, logger="talkies.daemon"):
        done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["status"] == "pasted" and seen["pastes"] == 1
    assert "not verified" in caplog.text


def test_mac_command_mode_is_not_pasted_into_another_field(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    instance.transcriber.transcribe = lambda _path: ("make it formal", {})
    instance.handle({"command": "start", "mode": "command"})
    _moves_while_the_model_works(monkeypatch, world, "B", 2, "B-body", (10, 7))
    done = instance.handle({"command": "stop"})
    assert done["text"] == "Send it today, please."
    assert seen["pastes"] == 0 and seen["clipboard"] == ["Send it today, please."]


def test_the_mac_destination_is_compared_part_by_part(monkeypatch) -> None:
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "frontmost_app", lambda: ("42", "TextEdit"))
    world = AXWorld("A", 1, "A-body", (10, 7)).install(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_destination("42")
    assert paster.confirm_destination(start) is True
    for where in SAME_TEXT_ELSEWHERE.values():
        world.move(*where)
        assert paster.confirm_destination(start) is False
    world.move("A", 1, "A-body", (10, 7))
    monkeypatch.setattr(macos, "frontmost_app", lambda: ("77", "Mail"))
    assert paster.confirm_destination(start) is False  # another app in front
    assert paster.confirm_destination(None) is None  # nothing taken: can't be told


# --- the same on Linux (AT-SPI through the helper) ---------------------------------------------


class X11World:
    """xclip and xdotool faked: one clipboard, the active window, keys pressed."""

    def __init__(self, window: str = "10", clipboard: dict[str, bytes] | None = None) -> None:
        self.window = window
        self.clipboard: dict[str, bytes] = dict(clipboard or {})
        self.keys: list[str] = []
        self.on_sleep = None

    def text(self) -> bytes | None:
        for kind in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain"):
            if kind in self.clipboard:
                return self.clipboard[kind]
        return None

    def run(self, command, *, input_text=None):
        if command[0] == "xdotool":
            if command[-1] == "getactivewindow":
                return result(self.window)
            self.keys.append(command[-1])
            return result()
        if command[0] == "xprop":
            return result('WM_CLASS(STRING) = "gedit", "Gedit"\n')
        if command[-1] == "-in":
            if "-t" in command:
                self.clipboard = {command[command.index("-t") + 1]: (input_text or "").encode()}
            else:
                self.clipboard = {"UTF8_STRING": (input_text or "").encode()}
            return result()
        if command[-3:] == ["-t", "TARGETS", "-o"]:
            if not self.clipboard:
                return result(returncode=1)
            return result("TARGETS\nTIMESTAMP\n" + "\n".join(self.clipboard) + "\n")
        if command[-1] == "-o":
            text = self.text()
            return result(text.decode()) if text is not None else result(returncode=1)
        return result()

    def run_bytes(self, command, *, data=None):
        kind = command[command.index("-t") + 1]
        if data is not None:
            self.clipboard = {kind: data}
            return b""
        return self.clipboard.get(kind)

    def own(self, offered: dict[str, bytes], expect=None) -> bool | str:
        # The GTK helper, holding every type at once; with ``expect``, only if the clipboard
        # still holds that, looked at just before (as linux_clipboard.still_expected does).
        if expect is not None and injector._x11_state() != expect:
            return "changed"
        self.clipboard = {
            ("UTF8_STRING" if kind.startswith("text/plain") else kind): data
            for kind, data in offered.items()
        }
        return True

    def sleep(self, _seconds) -> None:
        if self.on_sleep is not None:
            self.on_sleep()
            self.on_sleep = None

    def install(self, monkeypatch) -> X11World:
        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        monkeypatch.setenv("DISPLAY", ":1")
        monkeypatch.setattr(injector, "IS_MACOS", False)
        monkeypatch.setattr(injector, "SUBMIT_DELAY_SECONDS", 0)
        monkeypatch.setattr(injector, "_run", self.run)
        monkeypatch.setattr(injector, "_run_bytes", self.run_bytes)
        monkeypatch.setattr(injector, "_own_clipboard", self.own, raising=False)
        monkeypatch.setattr(injector.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(injector.time, "sleep", self.sleep)
        return self


class AtspiWorld:
    """What the AT-SPI helper reports as focused: the window, the field and its selection."""

    def __init__(self, window: str, field: str, span: tuple[int, int]) -> None:
        self.move(window, field, span)

    def move(self, window: str, field: str, span: tuple[int, int]) -> None:
        self.now = {"window": window, "field": field, "span": list(span)}

    def install(self, monkeypatch) -> AtspiWorld:
        monkeypatch.setattr(
            linux_context, "focus", lambda window=None, pid=None, **_k: self.now, raising=False
        )
        return self


ATSPI_ELSEWHERE = {
    "another document": (":1.40/win/2", ":1.40/text/2", (10, 7)),
    "another field in the window": (":1.40/win/1", ":1.40/entry/1", (10, 7)),
    "another place in the field": (":1.40/win/1", ":1.40/text/1", (31, 7)),
}


def _linux(monkeypatch, instance, x11: X11World) -> None:
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "gedit")
    real = injector.TextInjector(restore_clipboard=False, restore_delay_ms=0)
    _copies(monkeypatch, "_copy_selection_x11", lambda: "send it")
    instance.injector = real
    x11.install(monkeypatch)


@pytest.mark.parametrize("where", ATSPI_ELSEWHERE.values(), ids=ATSPI_ELSEWHERE)
def test_a_linux_transform_is_not_pasted_into_another_field(tmp_path, monkeypatch, where) -> None:
    # One X11 window (the same window id: two tabs of one editor, or one window's fields).
    instance = service(tmp_path, monkeypatch)
    x11 = X11World()
    _linux(monkeypatch, instance, x11)
    atspi = AtspiWorld(":1.40/win/1", ":1.40/text/1", (10, 7)).install(monkeypatch)
    from talkies import daemon

    def chat(_model, _system, _prompt, **_kwargs):
        atspi.move(*where)
        return "Send it today, please."

    monkeypatch.setattr(daemon, "find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr(daemon, "chat", chat)
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["status"] == "saved"
    assert "ctrl+v" not in x11.keys
    assert x11.text() == b"Send it today, please."


def test_a_linux_transform_without_atspi_is_pasted_as_before_and_logged(
    tmp_path, monkeypatch, caplog
) -> None:
    instance = service(tmp_path, monkeypatch)
    x11 = X11World()
    _linux(monkeypatch, instance, x11)
    monkeypatch.setattr(linux_context, "focus", lambda *_a, **_k: None, raising=False)
    _local(monkeypatch, "Send it today, please.")
    with caplog.at_level(logging.INFO, logger="talkies.daemon"):
        done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["status"] == "pasted" and x11.keys[-1] == "ctrl+v"
    assert "not verified" in caplog.text


def test_a_linux_transform_in_place_is_pasted(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    x11 = X11World()
    _linux(monkeypatch, instance, x11)
    AtspiWorld(":1.40/win/1", ":1.40/text/1", (10, 7)).install(monkeypatch)
    _local(monkeypatch, "Send it today, please.")
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["status"] == "pasted" and x11.keys[-1] == "ctrl+v"


def test_the_linux_destination_asks_the_helper_for_the_app_dictated_into(monkeypatch) -> None:
    asked = []
    x11 = X11World().install(monkeypatch)
    monkeypatch.setattr(
        linux_context,
        "focus",
        lambda window=None, pid=None, **_k: (
            asked.append((window, pid)) or {"field": "f", "span": [3, 4]}
        ),
        raising=False,
    )
    paster = injector.TextInjector()
    start = paster.capture_destination("10")
    assert asked == [("10", None)]
    assert paster.confirm_destination(start) is True
    x11.window = "11"
    assert paster.confirm_destination(start) is False


def test_a_field_without_its_range_is_compared_but_not_called_verified(monkeypatch) -> None:
    # The same words selected further on in the field can't be told apart: not True. A
    # difference in what was read is still a difference.
    X11World().install(monkeypatch)
    now = {"window": "w1", "field": "f1"}
    monkeypatch.setattr(linux_context, "focus", lambda *_a, **_k: dict(now), raising=False)
    paster = injector.TextInjector()
    start = paster.capture_destination("10")
    assert start.known and not start.verifiable
    assert paster.confirm_destination(start) is None
    now["field"] = "f2"
    assert paster.confirm_destination(start) is False
    now.update(field="f1", window="w2")
    assert paster.confirm_destination(start) is False


def test_a_mac_transform_checks_again_after_the_clipboard_is_prepared(
    tmp_path, monkeypatch
) -> None:
    # The keyboard moves after the daemon's last look, while the result goes on the
    # clipboard: the injector's own check, just before Command+V, stops it.
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    seen = _mac(monkeypatch, instance, world)
    _local(monkeypatch, "Send it today, please.")

    def write(text: str, *, temporary: bool = False) -> bool:
        seen["clipboard"].append(text)
        seen["board"].count += 1
        world.move("B", 2, "B-body", (10, 7))
        return True

    monkeypatch.setattr(macos, "write_clipboard", write)
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert seen["pastes"] == 0 and seen["clipboard"] == ["Send it today, please."]
    assert done["status"] == "saved" and "another window, field or place" in done["error"]


def test_a_selection_read_while_the_keyboard_moved_is_not_used(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    world = AXWorld("A", 1, "A-body", (10, 7))
    _mac(monkeypatch, instance, world)
    asked = _local(monkeypatch, "Send it today, please.")

    def copy() -> str:
        world.move("B", 2, "B-body", (10, 7))  # Command+C reached draft B, or A: unknown
        return "send it"

    _copies(monkeypatch, "_copy_selection_macos", copy)
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] is False and asked == []


def test_the_atspi_helper_names_the_focused_field_and_its_selection() -> None:
    class Range:
        start_offset, end_offset = 4, 11

    class Text:
        @staticmethod
        def get_n_selections(_element):
            return 1

        @staticmethod
        def get_selection(_element, _index):
            return Range()

        @staticmethod
        def get_caret_offset(_element):
            return 11

    element = types.SimpleNamespace(
        app=types.SimpleNamespace(bus_name=":1.40"), path="/org/a11y/atspi/accessible/7"
    )
    atspi = types.SimpleNamespace(Text=Text)
    assert linux_context._key(element) == ":1.40/org/a11y/atspi/accessible/7"
    assert linux_context._span(atspi, element) == [4, 7]
    Text.get_n_selections = staticmethod(lambda _element: 0)
    assert linux_context._span(atspi, element) == [11, 0]


def test_linux_focus_runs_the_helper_for_the_window_s_process(monkeypatch) -> None:
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        if command[0] == "xdotool":
            return types.SimpleNamespace(returncode=0, stdout="4242\n")
        return types.SimpleNamespace(returncode=0, stdout='{"field": "f", "span": [1, 0]}')

    monkeypatch.setattr(linux_context, "helper_python", lambda: "/usr/bin/python3")
    assert linux_context.focus("10", run=run) == {"field": "f", "span": [1, 0]}
    assert calls[-1][-3:] == ["focus", "--pid", "4242"]
    assert linux_context.focus(pid=7, run=run) == {"field": "f", "span": [1, 0]}
    assert calls[-1][-2:] == ["--pid", "7"]
    monkeypatch.setattr(linux_context, "helper_python", lambda: None)
    assert linux_context.focus("10", run=run) is None
