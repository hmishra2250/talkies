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
window exposes an explicit active-call control. A call app's output alone never counts, unless
its meeting window is open too (Zoom, joined muted).

The watcher debounces: a call app must hold the microphone for a few seconds before it counts
as a meeting (fewer when the calendar says a meeting on that app is under way). It is over as
soon as something sure says so (the app quit, its meeting window closed, it plays nothing;
call_signs.py), and only after a long wait when all that is known is that it let go of the
microphone, so a mute toggle or a device switch doesn't end it. While the app of the current
call still records from the microphone, the call goes on: a browser's Meet tab only shows in its
window's title while it is the front tab, and switching to the inbox for a minute doesn't end
the call. A different call app taking over does not keep the current call going: it ends, and
the new one starts.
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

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

# Call apps whose meeting has a window of its own, by a title that is always the same.
CALL_WINDOWS: dict[str, re.Pattern[str]] = {
    "Zoom": re.compile(r"^(?:Zoom\s+)?(?:Meeting|Webinar)\b", re.I),
}

# Home, help and search tabs also say "Google Meet". Only the room title identifies
# a call; it still needs a microphone-owning process below. Prejoin pages can use
# the same room title, so a title alone cannot establish that the user has joined.
# Installed as an app of its own, Chrome puts that app's name first: "Google Meet - Meet - ...".
MEET_APP = r"^(?:Google\s+Meet\s+[-–—]\s+)?"
MEET_ROOM = re.compile(MEET_APP + r"Meet\s+[-–—]\s+[a-z]{3}-[a-z]{4}-[a-z]{3}(?:\s|$)", re.I)
MEET_WINDOW = re.compile(r"^(?:Google\s+)?Meet\s+[-–—]\s+\S", re.I)
# A room named after its calendar event ("Meet - Weekly sync") has no code to go by. On a Mac
# the page's own controls tell it from its lobby. Linux has no such thing, and there a room is
# taken for a call while the browser records, by name as by code; the pages that are no room
# ("Google Meet: online calls") are named differently.
NAMED_ROOM = re.compile(
    MEET_APP + r"Meet\s+[-–—]\s+"
    r"(?!google\b|help\b|home\s*(?:$|[-–—])|[a-z]{3}-[a-z]{4}-[a-z]{3})\S",  # nor by its code
    re.I,
)


@dataclass(frozen=True, slots=True)
class MicUser:
    """A process recording from the microphone, attributed to the app the user knows."""

    pid: int
    app_id: str  # bundle id on macOS, binary name on Linux
    titles: tuple[str, ...] = ()  # window titles or stream names, for browsers
    call_state: str | None = None  # explicit browser controls: active, prejoin or ended
    # The rest is for telling when a call ends (call_signs.py), not what it is.
    muted: bool = field(default=False, compare=False)  # it doesn't record now, but plays a call
    plays: bool = field(default=False, compare=False)  # it plays sound too
    mic: int = field(default=0, compare=False)  # the process that records, if not ``pid``
    owner: int = field(default=0, compare=False)  # the app's main process, if not ``pid``


@dataclass(frozen=True, slots=True)
class MeetingSignal:
    app: str  # "Zoom", "Google Meet"
    app_id: str
    pid: int
    title: str | None = None
    mic: int = field(default=0, compare=False)  # as MicUser's
    owner: int = field(default=0, compare=False)
    muted: bool = field(default=False, compare=False)
    # A browser that records and plays, and shows no call title: offered, never recorded by
    # itself. ``wait``: seconds it must last to count, when it is more than usual.
    guess: bool = False
    wait: float = field(default=0.0, compare=False)


def classify(user: MicUser) -> MeetingSignal | None:
    """A meeting signal for a microphone user, or None when it doesn't look like a call."""

    found = _call_of(user)
    return _attributed(found, user) if found is not None else None


def _attributed(signal: MeetingSignal, user: MicUser) -> MeetingSignal:
    if not (user.mic or user.owner or user.muted):
        return signal
    return replace(signal, mic=user.mic, owner=user.owner, muted=user.muted)


def _maybe(user: MicUser) -> MeetingSignal | None:
    """What a browser recording from the microphone may be, when no title says it is a call. On
    Wayland, in another language or on a service not listed here, nothing ever says so, and a
    call of 44 minutes went by unnoticed. A call records and plays at once and lasts; dictating
    into a page doesn't play, a voice search doesn't last."""

    if user.app_id not in BROWSERS or user.muted or user.call_state in ("prejoin", "ended"):
        return None
    for title in user.titles:
        if NAMED_ROOM.search(title):  # a Mac whose Meet controls can't be read
            found = MeetingSignal(
                "Google Meet", user.app_id, user.pid, title, wait=UNREAD_ROOM_AFTER
            )
            return _attributed(found, user)
    if not user.plays:
        return None
    name = BROWSERS[user.app_id]
    return _attributed(
        MeetingSignal(name, user.app_id, user.pid, guess=True, wait=GUESS_AFTER), user
    )


def why_not(user: MicUser) -> str:
    """Why something that uses the microphone isn't taken for a call, for the log: what a call
    that was missed looked like. Says what kind of titles there were, never a title."""

    if user.app_id not in BROWSERS:
        return "not an app known for calls"
    if user.call_state in ("prejoin", "ended"):
        return "in a Meet lobby" if user.call_state == "prejoin" else "on a Meet page after a call"
    if not user.titles:
        seen = "no window title could be read"
    elif any(MEET_WINDOW.search(title) for title in user.titles):
        seen = "a Meet title, but no sign of being in the call"
    elif any(re.search(r"\bmeet\b", title, re.I) for title in user.titles):
        seen = "a title that mentions Meet, but isn't a room's"
    else:
        count = len(user.titles)
        seen = f"{count} title{'' if count == 1 else 's'}, none of a call"
    return f"{seen}; {'it plays sound' if user.plays else 'it plays nothing'}"


def _call_of(user: MicUser) -> MeetingSignal | None:
    if user.app_id in CALL_APPS:
        return MeetingSignal(CALL_APPS[user.app_id], user.app_id, user.pid)
    if user.app_id in BROWSERS:
        if user.call_state in ("prejoin", "ended"):
            return None
        for title in user.titles:
            if (
                MEET_ROOM.search(title)
                or (user.call_state == "active" and MEET_WINDOW.search(title))
                # A bundle id has dots, a Linux program's name has none.
                or ("." not in user.app_id and NAMED_ROOM.search(title))
            ) and not any(
                text in title.casefold()
                for text in ("ready to join", "join now", "ask to join", "meeting has ended")
            ):
                return MeetingSignal("Google Meet", user.app_id, user.pid, title)
            for hints, service in CALL_TITLES:
                if all(hint in title for hint in hints):
                    return MeetingSignal(service, user.app_id, user.pid, title)
    return None


def app_called(app_id: str) -> str:
    """An app as a person knows it, by its bundle id: the id itself for one not known here."""

    return CALL_APPS.get(app_id) or BROWSERS.get(app_id) or app_id


def left_out(call: MeetingSignal, only: str) -> bool:
    """Whether the others on ``call`` go unheard: the sound of the app ``only`` (a bundle id, ""
    for every app) is all that is recorded, and the call is in another. An app may play its sound
    through a helper named after it ("com.google.Chrome.helper"): that is the same one."""

    one, other = f"{only}.".casefold(), f"{call.app_id}.".casefold()
    return bool(only) and not one.startswith(other) and not other.startswith(one)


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
    if not signals:
        signals = [signal for user in found if (signal := _maybe(user)) is not None]
    # Native call apps first, and one that records before one that is muted.
    signals.sort(key=lambda signal: (signal.muted, signal.guess, signal.title is not None))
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
        user.app_id == signal.app_id
        # A browser's audio process can be started anew mid-call; its main one stays.
        and (user.pid == signal.pid or bool(user.owner and user.owner == signal.owner))
        and user.call_state not in ("prejoin", "ended")
        and not user.muted
        for user in found
    )


def still_recording(signal: MeetingSignal) -> bool:
    """still_capturing, from the audio system alone: no window is read, so it costs a few
    milliseconds at most and can be asked every second. False when that can't be told."""

    try:
        if IS_MACOS:
            return _macos_uses({signal.mic or signal.pid}, "piri")
        return any(
            pid == signal.pid and not muted for pid, _binary, _names, muted in _linux_streams()
        )
    except Exception:
        LOG.debug("Could not look at the call's microphone", exc_info=True)
        return False


def microphone_users() -> list[MicUser]:
    if IS_MACOS:
        return _macos_microphone_users()
    return _linux_microphone_users()


# ---- watcher ----------------------------------------------------------------------------------

IDLE_POLL_SECONDS = 3.0  # between looks with no call about, and whole looks during one
CALL_POLL_SECONDS = 1.0
# What shows that a call is over (call_signs.py explains each), surest first, and how long it
# must hold: a headset connecting stops the microphone and the sound for a moment. The
# microphone let go, alone, waits for MeetingWatcher.end_after.
ENDED_AFTER = {"closed": 0.0, "left": 0.0, "window": 2.0, "sound": 2.0}
MICROPHONE_GONE = "microphone"
NAMED = "named"  # why a call counts again: the browser that may have been in one is in this one
# The app of a call that just ended records again this soon: counted almost at once.
BACK_WITHIN = 10.0
BACK_AFTER = 1.0
GUESS_AFTER = 45.0  # a browser that records and plays, without a title that says call
UNREAD_ROOM_AFTER = 20.0  # a named Meet room whose controls can't be read: it may be the lobby


@dataclass(slots=True)
class MeetingEvent:
    kind: str  # "started" or "ended"
    signal: MeetingSignal
    evidence: str = ""  # what showed that it ended (call_signs.py), or why it counted
    seconds: float = 0.0  # how long ago the call was last seen, or first


class Signs(Protocol):
    """What MeetingWatcher asks besides "is there a call" (call_signs.CallSigns)."""

    def steady(self, call: MeetingSignal) -> bool: ...

    def over(self, call: MeetingSignal) -> set[str]: ...


@dataclass
class MeetingWatcher:
    """Turns repeated meeting checks into debounced started/ended events."""

    sense: Callable[[], MeetingSignal | None] = current_meeting
    # Whether the current call's app still holds the microphone (its tab may be in the back).
    holds: Callable[[MeetingSignal], bool] = still_capturing
    clock: Callable[[], float] = time.monotonic
    start_after: float = 6.0  # a call must hold the microphone this long to count
    end_after: float = 15.0  # and must have let go this long to be over, with no better sign
    # Whether the calendar confirms a call (an event under way whose call link is for this
    # app): such a call counts sooner, as there is less to rule out than for a sound check.
    confirm: Callable[[MeetingSignal], bool] | None = None
    confirmed_after: float = 2.0
    # Better signs of a call's end than the microphone let go, each with a shorter wait.
    signs: Signs | None = None
    current: MeetingSignal | None = None  # the meeting reported as started, until it ends
    _candidate: MeetingSignal | None = field(default=None, repr=False)
    _candidate_since: float = field(default=0.0, repr=False)
    _missing_since: float | None = field(default=None, repr=False)
    _seen: dict[str, float] = field(default_factory=dict, repr=False)  # sign -> since when
    _looked: float = field(default=float("-inf"), repr=False)  # the last whole look
    _last: tuple[MeetingSignal, float] | None = field(default=None, repr=False)

    @classmethod
    def with_signs(cls, signs: Any, **fields: Any) -> MeetingWatcher:
        """A watcher that asks ``signs`` (call_signs.CallSigns) everything."""

        return cls(sense=signs.sense, holds=signs.holds, signs=signs, **fields)

    @property
    def sensing(self) -> bool:
        """Whether a call holds the microphone, counted as a meeting yet or not."""

        return self.current is not None or self._candidate is not None

    @property
    def waiting(self) -> MeetingSignal | None:
        """The call seen but not counted yet."""

        return self._candidate if self.current is None else None

    @property
    def interval(self) -> float:
        """Seconds until the next look: a call's start and end are watched closely, and the
        look a second is a cheap one while its app records (``Signs.steady``)."""

        return CALL_POLL_SECONDS if self.sensing else IDLE_POLL_SECONDS

    def _confirmed(self, signal: MeetingSignal) -> bool:
        if self.confirm is None:
            return False
        try:
            return bool(self.confirm(signal))
        except Exception:  # noqa: BLE001 - the calendar only ever shortens the wait
            LOG.debug("Could not ask the calendar about a call", exc_info=True)
            return False

    def _still_steady(self, now: float) -> bool:
        """Between whole looks: the current call's app still records, so nothing ended."""

        return bool(
            self.current is not None
            and self.signs is not None
            and self._missing_since is None
            and now - self._looked < IDLE_POLL_SECONDS
            and self.signs.steady(self.current)
        )

    def _over(self, call: MeetingSignal, now: float) -> str:
        """The surest sign that ``call`` is over, once it has lasted long enough, else ""."""

        shown = {MICROPHONE_GONE} | (self.signs.over(call) if self.signs else set())
        self._seen = {sign: self._seen.get(sign, now) for sign in shown}
        waits = {**ENDED_AFTER, MICROPHONE_GONE: self.end_after}
        for sign, wait in waits.items():
            if sign in self._seen and now - self._seen[sign] >= wait:
                return sign
        return ""

    def poll(self) -> MeetingEvent | None:
        now = self.clock()
        if self._still_steady(now):
            return None
        self._looked = now
        signal = self.sense()
        if self.current is not None:
            goes_on = self.holds(self.current)  # asked every time: it learns the call's signs
            same = signal is not None and not signal.muted and signal.app == self.current.app
            if goes_on or same:
                self._missing_since = None
                self._seen = {}
                if (
                    self.current.guess
                    and signal is not None
                    and not (signal.guess or signal.muted)
                    and signal.pid == self.current.pid
                ):
                    self.current = signal  # its tab came to the front: now it has a name
                    return MeetingEvent("started", signal, NAMED)
                return None
            # Gone, or another call app took over: that one is a new meeting, not this one.
            if signal is None:
                self._candidate = None
            elif self._candidate is None or self._candidate.app != signal.app:
                self._candidate, self._candidate_since = signal, now
            if self._missing_since is None:
                self._missing_since = now
            evidence = self._over(self.current, now)
            if not evidence:
                return None
            gone = now - self._missing_since
            ended, self.current, self._missing_since = self.current, None, None
            self._seen, self._last = {}, (ended, now)
            return MeetingEvent("ended", ended, evidence, gone)
        if (signal is None or signal.guess) and self._still_records(self._candidate):
            # Its tab went to the back before it counted, and the browser still records.
            signal = self._candidate
        if signal is None:
            self._candidate = None
            return None
        if self._candidate is None or self._candidate.app != signal.app:
            self._candidate, self._candidate_since = signal, now
        waited = now - self._candidate_since
        needed = max(self.start_after, signal.wait)
        if waited < needed and not self._sooner(signal, now, waited):
            return None
        self.current, self._candidate = signal, None
        return MeetingEvent("started", signal, seconds=waited)

    def _still_records(self, candidate: MeetingSignal | None) -> bool:
        """Before a call counts, only the microphone keeps it: after a closed lobby, any other
        tab's sound would make a call of it."""

        if candidate is None or candidate.guess:
            return False
        return self.signs.steady(candidate) if self.signs else self.holds(candidate)

    def _sooner(self, signal: MeetingSignal, now: float, waited: float) -> bool:
        """Whether a call counts before ``start_after``: the calendar confirms it, or it is one
        that ended moments ago by mistake (a headset that took long to connect), whose words
        are being missed."""

        if signal.guess or waited < min(self.confirmed_after, BACK_AFTER):
            return False
        if self._last is not None:
            ended, at = self._last
            if signal.app == ended.app and self._candidate_since - at <= BACK_WITHIN:
                return True
        return waited >= self.confirmed_after and self._confirmed(signal)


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


def _core() -> _CoreAudio:
    global _core_audio
    if _core_audio is None:
        _core_audio = _CoreAudio()
    return _core_audio


def _macos_uses(pids: set[int], selector: str) -> bool:
    """Whether an app (by the process responsible for it) records ("piri") or plays ("piro")."""

    audio = _core()
    for obj in audio.ids(audio.SYSTEM_OBJECT, "prs#"):
        try:
            if (
                audio.get(obj, selector, audio.ctypes.c_uint32)
                and audio.responsible_pid(audio.get(obj, "ppid", audio.ctypes.c_int32)) in pids
            ):
                return True
        except OSError:
            continue  # the process went away between the list and the query
    return False


def _macos_plays(pids: set[int]) -> bool:
    return _macos_uses(pids, "piro")


def _macos_microphone_users() -> list[MicUser]:
    audio = _core()
    ctypes = audio.ctypes
    # Every client, not just those of the default input: a call can use another microphone
    # (a headset chosen in Zoom). The whole scan takes about a millisecond.
    own = audio.responsible_pid(os.getpid())
    users: dict[int, MicUser] = {}
    clients = []
    playing: set[int] = set()
    for obj in audio.ids(audio.SYSTEM_OBJECT, "prs#"):  # macOS 14+: one object per client
        try:
            recording = bool(audio.get(obj, "piri", ctypes.c_uint32))
            plays = bool(audio.get(obj, "piro", ctypes.c_uint32))
            if recording or plays:
                pid = audio.get(obj, "ppid", ctypes.c_int32)
                clients.append((recording, pid))
                if plays:
                    playing.add(audio.responsible_pid(pid))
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
        records = app_pid  # what holds the microphone, whoever owns the windows
        executable = audio.executable(app_pid)
        app_id = CALL_DAEMONS.get(executable) or _bundle_id(executable)
        if not recording and app_id not in BROWSERS:
            # Native app sounds and ringtones do not establish a joined call; its open meeting
            # window does (joined muted, with the microphone never opened).
            known = CALL_WINDOWS.get(CALL_APPS.get(app_id, ""))
            if known and any(known.search(title) for title in _ax_window_titles(app_pid)):
                users[app_pid] = MicUser(app_pid, app_id, muted=True)
            continue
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
        user = MicUser(app_pid, app_id, titles, mic=records, plays=records in playing)
        if any(MEET_WINDOW.search(title) for title in titles):
            user = replace(user, call_state=_ax_meet_state(app_pid))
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


def _pactl(kind: str) -> str | None:
    """PulseAudio's list of streams as JSON; None without it."""

    if not shutil.which("pactl"):
        return None
    result = subprocess.run(
        ["pactl", "-f", "json", "list", kind],
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def _linux_streams(listing: str | None = None) -> list[tuple[int, str, tuple[str, str], bool]]:
    """Who records from the microphone: (process id, binary, stream names, paused), without
    Talkies itself and the ffmpeg it runs."""

    try:
        outputs = json.loads((_pactl("source-outputs") if listing is None else listing) or "[]")
    except ValueError:
        return []
    own = os.getpid()
    streams = []
    for output in outputs if isinstance(outputs, list) else []:
        properties = output.get("properties") or {}
        try:
            pid = int(properties.get("application.process.id") or 0)
        except ValueError:
            pid = 0
        if pid == own or _parent_pid(pid) == own:
            continue
        binary = str(properties.get("application.process.binary") or "")
        names = (str(properties.get("media.name") or ""), str(properties.get("window.title") or ""))
        streams.append((pid, binary, names, bool(output.get("corked"))))
    return streams


def _linux_microphone_users(listing: str | None = None) -> list[MicUser]:
    live = listing is None
    users: dict[int, MicUser] = {}
    for pid, binary, names, muted in _linux_streams(listing):
        if muted and not (live and binary in CALL_APPS):
            continue  # paused stream
        owner = _linux_owner(pid, binary) if live else 0
        plays = False
        if muted:
            # A call app keeps its paused microphone; one that plays meanwhile is in a call.
            plays = bool(_linux_playing(owner))
            if not plays:
                continue
        elif live and binary in BROWSERS and classify(MicUser(pid, binary, names)) is None:
            names += _linux_window_titles({pid, owner})
            plays = bool(_linux_playing(owner))
        titles = tuple(name for name in names if name)
        user = MicUser(pid, binary, titles, muted=muted, plays=plays, owner=owner)
        users.setdefault(pid or len(users) + 1_000_000, user)
    return list(users.values())


def _linux_playing(owner: int) -> dict[int, str] | None:
    """What a process and those it started play now: PulseAudio's index and the stream's name
    (a tab's title in Firefox). None when that can't be listed."""

    listing = _pactl("sink-inputs")
    if listing is None:
        return None
    try:
        streams = json.loads(listing or "[]")
    except ValueError:
        return None
    playing = {}
    for stream in streams if isinstance(streams, list) else []:
        if stream.get("corked"):
            continue
        properties = stream.get("properties") or {}
        try:
            pid = int(properties.get("application.process.id") or 0)
        except ValueError:
            continue
        if pid > 0 and (pid == owner or owner in _process_ancestors(pid)):
            playing[int(stream.get("index") or 0)] = str(properties.get("media.name") or "")
    return playing


def _linux_owner(pid: int, binary: str) -> int:
    """The app's main process: the furthest ancestor running the same program. A browser
    records in a helper process, and its windows belong to the main one."""

    family = BROWSERS.get(binary) or CALL_APPS.get(binary)
    owner = pid
    for parent in _process_ancestors(pid):
        try:
            name = Path(f"/proc/{parent}/exe").resolve(strict=True).name
        except OSError:
            continue
        if name == binary or (family and family in (BROWSERS.get(name), CALL_APPS.get(name))):
            owner = parent
    return owner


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
