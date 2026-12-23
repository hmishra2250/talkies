"""Showing the user one program in a terminal: its window, its tab and its tmux pane.

Where a program runs is asked of the system, by its process: which terminal device it has, and
which app that device belongs to. The one thing taken from what a hook passes on is the tmux
server's socket, and only when it is one of this user's own sockets; the pane is then the one tmux
itself lists for that device. Nothing goes through a shell, and nothing becomes part of a script:
a device's name is an argument of it, once it is seen to be one.

- tmux: its own commands pick the window and the pane in the client that shows them.
- Terminal and iTerm2: AppleScript picks the tab. macOS asks the user about that once for each
  app, so it is only tried when they ask to be taken there, and the pill says what it is for.
- Any other app comes to the front as it is, and Talkies says that it can't pick the tab.

Nothing here presses a key or types into a terminal.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import apps
from .platform import IS_MACOS
from .project_folder import Process, Processes, system_processes

LOG = logging.getLogger("talkies.terminals")

RUN_SECONDS = 4.0
ASKED_SECONDS = 60.0  # the first time, macOS's question about the app is up meanwhile
DEEP = 40  # programs above a program looked at, at most

# What a terminal device is called; what is written otherwise is never passed on.
_DEVICE = re.compile(r"/dev/(?:ttys[0-9]{3,5}|pts/[0-9]{1,6})")
_ODD = re.compile(r"[\x00-\x1f\x7f]")

# Why the very place isn't in front. "" when it is.
GONE = "gone"  # the program isn't in any terminal now
DETACHED = "detached"  # its tmux session is shown in no window
NO_WINDOW = "no window"  # the app it runs in wasn't found
STAYED = "stayed"  # the app didn't come to the front
NO_TABS = "no tabs"  # the app is in front, and Talkies can't pick a tab in it
NOT_ALLOWED = "not allowed"  # the same, as macOS or the user said no
UNMOVED = frozenset({GONE, DETACHED, NO_WINDOW})  # nothing was brought to the front

_FIND_IN_TERMINAL = """\
on run argv
	set wanted to item 1 of argv
	set shown to ""
	tell application id "com.apple.Terminal"
		try
			set shown to tty of selected tab of front window
		end try
		repeat with aWindow in windows
			try
				repeat with aTab in tabs of aWindow
					if tty of aTab is wanted then
						if miniaturized of aWindow then set miniaturized of aWindow to false
						set selected of aTab to true
						set index of aWindow to 1
						return "found " & shown
					end if
				end repeat
			end try
		end repeat
	end tell
	return "none"
end run
"""
_FIND_IN_ITERM = """\
on run argv
	set wanted to item 1 of argv
	set shown to ""
	tell application id "com.googlecode.iterm2"
		try
			set shown to tty of current session of current window
		end try
		repeat with aWindow in windows
			repeat with aTab in tabs of aWindow
				repeat with aSession in sessions of aTab
					if tty of aSession is wanted then
						select aSession
						select aTab
						select aWindow
						return "found " & shown
					end if
				end repeat
			end repeat
		end repeat
	end tell
	return "none"
end run
"""
# The apps whose tabs can be picked, by the name the window server gives them.
SCRIPTS = {"Terminal": _FIND_IN_TERMINAL, "iTerm2": _FIND_IN_ITERM}

Run = Callable[[list[str], str, float], tuple[int, str, str]]


def is_device(name: object) -> bool:
    return isinstance(name, str) and _DEVICE.fullmatch(name) is not None


def tmux_socket(given: object) -> str:
    """The server's socket named in $TMUX ("/private/tmp/tmux-501/default,4242,0"), or "" for
    anything that isn't a socket of this user's."""

    if not isinstance(given, str) or len(given) > 400 or _ODD.search(given):
        return ""
    path = given.rsplit(",", 2)[0]
    if not path.startswith("/"):
        return ""
    try:
        found = os.lstat(path)
    except (OSError, ValueError):
        return ""
    return path if stat.S_ISSOCK(found.st_mode) and found.st_uid == os.getuid() else ""


def above(pid: int, processes: Processes) -> Iterator[Process]:
    """A program, what started it, what started that, and so on."""

    for _ in range(DEEP):
        process = processes.one(pid) if pid > 1 else None
        if process is None:
            return
        yield process
        pid = process.parent


@dataclass(frozen=True, slots=True)
class Before:
    """What a terminal showed until something else was picked in it: a tmux client's pane, or an
    app's tab. ``name`` is the client's device, or the app's name."""

    name: str
    shown: str  # the pane, or the tab's device
    tmux: tuple[str, ...] = ()  # the command that reaches the client's server


@dataclass(frozen=True, slots=True)
class Reached:
    trouble: str = ""  # one of those above
    app: str = ""
    target: str = ""  # the app in front, as injector.capture_target names it
    before: tuple[Before, ...] = ()

    @property
    def moved(self) -> bool:
        return self.trouble not in UNMOVED and self.trouble != STAYED


def _run(command: list[str], given: str, seconds: float) -> tuple[int, str, str]:
    try:
        done = subprocess.run(
            command,
            input=given,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=seconds,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", type(exc).__name__
    return done.returncode, done.stdout, done.stderr


class Terminals:
    def __init__(
        self,
        front: Callable[[], str | None],
        *,
        asked: Path,
        asking: Callable[[str], None],
        processes: Callable[[], Processes] = system_processes,
        run: Run = _run,
        running: Callable[[], dict[str, str]] = apps.running,
        forward: Callable[..., bool] = apps.bring_forward,
        owner: Callable[[str], int | None] | None = None,
    ) -> None:
        """``front``: the app in front (injector.capture_target). ``asked``: where the apps macOS
        has asked the user about are kept. ``asking``: told an app's name before it does.
        ``owner``: the process of one of the ``running`` apps' targets."""

        self._front, self._asked, self._asking = front, asked, asking
        self._processes, self._run, self._running = processes, run, running
        self._forward, self._owner = forward, owner or _owner

    def reach(self, pid: int, socket: str = "") -> Reached:
        """Bring to the front what shows the program ``pid``. ``socket``: from tmux_socket."""

        processes = self._processes()
        chain = list(above(pid, processes))
        device = chain[0].terminal if chain else ""
        if not chain:
            return Reached(GONE)
        if not is_device(device):
            return self._app_alone(chain)
        before: tuple[Before, ...] = ()
        exact = True
        server = next((one for one in chain if one.name.startswith("tmux")), None)
        if server is not None:
            tmux = self._tmux(server, socket, processes)
            pane = self._pane(tmux, server.pid, device) if tmux else ""
            if not pane:
                return Reached(GONE if tmux else NO_WINDOW)
            client = self._client(tmux, pane)
            if client is None:
                return Reached(DETACHED)
            chain = list(above(client.pid, processes))
            found = self._app(chain)
            if found is None:
                return Reached(NO_WINDOW)
            before = (self._show_pane(tmux, client, pane),)
            device, exact = client.device, not client.control
        else:
            found = self._app(chain)
            if found is None:
                return Reached(NO_WINDOW)
        app, target = found
        trouble = "" if exact else NO_TABS
        if exact:
            trouble, tab = self.pick_tab(app, device)
            before += tab
        if not self._forward(target, self._front):
            return Reached(STAYED, app, target, before)
        return Reached(trouble, app, target, before)

    def _app_alone(self, chain: list[Process]) -> Reached:
        """A program without a terminal, in an app of its own (an editor's agent)."""

        found = self._app(chain)
        if found is None:
            return Reached(NO_WINDOW)
        came = self._forward(found[1], self._front)
        return Reached(NO_TABS if came else STAYED, *found)

    def _app(self, chain: list[Process]) -> tuple[str, str] | None:
        """The app one of these programs is: its name, and what brings it forward."""

        running = self._running()
        by_process = {self._owner(target): (name, target) for name, target in running.items()}
        for process in chain:
            if found := by_process.get(process.pid):
                return found
            # Its sessions belong to a server that isn't the app's child.
            if process.name.startswith("iTermServer") and "iTerm2" in running:
                return "iTerm2", running["iTerm2"]
        return None

    # ---- tmux ----------------------------------------------------------------------------------

    def _tmux(self, server: Process, socket: str, processes: Processes) -> tuple[str, ...]:
        """How to give the server a command: its own program, as another version's may not be
        understood, and its socket. Empty when either isn't known."""

        program = processes.command(server.pid)[0]
        if Path(program).name != "tmux":
            program = shutil.which("tmux") or ""
        return (program, "-S", socket) if program and socket else ()

    def _ask(self, tmux: tuple[str, ...], *command: str) -> list[list[str]]:
        code, said, _error = self._run([*tmux, *command], "", RUN_SECONDS)
        return [line.split() for line in said.splitlines()] if code == 0 else []

    def _pane(self, tmux: tuple[str, ...], server: int, device: str) -> str:
        """The pane with this device, of the server the program really runs under."""

        wanted = "#{pid} #{pane_tty} #{pane_id}"
        for row in self._ask(tmux, "list-panes", "-a", "-F", wanted):
            if row[:2] == [str(server), device] and len(row) == 3 and _is_pane(row[2]):
                return row[2]
        return ""

    def _client(self, tmux: tuple[str, ...], pane: str) -> _Client | None:
        """The window to show the pane in: one that shows its session, or the one used last."""

        sessions = {
            row[1]
            for row in self._ask(tmux, "list-panes", "-a", "-F", "#{pane_id} #{session_id}")
            if len(row) == 2 and row[0] == pane
        }
        wanted = "#{client_tty} #{client_pid} #{session_id} #{pane_id} #{client_activity}"
        clients = []
        for row in self._ask(tmux, "list-clients", "-F", wanted + " #{?client_control_mode,1,0}"):
            if len(row) != 6 or not is_device(row[0]) or not _is_pane(row[3]):
                continue
            if not (row[1].isdigit() and row[4].isdigit() and re.fullmatch(r"\$\d+", row[2])):
                continue
            clients.append(
                _Client(row[0], int(row[1]), row[2] in sessions, row[3], int(row[4]), row[5] == "1")
            )
        return max(clients, key=lambda one: (not one.control, one.here, one.used), default=None)

    def _show_pane(self, tmux: tuple[str, ...], client: _Client, pane: str) -> Before:
        """Pick the pane, in its window, in its session, in the client."""

        picked = ["select-window", "-t", pane, ";", "select-pane", "-t", pane]
        if not client.here:
            picked += [";", "switch-client", "-c", client.device, "-t", pane]
        self._ask(tmux, *picked)
        return Before(client.device, client.pane, tmux)

    # ---- tabs ----------------------------------------------------------------------------------

    def pick_tab(self, app: str, device: str) -> tuple[str, tuple[Before, ...]]:
        """Pick the tab with this device in Terminal or iTerm2, in its window: why it couldn't
        be, and the tab that was shown."""

        script = SCRIPTS.get(app)
        if script is None or not is_device(device):
            return NO_TABS, ()
        first = app not in self._asked_about()
        if first:
            self._asking(app)
        code, said, error = self._run(
            ["/usr/bin/osascript", "-", device], script, ASKED_SECONDS if first else RUN_SECONDS
        )
        if first and code >= 0:  # not when the question is still up
            self._remember(app)
        if code != 0:
            LOG.info("The tab wasn't picked in %s (%d)", app, code)
            return NOT_ALLOWED if "-1743" in error else NO_TABS, ()
        found, _, shown = said.strip().partition(" ")
        if found != "found":
            return NO_TABS, ()
        return "", (Before(app, shown),) if is_device(shown) and shown != device else ()

    def _asked_about(self) -> list[str]:
        try:
            kept = json.loads(self._asked.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return kept if isinstance(kept, list) else []

    def _remember(self, app: str) -> None:
        try:
            self._asked.parent.mkdir(parents=True, exist_ok=True)
            self._asked.write_text(json.dumps([*self._asked_about(), app]), encoding="utf-8")
        except OSError:
            LOG.debug("Couldn't note that macOS asked about %s", app, exc_info=True)

    # ---- and back ------------------------------------------------------------------------------

    def put_back(self, before: list[Before]) -> None:
        """Show again what the terminals showed, the last one changed first."""

        for one in reversed(before):
            if one.tmux:
                pane = one.shown
                self._ask(
                    one.tmux,
                    *("select-window", "-t", pane, ";", "select-pane", "-t", pane, ";"),
                    *("switch-client", "-c", one.name, "-t", pane),
                )
            else:
                self.pick_tab(one.name, one.shown)


@dataclass(frozen=True, slots=True)
class _Client:
    device: str
    pid: int
    here: bool  # it shows the pane's session already
    pane: str  # the one it shows now
    used: int
    control: bool  # iTerm2's own windows for tmux, which tmux can't pick a tab of


def _is_pane(name: str) -> bool:
    return re.fullmatch(r"%\d{1,9}", name) is not None


def _owner(target: str) -> int | None:
    if IS_MACOS:
        return int(target) if target.isdigit() else None
    from . import linux_context

    return linux_context.window_pid(target)
