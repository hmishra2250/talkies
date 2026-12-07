"""The hold key on Wayland: key presses read straight from the keyboards' device files.

Wayland lets no program see another app's key presses, and GNOME 46 has no GlobalShortcuts
portal (GNOME 48 brings one). The kernel's input devices, /dev/input/event*, are readable by
the ``input`` group, so a user in it can watch the keyboards the way the X11 listener watches
X: passively, never grabbing them, so every key still reaches the app in front.

Only the hold key and its partners are named. Every other key, a letter or digit or anything
that types, reaches the hold-key state machine as an unnamed "other key" (enough to tell a
shortcut such as Ctrl+C from a solo Ctrl), and nothing is logged or kept. While the dashboard
captures a new key, which the user starts, the key pressed is named so it can be saved.

Keyboards plugged in later are picked up within a couple of seconds, and the same key held on
two keyboards counts once.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import re
import selectors
import struct
import time
from collections.abc import Iterable

from .hotkeys import (
    _MODIFIER_KEYS,
    _OBSERVED_RECOMMENDATION_KEYS,
    _RECOMMENDED_KEYS,
    DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS,
    DEFAULT_HOLD_KEY,
    KEY_PRESS,
    KEY_RELEASE,
    HotkeyCallback,
    HotkeyListener,
    KeyEvent,
    parse_binding,
    resolve_keymap,
)

LOG = logging.getLogger(__name__)

DEVICES = "/proc/bus/input/devices"
INPUT_DIR = "/dev/input"
# struct input_event on 64-bit Linux: struct timeval (two longs), __u16 type, __u16 code,
# __s32 value.
EVENT = struct.Struct("llHHi")
EV_KEY = 1
KEY_UP, KEY_DOWN = 0, 1  # 2 is auto-repeat, which says nothing new
X_KEYCODE_OFFSET = 8  # an X keycode is the kernel's key code plus 8, on every X server
RESCAN_SECONDS = 2.0
OTHER_KEY = "other"

# Kernel key codes (linux/input-event-codes.h) with the X key names Talkies' bindings use,
# for when no X key map is at hand (a Wayland session without Xwayland).
KERNEL_KEY_NAMES: dict[int, str] = {
    1: "Escape",
    14: "BackSpace",
    15: "Tab",
    28: "Return",
    29: "Control_L",
    42: "Shift_L",
    54: "Shift_R",
    56: "Alt_L",
    57: "space",
    58: "Caps_Lock",
    **{59 + index: f"F{index + 1}" for index in range(10)},
    87: "F11",
    88: "F12",
    97: "Control_R",
    99: "Print",
    100: "Alt_R",
    102: "Home",
    103: "Up",
    104: "Prior",
    105: "Left",
    106: "Right",
    107: "End",
    108: "Down",
    109: "Next",
    110: "Insert",
    111: "Delete",
    119: "Pause",
    125: "Super_L",
    126: "Super_R",
    127: "Menu",
    **{183 + index: f"F{index + 13}" for index in range(12)},
    **dict(zip(range(16, 26), "qwertyuiop", strict=True)),
    **dict(zip(range(30, 39), "asdfghjkl", strict=True)),
    **dict(zip(range(44, 51), "zxcvbnm", strict=True)),
}

_HANDLERS_RE = re.compile(r"^H: Handlers=(.*)$")
_EVENT_HANDLER_RE = re.compile(r"\bevent(\d+)\b")


def builtin_keymap() -> dict[int, tuple[str, ...]]:
    """The X key map a standard layout has, by X keycode."""

    return {code + X_KEYCODE_OFFSET: (name,) for code, name in KERNEL_KEY_NAMES.items()}


def keyboard_devices(devices_text: str) -> list[str]:
    """The event devices of everything the kernel calls a keyboard (its ``kbd`` handler)."""

    paths = []
    for block in devices_text.split("\n\n"):
        for line in block.splitlines():
            match = _HANDLERS_RE.match(line.strip())
            if not match:
                continue
            handlers = match.group(1).split()
            event = _EVENT_HANDLER_RE.search(match.group(1))
            if "kbd" in handlers and event:
                paths.append(os.path.join(INPUT_DIR, f"event{event.group(1)}"))
    return paths


def find_keyboards() -> list[str]:
    try:
        with open(DEVICES, encoding="utf-8", errors="replace") as handle:
            return keyboard_devices(handle.read())
    except OSError:
        return []


def readable_keyboards(paths: Iterable[str] | None = None) -> list[str]:
    """The keyboards this user may read: all of them in the ``input`` group, else none."""

    return [
        path for path in (find_keyboards() if paths is None else paths) if os.access(path, os.R_OK)
    ]


def key_events(data: bytes) -> list[tuple[int, int]]:
    """(kernel key code, 1 for down or 0 for up) for each key event in ``data``."""

    events = []
    usable = len(data) - len(data) % EVENT.size
    for offset in range(0, usable, EVENT.size):
        _sec, _usec, kind, code, value = EVENT.unpack_from(data, offset)
        if kind == EV_KEY and value in (KEY_UP, KEY_DOWN):
            events.append((code, value))
    return events


class KeyTracker:
    """Merge several keyboards: a key is down while any keyboard holds it."""

    def __init__(self) -> None:
        self.down: dict[str, set[int]] = {}

    def feed(self, device: str, code: int, value: int) -> str | None:
        """KEY_PRESS or KEY_RELEASE when the merged state of ``code`` changes, else None."""

        held = self.down.setdefault(device, set())
        before = self._held_anywhere(code)
        if value == KEY_DOWN:
            held.add(code)
        else:
            held.discard(code)
        after = self._held_anywhere(code)
        if after and not before:
            return KEY_PRESS
        if before and not after:
            return KEY_RELEASE
        return None

    def remove(self, device: str) -> list[int]:
        """Forget a keyboard that went away: the keys only it held, now released."""

        held = self.down.pop(device, set())
        return sorted(code for code in held if not self._held_anywhere(code))

    def _held_anywhere(self, code: int) -> bool:
        return any(code in held for held in self.down.values())


class EvdevHotkeyListener(HotkeyListener):
    """Watch the keyboards' device files for the hold key, on Wayland."""

    def __init__(
        self,
        callback: HotkeyCallback,
        *,
        hold_key: str = DEFAULT_HOLD_KEY,
        poll_seconds: float = 0.02,
        capture_modifier_debounce_seconds: float = DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS,
        lock_key: str | None = None,
        cancel_key: str | None = None,
        note_key: str | None = None,
        keyboards=find_keyboards,
        clock=time.monotonic,
    ) -> None:
        super().__init__(
            callback,
            hold_key=hold_key,
            poll_seconds=poll_seconds,
            capture_modifier_debounce_seconds=capture_modifier_debounce_seconds,
            lock_key=lock_key,
            cancel_key=cancel_key,
            note_key=note_key,
        )
        self._keyboards = keyboards
        self._clock = clock
        self._tracker = KeyTracker()
        self._open: dict[str, int] = {}
        self._selector: selectors.BaseSelector | None = None
        self._wake_r, self._wake_w = -1, -1

    def readable(self) -> bool:
        return bool(readable_keyboards(self._keyboards()))

    def _interrupt(self) -> None:
        if self._wake_w >= 0:
            with contextlib.suppress(OSError):
                os.write(self._wake_w, b"x")

    def _named(self, xkeycode: int) -> bool:
        """Whether a key may be named: the hold key's parts, the keys that go with it, any
        modifier or suggested key, or any key while the dashboard captures one."""

        if self._capture_state == "waiting":
            return True
        names = self._keymap.get(xkeycode, ())
        wanted = set(parse_binding(self.hold_key).parts)
        wanted.update(key for key in (self.machine.lock_key, self.machine.cancel_key) if key)
        if self.machine.note_key:
            wanted.add(self.machine.note_key)
        if f"keycode:{xkeycode}" in wanted:
            return True
        allowed = wanted | _MODIFIER_KEYS | set(_RECOMMENDED_KEYS) | _OBSERVED_RECOMMENDATION_KEYS
        return any(name in allowed for name in names)

    def event_for(self, code: int, kind: str, when: float) -> KeyEvent:
        """The KeyEvent the state machine sees: named, or an anonymous other key."""

        xkeycode = code + X_KEYCODE_OFFSET
        with self._lock:
            if not self._named(xkeycode):
                return KeyEvent(kind, OTHER_KEY, when, None)
            names = self._keymap.get(xkeycode, ())
        return KeyEvent(kind, names[0] if names else f"keycode:{xkeycode}", when, xkeycode)

    def feed(self, device: str, code: int, value: int) -> None:
        kind = self._tracker.feed(device, code, value)
        if kind:
            self._handle_event(self.event_for(code, kind, self._clock()))

    def _drop(self, path: str) -> None:
        fd = self._open.pop(path, None)
        if fd is None:
            return
        if self._selector is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._selector.unregister(fd)
        os.close(fd)
        for code in self._tracker.remove(path):
            self._handle_event(self.event_for(code, KEY_RELEASE, self._clock()))

    def _rescan(self) -> None:
        present = set(self._keyboards())
        for path in list(self._open):
            if path not in present:
                self._drop(path)
        for path in sorted(present - set(self._open)):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EPERM, errno.ENOENT, errno.ENODEV):
                    LOG.debug("Could not open a keyboard: %s", exc)
                continue
            self._open[path] = fd
            if self._selector is not None:
                self._selector.register(fd, selectors.EVENT_READ, path)

    def run_forever(self) -> None:
        keymap = resolve_keymap() if os.environ.get("DISPLAY") else {}
        with self._lock:
            self._keymap = keymap or builtin_keymap()
        self._wake_r, self._wake_w = os.pipe()
        self._selector = selectors.DefaultSelector()
        self._selector.register(self._wake_r, selectors.EVENT_READ, None)
        next_scan = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now >= next_scan:
                    self._rescan()
                    next_scan = now + RESCAN_SECONDS
                for key, _mask in self._selector.select(timeout=self.poll_seconds):
                    path = key.data
                    if path is None:
                        os.read(self._wake_r, 64)
                        continue
                    try:
                        data = os.read(key.fd, EVENT.size * 64)
                    except BlockingIOError:
                        continue
                    except OSError:
                        self._drop(path)  # unplugged
                        continue
                    for code, value in key_events(data):
                        self.feed(path, code, value)
                self._tick()
        finally:
            for path in list(self._open):
                fd = self._open.pop(path)
                os.close(fd)
            self._selector.close()
            self._selector = None
            os.close(self._wake_r)
            os.close(self._wake_w)
            self._wake_r = self._wake_w = -1
