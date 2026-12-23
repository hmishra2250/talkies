"""Meeting detection: notice when a call app starts using the microphone.

macOS 14+: Core Audio keeps a process object per audio client, with "is running input". The
check needs no permission: one property read on the default input device while the microphone
is idle (about 0.05 ms), a scan of the process objects when it is in use (about 1 ms). Each
microphone user is attributed to its responsible app, because Chrome captures in helper
processes and Safari (and every web view, including Talkies' own dashboard) in
com.apple.WebKit.GPU. A browser only counts when one of its window titles looks like a call
(Google Meet, Teams on the web, ...), read through Accessibility, which Talkies already has.

Linux: PulseAudio/PipeWire list each recording stream ("source output") with its binary.
Generic browser streams can use their own X11 window titles when xprop is available.
Google Meet home/help titles do not establish a call. On macOS explicit lobby and
ended-call controls override a room title; control discovery is bounded and local.
A muted Mac browser can also count while its output is running, provided its room
window exposes an explicit active-call control. Native app output alone never counts.

The watcher debounces: a call app must hold the microphone for a few seconds before it counts
as a meeting (fewer when the calendar says a meeting on that app is under way), and must have
let go for a while before the meeting counts as over, so a mute toggle or a device switch
doesn't end it. While the app of the current call still records from
the microphone, the call goes on: a browser's Meet tab only shows in its window's title while it
is the front tab, and switching to the inbox for a minute doesn't end the call. A different call
app taking over does not keep the current call going: it ends, and the new one starts.
"""

from __future__ import annotations

import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

# App ids (macOS bundle ids, Linux binary names) of call apps: their microphone use is a call.
CALL_APPS: dict[str, str] = {
    "us.zoom.xos": "Zoom",
    "us.zoom.ZoomPhone": "Zoom",
    "com.microsoft.teams2": "Microsoft Teams",
    "com.microsoft.teams": "Microsoft Teams",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.apple.avconferenced": "FaceTime",  # not FaceTime.app: see CALL_DAEMONS
    "com.cisco.webexmeetingsapp": "Webex",
    "Cisco-Systems.Spark": "Webex",
    "com.hnc.Discord": "Discord",
    "com.skype.skype": "Skype",
    "net.whatsapp.WhatsApp": "WhatsApp",
    "desktop.WhatsApp": "WhatsApp",
    "ru.keepcoder.Telegram": "Telegram",
    # Linux binaries
    "zoom": "Zoom",
    "ZoomLauncher": "Zoom",
    "teams": "Microsoft Teams",
    "teams-for-linux": "Microsoft Teams",
    "slack": "Slack",
    "Discord": "Discord",
    "discord": "Discord",
    "skypeforlinux": "Skype",
    "webex": "Webex",
}

# macOS runs the sound of a FaceTime call, and of an iPhone call taken on the Mac, in a system
# process outside any app. FaceTime.app never opens the microphone, so looking for it finds
# nothing. By path, not by name: any program can call itself avconferenced.
CALL_DAEMONS: dict[str, str] = {
    "/usr/libexec/avconferenced": "com.apple.avconferenced",
}
# Calls that are more often family than work: offered, and recorded by themselves only when
# they are in the calendar, whatever the setting says about calls in general.
ASK_FIRST = frozenset({"FaceTime"})

# Browsers: their microphone use is only a call when a window title says so.
BROWSERS: dict[str, str] = {
    "com.google.Chrome": "Chrome",
    "com.google.Chrome.beta": "Chrome",
    "com.google.Chrome.canary": "Chrome",
    "org.chromium.Chromium": "Chromium",
    "com.apple.Safari": "Safari",
    "company.thebrowser.Browser": "Arc",
    "company.thebrowser.dia": "Dia",
    "com.microsoft.edgemac": "Edge",
    "com.brave.Browser": "Brave",
    "org.mozilla.firefox": "Firefox",
    "com.vivaldi.Vivaldi": "Vivaldi",
    "com.operasoftware.Opera": "Opera",
    # Linux binaries
    "chrome": "Chrome",
    "google-chrome": "Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "firefox": "Firefox",
    "firefox-esr": "Firefox",
    "brave": "Brave",
    "brave-browser": "Brave",
    "msedge": "Edge",
    "microsoft-edge": "Edge",
    "vivaldi-bin": "Vivaldi",
    "vivaldi": "Vivaldi",
    "opera": "Opera",
}

# (substrings a window title must all contain, the service it means). Kept specific: a title
# that merely mentions a word ("Around the World") must not start a recording in auto mode.
CALL_TITLES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("Microsoft Teams",), "Microsoft Teams"),
    (("Zoom Meeting",), "Zoom"),
    (("Zoom Workplace",), "Zoom"),
    (("Webex",), "Webex"),
    (("Whereby",), "Whereby"),
    (("Jitsi Meet",), "Jitsi Meet"),
    (("Huddle", "Slack"), "Slack"),
)

# Home, help and search tabs also say "Google Meet". Only the room title identifies
# a call; it still needs a microphone-owning process below. Prejoin pages can use
# the same room title, so a title alone cannot establish that the user has joined.
MEET_ROOM = re.compile(r"^Meet\s+[-–—]\s+[a-z]{3}-[a-z]{4}-[a-z]{3}(?:\s|$)", re.I)
MEET_WINDOW = re.compile(r"^(?:Google\s+)?Meet\s+[-–—]\s+\S", re.I)


@dataclass(frozen=True, slots=True)
class MicUser:
    """A process recording from the microphone, attributed to the app the user knows."""

    pid: int
    app_id: str  # bundle id on macOS, binary name on Linux
    titles: tuple[str, ...] = ()  # window titles or stream names, for browsers
    call_state: str | None = None  # explicit browser controls: active, prejoin or ended


@dataclass(frozen=True, slots=True)
class MeetingSignal:
    app: str  # "Zoom", "Google Meet"
    app_id: str
    pid: int
    title: str | None = None


def classify(user: MicUser) -> MeetingSignal | None:
    """A meeting signal for a microphone user, or None when it doesn't look like a call."""

    if user.app_id in CALL_APPS:
        return MeetingSignal(CALL_APPS[user.app_id], user.app_id, user.pid)
    if user.app_id in BROWSERS:
        if user.call_state in ("prejoin", "ended"):
            return None
        for title in user.titles:
            if (
                MEET_ROOM.search(title)
                or (user.call_state == "active" and MEET_WINDOW.search(title))
            ) and not any(
                text in title.casefold()
                for text in ("ready to join", "join now", "ask to join", "meeting has ended")
            ):
                return MeetingSignal("Google Meet", user.app_id, user.pid, title)
            for hints, service in CALL_TITLES:
                if all(hint in title for hint in hints):
                    return MeetingSignal(service, user.app_id, user.pid, title)
    return None


def current_meeting(
    users: Iterable[MicUser] | None = None,
) -> MeetingSignal | None:
    """The call that is using the microphone now, if any (a call app before a browser tab)."""

    try:
        found = list(users) if users is not None else microphone_users()
    except Exception:
        LOG.debug("Could not list microphone users", exc_info=True)
        return None
    signals = [signal for user in found if (signal := classify(user)) is not None]
    signals.sort(key=lambda signal: signal.title is not None)  # native call apps first
    return signals[0] if signals else None


def still_capturing(signal: MeetingSignal, users: Iterable[MicUser] | None = None) -> bool:
    """Whether the app of a call still records from the microphone, whatever its window shows."""

    if signal.pid <= 0:
        return False
    try:
        found = list(users) if users is not None else microphone_users()
    except Exception:
        LOG.debug("Could not list microphone users", exc_info=True)
        return False
    return any(
        user.pid == signal.pid
        and user.app_id == signal.app_id
        and user.call_state not in ("prejoin", "ended")
        for user in found
    )


def microphone_users() -> list[MicUser]:
    if IS_MACOS:
        return _macos_microphone_users()
    return _linux_microphone_users()


# ---- watcher ----------------------------------------------------------------------------------


@dataclass(slots=True)
class MeetingEvent:
    kind: str  # "started" or "ended"
    signal: MeetingSignal


@dataclass
class MeetingWatcher:
    """Turns repeated meeting checks into debounced started/ended events."""

    sense: Callable[[], MeetingSignal | None] = current_meeting
    # Whether the current call's app still holds the microphone (its tab may be in the back).
    holds: Callable[[MeetingSignal], bool] = still_capturing
    clock: Callable[[], float] = time.monotonic
    start_after: float = 6.0  # a call must hold the microphone this long to count
    end_after: float = 15.0  # and must have let go this long to be over
    # Whether the calendar confirms a call (an event under way whose call link is for this
    # app): such a call counts sooner, as there is less to rule out than for a sound check.
    confirm: Callable[[MeetingSignal], bool] | None = None
    confirmed_after: float = 2.0
    current: MeetingSignal | None = None  # the meeting reported as started, until it ends
    _candidate: MeetingSignal | None = field(default=None, repr=False)
    _candidate_since: float = field(default=0.0, repr=False)
    _missing_since: float | None = field(default=None, repr=False)

    @property
    def sensing(self) -> bool:
        """Whether a call holds the microphone, counted as a meeting yet or not."""

        return self.current is not None or self._candidate is not None

    def _confirmed(self, signal: MeetingSignal) -> bool:
        if self.confirm is None:
            return False
        try:
            return bool(self.confirm(signal))
        except Exception:  # noqa: BLE001 - the calendar only ever shortens the wait
            LOG.debug("Could not ask the calendar about a call", exc_info=True)
            return False

    def poll(self) -> MeetingEvent | None:
        now = self.clock()
        signal = self.sense()
        if self.current is not None:
            if (signal is not None and signal.app == self.current.app) or self.holds(self.current):
                self._missing_since = None
                return None
            # Gone, or another call app took over: that one is a new meeting, not this one.
            if signal is None:
                self._candidate = None
            elif self._candidate is None or self._candidate.app != signal.app:
                self._candidate, self._candidate_since = signal, now
            if self._missing_since is None:
                self._missing_since = now
            if now - self._missing_since < self.end_after:
                return None
            ended, self.current, self._missing_since = self.current, None, None
            return MeetingEvent("ended", ended)
        if signal is None:
            self._candidate = None
            return None
        if self._candidate is None or self._candidate.app != signal.app:
            self._candidate, self._candidate_since = signal, now
        waited = now - self._candidate_since
        if waited < self.start_after and (
            waited < self.confirmed_after or not self._confirmed(signal)
        ):
            return None
        self.current, self._candidate = signal, None
        return MeetingEvent("started", signal)


# ---- macOS: Core Audio process objects ----------------------------------------------------------


def _fourcc(code: str) -> int:
    return int.from_bytes(code.encode("ascii"), "big")


class _CoreAudio:
    """The handful of Core Audio and libproc calls detection needs, through ctypes."""

    SYSTEM_OBJECT = 1
    GLOBAL = _fourcc("glob")

    def __init__(self) -> None:
        import ctypes

        self.ctypes = ctypes

        class Address(ctypes.Structure):
            _fields_ = [
                ("selector", ctypes.c_uint32),
                ("scope", ctypes.c_uint32),
                ("element", ctypes.c_uint32),
            ]

        self.Address = Address
        audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        foundation = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        libc = ctypes.CDLL(None)
        size_t = ctypes.POINTER(ctypes.c_uint32)
        audio.AudioObjectGetPropertyDataSize.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(Address), ctypes.c_uint32, ctypes.c_void_p, size_t
        ]  # fmt: skip
        audio.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        audio.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(Address), ctypes.c_uint32, ctypes.c_void_p, size_t,
            ctypes.c_void_p,
        ]  # fmt: skip
        audio.AudioObjectGetPropertyData.restype = ctypes.c_int32
        foundation.CFStringGetCString.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32
        ]  # fmt: skip
        foundation.CFStringGetCString.restype = ctypes.c_bool
        foundation.CFRelease.argtypes = [ctypes.c_void_p]
        libc.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        self.responsible = getattr(libc, "responsibility_get_pid_responsible_for_pid", None)
        if self.responsible is not None:
            self.responsible.argtypes = [ctypes.c_int]
            self.responsible.restype = ctypes.c_int
        self.audio, self.foundation, self.libc = audio, foundation, libc

    def get(self, obj: int, selector: str, kind: type) -> int:
        ctypes = self.ctypes
        address = self.Address(_fourcc(selector), self.GLOBAL, 0)
        value = kind()
        size = ctypes.c_uint32(ctypes.sizeof(value))
        status = self.audio.AudioObjectGetPropertyData(
            obj, ctypes.byref(address), 0, None, ctypes.byref(size), ctypes.byref(value)
        )
        if status:
            raise OSError(status, f"Core Audio property {selector!r} of {obj}")
        return int(value.value)

    def ids(self, obj: int, selector: str) -> list[int]:
        ctypes = self.ctypes
        address = self.Address(_fourcc(selector), self.GLOBAL, 0)
        size = ctypes.c_uint32(0)
        if self.audio.AudioObjectGetPropertyDataSize(
            obj, ctypes.byref(address), 0, None, ctypes.byref(size)
        ):
            return []
        count = size.value // 4
        if not count:
            return []
        values = (ctypes.c_uint32 * count)()
        if self.audio.AudioObjectGetPropertyData(
            obj, ctypes.byref(address), 0, None, ctypes.byref(size), values
        ):
            return []
        return list(values[: size.value // 4])

    def responsible_pid(self, pid: int) -> int:
        if self.responsible is None:
            return pid
        responsible = int(self.responsible(pid))
        return responsible if responsible > 0 else pid

    def executable(self, pid: int) -> str:
        buffer = self.ctypes.create_string_buffer(4096)
        self.libc.proc_pidpath(pid, buffer, 4096)
        return buffer.value.decode(errors="replace")


_core_audio: _CoreAudio | None = None


def _bundle_id(executable: str) -> str:
    """The bundle id of the .app an executable lives in ("" for a command-line tool)."""

    path = Path(executable)
    nearest = ""
    for parent in (path, *path.parents):
        if parent.suffix == ".app":
            try:
                with (parent / "Contents" / "Info.plist").open("rb") as handle:
                    bundle = str(plistlib.load(handle).get("CFBundleIdentifier", ""))
                if bundle in BROWSERS or bundle in CALL_APPS:
                    return bundle
                nearest = nearest or bundle
            except (OSError, plistlib.InvalidFileException):
                continue
    return nearest


def _macos_microphone_users() -> list[MicUser]:
    global _core_audio
    if _core_audio is None:
        _core_audio = _CoreAudio()
    audio = _core_audio
    ctypes = audio.ctypes
    # Every client, not just those of the default input: a call can use another microphone
    # (a headset chosen in Zoom). The whole scan takes about a millisecond.
    own = audio.responsible_pid(os.getpid())
    users: dict[int, MicUser] = {}
    clients = []
    for obj in audio.ids(audio.SYSTEM_OBJECT, "prs#"):  # macOS 14+: one object per client
        try:
            recording = bool(audio.get(obj, "piri", ctypes.c_uint32))
            if recording or audio.get(obj, "piro", ctypes.c_uint32):
                clients.append((recording, audio.get(obj, "ppid", ctypes.c_int32)))
        except OSError:
            continue  # the process went away between the list and the query
    clients.sort(key=lambda client: not client[0])  # prioritize actual microphone owners
    deadline = time.monotonic() + 0.75
    for recording, pid in clients:
        if time.monotonic() >= deadline:
            break
        app_pid = audio.responsible_pid(pid)
        if app_pid in (own, os.getpid()) or app_pid in users:
            continue  # Talkies' own recording, or an app already seen
        executable = audio.executable(app_pid)
        app_id = CALL_DAEMONS.get(executable) or _bundle_id(executable)
        if not recording and app_id not in BROWSERS:
            continue  # native app sounds and ringtones do not establish a joined call
        titles = _ax_window_titles(app_pid) if app_id in BROWSERS else ()
        if app_id in BROWSERS and not titles:
            # Core Audio can attribute a browser's audio helper to itself. Only use a
            # parent with the same browser bundle, never another instance by name.
            for parent in _process_ancestors(app_pid):
                if _bundle_id(audio.executable(parent)) != app_id:
                    continue
                parent_titles = _ax_window_titles(parent)
                if parent_titles:
                    app_pid, titles = parent, parent_titles
                    break
        user = MicUser(app_pid, app_id, titles)
        if any(MEET_WINDOW.search(title) for title in titles):
            user = MicUser(app_pid, app_id, titles, _ax_meet_state(app_pid))
        if not recording and user.call_state != "active":
            continue  # muted browser: positive joined controls are required
        users[app_pid] = user
    return list(users.values())


def _ax_window_titles(pid: int) -> tuple[str, ...]:
    """Window titles (each window's front tab) through Accessibility, which Talkies holds."""

    try:
        import ApplicationServices as ax
    except ImportError:
        return ()
    app = ax.AXUIElementCreateApplication(pid)
    timeout = getattr(ax, "AXUIElementSetMessagingTimeout", None)
    if timeout is not None:
        timeout(app, 0.02)
    deadline = time.monotonic() + 0.1
    error, windows = ax.AXUIElementCopyAttributeValue(app, "AXWindows", None)
    if error or not windows:
        return ()
    titles = []
    for window in windows[:32]:
        if time.monotonic() >= deadline:
            break
        error, title = ax.AXUIElementCopyAttributeValue(window, "AXTitle", None)
        if not error and title:
            titles.append(str(title))
    return tuple(titles)


def _ax_meet_state(pid: int) -> str | None:
    """Explicit controls in room windows, with no page text or input values read.

    English control names are hints. Unsupported or unavailable accessibility stays
    unknown, preserving title plus microphone detection. A lobby title can otherwise
    look exactly like an active call while its microphone preview is running.
    """

    try:
        import ApplicationServices as ax
    except ImportError:
        return None
    app = ax.AXUIElementCreateApplication(pid)
    deadline = time.monotonic() + 0.15
    timeout = getattr(ax, "AXUIElementSetMessagingTimeout", None)
    if timeout is not None:
        timeout(app, 0.02)

    def attr(element: object, name: str) -> object | None:
        if time.monotonic() >= deadline:
            return None
        try:
            error, value = ax.AXUIElementCopyAttributeValue(element, name, None)
            return value if not error else None
        except Exception:  # noqa: BLE001 - an accessibility element may disappear
            return None

    windows = (attr(app, "AXWindows") or ())[:32]
    pending = [(w, 0) for w in windows if MEET_WINDOW.search(str(attr(w, "AXTitle") or ""))]
    seen_states = set()
    for _ in range(600):
        if not pending or time.monotonic() >= deadline:
            break
        element, depth = pending.pop()
        role = attr(element, "AXRole")
        if role in {"AXTextField", "AXTextArea", "AXSecureTextField", "AXMenu", "AXMenuBar"}:
            continue
        if role in {"AXButton", "AXPopUpButton", "AXMenuButton"}:
            for field in ("AXTitle", "AXDescription"):
                name = str(attr(element, field) or "").strip().casefold()
                if name in {"leave call", "leave meeting", "end call", "end meeting"}:
                    return "active"
                if name in {"join now", "ask to join"} or name.startswith("join with "):
                    seen_states.add("prejoin")
                if name in {"rejoin", "return to home screen"}:
                    seen_states.add("ended")
        if depth < 20:
            children = attr(element, "AXChildren") or ()
            pending.extend((child, depth + 1) for child in children[: max(0, 600 - len(pending))])
    if "prejoin" in seen_states:
        return "prejoin"
    return "ended" if "ended" in seen_states else None


# ---- Linux: PulseAudio / PipeWire source outputs ------------------------------------------------


def _linux_microphone_users(listing: str | None = None) -> list[MicUser]:
    live = listing is None
    if listing is None:
        if not shutil.which("pactl"):
            return []
        result = subprocess.run(
            ["pactl", "-f", "json", "list", "source-outputs"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if result.returncode != 0:
            return []
        listing = result.stdout
    try:
        outputs = json.loads(listing or "[]")
    except ValueError:
        return []
    own = os.getpid()
    users: dict[int, MicUser] = {}
    for output in outputs if isinstance(outputs, list) else []:
        properties = output.get("properties") or {}
        if output.get("corked"):
            continue  # paused stream
        try:
            pid = int(properties.get("application.process.id") or 0)
        except ValueError:
            pid = 0
        if pid == own or _parent_pid(pid) == own:
            continue  # Talkies, or the ffmpeg it runs
        binary = str(properties.get("application.process.binary") or "")
        names = (str(properties.get("media.name") or ""), str(properties.get("window.title") or ""))
        if live and binary in BROWSERS and classify(MicUser(pid, binary, names)) is None:
            owners = {pid}
            for parent in _process_ancestors(pid):
                try:
                    parent_binary = Path(f"/proc/{parent}/exe").resolve(strict=True).name
                except OSError:
                    continue
                if BROWSERS.get(parent_binary) == BROWSERS[binary]:
                    owners.add(parent)
            names += _linux_window_titles(owners)
        user = MicUser(pid, binary, tuple(name for name in names if name))
        users.setdefault(pid or len(users) + 1_000_000, user)
    return list(users.values())


def _linux_window_titles(pids: set[int]) -> tuple[str, ...]:
    """Titles of X11 windows owned by the capturing browser, read locally and discarded."""

    if not os.environ.get("DISPLAY") or not shutil.which("xprop"):
        return ()
    pids = {pid for pid in pids if pid > 0}
    if not pids:
        return ()
    deadline = time.monotonic() + 0.5

    def query(*args: str) -> str:
        left = deadline - time.monotonic()
        if left <= 0:
            return ""
        try:
            result = subprocess.run(
                ["xprop", *args], capture_output=True, text=True, timeout=left, check=False
            )
            return result.stdout if result.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""

    windows = re.findall(r"0x[0-9a-fA-F]+", query("-root", "_NET_CLIENT_LIST_STACKING"))
    titles = []
    # The most recently stacked windows first. PID comes before title so unrelated
    # applications' titles are never read, including another browser's windows.
    for window in reversed(windows[-64:]):
        owner = re.search(r"=\s*(\d+)\s*$", query("-id", window, "_NET_WM_PID"))
        if owner is None or int(owner[1]) not in pids:
            continue
        listing = query("-id", window, "_NET_WM_NAME", "WM_NAME")
        for line in listing.splitlines():
            title = re.search(r'= "(.*)"$', line)
            if title:
                value = title[1].replace(r"\"", '"').replace(r"\\", "\\")
                if value and value not in titles:
                    titles.append(value)
    return tuple(titles)


def _process_ancestors(pid: int) -> list[int]:
    """A bounded parent chain. The caller still verifies ownership of any window used."""

    if pid <= 0:
        return []
    if not IS_MACOS:
        ancestors = []
        for _ in range(8):
            pid = _parent_pid(pid)
            if pid <= 1 or pid in ancestors:
                break
            ancestors.append(pid)
        return ancestors
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
        if result.returncode:
            return []
        parents = {}
        for line in result.stdout.splitlines():
            child, parent = map(int, line.split())
            parents[child] = parent
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    ancestors = []
    for _ in range(8):
        pid = parents.get(pid, 0)
        if pid <= 1 or pid in ancestors:
            break
        ancestors.append(pid)
    return ancestors


def _parent_pid(pid: int) -> int:
    if pid <= 0:
        return 0
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return 0
    # "pid (comm) state ppid ...": comm may contain spaces, so split after the last ")".
    fields = stat.rsplit(")", 1)[-1].split()
    return int(fields[1]) if len(fields) > 1 else 0
