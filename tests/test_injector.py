import itertools
import subprocess

import pytest

from talkies import injector


def result(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


def test_terminal_windows_use_terminal_paste_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(injector, "_run", lambda _command: result("Gnome-terminal\n"))
    assert injector.active_window_paste_shortcut("10") == "ctrl+shift+v"


def test_regular_windows_use_standard_paste_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(injector, "_run", lambda _command: result("Google-chrome\n"))
    assert injector.active_window_paste_shortcut("10") == "ctrl+v"


def test_window_app_name_uses_x11_class(monkeypatch) -> None:
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/xprop")
    monkeypatch.setattr(
        injector, "_run", lambda _command: result('WM_CLASS(STRING) = "code", "Code"\n')
    )
    assert injector.window_app_name("10") == "Code"
    monkeypatch.setattr(
        injector,
        "_run",
        lambda _command: result('WM_CLASS(STRING) = "dev.talkies.Window", "dev.talkies.Window"\n'),
    )
    assert injector.window_app_name("10") == "Talkies"


def test_paste_failure_restores_clipboard(monkeypatch) -> None:
    writes = []
    clipboard = {"value": "previous"}

    def run(command, *, input_text=None):
        if command[-3:] == ["-t", "TARGETS", "-o"]:
            return result("TARGETS\nUTF8_STRING\n")
        if command[-1] == "-o":
            return result(clipboard["value"])
        if command[-1] == "getactivewindow":
            return result("10")
        if command[:2] == ["xdotool", "key"]:
            return result(returncode=1)
        if input_text is not None:
            writes.append(input_text)
            clipboard["value"] = input_text
        return result()

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    instance = injector.TextInjector(restore_delay_ms=0)
    with pytest.raises(injector.InjectionError):
        instance.inject("private words", target_window_id="10")
    assert writes == ["private words", "previous"]


def test_linux_undo_sends_ctrl_z_to_the_active_window(monkeypatch) -> None:
    commands = []

    def run(command, *, input_text=None):
        commands.append(command)
        if command[-1] == "getactivewindow":
            return result("10")
        if command[0] == "xprop":
            return result('WM_CLASS(STRING) = "gedit", "Gedit"\n')
        return result()

    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    injector.TextInjector().undo()
    assert commands[-1] == ["xdotool", "key", "--clearmodifiers", "ctrl+z"]
    commands.clear()
    with pytest.raises(injector.FocusChanged, match="not in front"):
        injector.TextInjector().undo("11")  # the window the paste went to
    assert commands == [["xdotool", "getactivewindow"]]


def test_linux_undo_refuses_terminals(monkeypatch) -> None:
    commands = []

    def run(command, *, input_text=None):
        commands.append(command)
        if command[-1] == "getactivewindow":
            return result("10")
        return result("Gnome-terminal\n")

    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    with pytest.raises(injector.InjectionError, match="terminal"):
        injector.TextInjector().undo()
    assert ["xdotool", "key", "--clearmodifiers", "ctrl+z"] not in commands


def test_linux_undo_needs_xdotool(monkeypatch) -> None:
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: None)
    with pytest.raises(injector.InjectionError, match="xdotool"):
        injector.TextInjector().undo()


def test_linux_submit_presses_return_after_the_paste_and_before_restoring(monkeypatch) -> None:
    events = []
    clipboard = {"value": "previous"}

    def run(command, *, input_text=None):
        if command[-3:] == ["-t", "TARGETS", "-o"]:
            return result("TARGETS\nUTF8_STRING\n")
        if command[-1] == "-o":
            return result(clipboard["value"])
        if command[-1] == "getactivewindow":
            return result("10")
        if command[0] == "xprop":
            return result('WM_CLASS(STRING) = "slack", "Slack"\n')
        if command[:2] == ["xdotool", "key"]:
            events.append(command[-1])
        elif input_text is not None:
            events.append(f"clipboard:{input_text}")
            clipboard["value"] = input_text
        return result()

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    monkeypatch.setattr(injector, "SUBMIT_DELAY_SECONDS", 0)
    injector.TextInjector(restore_delay_ms=0).inject(
        "on my way", target_window_id="10", submit=True
    )
    assert events == ["clipboard:on my way", "ctrl+v", "Return", "clipboard:previous"]
    # The talk key may be down for the next dictation: before the clipboard is taken and right
    # before each key, that is waited for.
    events.clear()
    waiting = injector.TextInjector(restore_delay_ms=0)
    waiting.wait_for_keys = lambda: events.append("up")
    waiting.inject("on my way", target_window_id="10", submit=True)
    assert [event for event in events if not event.startswith("clipboard:p")] == [
        "up",
        "clipboard:on my way",
        "up",
        "ctrl+v",
        "up",
        "Return",
    ]
    events.clear()
    waiting.inject("only copied", paste=False)
    assert events == ["clipboard:only copied"]


@pytest.mark.parametrize(("selected", "expected"), [("picked text", "picked text"), (None, None)])
def test_copy_selection_on_linux_restores_the_clipboard(monkeypatch, selected, expected) -> None:
    import subprocess

    from talkies import injector

    clipboard = {"value": "what the user copied"}
    keys = []

    def run(command, *, input_text=None):
        if command[:3] == ["xclip", "-selection", "clipboard"] and command[3] == "-in":
            clipboard["value"] = input_text
        elif command[0] == "xdotool" and command[1] == "key":
            keys.append(command[-1])
            if selected is not None:
                clipboard["value"] = selected  # the app copied its selection
        elif command[0] == "xdotool":
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, clipboard["value"], "")

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(injector, "active_window_id", lambda: "7")
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    assert injector.TextInjector().copy_selection() == expected
    assert keys == ["ctrl+c"]
    assert clipboard["value"] == "what the user copied"


def test_linux_paste_kept_to_its_window_stops_when_another_came_to_the_front(monkeypatch) -> None:
    clipboard = {"value": "previous"}
    keys = []

    def run(command, *, input_text=None):
        if command[-1] == "-in":
            clipboard["value"] = input_text
        elif command[-1] == "-o":
            return result(clipboard["value"])
        elif command[-1] == "getactivewindow":
            return result("11")  # not the window the command started in
        elif command[:2] == ["xdotool", "key"]:
            keys.append(command[-1])
        return result()

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    instance = injector.TextInjector(restore_delay_ms=0)
    with pytest.raises(injector.FocusChanged):
        instance.inject("rewritten", target_window_id="10", same_target=True)
    assert keys == []  # nothing pasted over the other window's selection
    assert clipboard["value"] == "rewritten"  # left for the user to paste

    # A dictation still follows the focus.
    instance.inject("dictated", target_window_id="10")
    assert keys == ["ctrl+v"] and clipboard["value"] == "rewritten"


def test_mac_paste_kept_to_its_app_stops_when_another_came_to_the_front(monkeypatch) -> None:
    from talkies import macos

    writes, pastes = [], []
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": True})
    monkeypatch.setattr(macos, "read_clipboard", lambda: "previous")
    board = _FakeBoard([])

    def pbcopy(text: str, *, temporary: bool = False) -> bool:
        writes.append((text, temporary))
        board.count += 1
        return True

    monkeypatch.setattr(macos, "write_clipboard", pbcopy)
    monkeypatch.setattr(macos, "frontmost_app", lambda: ("77", "Mail"))
    monkeypatch.setattr(macos, "send_paste", lambda: pastes.append(True))
    monkeypatch.setattr(injector, "_general_pasteboard", lambda: board)
    instance = injector.TextInjector(restore_delay_ms=0)
    with pytest.raises(injector.FocusChanged, match="clipboard"):
        instance.inject("rewritten", target_window_id="42", same_target=True)
    assert pastes == [] and writes == [
        ("rewritten", True),
        ("rewritten", False),  # left on the clipboard: an ordinary copy, not restored over
    ]


def test_copy_selection_on_linux_puts_a_copied_image_back(monkeypatch) -> None:
    clipboard: dict[str, object] = {"type": "image/png", "value": b"\x89PNG screenshot"}
    keys = []

    def run(command, *, input_text=None):
        if command[0] == "xdotool":
            keys.append(command[-1])
            clipboard.update(type="text", value="picked text")
            return result()
        if command[-1] == "-in":
            clipboard.update(type="text", value=input_text)
            return result()
        if command[-3:] == ["-t", "TARGETS", "-o"]:
            return result(f"TARGETS\nTIMESTAMP\n{clipboard['type']}\n")
        if clipboard["type"] != "text":
            return result(returncode=1)  # no text on the clipboard
        return result(str(clipboard["value"]))

    def run_bytes(command, *, data=None):
        if data is not None:
            clipboard.update(type=command[-2], value=data)
            return b""
        return clipboard["value"] if command[-2] == clipboard["type"] else None

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector, "_run_bytes", run_bytes)
    monkeypatch.setattr(injector.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(injector, "active_window_id", lambda: "7")
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    assert injector.TextInjector().copy_selection() == "picked text"
    assert keys == ["ctrl+c"]
    assert clipboard == {"type": "image/png", "value": b"\x89PNG screenshot"}


class _FakeItem:
    def __init__(self, kinds=None) -> None:
        self.kinds = dict(kinds or {})

    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self

    def types(self):
        return list(self.kinds)

    def dataForType_(self, kind):
        return self.kinds.get(kind)

    def setData_forType_(self, data, kind) -> None:
        self.kinds[kind] = data


class _FakeBoard:
    def __init__(self, items) -> None:
        self.items = items
        self.count = 0

    def changeCount(self):
        return self.count

    def pasteboardItems(self):
        return self.items

    def stringForType_(self, kind):
        return next((i.kinds[kind] for i in self.items if kind in i.kinds), None)

    def clearContents(self) -> None:
        self.items = []
        self.count += 1

    def writeObjects_(self, items) -> None:
        self.items = list(items)
        self.count += 1


def test_copy_selection_on_a_mac_puts_a_copied_image_back(monkeypatch) -> None:
    import sys
    import types

    from talkies import macos

    screenshot = {"public.png": b"\x89PNG", "public.tiff": b"II*\x00"}
    board = _FakeBoard([_FakeItem(screenshot)])
    appkit = types.SimpleNamespace(
        NSPasteboard=types.SimpleNamespace(generalPasteboard=lambda: board),
        NSPasteboardTypeString="public.utf8-plain-text",
        NSPasteboardItem=_FakeItem,
    )

    def copy() -> None:  # the app copies its selection over the screenshot
        board.items = [_FakeItem({"public.utf8-plain-text": "picked text"})]
        board.count += 1

    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": True})
    monkeypatch.setattr(injector, "_post_mac_copy", copy)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    assert injector.TextInjector().copy_selection() == "picked text"
    assert [item.kinds for item in board.items] == [screenshot]


def test_mac_pasteboard_snapshot_keeps_every_type() -> None:
    appkit = pytest.importorskip("AppKit")
    # A private pasteboard: the test must not touch the user's clipboard.
    board = appkit.NSPasteboard.pasteboardWithUniqueName()
    try:
        item = appkit.NSPasteboardItem.alloc().init()
        png = appkit.NSData.dataWithBytes_length_(b"\x89PNG\r\n", 6)
        item.setData_forType_(png, "public.png")
        board.clearContents()
        board.writeObjects_([item])
        saved = injector._mac_pasteboard_items(board)
        board.clearContents()
        board.setString_forType_("selected", appkit.NSPasteboardTypeString)
        injector._mac_restore_pasteboard(board, saved)
        assert bytes(board.dataForType_("public.png")) == b"\x89PNG\r\n"
        assert board.stringForType_(appkit.NSPasteboardTypeString) is None
    finally:
        board.releaseGlobally()


def _x11(monkeypatch, windows: list[str]) -> list[list[str]]:
    """X11 tools faked: each getactivewindow answers the next of ``windows``, then the last."""

    commands: list[list[str]] = []
    answers = itertools.chain(windows, itertools.repeat(windows[-1]))
    held = {"text": None}  # what xclip was last given: the clipboard

    def run(command, *, input_text=None):
        commands.append(command)
        if command[-1] == "getactivewindow":
            return result(next(answers))
        if command[0] == "xclip" and command[-1] == "-in":
            held["text"] = input_text
        elif command[0] == "xclip" and command[-2:] == ["TARGETS", "-o"]:
            return result("TARGETS\nUTF8_STRING\n" if held["text"] is not None else "")
        elif command[0] == "xclip" and command[-1] == "-o" and held["text"] is not None:
            return result(held["text"])
        return result()

    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector, "SUBMIT_DELAY_SECONDS", 0)
    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    return commands


def test_return_follows_the_paste_in_the_same_window(monkeypatch) -> None:
    commands = _x11(monkeypatch, ["10", "10"])
    instance = injector.TextInjector(restore_delay_ms=0)
    assert instance.inject("hi", target_window_id="10", submit=True) is True
    assert ["xdotool", "key", "--clearmodifiers", "Return"] in commands


def test_return_is_not_pressed_when_focus_moves_after_the_paste(monkeypatch) -> None:
    # Pasted into chat A; by the time Return was due chat B was in front with its own draft.
    commands = _x11(monkeypatch, ["10", "20"])
    instance = injector.TextInjector(restore_delay_ms=0)
    assert instance.inject("hi", target_window_id="10", submit=True) is False
    assert ["xdotool", "key", "--clearmodifiers", "Return"] not in commands


def test_return_is_not_pressed_when_the_paste_went_to_another_window(monkeypatch) -> None:
    commands = _x11(monkeypatch, ["20", "20"])
    instance = injector.TextInjector(restore_delay_ms=0)
    assert instance.inject("hi", target_window_id="10", submit=True) is False
    assert ["xdotool", "key", "--clearmodifiers", "Return"] not in commands
    assert injector.TextInjector().press_return("10") is False


@pytest.mark.parametrize(
    "name",
    [
        "com.mitchellh.ghostty",
        "org.wezfurlong.wezterm",
        "Xfce4-terminal",
        "com.raggesilver.BlackBox",
        "org.gnome.Ptyxis",
        "Mate-terminal",
    ],
)
def test_terminals_under_x11_get_the_keys_that_paste_there(monkeypatch, name) -> None:
    """Ctrl+V is no paste in a terminal: what was said to a coding agent never arrived."""

    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/usr/bin/xprop")
    monkeypatch.setattr(
        injector, "_run", lambda _command: result(f'WM_CLASS(STRING) = "{name}", "{name}"\n')
    )
    assert injector.active_window_paste_shortcut("10") == "ctrl+shift+v"
