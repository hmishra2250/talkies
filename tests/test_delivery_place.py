"""Where dictated text goes: only the field it started in, in pieces a terminal's reader can
read, and never with a Return nobody asked for. Everything is faked: no real clipboard, keys or
windows."""

from __future__ import annotations

import time
import types
from dataclasses import replace

import pytest
from test_clipboard_restore import RICH, _mac_board, _wayland
from test_edit_targeting import AtspiWorld, AXWorld, X11World
from test_injector import _FakeItem, result

from talkies import apps, injector, macos, place, terminal_paste
from talkies.injector import Destination
from talkies.place import MOVED, SAME, UNKNOWN

PLAIN = "public.utf8-plain-text"
LONG = " ".join(f"word{number}" for number in range(400)) + "."

# ---- telling two places apart -----------------------------------------------------------------

FIELD = Destination("42", "win", 7, "body", (3, 0), "general - Acme", "Message #general", True)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, SAME),
        ({"span": (90, 4)}, SAME),  # the cursor moved inside the field
        ({"title": "(3) general - Acme"}, SAME),  # an unread message arrived
        ({"title": "* general - Acme (edited)"}, SAME),
        ({"target": "43"}, MOVED),
        ({"window": "other"}, MOVED),
        ({"window_number": 8}, MOVED),
        ({"field": "subject"}, MOVED),
        ({"label": "Message #random"}, MOVED),  # one box, another channel
        ({"title": "random - Acme"}, UNKNOWN),  # one field, but something changed around it
        ({"field": None}, UNKNOWN),  # it can't be read now: not a match, nor seen to differ
        ({"writable": False}, UNKNOWN),
        ({"target": None}, UNKNOWN),
    ],
)
def test_a_place_is_the_same_only_when_that_was_read(change, expected) -> None:
    assert place.compare(FIELD, replace(FIELD, **change)) == expected


def test_two_tabs_that_show_no_field_are_never_a_match() -> None:
    tab = Destination("42", "win", 7, None, None, "Inbox")
    assert place.compare(tab, tab) == UNKNOWN


TERMINAL = Destination("42", "win", 7, "shell", terminal=True, writable=True, inside=frozenset())


@pytest.mark.parametrize(
    ("start", "now", "expected"),
    [
        (TERMINAL, replace(TERMINAL, title="another folder"), SAME),
        (TERMINAL, replace(TERMINAL, field="second tab"), MOVED),
        (
            replace(TERMINAL, inside=frozenset({"ttys1 %0"})),
            replace(TERMINAL, inside=frozenset({"ttys1 %1"})),
            MOVED,
        ),
        (replace(TERMINAL, inside=None), TERMINAL, UNKNOWN),  # ssh, screen
        (replace(TERMINAL, field=None), replace(TERMINAL, field=None), UNKNOWN),
        (
            replace(TERMINAL, field=None, single=True),
            replace(TERMINAL, field=None, single=True),
            SAME,
        ),  # xterm: its window is its only terminal
    ],
)
def test_terminals_are_told_apart_by_tab_and_pane(start, now, expected) -> None:
    assert place.compare(start, now) == expected


# ---- only where it started --------------------------------------------------------------------


def _mac(monkeypatch, *, app: str = "TextEdit"):
    board, _seen = _mac_board(monkeypatch, RICH)
    world = AXWorld("A", 1, "A-body", (10, 0)).install(monkeypatch)
    sent: list[str] = []
    front = {"app": ("42", app)}
    monkeypatch.setattr(macos, "frontmost_app", lambda: front["app"])
    monkeypatch.setattr(
        macos, "send_paste", lambda: sent.append(board.items[0].kinds[PLAIN].decode())
    )
    keys: list[int] = []
    monkeypatch.setattr(injector, "_press_mac_key", keys.append)
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    return types.SimpleNamespace(board=board, world=world, sent=sent, front=front, keys=keys)


def test_a_mac_dictation_goes_into_the_field_it_started_in(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    mac.world.move("A", 1, "A-body", (0, 0))  # the cursor, not the field
    paster.inject("hello", target_window_id="42", only_in=start)
    assert mac.sent == ["hello"]


@pytest.mark.parametrize("where", [("A", 1, "A-subject", (10, 0)), ("B", 2, "B-body", (10, 0))])
def test_a_mac_dictation_is_not_pasted_into_another_field(monkeypatch, where) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    mac.world.move(*where)
    with pytest.raises(injector.NotWhereStarted) as caught:
        paster.inject("hello", target_window_id="42", only_in=start)
    assert caught.value.verdict == MOVED
    assert mac.sent == []
    assert [item.kinds for item in mac.board.items] == [RICH]  # the user's clipboard, untouched


def test_moving_as_a_mac_paste_goes_out_leaves_the_words_on_the_clipboard(monkeypatch) -> None:
    """As it says: "It is on the clipboard and in History", since either app may have had it."""

    mac = _mac(monkeypatch)
    paster = injector.TextInjector(restore_delay_ms=0)
    start = paster.capture_place("42")
    real = macos.send_paste

    def moved_just_then() -> None:
        real()
        mac.front["app"] = ("77", "Mail")

    monkeypatch.setattr(macos, "send_paste", moved_just_then)
    with pytest.raises(injector.InjectionError) as caught:
        paster.inject("hello", target_window_id="42", only_in=start)
    assert str(caught.value) == injector.PASTE_UNCERTAIN and mac.sent == ["hello"]
    assert [item.kinds for item in mac.board.items] == [{PLAIN: b"hello"}]


def test_a_field_that_cant_be_read_is_said_to_be_unchecked(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    mac.world.exposed = False
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    with pytest.raises(injector.NotWhereStarted, match="Couldn’t check the field") as caught:
        paster.inject("hello", target_window_id="42", only_in=start)
    assert caught.value.verdict == UNKNOWN
    assert mac.sent == []


def test_a_copy_made_as_the_field_is_checked_survives(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    look = paster.whereabouts

    def copies(self, started):
        mac.board.items = [_FakeItem({PLAIN: b"copied just now"})]
        mac.board.count += 1
        return look(started)

    monkeypatch.setattr(injector.TextInjector, "whereabouts", copies)
    with pytest.raises(injector.CopiedMeanwhile):
        injector.TextInjector().inject("hello", target_window_id="42", only_in=start)
    assert mac.sent == []
    assert [item.kinds for item in mac.board.items] == [{PLAIN: b"copied just now"}]


def _x11(monkeypatch, *, window_class: str = "gedit"):
    x11 = X11World(clipboard={"UTF8_STRING": b"older copy"}).install(monkeypatch)
    atspi = AtspiWorld(":1/win", ":1/body", (3, 0))
    atspi.now["writable"] = True
    atspi.install(monkeypatch)
    pasted: list[str] = []
    real = x11.run

    def run(command, *, input_text=None):
        if command[0] == "xprop":
            return result(f'WM_CLASS(STRING) = "{window_class}", "{window_class}"\n')
        if command[:2] == ["xdotool", "key"] and command[-1].endswith("+v"):
            pasted.append((x11.text() or b"").decode())
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    return types.SimpleNamespace(x11=x11, atspi=atspi, pasted=pasted)


@pytest.mark.parametrize(
    ("seen", "keys", "left"),
    [
        ([True, True], 1, b"older copy"),
        ([None, None], 1, b"older copy"),  # an app that can't be read (a terminal) is as before
        ([False], 0, b"older copy"),  # another tab, since the field was read: not pasted there
        ([True, False], 1, b"hello"),  # as the key was pressed: either may have had it
    ],
)
def test_an_x11_field_left_at_the_last_moment(monkeypatch, seen, keys, left) -> None:
    desk = _x11(monkeypatch)
    paster = injector.TextInjector(restore_delay_ms=0)
    start = paster.capture_place("10")
    asked = iter(seen)
    monkeypatch.setattr(injector, "_left_the_field", lambda: next(asked) is False)
    if False not in seen:
        paster.inject("hello", target_window_id="10", only_in=start)
    else:
        with pytest.raises(injector.InjectionError) as caught:
            paster.inject("hello", target_window_id="10", only_in=start)
        assert isinstance(caught.value, injector.NotWhereStarted) is (keys == 0)
        assert keys == 0 or str(caught.value) == injector.PASTE_UNCERTAIN
    assert len(desk.pasted) == keys and desk.x11.text() == left


def test_a_field_left_between_two_pieces_is_said_to_have_the_first(monkeypatch) -> None:
    """Never "not pasted": the first piece is in the field, and all of it on the clipboard."""

    desk = _x11(monkeypatch, window_class="xterm")
    paster = injector.TextInjector(restore_delay_ms=0, readable_terminals=True)
    start = paster.capture_place("10")
    monkeypatch.setattr(injector.TextInjector, "same_place", lambda *_places: place.SAME)
    seen = iter([False, False, True])  # before and after the first key, before the second
    monkeypatch.setattr(injector, "_left_the_field", lambda: next(seen))
    with pytest.raises(injector.PartlyPasted, match="first part"):
        paster.inject(LONG, target_window_id="10", only_in=start)
    assert len(desk.pasted) == 1 and desk.x11.text().decode() == LONG


def test_a_dictation_that_follows_you_isnt_held_to_a_field(monkeypatch) -> None:
    desk = _x11(monkeypatch)
    monkeypatch.setattr(injector, "_left_the_field", lambda: pytest.fail("not asked for"))
    injector.TextInjector(restore_delay_ms=0).inject("hello", target_window_id="10")
    assert desk.pasted == ["hello"]


def test_an_x11_dictation_is_not_pasted_into_another_field(monkeypatch) -> None:
    desk = _x11(monkeypatch)
    paster = injector.TextInjector(restore_delay_ms=0)
    start = paster.capture_place("10")
    desk.atspi.now = {**desk.atspi.now, "field": ":1/subject"}
    with pytest.raises(injector.NotWhereStarted):
        paster.inject("hello", target_window_id="10", only_in=start)
    assert desk.pasted == []
    assert desk.x11.text() == b"older copy"
    desk.atspi.now = {**desk.atspi.now, "field": ":1/body"}
    paster.inject("hello", target_window_id="10", only_in=start)
    assert desk.pasted == ["hello"]
    assert desk.x11.text() == b"older copy"


def test_without_the_setting_a_dictation_follows_the_focus_as_before(monkeypatch) -> None:
    desk = _x11(monkeypatch)
    desk.x11.window = "20"
    injector.TextInjector(restore_delay_ms=0).inject("hello", target_window_id="10")
    assert desk.pasted == ["hello"]


# ---- in pieces --------------------------------------------------------------------------------


def _pieces(count: int) -> list[str]:
    parts = terminal_paste.plan(LONG, line_breaks=False)
    assert len(parts) == count
    return parts


def test_a_long_dictation_reaches_an_x11_terminal_in_readable_pieces(monkeypatch) -> None:
    desk = _x11(monkeypatch, window_class="xterm")
    injector.TextInjector(restore_delay_ms=0, readable_terminals=True).inject(LONG)
    assert desk.pasted == _pieces(5)
    assert "".join(desk.pasted) == LONG
    assert desk.x11.text() == b"older copy"


@pytest.mark.parametrize("desktop", [_x11, _mac])
def test_with_the_clipboard_not_put_back_all_of_a_long_dictation_stays(
    monkeypatch, desktop
) -> None:
    mac = desktop is _mac
    desk = desktop(monkeypatch, **({"app": "Ghostty"} if mac else {"window_class": "xterm"}))
    injector.TextInjector(
        restore_clipboard=False, restore_delay_ms=0, readable_terminals=True
    ).inject(LONG, target_window_id="42" if mac else "10")
    if mac:
        assert desk.sent == _pieces(5)
        assert [item.kinds for item in desk.board.items] == [{PLAIN: LONG.encode()}]
    else:
        assert desk.pasted == _pieces(5) and desk.x11.text() == LONG.encode()


def test_a_long_dictation_is_one_paste_elsewhere_or_with_the_setting_off(monkeypatch) -> None:
    desk = _x11(monkeypatch)
    injector.TextInjector(restore_delay_ms=0, readable_terminals=True).inject(LONG)
    terminal = _x11(monkeypatch, window_class="xterm")
    injector.TextInjector(restore_delay_ms=0).inject(LONG)
    assert desk.pasted == [LONG]
    assert terminal.pasted == [LONG]


def test_the_rest_is_not_pasted_when_the_keyboard_moves_between_pieces(monkeypatch) -> None:
    desk = _x11(monkeypatch, window_class="xterm")
    real = injector._run

    def run(command, *, input_text=None):
        if len(desk.pasted) == 2:
            desk.x11.window = "20"
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    paster = injector.TextInjector(restore_delay_ms=0, readable_terminals=True)
    with pytest.raises(injector.PartlyPasted, match="first part"):
        paster.inject(LONG, target_window_id="10", submit=True)
    assert desk.pasted == _pieces(5)[:2]
    assert desk.x11.text() == LONG.encode()  # all of it, to paste by hand
    assert "Return" not in desk.x11.keys


def test_a_copy_made_between_pieces_survives(monkeypatch) -> None:
    desk = _x11(monkeypatch, window_class="xterm")
    real = injector._run

    def run(command, *, input_text=None):
        answer = real(command, input_text=input_text)
        if command[:2] == ["xdotool", "key"] and len(desk.pasted) == 1:
            desk.x11.clipboard = {"UTF8_STRING": b"copied just now"}
        return answer

    monkeypatch.setattr(injector, "_run", run)
    with pytest.raises(injector.PartlyPasted, match="something else was copied"):
        injector.TextInjector(restore_delay_ms=0, readable_terminals=True).inject(LONG)
    assert desk.pasted == _pieces(5)[:1]
    assert desk.x11.text() == b"copied just now"


CLASSES = {"10": "gedit", "20": "xterm"}


def _moving(monkeypatch, start: str, step: int):
    """An X11 desktop with an editor (10) and a terminal (20) where the keyboard goes from one
    to the other just before the ``step``th command Talkies runs: (window, keys, text) pasted."""

    desk = _x11(monkeypatch)
    desk.x11.window, other = start, {"10": "20", "20": "10"}[start]
    pasted: list[tuple[str, str, str]] = []
    real, ran = injector._run, [0]

    def run(command, *, input_text=None):
        ran[0] += 1
        if ran[0] == step:
            desk.x11.window = other
        if command[0] == "xprop":
            name = CLASSES[command[2]]
            return result(f'WM_CLASS(STRING) = "{name}", "{name}"\n')
        if command[:2] == ["xdotool", "key"] and command[-1].endswith("+v"):
            pasted.append((desk.x11.window, command[-1], (desk.x11.text() or b"").decode()))
        return real(command, input_text=input_text)

    monkeypatch.setattr(injector, "_run", run)
    return desk, pasted, ran


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("start", ["10", "20"])
@pytest.mark.parametrize("text", ["First line\nsecond line", LONG], ids=["short", "long"])
def test_moving_at_any_moment_of_a_paste(monkeypatch, strict, start, text) -> None:
    outcomes, step, ran = set(), 0, [1]
    while step <= ran[0]:  # until the move would come after everything Talkies did
        step += 1
        with monkeypatch.context() as patch:
            desk, pasted, ran = _moving(patch, start, step)
            paster = injector.TextInjector(restore_delay_ms=0, readable_terminals=True)
            # The field itself is told apart in the tests above: here only the window counts.
            patch.setattr(
                injector.TextInjector,
                "whereabouts",
                lambda _self, begun, desk=desk: (
                    place.SAME if desk.x11.window == begun.target else place.MOVED
                ),
            )
            only_in = Destination(start) if strict else None
            try:
                paster.inject(text, target_window_id=start, only_in=only_in)
                outcome = "pasted"
            except injector.InjectionError as exc:
                outcome = type(exc).__name__
            outcomes.add(outcome)
            windows = {window for window, _keys, _text in pasted}
            together = "".join(part for *_rest, part in pasted)
            told = text if windows == {"10"} else text.replace("\n", " ")
            for window, keys, part in pasted:
                right = "ctrl+v" if CLASSES[window] == "gedit" else "ctrl+shift+v"
                # The one moment nothing can see: a move between the last look and the key.
                # It is never called pasted, nor asked about as if nothing had gone.
                assert keys == right or outcome in ("InjectionError", "PartlyPasted"), step
                assert keys == "ctrl+v" or "\n" not in part
            if outcome == "pasted":
                assert len(windows) == 1 and together == told, (step, pasted)
                assert desk.x11.text() == b"older copy"
            else:
                assert len(together) <= len(text)  # never any of it twice
                kept = b"older copy" if outcome == "NotWhereStarted" else text.encode()
                assert desk.x11.text() == kept, (step, outcome)
            if strict and outcome in ("pasted", "NotWhereStarted"):
                assert windows <= {start}
            if outcome == "NotWhereStarted":
                assert pasted == []
    assert "pasted" in outcomes and "InjectionError" in outcomes
    assert ("NotWhereStarted" in outcomes) is strict


def test_a_long_dictation_reaches_a_mac_terminal_in_readable_pieces(monkeypatch) -> None:
    mac = _mac(monkeypatch, app="Ghostty")
    injector.TextInjector(readable_terminals=True).inject(LONG, target_window_id="42")
    assert mac.sent == _pieces(5)
    assert [item.kinds for item in mac.board.items] == [RICH]


def test_a_mac_copy_made_between_pieces_survives(monkeypatch) -> None:
    mac = _mac(monkeypatch, app="Ghostty")

    def copies(_seconds) -> None:
        if len(mac.sent) == 1:
            mac.board.items = [_FakeItem({PLAIN: b"copied just now"})]
            mac.board.count += 1

    monkeypatch.setattr(injector.time, "sleep", copies)
    with pytest.raises(injector.PartlyPasted, match="something else was copied"):
        injector.TextInjector(readable_terminals=True).inject(LONG, target_window_id="42")
    assert len(mac.sent) == 1
    assert [item.kinds for item in mac.board.items] == [{PLAIN: b"copied just now"}]


def test_a_long_dictation_reaches_a_wayland_terminal_in_readable_pieces(monkeypatch) -> None:
    fake = _wayland(monkeypatch, {"text/plain;charset=utf-8": b"older copy"})
    sent: list[str] = []
    press = fake.request

    def request(op, **fields):
        if op == "keys":
            sent.append(fake.held["text/plain;charset=utf-8"].decode())
        if op == "focused":
            return {"ok": True, "app": {"pid": 7, "name": "gnome-terminal-server"}}
        return press(op, **fields)

    monkeypatch.setattr(fake, "request", request)
    paster = injector.TextInjector(readable_terminals=True)
    paster.inject(LONG, target_window_id="wayland:7:gnome-terminal-server")
    assert sent == _pieces(5)
    assert fake.held == {"text/plain;charset=utf-8": b"older copy"}


@pytest.mark.parametrize(("known", "sent"), [(True, "one\ntwo"), (False, "one two")])
def test_a_line_break_reaches_a_terminal_only_where_it_cant_be_return(
    monkeypatch, known, sent
) -> None:
    monkeypatch.setattr(terminal_paste, "holds_line_breaks", lambda _pid: known)
    mac = _mac(monkeypatch, app="Terminal")
    injector.TextInjector().inject("one\ntwo", target_window_id="42")
    assert mac.sent == [sent]
    mac = _mac(monkeypatch)  # an editor: as always
    injector.TextInjector().inject("one\ntwo", target_window_id="42")
    assert mac.sent == ["one\ntwo"]


def test_a_line_break_alone_is_not_pasted_into_an_unknown_terminal(monkeypatch) -> None:
    monkeypatch.setattr(terminal_paste, "holds_line_breaks", lambda _pid: False)
    mac = _mac(monkeypatch, app="Terminal")
    with pytest.raises(injector.InjectionError, match="could be Return"):
        injector.TextInjector().inject("\n", target_window_id="42")
    assert mac.sent == []
    assert [item.kinds for item in mac.board.items] == [RICH]


# ---- Return -----------------------------------------------------------------------------------


def test_return_is_pressed_in_the_field_pasted_into(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    assert injector.TextInjector().inject("hello", target_window_id="42", submit=True) is True
    assert mac.keys == [injector._RETURN_KEYCODE]


def test_return_is_not_pressed_in_another_field_of_the_same_app(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paste = macos.send_paste

    def then_moves() -> None:
        paste()
        mac.world.move("B", 2, "B-body", (0, 0))

    monkeypatch.setattr(macos, "send_paste", then_moves)
    assert injector.TextInjector().inject("hello", target_window_id="42", submit=True) is False
    assert mac.sent == ["hello"]
    assert mac.keys == []


def test_with_the_strict_setting_return_needs_the_field_to_be_seen(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    paste = macos.send_paste

    def then_hides() -> None:
        paste()
        mac.world.exposed = False

    monkeypatch.setattr(macos, "send_paste", then_hides)
    sent = paster.inject("hello", target_window_id="42", submit=True, only_in=start)
    assert sent is False
    assert mac.keys == []


# ---- going back -------------------------------------------------------------------------------


def _returns(monkeypatch, mac, lands) -> None:
    """The app comes forward when asked, with the keyboard at ``lands``."""

    monkeypatch.setattr(injector, "_mac_raise", lambda _window: None)
    monkeypatch.setattr(injector, "_mac_focus", lambda _field: None)

    def forward(pid) -> None:
        mac.front["app"] = (pid, "TextEdit")
        mac.world.move(*lands)

    monkeypatch.setattr(apps, "IS_MACOS", True)
    monkeypatch.setattr(apps, "_mac_forward", forward)


def test_going_back_is_the_same_place_only_when_the_field_is_there(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    mac.front["app"] = ("77", "Safari")
    assert paster.whereabouts(start) == MOVED
    _returns(monkeypatch, mac, ("A", 1, "A-body", (0, 0)))
    assert paster.go_back(start) == SAME


def test_going_back_to_another_tab_is_not_a_return(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    mac.front["app"] = ("77", "Safari")
    _returns(monkeypatch, mac, ("A", 1, "another tab's body", (0, 0)))
    assert paster.go_back(start) == MOVED


def test_an_app_that_doesnt_come_forward_is_not_a_return(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    mac.front["app"] = ("77", "Safari")
    monkeypatch.setattr(apps, "IS_MACOS", True)
    monkeypatch.setattr(apps, "_mac_forward", lambda _pid: None)
    monkeypatch.setattr(apps, "FORWARD_SECONDS", 0)
    monkeypatch.setattr(injector, "_mac_raise", lambda _window: None)
    assert paster.go_back(start) == MOVED
    assert paster.go_back(None) == UNKNOWN


def test_bringing_an_app_forward_waits_until_it_is_seen_there(monkeypatch) -> None:
    monkeypatch.setattr(apps, "available", lambda: True)
    monkeypatch.setattr(apps, "IS_MACOS", False)
    asked: list[list[str]] = []
    monkeypatch.setattr(apps, "_run", lambda command: asked.append(command) or "")
    fronts = iter(["1", "1", "1", "20"])
    assert apps.bring_forward("20", lambda: next(fronts), seconds=5)
    assert asked == [["xdotool", "windowactivate", "20"]]
    assert not apps.bring_forward("20", lambda: "1", seconds=0.05)


def test_the_running_x11_apps_by_name_the_last_used_first(monkeypatch) -> None:
    names = {"10": "Slack", "11": "Slack", "12": "Talkies", "13": "xterm"}
    monkeypatch.setattr(apps, "available", lambda: True)
    monkeypatch.setattr(apps, "IS_MACOS", False)
    monkeypatch.setattr(
        apps, "_run", lambda _c: "_NET_CLIENT_LIST_STACKING(WINDOW): 0xd, 0xa, 0xc, 0xb\n"
    )
    monkeypatch.setattr(injector, "window_app_name", names.get)
    assert apps.running() == {"Slack": "11", "xterm": "13"}


def test_no_apps_are_offered_where_none_can_be_brought_forward(monkeypatch) -> None:
    monkeypatch.setattr(apps, "IS_MACOS", False)
    monkeypatch.setattr(apps.wayland, "is_wayland", lambda: True)
    assert apps.running() == {}
    assert not apps.bring_forward("20", lambda: "20")


# ---- Return waits for the words ---------------------------------------------------------------


READ = Destination("42", field="body")


class _Field:
    """What around_cursor reads of a field, and the clock, which moves as Talkies waits."""

    def __init__(self, monkeypatch, holds: tuple[str, str] | None, after: float, gains: str):
        self.now, self.holds, self.after, self.gains = 0.0, holds, after, gains
        monkeypatch.setattr(injector.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(injector.time, "sleep", self.wait)
        monkeypatch.setattr(
            injector.TextInjector, "around_cursor", lambda _self, _target: self.read()
        )

    def wait(self, seconds: float) -> None:
        self.now += seconds

    def read(self) -> tuple[str, str] | None:
        if self.holds is None or self.now < self.after:
            return self.holds
        return self.holds[0] + self.gains, self.holds[1]


@pytest.mark.parametrize(
    ("holds", "after", "gains", "expected"),
    [
        (("", ""), 0.4, "On my way.", True),  # a slow app: later than Return used to be pressed
        (("On my way.", ""), 0.1, "On my way.", True),  # the same words said twice
        (("On my way.", ""), 9.0, "On my way.", False),  # there before, and nothing came
        (("", ""), 0.1, "“On my way”", True),  # the app sets quotes of its own
        (("", ""), 0.1, "something else", False),
        (None, 0.0, "", None),  # a field that can't be read: the usual wait
    ],
)
def test_whether_the_words_arrived(monkeypatch, holds, after, gains, expected) -> None:
    field = _Field(monkeypatch, holds, after, gains)
    arrived = injector.TextInjector()._arrival("42", "On my way.", READ)
    assert arrived() is expected
    if expected is None:
        assert field.now == pytest.approx(injector.SUBMIT_DELAY_SECONDS)
    else:
        assert field.now <= injector.ARRIVAL_SECONDS + injector.ARRIVED_SECONDS


def test_an_app_that_doesnt_answer_is_not_asked_twice(monkeypatch) -> None:
    field = _Field(monkeypatch, None, 0.0, "")
    monkeypatch.setattr(
        injector.TextInjector, "around_cursor", lambda *_a: pytest.fail("asked for its text")
    )
    arrived = injector.TextInjector()._arrival("42", "On my way.", Destination("42"))
    assert arrived() is None and field.now == pytest.approx(injector.SUBMIT_DELAY_SECONDS)


@pytest.mark.parametrize(("arrives", "pressed"), [(True, 1), (False, 0)])
def test_return_waits_for_the_words_and_isnt_pressed_without_them(
    monkeypatch, arrives, pressed
) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    keys = []
    monkeypatch.setattr(injector, "_press_mac_key", keys.append)
    monkeypatch.setattr(injector.TextInjector, "capture_place", lambda *_a: READ)
    monkeypatch.setattr(injector.TextInjector, "same_place", lambda *_a: place.SAME)
    _Field(monkeypatch, ("", ""), 0.2 if arrives else 9.0, "On my way.")
    done = injector.TextInjector().inject("On my way.", target_window_id="42", submit=True)
    assert done is arrives and len(keys) == pressed and seen["pastes"] == 1  # never written twice
    assert [item.kinds for item in board.items] == [RICH]


# ---- the clipboard goes back afterwards -------------------------------------------------------


def test_the_pill_neednt_wait_for_the_clipboard_but_the_next_paste_does(monkeypatch) -> None:
    board, _seen = _mac_board(monkeypatch, RICH)
    instance = injector.TextInjector(restores_later=True, restore_delay_ms=200)
    began = time.monotonic()
    instance.inject("hello there", target_window_id="42")
    assert time.monotonic() - began < 0.15
    assert [item.kinds for item in board.items] != [RICH]  # the app may still be reading it
    instance.inject("and again", target_window_id="42")
    instance.settle()
    # The second paste found the user's clipboard, not the first one's text.
    assert [item.kinds for item in board.items] == [RICH]


def test_a_copy_made_before_the_clipboard_goes_back_stays(monkeypatch) -> None:
    board, _seen = _mac_board(monkeypatch, RICH)
    instance = injector.TextInjector(restores_later=True, restore_delay_ms=100)
    instance.inject("hello there", target_window_id="42")
    board.items, board.count = [_FakeItem({PLAIN: b"mine"})], board.count + 1
    instance.settle()
    assert [item.kinds for item in board.items] == [{PLAIN: b"mine"}]


def test_nothing_is_waited_for_when_no_paste_key_was_pressed(monkeypatch) -> None:
    board, seen = _mac_board(monkeypatch, RICH)
    monkeypatch.setattr(injector.time, "sleep", lambda seconds: pytest.fail(f"slept {seconds} s"))
    verdicts = iter([place.SAME, place.MOVED])  # moved as the clipboard was being prepared
    monkeypatch.setattr(injector.TextInjector, "whereabouts", lambda *_a: next(verdicts))
    with pytest.raises(injector.NotWhereStarted):
        injector.TextInjector(restores_later=True).inject(
            "hello there", target_window_id="42", only_in=Destination("42")
        )
    assert seen["pastes"] == 0 and [item.kinds for item in board.items] == [RICH]
