"""The accessibility bus asked directly (atspi_bus.py), by the code that used to ask libatspi:
an invented desktop answers each D-Bus call as at-spi2-core documents it."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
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


# ---- a helper that stays for a whole paste -------------------------------------------------------


def _stay(*asked: list[str], between=None) -> list[tuple[int, object]]:
    """What a staying helper answers, one question after another; ``between`` runs before each."""

    def lines():
        for number, args in enumerate(asked):
            if between is not None:
                between(number)
            yield json.dumps(args) + "\n"

    out = io.StringIO()
    assert linux_context.stay_here(lines(), out) == 0
    answers = [json.loads(line) for line in out.getvalue().splitlines()]
    return [(one["code"], json.loads(one["out"] or "null")) for one in answers]


@pytest.fixture(autouse=True)
def nothing_seen_yet(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "_seen", {})


def test_a_staying_helper_says_at_once_whether_the_keyboard_is_still_there(monkeypatch) -> None:
    desk = _desktop(monkeypatch)
    focus, still = ["focus", "--pid", "40"], ["still"]
    asked: list[int] = []

    def between(number: int) -> None:
        asked.append(len(desk.asked))
        if number == 4:  # another tab of the same window
            desk.nodes[":1.4", "/body"]["states"] = (7,)

    answers = _stay(still, focus, still, focus, still, focus, between=between)
    assert answers[0] == (0, None)  # nothing was read yet
    assert answers[1] == answers[3] and answers[1][1]["field"] == ":1.4/body"
    assert answers[2] == (0, True) and answers[4] == (0, False)
    assert "field" not in answers[5][1]  # looked for afresh, and nothing has the keyboard
    # Two or three questions to the app, not a walk through its window.
    assert asked[3] - asked[2] <= 3 and asked[4] - asked[3] < asked[2] - asked[1]


def test_a_staying_helper_notices_another_window_in_front(monkeypatch) -> None:
    desk = _desktop(monkeypatch)
    focus, around = ["focus", "--pid", "40"], ["around", "--pid", "40"]

    def between(number: int) -> None:
        if number == 2:
            desk.nodes[":1.4", "/w"]["states"] = (25,)

    answers = _stay(focus, around, ["still"], around, between=between)
    assert answers[1:] == [(0, ["Ask ", " about it"]), (0, False), (0, None)]


# In linux_context.py's place, under this Python: counts what it is asked.
STAND_IN = """
import json, sys, time
for number, line in enumerate(sys.stdin):
    args = json.loads(line)
    if args[0] == "read":
        time.sleep(60)  # an app that doesn't answer
    said = "true" if args[0] == "still" else json.dumps({"field": args[-1], "asked": number})
    print(json.dumps({"code": 0, "out": said}), flush=True)
"""


@pytest.fixture
def started(monkeypatch, tmp_path) -> list[subprocess.Popen]:
    script = tmp_path / "helper.py"
    script.write_text(STAND_IN)
    monkeypatch.setattr(linux_context, "helper_python", lambda: sys.executable)
    begun: list[subprocess.Popen] = []

    def helper_command(python: str, action: str) -> list[str]:
        assert action == "stay"
        return [python, "-I", str(script)]

    def popen(*args, **how) -> subprocess.Popen:
        begun.append(subprocess.Popen(*args, **how))
        return begun[-1]

    monkeypatch.setattr(linux_context, "helper_command", helper_command)
    monkeypatch.setattr(linux_context.Helper.__init__, "__defaults__", (popen,))
    return begun


def test_one_helper_answers_for_the_whole_paste_and_ends_with_it(started) -> None:
    with linux_context.staying():
        assert linux_context.still_there() is None and started == []  # nothing read: not begun
        first, second = (linux_context.focus(pid=pid) for pid in (40, 41))
        with linux_context.staying():  # a paste within going back
            assert linux_context.still_there() is True
    assert (first["asked"], second["asked"]) == (0, 1) and second["field"] == "41"
    assert len(started) == 1 and started[0].wait(10) == 0
    assert linux_context.still_there() is None


def test_a_helper_stuck_in_an_app_is_ended_and_the_next_question_starts_another(started) -> None:
    with linux_context.staying():
        first = linux_context.focus(pid=40)
        assert linux_context.read(timeout=0.2) == []
        assert started[0].wait(10) != 0
        assert linux_context.focus(pid=40)["asked"] == first["asked"] == 0
        started[1].kill()
        started[1].wait(10)
        assert linux_context.focus(pid=40) is None  # it had ended: not known
        assert linux_context.focus(pid=40)["asked"] == 0
    assert len(started) == 3 and started[2].wait(10) == 0


def test_another_thread_has_a_helper_of_its_own(started, monkeypatch) -> None:
    """A dictation starting meanwhile reads the screen on its own thread."""

    ran: list[list[str]] = []

    def run(command, **_how):
        ran.append(command)
        return SimpleNamespace(returncode=0, stdout='["Plan"]')

    monkeypatch.setattr(
        linux_context, "helper_command", lambda python, action: [python, "-I", "x", action]
    )
    with linux_context.staying():
        found: list = []
        thread = threading.Thread(target=lambda: found.append(linux_context.read(run=run)))
        thread.start()
        thread.join(10)
    assert found == [["Plan"]] and len(ran) == 1 and started == []
