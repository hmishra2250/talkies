"""macOS adapters: hold-key listener, clipboard paste, frontmost app, and notifications.

Quartz and AppKit come from PyObjC, which is only installed on macOS, so every import of them
stays inside a function.
"""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import threading
import time

from . import keylayout
from .hotkeys import (
    DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS,
    GENERIC_MODIFIERS,
    KEY_PRESS,
    KEY_RELEASE,
    HotkeyAction,
    HotkeyCallback,
    HotkeyListener,
    KeyEvent,
    _shortcut_parts,
    parse_binding,
)

LOG = logging.getLogger(__name__)

# The defaults mirror Wispr Flow: hold Fn to talk, Fn+Space for hands-free, Esc to cancel,
# Control+Command+V to paste the last transcript and Control+Command+C to copy it. Fn+N, Talkies'
# own, records a voice note (behavior.note_key changes the N).
DEFAULT_MAC_HOLD_KEY = "Fn"
DEFAULT_MAC_LOCK_KEY = "space"
DEFAULT_MAC_CANCEL_KEY = "Escape"
DEFAULT_MAC_NOTE_KEY = "n"

# macOS virtual keycodes (Carbon kVK_*) mapped to X11-style names, so bindings keep the same
# vocabulary and validation on both platforms. Unlisted keys are reported as keycode:N.
MAC_KEY_NAMES: dict[int, str] = {
    54: "Super_R",  # Right Command
    55: "Super_L",  # Left Command
    56: "Shift_L",
    57: "Caps_Lock",
    58: "Alt_L",  # Left Option
    59: "Control_L",
    60: "Shift_R",
    61: "Alt_R",  # Right Option
    62: "Control_R",
    63: "Fn",  # Fn / Globe
    36: "Return",
    48: "Tab",
    49: "space",
    51: "BackSpace",
    53: "Escape",
    114: "Help",
    115: "Home",
    116: "Prior",
    117: "Delete",
    119: "End",
    121: "Next",
    123: "Left",
    124: "Right",
    125: "Down",
    126: "Up",
    122: "F1",
    120: "F2",
    99: "F3",
    118: "F4",
    96: "F5",
    97: "F6",
    98: "F7",
    100: "F8",
    101: "F9",
    109: "F10",
    103: "F11",
    111: "F12",
    105: "F13",
    107: "F14",
    113: "F15",
    106: "F16",
    64: "F17",
    79: "F18",
    80: "F19",
    90: "F20",
    0: "a",
    11: "b",
    8: "c",
    2: "d",
    14: "e",
    3: "f",
    5: "g",
    4: "h",
    34: "i",
    38: "j",
    40: "k",
    37: "l",
    46: "m",
    45: "n",
    31: "o",
    35: "p",
    12: "q",
    15: "r",
    1: "s",
    17: "t",
    32: "u",
    9: "v",
    13: "w",
    7: "x",
    16: "y",
    6: "z",
    18: "1",
    19: "2",
    20: "3",
    21: "4",
    23: "5",
    22: "6",
    26: "7",
    28: "8",
    25: "9",
    29: "0",
}

MAC_KEY_LABELS = {
    "Fn": "Fn / Globe (Wispr Flow default)",
    "Alt_R": "Right Option",
    "Super_R": "Right Command",
    "Control_L": "Control",
    "Control_R": "Right Control (external keyboards)",
    "F18": "F18",
}

# Device-dependent modifier bits (IOKit NX_DEVICE*KEYMASK) tell left and right apart.
_MODIFIER_FLAG_BITS = {
    59: 0x00000001,  # left control
    56: 0x00000002,  # left shift
    60: 0x00000004,  # right shift
    55: 0x00000008,  # left command
    54: 0x00000010,  # right command
    58: 0x00000020,  # left option
    61: 0x00000040,  # right option
    62: 0x00002000,  # right control
    63: 0x00800000,  # fn (kCGEventFlagMaskSecondaryFn)
    57: 0x00010000,  # caps lock (kCGEventFlagMaskAlphaShift)
}

_KEY_DOWN = 10  # kCGEventKeyDown
_KEY_UP = 11  # kCGEventKeyUp
_FLAGS_CHANGED = 12  # kCGEventFlagsChanged
_TAP_DISABLED_BY_TIMEOUT = 0xFFFFFFFE
_TAP_DISABLED_BY_USER_INPUT = 0xFFFFFFFF
_FN_KEYCODE = 63
# The Globe key also sends a plain key down/up with this keycode (0xB3), with no fn flag.
# That event is what opens the emoji picker (or the "Press 🌐 key to" action) on a tap or a
# double tap, so hiding only the fn modifier change is not enough.
_GLOBE_KEYCODE = 179
_SHIFT_FLAG = 0x00020000  # kCGEventFlagMaskShift
_CONTROL_FLAG = 0x00040000  # kCGEventFlagMaskControl
_OPTION_FLAG = 0x00080000  # kCGEventFlagMaskAlternate
_COMMAND_FLAG = 0x00100000  # kCGEventFlagMaskCommand
_SHORTCUT_FLAGS = _SHIFT_FLAG | _CONTROL_FLAG | _OPTION_FLAG | _COMMAND_FLAG

# Control+Command+key shortcuts (either side's Control and Command) that the tap swallows and
# turns into daemon commands, by the letter the key types in the layout in use.
MAC_COMMAND_SHORTCUTS: dict[str, str] = {
    "v": "paste_last",
    "c": "copy_last",
    "m": "paste_context",  # the meeting so far, into an assistant's chat box
    "l": "live_panel",  # shows or hides the menu bar app's live panel
}


# The tap's own shortcuts, which a transform can't also have (hotkeys.check_shortcut).
MAC_RESERVED_SHORTCUTS = {
    "Paste last transcript": "Control+Super+v",
    "Copy last transcript": "Control+Super+c",
    "Paste meeting so far": "Control+Super+m",
    "Show live panel": "Control+Super+l",
}
# A transform shortcut's modifiers (hotkeys.GENERIC_MODIFIERS) as the flags a key event has.
_GENERIC_FLAGS = {
    "Control": _CONTROL_FLAG,
    "Alt": _OPTION_FLAG,
    "Shift": _SHIFT_FLAG,
    "Super": _COMMAND_FLAG,
}
assert set(_GENERIC_FLAGS) == set(GENERIC_MODIFIERS)


def mac_knows_key(name: str) -> bool:
    """Whether the event tap can name (and so swallow) this key."""
    return _key_keycode(name) is not None


def shortcut_keys(shortcuts: dict[str, str]) -> dict[int, set[int]]:
    """Keycode -> the modifier flags it is a transform's shortcut with (see _on_event)."""

    keys: dict[int, set[int]] = {}
    for binding in shortcuts.values():
        try:
            modifiers, key = _shortcut_parts(binding)
        except ValueError:
            continue
        keycode = _key_keycode(key)
        if keycode is None:
            continue
        flags = 0
        for modifier in modifiers:
            flags |= _GENERIC_FLAGS[modifier]
        keys.setdefault(keycode, set()).add(flags)
    return keys


def mac_key_name(keycode: int) -> str:
    return MAC_KEY_NAMES.get(keycode, f"keycode:{keycode}")


def flags_changed_kind(keycode: int, flags: int, previously_down: bool) -> str | None:
    """Decide whether a kCGEventFlagsChanged event was a press or a release."""

    bit = _MODIFIER_FLAG_BITS.get(keycode)
    if bit is None:
        return KEY_RELEASE if previously_down else KEY_PRESS
    return KEY_PRESS if flags & bit else KEY_RELEASE


_TAP_FIELD_SOURCE_PID = 41  # kCGEventSourceUnixProcessID

# Device-independent flag each modifier key sets on every key event while it is held.
_MODIFIER_GENERIC_FLAGS = {
    54: _COMMAND_FLAG,
    55: _COMMAND_FLAG,
    56: _SHIFT_FLAG,
    60: _SHIFT_FLAG,
    58: _OPTION_FLAG,
    61: _OPTION_FLAG,
    59: _CONTROL_FLAG,
    62: _CONTROL_FLAG,
    63: 0x00800000,
}


def _key_keycode(name: str) -> int | None:
    for keycode, key in MAC_KEY_NAMES.items():
        if key == name:
            return keycode
    return None


def _binding_tokens(binding: str) -> frozenset[str]:
    return frozenset(parse_binding(binding).parts)


class MacHotkeyListener(HotkeyListener):
    """Listen to global key events with a Quartz event tap.

    The tap is active (it may swallow events) so that the hands-free Space, the voice note's N
    and the Control+Command+V/C shortcuts never reach the focused app. If macOS refuses an active
    tap it falls back to listen-only. The callback decides synchronously from state it keeps itself
    and only queues events, so a slow transcription never stalls keyboard input and macOS never
    disables the tap for timing out.
    """

    def __init__(
        self,
        callback: HotkeyCallback,
        *,
        hold_key: str = DEFAULT_MAC_HOLD_KEY,
        poll_seconds: float = 0.02,
        capture_modifier_debounce_seconds: float = DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS,
        lock_key: str | None = DEFAULT_MAC_LOCK_KEY,
        cancel_key: str | None = DEFAULT_MAC_CANCEL_KEY,
        note_key: str | None = DEFAULT_MAC_NOTE_KEY,
        shortcuts: dict[str, str] | None = None,
    ) -> None:
        # A note key the tap cannot name would reach the app as well as start a note: none then.
        note_keycode = _key_keycode(note_key) if note_key else None
        if note_key and note_keycode is None:
            LOG.warning("Voice note key %s is not a key Talkies knows; Fn+N is off", note_key)
        super().__init__(
            callback,
            hold_key=hold_key,
            poll_seconds=poll_seconds,
            capture_modifier_debounce_seconds=capture_modifier_debounce_seconds,
            lock_key=lock_key,
            cancel_key=cancel_key,
            note_key=note_key if note_keycode is not None else None,
        )
        self._events: queue.Queue[KeyEvent | str] = queue.Queue()
        self._tap_thread: threading.Thread | None = None
        self._tap_run_loop = None
        self._tap_ready = threading.Event()
        self._tap_error: str | None = None
        self._tap_listen_only = False
        self._own_pid = os.getpid()
        self._down_modifiers: set[int] = set()
        # Tap-thread state, used to decide synchronously whether to swallow an event.
        self._hold_tokens = _binding_tokens(hold_key)
        self._down_tokens: set[str] = set()
        self._lock_keycode = _key_keycode(lock_key) if lock_key else None
        self._cancel_keycode = _key_keycode(cancel_key) if cancel_key else None
        self._note_keycode = note_keycode
        self._shortcuts = dict(MAC_COMMAND_SHORTCUTS if shortcuts is None else shortcuts)
        # Transforms' shortcuts: keycode -> the modifier flags it is one with (swallowed, so
        # the app in front never sees them).
        self._transform_keys: dict[int, set[int]] = {}
        # keycode -> whether its key-down was queued, for swallowed keys awaiting key-up.
        self._swallowed: dict[int, bool] = {}

    @property
    def tap_error(self) -> str | None:
        return self._tap_error

    @property
    def tap_listen_only(self) -> bool:
        """True when macOS refused an active tap, so Space and shortcuts reach the app too."""
        return self._tap_listen_only

    def recommendation(self) -> str:
        with self._lock:
            return self._observed_recommendation or DEFAULT_MAC_HOLD_KEY

    def set_hold_key(self, binding: str) -> None:
        super().set_hold_key(binding)
        self._hold_tokens = _binding_tokens(self.hold_key)

    def set_shortcuts(self, shortcuts: dict[str, str]) -> None:
        super().set_shortcuts(shortcuts)
        self._transform_keys = shortcut_keys(shortcuts)

    def set_note_key(self, key: str | None) -> None:
        """The key that, with the hold key held, records a voice note (Settings); None: none."""

        keycode = _key_keycode(key) if key else None
        if key and keycode is None:
            raise ValueError(f"{key.upper()} is not a key Talkies can use for voice notes")
        with self._lock:
            self.machine.note_key = key or None
            self._note_keycode = keycode

    def _interrupt(self) -> None:
        if self._tap_run_loop is not None:
            import Quartz

            Quartz.CFRunLoopStop(self._tap_run_loop)

    def run_forever(self) -> None:
        self._tap_thread = threading.Thread(target=self._run_tap, daemon=True)
        self._tap_thread.start()
        self._tap_ready.wait(timeout=5)
        if self._tap_error:
            LOG.warning("Hold hotkey listener is disabled: %s", self._tap_error)
            return
        while not self._stop.is_set():
            try:
                event = self._events.get(timeout=self.poll_seconds)
            except queue.Empty:
                event = None
            if isinstance(event, str):
                self._emit([HotkeyAction(event, time.monotonic())])
            elif event is not None:
                self._handle_event(event)
            if self._tap_thread and not self._tap_thread.is_alive():
                LOG.warning("Hold hotkey event tap stopped")
                return
            self._tick()

    def _on_event(self, event_type: int, keycode: int, flags: int, autorepeat: bool) -> bool:
        """Queue a tap event; return True when the event must be swallowed.

        Runs on the tap thread for every key event system-wide: no locks, no blocking.
        """

        if keycode == _GLOBE_KEYCODE and event_type in (_KEY_DOWN, _KEY_UP):
            # Fn's twin Globe key event: hidden with fn, never queued (fn itself drives
            # dictation through its flags-changed events).
            return self._swallows_fn()
        if event_type in (_KEY_DOWN, _KEY_UP) and keycode in self._swallowed:
            # A swallowed key stays swallowed through its auto-repeats and its key-up, even
            # when the hold key or modifiers were released first.
            if event_type == _KEY_UP:
                queued = self._swallowed.pop(keycode)
                if queued:
                    self._queue(KEY_RELEASE, keycode)
            return True
        if event_type == _KEY_DOWN:
            if self._capture_state != "waiting":
                if not autorepeat and keycode == self._cancel_keycode and self.recording:
                    # Like Wispr Flow: Esc during dictation cancels it and is not passed on,
                    # so it cannot also close a dialog or clear a field in the target app.
                    self._swallowed[keycode] = True
                    self._queue(KEY_PRESS, keycode)
                    return True
                if (
                    not autorepeat
                    and keycode == self._cancel_keycode
                    and not flags & _SHORTCUT_FLAGS
                    and self.question_up()
                ):
                    # A coding agent's question on the pill: Esc declines it, and only it.
                    self._swallowed[keycode] = False
                    self._events.put("decline_question")
                    return True
                if (
                    not autorepeat
                    and (flags & _SHORTCUT_FLAGS) in self._transform_keys.get(keycode, ())
                    and _FN_KEYCODE not in self._down_modifiers
                ):
                    # A transform's shortcut: Talkies', not the focused app's. Queued as a
                    # press (and its key-up as a release), so a tap and a hold differ. Only
                    # a fresh press: a repeat of a key the app already has stays the app's,
                    # and with Fn held it is another shortcut.
                    self._swallowed[keycode] = True
                    self._queue(KEY_PRESS, keycode)
                    return True
                command = self._shortcut_command(keycode, flags)
                if command is not None:
                    self._swallowed[keycode] = False
                    if not autorepeat:
                        self._events.put(command)
                    return True
                chord = keycode in {self._lock_keycode, self._note_keycode}
                if not autorepeat and chord and self._hold_is_down(flags):
                    # Fn+Space and Fn+N: the Space or N is Talkies', not the focused app's.
                    self._swallowed[keycode] = True
                    self._queue(KEY_PRESS, keycode)
                    return True
            if autorepeat:
                return False
            kind = KEY_PRESS
        elif event_type == _KEY_UP:
            kind = KEY_RELEASE
        elif event_type == _FLAGS_CHANGED:
            kind = flags_changed_kind(keycode, flags, keycode in self._down_modifiers)
            if kind == KEY_PRESS:
                self._down_modifiers.add(keycode)
            else:
                self._down_modifiers.discard(keycode)
            if keycode == _FN_KEYCODE and self._swallows_fn():
                # Like Wispr Flow: hide a lone Fn from the system, so the "Press 🌐 key to"
                # action (emoji picker, input source, Apple Dictation) does not fire.
                # Fn combinations (Fn+arrows, Fn+F-keys) are translated by the keyboard
                # driver before the tap and keep working.
                self._queue(kind, keycode)
                return True
        else:
            return False
        self._queue(kind, keycode)
        return False

    def _swallows_fn(self) -> bool:
        return self._capture_state != "waiting" and bool(
            {"Fn", f"keycode:{_FN_KEYCODE}"} & self._hold_tokens
        )

    def _hold_is_down(self, flags: int) -> bool:
        """Whether the hold key is down, cross-checked against a key event's modifier flags.

        A missed modifier release (Secure Event Input hides key events from taps) would
        otherwise swallow every Space until the next press of the hold key, so a stale
        modifier is released here instead.
        """

        if not self._hold_tokens <= self._down_tokens:
            return False
        stale = [
            keycode
            for keycode in self._down_modifiers
            if keycode in _MODIFIER_GENERIC_FLAGS
            and not flags & _MODIFIER_GENERIC_FLAGS[keycode]
            and {mac_key_name(keycode), f"keycode:{keycode}"} & self._hold_tokens
        ]
        for keycode in stale:
            self._down_modifiers.discard(keycode)
            self._queue(KEY_RELEASE, keycode)
        return not stale

    def _queue(self, kind: str, keycode: int) -> None:
        name = mac_key_name(keycode)
        if kind == KEY_PRESS:
            self._down_tokens.update((name, f"keycode:{keycode}"))
        else:
            self._down_tokens.difference_update((name, f"keycode:{keycode}"))
        self._events.put(KeyEvent(kind, name, time.monotonic(), keycode))

    def _shortcut_command(self, keycode: int, flags: int) -> str | None:
        if flags & _SHORTCUT_FLAGS != _CONTROL_FLAG | _COMMAND_FLAG:
            return None
        # Read again for the next press: the layout may have been switched since the last one.
        keylayout.current.prepare()
        return self._shortcuts.get(keylayout.current.letter(keycode) or "")

    def _run_tap(self) -> None:
        try:
            import Quartz
        except ImportError:
            self._tap_error = "PyObjC (Quartz) is not installed"
            self._tap_ready.set()
            return
        tap_box: list[object] = []

        def callback(_proxy, event_type, event, _refcon):
            if event_type in (_TAP_DISABLED_BY_TIMEOUT, _TAP_DISABLED_BY_USER_INPUT):
                if tap_box:
                    Quartz.CGEventTapEnable(tap_box[0], True)
                return event
            try:
                # Our own Command+V paste must reach the app untouched.
                if (
                    Quartz.CGEventGetIntegerValueField(event, _TAP_FIELD_SOURCE_PID)
                    == self._own_pid
                ):
                    return event
                keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                autorepeat = bool(
                    Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat)
                )
                swallow = self._on_event(
                    int(event_type), int(keycode), int(Quartz.CGEventGetFlags(event)), autorepeat
                )
            except Exception:
                LOG.exception("Could not read a key event")
                return event
            return None if swallow else event

        mask = (
            Quartz.CGEventMaskBit(_KEY_DOWN)
            | Quartz.CGEventMaskBit(_KEY_UP)
            | Quartz.CGEventMaskBit(_FLAGS_CHANGED)
        )
        # The HID-level tap sees the Fn/Globe key before macOS acts on it, so swallowing a lone
        # Fn there keeps the "Press 🌐 key to" action (the emoji picker by default) from
        # firing. A session tap is too late for that: the picker opens even when the event is
        # dropped. The HID tap needs Accessibility; the session tap is the fallback.
        tap = None
        for location in (Quartz.kCGHIDEventTap, Quartz.kCGSessionEventTap):
            tap = Quartz.CGEventTapCreate(
                location,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionDefault,
                mask,
                callback,
                None,
            )
            if tap is not None:
                LOG.info(
                    "Key event tap active at the %s level",
                    "HID" if location == Quartz.kCGHIDEventTap else "session",
                )
                break
        if tap is None:
            LOG.warning(
                "macOS refused an active key event tap (Accessibility permission?); "
                "falling back to listen-only, so Fn+Space and Fn+N also type a space or an n"
            )
            self._tap_listen_only = True
            tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionListenOnly,
                mask,
                callback,
                None,
            )
        if tap is None:
            self._tap_error = (
                "macOS refused the key event tap. Allow Input Monitoring for "
                f"{_permission_subject()} in System Settings → Privacy & Security, "
                "then restart Talkies"
            )
            self._tap_ready.set()
            return
        tap_box.append(tap)
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._tap_run_loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._tap_run_loop, source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self._tap_ready.set()
        while not self._stop.is_set():
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.5, False)


def _permission_subject() -> str:
    """The binary macOS asks about: the resolved Python that runs the daemon."""

    import sys

    return os.path.realpath(sys.executable)


# com.apple.HIToolbox AppleFnUsageType: System Settings → Keyboard → "Press 🌐 key to".
_FN_USAGE_ACTIONS: dict[int, str | None] = {
    0: None,  # Do Nothing
    1: "Change Input Source",
    2: "Show Emoji & Symbols",
    3: "Start Dictation (Press 🌐 Twice)",
}
_FN_USAGE_DEFAULT = "Show Emoji & Symbols"  # what macOS does while the preference is unset


def fn_key_system_action(run=subprocess.run) -> str | None:
    """Return what macOS itself does on a lone Fn/Globe press, or None for "Do Nothing".

    Anything but "Do Nothing" competes with holding Fn to dictate (the emoji picker or input
    source switch can pop up, and "Start Dictation" fires Apple Dictation on a double tap). The
    fix is System Settings → Keyboard → "Press 🌐 key to" → Do Nothing. Read-only.
    """

    try:
        result = run(
            ["defaults", "read", "com.apple.HIToolbox", "AppleFnUsageType"],
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        # `defaults` fails when the key is absent, which means the macOS default.
        return _FN_USAGE_DEFAULT
    try:
        value = int(result.stdout.strip())
    except ValueError:
        return None
    return _FN_USAGE_ACTIONS.get(value, f"Unknown action ({value})")


def permissions(prompt: bool = False) -> dict[str, bool]:
    """Report (and optionally request) the privacy permissions Talkies needs."""

    try:
        import ApplicationServices
        import Quartz
    except ImportError:
        return {"accessibility": False, "input_monitoring": False}
    if prompt:
        options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        accessibility = bool(ApplicationServices.AXIsProcessTrustedWithOptions(options))
        input_monitoring = bool(Quartz.CGPreflightListenEventAccess())
        if not input_monitoring:
            input_monitoring = bool(Quartz.CGRequestListenEventAccess())
    else:
        accessibility = bool(ApplicationServices.AXIsProcessTrusted())
        input_monitoring = bool(Quartz.CGPreflightListenEventAccess())
    return {"accessibility": accessibility, "input_monitoring": input_monitoring}


def frontmost_app() -> tuple[str | None, str | None]:
    """Return (pid, name) of the app owning the frontmost normal window.

    NSWorkspace.frontmostApplication goes stale in a process without a main run loop, so this
    reads the window server's front-to-back window list instead.
    """

    try:
        import Quartz
    except ImportError:
        return None, None
    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    for window in windows or ():
        if window.get(Quartz.kCGWindowLayer, 1) != 0:
            continue
        pid = window.get(Quartz.kCGWindowOwnerPID)
        if pid is None:
            continue
        return str(pid), window.get(Quartz.kCGWindowOwnerName)
    return None, None


def _utf8_env() -> dict[str, str]:
    # pbcopy/pbpaste pick their text encoding from the locale; launchd gives none.
    return {**os.environ, "LANG": "en_US.UTF-8", "LC_CTYPE": "en_US.UTF-8"}


def read_clipboard() -> str | None:
    result = subprocess.run(
        ["pbpaste"], capture_output=True, text=True, check=False, env=_utf8_env()
    )
    return result.stdout if result.returncode == 0 else None


def write_clipboard(text: str) -> bool:
    result = subprocess.run(
        ["pbcopy"],
        input=text,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        env=_utf8_env(),
    )
    return result.returncode == 0


def _send_command_key(keycode: int) -> None:
    """Post Command+key. The flags are set explicitly, so a held hold-key cannot leak in."""

    import Quartz

    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, keycode, down)
        Quartz.CGEventSetFlags(event, _COMMAND_FLAG)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.01)


def send_paste() -> None:
    """Post Command+V to the frontmost app."""

    _send_command_key(keylayout.current.key("v"))


def send_copy() -> None:
    """Post Command+C to the frontmost app."""

    _send_command_key(keylayout.current.key("c"))


def send_undo() -> bool:
    """Post Command+Z to the frontmost app. False, with nothing pressed, when the key that is Z
    in the layout in use isn't known: a US keyboard's Z is W on an AZERTY one, and Command+W
    closes the window."""

    keycode = keylayout.current.key_now("z")
    if keycode is None:
        return False
    _send_command_key(keycode)
    return True


ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)


def open_accessibility_settings(popen=subprocess.Popen) -> None:
    """Open System Settings → Privacy & Security → Accessibility."""

    popen(
        ["open", ACCESSIBILITY_SETTINGS_URL],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def notify(summary: str, body: str = "") -> None:
    script = (
        "on run argv\n"
        'display notification (item 2 of argv) with title "Talkies" subtitle (item 1 of argv)\n'
        "end run"
    )
    try:
        subprocess.Popen(
            ["osascript", "-e", script, summary, body],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        LOG.info("%s: %s", summary, body)


# Other dictation apps that also listen for Fn; running one alongside Talkies records twice.
FN_DICTATION_APPS = ("Wispr Flow", "superwhisper", "OpenWhispr")


def running_fn_dictation_apps(run=subprocess.run) -> list[str]:
    running = []
    for name in FN_DICTATION_APPS:
        result = run(["pgrep", "-x", name], capture_output=True, text=True, check=False)
        if result.returncode == 0:
            running.append(name)
    return running
