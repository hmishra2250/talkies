"""The accessibility bus asked directly (atspi_bus.py), by the code that used to ask libatspi:
an invented desktop answers each D-Bus call as at-spi2-core documents it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from talkies import atspi_bus, linux_context

STATES = SimpleNamespace(ACTIVE=1, EDITABLE=7, FOCUSED=12, SHOWING=25, FAR=40)
ROLES = {1: "frame", 2: "panel", 3: "text", 4: "label", 5: "password-text", 60: "terminal"}
A = atspi_bus.A11Y


def _node(name="", role=2, states=(25,), children=(), text=None, caret=0, selected=None):
    return {
        "name": name,
        "role": role,
        "states": states,
        "children": list(children),
        "text": text,
        "caret": caret,
        "selected": selected,
    }


class Desktop:
    """org.a11y.atspi over D-Bus: {(bus name, path): node}. Every call is noted."""

    def __init__(self, nodes: dict, pids: dict[str, int], *, all_at_once: bool = True) -> None:
        self.nodes, self.pids, self.all_at_once = nodes, pids, all_at_once
        self.asked: list[tuple] = []
        self.focused = None

    def call_sync(self, name, path, interface, member, asked, _type, _flags, timeout, _cancel):
        assert timeout == atspi_bus.TIMEOUT_MS  # a hung app never holds a dictation up
        self.asked.append((name, path, f"{interface}.{member}"))
        answer = self._answer(name, path, member, asked[1] if asked else ())
        return SimpleNamespace(unpack=lambda: answer)

    def _answer(self, name, path, member, values):
        if member == "GetConnectionUnixProcessID":
            return (self.pids[values[0]],)
        node = self.nodes[name, path]
        if member == "Get":
            return {
                "Name": (node["name"],),
                "Description": ("",),
                "ChildCount": (len(node["children"]),),
                "CharacterCount": (len(node["text"] or ""),),
                "CaretOffset": (node["caret"],),
            }[values[1]]
        if member == "GetChildren":
            if not self.all_at_once:
                return ([],)  # an app that doesn't give them so
            return (node["children"],)
        if member == "GetState":
            bits = sum(1 << state for state in node["states"])
            return ([bits & 0xFFFFFFFF, bits >> 32],)
        if member == "GrabFocus":
            self.focused = path
            return (True,)
        return {
            "GetChildAtIndex": lambda: (node["children"][values[0]],),
            "GetRole": lambda: (node["role"],),
            "GetInterfaces": lambda: (
                [f"{A}Accessible", *([f"{A}Text"] if node["text"] is not None else [])],
            ),
            "GetText": lambda: (node["text"][values[0] : values[1]],),
            "GetNSelections": lambda: (int(node["selected"] is not None),),
            "GetSelection": lambda: node["selected"],
        }[member]()


def _desktop(monkeypatch, *, all_at_once: bool = True, role: int = 3) -> Desktop:
    registry, editor, other = f"{A}Registry", ":1.4", ":1.9"
    nodes = {
        (registry, atspi_bus.ROOT): _node(children=[(other, "/r"), (editor, "/r")]),
        (other, "/r"): _node("other", children=[(other, "/w")]),
        (other, "/w"): _node("Elsewhere", 1, (1, 25)),
        (editor, "/r"): _node("editor", children=[(editor, "/w"), (editor, atspi_bus.NULL)]),
        (editor, "/w"): _node("Plan", 1, (1, 25), [(editor, "/label"), (editor, "/panel")]),
        (editor, "/label"): _node("To Priya", 4),
        (editor, "/panel"): _node(children=[(editor, "/body")]),
        (editor, "/body"): _node(
            "Body", role, (7, 12, 25, 40), text="Ask Priya about it", caret=9, selected=(4, 9)
        ),
    }
    desk = Desktop(nodes, {editor: 40, other: 90}, all_at_once=all_at_once)
    bus = atspi_bus.Bus(desk, lambda signature, values: (signature, values))
    nicks = lambda number: SimpleNamespace(value_nick=ROLES[number])  # noqa: E731
    monkeypatch.setattr(atspi_bus, "enums", lambda: SimpleNamespace(Role=nicks))
    monkeypatch.setattr(linux_context, "_atspi", lambda: atspi_bus.over(bus, STATES))
    return desk


@pytest.mark.parametrize("all_at_once", [True, False])
def test_the_field_its_selection_and_the_words_shown_are_read_over_the_bus(
    monkeypatch, all_at_once
) -> None:
    desk = _desktop(monkeypatch, all_at_once=all_at_once)
    assert linux_context.focus_here(pid=40) == {
        "window": ":1.4/w",
        "title": "Plan",
        "field": ":1.4/body",
        "label": "Body",
        "writable": True,
        "span": [4, 5],
    }
    assert linux_context.around_cursor_here(pid=40) == ["Ask ", " about it"]
    # The focused field's text once, though it is met again among what the window shows.
    assert linux_context.read_here(pid=40) == ["Ask Priya about it", "Plan", "To Priya"]
    # Only the bus is spoken to: asked for a connection of its own, an old app keeps it open.
    assert not any("GetApplicationBusAddress" in method for *_who, method in desk.asked)
    assert linux_context.focus_field_here(":1.4/body", 40) and desk.focused == "/body"
    assert linux_context.focus_here(pid=7) == {}  # not in front


def test_a_password_isnt_read_over_the_bus_either(monkeypatch) -> None:
    desk = _desktop(monkeypatch, role=5)
    assert linux_context.around_cursor_here(pid=40) is None
    assert linux_context.read_here(pid=40) == ["Plan", "To Priya"]
    assert not any(method.endswith("GetText") for *_who, method in desk.asked)


class TestTheFieldWatched:
    """linux_context.AtspiField, which the watch for fixes reads (test_field_watch.py has a
    stand-in for it): a terminal gives all it has scrolled past, and only its end is read."""

    LIMIT = linux_context.VALUE_LIMIT
    LINE = "$ claude\n> ask Kriya about it"

    def terminal(self, monkeypatch, text: str, caret: int, role: int = 60):
        desk = _desktop(monkeypatch, role=role)
        body = desk.nodes[":1.4", "/body"]
        body.update(text=text, caret=caret)
        return body, linux_context.AtspiField(linux_context._atspi(), 40)

    def test_a_long_text_is_read_from_its_end_and_the_cursor_counted_from_there(
        self, monkeypatch
    ) -> None:
        above = "".join(f"line {number}\n" for number in range(30_000))
        text = above + self.LINE
        assert len(text) > self.LIMIT + 1000
        body, field = self.terminal(monkeypatch, text, len(text) - len(" about it"))
        read = field.read()
        assert len(read) == self.LIMIT and read == text[-self.LIMIT :]
        assert read[: field.cursor()].endswith("> ask Kriya")
        assert field.focused()

        # More is written: the part read moves along, and the cursor with it.
        body["text"] = text = text + "\n" + "* reading the code\n" * 50 + "> "
        body["caret"] = len(text)
        assert field.read() == text[-self.LIMIT :] and field.cursor() == self.LIMIT
        body["caret"] = 12  # scrolled up, before the part that was read
        assert field.cursor() == 0

    @pytest.mark.parametrize("over", [0, 1])
    def test_at_the_limit(self, monkeypatch, over: int) -> None:
        text = "a" + "b" * (self.LIMIT + over - 1)
        _, field = self.terminal(monkeypatch, text, len(text))
        assert field.read() == text[over:] and field.cursor() == self.LIMIT

    def test_a_short_text_is_read_whole(self, monkeypatch) -> None:
        _, field = self.terminal(monkeypatch, self.LINE, 5)
        assert (field.read(), field.cursor()) == (self.LINE, 5)

    def test_nothing_is_read_where_nothing_may_or_can_be(self, monkeypatch) -> None:
        body, field = self.terminal(monkeypatch, "hunter2", 7, role=5)
        assert field.read() is None  # a password
        body, field = self.terminal(monkeypatch, self.LINE, 5)
        body["text"] = None  # it has no text any more
        assert field.read() is None
        elsewhere = linux_context.AtspiField(linux_context._atspi(), 7)  # not in front
        assert (elsewhere.read(), elsewhere.cursor(), elsewhere.focused()) == (None, None, False)


def test_states_past_the_first_word_are_told_apart() -> None:
    states = atspi_bus.States([1 << 7, 1 << 8])
    assert [n for n in range(64) if states.contains(n)] == [7, 40]
