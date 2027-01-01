"""The Talkies window on GNOME: GTK 4 and libadwaita around the shared web pages.

The GNOME twin of the macOS window (native/window.swift), in Adwaita's structure: an
AdwApplicationWindow holding an AdwNavigationSplitView, whose sidebar is a native list of the
sections with their counts and Talkies' status, and whose content is a header bar over a WebKit
view of the local dashboard (``?shell=native&skin=gnome``). The page keeps all the logic: it
posts ``{page, counts, status}`` to ``window.webkit.messageHandlers.talkies`` and this window
drives it with ``go(page)``. Narrow, the split view collapses to one page at a time.

Talkies' own environment has no PyGObject, so this file runs under the system Python
(python3-gi with Gtk 4, Adw 1 and WebKit 6.0): it imports only the standard library and gi,
never the rest of the package. ``show()`` is the launcher the package calls; it also runs under
Talkies' Python and needs no gi. One window per user: a second launch hands its arguments to
the window already open (GApplication's single instance) and exits.

    python3 -I gnome_window.py [--base URL] [--page KEY] [--color-scheme light|dark] [URL]
    python3 -I gnome_window.py --base URL --live-panel [toggle|show]    # the live panel
    python3 -I gnome_window.py --check    # exit 0 when this Python can show the window
    python3 -I gnome_window.py --check-sandbox    # exit 0 when WebKit's sandbox can start

With ``--live-panel`` it is instead the live panel, the twin of the Mac's (macos_live_panel.py):
a small window of its own (another GApplication, so it never takes over the Talkies window)
with the Meeting page's compact view (web/js, page "live" with ?compact=1): the live transcript
and the meeting's chat. It stays above other windows and on every workspace where the desktop
lets an app ask: on X11, and in GNOME's Wayland session as an Xwayland window (as the pill,
gtk_pill.py), through the window manager's _NET_WM_STATE. A Wayland-only session (no Xwayland)
gives it an ordinary window, which GNOME's window menu can still keep on top (Always on Top).
``toggle`` closes it when it is open; ``show`` only opens it (a meeting starting).

A packaged install (the .deb) runs it through /opt/talkies/bin/talkies-window instead, a
launcher the package's AppArmor profile attaches to, so WebKit's sandbox can start on Ubuntu
24.04 (see sandbox_works()).
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__":
    # Run as a script, Python puts this folder first on sys.path, and it holds Talkies' own
    # platform.py, audio.py and others: never let them shadow the standard library.
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]

import base64
import colorsys
import contextlib
import ctypes
import ctypes.util
import fcntl
import hashlib
import hmac
import http.client
import json
import random
import re
import secrets
import shutil
import signal
import stat
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

APP_ID = "dev.talkies.Window"
LIVE_PANEL_APP_ID = "dev.talkies.LivePanel"
LIVE_PANEL_SIZE = (360, 520)  # as the Mac's (macos_app.LIVE_PANEL_METRICS)
LIVE_PANEL_MODES = ("toggle", "show")
DEFAULT_BASE = "http://127.0.0.1:8765/"
FONT_FAMILY = "Atkinson Hyperlegible Next"
FONTS_DIR = Path(__file__).resolve().parent / "web" / "fonts"
# A hicolor tree for the one icon Adwaita lacks, so GTK recolours it as a symbolic icon.
ICONS_DIR = Path(__file__).resolve().parent / "assets" / "icons"
SYSTEM_PYTHON = "/usr/bin/python3"
# The packaged launcher's name: it runs this file under the system Python by itself.
LAUNCHER_NAME = "talkies-window"
PACKAGE_FILE = "talkies-package.json"  # as package.py, which this file can't import

# (page key, sidebar label, Adwaita symbolic icon). Insights has no Adwaita icon, so the
# window carries its own (ICONS_DIR), drawn on the same 16 px grid.
SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("home", "Home", "user-home-symbolic"),
    ("history", "History", "document-open-recent-symbolic"),
    ("notes", "Voice notes", "x-office-document-symbolic"),
    ("meetings", "Meetings", "system-users-symbolic"),
    ("insights", "Insights", "talkies-insights-symbolic"),
    ("dictionary", "Dictionary", "accessories-dictionary-symbolic"),
    ("modes", "Modes", "preferences-other-symbolic"),
    ("shortcuts", "Shortcuts", "input-keyboard-symbolic"),
)
SECOND_GROUP = "insights"  # what shapes what you said begins here, after a space
SETTINGS = ("settings", "Preferences", "preferences-system-symbolic")
ALL_SECTIONS = (*SECTIONS, SETTINGS)
SECTION_KEYS = tuple(key for key, _, _ in ALL_SECTIONS)

# Below this width the split view shows one page at a time, the sidebar behind a button.
COLLAPSE_BELOW = "max-width: 640sp"


# ---------------------------------------------------------------------------------------------
# Addresses


def local_dashboard(url: str | None) -> str | None:
    """``url`` if it is Talkies' own dashboard on this computer, else None.

    The window shows nothing else: an address naming any other host must not load a page
    under Talkies' sidebar.
    """

    if not url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost"}:
        return None
    if port is None or parts.username is not None or parts.password is not None:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def token_path(env: dict[str, str] | None = None) -> Path:
    """The dashboard's key for this launch of Talkies, which the daemon writes for its owner
    alone (config.dashboard_token_path, which this file can't import)."""

    env = os.environ if env is None else env
    root = Path(env.get("XDG_STATE_HOME") or Path.home() / ".local/state").expanduser()
    return root / "talkies" / "dashboard-token"


def read_token(env: dict[str, str] | None = None) -> str | None:
    try:
        token = token_path(env).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    return token if 32 <= len(token) <= 128 and set(token) <= allowed else None


def dashboard_base(fallback: str = DEFAULT_BASE, env: dict[str, str] | None = None) -> str:
    """Read this launch's port on every retry; a replacement service may bind elsewhere.

    The owner-only record contains only a port, never a URL. Its listener must still prove
    possession of the current token before either window gives it a page or a key.
    """

    try:
        with token_path(env).with_name("dashboard-port").open(encoding="ascii") as record:
            text = record.read(32).strip()
        if re.fullmatch(r"[0-9]{1,5}", text) and 1 <= int(text) <= 65535:
            return f"http://127.0.0.1:{int(text)}/"
    except (OSError, UnicodeError):
        pass
    return local_dashboard(fallback) or DEFAULT_BASE


@dataclass
class BackendWatch:
    """Observe the service's lifetime lock, never an HTTP timeout or a reusable PID.

    The service keeps this lock even while busy or shutting down. A brief unlocked interval
    permits a supervised restart; an unreadable lock supplies no evidence of process death.
    This file also runs outside Talkies' Python, so it cannot import one_service.held().
    """

    path: Path = field(default_factory=lambda: token_path().with_name("service.lock"))
    grace: float = 8.0  # systemd waits 2 s (install.service_text), then Python has to start
    seen: bool = False
    missing_since: float | None = None

    def poll(self, now: float | None = None) -> str:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    return "unknown"
                self.seen = True
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    self.missing_since = None
                    return "running"
            finally:
                os.close(fd)  # also releases the shared probe, without changing the file
        except FileNotFoundError:
            if not self.seen:
                return "unknown"  # an older service may never have created the lock
        except OSError:
            return "unknown"
        now = time.monotonic() if now is None else now
        if self.missing_since is None:
            self.missing_since = now
        return "stopped" if now - self.missing_since >= self.grace else "waiting"


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect is an answer from somewhere else: not the dashboard


def is_dashboard(base: str, token: str | None = None, timeout: float = 3.0) -> bool:
    """Whether ``base`` answers as this user's Talkies: its health check proves it holds the
    dashboard key (``token``, read from its file when None) by the HMAC of a fresh nonce.

    A local address passing local_dashboard() may still be another program's: a port Talkies
    used before can be taken by another program, or another user's, once it stops. The window
    asks before it shows the address, and shows Talkies as not responding in place of a page
    that isn't Talkies'.
    """

    token = token or read_token()
    if not token:
        return False  # no key: the daemon hasn't started, or this isn't its owner
    nonce = secrets.token_urlsafe(24)
    # Straight to this computer: no proxy from the environment, and no redirects.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)
    try:
        url = urljoin(base, "api/health") + "?" + urlencode({"nonce": nonce})
        with opener.open(url, timeout=timeout) as response:
            if response.status != 200:
                return False
            body = json.loads(response.read(65536))
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return False  # not HTTP at all, or not answering: not the dashboard
    if not isinstance(body, dict) or body.get("ok") is not True:
        return False
    proof = body.get("proof")
    # The proof covers the port the dashboard is bound to (dashboard.health_proof): a listener
    # on another port relaying this check to the real dashboard can't pass for it.
    try:
        port = urlsplit(base).port
    except ValueError:
        return False
    if port is None:
        return False
    message = f"{nonce}:{port}".encode()
    expected = hmac.new(token.encode(), message, hashlib.sha256).hexdigest()
    return isinstance(proof, str) and hmac.compare_digest(proof.encode(), expected.encode())


def page_url(base: str, page: str, token: str | None = None) -> str:
    """The address the window loads: the page without its own sidebar, in the GNOME skin,
    with the dashboard key in the fragment (``#t=…&page=…``), which the page keeps and takes
    out of the address."""

    parts = urlsplit(base)
    query = urlencode({"shell": "native", "skin": "gnome"})
    fragment = urlencode({"t": token, "page": page}) if token else page
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", query, fragment))


def live_panel_url(base: str, token: str | None = None) -> str:
    """The live panel's page: the Meeting page's compact view in the GNOME skin, the key in
    the fragment as for the window."""

    parts = urlsplit(base)
    query = urlencode({"compact": "1", "skin": "gnome"})
    fragment = urlencode({"t": token, "page": "live"}) if token else "live"
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", query, fragment))


def live_panel_size_path(env: dict[str, str] | None = None) -> Path:
    return token_path(env).with_name("live-panel-size")


def load_live_panel_size(path: Path | None = None) -> tuple[int, int]:
    """The size the panel was left at (GTK 4 can't place a window, so only its size is kept)."""

    try:
        width, height = (int(v) for v in (path or live_panel_size_path()).read_text().split())
    except (OSError, ValueError):
        return LIVE_PANEL_SIZE
    return (width, height) if 240 <= width <= 4000 and 240 <= height <= 4000 else LIVE_PANEL_SIZE


def save_live_panel_size(width: int, height: int, path: Path | None = None) -> None:
    path = path or live_panel_size_path()
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{width} {height}\n", encoding="ascii")


TEXT_SIZES = (1.0, 1.1, 1.25, 1.5, 1.75, 2.0)


def text_size_path(env: dict[str, str] | None = None) -> Path:
    return token_path(env).with_name("text-size")


def load_text_size(path: Path | None = None) -> float:
    """How big the window's text was left (Ctrl and +, − or 0), 1 as it comes."""

    try:
        size = float((path or text_size_path()).read_text())
    except (OSError, ValueError):
        return 1.0
    return size if size in TEXT_SIZES else 1.0


def save_text_size(size: float, path: Path | None = None) -> None:
    path = path or text_size_path()
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{size}\n", encoding="ascii")


def next_text_size(size: float, step: int) -> float:
    """The size a step bigger (1) or smaller (-1), or for 0 the one the window comes with."""

    if not step:
        return 1.0
    at = TEXT_SIZES.index(size) + step
    return TEXT_SIZES[min(max(at, 0), len(TEXT_SIZES) - 1)]


def live_panel_backend(env: dict[str, str] | None = None) -> str | None:
    """The GDK backend the live panel asks for: X11 wherever there is an X server (GNOME's
    Wayland session has Xwayland), where a window may ask to stay on top, which a Wayland
    window may not. None to leave GTK's choice: no X server, or GDK_BACKEND set by the user."""

    env = os.environ if env is None else env
    if env.get("GDK_BACKEND") or not env.get("DISPLAY"):
        return None
    return "x11"


# EWMH (_NET_WM_STATE): what a client sends the root window to change its own state.
_CLIENT_MESSAGE = 33
_NET_WM_STATE_ADD = 1
_SOURCE_APPLICATION = 1
_SUBSTRUCTURE_MASK = (1 << 19) | (1 << 20)  # SubstructureNotify | SubstructureRedirect


class _ClientMessage(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [("xclient", _ClientMessage), ("pad", ctypes.c_long * 24)]


def above_message(xid: int, wm_state: int, above: int, sticky: int) -> _XEvent:
    """The message asking the window manager to keep window ``xid`` above the others and on
    every workspace (the atoms _NET_WM_STATE, _NET_WM_STATE_ABOVE and _NET_WM_STATE_STICKY)."""

    event = _XEvent()
    message = event.xclient
    message.type = _CLIENT_MESSAGE
    message.send_event = 1
    message.window = xid
    message.message_type = wm_state
    message.format = 32
    for index, value in enumerate((_NET_WM_STATE_ADD, above, sticky, _SOURCE_APPLICATION, 0)):
        message.data[index] = value
    return event


def keep_above(xid: int) -> bool:
    """Keep the X11 window ``xid`` above the others and on every workspace, as GTK 3's
    set_keep_above did (the pill's), which GTK 4 dropped. False when there is no X server."""

    name = ctypes.util.find_library("X11")
    if not name:
        return False
    x11 = ctypes.CDLL(name)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XSendEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_long,
        ctypes.POINTER(_XEvent),
    ]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(None)
    if not display:
        return False
    try:
        atoms = [
            x11.XInternAtom(display, name.encode(), 0)
            for name in ("_NET_WM_STATE", "_NET_WM_STATE_ABOVE", "_NET_WM_STATE_STICKY")
        ]
        event = above_message(xid, *atoms)
        root = x11.XDefaultRootWindow(display)
        sent = x11.XSendEvent(display, root, 0, _SUBSTRUCTURE_MASK, ctypes.byref(event))
        x11.XFlush(display)
        return bool(sent)
    finally:
        x11.XCloseDisplay(display)


def same_origin(url: str, base: str) -> bool:
    try:
        a, b = urlsplit(url), urlsplit(base)
        return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)
    except ValueError:
        return False


def opens_outside(url: str) -> bool:
    """Whether a link the page can't show may go to the default browser or mail app: web
    pages and mail only, never another app's scheme or a file."""

    try:
        return urlsplit(url).scheme.lower() in {"http", "https", "mailto"}
    except ValueError:
        return False


def section(key: str | None) -> str | None:
    return key if key in SECTION_KEYS else None


def title_of(key: str) -> str:
    return next((title for k, title, _ in ALL_SECTIONS if k == key), "Talkies")


# ---------------------------------------------------------------------------------------------
# Command line


@dataclass
class Options:
    base: str | None = None
    page: str | None = None
    color_scheme: str | None = None
    check: bool = False
    check_sandbox: bool = False
    live_panel: str | None = None  # "toggle" or "show": the live panel, not the window


def parse_args(argv: Sequence[str]) -> Options:
    """Read the window's arguments. Never exits: a second launch's arguments are read inside
    the window already open, which must not quit over a typo."""

    options = Options()
    args = list(argv)
    while args:
        arg = args.pop(0)
        name, has_value, value = arg.partition("=")
        if name in {"--base", "--page", "--color-scheme"}:
            if not has_value:
                if not args:
                    break
                value = args.pop(0)
            if name == "--base":
                options.base = value
            elif name == "--page":
                options.page = value
            else:
                options.color_scheme = value if value in {"light", "dark"} else None
        elif name == "--live-panel":
            options.live_panel = "toggle"
            if has_value:
                options.live_panel = value if value in LIVE_PANEL_MODES else "toggle"
            elif args and args[0] in LIVE_PANEL_MODES:
                options.live_panel = args.pop(0)
        elif arg == "--check":
            options.check = True
        elif arg == "--check-sandbox":
            options.check_sandbox = True
        elif not arg.startswith("-"):
            # A dashboard address, with the page as ?page= or as its fragment.
            parts = urlsplit(arg)
            options.base = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
            wanted = parse_qs(parts.query).get("page", [parts.fragment])[0]
            options.page = wanted or options.page
    return options


def packaged_launcher(prefix: str | None = None) -> str | None:
    """The launcher a packaged install runs the window through, when there is one.

    scripts/package-linux.sh names it in ``talkies-package.json`` in the prefix of the Python
    Talkies runs on. Only it gets the AppArmor profile that lets WebKit sandbox the page.
    """

    try:
        data = json.loads((Path(prefix or sys.prefix) / PACKAGE_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    launcher = data.get("window") if isinstance(data, dict) else None
    if isinstance(launcher, str) and os.access(launcher, os.X_OK):
        return launcher
    return None


def runs(python: str) -> list[str]:
    """How ``python`` runs this file: the packaged launcher as it is, a Python isolated."""

    if Path(python).name == LAUNCHER_NAME:
        return [python]
    return [python, "-I", str(Path(__file__).resolve())]


def command(
    python: str, base: str, page: str | None = None, live_panel: str | None = None
) -> list[str]:
    """How the package starts (or, when it is open, routes) the window, or the live panel."""

    args = [*runs(python), "--base", base]
    if live_panel:
        return [*args, "--live-panel", live_panel]
    return args + ["--page", page] if page else args


def wanted(env: dict[str, str] | None = None) -> bool:
    """Whether to try this window: Linux with a desktop, unless TALKIES_WEB_WINDOW=1 asks
    for the browser."""

    env = os.environ if env is None else env
    if not sys.platform.startswith("linux") or env.get("TALKIES_WEB_WINDOW") == "1":
        return False
    return bool(env.get("WAYLAND_DISPLAY") or env.get("DISPLAY"))


def _run(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(args, **kwargs)


def _spawn(args: list[str], log: Path | None) -> bool:
    try:
        with contextlib.ExitStack() as stack:
            out = stack.enter_context(log.open("ab")) if log else subprocess.DEVNULL
            subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                start_new_session=True,
            )
    except OSError:
        return False
    return True


_checked: dict[str, bool] = {}


def can_show(python: str) -> bool:
    """Whether ``python`` has GTK 4, libadwaita and WebKit 6.0 and a display to open."""

    if python not in _checked:
        try:
            done = _run(
                [*runs(python), "--check"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
            )
            _checked[python] = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _checked[python] = False
    return _checked[python]


def find_python(env: dict[str, str] | None = None) -> str | None:
    """The first Python that can show the window: TALKIES_GNOME_PYTHON, the system Python
    (where Debian and Fedora put python3-gi), then this one.

    In a packaged install, its launcher (packaged_launcher()) in place of the Pythons: started
    any other way, the window would go without WebKit's sandbox on Ubuntu 24.04.
    """

    env = os.environ if env is None else env
    launcher = packaged_launcher()
    if launcher:
        candidates = [env.get("TALKIES_GNOME_PYTHON"), launcher]
    else:
        candidates = [env.get("TALKIES_GNOME_PYTHON"), SYSTEM_PYTHON, shutil.which("python3")]
        candidates.append(sys.executable)
    seen: set[str] = set()
    for python in candidates:
        if not python or python in seen or not os.path.exists(python):
            continue
        seen.add(python)
        if can_show(python):
            return python
    return None


def show(
    base: str,
    page: str | None = None,
    *,
    log: Path | None = None,
    live_panel: str | None = None,
) -> bool:
    """Open the window on ``page`` (or bring it forward), or with ``live_panel`` ("toggle" or
    "show") the live panel; False when it can't be shown here, and the caller opens the
    dashboard in a browser instead."""

    base = local_dashboard(base) or ""
    if not base or not wanted():
        return False
    python = find_python()
    if not python:
        return False
    # The launcher's AppArmor profile reaches the window, not this process: ask it.
    via = runs(python) if Path(python).name == LAUNCHER_NAME else None
    if not sandbox_allowed(via=via):
        return False
    return _spawn(command(python, base, section(page), live_panel), log)


# ---------------------------------------------------------------------------------------------
# The page bridge: what window.swift's Bridge does, without the toolkit


@dataclass
class Status:
    state: str = "starting"
    title: str = "Starting"
    detail: str = ""


OFFLINE = Status("offline", "Not running", "Talkies isn’t responding")


@dataclass
class Bridge:
    """The window's state and its conversation with the page.

    ``load(url)`` and ``run(script)`` act on the web view; ``changed()`` redraws the chrome.
    ``check(base, then)``, when given, asks whether ``base`` is Talkies' dashboard and calls
    ``then(answer)``; the page is loaded only after a yes (see is_dashboard()).
    """

    load_url: Callable[[str], None]
    run: Callable[[str], None]
    changed: Callable[[], None] = lambda: None
    check: Callable[[str, Callable[[bool], None]], None] | None = None
    access_insets: Callable[[], tuple[float, float]] | None = None
    key: Callable[[], str | None] = read_token
    reload: Callable[[], None] | None = None
    available: bool = True
    page: str = "home"
    counts: dict[str, str] = field(default_factory=dict)
    status: Status = field(default_factory=Status)
    base: str = DEFAULT_BASE
    # What the page may add for its own sub-pages and preferences (see receive()).
    title: str | None = None
    subtitle: str | None = None
    aside: bool = False  # the palette or the sheet of keys is over the page
    access_sheet: bool = False
    back: bool = False
    gradient: str = "rich"
    started: bool = False
    ready: bool = False
    pending: str | None = None
    toasts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # toasts that stay until they are dismissed
    connection_restored: bool = False
    # Toasts with a button: the text, the button's, and the page's command it is for.
    offers: list[tuple[str, str, str]] = field(default_factory=list)
    loads: int = 0

    def open(self, base: str | None, page: str | None) -> None:
        wanted = section(page)
        new_base = local_dashboard(base)
        if new_base and (new_base != self.base or not self.started):
            self.base = new_base
            if wanted:
                self.page = wanted
            self.load()
        elif not self.started:
            if wanted:
                self.page = wanted
            self.load()
        elif wanted and wanted != self.page:
            # Only when another page was asked for: bringing the window forward on the page
            # it already shows must not route again, which drops a correction being typed.
            self.go(wanted)

    def load(self) -> None:
        if not self.available:
            return
        self.started = True
        restore = self.access_sheet
        self.ready = self.aside = self.access_sheet = False
        if restore:
            self.changed()
        # This load shows self.page, the last page asked for: a page queued for an earlier
        # load must not be replayed over it once the new page says it's ready.
        self.pending = None
        self.loads += 1
        if self.check is None:
            self.load_url(page_url(self.base, self.page, self.key()))
            return
        attempt = self.loads

        def answered(ok: bool) -> None:
            if attempt != self.loads or not self.available:
                return  # a newer load (another address, a retry) took over
            if ok:
                # The key read now: a daemon started since the last load has a new one.
                self.load_url(page_url(self.base, self.page, self.key()))
            else:
                self.failed()

        self.check(self.base, answered)

    def go(self, key: str) -> None:
        if not self.available or self.access_sheet or not section(key):
            return
        self.page = key
        self.title = self.subtitle = None
        self.back = False
        self.changed()
        if not self.ready:
            self.pending = key  # the page is still loading: go there once it says it's ready
            return
        self.run(f"typeof go === 'function' && go({json.dumps(key)})")

    def command(self, name: str) -> None:
        """One of the page's commands (COMMAND_KEYS). While the page is loading only a page can be
        asked for: it opens there."""

        if not self.available or self.access_sheet:
            return
        if self.ready:
            self.run(f"typeof talkiesCommand === 'function' && talkiesCommand({json.dumps(name)})")
        elif name.startswith("page "):
            self.go(name.removeprefix("page "))

    def receive(self, body: object) -> None:
        """A message from the page: ``{page, counts, status}``, and optionally ``title``,
        ``subtitle`` and ``back`` (a sub-page such as a transcript's detail, with Back),
        ``gradient`` (rich, subtle or off) and ``toast`` (a line to show as an AdwToast, with
        ``button`` and ``command`` for one that offers Undo)."""

        if not isinstance(body, dict):
            return
        if not self.available:
            return  # an old page cannot report ready or reload over a retained draft
        # The service refused the page's key (Talkies restarted since it loaded): load the
        # page again with the key the new daemon wrote.
        if body.get("reload") is True:
            (self.reload or self.load)()
            return
        if "accessSheet" in body:
            self.access_sheet = body.get("accessSheet") is True
            self.changed()
            if self.access_sheet and self.access_insets:
                left, top = self.access_insets()
                self.run(
                    "typeof accessInsets === 'function' && "
                    f"accessInsets({max(0, left):g}, {max(0, top):g})"
                )
            return
        # So does the palette's opening and closing ({aside}).
        if "aside" in body:
            self.aside = body.get("aside") is True
            self.changed()
            return
        if body.get("connectionRestored") is True:
            self.errors = [text for text in self.errors if text != "Talkies isn’t answering"]
            self.connection_restored = True
            self.changed()
            return
        # A toast arrives on its own ({toast}, as window.swift reads it): it says nothing about
        # the page, so its absent title and back must not reset the sub-page's heading.
        if "toast" in body:
            toast, tone = body.get("toast"), "ok"
            button = command = None
            if isinstance(toast, dict):
                button, command = toast.get("button"), toast.get("command")
                toast, tone = toast.get("text"), toast.get("tone")
            if _text(toast) and _text(button) and command in {"undo", "redo"}:
                self.offers.append((str(toast), str(button), str(command)))
                self.changed()
            elif _text(toast):
                (self.errors if tone == "error" else self.toasts).append(str(toast))
                self.changed()
            return
        self.ready = True
        if self.pending:
            wanted, self.pending = self.pending, None
            if body.get("page") != wanted:
                self.go(wanted)
                return
        key = section(body.get("page"))
        if key:
            self.page = key
        counts = body.get("counts")
        if isinstance(counts, dict):
            self.counts = {k: str(v) for k, v in counts.items() if isinstance(k, str)}
        status = body.get("status")
        if isinstance(status, dict):
            self.status = Status(
                str(status.get("state") or "ready"),
                str(status.get("title") or ""),
                str(status.get("detail") or ""),
            )
        self.title = _text(body.get("title"))
        self.subtitle = _text(body.get("subtitle"))
        self.back = body.get("back") is True
        if body.get("gradient") in {"rich", "subtle", "off"}:
            self.gradient = body["gradient"]
        self.changed()

    def failed(self) -> None:
        if not self.available:
            return
        self.status = OFFLINE
        self.ready = False
        self.changed()

    def heading(self, today: time.struct_time | None = None) -> tuple[str, str]:
        """The header bar's title and subtitle: the section, and on Home the date."""

        if self.title:
            return self.title, self.subtitle or ""
        if self.page == "home":
            day = today or time.localtime()
            return "Home", time.strftime(f"%A {day.tm_mday} %B", day)
        return title_of(self.page), ""


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


UNSAVED_WORK = "typeof hasUnsavedWork === 'function' && hasUnsavedWork()"
GO_BACK = "typeof goBack === 'function' && goBack()"

# The window's keys, by the names of the page's own table (web/js/commands.js), which the palette
# and the sheet of keyboard shortcuts go by too. GTK hears a key before the page does.
COMMAND_KEYS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("find-command", "palette", ("<Control>k",)),
    ("search", "find", ("<Control>f",)),
    ("go-back", "back", ("<Control>bracketleft", "<Alt>Left")),
    ("new-note", "note", ("<Control>n",)),
    ("record-meeting", "meeting", ("<Control><Shift>m",)),
    ("open-file", "file", ("<Control>o",)),
    ("preferences", "page settings", ("<Control>comma",)),
    ("shortcuts", "keys", ("<Control>question", "<Control>slash")),
    *(
        (f"page-{number}", f"page {key}", (f"<Control>{number}",))
        for number, (key, _title, _icon) in enumerate(SECTIONS, start=1)
    ),
)
ASIDE_OPACITY = 0.32  # the window's own parts, while the palette is over the page (app.css)


# ---------------------------------------------------------------------------------------------
# Look: the spec's GNOME window (docs/design-system/v2, "Linux")

# The window field: shoreline light, harbour at night. Each layer: (shape at position, colour).
FIELD = {
    False: (
        ("ellipse 60% 70% at 0% 0%", "#BFE5E4"),
        ("ellipse 55% 40% at 70% -8%", "#DDF0EE"),
        ("ellipse 50% 55% at 100% 100%", "#EEDCCD"),
        ("linear", ("#E6F0EE", "#F0EEE9", "#F1ECE6")),
    ),
    True: (
        ("ellipse 55% 70% at 0% 0%", "#2A6A6F"),
        ("ellipse 50% 36% at 68% -6%", "#1E4C51"),
        ("ellipse 48% 50% at 100% 100%", "#3E2C25"),
        ("linear", ("#132226", "#0F1A1C", "#0F1819")),
    ),
}
FLAT = {False: "#F0EEE9", True: "#141D1F"}


def _tone(colour: str, saturation: float = 1.0, brightness: float = 1.0) -> str:
    r, g, b = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    h, lightness, s = colorsys.rgb_to_hls(r, g, b)
    r, g, b = colorsys.hls_to_rgb(h, lightness, s * saturation)
    return "#" + "".join(f"{round(min(1, c * brightness) * 255):02X}" for c in (r, g, b))


def _rgba(colour: str, alpha: float) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha:g})"


def field_css(dark: bool, gradient: str = "rich", grain: str | None = None) -> str:
    """The window background: the spec's gradient (Subtle: half the saturation), or flat."""

    if gradient == "off":
        return f"background-color: {FLAT[dark]}; background-image: none;"
    saturation, brightness = (0.5, 0.85 if dark else 1.0) if gradient == "subtle" else (1, 1)
    layers = []
    for shape, colour in FIELD[dark]:
        if shape == "linear":
            top, middle, bottom = (_tone(c, saturation, brightness) for c in colour)
            stop = "45%" if dark else "38%"
            layers.append(f"linear-gradient(180deg, {top} 0%, {middle} {stop}, {bottom} 100%)")
        else:
            tone = _tone(colour, saturation, brightness)
            layers.append(f"radial-gradient({shape}, {tone} 0%, {_rgba(tone, 0)} 70%)")
    if grain:
        layers.insert(0, f"url('{grain}')")
    blend = ", ".join(["overlay"] + ["normal"] * (len(layers) - 1)) if grain else "normal"
    return (
        f"background-color: {FLAT[dark]}; background-image: {', '.join(layers)};"
        f" background-blend-mode: {blend};"
    )


def grain_png(size: int = 128, alpha: int = 15, seed: int = 7) -> bytes:
    """Grey noise at 6% for the field's grain (the spec's feTurbulence overlay)."""

    noise = random.Random(seed)
    rows = b"".join(
        b"\0" + bytes(v for _ in range(size) for v in (noise.randrange(256),) * 3 + (alpha,))
        for _ in range(size)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def grain_url() -> str:
    return "data:image/png;base64," + base64.b64encode(grain_png()).decode()


# Ink, washes and accent, light and dark (the spec's .gn tokens).
INK = {
    False: {
        "ink1": "rgba(0,0,6,0.85)",
        "ink2": "rgba(0,0,6,0.64)",
        "side": "rgba(255,255,255,0.5)",
        "hair": "rgba(0,0,6,0.08)",
        "hover": "rgba(0,0,6,0.06)",
        "sel": "rgba(15,92,97,0.11)",
        "acc_ink": "#0F5C61",
        "ok": "#2F7A57",
        "live": "#0F7377",
        "error": "#C01C28",
    },
    True: {
        "ink1": "#F0EEE9",
        "ink2": "rgba(240,238,233,0.74)",
        "side": "rgba(255,255,255,0.04)",
        "hair": "rgba(255,255,255,0.08)",
        "hover": "rgba(255,255,255,0.08)",
        "sel": "rgba(133,206,209,0.16)",
        "acc_ink": "#9DDDDD",
        "ok": "#6FCB9C",
        "live": "#85CED1",
        "error": "#FF7B63",
    },
}


def window_css(
    dark: bool, gradient: str = "rich", grain: str | None = None, size: float = 1.0
) -> str:
    """The window's stylesheet: Adwaita's structure, the spec's type, washes and field, its text
    and icons ``size`` times as big."""

    k = INK[dark]
    css = f"""
@define-color accent_bg_color #85CED1;
@define-color accent_fg_color #0E2C2E;
@define-color accent_color {k["acc_ink"]};
@define-color window_fg_color {k["ink1"]};
@define-color view_fg_color {k["ink1"]};
@define-color headerbar_fg_color {k["ink1"]};
@define-color sidebar_fg_color {k["ink1"]};

window.talkies {{ {field_css(dark, gradient, grain)} color: {k["ink1"]};
  font-family: "{FONT_FAMILY}"; font-size: 14.5px; }}
window.talkies navigation-split-view,
window.talkies navigation-view,
window.talkies navigation-view > *,
window.talkies toolbarview,
window.talkies headerbar,
window.talkies .content-pane,
window.talkies .sidebar-pane {{ background: none; box-shadow: none; }}
window.talkies navigation-split-view > .sidebar-pane,
window.talkies navigation-view > .sidebar-page {{ background-color: {k["side"]};
  box-shadow: inset -1px 0 {k["hair"]}; }}
window.talkies navigation-split-view.collapsed > navigation-view > .sidebar-page {{
  box-shadow: none; }}

window.talkies headerbar {{ min-height: 46px; padding: 0 6px; color: {k["ink1"]}; }}
window.talkies headerbar .title {{ font-weight: 700; font-size: 14.5px; }}
window.talkies headerbar .subtitle {{ font-weight: 400; font-size: 12px; color: {k["ink2"]};
  opacity: 1; }}
window.talkies .app-title {{ font-weight: 700; font-size: 14.5px; margin-left: 8px; }}
window.talkies headerbar button {{ min-width: 34px; min-height: 34px; padding: 0;
  border-radius: 9px; }}
window.talkies headerbar windowcontrols button {{ min-width: 24px; min-height: 24px; }}

window.talkies .sections {{ padding: 6px 8px 0 8px; background: none; }}
window.talkies .sections.end {{ padding: 0 8px 8px 8px; }}
window.talkies .sections > row {{ min-height: 36px; padding: 0 12px; margin: 0 0 2px 0;
  border-radius: 9px; color: {k["ink2"]}; }}
window.talkies .sections > row.group {{ margin-top: 18px; }}
window.talkies .sections > row:hover {{ background-color: {k["hover"]}; color: {k["ink1"]}; }}
window.talkies .sections > row:selected,
window.talkies .sections > row:selected:hover {{ background-color: {k["sel"]};
  color: {k["ink1"]}; }}
window.talkies .sections > row:selected .name {{ font-weight: 700; }}
window.talkies .sections > row image {{ color: {k["ink2"]}; -gtk-icon-size: 16px; }}
window.talkies .sections > row:selected image {{ color: {k["acc_ink"]}; }}
window.talkies .sections .count {{ font-size: 13px; color: {k["ink2"]};
  font-feature-settings: "tnum"; }}

window.talkies .status {{ margin: 8px 8px 8px 8px; padding: 10px 12px; font-size: 13px; }}
window.talkies .status .state {{ font-weight: 700; }}
window.talkies .status .detail {{ color: {k["ink2"]}; }}
window.talkies .status .dot {{ min-width: 8px; min-height: 8px; border-radius: 4px;
  background-color: {k["ok"]}; margin-top: 6px; }}
window.talkies .status.recording .dot {{ background-color: {k["live"]}; }}
window.talkies .status.busy .dot,
window.talkies .status.starting .dot {{ background-color: {k["ink2"]}; }}
window.talkies .status.offline .dot {{ background-color: {k["error"]}; }}

window.talkies toast {{ font-family: "{FONT_FAMILY}"; }}
"""
    return re.sub(
        r"((?:font|-gtk-icon)-size: )([\d.]+)px",
        lambda found: f"{found[1]}{float(found[2]) * size:g}px",
        css,
    )


def register_fonts(directory: Path = FONTS_DIR) -> list[str]:
    """Make the bundled faces available to this process only (fontconfig's application fonts),
    never installing them into the user's font folders. Returns the files registered."""

    name = ctypes.util.find_library("fontconfig") or "libfontconfig.so.1"
    try:
        fontconfig = ctypes.CDLL(name)
        add = fontconfig.FcConfigAppFontAddFile
    except (OSError, AttributeError):
        return []
    add.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    add.restype = ctypes.c_int
    added = []
    for path in sorted(directory.glob("*.ttf")):
        if add(None, os.fsencode(path)):
            added.append(str(path))
    return added


# ---------------------------------------------------------------------------------------------
# The window (GTK; imported only when it runs)


def sandbox_works(run: Callable[..., subprocess.CompletedProcess] | None = None) -> bool:
    """Whether WebKit's web-process sandbox (bubblewrap in a user namespace) can start.

    Ubuntu 24.04 restricts unprivileged user namespaces with AppArmor
    (kernel.apparmor_restrict_unprivileged_userns), and allows them only to programs with a
    profile of their own, such as Epiphany. The .deb installs one for its window launcher
    (/etc/apparmor.d/talkies-window), which the system Python it runs inherits, and bubblewrap
    after it. Elsewhere WebKit sandboxes the page as usual.
    """

    bwrap = shutil.which("bwrap")
    if not bwrap:
        return True  # WebKit brings its own, or was built without it
    try:
        done = (run or _run)(
            [bwrap, "--ro-bind", "/", "/", "--unshare-user", "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


# Where WebKit's sandbox can't start (Ubuntu 24.04 without an AppArmor profile for it), the
# window still opens, without it: it shows only Talkies' own pages from this computer and
# sends every other address to the browser, and Talkies needs no browser installed. Set to 0
# to have the dashboard open in the browser instead there.
UNSANDBOXED_ENV = "TALKIES_WINDOW_WITHOUT_SANDBOX"


def unsandboxed_refused(env: dict[str, str] | None = None) -> bool:
    return (os.environ if env is None else env).get(UNSANDBOXED_ENV) == "0"


def sandbox_allowed(
    run: Callable[..., subprocess.CompletedProcess] | None = None,
    *,
    via: list[str] | None = None,
) -> bool:
    """Whether the window may start here: with WebKit's sandbox, or without it unless the
    user chose the browser there (TALKIES_WINDOW_WITHOUT_SANDBOX=0).

    ``via`` asks the window's own launcher (``--check-sandbox``), whose AppArmor profile this
    process doesn't have.
    """

    if not unsandboxed_refused():
        return True
    if not via:
        return sandbox_works(run)
    try:
        done = (run or _run)(
            [*via, "--check-sandbox"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


# WebKit reads this itself: inherited from whatever started Talkies, it would run the page
# unsandboxed without the user's choice.
WEBKIT_NO_SANDBOX = "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS"


def settle_sandbox(env: dict[str, str] | None = None) -> bool:
    """Set WebKit's sandbox for the window before WebKit loads; False when it can't start
    sandboxed and the user chose the browser there (TALKIES_WINDOW_WITHOUT_SANDBOX=0)."""

    env = os.environ if env is None else env
    env.pop(WEBKIT_NO_SANDBOX, None)
    if sandbox_works():
        return True
    if unsandboxed_refused(env):
        return False
    # The window shows only Talkies' dashboard on this computer and sends every other address
    # to the browser, so the page it runs unsandboxed is Talkies' own.
    env[WEBKIT_NO_SANDBOX] = "1"
    return True


def missing_apis(gtk, adw, webkit) -> list[str]:
    """What the window uses that these libraries lack. GTK 4 and libadwaita 1 alone aren't
    enough: an older desktop (GTK before 4.12, libadwaita before 1.5) must get the browser,
    not a window that fails as it starts or can't ask before it closes."""

    wanted = (
        (gtk, "Gtk", "CssProvider.load_from_string"),  # GTK 4.12
        (gtk, "Gtk", "UriLauncher"),  # GTK 4.10
        (adw, "Adw", "AlertDialog"),  # libadwaita 1.5
        (adw, "Adw", "NavigationSplitView"),  # libadwaita 1.4
        (adw, "Adw", "ToolbarView"),
        (adw, "Adw", "Breakpoint"),
        (webkit, "WebKit", "NetworkSession.new_ephemeral"),
    )
    missing = []
    for library, prefix, path in wanted:
        value = library
        for name in path.split("."):
            value = getattr(value, name, None)
        if value is None:
            missing.append(f"{prefix}.{path}")
    return missing


def _check() -> int:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("WebKit", "6.0")
        from gi.repository import Adw, Gdk, Gtk, WebKit
    except (ImportError, ValueError):
        return 1
    missing = missing_apis(Gtk, Adw, WebKit)
    if missing:
        print("This desktop's GTK is too old for the window: no " + ", ".join(missing))
        return 1
    # GTK can already be initialized on import, even in a headless session. Only
    # advertise a native window when there is a display on which to open one.
    return 0 if Gtk.init_check() and Gdk.Display.get_default() is not None else 1


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    options = parse_args(argv)
    if options.check:
        return _check()
    if options.check_sandbox:
        return 0 if sandbox_works() else 1
    if options.live_panel and (backend := live_panel_backend()):
        os.environ["GDK_BACKEND"] = backend  # before gi loads GTK, which opens the display
    register_fonts()
    if not settle_sandbox():
        print(
            "WebKit's sandbox can't start here; open the dashboard in a browser, or set "
            f"{UNSANDBOXED_ENV}=1 to use this window without it",
            file=sys.stderr,
        )
        return 3
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("WebKit", "6.0")
    from gi.repository import GLib

    GLib.set_prgname(LIVE_PANEL_APP_ID if options.live_panel else APP_ID)
    GLib.set_application_name("Talkies")
    app = _live_panel_application() if options.live_panel else _application()
    return app.run([sys.argv[0], *argv])


def _live_panel_application():  # noqa: C901 - the panel is one piece of UI
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk, WebKit

    try:
        import gi

        gi.require_version("GdkX11", "4.0")
        from gi.repository import GdkX11
    except (ImportError, ValueError):
        GdkX11 = None  # noqa: N806

    class Panel(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application, base: str) -> None:
            super().__init__(application=app, title="Talkies Live")
            width, height = load_live_panel_size()
            self.set_default_size(width, height)
            self.set_size_request(280, 320)
            self.base = base
            self.loaded_key: str | None = None
            self.loads = 0
            self.backend = BackendWatch()
            self.backend_state = "unknown"
            self.closed = False
            self.web = WebKit.WebView(network_session=WebKit.NetworkSession.new_ephemeral())
            clear = Gdk.RGBA()
            clear.parse("rgba(0,0,0,0)")
            self.web.set_background_color(clear)
            self.web.set_vexpand(True)
            settings = self.web.get_settings()
            settings.set_user_agent_with_application_details("TalkiesGnome", "")
            settings.set_enable_back_forward_navigation_gestures(False)
            self.web.connect("decide-policy", self.on_policy)
            self.web.connect("load-failed", self.on_load_failed)
            self.web.connect("web-process-terminated", lambda *_: self.load())
            self.heading = Adw.WindowTitle(title="Live", subtitle="")
            header = Adw.HeaderBar(title_widget=self.heading)
            header.add_css_class("flat")
            view = Adw.ToolbarView(content=self.web)
            view.add_top_bar(header)
            self.set_content(view)
            self.connect("map", lambda *_: GLib.idle_add(self.stay_above))
            self.connect("close-request", self.on_close)
            close = Gio.SimpleAction.new("close", None)
            close.connect("activate", lambda *_: self.close())
            self.add_action(close)
            app.set_accels_for_action("win.close", ["<Control>w"])
            # A restarted daemon has a new key: the page is loaded again with it.
            GLib.timeout_add_seconds(2, self.watch_key)
            GLib.timeout_add(250, self.watch_backend)
            self.load()

        def stay_above(self) -> bool:
            surface = self.get_surface()
            if GdkX11 is not None and isinstance(surface, GdkX11.X11Surface):
                try:
                    kept = keep_above(surface.get_xid())
                except OSError:
                    kept = False
                print(f"Live panel: kept above other windows: {kept}", file=sys.stderr)
            else:
                print(
                    "Live panel: a Wayland window can't ask to stay on top; the window menu's "
                    "Always on Top can",
                    file=sys.stderr,
                )
            return False

        def load(self) -> None:
            """Load the page once the address answers as Talkies' dashboard (is_dashboard)."""

            if self.closed or self.backend_state in {"waiting", "stopped"}:
                return
            self.loads += 1
            attempt = self.loads
            base, token = dashboard_base(self.base), read_token()

            def answered(ok: bool) -> bool:
                if self.closed or attempt != self.loads:
                    return False
                ok = ok and token == read_token() and base == dashboard_base(self.base)
                if ok:
                    self.base, self.loaded_key = base, token
                    self.web.load_uri(live_panel_url(base, token))
                else:
                    GLib.timeout_add_seconds(2, self.retry)
                return False

            threading.Thread(
                target=lambda: GLib.idle_add(answered, is_dashboard(base, token)), daemon=True
            ).start()

        def retry(self) -> bool:
            self.load()
            return False

        def watch_key(self) -> bool:
            if self.closed:
                return False
            if self.loaded_key is not None and (
                read_token() != self.loaded_key or dashboard_base(self.base) != self.base
            ):
                self.loaded_key = None
                self.load()
            return True

        def watch_backend(self) -> bool:
            if self.closed:
                return False
            state = self.backend.poll()
            if state == "unknown":
                return True
            previous, self.backend_state = self.backend_state, state
            if state in {"waiting", "stopped"}:
                if previous not in {"waiting", "stopped"}:
                    self.loads += 1  # invalidate in-flight HTTP callbacks
                    self.web.set_sensitive(False)
                    self.heading.set_subtitle("Talkies stopped · waiting for restart")
                if state == "stopped":
                    self.close()
                    return False
            elif previous in {"waiting", "stopped"}:
                self.loaded_key = None
                self.heading.set_subtitle("")
                self.web.set_sensitive(True)
                self.load()
            return True

        def on_policy(self, _web, decision, kind) -> bool:
            if kind not in (
                WebKit.PolicyDecisionType.NAVIGATION_ACTION,
                WebKit.PolicyDecisionType.NEW_WINDOW_ACTION,
            ):
                return False
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri() or ""
            new_window = kind == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION
            if not new_window and same_origin(uri, self.base):
                return False
            clicked = action.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED
            if clicked and opens_outside(uri):
                Gtk.UriLauncher(uri=uri).launch(self, None, None)
            decision.ignore()
            return True

        def on_load_failed(self, _web, _event, uri, error) -> bool:
            cancelled = "Network" in error.domain and error.code == WebKit.NetworkError.CANCELLED
            if cancelled or "Policy" in error.domain or not same_origin(uri or "", self.base):
                return False
            GLib.timeout_add_seconds(2, self.retry)
            return True

        def on_close(self, _window) -> bool:
            self.closed = True
            width, height = self.get_default_size()
            save_live_panel_size(width, height)
            return False

    class Application(Adw.Application):
        def __init__(self) -> None:
            super().__init__(
                application_id=LIVE_PANEL_APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
            )
            self.panel: Panel | None = None

        def do_command_line(self, line) -> int:
            options = parse_args(line.get_arguments()[1:])
            if self.panel is not None and options.live_panel != "show":
                self.panel.close()  # toggled off: the app ends with its last window
                return 0
            if self.panel is None:
                base = local_dashboard(options.base) or DEFAULT_BASE
                self.panel = Panel(self, base)
                self.panel.connect("destroy", lambda *_: setattr(self, "panel", None))
            self.panel.present()
            return 0

    return Application()


def _application():  # noqa: C901 - the window is one piece of UI
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, WebKit

    class Window(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="Talkies")
            self.add_css_class("talkies")
            self.set_default_size(1120, 720)
            self.set_size_request(360, 480)
            self.closing = False
            self.asking = False
            self.backend = BackendWatch()
            self.backend_state = "unknown"
            self.exit_checked = False
            self.reconnecting = False
            self.loaded_key: str | None = None
            self.grain = grain_url()
            self.css = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            self.styles = Adw.StyleManager.get_default()
            self.styles.connect("notify::dark", lambda *_: self.restyle())
            self.styled: tuple[bool, str, float] | None = None

            self.web = WebKit.WebView(network_session=WebKit.NetworkSession.new_ephemeral())
            clear = Gdk.RGBA()
            clear.parse("rgba(0,0,0,0)")
            self.web.set_background_color(clear)  # the field shows through; no white flash
            self.web.set_vexpand(True)
            settings = self.web.get_settings()
            settings.set_user_agent_with_application_details("TalkiesGnome", "")
            settings.set_enable_back_forward_navigation_gestures(False)
            manager = self.web.get_user_content_manager()
            manager.register_script_message_handler("talkies", None)
            manager.connect("script-message-received::talkies", self.on_message)
            manager.register_script_message_handler("talkiesSave", None)
            manager.connect("script-message-received::talkiesSave", self.on_save)
            self.web.connect("decide-policy", self.on_policy)
            self.web.connect("load-failed", self.on_load_failed)
            self.web.connect("web-process-terminated", lambda *_: self.bridge.load())

            self.bridge = Bridge(
                load_url=self.web.load_uri,
                run=lambda script: self.web.evaluate_javascript(
                    script, -1, None, None, None, None, None
                ),
                changed=self.refresh,
                check=self.check_dashboard,
                access_insets=self.access_insets,
                reload=self.reconnect,
                key=lambda: self.loaded_key,
            )

            self.size = load_text_size()
            self.web.set_zoom_level(self.size)

            self.toasts = Adw.ToastOverlay()
            self.error: Adw.Toast | None = None
            self.offered: Adw.Toast | None = None
            self.split = Adw.NavigationSplitView(
                min_sidebar_width=250, max_sidebar_width=250, sidebar_width_fraction=0.25
            )
            self.split.set_sidebar(self.build_sidebar())
            self.split.set_content(self.build_content())
            self.split.connect("notify::collapsed", lambda *_: self.refresh())
            self.toasts.set_child(self.split)
            self.set_content(self.toasts)

            self.narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(COLLAPSE_BELOW))
            self.narrow.add_setter(self.split, "collapsed", True)
            self.add_breakpoint(self.narrow)
            self.make_room()

            self.connect("close-request", self.on_close_request)
            for name, keys, handler in (
                ("close", ["<Control>w", "<Control>q"], lambda *_: self.close()),
                ("open-in-browser", [], lambda *_: self.open_in_browser()),
                ("reconnect", [], lambda *_: self.reconnect()),
                (
                    "bigger-text",
                    ["<Control>plus", "<Control>equal", "<Control>KP_Add"],
                    lambda *_: self.resize_text(1),
                ),
                (
                    "smaller-text",
                    ["<Control>minus", "<Control>KP_Subtract"],
                    lambda *_: self.resize_text(-1),
                ),
                ("text-size", ["<Control>0", "<Control>KP_0"], lambda *_: self.resize_text(0)),
            ):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", handler)
                self.add_action(action)
                app.set_accels_for_action(f"win.{name}", keys)
            for name, command, keys in COMMAND_KEYS:
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", self.on_command, command)
                self.add_action(action)
                app.set_accels_for_action(f"win.{name}", list(keys))
            self.restyle()
            self.refresh()
            GLib.timeout_add(250, self.watch_backend)

        def on_command(self, _action, _parameter, command: str) -> None:
            if self.bridge.access_sheet:
                return
            self.split.set_show_content(True)  # a narrow window may be showing its sidebar
            self.web.grab_focus()  # its field takes what is typed next
            self.bridge.command(command)

        # -- building

        def build_sidebar(self) -> Adw.NavigationPage:
            header = Adw.HeaderBar(show_title=False)
            name = Gtk.Label(label="Talkies", css_classes=["app-title"])
            header.pack_start(name)
            menu = Gio.Menu()
            finding = Gio.Menu()
            finding.append("Find a Command", "win.find-command")
            finding.append("Keyboard Shortcuts", "win.shortcuts")
            menu.append_section(None, finding)
            menu.append("Bigger Text", "win.bigger-text")
            menu.append("Smaller Text", "win.smaller-text")
            menu.append("Normal Text Size", "win.text-size")
            menu.append("Open in Browser", "win.open-in-browser")
            menu.append("Reconnect to Talkies", "win.reconnect")
            menu.append("Close Window", "win.close")
            header.pack_end(
                Gtk.MenuButton(
                    icon_name="open-menu-symbolic",
                    menu_model=menu,
                    primary=True,
                    tooltip_text="Main Menu",
                )
            )
            self.rows: dict[str, Gtk.ListBoxRow] = {}
            self.counts: dict[str, Gtk.Label] = {}
            self.main_list = self.section_list(SECTIONS)
            self.end_list = self.section_list((SETTINGS,))
            self.end_list.add_css_class("end")
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            column.append(self.main_list)
            column.append(Gtk.Box(vexpand=True))
            column.append(self.build_status())  # above Preferences, which so stays where it is
            column.append(self.end_list)
            view = Adw.ToolbarView(content=column)
            view.add_top_bar(header)
            return Adw.NavigationPage(title="Talkies", tag="sidebar", child=view)

        def section_list(self, sections) -> Gtk.ListBox:
            listbox = Gtk.ListBox(css_classes=["navigation-sidebar", "sections"])
            listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
            for key, title, icon in sections:
                box = Gtk.Box(spacing=12)
                box.append(Gtk.Image(icon_name=icon))
                box.append(Gtk.Label(label=title, xalign=0, hexpand=True, css_classes=["name"]))
                count = Gtk.Label(css_classes=["count"], visible=False)
                box.append(count)
                row = Gtk.ListBoxRow(child=box)
                if key == SECOND_GROUP:
                    row.add_css_class("group")
                row.key = key
                listbox.append(row)
                self.rows[key] = row
                self.counts[key] = count
            listbox.connect("row-activated", self.on_row)
            return listbox

        def build_status(self) -> Gtk.Box:
            self.status = Gtk.Box(spacing=8, css_classes=["status"])
            dot = Gtk.Box(css_classes=["dot"], valign=Gtk.Align.START)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            self.state = Gtk.Label(xalign=0, css_classes=["state"], wrap=True)
            self.detail = Gtk.Label(xalign=0, css_classes=["detail"], wrap=True, lines=2)
            self.detail.set_ellipsize(Pango.EllipsizeMode.END)
            text.append(self.state)
            text.append(self.detail)
            self.status.append(dot)
            self.status.append(text)
            return self.status

        def build_content(self) -> Adw.NavigationPage:
            self.heading = Adw.WindowTitle()
            header = Adw.HeaderBar(title_widget=self.heading, show_back_button=False)
            self.sidebar_button = Gtk.Button(
                icon_name="sidebar-show-symbolic", tooltip_text="Show Sidebar"
            )
            self.sidebar_button.connect("clicked", lambda *_: self.split.set_show_content(False))
            self.back_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back")
            self.back_button.connect("clicked", lambda *_: self.bridge.run(GO_BACK))
            header.pack_start(self.sidebar_button)
            header.pack_start(self.back_button)
            self.header = header
            view = Adw.ToolbarView(content=self.web)
            view.add_top_bar(header)
            self.content = Adw.NavigationPage(title="Home", tag="content", child=view)
            return self.content

        # -- state to widgets

        def refresh(self) -> None:
            bridge = self.bridge
            title, subtitle = bridge.heading()
            opacity = ASIDE_OPACITY if bridge.aside or bridge.access_sheet else 1.0
            for part in (self.split.get_sidebar(), self.header):
                part.set_opacity(opacity)
            # Leave window controls and text-size actions available. Navigation stays in the
            # checklist, including when an accelerator invokes an otherwise disabled control.
            for part in (self.main_list, self.end_list, self.back_button, self.sidebar_button):
                part.set_sensitive(bridge.available and not bridge.access_sheet)
            self.heading.set_title(title)
            self.heading.set_subtitle(subtitle)
            self.content.set_title(title)
            collapsed = self.split.get_collapsed()
            self.back_button.set_visible(bridge.back)
            self.sidebar_button.set_visible(collapsed and not bridge.back)
            for key, row in self.rows.items():
                listbox = row.get_parent()
                if key == bridge.page and not row.is_selected():
                    listbox.select_row(row)
                elif key != bridge.page and row.is_selected():
                    listbox.unselect_row(row)
                count = bridge.counts.get(key, "")
                self.counts[key].set_label(count)
                self.counts[key].set_visible(bool(count))
            status = bridge.status
            for state in ("ready", "recording", "busy", "offline", "starting"):
                self.status.remove_css_class(state)
            self.status.add_css_class(status.state)
            self.status.set_visible(status.state != "ready")  # ready is nothing to say
            self.state.set_label(status.title)
            self.detail.set_label(status.detail)
            self.detail.set_visible(bool(status.detail))
            if bridge.connection_restored:
                bridge.connection_restored = False
                if self.error and self.error.get_title() == "Talkies isn’t answering":
                    self.error.dismiss()
                    self.error = None
            while bridge.toasts:
                self.say(bridge.toasts.pop(0))
            while bridge.offers:
                text, button, command = bridge.offers.pop(0)
                self.say(text, offer=(button, command))
            while bridge.errors:
                self.say(bridge.errors.pop(0), error=True)
            self.restyle()

        def access_insets(self) -> tuple[float, float]:
            """Native chrome outside the page, in its zoomed CSS coordinates."""

            return (
                max(0, self.split.get_width() - self.web.get_width()) / self.size,
                max(0, self.split.get_height() - self.web.get_height()) / self.size,
            )

        def say(self, text: str, error: bool = False, offer: tuple[str, str] | None = None) -> None:
            """A message at the foot of the window. An error, often the only word on a setting
            that went back, stays until it is dismissed or another message takes its place.
            ``offer``: its button (Undo) and the page's command that is for."""

            if self.error:
                self.error.dismiss()
                self.error = None
            if self.offered:  # what it would take back is no longer the last thing done
                self.offered.dismiss()
                self.offered = None
            toast = Adw.Toast(title=text, use_markup=False)
            if offer:
                button, command = offer
                toast.set_button_label(button)
                toast.connect("button-clicked", lambda _toast: self.bridge.command(command))
                toast.set_timeout(6)
                self.offered = toast
            if error:
                toast.set_timeout(0)
                toast.set_priority(Adw.ToastPriority.HIGH)
                self.error = toast
                # GTK 4.14 can install a dummy accessibility context if the session has
                # no AT-SPI bus. Calling announce on it crashes the whole process.
                if hasattr(self, "announce"):
                    context = self.get_at_context()
                    if context is not None and type(context).__name__ != "GtkTestATContext":
                        self.announce(text, Gtk.AccessibleAnnouncementPriority.HIGH)
            self.toasts.add_toast(toast)

        def resize_text(self, step: int) -> None:
            self.size = next_text_size(self.size, step)
            save_text_size(self.size)
            self.web.set_zoom_level(self.size)
            self.make_room()
            self.restyle()

        def make_room(self) -> None:
            """The sidebar as wide as its bigger text needs, and folded away sooner."""

            wide = max(250, round(200 * self.size))
            self.split.set_max_sidebar_width(max(wide, self.split.get_min_sidebar_width()))
            self.split.set_min_sidebar_width(wide)
            self.split.set_max_sidebar_width(wide)
            below = f"max-width: {round(640 * self.size)}sp"
            self.narrow.set_condition(Adw.BreakpointCondition.parse(below))

        def restyle(self) -> None:
            dark = self.styles.get_dark()
            wanted = (dark, self.bridge.gradient, self.size)
            if wanted == self.styled:
                return
            self.styled = wanted
            self.css.load_from_string(window_css(dark, self.bridge.gradient, self.grain, self.size))

        # -- events

        def on_row(self, _listbox, row) -> None:
            if self.bridge.access_sheet:
                return
            self.bridge.go(row.key)
            if self.split.get_collapsed():
                self.split.set_show_content(True)

        def on_message(self, _manager, value) -> None:
            try:
                body = json.loads(value.to_json(0))
            except (TypeError, ValueError):
                return
            if isinstance(body, dict) and body.get("size") in (-1, 0, 1):
                self.resize_text(int(body["size"]))  # Settings, Text size
                return
            self.bridge.receive(body)

        def watch_backend(self) -> bool:
            if self.closing:
                return False
            state = self.backend.poll()
            if state == "unknown":
                return True  # a failed observation cannot establish process death
            previous, self.backend_state = self.backend_state, state
            if state in {"waiting", "stopped"}:
                if previous not in {"waiting", "stopped"}:
                    self.bridge.available = False
                    self.bridge.loads += 1  # discard pending dashboard checks
                    self.bridge.status = Status(
                        "offline", "Talkies stopped", "Waiting briefly for a restart"
                    )
                    self.bridge.run(
                        "if (typeof window.talkiesBackendStopped === 'function') "
                        "window.talkiesBackendStopped(); else document.body.inert = true"
                    )
                    self.refresh()
                if state == "stopped" and not self.exit_checked:
                    self.exit_checked = True

                    def checked(unsaved: bool) -> None:
                        if self.backend_state != "stopped" or self.closing:
                            return
                        if unsaved:
                            self.bridge.status = Status(
                                "offline", "Talkies stopped", "Unsaved changes kept in this window"
                            )
                            self.refresh()
                            self.say(
                                "Talkies stopped. Copy your changes before closing "
                                "or reconnecting.",
                                error=True,
                            )
                        else:
                            self.close_now()

                    self.ask_unsaved(checked)
            elif previous in {"waiting", "stopped"}:
                self.exit_checked = False
                self.reconnect()
            elif (
                self.bridge.ready
                and self.bridge.available
                and self.loaded_key is not None
                and (
                    read_token() != self.loaded_key
                    or dashboard_base(self.bridge.base) != self.bridge.base
                )
            ):
                self.reconnect()  # even a restart whose unlocked interval fell between polls
            return True

        def reconnect(self) -> None:
            """A new key needs a reload, which must never silently discard a draft."""

            if self.closing or self.reconnecting or self.backend_state in {"waiting", "stopped"}:
                return
            self.reconnecting = True
            if self.bridge.available:
                self.bridge.available = False
                self.bridge.status = Status("starting", "Reconnecting", "Checking unsaved changes")
                self.bridge.run(
                    "if (typeof window.talkiesBackendStopped === 'function') "
                    "window.talkiesBackendStopped(); else document.body.inert = true"
                )
                self.refresh()

            def reload_page() -> None:
                self.reconnecting = False
                if self.closing or self.backend_state in {"waiting", "stopped"}:
                    return
                self.bridge.available = True
                self.bridge.run(
                    "if (typeof window.talkiesBackendRestored === 'function') "
                    "window.talkiesBackendRestored(); else document.body.inert = false"
                )
                self.bridge.load()
                self.refresh()

            def checked(unsaved: bool) -> None:
                if self.closing or self.backend_state in {"waiting", "stopped"}:
                    self.reconnecting = False
                    return
                if not unsaved:
                    reload_page()
                    return
                dialog = Adw.AlertDialog(
                    heading="Reconnect to Talkies?",
                    body="Copy your unsaved changes first. Reloading will discard them.",
                )
                dialog.add_response("keep", "Keep Changes")
                dialog.add_response("reload", "Discard and Reload")
                dialog.set_response_appearance("reload", Adw.ResponseAppearance.DESTRUCTIVE)
                dialog.set_default_response("keep")
                dialog.set_close_response("keep")

                def chosen(_dialog, response) -> None:
                    if response == "reload":
                        reload_page()
                    else:
                        self.reconnecting = False
                        self.bridge.status = Status(
                            "offline", "Changes kept · read only", "Copy, then choose Reconnect"
                        )
                        self.refresh()

                dialog.connect("response", chosen)
                dialog.present(self)

            self.ask_unsaved(checked)

        def on_save(self, _manager, value) -> None:
            """A transcript or a picture (the year's) to save as a file, where the user says."""

            try:
                body = json.loads(value.to_json(0))
                name = str(body["name"])
                data = str(body["text"]).encode("utf-8")
                if body.get("png"):
                    data = base64.b64decode(str(body["png"]), validate=True)
            except (KeyError, TypeError, ValueError):
                return

            def saved(file, result) -> None:
                try:
                    file.replace_contents_finish(result)
                    self.say(f"Saved {file.get_basename()}")
                except GLib.Error as exc:
                    self.say(exc.message, error=True)

            def chosen(dialog, result) -> None:
                try:
                    file = dialog.save_finish(result)
                except GLib.Error:  # closed without choosing
                    return
                file.replace_contents_bytes_async(
                    GLib.Bytes.new(data),
                    None,
                    False,
                    Gio.FileCreateFlags.NONE,
                    None,
                    saved,
                )

            Gtk.FileDialog(initial_name=name).save(self, None, chosen)

        def on_policy(self, _web, decision, kind) -> bool:
            if kind not in (
                WebKit.PolicyDecisionType.NAVIGATION_ACTION,
                WebKit.PolicyDecisionType.NEW_WINDOW_ACTION,
            ):
                return False
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri() or ""
            new_window = kind == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION
            if not new_window and same_origin(uri, self.bridge.base):
                return False
            # Nothing but the dashboard is shown in the window: links out of it (docs, other
            # apps) open in their own apps.
            # Only a link the user clicked: a page can't open other apps by itself.
            clicked = action.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED
            if clicked and opens_outside(uri):
                self.launch(uri)
            decision.ignore()
            return True

        def open_in_browser(self) -> None:
            # The browser is given the key in the fragment, as `talkies dashboard` does.
            token = self.bridge.key()
            self.launch(f"{self.bridge.base}#t={token}" if token else self.bridge.base)

        def launch(self, uri: str) -> None:
            def done(launcher, result) -> None:
                try:
                    launcher.launch_finish(result)
                except GLib.Error:
                    self.say("Couldn’t open the link", error=True)

            Gtk.UriLauncher(uri=uri).launch(self, None, done)

        def on_load_failed(self, _web, _event, uri, error) -> bool:
            # A navigation this window cancelled itself (a link sent to the browser) isn't
            # an outage.
            cancelled = "Network" in error.domain and error.code == WebKit.NetworkError.CANCELLED
            if cancelled or "Policy" in error.domain:
                return False
            if not same_origin(uri or "", self.bridge.base):
                return False
            self.bridge.failed()
            GLib.timeout_add_seconds(2, self.retry)
            return True  # no error page: the sidebar says Talkies isn't responding

        def retry(self) -> bool:
            if not self.bridge.ready and self.bridge.available and not self.closing:
                self.reconnect()
            return False

        def check_dashboard(self, base: str, then: Callable[[bool], None]) -> None:
            """Ask, off the main loop, whether ``base`` is Talkies' dashboard (is_dashboard());
            when it isn't, the sidebar says Talkies isn't responding and it asks again."""

            attempt = self.bridge.loads
            base, token = dashboard_base(base), read_token()

            def answered(ok: bool) -> bool:
                if self.closing or attempt != self.bridge.loads or not self.bridge.available:
                    return False
                ok = ok and token == read_token() and base == dashboard_base(self.bridge.base)
                if ok:
                    self.bridge.base, self.loaded_key = base, token
                then(ok)
                if not ok and attempt == self.bridge.loads:
                    GLib.timeout_add_seconds(2, self.retry)
                return False

            threading.Thread(
                target=lambda: GLib.idle_add(answered, is_dashboard(base, token)), daemon=True
            ).start()

        def ask_unsaved(self, then: Callable[[bool], None]) -> None:
            def answered(web, result) -> None:
                try:
                    value = web.evaluate_javascript_finish(result)
                    unsaved = value.is_boolean() and value.to_boolean()
                except GLib.Error:
                    unsaved = True  # uncertainty must not discard typing on backend exit
                then(unsaved)

            self.web.evaluate_javascript(UNSAVED_WORK, -1, None, None, None, answered)

        def on_close_request(self, _window) -> bool:
            if self.closing:
                return False
            if not self.asking:
                self.asking = True
                self.ask_unsaved(self.close_or_confirm)
            return True

        def close_or_confirm(self, unsaved: bool) -> None:
            if not unsaved:
                self.asking = False
                self.close_now()
                return
            try:
                self.confirm_discard()
            except Exception:
                # No way to ask: keep the window and its typing, and let the next close ask again.
                self.asking = False
                self.say("Not closed: changes aren’t saved", error=True)
                raise

        def confirm_discard(self) -> None:
            dialog = Adw.AlertDialog(
                heading="Discard Unsaved Changes?",
                body="A correction or note on this page hasn’t been saved yet.",
            )
            dialog.add_response("keep", "Keep Editing")
            dialog.add_response("discard", "Discard")
            dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("keep")
            dialog.set_close_response("keep")

            def chosen(_dialog, response) -> None:
                self.asking = False
                if response == "discard":
                    self.close_now()

            dialog.connect("response", chosen)
            dialog.present(self)

        def close_now(self) -> None:
            self.closing = True
            self.bridge.available = False
            self.bridge.loads += 1
            self.close()

        def terminate(self) -> bool:
            """Asked to quit from outside (SIGTERM): not while the page holds typing it
            hasn't saved, as window.swift's applicationShouldTerminate."""

            def then(unsaved: bool) -> None:
                if unsaved:
                    self.say("Not closed: changes aren’t saved", error=True)
                else:
                    self.close_now()

            self.ask_unsaved(then)
            return True

    class Application(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.window: Window | None = None

        def do_startup(self) -> None:
            Adw.Application.do_startup(self)
            theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
            theme.add_search_path(str(ICONS_DIR))
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.on_terminate)

        def on_terminate(self) -> bool:
            if self.window:
                self.window.terminate()
            else:
                self.quit()
            return True

        def do_command_line(self, line) -> int:
            options = parse_args(line.get_arguments()[1:])
            if options.color_scheme:
                Adw.StyleManager.get_default().set_color_scheme(
                    Adw.ColorScheme.FORCE_DARK
                    if options.color_scheme == "dark"
                    else Adw.ColorScheme.FORCE_LIGHT
                )
            if self.window is None:
                self.window = Window(self)
                self.window.connect("destroy", lambda *_: setattr(self, "window", None))
            self.window.bridge.open(options.base, options.page)
            self.window.split.set_show_content(True)
            self.window.present()
            return 0

    return Application()


if __name__ == "__main__":
    sys.exit(main())
