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


@pytest.mark.parametrize(
    "copy", [{"UTF8_STRING": b"copied since"}, {"image/png": b"a picture"}], ids=["text", "image"]
)
@pytest.mark.parametrize("nth", [1, 2])  # the whole text, or the first piece of a long one
def test_a_copy_landing_as_the_text_is_placed_is_not_written_over(monkeypatch, copy, nth) -> None:
    """Found on a real X server: it was read back as Talkies' own, and replaced."""

    from talkies import linux_clipboard

    passing = _Passing(True)
    x11 = _passes(monkeypatch, passing)
    placed: list[str] = []

    def pass_through(text: str):
        placed.append(text)
        x11.clipboard = {"UTF8_STRING": text.encode()} if len(placed) != nth else dict(copy)
        return passing

    monkeypatch.setattr(linux_clipboard, "pass_through", pass_through)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _window: "ctrl+shift+v")
    paster = injector.TextInjector(marks_passing=True, restore_delay_ms=0, readable_terminals=True)
    with pytest.raises(injector.CopiedMeanwhile):
        paster.inject(" ".join(["word"] * 400) + ".", target_window_id="10")
    assert len(placed) == nth and x11.keys == []
    assert x11.clipboard == copy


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
        if op == "asked":
            return {"ok": True, "asked": True}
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


# --- what clipboard managers are asked to leave out ---------------------------------------------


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


def test_a_password_goes_back_through_the_helper_that_can_answer_for_its_mark(monkeypatch) -> None:
    from talkies import linux_clipboard, x11_owner

    started: list[str] = []
    monkeypatch.setattr(linux_clipboard, "_owners", [])

    def popen(answer):
        class Process:
            def __init__(self, command, **_kwargs) -> None:
                started.append(Path(command[2]).name)
                self.stdin = types.SimpleNamespace(
                    write=lambda _data: None, flush=lambda: None, close=lambda: None
                )
                self.stdout = iter([answer(started[-1])])

            def kill(self) -> None:
                pass

            def poll(self) -> None:
                return None

            def wait(self, timeout=None) -> int:
                return 1

        return Process

    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: "/usr/bin/python3")
    password = {"UTF8_STRING": b"invented", "x-kde-passwordManagerHint": b"secret"}
    ready = popen(lambda _name: "ready\n")
    assert linux_clipboard.own(password, popen=ready) is True
    assert started == ["x11_owner.py"]
    # No libX11: GTK as before. A large clipboard and one with no mark: GTK straight away.
    only_gtk = popen(lambda name: "" if name == "x11_owner.py" else "ready\n")
    assert linux_clipboard.own(password, popen=only_gtk, timeout=0.2) is True
    assert started[1:] == ["x11_owner.py", "linux_clipboard.py"]
    started.clear()
    large = {**password, "image/png": b"0" * (x11_owner.MAX_BYTES + 1)}
    assert linux_clipboard.own(large, popen=ready) is True
    assert linux_clipboard.own({"text/html": b"x"}, popen=ready) is True
    assert started == ["linux_clipboard.py", "linux_clipboard.py"]


def test_the_x11_helper_answers_for_text_by_every_name() -> None:
    from talkies import x11_owner

    held = x11_owner.offer({"text/plain;charset=utf-8": "caf\u00e9".encode(), "x-mark": b"secret"})
    assert held["UTF8_STRING"] == held["text/plain"] == "caf\u00e9".encode()
    assert held["STRING"] == b"caf\xe9" and held["x-mark"] == b"secret"


# --- a dictation passing through the X11 clipboard ------------------------------------------------

# In x11_owner's place: takes the text, then says who read it for each letter added to a file.
STAND_IN = """
import json, pathlib, sys, time
line = sys.stdin.readline()
if line:
    asked = pathlib.Path({asked!r}); asked.write_text(line)
    print({says!r}, flush=True)
    seen = 0
    while asked.exists():
        reads = pathlib.Path({reads!r}).read_text()
        for who in reads[seen:]:
            print("checked" if who == "c" else "read", flush=True)
        seen = len(reads)
        time.sleep(0.01)
"""


def _stand_in(monkeypatch, tmp_path: Path, says: str = "ready"):
    import base64
    import json
    import sys

    from talkies import linux_clipboard, x11_owner

    asked, reads, script = tmp_path / "asked", tmp_path / "reads", tmp_path / "owner.py"
    reads.write_text("")
    script.write_text(STAND_IN.format(asked=str(asked), reads=str(reads), says=says))
    monkeypatch.setattr(x11_owner, "__file__", str(script))
    monkeypatch.setattr(linux_clipboard, "helper_python", lambda: sys.executable)
    monkeypatch.setattr(linux_clipboard, "_spare", [])
    monkeypatch.setattr(linux_clipboard, "_owners", [])

    def held() -> dict[str, bytes]:
        return {k: base64.b64decode(v) for k, v in json.loads(asked.read_text())["types"].items()}

    def read(who: str = "x") -> None:
        reads.write_text(reads.read_text() + who)

    return linux_clipboard, held, read, asked


def test_a_dictation_passing_through_is_marked_and_known_to_be_taken(monkeypatch, tmp_path) -> None:
    clipboard, held, read, asked = _stand_in(monkeypatch, tmp_path)
    passing = clipboard.pass_through("On my way.", timeout=10)
    assert held() == {
        "text/plain;charset=utf-8": b"On my way.",
        "x-kde-passwordManagerHint": b"secret",
    }
    assert passing.taken(0.05) is False
    read("c")  # Talkies checking what is there, before the paste key
    assert passing.taken(5) is True
    passing.forget()
    assert passing.taken(0.05) is False and passing.unasked(0) is True
    read()  # a clipboard manager, or an app that fetches every copy at once
    assert passing.taken(5) is True
    passing.forget()
    assert passing.taken(0.05) is False and passing.unasked(0) is False  # it may have it already
    read()
    assert passing.taken(5) is True and passing.taken(0) is True  # asked again: still so
    assert len(clipboard._spare) == 1  # the next one waits, started
    asked.unlink()
    clipboard._spare.pop().kill()


def test_a_helper_that_fails_leaves_the_text_to_xclip(monkeypatch, tmp_path) -> None:
    clipboard, _held, _read, _asked = _stand_in(monkeypatch, tmp_path, says="no")
    assert clipboard.pass_through("On my way.", timeout=10) is None
    assert clipboard.pass_through("") is None
    assert clipboard.pass_through("x" * 200_000) is None  # too long for one answer
    assert clipboard._spare == []


class _Passing:
    def __init__(self, takes: bool, *, read_early: bool = False) -> None:
        self.takes, self.forgot, self.read_early = takes, 0, read_early

    def forget(self) -> None:
        self.forgot += 1

    def taken(self, _seconds: float) -> bool:
        return self.takes and self.forgot > 0

    def unasked(self, seconds: float) -> bool:
        return not self.taken(seconds) and not self.read_early


def _passes(monkeypatch, passing: _Passing):
    """An X server with the user's copy on it, and ``passing`` holding what Talkies pastes."""

    from test_edit_targeting import X11World

    from talkies import linux_clipboard, linux_context

    x11 = X11World(clipboard={"UTF8_STRING": b"mine"}).install(monkeypatch)
    monkeypatch.setattr(linux_context, "focus", lambda *_a, **_k: None)

    def pass_through(text: str):
        x11.clipboard = {"UTF8_STRING": text.encode(), "x-kde-passwordManagerHint": b"secret"}
        return passing

    monkeypatch.setattr(linux_clipboard, "pass_through", pass_through)
    return x11


@pytest.mark.parametrize("takes", [True, False])
def test_return_waits_until_an_app_has_taken_the_text(monkeypatch, takes) -> None:
    x11 = _passes(monkeypatch, _Passing(takes))
    paster = injector.TextInjector(marks_passing=True)
    assert paster.inject("On my way.", target_window_id="10", submit=True) is takes
    assert x11.keys == ["ctrl+v", "Return"][: 1 + takes]  # and never pasted again
    # Text that no app asked for wasn't pasted: it is left for the user, as an ordinary copy.
    assert x11.clipboard == {"UTF8_STRING": b"mine" if takes else b"On my way."}

    # So is text that isn't pasted at all, without the mark.
    x11.window = "20"
    with pytest.raises(injector.FocusChanged):
        paster.inject("For later", target_window_id="10", same_target=True)
    assert x11.clipboard == {"UTF8_STRING": b"For later"}


@pytest.mark.parametrize(
    ("takes", "read_early", "said"), [(True, False, 0), (False, False, 1), (False, True, 0)]
)
def test_words_no_app_asked_for_stay_on_the_clipboard_and_it_is_said(
    monkeypatch, takes, read_early, said
) -> None:
    x11 = _passes(monkeypatch, _Passing(takes, read_early=read_early))
    told: list[bool] = []
    paster = injector.TextInjector(
        marks_passing=True,
        restores_later=True,
        restore_delay_ms=0,
        on_unasked=lambda _at, there: told.append(there),
    )
    paster.inject("On my way.", target_window_id="10")
    paster.settle()
    assert told == [True] * said and x11.keys == ["ctrl+v"]
    # What read it early may have pasted that, so then the user's copy goes back.
    assert x11.clipboard == {"UTF8_STRING": b"On my way." if said else b"mine"}


def test_a_copy_made_while_no_app_asked_is_not_written_over(monkeypatch) -> None:
    passing = _Passing(False)
    x11 = _passes(monkeypatch, passing)

    def copied_meanwhile(_seconds: float) -> bool:
        x11.clipboard = {"UTF8_STRING": b"copied since"}
        return True

    passing.unasked = copied_meanwhile
    told: list[bool] = []
    injector.TextInjector(
        marks_passing=True, restore_delay_ms=0, on_unasked=lambda _at, there: told.append(there)
    ).inject("On my way.", target_window_id="10")
    assert x11.clipboard == {"UTF8_STRING": b"copied since"}
    assert told == [False]  # never "the words are on the clipboard"
