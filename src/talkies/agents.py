"""The coding agents that wait for their user: how many, taking the user to one, and back.

A hook in the agent (agent_waiting.py) says when it stops to ask for permission, asks a question
or has finished. From then on Talkies looks once a second whether it still waits, without asking
the agent anything, and lets go of it when it doesn't: a count that is wrong is worse than none.
It has stopped waiting when

- its process has ended, or no longer has its terminal's keyboard;
- it writes to its terminal, second after second, with nothing being typed there: an agent at
  work shows that it is (a timer, a spinner), and one that waits is still;
- its session's file has a new message (Claude Code's; only the kind of each line is looked at).

``next`` is the shortcut: it brings the terminal of the one that has waited longest to the front
(terminals.py), and pressed again the next one's; after the last one it goes back. Once Talkies
has pressed Return after an answer dictated there ("press enter"), it goes back by itself to the
window and field the user left, as "Go back and paste" does. Not when they have moved meanwhile.

Talkies answers nobody here: it takes the user to the prompt, and they read it and say.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import re
import stat
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import agent_waiting, apps, place, terminals, wayland
from .menu_rows import cut
from .platform import IS_MACOS
from .project_folder import Process, Processes, system_processes

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .injector import Destination

LOG = logging.getLogger("talkies.agents")

WAITS, NEXT, GO = "agent_waits", "next_agent", "go_to_agent"
COMMANDS = frozenset({WAITS, NEXT, GO})

NAMES = frozenset({"Claude Code", "Codex", "Cursor"})
BLOCKED = frozenset({agent_waiting.PERMISSION, agent_waiting.QUESTION})
REASONS = BLOCKED | {agent_waiting.YOUR_TURN, agent_waiting.FINISHED}

LOOK_SECONDS = 0.9  # between two looks at the same agent
BUSY_LOOKS = 3  # this many at which it had written, and no longer pause: it is at work
# How long a pause that is. Linux notes when a terminal was written to only every 8 seconds.
STILL_SECONDS = 0.5 if IS_MACOS else 10.0
SETTLE_SECONDS = 2.0  # an agent may still write down its own last message after it says it waits
DONE_SECONDS = 3600.0  # one that only has finished isn't news after an hour
VISIT_SECONDS = 1800.0  # nobody is taken back to where they were longer ago
ANSWERED_SECONDS = 5.0  # an agent at work so soon after Return is told of has had that answer
SENT_SECONDS = 0.15  # Return is the terminal's before another window comes forward
MOST = 20  # agents kept at once
FOLDER = 30  # characters of its name

# Between a hook and its agent: what runs the hook's command.
_RUNNERS = re.compile(r"(?:-?(?:sh|bash|zsh|dash|fish|ksh|tcsh)|env|uv|uvx|talkies.*|python[\d.]*)")
# Not agents: the command was typed by hand in a terminal, or its agent has already gone.
_NOT_AGENTS = re.compile(r"(?:login|launchd|systemd|init|sshd.*|tmux.*|screen|su|sudo)", re.I)

HERE_MS = 5000
KIND = "agent"  # on the pill


def agent_above(hook: int, processes: Processes) -> Process | None:
    """The agent that ran a hook: the first program above it that isn't there to run it."""

    for process in terminals.above(hook, processes):
        if process.pid == hook or _RUNNERS.fullmatch(process.name.casefold()):
            continue
        return None if _NOT_AGENTS.fullmatch(process.name) else process
    return None


def plain(name: object, room: int) -> str:
    """A name from a hook, as it can stand in a menu: one line, nothing that isn't seen or that
    turns the text around it."""

    if not isinstance(name, str):
        return ""
    joiners = "\u200c\u200d"  # Hindi is written with them
    kept = "".join(
        " " if letter.isspace() else letter
        for letter in name[:400]
        if letter in joiners or letter.isspace() or unicodedata.category(letter)[0] != "C"
    )
    return cut(kept, room)


def ago(seconds: float) -> str:
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


class Session:
    """Claude Code's file of one session: whether a message was added since it was last quiet.
    Nothing of what the messages say is kept or looked at."""

    MOST = 262_144  # read at one look

    def __init__(self, path: Path, size: int) -> None:
        self.path, self.size = path, size

    @classmethod
    def at(cls, given: object) -> Session | None:
        """The file a hook names, if it is a session's: a file of this user's, not a link."""

        if not isinstance(given, str) or len(given) > 1000 or not given.endswith(".jsonl"):
            return None
        path = Path(given)
        if not path.is_absolute() or any(ord(letter) < 32 for letter in given):
            return None
        try:
            found = os.lstat(path)
        except (OSError, ValueError):
            return None
        mine = stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid()
        return cls(path, found.st_size) if mine else None

    def settle(self) -> None:
        with contextlib.suppress(OSError):
            self.size = os.lstat(self.path).st_size

    def went_on(self) -> bool:
        """Whether the user or the agent has said something since. A line half written is looked
        at again; what a session notes about itself is no message."""

        try:
            if os.lstat(self.path).st_size <= self.size:
                return False
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with open(os.open(self.path, flags), "rb") as file:
                file.seek(self.size)
                added = file.read(self.MOST)
        except OSError:
            return False
        whole = added.rfind(b"\n") + 1
        if not whole and len(added) == self.MOST:
            return True  # one line longer than any note
        self.size += whole
        for line in added[:whole].splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") in {"user", "assistant"}:
                return True
        return False


@dataclass(slots=True, eq=False)
class Waiting:
    number: int
    agent: str
    why: str
    folder: str
    pid: int
    started: float  # when the process did: a later one can have its number
    device: str  # its terminal's, "" for none
    socket: str  # its tmux server's, "" for none
    session: Session | None
    since: float
    looked: float
    times: tuple[int, int] = (0, 0)  # when its terminal was last read from, and written to
    wrote: float = 0.0  # when a look last found that it had written
    busy: int = 0  # looks at which it had, without a pause between them

    @property
    def name(self) -> str:
        return self.folder or self.agent

    def label(self, now: float) -> str:
        """Its row in the menu: "webshop, Claude Code, has a question, 4 min"."""

        parts = (self.folder, self.agent, self.why, ago(now - self.since))
        return ", ".join(part for part in parts if part)

    def said(self, now: float) -> str:
        """The same after its name, on the pill."""

        return f"{self.agent} {self.why} · {ago(now - self.since)}"


@dataclass(slots=True, eq=False)
class _Visit:
    """The user has been taken to an agent, and not yet back."""

    start: Destination | None  # where they were
    at: float
    seen: set[int] = field(default_factory=set)  # the agents shown since they left
    before: dict[str, terminals.Before] = field(default_factory=dict)
    agent: int = 0
    target: str = ""  # the terminal's app
    there: Destination | None = None  # the place in it
    away: int = 0  # looks in a row at which another app was in front
    looked: float = 0.0
    over: float | None = None  # when the agent was seen to have stopped waiting


class Agents:
    """Called from the socket's threads, the service's loop and the end of a dictation. ``_lock``
    is for the list and never held for long; ``_moving`` for as long as the user is being taken
    somewhere."""

    def __init__(
        self,
        service: TalkiesService,
        *,
        shown: terminals.Terminals,
        say: Callable[[dict[str, Any]], None],
        app_name: Callable[[str | None], str],
        processes: Callable[[], Processes] = system_processes,
        clock: Callable[[], float] = time.time,
        still: float = STILL_SECONDS,
        times: Callable[[str], os.stat_result] = os.stat,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._service, self._terminals, self._say = service, shown, say
        self._app_name, self._processes = app_name, functools.cache(processes)
        self._clock, self._times, self._pause, self._still = clock, times, pause, still
        self._lock, self._moving = threading.Lock(), threading.Lock()
        self._waiting: dict[int, Waiting] = {}  # by their number
        self._numbers = 0
        self._visit: _Visit | None = None

    def handle(self, command: str, request: dict[str, Any]) -> dict[str, Any]:
        """One request on the socket. The way to an agent is gone on a thread of its own: macOS
        may put a question to the user in the middle of it."""

        if command == WAITS:
            return self.waits(request)
        number = request.get("id") if command == GO else None
        if command == GO and (isinstance(number, bool) or not isinstance(number, int)):
            return {"ok": False, "error": "Which agent?"}
        if not self.up():
            return {"ok": False, "error": "No agent is waiting for you"}
        threading.Thread(target=self.go, args=(number,), name="talkies-agent", daemon=True).start()
        return {"ok": True}

    # ---- who waits -----------------------------------------------------------------------------

    def waits(self, request: dict[str, Any]) -> dict[str, Any]:
        """A hook says that its agent waits. Only the kind of agent, why and the folder's name
        are taken from it, each checked; the rest is asked of the system."""

        agent, why = request.get("agent"), request.get("why")
        pid = request.get("pid")
        if not (isinstance(agent, str) and isinstance(why, str)) or (
            agent not in NAMES or why not in REASONS
        ):
            return {"ok": False, "error": "Not an agent Talkies knows"}
        if isinstance(pid, bool) or not isinstance(pid, int) or not 1 < pid < 1 << 31:
            return {"ok": False, "error": "Not a process"}
        processes = self._processes()
        found = agent_above(pid, processes)
        if found is None:
            return {"ok": True, "counted": False}
        device = found.terminal if terminals.is_device(found.terminal) else ""
        session = Session.at(request.get("session")) if agent == "Claude Code" else None
        if (device and not found.in_front) or not (device or session):
            return {"ok": True, "counted": False}  # nothing would say when it goes on
        with self._lock:
            now, started = self._clock(), processes.started(found.pid)
            entry = next((one for one in self._waiting.values() if one.pid == found.pid), None)
            if entry is not None and (entry.started != started or self._over(entry, processes)):
                del self._waiting[entry.number]
                entry = None
            if entry is None:
                if len(self._waiting) >= MOST:
                    return {"ok": True, "counted": False}
                self._numbers += 1
                entry = Waiting(
                    *(self._numbers, agent, why, "", found.pid, started, device, "", None, now),
                    looked=now,
                )
                self._waiting[entry.number] = entry
                LOG.info("%s %s (%d waiting)", agent, why, len(self._waiting))
            entry.why, entry.folder = why, plain(request.get("folder"), FOLDER)
            entry.socket = terminals.tmux_socket(request.get("tmux"))
            entry.session = session
            entry.times, entry.busy = self._terminal_times(entry), 0
        return {"ok": True, "counted": True}

    def _terminal_times(self, entry: Waiting) -> tuple[int, int]:
        if not entry.device:
            return 0, 0
        try:
            found = self._times(entry.device)
        except OSError:
            return 0, 0
        return found.st_atime_ns, found.st_mtime_ns

    def tick(self) -> None:
        """About once a second, from the service's loop."""

        self._look_at_visit()
        if not self._waiting:
            return
        with self._lock:
            now, processes = self._clock(), self._processes()
            for entry in list(self._waiting.values()):
                if 0 <= now - entry.looked < LOOK_SECONDS:
                    continue
                entry.looked = now
                if self._over(entry, processes):
                    del self._waiting[entry.number]
                    if (visit := self._visit) is not None and visit.agent == entry.number:
                        visit.over = now
                    LOG.info("%s no longer waits (%d waiting)", entry.agent, len(self._waiting))

    def _over(self, entry: Waiting, processes: Processes) -> bool:
        """Whether an agent has stopped waiting."""

        process = processes.one(entry.pid)
        if process is None or processes.started(entry.pid) != entry.started:
            return True
        if entry.device and (process.terminal != entry.device or not process.in_front):
            return True
        now = self._clock()
        age = now - entry.since
        if entry.session is not None:
            if age < SETTLE_SECONDS:
                entry.session.settle()
            elif entry.session.went_on():
                return True
        (read, written), entry.times = entry.times, self._terminal_times(entry)
        if entry.times[1] == written:
            entry.busy = entry.busy if now - entry.wrote < self._still else 0
        elif entry.times[0] == read:  # else somebody types there, and it only shows that
            entry.busy, entry.wrote = entry.busy + 1, now
        if entry.busy >= BUSY_LOOKS:
            return True
        return entry.why not in BLOCKED and age > DONE_SECONDS

    def _let_go(self, number: int) -> None:
        with self._lock:
            self._waiting.pop(number, None)

    def up(self) -> bool:
        """Whether the shortcut has somewhere to go; else it is the app's in front. Takes no
        lock: the Mac's event tap asks."""

        return bool(self._waiting) or self._visit is not None

    def rows(self) -> list[dict[str, Any]]:
        """For the menu, the one that has waited longest first."""

        now = self._clock()
        return [{"id": one.number, "text": one.label(now)} for one in self._longest_first()]

    def _longest_first(self) -> list[Waiting]:
        with self._lock:
            return sorted(self._waiting.values(), key=lambda one: (one.since, one.number))

    # ---- there ---------------------------------------------------------------------------------

    def go(self, number: int | None = None) -> None:
        """Take the user to the agent ``number``, or to the next one: of those not shown since
        they left, the one that has waited longest. After the last one, back."""

        with self._moving:
            try:
                self._go(number)
            except Exception:
                LOG.exception("Couldn't go to the agent")
                self._say({"kind": "error", "message": "Couldn’t go to the agent"})

    def _go(self, number: int | None) -> None:
        injector, visit = self._service.injector, self._visit
        front = injector.capture_target()
        if visit is not None and front != visit.target:
            visit = self._visit = None  # they left by themselves, and start anew from here
        queue = self._longest_first()
        if number is not None:
            queue = [one for one in queue if one.number == number]
        elif visit is not None:
            queue = [one for one in queue if one.number not in visit.seen]
            if not queue:
                self._back(visit)
                return
        if visit is None:
            visit = _Visit(injector.capture_place(front) if front else None, self._clock())
        missed: tuple[Waiting, terminals.Reached] | None = None
        for one in queue:
            reached = self._terminals.reach(one.pid, one.socket)
            for before in reached.before:  # the first is what the user had there
                visit.before.setdefault(before.name, before)
            if reached.trouble == terminals.GONE:
                self._let_go(one.number)
                continue
            if not reached.moved:
                missed = missed or (one, reached)
                continue
            visit.seen.add(one.number)
            visit.agent, visit.target, visit.away = one.number, reached.target, 0
            visit.over = None
            visit.there = injector.capture_place(reached.target)
            self._visit = visit
            self._tell(one, reached)
            return
        if missed is not None:
            self._tell(*missed)
        else:
            self._say({"kind": "quiet", "message": "No agent waits now"})

    def _tell(self, one: Waiting, reached: terminals.Reached) -> None:
        app = _short_app(self._app_name(reached.target) or reached.app)
        message, detail = one.name, one.said(self._clock())
        if reached.trouble == terminals.NO_TABS:
            message, detail = f"{one.name} is in {app}", "Talkies can’t pick its tab there"
        elif reached.trouble == terminals.NOT_ALLOWED:
            message = f"{one.name} is in {app}"
            detail = "To pick its tab: System Settings, Privacy, Automation"
        elif reached.trouble == terminals.DETACHED:
            message, detail = f"{one.name} is in tmux", "No window shows its session"
        elif reached.trouble == terminals.STAYED:
            message, detail = f"{one.name} is in {app}", f"{app} didn’t come to the front"
        elif reached.trouble == terminals.NO_WINDOW and not apps.available():
            message, detail = f"{one.name} is waiting", "To be taken there, install xdotool"
            if wayland.is_wayland():
                detail = "Talkies can’t switch apps on Wayland"
        elif reached.trouble == terminals.NO_WINDOW:
            message, detail = f"Couldn’t find {one.name}", "Its window isn’t known"
        self._say({"kind": KIND, "message": message, "detail": detail, "auto_hide_ms": HERE_MS})

    # ---- and back ------------------------------------------------------------------------------

    def sent(self) -> None:
        """Return has just been pressed after a dictation. If it was the answer to the agent the
        user was taken to, they are taken back."""

        if self._visit is None or not self._moving.acquire(blocking=False):
            return
        try:
            visit = self._visit
            if visit is None or not (visit.agent in self._waiting or self._just_over(visit)):
                return  # answered before, by hand: they stay where they are
            if self._service.injector.whereabouts(visit.there) == place.MOVED:
                self._visit = None
                return
            self._let_go(visit.agent)
            if self._service.active is not None:
                return  # talking again already: the keyboard stays under the words
            self._pause(SENT_SECONDS)
            self._back(visit)
        except Exception:
            LOG.exception("Couldn't go back from the agent")
        finally:
            self._moving.release()

    def _just_over(self, visit: _Visit) -> bool:
        """The agent took the answer up before this was told of it."""

        return visit.over is not None and self._clock() - visit.over < ANSWERED_SECONDS

    def _back(self, visit: _Visit) -> None:
        self._visit = None
        start, injector = visit.start, self._service.injector
        if start is None or not start.target:
            return
        if start.target == visit.target:  # the same app: its tab and pane were changed
            self._terminals.put_back(list(visit.before.values()))
        injector.go_back(start)
        # Nothing is typed here, so the window is enough: a field that can't be told from
        # another isn't claimed.
        if injector.capture_target() == start.target:
            app = _short_app(self._app_name(start.target))
            self._say({"kind": "done", "message": f"Back in {app}" if app else "Back"})
        else:
            self._say({"kind": "quiet", "message": "Couldn’t go back"})

    def _look_at_visit(self) -> None:
        """Whether the user has moved on by themselves: then nobody takes them back."""

        if self._visit is None or not self._moving.acquire(blocking=False):
            return
        try:
            visit = self._visit
            if visit is None or 0 <= self._clock() - visit.looked < LOOK_SECONDS:
                return
            visit.looked = self._clock()
            elsewhere = self._service.injector.capture_target() != visit.target
            visit.away = visit.away + 1 if elsewhere else 0
            if visit.away >= 2 or self._clock() - visit.at > VISIT_SECONDS:
                self._visit = None
        finally:
            self._moving.release()


def _short_app(name: str) -> str:
    return cut(name, 24)
