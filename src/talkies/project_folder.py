"""Which folder the terminal or editor in front is working in, for project_names.py.

A terminal's: each of its tabs is a pseudo-terminal with one program in front (the shell, or the
coding agent it started), and that program's current directory is the project. Which tab is in
front no terminal says, so the window's title decides where it names one of the folders, and
otherwise the tab that was typed in last. tmux is asked for its active pane. A tab whose program is
elsewhere (ssh, a container) has no folder here, and then none is given: names from another project
would be worse than none.

An editor's: the folder named in its window's title, looked up among the folders that VS Code and
its relatives remember having opened, or else among those its own terminals are in.

This only reads: process information the system gives any program of the same user, and the
editors' lists. Nothing is typed into, asked of or sent to a terminal. It takes a few milliseconds
and, with tmux, one short command.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote, urlparse

from . import linux_context, wayland
from .platform import IS_MACOS
from .project_names import git_root
from .project_terms import Project

LOG = logging.getLogger(__name__)

TMUX_SECONDS = 0.5
WORKSPACES = 300  # remembered folders of an editor looked at, the last used first
# In front, these mean that the work is on another machine or in a container.
ELSEWHERE = frozenset(
    ("ssh", "mosh", "mosh-client", "et", "telnet", "docker", "podman", "kubectl", "lima", "limactl")
)
# Where VS Code and the editors made from it keep their settings, by the app's name.
_VSCODE = {
    "code": "Code",
    "visual studio code": "Code",
    "code - insiders": "Code - Insiders",
    "visual studio code - insiders": "Code - Insiders",
    "vscodium": "VSCodium",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
}
_EDITORS = frozenset(
    (*_VSCODE, "zed", "xcode", "sublime text", "pycharm", "intellij idea", "webstorm")
)


@dataclass(frozen=True, slots=True)
class Process:
    pid: int
    parent: int
    name: str
    terminal: str = ""  # the device it runs in ("/dev/ttys003"), if any
    in_front: bool = False  # the program that has that terminal's keyboard


class Processes(Protocol):
    """What the system tells about running programs. Tests have one of their own."""

    def children(self, pid: int) -> Iterable[Process]: ...

    def one(self, pid: int) -> Process | None:
        """A running program; None when it has ended."""
        ...

    def started(self, pid: int) -> float:
        """When it began, which tells it from a later one given its number; 0.0 if not known."""
        ...

    def command(self, pid: int) -> tuple[str, list[str]]:
        """The file it was started from, and its arguments; ("", []) when they can't be read."""
        ...

    def servers(self, name: str) -> Iterable[int]:
        """The user's processes whose name begins so."""
        ...

    def directory(self, pid: int) -> Path | None: ...

    def last_typed(self, terminal: str) -> float:
        """When the terminal last read something typed, in seconds; 0.0 when it isn't known."""
        ...

    def tmux_pane(self, client: Process) -> tuple[str, Path] | None:
        """(the program in front, its directory) in the active pane that a tmux client shows."""
        ...


@dataclass(frozen=True, slots=True)
class _Tab:
    directory: Path | None  # None: its program works elsewhere
    typed: float


def working_directory(
    app: str | None,
    pid: int | str | None,
    title: str = "",
    *,
    processes: Processes | None = None,
    settings: Path | None = None,
) -> Path | None:
    """The folder the app's front window works in, or None when that can't be told.

    ``title`` is the window's, if it is known. ``settings`` is where editors keep theirs.
    """

    name = (app or "").strip().casefold()
    if name in _VSCODE and title:
        opened = remembered_folders((settings or _settings()) / _VSCODE[name])
        if found := _named(opened, title):
            return found[0]
    try:
        number = int(pid or 0)
    except ValueError:
        return None
    if number <= 0:
        return None
    tabs = _tabs(name, number, processes or system_processes())
    folders = list(dict.fromkeys(tab.directory for tab in tabs if tab.directory))
    if named := _named(folders, title):
        return named[0]
    if name in _EDITORS:
        # Its terminals are only a hint: they must all be in one project.
        roots = {git_root(folder) for folder in folders}
        return folders[0] if len(roots) == 1 and None not in roots else None
    return tabs[0].directory if tabs else None


@dataclass(frozen=True, slots=True)
class FrontProject:
    """What normalize_text needs: ``project=`` and ``directory=``."""

    project: Project
    directory: Path


def capture(
    find: Callable[[Path], Project | None],
    app: str | None,
    target: str | None,
    *,
    titles: bool = True,
) -> Future[FrontProject | None]:
    """Start finding the project in front as a dictation starts, in the background. The future
    holds None when there is none; a caller that finds it not done yet goes on without.

    ``find`` gives a folder's names, or None where they may not be read (project_words.py).
    ``target`` is what injector.capture_target gave. Without ``titles`` the window's title isn't
    read (the user turned reading the screen off), and the tab typed in last is taken.
    """

    future: Future[FrontProject | None] = Future()

    def work() -> None:
        found = None
        try:
            pid, window = _owner(target)
            directory = working_directory(app, pid, window_title(pid, window) if titles else "")
            if directory is not None:
                project = find(directory)
                found = FrontProject(project, directory) if project else None
        except Exception as exc:  # noqa: BLE001 - the names are optional
            LOG.debug("No project in front: %s", type(exc).__name__)
        future.set_result(found)

    threading.Thread(target=work, name="talkies-project", daemon=True).start()
    return future


def _owner(target: str | None) -> tuple[int | str | None, str | None]:
    """(process, X11 window) of the app dictated into: a Mac's target is the process itself."""

    if IS_MACOS:
        return target, None
    if (pid := wayland.target_pid(target)) or (target or "").startswith("wayland:"):
        return pid, None
    return linux_context.window_pid(target), target


def window_title(pid: int | str | None, window: str | None = None) -> str:
    """The title of the app's window in front, or "" when it can't be read."""

    if IS_MACOS:
        return _mac_title(int(pid)) if pid else ""
    if not window:
        return ""
    try:
        done = subprocess.run(
            ["xdotool", "getwindowname", str(window)],
            capture_output=True,
            text=True,
            timeout=1,
            check=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return done.stdout.strip()


def _mac_title(pid: int) -> str:
    try:
        import ApplicationServices as AX
    except ImportError:
        return ""
    app = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetMessagingTimeout(app, 0.2)
    for which in (AX.kAXFocusedWindowAttribute, AX.kAXMainWindowAttribute):
        error, front = AX.AXUIElementCopyAttributeValue(app, which, None)
        if error == AX.kAXErrorSuccess and front is not None:
            error, title = AX.AXUIElementCopyAttributeValue(front, AX.kAXTitleAttribute, None)
            if error == AX.kAXErrorSuccess and title:
                return str(title)
    return ""


def asks_first(directory: Path, home: Path | None = None) -> bool:
    """Whether macOS asks the user before Talkies may read there. Unless they have allowed it,
    reading would put that question up in the middle of a dictation."""

    if not IS_MACOS:
        return False
    home = home or Path.home()
    guarded = [home / name for name in ("Desktop", "Documents", "Downloads", "Library")]
    return any(directory.is_relative_to(folder) for folder in (*guarded, Path("/Volumes")))


# ---- terminals -----------------------------------------------------------------------------------


def _tabs(app: str, pid: int, processes: Processes) -> list[_Tab]:
    """The app's terminals, the one typed in last first."""

    waiting = [pid]
    if app in ("iterm2", "iterm"):
        # Its sessions belong to a server that may outlive the app.
        waiting += processes.servers("iTermServer")
    seen: set[int] = set()
    front: dict[str, Process] = {}
    while waiting:
        parent = waiting.pop()
        if parent in seen:
            continue
        seen.add(parent)
        for child in processes.children(parent):
            waiting.append(child.pid)
            first = front.get(child.terminal)
            # Of several in front (a pipeline), the one that began it.
            if child.terminal and child.in_front and (first is None or child.pid < first.pid):
                front[child.terminal] = child
    tabs = []
    for terminal, process in front.items():
        name, directory = process.name.casefold(), None
        if name.startswith("tmux"):
            if pane := processes.tmux_pane(process):
                name, directory = pane[0].casefold(), pane[1]
        else:
            directory = processes.directory(process.pid)
        elsewhere = name in ELSEWHERE
        tabs.append(_Tab(None if elsewhere else directory, processes.last_typed(terminal)))
    return sorted(tabs, key=lambda tab: -tab.typed)


def _named(folders: list[Path], title: str) -> list[Path]:
    """Those of the folders that the title names, by their path or their last part, with the
    fullest first: "shop - zsh", "~/work/shop", "index.ts — shop — Visual Studio Code"."""

    if not title:
        return []
    pieces = {piece.strip().casefold() for piece in re.split(r"\s+[—–|·:-]+\s+|[\s\[\]()]+", title)}
    pieces |= {piece.strip().casefold() for piece in re.split(r"\s+[—–|·-]+\s+", title)}
    pieces = {piece.rstrip("/:") for piece in pieces} - {""}
    home = str(Path.home())
    found = []
    for folder in folders:
        text = str(folder)
        short = "~" + text[len(home) :] if text.startswith(home + "/") else text
        if {text.casefold(), short.casefold()} & pieces:
            found.insert(0, folder)
        elif folder.name.casefold() in pieces:
            found.append(folder)
    return found


# ---- editors -------------------------------------------------------------------------------------


def _settings() -> Path:
    if IS_MACOS:
        return Path.home() / "Library/Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def remembered_folders(editor: Path) -> list[Path]:
    """The folders a VS Code has opened on this computer, the last used first."""

    used = []
    with contextlib.suppress(OSError):
        for kept in os.scandir(editor / "User/workspaceStorage"):
            with contextlib.suppress(OSError):
                state = Path(kept.path) / "state.vscdb"
                used.append((state.stat().st_mtime, Path(kept.path) / "workspace.json"))
    folders = []
    for _, listed in sorted(used, reverse=True)[:WORKSPACES]:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            address = urlparse(json.loads(listed.read_text(encoding="utf-8")).get("folder") or "")
            if address.scheme == "file" and address.netloc in ("", "localhost"):
                folders.append(Path(unquote(address.path)))
    return list(dict.fromkeys(folders))


# ---- the system ----------------------------------------------------------------------------------


def system_processes() -> Processes:
    return MacProcesses() if IS_MACOS else LinuxProcesses()


class _Tmux:
    """Asking tmux what a client shows. Its sessions belong to a server that is no child of the
    terminal, so the process tree doesn't lead there."""

    def tmux_pane(self, client: Process) -> tuple[str, Path] | None:
        program, arguments = self.command(client.pid)
        if not program or not client.terminal:
            return None
        try:
            done = subprocess.run(
                [
                    program,
                    *_tmux_socket(arguments),
                    "display-message",
                    "-p",
                    "-c",
                    client.terminal,
                    "#{pane_current_command}\t#{pane_current_path}",
                ],
                capture_output=True,
                text=True,
                timeout=TMUX_SECONDS,
                check=True,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            return None
        command, tab, directory = done.stdout.rstrip("\n").partition("\t")
        return (command, Path(directory)) if tab and directory.startswith("/") else None

    def command(self, pid: int) -> tuple[str, list[str]]:
        raise NotImplementedError

    def last_typed(self, terminal: str) -> float:
        try:
            return os.stat(terminal).st_atime
        except OSError:
            return 0.0


def _tmux_socket(arguments: list[str]) -> list[str]:
    """The options that say which tmux server a client is on: "-L name", "-Spath"."""

    for index, argument in enumerate(arguments[1:], 1):
        if argument in ("-L", "-S") and index + 1 < len(arguments):
            return [argument, arguments[index + 1]]
        if argument[:2] in ("-L", "-S") and len(argument) > 2:
            return [argument]
        if not argument.startswith("-"):
            break
    return []


class LinuxProcesses(_Tmux):
    """From /proc."""

    def __init__(self, proc: Path = Path("/proc")) -> None:
        self.proc = proc

    def children(self, pid: int) -> Iterable[Process]:
        return [process for process in self._all if process.parent == pid]

    def servers(self, name: str) -> Iterable[int]:
        return [process.pid for process in self._all if process.name.startswith(name)]

    @cached_property
    def _all(self) -> list[Process]:
        found = []
        for entry in os.listdir(self.proc):
            if not entry.isdigit():
                continue
            if process := self.one(int(entry)):
                found.append(process)
        return found

    def _stat(self, pid: int) -> tuple[str, list[str]]:
        """A program's name, and what the system says of it after that."""

        try:
            line = (self.proc / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "", []
        # The name stands in brackets and may have spaces and brackets of its own.
        name, _, rest = line.partition("(")[2].rpartition(")")
        return name, rest.split()

    def one(self, pid: int) -> Process | None:
        name, fields = self._stat(pid)
        if not fields or fields[0] == "Z":  # ended, and its parent hasn't noticed yet
            return None
        parent, group, device, front = (int(fields[at]) for at in (1, 2, 4, 5))
        return Process(pid, parent, name, _pts(device), 0 < front == group)

    def started(self, pid: int) -> float:
        _name, fields = self._stat(pid)
        return float(fields[19]) if len(fields) > 19 else 0.0

    def directory(self, pid: int) -> Path | None:
        with contextlib.suppress(OSError):
            return Path(os.readlink(self.proc / str(pid) / "cwd"))
        return None

    def command(self, pid: int) -> tuple[str, list[str]]:
        with contextlib.suppress(OSError):
            line = (self.proc / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace")
            return os.readlink(self.proc / str(pid) / "exe"), line.rstrip("\0").split("\0")
        return "", []


def _pts(device: int) -> str:
    major, minor = (device >> 8) & 0xFFF, (device & 0xFF) | ((device >> 12) & 0xFFF00)
    return f"/dev/pts/{(major - 136) * 256 + minor}" if 136 <= major <= 143 else ""


_SHORT, _FULL, _DIRECTORIES = 13, 3, 9  # flavours of proc_pidinfo


class _ShortInfo(ctypes.Structure):  # proc_bsdshortinfo: given for every user's processes
    _fields_ = (
        ("pid", ctypes.c_uint32),
        ("parent", ctypes.c_uint32),
        ("group", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("name", ctypes.c_char * 16),
        ("rest", ctypes.c_uint32 * 8),
    )


class _FullInfo(ctypes.Structure):  # proc_bsdinfo: for one's own only
    _fields_ = (
        ("flags", ctypes.c_uint32 * 3),
        ("pid", ctypes.c_uint32),
        ("parent", ctypes.c_uint32),
        ("ids", ctypes.c_uint32 * 7),
        ("short_name", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("files", ctypes.c_uint32),
        ("group", ctypes.c_uint32),
        ("jobs", ctypes.c_uint32),
        ("device", ctypes.c_uint32),
        ("front", ctypes.c_uint32),
        ("nice", ctypes.c_int32),
        ("started", ctypes.c_uint64 * 2),
    )


class MacProcesses(_Tmux):
    """From libproc, which asks no permission for the user's own processes."""

    @cached_property
    def _library(self) -> ctypes.CDLL:
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        library.devname.restype = ctypes.c_char_p
        library.devname.argtypes = (ctypes.c_int32, ctypes.c_uint16)
        return library

    def _info(self, pid: int, flavour: int, into: ctypes.Array | ctypes.Structure) -> bool:
        size = ctypes.sizeof(into)
        return (
            self._library.proc_pidinfo(pid, flavour, ctypes.c_uint64(0), ctypes.byref(into), size)
            >= size
        )

    def children(self, pid: int) -> Iterable[Process]:
        return [child for one in self._list("proc_listchildpids", pid) if (child := self.one(one))]

    def servers(self, name: str) -> Iterable[int]:
        found = filter(None, map(self.one, self._list("proc_listallpids")))
        return [process.pid for process in found if process.name.startswith(name)]

    def _list(self, function: str, *arguments: int) -> list[int]:
        ask = getattr(self._library, function)
        pids = (ctypes.c_int32 * (ask(*arguments, None, 0) + 64))()
        count = ask(*arguments, pids, ctypes.sizeof(pids))
        return [pid for pid in pids[: max(count, 0)] if pid > 0]

    def started(self, pid: int) -> float:
        full = _FullInfo()
        known = self._info(pid, _FULL, full)
        return full.started[0] + full.started[1] / 1e6 if known else 0.0

    def one(self, pid: int) -> Process | None:
        full, short = _FullInfo(), _ShortInfo()
        if self._info(pid, _FULL, full):
            name = (full.name or full.short_name).decode("utf-8", "replace")
            terminal = "" if full.device in (0, 0xFFFFFFFF) else self._terminal(full.device)
            return Process(pid, full.parent, name, terminal, 0 < full.front == full.group)
        if self._info(pid, _SHORT, short):  # login, which is root's
            return Process(pid, short.parent, short.name.decode("utf-8", "replace"))
        return None

    def _terminal(self, device: int) -> str:
        name = self._library.devname(ctypes.c_int32(device), 0o020000)
        return f"/dev/{name.decode()}" if name and name != b"??" else ""

    def directory(self, pid: int) -> Path | None:
        # Two of: what is known of a folder (152 bytes), its path (1,024).
        buffer = ctypes.create_string_buffer(2 * (152 + 1024))
        if not self._info(pid, _DIRECTORIES, buffer):
            return None
        path = buffer.raw[152 : 152 + 1024].split(b"\0", 1)[0]
        return Path(os.fsdecode(path)) if path else None

    def command(self, pid: int) -> tuple[str, list[str]]:
        path = ctypes.create_string_buffer(4096)
        if self._library.proc_pidpath(pid, path, len(path)) <= 0:
            return "", []
        wanted = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
        buffer = ctypes.create_string_buffer(65_536)
        size = ctypes.c_size_t(len(buffer))
        arguments: list[str] = []
        if self._library.sysctl(wanted, 3, buffer, ctypes.byref(size), None, 0) == 0:
            data = buffer.raw[: size.value]
            count = int.from_bytes(data[:4], "little")
            # The program's path, padding, its arguments, and then its environment: not read.
            rest = data[4:].split(b"\0", 1)[-1].lstrip(b"\0")
            arguments = [os.fsdecode(part) for part in rest.split(b"\0", count)[:count]]
        return os.fsdecode(path.value), arguments
