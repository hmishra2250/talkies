"""The coding agents that wait (agents.py): who is counted and for how long, the way to one, and
the way back. The programs, their terminals and the desktop are invented; the hook is the real one,
and the Talkies it tells a service in the same process."""

from __future__ import annotations

import io
import json
import os
import sys
from types import SimpleNamespace

import pytest
from test_landing import Desk, _dictate
from test_service import service

from talkies import agent_waiting, agents, apps, macos_app, terminals
from talkies.project_folder import Process
from talkies.terminals import Before, Reached

HOOK = 100  # the hook's process, under a shell, under the agent
CODE, TERMINAL = "42", "77"
ON_MAC = sys.platform == "darwin"  # talkies.platform is patched in tests
EDITOR = (CODE, "one", "body")


class Computer:
    """Programs with terminals, whose times move when something is typed or written there."""

    def __init__(self) -> None:
        self.programs: dict[int, Process] = {}
        self.began: dict[int, float] = {}
        self.times: dict[str, list[int]] = {}
        self.now = 1000.0

    def agent(self, pid: int, name: str = "claude", *, device: str | None = None) -> str:
        device = f"/dev/ttys{pid:03}" if device is None else device
        self.programs[pid] = Process(pid, 1, name, device, bool(device))
        self.began[pid] = float(pid)
        self.times[device] = [1, 1]
        return device

    def hook(self, pid: int) -> None:
        """What Claude Code starts for a hook: a shell, and Talkies' command in it."""

        self.programs[HOOK - 1] = Process(HOOK - 1, pid, "sh")
        self.programs[HOOK] = Process(HOOK, HOOK - 1, "python3.12")

    def one(self, pid: int) -> Process | None:
        return self.programs.get(pid)

    def started(self, pid: int) -> float:
        return self.began.get(pid, 0.0)

    def stat(self, device: str) -> SimpleNamespace:
        read, written = self.times[device]
        return SimpleNamespace(st_atime_ns=read, st_mtime_ns=written)

    def writes(self, pid: int) -> None:
        self.times[self.programs[pid].terminal][1] += 1

    def types(self, pid: int) -> None:
        """What is typed is read, and then shown."""

        self.times[self.programs[pid].terminal][0] += 1
        self.writes(pid)


class Terminals:
    """terminals.Terminals, without a terminal: every agent has a tab in one app."""

    def __init__(self, desk: Desk) -> None:
        self.desk = desk
        self.trouble: dict[int, str] = {}
        self.back: list[list[Before]] = []

    def reach(self, pid: int, _socket: str = "") -> Reached:
        trouble = self.trouble.get(pid, "")
        reached = Reached(trouble, "Terminal", TERMINAL, (Before("Terminal", self.desk.at[1]),))
        if reached.moved:
            self.desk.at = (TERMINAL, f"tab {pid}", "prompt")
        return reached

    def put_back(self, before: list[Before]) -> None:
        self.back.append(before)
        self.desk.at = (TERMINAL, before[0].shown, "prompt")


@pytest.fixture
def computer() -> Computer:
    return Computer()


@pytest.fixture
def pills() -> list[dict]:
    return []


@pytest.fixture
def talkies(tmp_path, monkeypatch, computer, pills):
    instance = service(tmp_path, monkeypatch)
    instance.injector = desk = Desk()
    desk.at = EDITOR
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    monkeypatch.setattr(instance, "_watch_edits", lambda *_args: None)
    monkeypatch.setattr(apps, "available", lambda: True)
    instance.agents = agents.Agents(
        instance,
        shown=Terminals(desk),
        say=pills.append,
        app_name={CODE: "Code", TERMINAL: "Terminal"}.get,
        processes=lambda: computer,
        clock=lambda: computer.now,
        times=computer.stat,
        still=0.5,
        pause=lambda _seconds: None,
    )
    return instance


def wait(talkies, computer, pid: int, event: dict | None = None, folder: str = "webshop") -> dict:
    """The agent ``pid`` runs its hook, as Claude Code does."""

    computer.hook(pid)
    told: list[dict] = []
    given = {
        "hook_event_name": "Notification",
        "notification_type": "elicitation_dialog",
        "cwd": f"/Users/you/code/{folder}",
        **(event or {}),
    }

    def tell(message: dict) -> None:
        told.append(talkies.handle({**message, "pid": HOOK}))

    stdin = io.StringIO(json.dumps(given))
    assert agent_waiting.run(stdin=stdin, show=lambda *_words: None, tell=tell) == 0
    return told[0]


def pass_time(talkies, computer, seconds: int, each=lambda: None) -> None:
    for _ in range(seconds):
        computer.now += 1
        each()
        talkies.agents.tick()


def rows(talkies) -> list[str]:
    return [
        row["text"] for row in talkies.handle({"command": "status", "menu": True})["menu"]["agents"]
    ]


# ---- who waits -----------------------------------------------------------------------------------


def test_the_menu_has_a_row_for_each_that_waits_the_longest_first(talkies, computer) -> None:
    assert rows(talkies) == [] and not talkies.agents.up()
    for pid, folder in ((11, "webshop"), (12, "api")):
        computer.agent(pid)
        assert wait(talkies, computer, pid, folder=folder) == {"ok": True, "counted": True}
        pass_time(talkies, computer, 180)
    assert rows(talkies) == [
        "webshop, Claude Code, has a question, 6 min",
        "api, Claude Code, has a question, 3 min",
    ]
    # The same agent again is the same wait, for the reason it gives now.
    wait(talkies, computer, 11, {"notification_type": "permission_prompt"})
    assert rows(talkies)[0] == "webshop, Claude Code, needs your permission, 6 min"
    assert len(rows(talkies)) == 2


def test_codex_and_a_codex_without_a_folder(talkies, computer) -> None:
    computer.agent(11, "codex")
    computer.hook(11)
    turn = json.dumps({"type": "agent-turn-complete"})
    agent_waiting.run(
        turn,
        show=lambda *_words: None,
        tell=lambda message: talkies.handle({**message, "pid": HOOK}),
    )
    assert rows(talkies) == ["Codex, has finished, just now"]


@pytest.mark.parametrize(
    ("seconds", "said"),
    [(-5, "just now"), (59, "just now"), (240, "4 min"), (3600, "1 h"), (4320, "1 h 12 min")],
)
def test_how_long_it_has_waited(seconds, said) -> None:
    assert agents.ago(seconds) == said


def test_one_that_has_ended_is_gone_at_the_next_look(talkies, computer) -> None:
    computer.agent(11)
    wait(talkies, computer, 11)
    del computer.programs[11]
    pass_time(talkies, computer, 1)
    assert rows(talkies) == [] and not talkies.agents.up()


def test_a_later_program_with_its_number_is_not_it(talkies, computer) -> None:
    computer.agent(11)
    wait(talkies, computer, 11)
    computer.began[11] = 999.0
    pass_time(talkies, computer, 1)
    assert rows(talkies) == []


def test_one_put_in_the_background_does_not_wait(talkies, computer) -> None:
    computer.agent(11)
    wait(talkies, computer, 11)
    computer.programs[11] = Process(11, 1, "claude", computer.programs[11].terminal, False)
    pass_time(talkies, computer, 1)
    assert rows(talkies) == []


def test_answered_by_hand_it_shows_that_it_works_and_drops_off(talkies, computer) -> None:
    computer.agent(11)
    wait(talkies, computer, 11)
    pass_time(talkies, computer, 60)
    assert len(rows(talkies)) == 1
    # Somebody looks at it (one redrawing), and types a long answer without sending it.
    computer.writes(11)
    pass_time(talkies, computer, 5)
    pass_time(talkies, computer, 20, lambda: computer.types(11))
    assert len(rows(talkies)) == 1
    pass_time(talkies, computer, agents.BUSY_LOOKS, lambda: computer.writes(11))
    assert rows(talkies) == []


def test_looks_in_quick_succession_are_one(talkies, computer) -> None:
    computer.agent(11)
    wait(talkies, computer, 11)
    computer.now += 1
    for _ in range(20):  # requests make the service's loop go round faster
        computer.writes(11)
        talkies.agents.tick()
    assert len(rows(talkies)) == 1


def test_a_new_message_in_the_session_ends_the_wait(talkies, computer, tmp_path) -> None:
    session = tmp_path / "session.jsonl"
    session.write_text('{"type": "assistant"}\n')
    computer.agent(11)
    wait(talkies, computer, 11, {"transcript_path": str(session)})
    with session.open("a") as file:  # its own last message, written down a moment later
        file.write('{"type": "assistant"}\n')
        file.flush()
        pass_time(talkies, computer, 3)
        file.write('{"type": "system"}\nnot json\n{"type": "us')
        file.flush()
        pass_time(talkies, computer, 3)
        assert len(rows(talkies)) == 1
        file.write('er", "message": "Keep both"}\n')
        file.flush()
    pass_time(talkies, computer, 1)
    assert rows(talkies) == []


def test_one_that_only_has_finished_is_let_go_after_an_hour(talkies, computer) -> None:
    for pid, kind in ((11, "idle_prompt"), (12, "permission_prompt")):
        computer.agent(pid)
        wait(talkies, computer, pid, {"notification_type": kind})
    pass_time(talkies, computer, 1)
    computer.now += agents.DONE_SECONDS
    talkies.agents.tick()
    assert rows(talkies) == ["webshop, Claude Code, needs your permission, 1 h"]


@pytest.mark.parametrize("name", ["login", "tmux", "sshd", "launchd"])
def test_the_command_typed_by_hand_counts_nobody(talkies, computer, name) -> None:
    computer.agent(11, name)
    assert wait(talkies, computer, 11)["counted"] is False and rows(talkies) == []


def test_an_agent_nobody_could_see_go_on_is_not_counted(talkies, computer, tmp_path) -> None:
    computer.agent(11, device="")  # in an editor's panel: no terminal
    assert wait(talkies, computer, 11)["counted"] is False
    session = tmp_path / "session.jsonl"
    session.write_text("")
    assert wait(talkies, computer, 11, {"transcript_path": str(session)})["counted"] is True


# ---- what a hook passes on -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"agent": "Claude Code; rm -rf ~"},
        {"agent": None},
        {"why": "approved everything"},
        {"why": ["has finished"]},
        *({"pid": pid} for pid in (None, "11", -1, 0, 1, True, 1 << 40, 11.0)),
    ],
)
def test_a_message_that_is_not_a_hooks_is_refused(talkies, computer, change) -> None:
    computer.agent(11)
    computer.hook(11)
    message = {"command": "agent_waits", "agent": "Codex", "why": "has finished", "pid": HOOK}
    assert talkies.handle(message)["counted"] is True
    talkies.agents._waiting.clear()
    assert talkies.handle({**message, **change})["ok"] is False and rows(talkies) == []


def test_a_folders_name_is_one_plain_short_line(talkies, computer) -> None:
    computer.agent(11)
    for folder, shown in (
        ("web\nshop\t\x1b[31m", "web shop [31m"),
        ("a\u202egnp.exe\u2066", "agnp.exe"),
        ("परियोजना", "परियोजना"),
        ("x" * 300, "x" * 30 + "…"),
        ("\x00\x07", ""),
    ):
        wait(talkies, computer, 11, folder=folder)
        expected = f"{shown}, Claude Code" if shown else "Claude Code"
        assert rows(talkies)[0].startswith(expected), folder
    message = {"command": "agent_waits", "agent": "Codex", "why": "has finished", "pid": HOOK}
    assert talkies.handle({**message, "folder": {"a": 1}, "tmux": 7, "session": []})["ok"]


def test_only_a_file_of_the_users_own_is_a_session(tmp_path) -> None:
    kept = tmp_path / "s.jsonl"
    kept.write_text("")
    assert agents.Session.at(str(kept)) is not None
    (tmp_path / "link.jsonl").symlink_to(kept)
    (tmp_path / "folder.jsonl").mkdir()
    os.mkfifo(tmp_path / "pipe.jsonl")
    for given in (
        *(tmp_path / "link.jsonl", tmp_path / "folder.jsonl", tmp_path / "pipe.jsonl"),
        *(tmp_path / "gone.jsonl", "/dev/zero", "/etc/passwd", "s.jsonl", "a\x00.jsonl"),
        *("/" + "x" * 2000 + ".jsonl", "/tmp/\n.jsonl"),
    ):
        assert agents.Session.at(str(given)) is None, given
    assert agents.Session.at(None) is None and agents.Session.at(7) is None


def test_talkies_forgets_nobody_for_twenty_others(talkies, computer) -> None:
    for pid in range(11, 11 + agents.MOST + 5):
        computer.agent(pid)
        wait(talkies, computer, pid)
    assert len(rows(talkies)) == agents.MOST


# ---- there ---------------------------------------------------------------------------------------


@pytest.fixture
def three(talkies, computer):
    """Three wait; the first the longest."""

    for pid, folder in ((11, "webshop"), (12, "api"), (13, "docs")):
        computer.agent(pid)
        wait(talkies, computer, pid, folder=folder)
        pass_time(talkies, computer, 120)
    return talkies


def test_the_key_goes_from_one_to_the_next_and_then_back(three, pills) -> None:
    desk = three.injector
    for tab, said in (
        ("tab 11", ("webshop", "Claude Code has a question · 6 min")),
        ("tab 12", ("api", "Claude Code has a question · 4 min")),
        ("tab 13", ("docs", "Claude Code has a question · 2 min")),
    ):
        three.agents.go()
        assert desk.at == (TERMINAL, tab, "prompt")
        assert (pills[-1]["message"], pills[-1]["detail"]) == said and pills[-1]["kind"] == "agent"
    three.agents.go()
    assert desk.at == EDITOR and pills[-1]["message"] == "Back in Code"
    assert three.agents._terminals.back == []  # the terminal stays as it was left
    assert len(rows(three)) == 3  # nobody was answered
    three.agents.go()
    assert desk.at[1] == "tab 11"  # a new round


def test_the_menu_goes_to_the_one_chosen(three, monkeypatch) -> None:
    monkeypatch.setattr(agents.threading, "Thread", _AtOnce)
    menu = three.handle({"command": "status", "menu": True})["menu"]
    three.injector.at = EDITOR
    assert three.handle({"command": "go_to_agent", "id": menu["agents"][1]["id"]})["ok"]
    assert three.injector.at[1] == "tab 12"
    for wrong in (None, "2", True):
        assert three.handle({"command": "go_to_agent", "id": wrong})["ok"] is False


class _AtOnce:
    def __init__(self, target, args, **_how) -> None:
        self.start = lambda: target(*args)


def test_the_key_answers_at_once_and_with_nobody_waiting_does_nothing(talkies, pills) -> None:
    talkies._operation_lock.acquire()  # a dictation is being finished
    try:
        answer = talkies.handle({"command": "next_agent"})
    finally:
        talkies._operation_lock.release()
    assert answer == {"ok": False, "error": "No agent is waiting for you"} and pills == []


@pytest.mark.parametrize(
    ("trouble", "message", "detail"),
    [
        (terminals.NO_TABS, "webshop is in Terminal", "Talkies can’t pick its tab there"),
        (
            terminals.NOT_ALLOWED,
            "webshop is in Terminal",
            "To pick its tab: System Settings, Privacy, Automation",
        ),
    ],
)
def test_what_could_not_be_picked_is_said(three, pills, trouble, message, detail) -> None:
    three.agents._terminals.trouble[11] = trouble
    three.agents.go()
    assert (pills[-1]["message"], pills[-1]["detail"]) == (message, detail)
    assert three.injector.at[0] == TERMINAL


def test_one_that_cannot_be_shown_is_passed_over(three, pills) -> None:
    three.agents._terminals.trouble = {11: terminals.DETACHED, 12: terminals.GONE}
    three.agents.go()
    assert three.injector.at[1] == "tab 13" and pills[-1]["message"] == "docs"
    assert len(rows(three)) == 2  # the one that has gone isn't counted any more


def test_when_none_can_be_shown_the_user_stays_and_is_told(three, pills) -> None:
    three.agents._terminals.trouble = dict.fromkeys((11, 12, 13), terminals.DETACHED)
    three.agents.go()
    assert three.injector.at == EDITOR and three.agents._visit is None
    assert pills[-1]["message"] == "webshop is in tmux"
    assert pills[-1]["detail"] == "No window shows its session"


# ---- and back ------------------------------------------------------------------------------------


def _answer(talkies, said: str = "Keep both columns, press enter") -> dict:
    talkies.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    return _dictate(talkies)


def test_once_the_answer_is_sent_the_user_is_back_where_they_were(three, pills) -> None:
    three.agents.go()
    assert _answer(three)["ok"]
    desk = three.injector
    assert desk.returns == [(TERMINAL, "tab 11", "prompt")]
    assert desk.text[(TERMINAL, "tab 11", "prompt")].startswith("Keep both columns")
    assert desk.at == EDITOR and pills[-1] == {"kind": "done", "message": "Back in Code"}
    assert [row.split(",")[0] for row in rows(three)] == ["api", "docs"]  # answered: not counted


def test_press_enter_alone_after_typing_the_answer_goes_back_too(three) -> None:
    three.agents.go()
    _answer(three, "Press enter.")
    assert three.injector.returns and three.injector.at == EDITOR


def test_an_answer_that_was_not_sent_keeps_the_user_there(three) -> None:
    three.agents.go()
    _answer(three, "Keep both columns")
    assert three.injector.at == (TERMINAL, "tab 11", "prompt") and len(rows(three)) == 3


def test_from_another_tab_of_the_same_terminal_that_tab_is_shown_again(three) -> None:
    three.injector.at = start = (TERMINAL, "vim", "prompt")
    three.agents.go()
    three.agents.go()
    _answer(three)
    assert three.injector.at == start
    assert three.agents._terminals.back == [[Before("Terminal", "vim")]]


def test_a_user_who_moved_on_by_themselves_is_left_alone(three, computer) -> None:
    three.agents.go()
    three.injector.at = ("88", "one", "body")  # to a browser, and back to the terminal
    pass_time(three, computer, 3)
    three.injector.at = (TERMINAL, "tab 11", "prompt")
    _answer(three)
    assert three.injector.at == (TERMINAL, "tab 11", "prompt") and three.injector.went_back == 0


def test_an_answer_in_another_tab_does_not_go_back(three) -> None:
    three.agents.go()
    three.injector.at = (TERMINAL, "another tab", "prompt")
    _answer(three)
    assert three.injector.at == (TERMINAL, "another tab", "prompt")
    assert three.injector.went_back == 0


def test_return_pressed_anywhere_else_is_nobodys_answer(three) -> None:
    _answer(three)  # nobody was visited
    assert three.injector.at == EDITOR and three.injector.went_back == 0
    assert len(rows(three)) == 3


def test_one_answered_by_hand_takes_nobody_back_later(three, computer) -> None:
    three.agents.go()
    pass_time(three, computer, 4, lambda: computer.writes(11))
    assert len(rows(three)) == 2
    pass_time(three, computer, int(agents.ANSWERED_SECONDS))
    _answer(three)
    assert three.injector.at == (TERMINAL, "tab 11", "prompt")


def test_an_agent_at_work_before_the_answer_is_noted_still_takes_them_back(three, computer) -> None:
    three.agents.go()
    del computer.programs[11]  # or it has written the message down
    pass_time(three, computer, 1)
    assert len(rows(three)) == 2
    _answer(three)
    assert three.injector.at == EDITOR


def test_a_moment_in_front_is_not_moving_on(three, computer) -> None:
    three.agents.go()
    three.injector.at = ("88", "one", "body")
    computer.now += 1
    for _ in range(20):  # requests make the service's loop go round faster
        three.agents.tick()
    three.injector.at = (TERMINAL, "tab 11", "prompt")
    pass_time(three, computer, 1)
    _answer(three)
    assert three.injector.at == EDITOR


def test_talking_again_already_keeps_the_keyboard_where_it_is(three) -> None:
    three.agents.go()
    three.active = SimpleNamespace(mode="dictation", hearing=None)
    three.agents.sent()
    three.active = None
    assert three.injector.went_back == 0 and len(rows(three)) == 2


def test_a_place_that_does_not_come_forward_is_said(three, pills) -> None:
    three.injector.stuck = (CODE,)
    three.agents.go()
    _answer(three)
    assert pills[-1] == {"kind": "quiet", "message": "Couldn’t go back"}


# ---- the menu bar --------------------------------------------------------------------------------


def _state(**status) -> tuple:
    status = {"ok": True, "state": "idle", "agent_key": "j", **status}
    return macos_app.menu_state(status), status


def test_the_icon_has_a_number_only_while_somebody_waits() -> None:
    row = "webshop, Codex, has finished, 4 min"
    two = {"agents": [{"id": 3, "text": row}, {"id": 4, "text": "api"}]}
    assert macos_app.agents_waiting(*_state(menu=two)) == "2"
    assert macos_app.agents_waiting(*_state(menu={"agents": []})) == ""
    assert macos_app.agents_waiting(*_state()) == ""  # a Talkies from before
    gone = macos_app.menu_state(None)
    assert not gone.available and macos_app.agents_waiting(gone, {"menu": two}) == ""
    items = macos_app.menu_items(*_state(menu=two))
    first, second = [item for item in items if item.action == "goToAgent:"]
    assert (first.title, first.represented) == (row, "3")
    assert (first.key, first.modifiers, second.key) == ("j", "ctrl+cmd", "")
    assert not any(
        "agent" in (item.action or "").lower() for item in macos_app.menu_items(*_state())
    )


@pytest.mark.skipif(not ON_MAC, reason="needs AppKit")
def test_the_number_is_drawn_beside_the_icon_and_taken_away_again() -> None:
    from AppKit import NSButton, NSImageLeft, NSImageOnly, NSMakeRect

    button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 60, 22))
    lengths: list[float] = []
    item = SimpleNamespace(button=lambda: button, setLength_=lengths.append)
    macos_app.number_beside_icon(item, "2")
    assert (str(button.title()), button.imagePosition()) == ("2", NSImageLeft)
    assert str(button.accessibilityLabel()) == "Talkies, 2 agents wait for you"
    macos_app.number_beside_icon(item, "1")
    assert str(button.accessibilityLabel()) == "Talkies, 1 agent waits for you"
    macos_app.number_beside_icon(item, "")
    assert (str(button.title()), button.imagePosition()) == ("", NSImageOnly)
    assert str(button.accessibilityLabel()) == "Talkies" and lengths == [-1.0, -1.0, -2.0]


def test_nothing_of_the_agents_is_in_a_plain_status(three) -> None:
    assert "webshop" not in json.dumps(three.handle({"command": "status"}))


def test_where_talkies_cannot_switch_apps_it_says_so(three, pills, monkeypatch) -> None:
    """On Wayland it looked for a window it could never bring forward, and "couldn't find" it."""

    three.agents._terminals.trouble = dict.fromkeys((11, 12, 13), terminals.NO_WINDOW)
    monkeypatch.setattr(apps, "available", lambda: False)
    monkeypatch.setattr(agents.wayland, "is_wayland", lambda: True)
    three.agents.go()
    assert pills[-1]["message"] == "webshop is waiting" and "Wayland" in pills[-1]["detail"]
    assert len(rows(three)) == 3 and three.injector.at == EDITOR
    monkeypatch.setattr(apps, "available", lambda: True)
    three.agents.go()
    assert pills[-1]["message"] == "Couldn’t find webshop"
