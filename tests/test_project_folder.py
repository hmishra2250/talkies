"""Finding the folder the terminal or editor in front works in, from invented process trees."""

import json
import os
import pty
import signal
import time
from collections.abc import Iterable
from pathlib import Path

import pytest

from talkies import project_folder
from talkies.project_folder import (
    LinuxProcesses,
    Process,
    _tmux_socket,
    asks_first,
    capture,
    remembered_folders,
    system_processes,
    working_directory,
)
from talkies.project_names import ProjectNames
from talkies.project_terms import Name, Project
from talkies.text import normalize_text

APP = 100


class FakeProcesses:
    """A terminal app with tabs: ``add("ttys1", "zsh", "/work/shop", typed=5)``."""

    def __init__(self) -> None:
        self.running: list[Process] = []
        self.folders: dict[int, Path] = {}
        self.typed: dict[str, float] = {}
        self.panes: dict[int, tuple[str, Path]] = {}

    def add(
        self, terminal: str, name: str, folder: str = "", *, typed: float = 0, under=APP
    ) -> int:
        # The login shell, waiting behind whatever is in front.
        shell = 1000 + 10 * len(self.running)
        self.running.append(Process(shell, under, "zsh", terminal, name == "zsh"))
        self.folders[shell] = Path(folder or "/")
        if name != "zsh":
            self.running.append(Process(shell + 1, shell, name, terminal, True))
            self.folders[shell + 1] = Path(folder or "/")
        self.typed[terminal] = typed
        return self.running[-1].pid

    def children(self, pid: int) -> Iterable[Process]:
        return [process for process in self.running if process.parent == pid]

    def servers(self, name: str) -> Iterable[int]:
        return [process.pid for process in self.running if process.name.startswith(name)]

    def directory(self, pid: int) -> Path | None:
        return self.folders.get(pid)

    def last_typed(self, terminal: str) -> float:
        return self.typed[terminal]

    def tmux_pane(self, client: Process) -> tuple[str, Path] | None:
        return self.panes.get(client.pid)


@pytest.fixture
def running() -> FakeProcesses:
    return FakeProcesses()


def find(running: FakeProcesses, app: str = "Terminal", title: str = "", **more) -> Path | None:
    return working_directory(app, str(APP), title, processes=running, **more)


def test_the_program_in_front_of_the_shell(running: FakeProcesses) -> None:
    agent = running.add("ttys1", "claude", "/work/shop")
    running.folders[agent - 1] = Path("/home/sam")  # the shell was started elsewhere
    assert find(running) == Path("/work/shop")


def test_the_tab_typed_in_last(running: FakeProcesses) -> None:
    running.add("ttys1", "zsh", "/work/shop", typed=20)
    running.add("ttys2", "zsh", "/work/mixer", typed=30)
    running.add("ttys3", "zsh", "/work/notes", typed=10)
    assert find(running) == Path("/work/mixer")


@pytest.mark.parametrize(
    "title", ["shop — zsh — 80×24", "sam@desk: /work/shop", "claude - shop", "/work/shop"]
)
def test_the_title_decides_when_it_names_one(running: FakeProcesses, title: str) -> None:
    running.add("ttys1", "zsh", "/work/shop", typed=20)
    running.add("ttys2", "zsh", "/work/mixer", typed=30)
    assert find(running, title=title) == Path("/work/shop")
    assert find(running, title="Workshop notes") == Path("/work/mixer")


def test_work_on_another_machine_has_no_folder_here(running: FakeProcesses) -> None:
    running.add("ttys1", "zsh", "/work/shop", typed=20)
    running.add("ttys2", "ssh", "/work/mixer", typed=30)
    assert find(running) is None


def test_the_active_pane_of_tmux(running: FakeProcesses) -> None:
    client = running.add("ttys1", "tmux", "/home/sam")
    running.panes[client] = ("claude", Path("/work/shop"))
    assert find(running) == Path("/work/shop")
    running.panes[client] = ("ssh", Path("/work/shop"))
    assert find(running) is None
    del running.panes[client]  # tmux didn't answer
    assert find(running) is None


def test_iterm_sessions_belong_to_its_server(running: FakeProcesses) -> None:
    running.running.append(Process(7, 1, "iTermServer-3.5"))
    running.add("ttys1", "zsh", "/work/shop", under=7)
    assert find(running, app="iTerm2") == Path("/work/shop")
    assert find(running, app="Ghostty") is None


def test_nothing_without_an_app(running: FakeProcesses) -> None:
    assert find(running) is None
    for pid in (None, "", "0", "-3", "window"):
        assert working_directory("Terminal", pid, processes=running) is None


class TestEditors:
    def remember(self, settings: Path, folders: dict[str, int]) -> None:
        for number, (address, used) in enumerate(folders.items()):
            kept = settings / "Code/User/workspaceStorage" / f"w{number}"
            kept.mkdir(parents=True)
            (kept / "workspace.json").write_text(json.dumps({"folder": address}))
            (kept / "state.vscdb").touch()
            os.utime(kept / "state.vscdb", (used, used))

    def test_the_folder_in_the_title(self, running: FakeProcesses, tmp_path: Path) -> None:
        self.remember(
            tmp_path,
            {
                "file:///old/shop": 10,
                "file:///work/shop": 30,
                "file:///work/my%20mixer": 20,
                "vscode-remote://ssh-remote%2Bdesk/work/remote": 40,
            },
        )
        title = "index.ts — shop — Visual Studio Code"
        assert find(running, "Code", title, settings=tmp_path) == Path("/work/shop")
        title = "● bus.rs - my mixer - Visual Studio Code"
        assert find(running, "Code", title, settings=tmp_path) == Path("/work/my mixer")
        title = "a.py - remote [SSH: desk] - Visual Studio Code"
        assert find(running, "Code", title, settings=tmp_path) is None

    def test_a_damaged_list(self, tmp_path: Path) -> None:
        self.remember(tmp_path, {"file:///work/shop": 1})
        kept = tmp_path / "Code/User/workspaceStorage/broken"
        kept.mkdir()
        (kept / "state.vscdb").touch()
        for text in ("{", "[]", '{"workspace": "x"}', '{"folder": 3}'):
            (kept / "workspace.json").write_text(text)
            assert remembered_folders(tmp_path / "Code") == [Path("/work/shop")]
        assert remembered_folders(tmp_path / "nowhere") == []

    def test_its_own_terminals_when_they_agree(self, running: FakeProcesses, tmp_path) -> None:
        for name in ("shop/src", "mixer"):
            (tmp_path / name).mkdir(parents=True)
        (tmp_path / "shop/.git").mkdir()
        (tmp_path / "mixer/.git").mkdir()
        running.add("ttys1", "zsh", str(tmp_path / "shop"), typed=1)
        running.add("ttys2", "zsh", str(tmp_path / "shop/src"), typed=2)
        assert find(running, "Zed") == tmp_path / "shop/src"
        running.add("ttys3", "zsh", str(tmp_path / "mixer"), typed=3)
        assert find(running, "Zed") is None
        assert find(running, "Zed", "main.rs — mixer") == tmp_path / "mixer"


def test_folders_macos_asks_about(monkeypatch) -> None:
    home = Path("/Users/sam")
    monkeypatch.setattr(project_folder, "IS_MACOS", True)
    for guarded in ("Documents/shop", "Desktop", "Downloads/x", "Library/Mobile Documents/shop"):
        assert asks_first(home / guarded, home), guarded
    assert asks_first(Path("/Volumes/disk/shop"), home)
    assert not asks_first(home / "work/shop", home)
    monkeypatch.setattr(project_folder, "IS_MACOS", False)
    assert not asks_first(home / "Documents/shop", home)


@pytest.mark.parametrize(
    ("command", "socket"),
    [
        ("tmux", []),
        ("tmux attach -t work", []),
        ("tmux -L side attach", ["-L", "side"]),
        ("tmux -2 -S/run/t.sock new", ["-S/run/t.sock"]),
        ("tmux new-session -S main", []),  # the command's own option
        ("tmux -L", []),
    ],
)
def test_which_tmux(command: str, socket: list[str]) -> None:
    assert _tmux_socket(command.split()) == socket


def test_proc(tmp_path: Path) -> None:
    def process(pid: int, stat: str, folder: str) -> None:
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "stat").write_text(f"{pid} {stat} 0 0 0")
        (tmp_path / str(pid) / "cwd").symlink_to(folder)

    # name, state, parent, group, session, terminal, the group in front
    process(100, "(gnome-terminal-) S 1 100 100 0 -1", "/")
    process(200, "(bash) S 100 200 200 34817 201", "/home/sam")
    process(201, "(a (odd) name) S 200 201 200 34817 201", "/work/shop")
    (tmp_path / "300").mkdir()  # one that has just ended
    (tmp_path / "uptime").touch()
    processes = LinuxProcesses(tmp_path)
    assert list(processes.children(200)) == [Process(201, 200, "a (odd) name", "/dev/pts/1", True)]
    assert working_directory("gnome-terminal-server", 100, processes=processes) == Path(
        "/work/shop"
    )


def test_a_real_terminal(tmp_path: Path) -> None:
    """This test plays the terminal app: a shell of its own, in a folder of its own."""

    child, screen = pty.fork()
    if child == 0:  # pragma: no cover - replaced by the shell
        os.chdir(tmp_path)
        os.execv("/bin/sh", ["/bin/sh", "-c", "sleep 30; true"])
    try:
        found = None
        for _ in range(100):
            found = working_directory("Terminal", os.getpid(), processes=system_processes())
            if found == tmp_path.resolve():
                break
            time.sleep(0.05)
        assert found == tmp_path.resolve()
    finally:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        os.close(screen)


class TestCapture:
    """What a dictation starts with, and what its text is then written with."""

    @pytest.fixture(autouse=True)
    def front(self, monkeypatch) -> None:
        monkeypatch.setattr(project_folder, "window_title", lambda *_: "")
        monkeypatch.setattr(project_folder, "working_directory", lambda *_: Path("/work/shop/src"))

    def names(self, project: Project | None) -> ProjectNames:
        class Names(ProjectNames):
            def __init__(self) -> None: ...

            def get(self, directory):
                assert directory == Path("/work/shop/src")
                return project

        return Names()

    def test_the_project_and_the_folder(self) -> None:
        shop = Project.of(
            Path("/work/shop"), [Name("AuthProvider.tsx", "file", "AuthProvider.tsx")]
        )
        front = capture(self.names(shop), "Terminal", "100").result(timeout=5)
        written = normalize_text(
            "open auth provider dot tsx",
            code=True,
            project=front.project,
            directory=front.directory,
        )
        assert written == "open AuthProvider.tsx"

    def test_no_project_there(self) -> None:
        assert capture(self.names(None), "Terminal", "100").result(timeout=5) is None

    def test_a_failure_is_no_project(self, monkeypatch) -> None:
        monkeypatch.setattr(project_folder, "working_directory", lambda *_: 1 / 0)
        assert capture(self.names(None), "Terminal", "100").result(timeout=5) is None

    def test_a_folder_macos_asks_about_is_not_opened(self, monkeypatch) -> None:
        monkeypatch.setattr(project_folder, "asks_first", lambda _: True)
        shop = Project.of(Path("/work/shop"), [])
        assert capture(self.names(shop), "Terminal", "100").result(timeout=5) is None
        allowed = capture(self.names(shop), "Terminal", "100", guarded=True)
        assert allowed.result(timeout=5).project is shop
