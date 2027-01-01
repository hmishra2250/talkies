"""Talkies menu bar app for macOS.

``talkies app`` (normally started by Talkies.app's launcher, see macos_bundle.py) runs an AppKit
accessory app with:

* a menu bar icon whose menu starts and stops recordings and shows the permissions;
* the Talkies window: the same dashboard UI as on Linux, in a WKWebView instead of a browser tab;
* the daemon (``python -m talkies daemon``) as a supervised child process. Being the app's child is
  what makes macOS attribute Microphone, Accessibility and Input Monitoring to "Talkies".

The top half of this module is plain Python, tested on any host. AppKit and WebKit are imported
only inside :func:`run_app`, so importing this module never needs PyObjC.
"""

from __future__ import annotations

import contextlib
import fcntl
import itertools
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import dataclass, replace
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import command_key, macos_window, menu_rows, one_service, why_not
from .companion import PRESETS
from .config import runtime_dir, state_dir
from .exports import file_bytes
from .overlay import clock_text
from .platform import python_command

LOG = logging.getLogger("talkies.app")

SHOW_WINDOW_NOTIFICATION = "dev.talkies.app.showWindow"
QUIT_NOTIFICATION = "dev.talkies.app.requestQuit"
TOGGLE_LIVE_PANEL_NOTIFICATION = "dev.talkies.app.toggleLivePanel"
TOGGLE_PANEL_NOTIFICATION = "dev.talkies.app.togglePanel"
LOOK_OVER_NOTIFICATION = "dev.talkies.app.lookOver"
CHECK_FOR_UPDATES = {"command": "update_check", "source": "menu"}
POLL_SECONDS = 0.5
RESTART_GRACE_SECONDS = 2.0  # for the poll to start the service, once its restart is due
STATUS_TIMEOUT_SECONDS = 1.5
MENU_STATUS_SECONDS = 0.2  # what a menu about to open waits for a fresh status, at most
LATE_SECONDS = 5.0  # without an answer this long, the service is busy with something, not late
ERROR_SECONDS = 60.0  # how long the menu and the tooltip tell of a request that failed
MICROPHONE_SECONDS = 5.0  # between two looks at the microphone's permission: each takes 10 ms
QUITTING_SECONDS = 20.0  # what a Talkies opened while the last one quits waits for it, at most
WINDOW_SECONDS = 3.0  # a window asked to quit has gone by then, or it stays for what it holds
QUITTING = "quitting"  # in the lock's file, after the number of the app that has it
ENDS_RECORDING = frozenset({"stop", "cancel"})
MAX_BACKOFF_SECONDS = 60.0
HEALTHY_UPTIME_SECONDS = 30.0
LOG_ROTATE_BYTES = 5_000_000

_PANE = "x-apple.systempreferences:com.apple.preference.security?"
SETTINGS_PANES = {
    "microphone": _PANE + "Privacy_Microphone",
    "accessibility": _PANE + "Privacy_Accessibility",
    "input_monitoring": _PANE + "Privacy_ListenEvent",
}
PERMISSION_LABELS = {
    "microphone": "Microphone",
    "accessibility": "Accessibility (paste)",
    "input_monitoring": "Input Monitoring (hold key)",
}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

_KEY_NAMES = {
    "Fn": "fn",
    "Alt_R": "Right Option",
    "Alt_L": "Option",
    "Super_R": "Right Command",
    "Super_L": "Command",
    "Control_R": "Right Control",
    "Control_L": "Control",
    "Shift_R": "Right Shift",
    "space": "Space",
}


# --- pure helpers -------------------------------------------------------------------------------


def key_label(binding: str | None) -> str:
    """A readable name for a daemon hold-key binding such as ``Fn`` or ``Alt_R``."""

    if not binding:
        return "fn"
    parts = [part for part in binding.replace(" ", "").split("+") if part]
    return "+".join(_KEY_NAMES.get(part, part) for part in parts) or binding


def hold_hint(binding: str | None) -> str:
    key = key_label(binding)
    if key == "fn":
        return "Hold fn to dictate, fn + Space for hands-free"
    return f"Hold {key} to dictate, double-tap for hands-free"


def elapsed_label(started_at: str | None, now: datetime | None = None, *, away: float = 0.0) -> str:
    """``m:ss`` since an ISO timestamp from the daemon, less ``away`` seconds paused, or ""
    when unknown."""

    if not started_at:
        return ""
    try:
        start = datetime.fromisoformat(started_at)
    except ValueError:
        return ""
    current = now or datetime.now(start.tzinfo)
    return clock_text((current - start).total_seconds() - away)


# The shell's look, kept as data so the design system can swap values without touching logic.
# Menu bar icons: (glyph, SF Symbol fallback). A "talkies…" glyph is the Talkies mark drawn in
# code (src/talkies/assets/menubar-template.svg: three waveform bars resolving into a text caret).
# "talkies" is a template image that macOS tints. "talkies.live" paints the bars Aqua Splash,
# the colour that means the microphone is live. "talkies.work" and "talkies.off" dim the bars
# while transcribing or loading, and when stopped. Anything else is an SF Symbol name.
MENU_BAR_SYMBOLS: dict[str, tuple[str, str]] = {
    "ready": ("talkies", "waveform"),
    "recording": ("talkies.live", "mic.fill"),
    "hands_free": ("talkies.live", "mic.fill"),
    "paused": ("pause.circle", "waveform"),  # the microphone is off: nothing is the live colour
    "transcribing": ("talkies.work", "waveform"),
    "loading": ("talkies.work", "waveform"),
    "permission": ("exclamationmark.triangle", "waveform"),
    "call": ("record.circle", "waveform"),  # a call is on and isn't being recorded
    "starting": ("talkies.off", "waveform"),
    "stopped": ("talkies.off", "waveform"),
}
# The glyph on an 18 pt grid, y down: (x, y, width, height, corner radius).
MENU_BAR_GLYPH_BARS = ((2, 7, 2, 4, 1), (5.5, 4.5, 2, 9, 1), (9, 6, 2, 6, 1))
MENU_BAR_GLYPH_CARET = (
    (13.25, 3, 1.5, 12, 0.75),
    (12, 2.5, 4, 1.5, 0.75),
    (12, 14, 4, 1.5, 0.75),
)
# (first menu line, menu bar tooltip). {key} is the hold key, e.g. "fn". The first line is a
# plain statement, as in docs/design-system/v2 ("Talkies is ready", "Listening in Slack"); a
# recording's elapsed time follows it, quieter.
MENU_TEXT: dict[str, tuple[str, str]] = {
    "ready": ("Talkies is ready", "Talkies is ready. Hold {key} to dictate."),
    "recording": ("Listening", "Listening…"),
    "hands_free": ("Listening hands-free", "Listening hands-free. Press {key} to finish."),
    "note": ("Recording a voice note", "Recording a voice note…"),
    "meeting": ("Recording a meeting", "Recording a meeting…"),
    "paused_dictation": (
        "Dictation paused",
        "Dictation paused. Your words are kept. Press {key} to finish.",
    ),
    "paused_note": ("Voice note paused", "Voice note paused. Nothing is being recorded."),
    "paused_meeting": ("Meeting paused", "Meeting paused. Nothing is being recorded."),
    "transcribing": ("Transcribing", "Transcribing…"),
    "loading": ("Loading the speech model", "Loading the speech model…"),
    "permission": ("Talkies needs permission", "Talkies needs permission. Open the menu."),
    "call": ("{app} call, not recorded", "{app} call, not recorded. Open the menu to record it."),
    "starting": ("Starting Talkies", "Starting Talkies…"),
    "stopped": ("Talkies isn't running", "Talkies isn't running."),
}
WINDOW_METRICS = {
    "default_size": (960, 680),
    "min_size": (760, 520),
    "drag_strip_height": 28,  # transparent title bar strip that moves the window
    "sidebar_width": 212,  # the page's Mac sidebar column (app.css .app), where the glass is
}
GLASS_OVERLAP = 32  # points of sidebar glass hidden under the page (more than its corner)
# The live panel: the Meeting page's compact view (web/js, page "live") floating over the call.
LIVE_PANEL_METRICS = {
    "default_size": (360, 520),
    "min_size": (280, 320),
    "margin": 20,  # in from the screen's top-right corner, where it first opens
    "drag_strip_height": 28,  # the transparent title bar strip that moves it
}
# The page's --canvas colour, shown before the page paints (no white flash in dark mode).
WINDOW_BACKGROUND = {"light": "#F7F9F9", "dark": "#0D1719"}
USER_AGENT_APP_NAME = "TalkiesMac"
DEFAULT_DASHBOARD_URL = "http://127.0.0.1:8765/"


@dataclass(frozen=True, slots=True)
class MenuState:
    kind: str  # key into MENU_BAR_SYMBOLS / MENU_TEXT
    title: str  # first, disabled line of the menu
    tooltip: str = ""
    recording: bool = False
    busy: bool = False
    available: bool = False  # the daemon answers requests
    mode: str | None = None
    needs_permission: bool = False
    elapsed: str = ""  # m:ss recorded so far, shown after the title
    paused: bool = False  # recording, but capturing nothing until it is resumed
    pausable: bool = False  # it can be paused, or gone on with
    recording_id: str = ""  # which recording, for the requests that end or pause it
    why: str = ""  # the service didn't start: the reason, in a sentence (why_not.py)

    @property
    def icon(self) -> str:
        return MENU_BAR_SYMBOLS[self.kind][0]

    @property
    def fallback(self) -> str:
        return MENU_BAR_SYMBOLS[self.kind][1]


def _state(
    kind: str, text_key: str | None = None, *, key: str = "fn", app: str = "", **fields: Any
) -> MenuState:
    title, tooltip = MENU_TEXT[text_key or kind]
    if app and (text_key or kind) in {"recording", "hands_free"}:
        title = f"{title} in {app}"
    return MenuState(
        kind, title.format(app=app), tooltip=tooltip.format(key=key, app=app), **fields
    )


def missing_permissions(status: dict[str, Any], microphone: str = "unknown") -> list[str]:
    """Permissions the user still has to grant; an unasked microphone is not missing yet."""

    missing = [name for name, ok in (status.get("permissions") or {}).items() if not ok]
    if microphone == "denied":
        missing.insert(0, "microphone")
    return missing


def menu_state(
    status: dict[str, Any] | None,
    *,
    pending: str | None = None,
    pending_for: str = "",
    starting: bool = False,
    microphone: str = "unknown",
    now: datetime | None = None,
) -> MenuState:
    """What the menu bar shows for the latest daemon status.

    ``pending`` is a request the app itself has in flight, and ``pending_for`` the recording it
    ends ("" when that isn't known); ``starting`` means the app has a daemon child that has not
    answered yet.
    """

    status = status or {}
    key = key_label(status.get("hold_key"))
    recording_id = str(status.get("recording_id") or "")
    # Its Stop is answered only once its words are there, which may take minutes: a recording
    # begun meanwhile is another one.
    ending = pending in ENDS_RECORDING and pending_for in {"", recording_id}
    # What is recorded now comes before what is still being transcribed from before it: the
    # microphone is on, and Stop must be there.
    recording = bool(status.get("ok")) and status.get("state") == "recording" and not ending
    busy = not recording and (
        pending in ENDS_RECORDING
        or status.get("state") == "transcribing"
        or bool(status.get("busy"))
        or bool(status.get("timeout"))  # running but not answering: serving a long request
    )
    if busy:
        loading = bool(status.get("ok")) and status.get("model_loaded") is False
        kind = "loading" if loading else "transcribing"
        return _state(kind, key=key, busy=True, available=True)
    if not status.get("ok"):
        return _state(
            "starting" if starting else "stopped",
            key=key,
            why="" if starting else str(status.get("why") or ""),
        )
    if recording:
        mode = status.get("mode") or "dictation"
        kind = "hands_free" if status.get("hands_free") else "recording"
        text = mode if mode in {"note", "meeting"} else kind
        paused = bool(status.get("paused"))
        if paused:
            kind, text = "paused", f"paused_{mode}"
        return _state(
            kind,
            text,
            key=key,
            app=str(status.get("app") or status.get("app_name") or ""),
            elapsed=clock_text(float(status.get("recorded") or 0.0))
            if paused
            else elapsed_label(status.get("started_at"), now, away=float(status.get("away") or 0)),
            recording=True,
            paused=paused,
            pausable=mode in {"note", "meeting"} or bool(status.get("can_pause")),
            available=True,
            mode=mode,
            recording_id=recording_id,
        )
    if missing_permissions(status, microphone):
        return _state("permission", key=key, available=True, needs_permission=True)
    if call := status.get("call_unrecorded"):
        # The offer on the pill hides itself; this stays for as long as the call does.
        return _state("call", key=key, app=str(call.get("app") or "A"), available=True)
    return _state("ready", key=key, available=True)


def native_window_base(status: dict[str, Any]) -> tuple[str, bool]:
    """Where the SwiftUI window loads the dashboard from, and whether that is only a guess.

    Before the daemon's first status reply the address is unknown; the window opens on the
    default, and is moved (``moved_window_base``) once the real one is known.
    """

    url = status.get("dashboard_url")
    return (str(url), False) if url else (DEFAULT_DASHBOARD_URL, True)


def moved_window_base(guessed: bool, status: dict[str, Any]) -> str | None:
    """The dashboard a window opened on the default address must move to, if it must."""

    url = status.get("dashboard_url")
    if not guessed or not url or url == DEFAULT_DASHBOARD_URL:
        return None
    return str(url)


def window_url(
    base: str,
    *,
    view: str | None = None,
    vibrancy: bool | str = False,
    token: str | None = None,
    compact: bool = False,
) -> str:
    """The dashboard URL for the Talkies window.

    ``shell=mac`` (also signalled by the "TalkiesMac" user agent) turns on the page's native-shell
    layout, such as the traffic-light insets; ``view`` is a page route such as ``shortcuts``;
    ``vibrancy`` says the window draws the sidebar material behind the page, which then leaves
    its sidebar see-through. ``token``, the dashboard's key, goes in the fragment with the page
    (``#t=…&page=…``), which the page reads and takes out of the address. ``compact`` is the live
    panel's: the page alone, transparent over the panel's glass, without sidebar or toolbar.
    """

    parsed = urlparse(base)
    query = [part for part in parsed.query.split("&") if part]
    if "shell=mac" not in query:
        query.append("shell=mac")
    if vibrancy and not any(part.startswith("vibrancy=") for part in query):
        query.append(f"vibrancy={'1' if vibrancy is True else vibrancy}")
    if compact and "compact=1" not in query:
        query.append("compact=1")
    fragment = view.lstrip("#") if view else parsed.fragment
    if token:
        fragment = f"t={token}" + (f"&page={fragment}" if fragment else "")
    return parsed._replace(query="&".join(query), fragment=fragment).geturl()


# What a link in the window may open outside it, and only when it is clicked: web pages, mail,
# and System Settings' panes (the page's "Open Settings" for a missing permission).
EXTERNAL_SCHEMES = {"http", "https", "mailto", "x-apple.systempreferences"}


def opens_outside(url: str | None) -> bool:
    return bool(url) and urlparse(url).scheme.lower() in EXTERNAL_SCHEMES


def double_click_action(preference: str | None) -> str:
    """What a double-click in the title strip does (System Settings → Desktop & Dock)."""

    value = (preference or "Maximize").strip().lower()
    if value == "minimize":
        return "minimize"
    if value == "none":
        return "none"
    return "zoom"


def about_recording(state: MenuState, command: str) -> dict[str, str]:
    """``command`` for the recording ``state`` shows, by its name: the service does nothing when
    that one has ended, whatever is recorded by then."""

    named = {"recording": state.recording_id} if state.recording_id else {}
    return {"command": command, **named}


def primary_request(state: MenuState) -> dict[str, str]:
    """The request behind the menu's first action: stop what is recording, else dictate."""

    if state.recording:
        return about_recording(state, "stop")
    return {"command": "start", "mode": "dictation"}


def mode_request(state: MenuState, mode: str) -> dict[str, str]:
    if state.recording and state.mode == mode:
        return about_recording(state, "stop")
    return {"command": "start", "mode": mode}


def pause_request(state: MenuState) -> dict[str, str]:
    return about_recording(state, "resume" if state.paused else "pause")


def as_drawn(request: dict[str, str]) -> str:
    """``request`` as a menu item carries it (MenuItem.represented). It is settled when the item
    is drawn, so that a click does what the item said, whatever has happened since."""

    return json.dumps(request)


def drawn_request(represented: object) -> dict[str, str] | None:
    """The request a clicked item carries; None for one that carries none, which does nothing."""

    try:
        request = json.loads(str(represented))
    except ValueError:
        return None
    return request if isinstance(request, dict) and request.get("command") else None


def is_local_url(url: str | None) -> bool:
    """URLs the Talkies window may load itself; anything else opens in the default browser."""

    if not url:
        return True
    parsed = urlparse(url)
    if parsed.scheme in {"about", "data", "blob"}:
        return True
    if parsed.scheme not in {"http", "https"}:
        return False
    return (parsed.hostname or "") in LOCAL_HOSTS


def next_backoff(previous: float, uptime: float) -> float:
    """Seconds to wait before restarting a daemon that exited after ``uptime`` seconds."""

    if uptime >= HEALTHY_UPTIME_SECONDS:
        return 1.0
    return min(max(previous * 2, 1.0), MAX_BACKOFF_SECONDS)


def window_frame_path() -> Path:
    return state_dir() / "window-frame"


def live_panel_frame_path() -> Path:
    return state_dir() / "live-panel-frame"


def live_panel_url(base: str, token: str | None) -> str:
    """The live panel's page: the Meeting page's compact view (web/js, page "live")."""

    return window_url(base, view="live", token=token, compact=True)


def live_panel_rect(
    visible: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Where the live panel first opens, before it has been moved: its default size in the
    top-right corner of the screen's visible frame (x, y, width, height; AppKit's y is up),
    out of the way of a call's video, which is centred."""

    x, y, width, height = visible
    margin = LIVE_PANEL_METRICS["margin"]
    panel_width, panel_height = LIVE_PANEL_METRICS["default_size"]
    panel_width = min(panel_width, max(width - 2 * margin, 0))
    panel_height = min(panel_height, max(height - 2 * margin, 0))
    left = x + width - margin - panel_width
    bottom = y + height - margin - panel_height
    return (left, bottom, panel_width, panel_height)


def meeting_started(status: dict[str, Any]) -> str | None:
    """The meeting being recorded, by when it started; None when none is."""

    if status.get("state") != "recording" or status.get("mode") != "meeting":
        return None
    return str(status.get("started_at") or "meeting")


def opens_live_panel(previous: str | None, status: dict[str, Any]) -> bool:
    """Whether to open the live panel now: a meeting has started since ``previous`` (the last
    status's meeting_started) and Settings says to (behavior.open_live_panel). Once for each
    meeting, so a panel closed during the call stays closed."""

    current = meeting_started(status)
    return bool(status.get("open_live_panel")) and current is not None and current != previous


def load_window_frame(path: Path | None = None) -> str | None:
    try:
        value = (path or window_frame_path()).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def save_window_frame(frame: str, path: Path | None = None) -> None:
    path = path or window_frame_path()
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{frame}\n", encoding="utf-8")


def log_dir() -> Path:
    configured = os.environ.get("TALKIES_LOG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / "Library/Logs/talkies"


def daemon_command(python: str | None = None) -> list[str]:
    return python_command("talkies", "daemon", python=python)


def daemon_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for the daemon child.

    LaunchServices starts apps with a bare PATH, but programs people installed for Talkies to use
    (Claude Code, Codex, ffmpeg if they chose it) are usually in Homebrew's prefix.
    """

    env = dict(os.environ if base is None else base)
    entries = [entry for entry in env.get("PATH", "").split(":") if entry]
    for extra in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        if extra not in entries:
            entries.append(extra)
    env["PATH"] = ":".join(entries)
    env.setdefault("LANG", "en_US.UTF-8")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _rotate(path: Path) -> None:
    with contextlib.suppress(OSError):
        if path.stat().st_size > LOG_ROTATE_BYTES:
            path.replace(path.with_name(path.name + ".1"))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_talkies_daemon(pid: int) -> bool:
    result = subprocess.run(
        ["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return "-m talkies daemon" in result.stdout


class DaemonSupervisor:
    """Start the daemon as a child process, restart it with backoff, and stop it on quit.

    A daemon that is already answering on the socket (for example one started by the legacy
    LaunchAgent) is left alone: starting a second would steal its socket.
    """

    def __init__(
        self,
        command: list[str] | None = None,
        *,
        env: dict[str, str] | None = None,
        log_path: Path | None = None,
        pid_path: Path | None = None,
        popen: Callable[..., Any] = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.command = command or daemon_command()
        self.env = env
        self.log_path = log_path
        self.pid_path = pid_path
        self._popen = popen
        self._clock = clock
        self.process: Any = None
        self.started_at = 0.0
        self.backoff = 0.0
        self.next_start = 0.0
        self.restarts = 0
        self.stopping = False
        self._lock = threading.Lock()

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def tick(self, daemon_reachable: bool) -> bool:
        """Reap an exited child and start a new one when needed. True when one was started."""

        with self._lock:
            if self.stopping:
                return False
            now = self._clock()
            if self.process is not None:
                code = self.process.poll()
                if code is None:
                    return False
                uptime = now - self.started_at
                self.backoff = next_backoff(self.backoff, uptime)
                self.next_start = now + self.backoff
                self.process = None
                self.restarts += 1
                LOG.warning(
                    "Daemon exited with %s after %.0f s; restarting in %.0f s",
                    code,
                    uptime,
                    self.backoff,
                )
            if daemon_reachable or now < self.next_start:
                return False
            self._spawn(now)
            return True

    def _spawn(self, now: float) -> None:
        log = subprocess.DEVNULL
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            _rotate(self.log_path)
            log = self.log_path.open("ab")
        try:
            self.process = self._popen(
                self.command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                env=self.env,
                # Same process group as the app: if the app dies, the launcher signals the group,
                # so no orphaned daemon keeps the socket.
            )
        finally:
            if log is not subprocess.DEVNULL:
                log.close()
        self.started_at = now
        pid = getattr(self.process, "pid", None)
        LOG.info("Started daemon (pid %s)", pid)
        if self.pid_path and pid:
            with contextlib.suppress(OSError):
                self.pid_path.write_text(f"{pid}\n", encoding="utf-8")

    def reap_orphan(self, timeout: float = 5.0) -> bool:
        """Stop a daemon a previous, crashed app instance left behind. True if there was one.

        Such a daemon still answers on the socket, so it would otherwise be adopted and never
        stopped on Quit.
        """

        if not self.pid_path:
            return False
        try:
            pid = int(self.pid_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return False
        self.pid_path.unlink(missing_ok=True)
        if pid <= 1 or pid == os.getpid() or not _is_talkies_daemon(pid):
            return False
        LOG.warning("Stopping daemon %s left by a previous Talkies app", pid)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.1)
        if _pid_alive(pid):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        return True

    def stop_restarting_if_absent(self) -> bool:
        """Retire a stranded owner without racing the poller's next spawn or killing a child."""

        with self._lock:
            if self.process is not None or one_service.held() is not False:
                return False  # also one that has just ended, which the poll will start again
            if self._clock() < self.next_start + RESTART_GRACE_SECONDS:
                return False  # it keeps crashing, and the poll is about to try again
            self.stopping = True
            return True

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            self.stopping = True
            process, self.process = self.process, None
        if self.pid_path:
            self.pid_path.unlink(missing_ok=True)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


class AppCore:
    """Daemon status polling and request dispatch, independent of AppKit."""

    def __init__(
        self,
        supervisor: DaemonSupervisor,
        request: Callable[..., dict[str, Any]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if request is None:
            from .cli import send_request

            request = send_request
        self.supervisor = supervisor
        self._request = request
        self._clock = clock
        self._lock = threading.Lock()
        self._status: dict[str, Any] = {}
        self._last_good: dict[str, Any] = {}
        self._asked = itertools.count(1)
        self._good_at = float("-inf")  # when it last said how things are
        self._answered = 0  # the last question about the status whose answer was taken
        self._ending: dict[str, Any] = {}  # the Stop or Cancel in flight
        self.last_error: str | None = None
        self._error_at = 0.0
        self.microphone = "unknown"  # set by the UI, which can ask AVFoundation
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    @property
    def last_good_status(self) -> dict[str, Any]:
        """The latest successful status (kept while the daemon is busy or restarting)."""

        with self._lock:
            return dict(self._last_good)

    @property
    def pending(self) -> str | None:
        return self._ending.get("command")

    def state(self) -> MenuState:
        ending = self._ending
        return menu_state(
            self.status,
            pending=ending.get("command"),
            pending_for=str(ending.get("recording") or ""),
            starting=self.supervisor.alive,
            microphone=self.microphone,
        )

    def _take(self, asked: int, response: dict[str, Any]) -> None:
        """Keep the answer to question number ``asked``, unless a later one was answered already:
        the menu asks for itself as it opens, beside the poll."""

        with self._lock:
            if asked < self._answered:
                return
            self._answered = asked
            begun = response.get("recording_id")
            another = bool(begun) and begun != self._last_good.get("recording_id")
            if another or self._clock() - self._error_at >= ERROR_SECONDS:
                self.last_error = None  # it is about something long done
            self._status = response
            if response.get("ok"):
                self._last_good = response
                self._good_at = self._clock()

    @property
    def late(self) -> bool:
        """Whether the last answer didn't come in time, but one did a moment ago: that says nothing
        of what goes on, and must not take Stop from a menu that is open."""

        with self._lock:
            just_now = self._clock() - self._good_at < LATE_SECONDS
            return bool(self._status.get("timeout")) and just_now

    def look_now(self, limit: float = MENU_STATUS_SECONDS) -> None:
        """Ask how things are at this moment, for a menu about to open. It waits ``limit`` seconds
        at most: after that the menu shows what was heard last, and the answer is still taken for
        the menu's next look."""

        def ask() -> None:
            asked = next(self._asked)
            with contextlib.suppress(Exception):
                response = self._request(
                    {"command": "status", "menu": True},
                    autostart=False,
                    timeout=STATUS_TIMEOUT_SECONDS,
                )
                # No answer says nothing new: the poll finds out what is wrong.
                if response.get("ok"):
                    self._take(asked, response)

        asking = threading.Thread(target=ask, name="talkies-app-look", daemon=True)
        asking.start()
        asking.join(limit)

    def cut_short(self) -> list[str]:
        """What quitting now would cut short, a sentence for each (window_home.cut_short)."""

        answer = self._request(
            {"command": "cut_short"}, autostart=False, timeout=STATUS_TIMEOUT_SECONDS
        )
        if answer.get("timeout"):
            return ["Talkies is busy and doesn’t answer. What it is working on may be lost."]
        return [str(line) for line in answer.get("cut_short") or []]

    def poll_once(self) -> dict[str, Any]:
        asked = next(self._asked)
        response = self._request(
            {"command": "status", "menu": True}, autostart=False, timeout=STATUS_TIMEOUT_SECONDS
        )
        # Only a daemon that refused the connection is gone; a slow one is busy, not dead.
        reachable = not response.get("unreachable")
        if not reachable:
            response = {**response, "why": why_not.read()}
        try:
            self.supervisor.tick(daemon_reachable=reachable)
        except Exception:
            LOG.exception("Could not start the daemon")
        self._take(asked, response)
        return response

    def start_polling(self, interval: float = POLL_SECONDS) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.poll_once()
                except Exception:
                    LOG.exception("Status poll failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="talkies-app-poll", daemon=True)
        self._thread.start()

    def stop_polling(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=STATUS_TIMEOUT_SECONDS + 1)

    def dispatch(self, request: dict[str, Any]) -> threading.Thread:
        """Send a request off the main thread: stop and cancel can take seconds to transcribe."""

        command = str(request.get("command"))

        def work() -> None:
            if command in ENDS_RECORDING:
                self._ending = request
            try:
                response = self._request(request, autostart=False)
            except Exception as exc:  # pragma: no cover - send_request already catches
                response = {"ok": False, "error": str(exc)}
            finally:
                if self._ending is request:  # not another's, whose words are still awaited
                    self._ending = {}
            # A dictation refused for want of the speech model is no error: the pill says so
            # and the window opens to the download. Nor is a click that came too late.
            fine = response.get("ok") or response.get("model_ready") is False
            fine = fine or response.get("ended")
            self._error_at = self._clock()
            self.last_error = None if fine else str(response.get("error"))
            if self.last_error:
                LOG.warning("%s failed: %s", command, self.last_error)
            with contextlib.suppress(Exception):
                self.poll_once()

        thread = threading.Thread(target=work, name=f"talkies-app-{command}", daemon=True)
        thread.start()
        return thread


# "Ask About This Meeting" in the menu bar: each assistant with these questions.
ASSISTANT_MENU = (("claude", "Claude"), ("chatgpt", "ChatGPT"))
ASK_PRESETS = ("catch_up", "reply", "explain", "decisions", "follow_up")


# --- the menu-bar menu, as data -----------------------------------------------------------------
#
# docs/design-system/v2/index.html, "The menu-bar menu": the system NSMenu, set in Atkinson
# Hyperlegible Next (NSMenu.font), with exactly today's items in today's order, at rest and while
# recording. menu_items() decides the items; render_menu() turns them into NSMenuItems.

MENU_FONT_WEIGHT = 400
MENU_HEADER_WEIGHT = 650  # the spec's --ui-strong for Atkinson Hyperlegible Next


@dataclass(frozen=True, slots=True)
class MenuItem:
    title: str = ""
    action: str | None = None  # selector on the controller
    key: str = ""
    modifiers: str = "cmd"  # "cmd", "ctrl+cmd" or "none"
    enabled: bool = True
    checked: bool | None = None
    represented: str | None = None
    header: bool = False  # the first line: the status, in the strong weight
    trailing: str = ""  # quieter text after the title: a recording's elapsed time
    tooltip: str = ""
    indent: int = 0
    submenu: tuple[MenuItem, ...] = ()
    separator: bool = False


SEPARATOR = MenuItem(separator=True)


def ask_submenu() -> tuple[MenuItem, ...]:
    """Ask About … Meeting: each assistant, then its questions."""

    items: list[MenuItem] = []
    for assistant, name in ASSISTANT_MENU:
        items.append(MenuItem(name, enabled=False))
        for preset in ASK_PRESETS:
            items.append(
                MenuItem(
                    PRESETS[preset][0],
                    "askAssistant:",
                    represented=f"{assistant}:{preset}",
                    indent=1,
                )
            )
    return tuple(items)


def transform_submenu(transforms: object) -> tuple[MenuItem, ...]:
    """Transform Selection: each transform by name, applied to the text selected in the app in
    front (the menu doesn't take focus from it)."""

    if not isinstance(transforms, list):
        return ()
    return tuple(
        MenuItem(str(entry["name"]), "runTransform:", represented=str(entry["name"]))
        for entry in transforms
        if isinstance(entry, dict) and entry.get("name")
    )


def size_label(size: object) -> str:
    """Bytes as Finder shows them: "2.5 GB", "661 MB"."""

    if not isinstance(size, int) or size <= 0:
        return ""
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{round(size / 1e6)} MB"


def add_model_item(add: Callable[..., None], status: dict[str, Any]) -> None:
    """The speech model is missing, or a better default is offered while another stands in:
    the item that downloads it, or how far its download is."""

    download = status.get("model_download") or {}
    if download.get("state") == "downloading":
        percent = download.get("percent")
        add(f"Downloading Speech Model, {percent or 0}%")
    elif download.get("state") == "loading":
        add("Loading Speech Model")
    else:
        size = size_label(download.get("total") or status.get("model_size"))
        verb = "Try the Speech Model Download Again" if download.get("state") == "failed" else None
        noun = "Better Speech Model" if status.get("model_ready") else "Speech Model"
        title = verb or (f"Download {noun} ({size})" if size else f"Download {noun}")
        add(f"{title}…", "downloadModel:")


def header_item(state: MenuState, status: dict[str, Any], **fields: Any) -> MenuItem:
    """The first line: how Talkies is doing, or what it records, named when that is known."""

    title = state.title
    if state.recording and (rows := status.get("menu")):
        title = menu_rows.recording_label(title, rows.get("recording") or "", paused=state.paused)
    return MenuItem(title, header=True, trailing=state.elapsed, **fields)


def recording_controls(state: MenuState, status: dict[str, Any]) -> tuple[MenuItem, ...]:
    """Stop, pause and cancel the recording under way."""

    usable = state.available and not state.busy
    verb = {"dictation": "Stop and Paste", "command": "Stop and Edit"}.get(
        state.mode, "Stop and Save"
    )
    pause = MenuItem(
        "Resume Recording" if state.paused else "Pause Recording",
        "togglePause:",
        represented=as_drawn(pause_request(state)),
        key=str(status.get("pause_key") or ""),
        modifiers="ctrl+cmd",
        enabled=usable,
    )
    return (
        MenuItem(verb, "primary:", represented=as_drawn(primary_request(state)), enabled=usable),
        *((pause,) if state.pausable else ()),
        MenuItem(
            "Cancel Recording",
            "cancelRecording:",
            represented=as_drawn(about_recording(state, "cancel")),
            key="\x1b",
            modifiers="none",
            enabled=usable,
        ),
    )


def said_item(row: dict[str, Any], prefix: str = "", **fields: Any) -> MenuItem:
    """A dictation to paste again, by its first words."""

    return MenuItem(
        prefix + str(row.get("text") or ""),
        "pasteSaid:",
        represented=str(row.get("id")),
        **fields,
    )


def agent_items(rows: dict[str, Any], letter: str) -> Iterator[MenuItem]:
    """A row for each coding agent that waits (agents.py), the longest first: the shortcut's."""

    for number, row in enumerate(rows.get("agents") or []):
        key = {"key": letter, "modifiers": "ctrl+cmd"} if letter and not number else {}
        yield MenuItem(str(row.get("text")), "goToAgent:", represented=str(row.get("id")), **key)


def agents_waiting(state: MenuState, status: dict[str, Any]) -> str:
    """The number beside the menu bar's icon; "" for none, and while Talkies doesn't answer, as
    the last one heard may be wrong by now."""

    count = len((status.get("menu") or {}).get("agents") or []) if state.available else 0
    return str(count) if count else ""


def number_beside_icon(item: Any, number: str) -> None:
    """The number of agents waiting, at the right of the menu bar's icon (AppKit)."""

    from AppKit import (
        NSFont,
        NSImageLeft,
        NSImageOnly,
        NSSquareStatusItemLength,
        NSVariableStatusItemLength,
    )

    button = item.button()
    item.setLength_(NSVariableStatusItemLength if number else NSSquareStatusItemLength)
    size = float(NSFont.menuBarFontOfSize_(0).pointSize()) - 1
    button.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(size, 0.23))  # medium
    button.setTitle_(number)
    button.setImageHugsTitle_(True)
    # After the title, which would lay itself over an image that is alone.
    button.setImagePosition_(NSImageLeft if number else NSImageOnly)
    waiting = "1 agent waits" if number == "1" else f"{number} agents wait"
    button.setAccessibilityLabel_(f"Talkies, {waiting} for you" if number else "Talkies")


def next_item(event: dict[str, Any], state: MenuState) -> MenuItem:
    """The next meeting in the calendar, with Join when it has a link."""

    title = menu_rows.next_label(event)
    if not event.get("join"):
        return MenuItem(title, enabled=False)
    under_way = state.recording and state.mode == "meeting"  # that recording goes on
    join = MenuItem(
        "Join" if under_way else "Join and Record",
        "joinNext:",
        represented=str(event.get("event")),
        enabled=state.available and not state.busy and (under_way or not state.recording),
    )
    return MenuItem(title, submenu=(join,))


def in_menu(text: str, most: int = 80) -> str:
    """A sentence as a row of the menu, which has one line."""

    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def menu_items(
    state: MenuState,
    status: dict[str, Any],
    *,
    microphone: str = "unknown",
    last_error: str | None = None,
    login_enabled: bool | None = None,
    live_panel: bool | None = None,
) -> list[MenuItem]:
    """The status menu's items for the current state, top to bottom.

    ``login_enabled`` is None when Talkies is not running from its app bundle (no Open at Login).
    ``live_panel`` is whether the live panel is open, which checks its item; None where that
    isn't known (the Linux tray: the panel is a window of another process there).
    """

    items: list[MenuItem] = []

    def add(title: str, action: str | None = None, **fields: Any) -> None:
        if action is None:
            fields["enabled"] = False
        else:
            fields.setdefault("enabled", True)
        items.append(MenuItem(title, action, **fields))

    rows = status.get("menu") or {}  # what goes on, and the words said last (menu_rows.py)
    said = rows.get("said") or []
    usable = state.available and not state.busy
    idle = usable and not state.recording
    # As the shortcut does: during a meeting too, but not into the dictation under way.
    pastes = usable and (idle or state.mode != "dictation")
    controls = recording_controls(state, status) if state.recording else ()
    named = bool(controls and rows)
    items.append(
        header_item(
            state,
            status,
            enabled=named,
            submenu=controls if named else (),
            tooltip=f"Last error: {last_error}" if last_error else "",
        )
    )
    if state.available and not state.recording and not state.busy:
        add(hold_hint(status.get("hold_key")))
    if last_error:
        add(f"Last Error: {last_error[:80]}")
    if state.why:
        items.append(MenuItem(in_menu(state.why), enabled=False, tooltip=state.why))
    for one in (status.get("troubles") or [])[:2] if state.available else ():
        # A settings file or a history that couldn't be read: the window says it in full.
        text = str(one.get("text") or "")
        add(f"{one.get('short')}…", "openWindow:", tooltip=text)
    downloading = (status.get("model_download") or {}).get("state") in {"downloading", "loading"}
    if state.available and (
        status.get("model_ready") is False or status.get("model_upgrade") or downloading
    ):
        add_model_item(add, status)
    items.extend(agent_items(rows, str(status.get("agent_key") or "")) if state.available else ())
    if said:
        items.append(said_item(said[0], "Last: ", key="v", modifiers="ctrl+cmd", enabled=pastes))
    if state.available and rows.get("next"):
        items.append(next_item(rows["next"], state))
    items.append(SEPARATOR)
    if controls:
        items.extend(() if named else controls)
    else:
        begin = as_drawn(primary_request(state))
        add("Start Dictation", "primary:", represented=begin, enabled=usable)
    note = state.recording and state.mode == "note"
    meeting = state.recording and state.mode == "meeting"
    add(
        "Stop Voice Note" if note else "Record a Voice Note",
        "toggleNote:",
        represented=as_drawn(mode_request(state, "note")),
        enabled=usable and (note or not state.recording),
    )
    detected = status.get("meeting_detected")
    add(
        "Stop Meeting Recording"
        if meeting
        else f"Record {detected} Meeting"
        if detected
        else "Record a Meeting",
        "toggleMeeting:",
        represented=as_drawn(mode_request(state, "meeting")),
        enabled=usable and (meeting or not state.recording),
    )
    live = state.recording and state.mode in {"meeting", "note"}
    if live or (usable and not state.recording):
        # Mid-meeting (or just after one): bring the conversation to an assistant.
        items.append(SEPARATOR)
        add(
            "Paste Meeting So Far" if live else "Paste Last Meeting",
            "pasteContext:",
            key="m",
            modifiers="ctrl+cmd",
            enabled=state.available,
        )
        items.append(
            MenuItem(
                "Ask About This Meeting" if live else "Ask About Last Meeting",
                enabled=state.available,
                submenu=ask_submenu(),
            )
        )
    items.append(SEPARATOR)
    if not said:  # else it is above, by its first words
        add("Paste Last Transcript", "pasteLast:", key="v", modifiers="ctrl+cmd", enabled=idle)
    add("Copy Last Transcript", "copyLast:", key="c", modifiers="ctrl+cmd", enabled=idle)
    if said[1:]:
        earlier = tuple(said_item(row, trailing=str(row.get("where") or "")) for row in said[1:])
        items.append(MenuItem("Recent", enabled=pastes, submenu=earlier))
    if status.get("panel_key") is not None:
        # The panel over any app (macos_panel). None on Linux, which has none; "" without a key.
        key = str(status["panel_key"])
        keys = {"key": key, "modifiers": "ctrl+cmd"} if key else {}
        add("Find What You Said…", "togglePanel:", enabled=usable, **keys)
    if status.get("editing"):
        # A model is rewriting text (a transform, Command Mode, a dictation's rewrite).
        add("Cancel Editing", "cancelEditing:", enabled=state.available)
    transforms = transform_submenu(status.get("transforms"))
    if transforms:
        items.append(MenuItem("Transform Selection", enabled=idle, submenu=transforms))
    if "transforms" in status:
        add(command_key.NAME, "commandMode:", enabled=idle)
    items.append(SEPARATOR)
    add("Open Talkies…", "openWindow:", key=",")
    # The live transcript and the meeting's chat, floating over the call. Control+Command+L
    # works anywhere (macos.MAC_COMMAND_SHORTCUTS), as the menu's other ⌃⌘ keys do.
    add("Show Live Panel", "toggleLivePanel:", key="l", modifiers="ctrl+cmd", checked=live_panel)
    add("Shortcuts…", "openShortcuts:")
    if "update" in status:
        # Opens Settings at Updates. Before a check found something, it also asks GitHub.
        add(update_label(status["update"]), "checkUpdates:")
    if "permissions" in status:
        items.append(SEPARATOR)
        granted = dict(status.get("permissions") or {})
        granted["microphone"] = microphone == "granted"
        names = ("microphone", "accessibility", "input_monitoring")
        if all(granted.get(name) for name in names):
            add("Permissions: All Allowed", "noop:", checked=True, enabled=False)
        else:
            add("Permissions")
            for name in names:
                label = PERMISSION_LABELS[name]
                if granted.get(name):
                    add(label, "noop:", checked=True, enabled=False)
                else:
                    add(f"{label} — Allow…", "openPermission:", represented=name)
            if not (granted.get("accessibility") and granted.get("input_monitoring")):
                # An update that changes the app leaves its switches on, and they no longer count.
                add("Switched On Already? Turn It Off and On", "noop:", enabled=False)
    items.append(SEPARATOR)
    if login_enabled is not None:
        add("Open at Login", "toggleLogin:", checked=login_enabled)
    # quit:, not terminate: — AppKit gives a terminate: item an icon, which the spec's menu has
    # not, and which pushes Open at Login's check out of the check column.
    add("Quit Talkies", "quit:", key="q")
    return items


def update_label(update: Any) -> str:
    state = update.get("state") if isinstance(update, dict) else ""
    return "Update Available…" if state in {"available", "ready"} else "Check for Updates…"


def menu_font(weight: float = MENU_FONT_WEIGHT) -> Any:
    """Atkinson Hyperlegible Next at the system menu size (AppKit; macOS only)."""

    from AppKit import NSFont

    from . import macos_fonts

    return macos_fonts.ui_font(float(NSFont.menuFontOfSize_(0).pointSize()), weight)


def header_title(item: MenuItem) -> Any:
    """The first line as an attributed string: the strong weight, then the time, quieter."""

    from AppKit import (
        NSColor,
        NSFontAttributeName,
        NSForegroundColorAttributeName,
        NSMutableAttributedString,
    )

    from . import macos_fonts

    size = float(menu_font().pointSize())
    # Named, a recording is a line to open: in the ink of the others that can be chosen.
    ink = NSColor.labelColor() if item.enabled else NSColor.disabledControlTextColor()
    quiet = NSColor.labelColor() if item.enabled else NSColor.tertiaryLabelColor()
    text = NSMutableAttributedString.alloc().initWithString_attributes_(
        item.title,
        {
            NSFontAttributeName: menu_font(MENU_HEADER_WEIGHT),
            NSForegroundColorAttributeName: ink,
        },
    )
    if item.trailing:
        time_text = NSMutableAttributedString.alloc().initWithString_attributes_(
            f"  {item.trailing}",
            {
                NSFontAttributeName: macos_fonts.ui_font(size, MENU_FONT_WEIGHT, tabular=True),
                NSForegroundColorAttributeName: quiet,
            },
        )
        text.appendAttributedString_(time_text)
    return text


def render_menu(menu: Any, items: list[MenuItem], target: Any) -> Any:
    """Fill an NSMenu with items, in the Talkies face; returns the header NSMenuItem, if any."""

    menu.setFont_(menu_font())
    header = None
    for spec in items:
        item = render_item(spec, target)
        menu.addItem_(item)
        if spec.header:
            header = item
    return header


def render_item(spec: MenuItem, target: Any) -> Any:
    """The NSMenuItem for ``spec``, with its submenu."""

    from AppKit import (
        NSControlStateValueOff,
        NSControlStateValueOn,
        NSEventModifierFlagCommand,
        NSEventModifierFlagControl,
        NSMenu,
        NSMenuItem,
    )

    if spec.separator:
        return NSMenuItem.separatorItem()
    masks = {
        "cmd": NSEventModifierFlagCommand,
        "ctrl+cmd": NSEventModifierFlagControl | NSEventModifierFlagCommand,
        "none": 0,
    }
    item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(spec.title, spec.action, spec.key)
    if spec.key:
        item.setKeyEquivalentModifierMask_(masks[spec.modifiers])
    if spec.action:
        item.setTarget_(target)
    item.setEnabled_(spec.enabled and (spec.action is not None or bool(spec.submenu)))
    if spec.checked is not None:
        item.setState_(NSControlStateValueOn if spec.checked else NSControlStateValueOff)
    if spec.represented is not None:
        item.setRepresentedObject_(spec.represented)
    if spec.indent:
        item.setIndentationLevel_(spec.indent)
    if spec.tooltip:
        item.setToolTip_(spec.tooltip)
    if spec.header:
        item.setAttributedTitle_(header_title(spec))
    elif spec.trailing:  # under the title, in the menu's own small type (macOS 14.4)
        if item.respondsToSelector_("setSubtitle:"):
            item.setSubtitle_(spec.trailing)
        else:
            item.setTitle_(f"{spec.title}  {spec.trailing}")
    if spec.submenu:
        submenu = NSMenu.alloc().init()
        submenu.setAutoenablesItems_(False)
        render_menu(submenu, list(spec.submenu), target)
        item.setSubmenu_(submenu)
    return item


def menu_changes(old: list[MenuItem], new: list[MenuItem]) -> list[tuple[int, int, list[MenuItem]]]:
    """What to replace for a menu that shows ``old`` to show ``new``: from where to where, and with
    which items. The last comes first, so that the places before it still count. What stays the
    same is left alone: the pointer may be on it, or its submenu open."""

    def still(items: list[MenuItem]) -> list[MenuItem]:
        # The elapsed time in the first line counts on by itself.
        return [replace(item, trailing="") if item.header else item for item in items]

    matcher = SequenceMatcher(None, still(old), still(new), autojunk=False)
    changed = [
        (start, end, new[first:last])
        for tag, start, end, first, last in matcher.get_opcodes()
        if tag != "equal"
    ]
    return changed[::-1]


def update_menu(menu: Any, old: list[MenuItem], new: list[MenuItem], target: Any) -> None:
    """Have an NSMenu that is open, and shows ``old``, show ``new``."""

    for start, end, items in menu_changes(old, new):
        for index in reversed(range(start, end)):
            menu.removeItemAtIndex_(index)
        for index, spec in enumerate(items, start):
            menu.insertItem_atIndex_(render_item(spec, target), index)


# --- quitting ----------------------------------------------------------------------------------


def take_window_quit(request: object) -> bool:
    """A distributed notification alone must never quit the app. Match the Swift window's
    fresh, single-use request in this user's runtime folder. Removing it acknowledges receipt
    before the normal Quit flow asks about any work in progress."""

    if not isinstance(request, str) or len(request) != 36:  # UUID().uuidString
        return False
    marker = runtime_dir() / "window-quit"
    try:
        if abs(time.time() - marker.stat().st_mtime) > WINDOW_SECONDS:
            return False
        if marker.read_bytes() != request.encode("ascii"):
            return False
        marker.unlink()
    except (OSError, UnicodeError):
        return False
    return True


def quit_by_user(
    *,
    cut_short: Callable[[], list[str]],
    ask: Callable[[list[str]], bool],
    close_window: Callable[[], str],
    stay: Callable[[], bool],
    leave: Callable[[], None],
) -> bool:
    """Quit Talkies as the user picked it, here and in the Linux top bar; whether it does.

    What it would cut short is asked about first, while nothing has been closed yet. Then the
    window, a program of its own, is asked to go; one that holds typing not saved doesn't, and
    then Talkies stays too, unless the user, told so (``stay``), quits all the same: a window that
    hangs must not keep Talkies open for good. An installer's quit, or a logout, never comes this
    way: nobody may be there to answer."""

    cut = cut_short()
    if cut and not ask(cut):
        return False
    if close_window() == "busy" and not stay():
        return False
    leave()
    return True


# --- single instance and cross-process signalling -----------------------------------------------


def app_lock_path() -> Path:
    return runtime_dir() / "app.lock"


def acquire_single_instance(path: Path | None = None) -> Any:
    """Hold an exclusive lock for this app's lifetime; None if another instance holds it."""

    path = path or app_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.seek(0)
    handle.truncate()
    handle.write(f"{os.getpid()}\n")
    handle.flush()
    return handle


def mark_quitting(path: Path | None = None) -> None:
    """Note beside this app's lock that it is on its way out. It holds the lock until its service
    has ended, which takes seconds."""

    with contextlib.suppress(OSError), (path or app_lock_path()).open("a") as handle:
        handle.write(f"{QUITTING}\n")


def wait_for_quitting(path: Path | None = None, *, seconds: float = QUITTING_SECONDS) -> Any:
    """The lock of a Talkies that is quitting, once it has gone. None for one that isn't, or that
    takes too long. Talkies opened again at that moment would otherwise ask the one going away to
    show its window, and nothing would open."""

    path = path or app_lock_path()
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            if QUITTING not in path.read_text(encoding="utf-8").split():
                return None
        except OSError:
            return None
        if (lock := acquire_single_instance(path)) is not None:
            return lock
        time.sleep(0.1)
    return None


def app_running(path: Path | None = None) -> bool:
    path = path or app_lock_path()
    if not path.exists():
        return False
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def post_show_window(view: str | None = None) -> None:
    """Ask the running app to show its window, on the page ``view`` if given (works from any
    process of this user: the service asks for Home's model download)."""

    from Foundation import NSDistributedNotificationCenter

    # The runtime directory as the object: only the app serving these settings answers.
    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(  # noqa: E501
        SHOW_WINDOW_NOTIFICATION, str(runtime_dir()), {"view": view} if view else None, True
    )
    _activate_running_app()


def post_toggle_live_panel() -> None:
    """Ask the running app to show its live panel, or hide it if it shows (Control+Command+L,
    which the daemon's key listener hears). The panel doesn't take focus from the call."""

    from Foundation import NSDistributedNotificationCenter

    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(  # noqa: E501
        TOGGLE_LIVE_PANEL_NOTIFICATION, str(runtime_dir()), None, True
    )


def post_toggle_panel() -> None:
    """The same for the panel of what was said last (macos_panel), whose key the daemon hears."""

    from Foundation import NSDistributedNotificationCenter

    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(  # noqa: E501
        TOGGLE_PANEL_NOTIFICATION, str(runtime_dir()), None, True
    )


def post_look_over(transcript_id: int) -> None:
    """The same for the card on which a long dictation is looked over (macos_look)."""

    from Foundation import NSDistributedNotificationCenter

    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(  # noqa: E501
        LOOK_OVER_NOTIFICATION, str(runtime_dir()), {"id": transcript_id}, True
    )


def _activate_running_app(path: Path | None = None) -> None:
    """Bring the running app forward. The process asking was just launched by the user (from
    Spotlight, Finder or the Dock), so macOS lets it pass activation on; the running app can't
    take it by itself."""

    try:
        pid = int((path or app_lock_path()).read_text().split()[0])
        from AppKit import NSApplicationActivateAllWindows, NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.activateWithOptions_(NSApplicationActivateAllWindows)
    except (OSError, ValueError, IndexError, ImportError):
        LOG.debug("Could not activate the running Talkies", exc_info=True)


# --- microphone permission (AVFoundation without a PyObjC wrapper) ------------------------------

_AV_STATUS = {0: "undetermined", 1: "denied", 2: "denied", 3: "granted"}


def _capture_device_class() -> Any:
    import objc

    objc.loadBundle(
        "AVFoundation",
        {},
        bundle_path="/System/Library/Frameworks/AVFoundation.framework",
        scan_classes=False,
    )
    objc.registerMetaDataForSelector(
        b"AVCaptureDevice",
        b"requestAccessForMediaType:completionHandler:",
        {
            "arguments": {
                3: {
                    "callable": {
                        "retval": {"type": b"v"},
                        "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}},
                    }
                }
            }
        },
    )
    return objc.lookUpClass("AVCaptureDevice")


def microphone_status() -> str:
    """granted, denied, undetermined, or unknown, for this app (never prompts)."""

    try:
        value = _capture_device_class().authorizationStatusForMediaType_("soun")
    except Exception:
        return "unknown"
    return _AV_STATUS.get(int(value), "unknown")


def request_microphone(callback: Callable[[bool], None]) -> None:
    """Show the system microphone prompt ("Talkies would like to access the microphone")."""

    _capture_device_class().requestAccessForMediaType_completionHandler_(
        "soun", lambda granted: callback(bool(granted))
    )


# --- the AppKit app -----------------------------------------------------------------------------


_PLACEHOLDER_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
:root { color-scheme: light dark; }
body { font: 15px -apple-system, system-ui; display: grid; place-items: center; height: 100vh;
  margin: 0; color: #667; }
</style></head><body><p>{message}</p></body></html>"""


def _configure_logging() -> None:
    handlers: list[logging.Handler] = []
    if sys.stderr and sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    else:
        path = log_dir() / "app.log"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _rotate(path)
        handlers.append(logging.FileHandler(path))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def run_app(show_window: bool = False, background: bool = False) -> int:
    # Launch Services supplies no special arguments on a cold Spotlight / Finder launch.
    # Only login and internal background requests should start with just the menu bar icon.
    show_window = show_window or not background
    lock = acquire_single_instance()
    if lock is None:
        lock = wait_for_quitting()
    if lock is None:
        # Already running. Opening Talkies again (Spotlight, Finder, the Dock) means "show me
        # the window", as with any Mac app; only Talkies' own background launches (`talkies
        # restart`, the login item) pass --background and stay out of the way.
        if not background:
            post_show_window()
        return 0
    # The logs (they name meetings' files and errors) and everything else this app and its
    # daemon write are the owner's alone; what an older Talkies left readable is repaired.
    os.umask(0o077)
    from .config import ensure_user_dirs, secure_user_dirs

    secure_user_dirs(extra=(log_dir(),))
    _configure_logging()
    ensure_user_dirs()
    from .macos_bundle import launched_app, refresh_discovery

    if bundle := launched_app():
        threading.Thread(
            target=refresh_discovery, args=(bundle,), name="talkies-discovery", daemon=True
        ).start()
    supervisor = DaemonSupervisor(
        daemon_command(),
        env=daemon_environment(),
        log_path=log_dir() / "daemon.log",
        pid_path=runtime_dir() / "app-daemon.pid",
    )
    supervisor.reap_orphan()
    core = AppCore(supervisor)
    ui = _define_ui()
    return ui(core, show_window=show_window)


def _define_ui() -> Callable[..., int]:  # noqa: C901 - one place for all the AppKit glue
    import objc
    from AppKit import (
        NSAlert,
        NSAppearanceNameAqua,
        NSAppearanceNameDarkAqua,
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSApplicationActivationPolicyRegular,
        NSBackingStoreBuffered,
        NSBezierPath,
        NSColor,
        NSEventModifierFlagCommand,
        NSEventModifierFlagShift,
        NSImage,
        NSMakeRect,
        NSMenu,
        NSMenuItem,
        NSOpenPanel,
        NSSavePanel,
        NSSquareStatusItemLength,
        NSStatusBar,
        NSView,
        NSWindow,
        NSWindowAbove,
        NSWindowStyleMaskClosable,
        NSWindowStyleMaskFullSizeContentView,
        NSWindowStyleMaskMiniaturizable,
        NSWindowStyleMaskResizable,
        NSWindowStyleMaskTitled,
        NSWindowTabbingModeDisallowed,
        NSWindowTitleHidden,
        NSWorkspace,
    )
    from Foundation import (
        NSURL,
        NSBundle,
        NSDistributedNotificationCenter,
        NSObject,
        NSProcessInfo,
        NSRunLoop,
        NSRunLoopCommonModes,
        NSTimer,
        NSURLRequest,
        NSUserDefaults,
    )
    from PyObjCTools import AppHelper
    from WebKit import WKWebView, WKWebViewConfiguration

    try:
        from AppKit import NSImageSymbolConfiguration
    except ImportError:  # pragma: no cover - macOS < 11
        NSImageSymbolConfiguration = None  # noqa: N806

    wk_allow, wk_cancel = 1, 0  # WKNavigationActionPolicyAllow / Cancel
    wk_link_activated = 0  # WKNavigationTypeLinkActivated: the user clicked a link
    suspension_immediately = 4  # NSNotificationSuspensionBehaviorDeliverImmediately
    sizable, min_y_margin = 18, 8  # NSAutoresizingMaskOptions
    bundle_path = os.environ.get("TALKIES_APP_BUNDLE")
    notification_object = str(runtime_dir())

    def nsapp() -> Any:
        return NSApplication.sharedApplication()

    def open_url(url: str) -> None:
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))

    def on_main(work: Callable[[], Any]) -> Any:
        """What ``work`` answers on the main thread, waited for on another."""

        answer: Future[Any] = Future()

        def run() -> None:
            try:
                answer.set_result(work())
            except Exception as exc:
                answer.set_exception(exc)

        AppHelper.callAfter(run)
        return answer.result()

    def show_alert(alert: Any) -> int:
        """Show ``alert`` in front of every app, and wait for its button."""

        # An installer's quit, or a logout, goes ahead with the question still up.
        alert.window().setPreventsApplicationTerminationWhenModal_(False)
        nsapp().activateIgnoringOtherApps_(True)
        return int(alert.runModal())

    def glyph(name: str) -> Any:
        live = name == "talkies.live"
        bar_alpha = {"talkies.work": 0.45, "talkies.off": 0.3}.get(name, 1.0)
        caret_alpha = 0.3 if name == "talkies.off" else 1.0

        def draw(_rect):
            def fill(rects, colour):
                colour.setFill()
                for x, y, w, h, r in rects:
                    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                        NSMakeRect(x, y, w, h), r, r
                    ).fill()

            ink = NSColor.labelColor() if live else NSColor.blackColor()
            bars = (
                srgb("#85CED1")
                if live
                else NSColor.blackColor().colorWithAlphaComponent_(bar_alpha)
            )
            fill(MENU_BAR_GLYPH_BARS, bars)
            fill(MENU_BAR_GLYPH_CARET, ink.colorWithAlphaComponent_(caret_alpha))
            return True

        image = NSImage.imageWithSize_flipped_drawingHandler_((18, 18), True, draw)
        # Template images follow the menu bar's light/dark tint; the live glyph keeps its aqua.
        image.setTemplate_(not live)
        image.setAccessibilityDescription_("Talkies")
        return image

    def symbol(name: str, fallback: str = "waveform") -> Any:
        if name.startswith("talkies"):
            return glyph(name)
        image = None
        for candidate in (name, fallback, "mic"):
            image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                candidate, "Talkies"
            )
            if image is not None:
                break
        if NSImageSymbolConfiguration is not None:
            configured = image.imageWithSymbolConfiguration_(
                NSImageSymbolConfiguration.configurationWithPointSize_weight_(15.0, 0.0)
            )
            image = configured or image
        image.setTemplate_(True)
        return image

    def srgb(hex_value: str) -> Any:
        red, green, blue = (int(hex_value[i : i + 2], 16) / 255 for i in (1, 3, 5))
        return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, 1.0)

    canvas_light = srgb(WINDOW_BACKGROUND["light"])
    canvas_dark = srgb(WINDOW_BACKGROUND["dark"])

    def canvas_provider(appearance: Any) -> Any:
        best = appearance.bestMatchFromAppearancesWithNames_(
            [NSAppearanceNameAqua, NSAppearanceNameDarkAqua]
        )
        return canvas_dark if best == NSAppearanceNameDarkAqua else canvas_light

    # The page's --canvas, so the window shows the right colour before the page has painted.
    canvas = NSColor.colorWithName_dynamicProvider_("TalkiesCanvas", canvas_provider)

    class TalkiesDragStrip(NSView):
        """A transparent strip over the web view's top 28px that moves the window."""

        def mouseDownCanMoveWindow(self):  # noqa: N802
            return True

        def mouseDown_(self, event):  # noqa: N802
            window = self.window()
            if window is None:
                return
            if event.clickCount() >= 2:
                action = double_click_action(
                    NSUserDefaults.standardUserDefaults().stringForKey_("AppleActionOnDoubleClick")
                )
                if action == "zoom":
                    window.performZoom_(None)
                elif action == "minimize":
                    window.performMiniaturize_(None)
                return
            window.performWindowDragWithEvent_(event)

    # No protocols= declaration: declaring WKNavigationDelegate makes PyObjC take the method
    # signatures from the protocol, which lack the decision handler's block signature, and calling
    # that block then fails. The informal metadata from pyobjc-framework-WebKit has it.
    class TalkiesWindowDelegate(NSObject):
        """The window's delegate, kept apart from the app controller on purpose.

        The window's delegate sits in the responder chain. With the controller there, menu key
        equivalents (⌘Q, ⌘W, ⌘M, ⌘,) stopped reaching the main menu while the web view had
        focus, so the window ignored them. A delegate that only forwards the close keeps them.
        """

        def initWithController_(self, controller):  # noqa: N802
            self = objc.super(TalkiesWindowDelegate, self).init()
            if self is None:
                return None
            self.controller = controller
            return self

        def windowWillClose_(self, note):  # noqa: N802
            self.controller.windowWillClose_(note)

    class TalkiesAppController(NSObject):
        # ---- lifecycle ----------------------------------------------------------------------

        def initWithCore_showWindow_(self, core, show):  # noqa: N802
            self = objc.super(TalkiesAppController, self).init()
            if self is None:
                return None
            self.core = core
            self.show_on_launch = show
            self.window = None
            self.webview = None
            self.vibrancy: str | bool = False
            self.loaded_url = None
            self.loaded_token = None
            self.dashboard_loading = False
            self.dashboard_generation = 0
            self.needs_load = True
            self.window_lifetime = macos_window.EngineWindowLifetime()
            self.engine_stopped = False
            self.engine_generation = 0
            self.engine_seen = False
            self.engine_missing = False
            self.engine_recheck_at = 0.0
            self.pending_view = None
            self.native_guessed = False  # the SwiftUI window was opened before the port was known
            self.icon_key = None
            self.agents_shown = ""  # the number beside the icon
            self.header_item = None
            self.drawn = []  # the menu's items while it is open
            self.quitting = False  # Quit was picked, and may still be asking
            self.mic = "unknown"
            self.mic_at = 0.0
            self.live_panel = None  # macos_live_panel, made when first shown
            self.panel_meeting = None  # the meeting the last status had (meeting_started)
            self.panel = None  # macos_panel, made ready once Talkies answers
            self.look = None  # macos_look, made when a long dictation is offered to look over
            return self

        def applicationDidFinishLaunching_(self, _note):  # noqa: N802
            self.statusItem = NSStatusBar.systemStatusBar().statusItemWithLength_(
                NSSquareStatusItemLength
            )
            button = self.statusItem.button()
            button.setToolTip_("Talkies")
            self.menu = NSMenu.alloc().init()
            self.menu.setDelegate_(self)
            self.menu.setAutoenablesItems_(False)
            self.statusItem.setMenu_(self.menu)
            self.buildMainMenu()
            self.refreshMicrophone()
            self.refreshIcon()
            LOG.info("Menu bar item ready (visible=%s)", bool(self.statusItem.isVisible()))
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self,
                "showWindowNotification:",
                SHOW_WINDOW_NOTIFICATION,
                notification_object,
                suspension_immediately,
            )
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self,
                "quitNotification:",
                QUIT_NOTIFICATION,
                None,  # the object is the request ID, checked against this instance's folder
                suspension_immediately,
            )
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self,
                "toggleLivePanelNotification:",
                TOGGLE_LIVE_PANEL_NOTIFICATION,
                notification_object,
                suspension_immediately,
            )
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self,
                "togglePanelNotification:",
                TOGGLE_PANEL_NOTIFICATION,
                notification_object,
                suspension_immediately,
            )
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self,
                "lookOverNotification:",
                LOOK_OVER_NOTIFICATION,
                notification_object,
                suspension_immediately,
            )
            self.core.start_polling()
            # Common modes: the timer keeps running (and the elapsed time keeps counting) while
            # the menu is open. It also gives Python's SIGTERM handler a chance to run.
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                POLL_SECONDS, self, "tick:", None, True
            )
            NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
            if self.show_on_launch:
                self.showWindow()

        def applicationWillTerminate_(self, _note):  # noqa: N802
            mark_quitting()
            with contextlib.suppress(Exception):
                self.saveFrame()
            if self.live_panel is not None:
                with contextlib.suppress(Exception):
                    self.live_panel.save()
            self.core.stop_polling()
            self.core.supervisor.stop()
            LOG.info("Talkies quit")

        def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _visible):  # noqa: N802
            self.showWindow()
            return True

        def tick_(self, _timer):
            # An exception escaping a timer callback would abort the whole app.
            try:
                self.checkWindowEngine()
                if time.monotonic() - self.mic_at >= MICROPHONE_SECONDS:
                    self.refreshMicrophone()  # allowed or refused with the menu closed
                state = self.refreshIcon()
                late = self.core.late
                if self.drawn and not late:
                    # Open: its items go with what Talkies does, not only its first line.
                    items = self.menuItems()
                    update_menu(self.menu, self.drawn, items, self)
                    self.drawn, self.header_item = items, self.menu.itemAtIndex_(0)
                if self.header_item is not None and not late:
                    # The elapsed time keeps counting while the menu is open.
                    self.header_item.setAttributedTitle_(
                        header_title(
                            header_item(
                                state,
                                self.core.last_good_status,
                                enabled=self.header_item.isEnabled(),
                            )
                        )
                    )
                if self.window is not None and self.window.isVisible() and self.needs_load:
                    self.loadDashboard()
                if self.engine_missing or self.engine_stopped:
                    return  # the old status must not reopen a stale live/command/look panel
                status = self.core.last_good_status
                if self.native_guessed and status.get("dashboard_url"):
                    # The SwiftUI window retries the address it was given: point it at the
                    # dashboard actually running (another port), once that is known.
                    moved = moved_window_base(self.native_guessed, status)
                    self.native_guessed = False
                    if moved:
                        macos_window.show(moved)
                self.tickLivePanel(status)
                if self.panel is not None or status.get("panel_key"):
                    self.findPanel().refresh(*self.livePanelSource())
                if self.look is not None and status.get("mode") in {"dictation", "command"}:
                    self.look.make_way()
                if self.look is not None or status.get("look"):
                    self.lookPanel().ready(status.get("look"), *self.livePanelSource())
            except Exception:
                LOG.exception("Menu bar refresh failed")

        @objc.python_method
        def tickLivePanel(self, status):
            # A meeting has started: the panel opens for it when Settings says so.
            if opens_live_panel(self.panel_meeting, status) and not self.livePanelOpen():
                LOG.info("Meeting started: opening the live panel")
                self.showLivePanel()
            self.panel_meeting = meeting_started(status)
            if self.livePanelOpen():
                # Once Talkies answers, and again when the daemon restarted with a new key.
                self.live_panel.refresh(*self.livePanelSource())

        @objc.python_method
        def refreshMicrophone(self):
            self.mic, self.mic_at = microphone_status(), time.monotonic()
            self.core.microphone = self.mic

        @objc.python_method
        def refreshIcon(self):
            state = self.menuState()
            key = (state.icon, state.fallback)
            if key != self.icon_key:
                self.icon_key = key
                self.statusItem.button().setImage_(symbol(state.icon, state.fallback))
            agents = agents_waiting(state, self.core.last_good_status)
            if agents != self.agents_shown:
                self.agents_shown = agents
                number_beside_icon(self.statusItem, agents)
            tooltip = state.tooltip or state.title
            if self.core.last_error:
                tooltip = f"{tooltip}\nLast error: {self.core.last_error}"
            self.statusItem.button().setToolTip_(tooltip)
            return state

        # ---- status menu --------------------------------------------------------------------

        def menuDidClose_(self, _menu):  # noqa: N802
            self.header_item = None
            self.drawn = []

        def menuNeedsUpdate_(self, menu):  # noqa: N802
            self.refreshMicrophone()
            self.core.look_now()  # as it is now, not as the last poll left it
            menu.removeAllItems()
            self.drawn = self.menuItems()
            self.header_item = render_menu(menu, self.drawn, self)

        @objc.python_method
        def menuState(self):
            if not self.engine_missing:
                return self.core.state()
            return _state("stopped", why=str(self.core.status.get("why") or ""))

        @objc.python_method
        def menuItems(self):
            login = None
            if bundle_path:
                from .install import login_agent_enabled

                login = login_agent_enabled()
            return menu_items(
                self.menuState(),
                self.core.last_good_status,
                microphone=self.mic,
                last_error=self.core.last_error,
                login_enabled=login,
                live_panel=self.livePanelOpen(),
            )

        def noop_(self, _sender):
            pass

        def quitNotification_(self, note):  # noqa: N802
            if take_window_quit(note.object()):
                self.quit_(None)

        def quit_(self, _sender):
            # On a thread of its own: the service and the window are waited for.
            if self.quitting:
                return
            self.quitting = True

            def work() -> None:
                try:
                    quit_by_user(
                        cut_short=self.core.cut_short,
                        ask=lambda cut: on_main(lambda: self.askToQuit(cut)),
                        close_window=self.closeWindow,
                        stay=lambda: on_main(self.stayOpen),
                        leave=lambda: AppHelper.callAfter(nsapp().terminate_, None),
                    )
                except Exception:
                    LOG.exception("Quitting failed")
                finally:
                    self.quitting = False

            threading.Thread(target=work, name="talkies-app-quit", daemon=True).start()

        @objc.python_method
        def askToQuit(self, cut):
            alert = NSAlert.alloc().init()
            alert.setMessageText_("Quit Talkies now?")
            alert.setInformativeText_("\n\n".join(cut))
            # Esc presses Cancel, and no key presses Quit Anyway: that takes a click.
            alert.addButtonWithTitle_("Cancel")
            alert.addButtonWithTitle_("Quit Anyway")
            return show_alert(alert) == 1001  # NSAlertSecondButtonReturn

        @objc.python_method
        def closeWindow(self):
            """Not on the main thread, which the page answers on. A page that doesn't answer may
            hold typing too."""

            if self.webview is not None:  # the window Talkies shows itself, without Swift's
                unsaved: Future[bool] = Future()
                ask = "typeof hasUnsavedWork === 'function' && hasUnsavedWork()"
                AppHelper.callAfter(
                    self.webview.evaluateJavaScript_completionHandler_,
                    ask,
                    lambda result, _error: unsaved.set_result(result is not None and bool(result)),
                )
                try:
                    if unsaved.result(WINDOW_SECONDS):
                        return "busy"
                except TimeoutError:
                    return "busy"
            return macos_window.quit_running(timeout=WINDOW_SECONDS)

        @objc.python_method
        def stayOpen(self):
            """Say that the window didn't close, and show it. Whether to quit all the same."""

            alert = NSAlert.alloc().init()
            alert.setMessageText_("Talkies’ window didn’t close")
            alert.setInformativeText_(
                "It may have changes that aren’t saved. Save or discard them, then quit again. "
                "Quit Anyway loses them."
            )
            alert.addButtonWithTitle_("OK")
            alert.addButtonWithTitle_("Quit Anyway")
            self.showWindow()
            if show_alert(alert) == 1001:  # NSAlertSecondButtonReturn
                macos_window.end_running()
                return True
            self.showWindow()  # in front again, now that the message has gone
            return False

        @objc.python_method
        def sendDrawn(self, sender):
            if request := drawn_request(sender.representedObject()):
                self.core.dispatch(request)

        def primary_(self, sender):
            self.sendDrawn(sender)

        def cancelRecording_(self, sender):  # noqa: N802
            self.sendDrawn(sender)

        def cancelEditing_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "cancel_edit"})

        def togglePause_(self, sender):  # noqa: N802
            self.sendDrawn(sender)

        def toggleNote_(self, sender):  # noqa: N802
            self.sendDrawn(sender)

        def toggleMeeting_(self, sender):  # noqa: N802
            self.sendDrawn(sender)

        def pasteLast_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "paste_last"})

        def pasteSaid_(self, sender):  # noqa: N802
            self.core.dispatch(menu_rows.paste_request(sender.representedObject()))

        def goToAgent_(self, sender):  # noqa: N802
            self.core.dispatch(menu_rows.agent_request(sender.representedObject()))

        def joinNext_(self, sender):  # noqa: N802
            self.core.dispatch(menu_rows.join_request(sender.representedObject()))

        def copyLast_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "copy_last"})

        def pasteContext_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "paste_context"})

        def commandMode_(self, _sender):  # noqa: N802
            self.core.dispatch(dict(command_key.START))

        def runTransform_(self, sender):  # noqa: N802
            name = str(sender.representedObject())
            # In the background: the socket stays free, so the menu can offer Cancel Editing.
            self.core.dispatch({"command": "transform", "name": name, "background": True})

        def askAssistant_(self, sender):  # noqa: N802
            assistant, preset = str(sender.representedObject()).split(":", 1)
            self.core.dispatch({"command": "ask", "assistant": assistant, "preset": preset})

        def openWindow_(self, _sender):  # noqa: N802
            self.showWindow()

        def openShortcuts_(self, _sender):  # noqa: N802
            self.showWindow("shortcuts")

        def toggleLivePanel_(self, _sender):  # noqa: N802
            self.toggleLivePanel()

        def toggleLivePanelNotification_(self, _note):  # noqa: N802
            self.toggleLivePanel()

        def togglePanel_(self, _sender):  # noqa: N802
            # By way of the daemon, which reads where the keyboard is before the panel has it.
            self.core.dispatch({"command": "panel"})

        def togglePanelNotification_(self, _note):  # noqa: N802
            self.findPanel().toggle(*self.livePanelSource())

        def lookOverNotification_(self, note):  # noqa: N802
            info = note.userInfo() if note is not None else None
            if info and info.get("id") is not None:
                self.lookPanel().show(int(info["id"]), *self.livePanelSource())

        @objc.python_method
        def lookPanel(self):
            if self.look is None:
                from .macos_look import look_class

                self.look = look_class().alloc().init()
                self.look.owner = self
            return self.look

        @objc.python_method
        def findPanel(self):
            if self.panel is None:
                from .macos_panel import panel_class

                self.panel = panel_class().alloc().init()
                self.panel.owner = self
            return self.panel

        def openSettings_(self, _sender):  # noqa: N802
            self.showWindow("settings")

        def showWindowNotification_(self, note):  # noqa: N802
            info = note.userInfo() if note is not None else None
            view = info.get("view") if info else None
            self.showWindow(str(view) if view else None)

        def checkUpdates_(self, _sender):  # noqa: N802
            self.core.dispatch(dict(CHECK_FOR_UPDATES))
            self.showWindow("settings")

        def downloadModel_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "download_model"})
            self.showWindow("home")

        def openPermission_(self, sender):  # noqa: N802
            name = str(sender.representedObject())
            if name == "microphone" and self.mic == "undetermined":
                with contextlib.suppress(Exception):
                    request_microphone(lambda _granted: None)
                    return
            open_url(SETTINGS_PANES[name])

        def toggleLogin_(self, _sender):  # noqa: N802
            from .install import login_agent_enabled, remove_login_agent, write_login_agent

            if login_agent_enabled():
                remove_login_agent()
            else:
                write_login_agent(Path(bundle_path))

        # ---- the live panel (macos_live_panel) --------------------------------------------

        @objc.python_method
        def livePanelOpen(self):
            return self.live_panel is not None and self.live_panel.visible()

        @objc.python_method
        def livePanelSource(self):
            """The dashboard's address and key, and whether the daemon answers now."""

            from .config import read_dashboard_token

            url = self.core.last_good_status.get("dashboard_url")
            return url, bool(self.core.status.get("ok")), read_dashboard_token()

        @objc.python_method
        def showLivePanel(self):
            if self.live_panel is None:
                from .macos_live_panel import panel_class

                self.live_panel = panel_class().alloc().init()
            self.live_panel.show(*self.livePanelSource())

        @objc.python_method
        def toggleLivePanel(self):
            if self.livePanelOpen():
                self.live_panel.hide()
            else:
                self.showLivePanel()

        # ---- main menu (needed for ⌘C/V/A/Z and ⌘W in the window) -----------------------------

        @objc.python_method
        def buildMainMenu(self):
            main = NSMenu.alloc().init()

            def submenu(title, items):
                holder = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
                sub = NSMenu.alloc().initWithTitle_(title)
                for entry in items:
                    if entry is None:
                        sub.addItem_(NSMenuItem.separatorItem())
                        continue
                    label, action, key, *rest = entry
                    item = sub.addItemWithTitle_action_keyEquivalent_(label, action, key)
                    if rest and rest[0]:
                        item.setKeyEquivalentModifierMask_(rest[0])
                    if action in {
                        "reload:",
                        "openWindow:",
                        "openSettings:",
                        "openShortcuts:",
                        "checkUpdates:",
                        "quit:",
                    }:
                        item.setTarget_(self)
                holder.setSubmenu_(sub)
                main.addItem_(holder)
                return sub

            shift_cmd = NSEventModifierFlagCommand | NSEventModifierFlagShift
            submenu(
                "Talkies",
                [
                    ("About Talkies", "orderFrontStandardAboutPanel:", ""),
                    ("Check for Updates…", "checkUpdates:", ""),
                    None,
                    ("Settings…", "openSettings:", ","),
                    ("Shortcuts…", "openShortcuts:", ""),
                    None,
                    ("Hide Talkies", "hide:", "h"),
                    ("Show All", "unhideAllApplications:", ""),
                    None,
                    ("Quit Talkies", "quit:", "q"),
                ],
            )
            # No ⌘F item: the page handles ⌘F itself (it focuses the history search).
            submenu(
                "Edit",
                [
                    ("Undo", "undo:", "z"),
                    ("Redo", "redo:", "z", shift_cmd),
                    None,
                    ("Cut", "cut:", "x"),
                    ("Copy", "copy:", "c"),
                    ("Paste", "paste:", "v"),
                    ("Select All", "selectAll:", "a"),
                ],
            )
            submenu("View", [("Reload", "reload:", "r")])
            window_menu = submenu(
                "Window",
                [("Minimize", "performMiniaturize:", "m"), ("Close", "performClose:", "w")],
            )
            nsapp().setMainMenu_(main)
            nsapp().setWindowsMenu_(window_menu)

        # ---- the Talkies window -------------------------------------------------------------

        @objc.python_method
        def showWindow(self, view=None, item=None):
            # The SwiftUI window (Liquid Glass on macOS 26) when it is built; else this one.
            # ``item``: a recording to open in it, by its number in History.
            base, guessed = native_window_base(self.core.last_good_status)
            if macos_window.show(base, view, item):
                self.native_guessed = self.native_guessed or guessed
                return
            if self.window is None:
                self.createWindow()
            nsapp().setActivationPolicy_(NSApplicationActivationPolicyRegular)
            nsapp().activateIgnoringOtherApps_(True)
            self.window.makeKeyAndOrderFront_(None)
            # macOS 14+ may refuse the activation when another app is in front (a reopen from
            # Spotlight arrives as a notification); the window still comes up on top.
            self.window.orderFrontRegardless()
            if self.engine_stopped:
                return  # bring the stopped page forward without losing its unsaved text
            if view and not self.needs_load and self.loaded_url not in (None, "placeholder"):
                # Same-document navigation: the page routes on the hash.
                go = f"window.location.hash = {('#' + view)!r};"
                if item is not None:
                    go = f"openItem({int(item)});"
                self.webview.evaluateJavaScript_completionHandler_(go, None)
                return
            if view:
                self.pending_view = view
            if self.needs_load:
                self.loadDashboard()

        @objc.python_method
        def createWindow(self):
            style = (
                NSWindowStyleMaskTitled
                | NSWindowStyleMaskClosable
                | NSWindowStyleMaskMiniaturizable
                | NSWindowStyleMaskResizable
                | NSWindowStyleMaskFullSizeContentView
            )
            window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, *WINDOW_METRICS["default_size"]),
                style,
                NSBackingStoreBuffered,
                False,
            )
            window.setTitle_("Talkies")
            window.setTitleVisibility_(NSWindowTitleHidden)
            window.setTitlebarAppearsTransparent_(True)
            window.setTabbingMode_(NSWindowTabbingModeDisallowed)
            window.setContentMinSize_(WINDOW_METRICS["min_size"])
            window.setBackgroundColor_(canvas)
            window.setReleasedWhenClosed_(False)
            self.window_delegate = TalkiesWindowDelegate.alloc().initWithController_(self)
            window.setDelegate_(self.window_delegate)
            # Our own state file, not setFrameAutosaveName_: an unbundled Python process would
            # keep it in a defaults domain called "python", shared with every other script.
            saved = load_window_frame()
            if saved:
                window.setFrameFromString_(saved)
            else:
                window.center()

            container = NSView.alloc().initWithFrame_(window.contentView().bounds())
            container.setAutoresizingMask_(sizable)
            window.setContentView_(container)
            bounds = container.bounds()
            # The sidebar's glass (the spec's "glass sidebar"): Liquid Glass on macOS 26, under
            # the sidebar column only, which the page leaves transparent (?vibrancy=1). The
            # system sidebar material (macOS 15 and before) looks solid over a dark window, so
            # it is only the fallback. The window itself is see-through for the glass to show
            # what is behind it; the page paints its own content pane.
            self.vibrancy: str | bool = False
            self.glass_kind = "solid"
            # Wider than the sidebar by a corner: the glass rounds all four corners, and its
            # right-hand ones would show as notches where the sidebar meets the page. The
            # page's content pane is solid and covers the extra.
            side = NSMakeRect(
                0, 0, WINDOW_METRICS["sidebar_width"] + GLASS_OVERLAP, bounds.size.height
            )
            pinned = 16 | 4  # full height, fixed width at the left edge
            try:
                glass_class = objc.lookUpClass("NSGlassEffectView")
            except objc.nosuchclass_error:
                glass_class = None
            try:
                if glass_class is not None:
                    glass = glass_class.alloc().initWithFrame_(side)
                    glass.setStyle_(0)  # NSGlassEffectViewStyleRegular
                    self.glass_kind = "Liquid Glass sidebar"
                else:
                    from AppKit import NSVisualEffectView

                    glass = NSVisualEffectView.alloc().initWithFrame_(side)
                    glass.setMaterial_(7)  # NSVisualEffectMaterialSidebar
                    glass.setBlendingMode_(0)  # behind the window
                    glass.setState_(0)  # follows whether the window is active
                    self.glass_kind = "sidebar material"
                glass.setAutoresizingMask_(pinned)
                container.addSubview_(glass)
                window.setOpaque_(False)
                window.setBackgroundColor_(NSColor.clearColor())
                self.vibrancy = "1"
            except Exception:
                LOG.exception("No sidebar glass: the sidebar stays solid")
                self.glass_kind = "solid"
            width, height = bounds.size.width, bounds.size.height
            config = WKWebViewConfiguration.alloc().init()
            # The page switches on its native-shell layout when it sees this in the user agent.
            config.setApplicationNameForUserAgent_(USER_AGENT_APP_NAME)
            webview = WKWebView.alloc().initWithFrame_configuration_(bounds, config)
            webview.setAutoresizingMask_(sizable)
            # Transparent until the first page has painted: no white flash on a dark Mac.
            webview.setValue_forKey_(False, "drawsBackground")
            if webview.respondsToSelector_(b"setUnderPageBackgroundColor:"):
                # Clear over the glass: an opaque backing would cover the sidebar material.
                webview.setUnderPageBackgroundColor_(
                    NSColor.clearColor() if self.vibrancy else canvas
                )
            webview.setNavigationDelegate_(self)
            webview.setUIDelegate_(self)
            config.userContentController().addScriptMessageHandler_name_(self, "talkiesSave")
            container.addSubview_(webview)

            strip = WINDOW_METRICS["drag_strip_height"]
            drag = TalkiesDragStrip.alloc().initWithFrame_(
                NSMakeRect(0, height - strip, width, strip)
            )
            drag.setAutoresizingMask_(2 | min_y_margin)  # full width, pinned to the top
            container.addSubview_positioned_relativeTo_(drag, NSWindowAbove, webview)
            self.window = window
            self.webview = webview
            LOG.info(
                "Window created: %s, min %s, full-size content, transparent title bar, %s",
                tuple(int(v) for v in window.frame().size),
                tuple(int(v) for v in window.contentMinSize()),
                self.glass_kind,
            )

        @objc.python_method
        def checkWindowEngine(self):
            """All owned windows follow the engine lease, even if HTTP is busy or stale."""

            held = one_service.held()
            if held is not None:
                self.engine_missing = not held
                self.engine_seen = self.engine_seen or held
            now = time.monotonic()
            event = self.window_lifetime.observe(held, now)
            if event is None and held is True and not self.engine_stopped and self.loaded_token:
                from .config import read_dashboard_token

                token = read_dashboard_token()
                if token is not None and token != self.loaded_token:
                    event = self.window_lifetime.observe(False, now)  # a missed fast restart
            if (
                event is None
                and held is True
                and self.engine_stopped
                and now >= self.engine_recheck_at
            ):
                event = "recovered"  # a closed/discarded draft can now reconnect safely
            if event in {"stopped", "recovered"}:
                self.engine_generation += 1
            generation = self.engine_generation
            if event == "stopped":
                self.dashboard_generation += 1
                self.engine_stopped = True
                if self.live_panel is not None:
                    self.live_panel.hide()  # no recording can continue without the engine
                for webview in self.ownedDraftPages():
                    webview.evaluateJavaScript_completionHandler_(
                        "window.talkiesBackendStopped?.()", None
                    )
            elif event in {"close", "recovered"}:
                self.engine_recheck_at = now + 2
                pages = self.ownedDraftPages()
                remaining = len(pages)
                busy = False

                def checked(draft, error):
                    nonlocal remaining, busy
                    if generation != self.engine_generation:
                        return  # the old callback cannot shorten a replacement's grace
                    busy = busy or error is not None or bool(draft)
                    remaining -= 1
                    if remaining > 0 or busy:
                        return  # leave stopped pages copyable if they hold unsaved text
                    if event == "close" and one_service.held() is False:
                        if self.window is not None:
                            self.window.close()
                        # A previously-live owner with no child and no restart to come must not
                        # keep pretending the engine is there.
                        if self.engine_seen and self.core.supervisor.stop_restarting_if_absent():
                            LOG.warning("Engine stayed stopped; closing its stranded menu app")
                            nsapp().terminate_(None)
                    elif event == "recovered" and one_service.held() is True:
                        self.engine_stopped = False
                        for webview in pages:
                            webview.evaluateJavaScript_completionHandler_(
                                "window.talkiesBackendRestored?.()", None
                            )
                        if self.webview is not None:
                            self.needs_load = True
                            self.loaded_url = None
                            self.loadDashboard()  # use the replacement engine's token

                if not pages:
                    checked(False, None)
                for webview in pages:
                    webview.evaluateJavaScript_completionHandler_(
                        "typeof hasUnsavedWork === 'function' && hasUnsavedWork()", checked
                    )

        @objc.python_method
        def ownedDraftPages(self):
            pages = [self.webview] if self.webview is not None else []
            for panel in (self.panel, self.look):
                if panel is not None and panel.web is not None:
                    pages.append(panel.web)
            return pages

        @objc.python_method
        def loadDashboard(self):
            if self.engine_stopped:
                return  # never replace the DOM holding an unsaved draft with a placeholder
            url = self.core.last_good_status.get("dashboard_url")
            if not url or not self.core.status.get("ok"):
                if self.loaded_url != "placeholder":
                    message = "Talkies is starting…"
                    if not self.core.supervisor.alive and not self.core.status.get("ok"):
                        message = "Waiting for the Talkies service…"
                    self.webview.loadHTMLString_baseURL_(
                        _PLACEHOLDER_HTML.replace("{message}", message), None
                    )
                    self.loaded_url = "placeholder"
                self.needs_load = True
                return
            from .config import read_dashboard_token

            if self.dashboard_loading:
                return
            token = read_dashboard_token()
            self.dashboard_generation += 1
            generation = self.dashboard_generation
            self.dashboard_loading = True

            def verified(ok):
                self.dashboard_loading = False
                if (
                    not ok
                    or generation != self.dashboard_generation
                    or self.engine_stopped
                    or read_dashboard_token() != token
                    or one_service.held() is False
                    or self.core.last_good_status.get("dashboard_url") != url
                ):
                    return  # retry from a fresh authenticated status; keep existing drafts
                target = window_url(
                    url, view=self.pending_view, vibrancy=self.vibrancy, token=token
                )
                self.pending_view = None
                self.needs_load = False
                self.loaded_token = token
                self.loaded_url = target
                self.webview.loadRequest_(
                    NSURLRequest.requestWithURL_(NSURL.URLWithString_(target))
                )

            def verify():
                from .gnome_window import is_dashboard

                AppHelper.callAfter(verified, is_dashboard(url, token))

            threading.Thread(target=verify, name="talkies-window-auth", daemon=True).start()

        def reload_(self, _sender):
            if self.webview is not None:
                self.needs_load = True
                self.loaded_url = None
                self.loadDashboard()

        def windowWillClose_(self, _note):  # noqa: N802
            self.saveFrame()
            nsapp().setActivationPolicy_(NSApplicationActivationPolicyAccessory)

        @objc.python_method
        def saveFrame(self):
            if self.window is not None:
                save_window_frame(self.window.stringWithSavedFrame())

        # WKNavigationDelegate / WKUIDelegate

        def webView_decidePolicyForNavigationAction_decisionHandler_(  # noqa: N802
            self, _webview, action, handler
        ):
            url = action.request().URL()
            target = url.absoluteString() if url is not None else None
            # Local pages, including same-document #history, #dictionary, #shortcuts, #settings.
            if is_local_url(target):
                handler(wk_allow)
                return
            try:
                if action.navigationType() == wk_link_activated and opens_outside(target):
                    open_url(target)
            finally:
                handler(wk_cancel)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(  # noqa: N802
            self, _webview, _config, action, _features
        ):
            url = action.request().URL()
            target = url.absoluteString() if url is not None else None
            if action.navigationType() == wk_link_activated and opens_outside(target):
                open_url(target)
            return None

        def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(  # noqa: N802
            self, _webview, parameters, _frame, handler
        ):
            """The page's file field (Transcribe a file): WebKit leaves the dialog to the app."""

            panel = NSOpenPanel.openPanel()
            panel.setAllowsMultipleSelection_(parameters.allowsMultipleSelection())
            panel.setCanChooseDirectories_(False)
            panel.beginSheetModalForWindow_completionHandler_(
                self.window, lambda answer: handler(panel.URLs() if answer == 1 else None)
            )

        def userContentController_didReceiveScriptMessage_(  # noqa: N802
            self, _controller, message
        ):
            """A transcript or a picture (the year's) to save as a file, where the user says."""

            body = message.body()
            name, data = str(body.get("name") or ""), file_bytes(body)
            if not name:
                return
            panel = NSSavePanel.savePanel()
            panel.setNameFieldStringValue_(name)
            panel.setCanCreateDirectories_(True)

            def answered(answer: int) -> None:
                if answer != 1:  # NSModalResponseOK
                    return
                try:
                    Path(str(panel.URL().path())).write_bytes(data)
                except OSError as exc:
                    LOG.warning("Couldn't save a file: %s", exc)
                    alert = NSAlert.alloc().init()
                    alert.setMessageText_("Couldn’t save the file")
                    alert.setInformativeText_(exc.strerror or "")
                    alert.beginSheetModalForWindow_completionHandler_(self.window, None)

            panel.beginSheetModalForWindow_completionHandler_(self.window, answered)

        def webView_didFinishNavigation_(self, webview, _navigation):  # noqa: N802
            url = webview.URL()
            if url is not None and url.scheme() in {"http", "https"} and not self.vibrancy:
                # Opaque once the page has painted, unless the window draws the sidebar's
                # material behind the page: an opaque web view would cover the glass.
                webview.setValue_forKey_(True, "drawsBackground")
            LOG.info(
                "Window loaded %s (%s)",
                # Without the fragment: it can carry the dashboard key.
                str(url.absoluteString()).split("#", 1)[0] if url is not None else "page",
                webview.title(),
            )
            if url is not None and url.scheme() in {"http", "https"}:
                # Whether the page took on its native-shell layout ("mac").
                webview.evaluateJavaScript_completionHandler_(
                    "(document.documentElement.dataset.shell || 'browser') + "
                    "(navigator.userAgent.includes('TalkiesMac') ? ', user agent TalkiesMac' : '')",
                    lambda result, _error: LOG.info("Page shell layout: %s", result),
                )

        def webView_didFailProvisionalNavigation_withError_(  # noqa: N802
            self, _webview, _navigation, _error
        ):
            # Usually the daemon restarting; retry from the next tick.
            self.loaded_url = None
            self.needs_load = True

        def webViewWebContentProcessDidTerminate_(self, webview):  # noqa: N802
            self.needs_load = True
            self.loaded_url = None

    def run(core: AppCore, *, show_window: bool) -> int:
        # An unbundled Python process would otherwise call itself "Python" in the app menu,
        # Dock and app switcher while the window is open.
        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Talkies"
        NSProcessInfo.processInfo().setProcessName_("Talkies")
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        if bundle_path:
            icon = NSImage.alloc().initWithContentsOfFile_(
                str(Path(bundle_path) / "Contents/Resources/Talkies.icns")
            )
            if icon is not None:
                app.setApplicationIconImage_(icon)
        controller = TalkiesAppController.alloc().initWithCore_showWindow_(core, show_window)
        app.setDelegate_(controller)

        def terminate(_signum, _frame):
            nsapp().terminate_(None)

        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, terminate)
        AppHelper.runEventLoop(installInterrupt=False)
        # runEventLoop returns after terminate: unless applicationWillTerminate_ ran.
        core.supervisor.stop()
        return 0

    return run
