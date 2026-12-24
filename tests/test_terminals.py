"""Showing the user one program in a terminal (terminals.py): what is asked of which app, that
nothing a hook passes on reaches a command or a script unchecked, and a real tmux of its own."""

from __future__ import annotations

import os
import pty
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

from talkies import terminals
from talkies.project_folder import Process, system_processes
from talkies.terminals import Before, Terminals, tmux_socket

HOSTILE = [
    "/dev/ttys001; rm -rf ~",
    '/dev/ttys001" & (do shell script "id") & "',
    "/dev/ttys001\n",
    "/dev/ttys001\nend tell",
    "/dev/../etc/passwd",
    "$(id)",
    "`id`",
    "-e",
    "ttys001",
    "/dev/ttys",
    "/dev/ttys٣٣٣",
    "",
    None,
    7,
    ["/dev/ttys001"],
]


class Programs:
    """What the system says of the programs running."""

    def __init__(self, *programs: Process, files: dict[int, str] | None = None) -> None:
        self.programs = {one.pid: one for one in programs}
        self.files = files or {}

    def one(self, pid: int) -> Process | None:
        return self.programs.get(pid)

    def started(self, pid: int) -> float:
        return 1.0 if pid in self.programs else 0.0

    def command(self, pid: int) -> tuple[str, list[str]]:
        return self.files.get(pid, ""), []


class Mac:
    """The apps and their answers to the commands, which are kept."""

    def __init__(self, programs: Programs, running: dict[str, str], tmp_path) -> None:
        self.front = "10"
        self.commands: list[list[str]] = []
        self.scripts: list[str] = []
        self.seconds: list[float] = []
        self.answers: dict[str, tuple[int, str, str]] = {}
        self.asked: list[str] = []
        self.comes = True
        self.terminals = Terminals(
            lambda: self.front,
            asked=tmp_path / "state" / "asked.json",
            asking=self.asked.append,
            processes=lambda: programs,
            run=self.run,
            running=lambda: running,
            forward=self.forward,
            owner=lambda target: int(target),
        )

    def forward(self, target: str, front) -> bool:
        if self.comes:
            self.front = target
        return self.comes and front() == target

    def run(self, command: list[str], given: str, seconds: float) -> tuple[int, str, str]:
        self.commands.append(command)
        self.scripts.append(given)
        self.seconds.append(seconds)
        name = Path(command[0]).name
        said = next((text for key, text in self.answers.items() if key in command), None)
        return said or self.answers.get(name, (0, "", ""))


SHELL = Process(41, 40, "zsh", "/dev/ttys003")
AGENT = Process(42, 41, "claude", "/dev/ttys003", in_front=True)


def _in(app: str, *between: Process) -> Programs:
    login = Process(40, 30, "login")
    return Programs(Process(30, 1, app), *between, login, SHELL, AGENT)


# ---- each app ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("app", "programs"),
    [
        ("Terminal", _in("Terminal")),
        ("iTerm2", Programs(Process(25, 1, "iTermServer-3.5"), Process(41, 25, "zsh"), AGENT)),
    ],
)
def test_the_tab_is_picked_by_its_device_and_the_app_comes_forward(tmp_path, app, programs):
    mac = Mac(programs, {app: "30", "Code": "10"}, tmp_path)
    mac.answers["osascript"] = (0, "found /dev/ttys001\n", "")
    reached = mac.terminals.reach(42)
    assert (reached.trouble, reached.app, reached.target) == ("", app, "30")
    assert mac.front == "30" and reached.moved
    assert reached.before == (Before(app, "/dev/ttys001"),)
    # The device is an argument, and never a part of the script.
    assert mac.commands == [["/usr/bin/osascript", "-", "/dev/ttys003"]]
    assert mac.scripts == [terminals.SCRIPTS[app]] and "ttys" not in mac.scripts[0]
    mac.terminals.put_back(list(reached.before))
    assert mac.commands[-1] == ["/usr/bin/osascript", "-", "/dev/ttys001"]


def test_macos_asks_once_for_each_app_and_the_user_is_told_why(tmp_path) -> None:
    mac = Mac(_in("Terminal"), {"Terminal": "30"}, tmp_path)
    mac.answers["osascript"] = (0, "found \n", "")
    mac.terminals.reach(42)
    mac.terminals.reach(42)
    assert mac.asked == ["Terminal"]
    assert mac.seconds == [terminals.ASKED_SECONDS, terminals.RUN_SECONDS]


def test_no_answer_to_macos_yet_is_asked_about_again(tmp_path) -> None:
    mac = Mac(_in("Terminal"), {"Terminal": "30"}, tmp_path)
    mac.answers["osascript"] = (-1, "", "TimeoutExpired")
    assert mac.terminals.reach(42).trouble == terminals.NO_TABS
    mac.terminals.reach(42)
    assert mac.asked == ["Terminal", "Terminal"]


def test_when_the_user_said_no_the_app_still_comes_forward(tmp_path) -> None:
    mac = Mac(_in("Terminal"), {"Terminal": "30"}, tmp_path)
    error = "execution error: Not authorized to send Apple events to Terminal. (-1743)"
    mac.answers["osascript"] = (1, "", error)
    reached = mac.terminals.reach(42)
    assert reached.trouble == terminals.NOT_ALLOWED and reached.moved and mac.front == "30"


@pytest.mark.parametrize("app", ["ghostty", "Code"])
def test_another_app_only_comes_forward(tmp_path, app) -> None:
    mac = Mac(_in(app), {app: "30"}, tmp_path)
    reached = mac.terminals.reach(42)
    assert (reached.trouble, reached.app) == (terminals.NO_TABS, app)
    assert mac.front == "30" and mac.commands == mac.asked == []


def test_an_app_that_stays_behind_and_one_that_is_not_there(tmp_path) -> None:
    mac = Mac(_in("ghostty"), {"ghostty": "30"}, tmp_path)
    mac.comes = False
    assert mac.terminals.reach(42).trouble == terminals.STAYED
    assert Mac(_in("ghostty"), {}, tmp_path).terminals.reach(42).trouble == terminals.NO_WINDOW
    assert mac.terminals.reach(999).trouble == terminals.GONE


# ---- what a hook passes on -----------------------------------------------------------------------


@pytest.mark.parametrize("device", HOSTILE)
def test_nothing_but_a_device_reaches_a_script(tmp_path, device) -> None:
    assert not terminals.is_device(device)
    mac = Mac(Programs(), {"Terminal": "30"}, tmp_path)
    assert mac.terminals.pick_tab("Terminal", device) == (terminals.NO_TABS, ())
    assert mac.commands == mac.asked == []


def test_what_an_app_answers_is_checked_too(tmp_path) -> None:
    mac = Mac(_in("Terminal"), {"Terminal": "30"}, tmp_path)
    for said in ("found /dev/ttys001; rm -rf ~", "found $(id)", "found"):
        mac.answers["osascript"] = (0, said, "")
        assert mac.terminals.reach(42).before == ()


@pytest.fixture
def short_folder():
    """A socket's path has to be short."""

    folder = Path(tempfile.mkdtemp(prefix="tk", dir="/tmp"))
    yield folder
    shutil.rmtree(folder)


def test_only_a_socket_of_the_users_own_is_a_tmux_server(short_folder, monkeypatch) -> None:
    path = short_folder / "with space"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        assert tmux_socket(f"{path},4242,0") == str(path)
        link, plain = short_folder / "link", short_folder / "plain"
        link.symlink_to(path)
        plain.write_text("")
        for given in (
            *(f"{link},1,0", f"{plain},1,0", f"{short_folder},1,0", f"{path}-gone,1,0"),
            *("", ",1,0", "relative,1,0", f"{path}\n,1,0", f"{path}\x00,1,0", "/" * 401),
            *("; rm -rf ~ #,1,0", "$(id),1,0", "-Lother,1,0", None, 7, ["/tmp"]),
        ):
            assert tmux_socket(given) == "", given
        monkeypatch.setattr(terminals.os, "getuid", lambda: os.geteuid() + 1)
        assert tmux_socket(f"{path},4242,0") == ""  # somebody else's


# ---- tmux ----------------------------------------------------------------------------------------

SERVER = Process(50, 1, "tmux")
IN_TMUX = Process(42, 50, "claude", "/dev/ttys009", in_front=True)
CLIENT = Process(60, 40, "tmux", "/dev/ttys003", in_front=True)


def _tmux(tmp_path, *, panes: str, clients: str) -> Mac:
    programs = Programs(
        *(SERVER, IN_TMUX, CLIENT, Process(40, 30, "zsh"), Process(30, 1, "Terminal")),
        files={50: "/opt/homebrew/bin/tmux"},
    )
    mac = Mac(programs, {"Terminal": "30"}, tmp_path)
    mac.answers["#{pid} #{pane_tty} #{pane_id}"] = (0, panes, "")
    mac.answers["#{pane_id} #{session_id}"] = (0, "%7 $2\n", "")
    mac.answers["list-clients"] = (0, clients, "")
    mac.answers["osascript"] = (0, "found ", "")
    return mac


def test_tmux_shows_the_pane_and_the_terminal_the_tab_it_is_in(tmp_path) -> None:
    mac = _tmux(
        tmp_path, panes="50 /dev/ttys009 %7\n", clients="/dev/ttys003 60 $1 %1 1700000000 0\n"
    )
    reached = mac.terminals.reach(42, "/tmp/socket")
    tmux = ["/opt/homebrew/bin/tmux", "-S", "/tmp/socket"]
    pick = ["select-window", "-t", "%7", ";", "select-pane", "-t", "%7"]
    assert [*tmux, *pick, ";", "switch-client", "-c", "/dev/ttys003", "-t", "%7"] in mac.commands
    assert mac.commands[-1] == ["/usr/bin/osascript", "-", "/dev/ttys003"]  # the window's tab
    assert reached.trouble == "" and reached.before[0] == Before("/dev/ttys003", "%1", tuple(tmux))


@pytest.mark.parametrize(
    ("panes", "clients", "trouble"),
    [
        ("", "", terminals.GONE),
        ("51 /dev/ttys009 %7\n", "", terminals.GONE),  # another server's
        ("50 /dev/ttys008 %7\n", "", terminals.GONE),
        ("50 /dev/ttys009 %7;kill-server\n", "", terminals.GONE),
        ("50 /dev/ttys009 %7\n", "", terminals.DETACHED),
        ("50 /dev/ttys009 %7\n", "/dev/ttys003;id 60 $1 %1 1 0\n", terminals.DETACHED),
        ("50 /dev/ttys009 %7\n", "/dev/ttys003 60 $1;x %1 1 0\n", terminals.DETACHED),
    ],
)
def test_a_pane_that_is_not_shown_moves_nothing(tmp_path, panes, clients, trouble) -> None:
    mac = _tmux(tmp_path, panes=panes, clients=clients)
    reached = mac.terminals.reach(42, "/tmp/socket")
    assert reached.trouble == trouble and not reached.moved and mac.front == "10"
    assert not any({"select-pane", "switch-client"} & set(command) for command in mac.commands)


def test_without_its_socket_a_tmux_is_not_guessed_at(tmp_path) -> None:
    mac = _tmux(tmp_path, panes="50 /dev/ttys009 %7\n", clients="")
    assert mac.terminals.reach(42, "").trouble == terminals.NO_WINDOW and mac.commands == []


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_a_real_tmux_goes_to_the_pane_and_back(tmp_path, monkeypatch) -> None:
    """A server of its own (tmux -L talkies-test), ended by that name."""

    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    own = ["tmux", "-L", "talkies-test", "-f", "/dev/null"]

    def tmux(*command: str) -> str:
        done = subprocess.run([*own, *command], capture_output=True, text=True, timeout=10)
        return done.stdout.strip()

    client, device = pty.openpty()
    try:
        tmux("new-session", "-d", "-s", "work", "-x", "80", "-y", "24", "sleep 60")
        tmux("new-session", "-d", "-s", "agents", "-x", "80", "-y", "24", "sleep 60")
        tmux("new-window", "-d", "-t", "agents", "sleep 60")
        tmux("split-window", "-d", "-t", "agents:1", "sleep 61")
        pane, pid = (
            tmux("list-panes", "-t", "agents:1", "-F", "#{pane_id} #{pane_pid}")
            .splitlines()[1]
            .split()
        )
        attached = subprocess.Popen(
            [*own, "attach", "-t", "work"],
            stdin=device,
            stdout=device,
            stderr=device,
            start_new_session=True,
        )
        threading.Thread(target=_drain, args=(client,), daemon=True).start()
        shown = ["list-clients", "-F", "#{pane_id}"]
        until = time.monotonic() + 5
        while not (before := tmux(*shown)) and time.monotonic() < until:
            time.sleep(0.05)
        assert before.startswith("%") and before != pane

        front = ["10"]
        taken = Terminals(
            lambda: front[0],
            asked=tmp_path / "asked.json",
            asking=lambda _app: None,
            running=lambda: {"Ghostty": "30"},
            forward=lambda target, _front: bool(front.__setitem__(0, target)) or True,
            owner=lambda _target: os.getpid(),
        )
        socket_path = tmux_socket(tmux("display-message", "-p", "#{socket_path},1,0"))
        assert socket_path
        reached = taken.reach(int(pid), socket_path)
        assert (reached.trouble, reached.app) == (terminals.NO_TABS, "Ghostty")
        assert tmux(*shown) == pane and front == ["30"]
        taken.put_back(list(reached.before))
        assert tmux(*shown) == before

        attached.terminate()
        attached.wait(timeout=5)
        assert taken.reach(int(pid), socket_path).trouble == terminals.DETACHED
        tmux("kill-pane", "-t", pane)
        assert taken.reach(int(pid), socket_path).trouble == terminals.GONE
    finally:
        tmux("kill-server")
        os.close(device)


def _drain(client: int) -> None:
    try:
        while os.read(client, 65536):
            pass
    except OSError:
        pass


def test_the_system_is_asked_what_runs_above_a_program() -> None:
    chain = list(terminals.above(os.getpid(), system_processes()))
    assert chain[0].pid == os.getpid() and chain[1].pid == os.getppid()
    assert system_processes().started(os.getpid()) > 0
    assert system_processes().one(2**22 + 1) is None
