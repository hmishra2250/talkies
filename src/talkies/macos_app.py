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
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import runtime_dir

LOG = logging.getLogger("talkies.app")

SHOW_WINDOW_NOTIFICATION = "dev.talkies.app.showWindow"
POLL_SECONDS = 0.5
STATUS_TIMEOUT_SECONDS = 1.5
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
        return "Hold fn to dictate · fn+Space for hands-free"
    return f"Hold {key} to dictate · double-tap for hands-free"


@dataclass(frozen=True, slots=True)
class MenuState:
    icon: str  # SF Symbol name for the menu bar
    title: str  # first, disabled line of the menu
    recording: bool = False
    busy: bool = False
    available: bool = False  # the daemon answers requests
    mode: str | None = None


_RECORDING_TITLES = {
    "dictation": "Recording…",
    "note": "Recording a voice note…",
    "meeting": "Recording a meeting…",
}


def menu_state(
    status: dict[str, Any] | None, *, pending: str | None = None, starting: bool = False
) -> MenuState:
    """What the menu bar shows for the latest daemon status.

    ``pending`` is a request the app itself has in flight; ``starting`` means the app has a daemon
    child that has not answered yet.
    """

    status = status or {}
    if pending in {"stop", "cancel"} or status.get("state") == "transcribing" or status.get("busy"):
        return MenuState("waveform", "Transcribing…", busy=True, available=True)
    if status.get("timeout"):
        # Running but not answering: it is serving a long request (usually a transcription).
        return MenuState("waveform", "Working…", busy=True, available=True)
    if not status.get("ok"):
        title = "Starting Talkies…" if starting else "Talkies is not running"
        return MenuState("mic.slash", title)
    if status.get("state") == "recording":
        mode = status.get("mode") or "dictation"
        return MenuState(
            "mic.fill",
            _RECORDING_TITLES.get(mode, "Recording…"),
            recording=True,
            available=True,
            mode=mode,
        )
    return MenuState("mic", "Idle", available=True)


def primary_request(state: MenuState) -> dict[str, str]:
    """The request behind the menu's first action: stop what is recording, else dictate."""

    if state.recording:
        return {"command": "stop"}
    return {"command": "start", "mode": "dictation"}


def mode_request(state: MenuState, mode: str) -> dict[str, str]:
    if state.recording and state.mode == mode:
        return {"command": "stop"}
    return {"command": "start", "mode": mode}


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


def log_dir() -> Path:
    configured = os.environ.get("TALKIES_LOG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / "Library/Logs/talkies"


def daemon_command(python: str | None = None) -> list[str]:
    return [python or sys.executable, "-m", "talkies", "daemon"]


def daemon_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for the daemon child.

    LaunchServices starts apps with a bare PATH, but recording needs ffmpeg, which is usually in
    Homebrew's prefix.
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
    LaunchAgent, or a recycled one) is left alone: starting a second would steal its socket.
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
    ) -> None:
        if request is None:
            from .cli import send_request

            request = send_request
        self.supervisor = supervisor
        self._request = request
        self._lock = threading.Lock()
        self._status: dict[str, Any] = {}
        self._last_good: dict[str, Any] = {}
        self.pending: str | None = None
        self.last_error: str | None = None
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

    def state(self) -> MenuState:
        return menu_state(self.status, pending=self.pending, starting=self.supervisor.alive)

    def poll_once(self) -> dict[str, Any]:
        response = self._request(
            {"command": "status"}, autostart=False, timeout=STATUS_TIMEOUT_SECONDS
        )
        # Only a daemon that refused the connection is gone; a slow one is busy, not dead.
        reachable = not response.get("unreachable")
        try:
            self.supervisor.tick(daemon_reachable=reachable)
        except Exception:
            LOG.exception("Could not start the daemon")
        with self._lock:
            self._status = response
            if response.get("ok"):
                self._last_good = response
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
            self.pending = command
            try:
                response = self._request(request, autostart=False)
            except Exception as exc:  # pragma: no cover - send_request already catches
                response = {"ok": False, "error": str(exc)}
            finally:
                self.pending = None
            self.last_error = None if response.get("ok") else str(response.get("error"))
            if self.last_error:
                LOG.warning("%s failed: %s", command, self.last_error)
            with contextlib.suppress(Exception):
                self.poll_once()

        thread = threading.Thread(target=work, name=f"talkies-app-{command}", daemon=True)
        thread.start()
        return thread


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


def post_show_window() -> None:
    """Ask the running app to show its window (works from any process of this user)."""

    from Foundation import NSDistributedNotificationCenter

    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(  # noqa: E501
        SHOW_WINDOW_NOTIFICATION, None, None, True
    )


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
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate(path)
        handlers.append(logging.FileHandler(path))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def run_app(show_window: bool = False) -> int:
    lock = acquire_single_instance()
    if lock is None:
        # Already running (e.g. `talkies app` twice): bring its window up instead.
        if show_window:
            post_show_window()
        return 0
    _configure_logging()
    from .config import ensure_user_dirs

    ensure_user_dirs()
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
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSApplicationActivationPolicyRegular,
        NSBackingStoreBuffered,
        NSColor,
        NSControlStateValueOff,
        NSControlStateValueOn,
        NSEventModifierFlagCommand,
        NSEventModifierFlagShift,
        NSImage,
        NSMakeRect,
        NSMenu,
        NSMenuItem,
        NSStatusBar,
        NSVariableStatusItemLength,
        NSWindow,
        NSWindowStyleMaskClosable,
        NSWindowStyleMaskMiniaturizable,
        NSWindowStyleMaskResizable,
        NSWindowStyleMaskTitled,
        NSWorkspace,
    )
    from Foundation import (
        NSURL,
        NSBundle,
        NSDistributedNotificationCenter,
        NSObject,
        NSProcessInfo,
        NSTimer,
        NSURLRequest,
    )
    from PyObjCTools import AppHelper
    from WebKit import WKWebView, WKWebViewConfiguration

    try:
        from AppKit import NSImageSymbolConfiguration
    except ImportError:  # pragma: no cover - macOS < 12
        NSImageSymbolConfiguration = None  # noqa: N806

    wk_allow, wk_cancel = 1, 0  # WKNavigationActionPolicyAllow / Cancel
    suspension_immediately = 4  # NSNotificationSuspensionBehaviorDeliverImmediately
    bundle_path = os.environ.get("TALKIES_APP_BUNDLE")

    def symbol(name: str, *, red: bool = False) -> Any:
        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Talkies")
        if image is None:
            image = NSImage.imageWithSystemSymbolName_accessibilityDescription_("mic", "Talkies")
        if red and NSImageSymbolConfiguration is not None:
            config = NSImageSymbolConfiguration.configurationWithPaletteColors_(
                [NSColor.systemRedColor()]
            )
            tinted = image.imageWithSymbolConfiguration_(config)
            if tinted is not None:
                tinted.setTemplate_(False)
                return tinted
        image.setTemplate_(True)
        return image

    def nsapp() -> Any:
        return NSApplication.sharedApplication()

    def open_url(url: str) -> None:
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))

    # No protocols= declaration: declaring WKNavigationDelegate makes PyObjC take the method
    # signatures from the protocol, which lack the decision handler's block signature, and calling
    # that block then fails. The informal metadata from pyobjc-framework-WebKit has it.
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
            self.loaded_url = None
            self.needs_load = True
            self.icon_name = None
            self.mic = "unknown"
            return self

        def applicationDidFinishLaunching_(self, _note):  # noqa: N802
            self.statusItem = NSStatusBar.systemStatusBar().statusItemWithLength_(
                NSVariableStatusItemLength
            )
            self.statusItem.button().setToolTip_("Talkies")
            self.menu = NSMenu.alloc().init()
            self.menu.setDelegate_(self)
            self.menu.setAutoenablesItems_(False)
            self.statusItem.setMenu_(self.menu)
            self.buildMainMenu()
            self.mic = microphone_status()
            self.refreshIcon()
            button_window = self.statusItem.button().window()
            if button_window is not None:
                LOG.info(
                    "Menu bar item ready (visible=%s, frame=%s)",
                    bool(self.statusItem.isVisible()),
                    tuple(button_window.frame()),
                )
            NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(  # noqa: E501
                self, "showWindowNotification:", SHOW_WINDOW_NOTIFICATION, None,
                suspension_immediately,
            )
            self.core.start_polling()
            # The timer also gives Python's SIGTERM handler a chance to run.
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                POLL_SECONDS, self, "tick:", None, True
            )
            if self.show_on_launch:
                self.showWindow()

        def applicationWillTerminate_(self, _note):  # noqa: N802
            self.core.stop_polling()
            self.core.supervisor.stop()
            LOG.info("Talkies quit")

        def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _visible):  # noqa: N802
            self.showWindow()
            return True

        def tick_(self, _timer):
            # An exception escaping a timer callback would abort the whole app.
            try:
                self.refreshIcon()
                if self.window is not None and self.window.isVisible() and self.needs_load:
                    self.loadDashboard()
            except Exception:
                LOG.exception("Menu bar refresh failed")

        @objc.python_method
        def refreshIcon(self):
            state = self.core.state()
            key = (state.icon, state.recording)
            if key != self.icon_name:
                self.icon_name = key
                self.statusItem.button().setImage_(symbol(state.icon, red=state.recording))
            self.statusItem.button().setToolTip_(f"Talkies — {state.title}")

        # ---- status menu --------------------------------------------------------------------

        def menuNeedsUpdate_(self, menu):  # noqa: N802
            self.mic = microphone_status()
            menu.removeAllItems()
            state = self.core.state()
            status = self.core.last_good_status

            def add(title, action=None, *, key="", enabled=True, checked=None, obj=None):
                item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
                if action:
                    item.setTarget_(self)
                item.setEnabled_(enabled and action is not None)
                if checked is not None:
                    item.setState_(NSControlStateValueOn if checked else NSControlStateValueOff)
                if obj is not None:
                    item.setRepresentedObject_(obj)
                menu.addItem_(item)
                return item

            add(state.title)
            if state.available and not state.recording and not state.busy:
                add(hold_hint(status.get("hold_key")))
            if self.core.last_error:
                add(f"Last error: {self.core.last_error[:80]}")
            menu.addItem_(NSMenuItem.separatorItem())
            usable = state.available and not state.busy
            if state.recording:
                verb = "Stop and Paste" if state.mode == "dictation" else "Stop and Save"
                add(verb, "primary:", enabled=usable)
                add("Cancel Recording", "cancelRecording:", enabled=usable)
            else:
                add("Start Dictation", "primary:", enabled=usable)
            note = state.recording and state.mode == "note"
            meeting = state.recording and state.mode == "meeting"
            add(
                "Stop Voice Note" if note else "Record Voice Note",
                "toggleNote:",
                enabled=usable and (note or not state.recording),
            )
            add(
                "Stop Meeting Recording" if meeting else "Record Meeting",
                "toggleMeeting:",
                enabled=usable and (meeting or not state.recording),
            )
            menu.addItem_(NSMenuItem.separatorItem())
            add("Open Talkies…", "openWindow:", key=",")
            menu.addItem_(NSMenuItem.separatorItem())
            add("Permissions")
            granted = dict(status.get("permissions") or {})
            granted["microphone"] = self.mic == "granted"
            for name in ("microphone", "accessibility", "input_monitoring"):
                label = PERMISSION_LABELS[name]
                known = name == "microphone" or "permissions" in status
                if not known:
                    add(f"{label} — checking…")
                elif granted.get(name):
                    add(label, "noop:", checked=True, enabled=False)
                else:
                    add(f"{label} — Allow…", "openPermission:", checked=False, obj=name)
            menu.addItem_(NSMenuItem.separatorItem())
            if bundle_path:
                from .install import login_agent_enabled

                add("Open at Login", "toggleLogin:", checked=login_agent_enabled())
            add("Quit Talkies", "terminate:", key="q").setTarget_(nsapp())

        def noop_(self, _sender):
            pass

        def primary_(self, _sender):
            self.core.dispatch(primary_request(self.core.state()))

        def cancelRecording_(self, _sender):  # noqa: N802
            self.core.dispatch({"command": "cancel"})

        def toggleNote_(self, _sender):  # noqa: N802
            self.core.dispatch(mode_request(self.core.state(), "note"))

        def toggleMeeting_(self, _sender):  # noqa: N802
            self.core.dispatch(mode_request(self.core.state(), "meeting"))

        def openWindow_(self, _sender):  # noqa: N802
            self.showWindow()

        def showWindowNotification_(self, _note):  # noqa: N802
            self.showWindow()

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

        # ---- main menu (needed for Cmd-C/V/A and Cmd-W in the window) ------------------------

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
                    if action in {"reload:", "openWindow:"}:
                        item.setTarget_(self)
                holder.setSubmenu_(sub)
                main.addItem_(holder)
                return sub

            shift_cmd = NSEventModifierFlagCommand | NSEventModifierFlagShift
            submenu(
                "Talkies",
                [
                    ("About Talkies", "orderFrontStandardAboutPanel:", ""),
                    None,
                    ("Hide Talkies", "hide:", "h"),
                    ("Show All", "unhideAllApplications:", ""),
                    None,
                    ("Quit Talkies", "terminate:", "q"),
                ],
            )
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
        def showWindow(self):
            if self.window is None:
                self.createWindow()
            nsapp().setActivationPolicy_(NSApplicationActivationPolicyRegular)
            nsapp().activateIgnoringOtherApps_(True)
            self.window.makeKeyAndOrderFront_(None)
            if self.needs_load:
                self.loadDashboard()

        @objc.python_method
        def createWindow(self):
            style = (
                NSWindowStyleMaskTitled
                | NSWindowStyleMaskClosable
                | NSWindowStyleMaskMiniaturizable
                | NSWindowStyleMaskResizable
            )
            window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, 1120, 780), style, NSBackingStoreBuffered, False
            )
            window.setTitle_("Talkies")
            window.setReleasedWhenClosed_(False)
            window.setMinSize_((720, 480))
            window.setDelegate_(self)
            window.center()
            config = WKWebViewConfiguration.alloc().init()
            webview = WKWebView.alloc().initWithFrame_configuration_(
                window.contentView().bounds(), config
            )
            webview.setAutoresizingMask_(18)  # width + height sizable
            webview.setNavigationDelegate_(self)
            webview.setUIDelegate_(self)
            window.setContentView_(webview)
            self.window = window
            self.webview = webview

        @objc.python_method
        def loadDashboard(self):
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
            self.needs_load = False
            self.loaded_url = url
            self.webview.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))

        def reload_(self, _sender):
            if self.webview is not None:
                self.needs_load = True
                self.loaded_url = None
                self.loadDashboard()

        def windowWillClose_(self, _note):  # noqa: N802
            nsapp().setActivationPolicy_(NSApplicationActivationPolicyAccessory)

        # WKNavigationDelegate / WKUIDelegate

        def webView_decidePolicyForNavigationAction_decisionHandler_(  # noqa: N802
            self, _webview, action, handler
        ):
            url = action.request().URL()
            target = url.absoluteString() if url is not None else None
            if is_local_url(target):
                handler(wk_allow)
                return
            try:
                open_url(target)
            finally:
                handler(wk_cancel)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(  # noqa: N802
            self, _webview, _config, action, _features
        ):
            url = action.request().URL()
            if url is not None:
                open_url(url.absoluteString())
            return None

        def webView_didFinishNavigation_(self, webview, _navigation):  # noqa: N802
            url = webview.URL()
            LOG.info(
                "Window loaded %s (%s)",
                url.absoluteString() if url is not None else "page",
                webview.title(),
            )

        def webView_didFailProvisionalNavigation_withError_(  # noqa: N802
            self, _webview, _navigation, _error
        ):
            # Usually the daemon restarting (or recycling); retry from the next tick.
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
