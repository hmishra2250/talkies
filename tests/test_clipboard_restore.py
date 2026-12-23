"""A paste leaves the clipboard as the user had it: every format put back, and never over a
copy made while Talkies waited to put it back.

The Mac's pasteboard and the Linux clipboard tools are faked: no test touches the real one.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from test_edit_targeting import HTML, PLAIN, RTF, X11World
from test_injector import _FakeBoard, _FakeItem

from talkies import injector, macos, wayland

# --- the clipboard put back as it was (macOS) ---------------------------------------------------


RICH = {PLAIN: b"Quarterly plan", HTML: b"<b>Quarterly plan</b>", RTF: b"{\\rtf1 \\b Quarterly}"}


def _mac_board(monkeypatch, kinds: dict[str, bytes]) -> tuple[_FakeBoard, dict]:
    board = _FakeBoard([_FakeItem(kinds)])
    seen = {"pastes": 0}
    appkit = types.SimpleNamespace(
        NSPasteboard=types.SimpleNamespace(generalPasteboard=lambda: board),
        NSPasteboardTypeString=PLAIN,
        NSPasteboardItem=_FakeItem,
    )

    def pbcopy(
        text: str, *, temporary: bool = False
    ) -> bool:  # pbcopy: the clipboard holds only the text now
        board.items = [_FakeItem({PLAIN: text.encode()})]
        board.count += 1
        return True

    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda prompt=False: {"accessibility": True})
    monkeypatch.setattr(
        macos, "read_clipboard", lambda: next((i.kinds[PLAIN] for i in board.items), b"").decode()
    )
    monkeypatch.setattr(macos, "write_clipboard", pbcopy)
    monkeypatch.setattr(macos, "frontmost_app", lambda: ("42", "TextEdit"))
    monkeypatch.setattr(macos, "send_paste", lambda: seen.update(pastes=seen["pastes"] + 1))
    return board, seen


def test_a_mac_dictation_puts_back_every_format_of_a_rich_clipboard(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert seen["pastes"] == 1
    assert [item.kinds for item in board.items] == [RICH]


def test_a_mac_copy_made_before_the_restore_is_kept(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)

    def the_user_copies(_seconds) -> None:
        board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
        board.count += 1

    monkeypatch.setattr(injector.time, "sleep", the_user_copies)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert seen["pastes"] == 1
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def test_a_mac_empty_clipboard_keeps_the_dictation(monkeypatch) -> None:
    board, _seen = _mac_board(monkeypatch, {})
    board.items = []
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert [item.kinds for item in board.items] == [{PLAIN: b"hello there"}]


# --- the clipboard put back as it was (Linux) ---------------------------------------------------


X11_RICH = {"UTF8_STRING": b"Quarterly plan", "text/html": b"<b>Quarterly plan</b>"}


def test_an_x11_dictation_puts_back_every_format(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.keys == ["ctrl+v"]
    assert x11.clipboard == X11_RICH


def test_an_x11_copy_made_before_the_restore_is_kept(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    x11.on_sleep = lambda: setattr(x11, "clipboard", {"UTF8_STRING": b"copied meanwhile"})
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard == {"UTF8_STRING": b"copied meanwhile"}


def test_an_x11_image_alone_goes_back_through_xclip(monkeypatch) -> None:
    x11 = X11World(clipboard={"image/png": b"\x89PNG"}).install(monkeypatch)
    monkeypatch.setattr(injector, "_own_clipboard", lambda *_a: pytest.fail("not needed"))
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard == {"image/png": b"\x89PNG"}


def test_x11_without_the_gtk_helper_puts_back_the_text(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    monkeypatch.setattr(injector, "_own_clipboard", lambda *_a: False)
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard == {"UTF8_STRING": b"Quarterly plan"}


class FakeHelper:
    """The Wayland helper's clipboard, as the portal shares it."""

    def __init__(self, held: dict[str, bytes]) -> None:
        self.held = dict(held)
        self.pressed: list[str] = []
        self.on_press = None

    def request(self, op, timeout=None, **fields):
        import base64

        if op == "focused":
            return {"ok": True, "app": {"pid": 7, "name": "gedit"}}
        if op == "keys":
            self.pressed.append(fields["combo"])
            return {"ok": True}
        if op == "set_clipboard":
            if "expect" in fields:  # as the helper: only over what the caller saw there
                now = {k: v for k, v in self.request("get_clipboard", all=True).items()}
                now.pop("ok", None)
                if now != fields["expect"]:
                    raise wayland.HelperError("The clipboard changed", "changed")
            if "text" in fields:
                self.held = {"text/plain;charset=utf-8": fields["text"].encode()}
            elif "types" in fields:
                self.held = {k: base64.b64decode(v) for k, v in fields["types"].items()}
            else:
                self.held = {fields["type"]: base64.b64decode(fields["data"])}
            return {"ok": True}
        if op == "get_clipboard":
            if not self.held:
                return {"ok": True, "empty": True}
            text = self.held.get("text/plain;charset=utf-8")
            others = {k: v for k, v in self.held.items() if not k.startswith("text/plain")}
            if fields.get("all") and others:
                return {
                    "ok": True,
                    "types": {k: base64.b64encode(v).decode() for k, v in self.held.items()},
                }
            if text is not None:
                return {"ok": True, "text": text.decode()}
            kind, data = next(iter(self.held.items()))
            return {"ok": True, "type": kind, "data": base64.b64encode(data).decode()}
        raise AssertionError(op)


def _wayland(monkeypatch, held: dict[str, bytes]) -> FakeHelper:
    fake = FakeHelper(held)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "helper", lambda: fake)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: fake.on_press and fake.on_press())
    return fake


WAYLAND_RICH = {"text/plain;charset=utf-8": b"Quarterly plan", "text/html": b"<b>Q</b>"}


def test_a_wayland_dictation_puts_back_every_format(monkeypatch) -> None:
    fake = _wayland(monkeypatch, WAYLAND_RICH)
    injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.pressed == ["ctrl+v"]
    assert fake.held == WAYLAND_RICH


def test_a_wayland_copy_made_before_the_restore_is_kept(monkeypatch) -> None:
    fake = _wayland(monkeypatch, WAYLAND_RICH)

    def the_user_copies() -> None:
        fake.held = {"text/plain;charset=utf-8": b"copied meanwhile"}

    fake.on_press = the_user_copies
    injector.TextInjector().inject("hello there", target_window_id="wayland:7:gedit")
    assert fake.held == {"text/plain;charset=utf-8": b"copied meanwhile"}


def test_the_wayland_helper_reads_and_offers_every_type() -> None:
    from talkies import wayland_helper

    class Portal:
        def __init__(self) -> None:
            self.offered: dict[str, bytes] = {}

        def get_clipboard_all(self):
            return {"text/plain;charset=utf-8": b"plan", "text/html": b"<b>plan</b>"}

        def get_clipboard(self):
            return ("text/plain;charset=utf-8", b"plan")

        def set_clipboard(self, offer) -> None:
            self.offered = offer

    portal = Portal()
    focus = types.SimpleNamespace()
    reply = wayland_helper.handle(portal, focus, {"op": "get_clipboard", "all": True})
    assert set(reply["types"]) == {"text/plain;charset=utf-8", "text/html"}
    assert wayland_helper.handle(portal, focus, {"op": "get_clipboard"}) == {
        "ok": True,
        "text": "plan",
    }
    wayland_helper.handle(portal, focus, {"op": "set_clipboard", "types": reply["types"]})
    assert portal.offered["text/html"] == b"<b>plan</b>"
    assert portal.offered["UTF8_STRING"] == b"plan"  # every text name GNOME may ask for


def test_the_gtk_clipboard_helper_is_handed_every_type(monkeypatch, tmp_path: Path) -> None:
    from talkies import linux_clipboard

    sent = {}

    class Process:
        def __init__(self, command, **_kwargs) -> None:
            sent["command"] = command
            self.stdin = self
            self.stdout = iter(["ready\n"])

        def write(self, data) -> None:
            sent["data"] = data

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

        def poll(self):
            return None

    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: "/usr/bin/python3")
    assert linux_clipboard.own({"text/html": b"<b>x</b>"}, popen=Process) is True
    assert sent["command"][-1] == "own"
    assert '"text/html"' in sent["data"]
    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: None)
    assert linux_clipboard.own({"text/html": b"<b>x</b>"}, popen=Process) is False


def test_a_mac_copy_made_as_talkies_writes_is_kept(monkeypatch) -> None:
    # Another copy lands between pbcopy and Talkies reading the change count.
    board, _seen = _mac_board(monkeypatch, RICH)
    pbcopy = macos.write_clipboard

    def racing_write(text: str, *, temporary: bool = False) -> bool:
        pbcopy(text, temporary=temporary)
        board.items = [_FakeItem({PLAIN: b"copied meanwhile"})]
        board.count += 1
        return True

    monkeypatch.setattr(macos, "write_clipboard", racing_write)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    with pytest.raises(injector.InjectionError):  # Command+V could paste that copy instead
        injector.TextInjector().inject("hello there", target_window_id="42")
    assert [item.kinds for item in board.items] == [{PLAIN: b"copied meanwhile"}]


def test_an_x11_copy_of_the_same_words_with_formatting_is_kept(monkeypatch) -> None:
    x11 = X11World(clipboard=X11_RICH).install(monkeypatch)
    newer = {"UTF8_STRING": b"hello there", "text/html": b"<i>hello there</i>"}
    x11.on_sleep = lambda: setattr(x11, "clipboard", dict(newer))
    injector.TextInjector().inject("hello there", target_window_id="10")
    assert x11.clipboard == newer


def test_x11_text_with_windows_line_breaks_is_still_put_back(monkeypatch) -> None:
    x11 = X11World(clipboard={"UTF8_STRING": b"before"}).install(monkeypatch)
    real_run = x11.run

    def run(command, *, input_text=None):  # xclip read in text mode: \r\n comes back as \n
        done = real_run(command, input_text=input_text)
        if command[-1] == "-o" and "-t" not in command:
            done.stdout = done.stdout.replace("\r\n", "\n")
        return done

    monkeypatch.setattr(injector, "_run", run)
    injector.TextInjector().inject("one\r\ntwo", target_window_id="10")
    assert x11.clipboard == {"UTF8_STRING": b"before"}


def test_a_large_copied_image_alone_is_still_kept() -> None:
    from talkies import linux_clipboard

    big = b"\x89PNG" + b"0" * (linux_clipboard.MAX_BYTES + 1)
    found = linux_clipboard.read_types(
        ["TARGETS", "image/png", "text/html"], {"image/png": big, "text/html": b"<b>x</b>"}.get
    )
    assert list(found) == ["image/png"]  # the image; the rest past the limit left out


def test_text_names_in_any_case_count_as_text() -> None:
    from talkies import linux_clipboard, wayland_helper

    for module in (linux_clipboard, wayland_helper):
        assert module.keep_types(["text/plain;charset=UTF-8", "text/html"]) == ["text/html"]
    reply = wayland_helper.held_reply({"text/plain;charset=UTF-8": b"plan"})
    assert reply == {"ok": True, "text": "plan"}


def test_a_gtk_helper_that_never_answers_is_stopped(monkeypatch) -> None:
    import threading

    from talkies import linux_clipboard

    stuck = threading.Event()
    seen = {}

    class Process:
        def __init__(self, *_a, **_k) -> None:
            self.stdin = self

        def write(self, _data) -> None:
            stuck.wait(5)  # a full pipe nobody reads
            raise BrokenPipeError  # as it ends when the helper is killed

        def kill(self) -> None:
            seen["killed"] = True
            stuck.set()

        def wait(self, timeout=None) -> int:
            seen["reaped"] = True
            return -9

        def poll(self):
            return None

    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: "/usr/bin/python3")
    assert linux_clipboard.own({"text/html": b"x"}, popen=Process, timeout=0.1) is False
    assert seen == {"killed": True, "reaped": True}


# --- what clipboard managers are asked to leave out ------------------------------------------------


def _marked(monkeypatch) -> list[tuple[str, bool]]:
    """Each text written to the pasteboard, and whether it was written as temporary."""

    writes: list[tuple[str, bool]] = []
    write = macos.write_clipboard

    def noted(text: str, *, temporary: bool = False) -> bool:
        writes.append((text, temporary))
        return write(text, temporary=temporary)

    monkeypatch.setattr(macos, "write_clipboard", noted)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    return writes


def test_a_mac_dictation_only_passes_through_the_clipboard(monkeypatch) -> None:
    _mac_board(monkeypatch, RICH)
    writes = _marked(monkeypatch)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert writes == [("hello there", True)]


def test_a_mac_copy_the_user_asked_for_is_an_ordinary_one(monkeypatch) -> None:
    _mac_board(monkeypatch, RICH)
    writes = _marked(monkeypatch)
    injector.TextInjector().inject("hello there", paste=False)
    # And with "restore the clipboard" off, a dictation is meant to stay there.
    injector.TextInjector(restore_clipboard=False).inject("hello again", target_window_id="42")
    assert writes == [("hello there", False), ("hello again", False)]


def test_mac_text_left_for_the_user_to_paste_is_an_ordinary_copy(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    writes = _marked(monkeypatch)
    with pytest.raises(injector.FocusChanged):
        injector.TextInjector().inject("hello there", target_window_id="7", same_target=True)
    assert seen["pastes"] == 0
    assert writes == [("hello there", True), ("hello there", False)]
    assert [item.kinds for item in board.items] == [{PLAIN: b"hello there"}]


def test_a_password_goes_back_to_this_mac_alone(monkeypatch) -> None:
    secret = {PLAIN: b"hunter2", "org.nspasteboard.ConcealedType": b""}
    board, _seen = _mac_board(monkeypatch, secret)
    sys.modules["AppKit"].NSPasteboardContentsCurrentHostOnly = 1
    options = []

    def prepare(option: int) -> int:
        options.append(option)
        return board.clearContents()

    board.prepareForNewContentsWithOptions_ = prepare
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    injector.TextInjector().inject("hello there", target_window_id="42")
    assert options == [1] and [item.kinds for item in board.items] == [secret]
