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
from typing import Any

from . import command_key, keylayout, mac_keys, macos_pasteboard
from .held_keys import HoldWatch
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
from .mac_keys import can_post_keys as can_post_keys
from .mac_keys import permission_state as permission_state
from .mac_keys import request_permission as request_permission
from .stepback import FORWARD, PASTE_LAST, Chord

LOG = logging.getLogger(__name__)

# The defaults mirror Wispr Flow: hold Fn to talk, Fn+Space for hands-free, Esc to cancel,
# Control+Command+V to paste the last transcript and Control+Command+C to copy it. Fn+N, Talkies'
# own, records a voice note (behavior.note_key changes the N).
DEFAULT_MAC_HOLD_KEY = "Fn"
DEFAULT_MAC_LOCK_KEY = "space"
DEFAULT_MAC_CANCEL_KEY = "Escape"
DEFAULT_MAC_NOTE_KEY = "n"
DEFAULT_MAC_PAUSE_KEY = "p"  # with Control and Command
DEFAULT_MAC_AGENT_KEY = "j"  # the same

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
    "Fn": "Fn (the globe key)",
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
_BUTTON_DOWN = 25  # kCGEventOtherMouseDown: any button but the left and the right
_BUTTON_UP = 26  # kCGEventOtherMouseUp
# kCGMouseEventButtonNumber of a mouse's side buttons.
_BUTTON_NUMBERS = {"Mouse_Back": 3, "Mouse_Forward": 4}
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
_FORWARD_FLAGS = _SHIFT_FLAG | _CONTROL_FLAG | _COMMAND_FLAG

# The 1 and 2 above the letters, and those of a number pad: which of two places a correction is for.
_CHOICE_KEYCODES = {18: "choose_1", 83: "choose_1", 19: "choose_2", 84: "choose_2"}

# Control+Command+key shortcuts (either side's Control and Command) that the tap swallows and
# turns into daemon commands, by the letter the key types in the layout in use.
MAC_COMMAND_SHORTCUTS: dict[str, str] = {
    "v": "paste_last",
    "c": "copy_last",
    "m": "paste_context",  # the meeting so far, into an assistant's chat box
    "l": "live_panel",  # shows or hides the menu bar app's live panel
    # The panel of what was said last has a key of the user's choosing (set_panel_key).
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


NEXT_AGENT = "next_agent"  # agents.NEXT
# 1 to 4 by where they are, on the row and on the number pad: a French keyboard types "&" with
# the key that says 1.
_DIGITS = {18: 1, 19: 2, 20: 3, 21: 4, 83: 1, 84: 2, 85: 3, 86: 4}
_TAB_KEYCODE = 48
_RETURN_KEYCODES = {36, 76}  # and Enter on the number pad
TYPING_SECONDS = 2.0  # a digit this soon after another key belongs to what is being typed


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
_SHORTCUT_KEYCODES = {code for code, flag in _MODIFIER_GENERIC_FLAGS.items() if flag != 0x00800000}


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

    The tap thread also looks after the tap twice a second: it makes it once a permission arrives
    (or again, a better one, when more is allowed), turns it back on, notices one that hears
    nothing, and asks macOS whether a held key is still down (HoldWatch), since a release
    can happen while the tap is off.
    """

    LOOK_SECONDS = 0.5  # how often the tap thread looks after the tap
    RETRY_SECONDS = 2.0  # and tries again for one macOS refused, or asks if a better is allowed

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
        pause_key: str | None = DEFAULT_MAC_PAUSE_KEY,
        agent_key: str | None = DEFAULT_MAC_AGENT_KEY,
        shortcuts: dict[str, str] | None = None,
        talk_button: str | None = None,
        correct_key: str | None = None,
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
            talk_button=talk_button,
            correct_key=correct_key,
        )
        self._events: queue.Queue[KeyEvent | str | None] = queue.Queue()
        self._tap_thread: threading.Thread | None = None
        self._tap_run_loop = None
        self._tap_ready = threading.Event()
        self._tap_error: str | None = None
        self._tap_listen_only = False
        self._tap: Any = None  # the live tap; None while macOS allows none
        self._tap_deaf = False
        self._never_on = 0  # taps in a row that macOS made, and had turned off by the first look
        self._allowed = ""  # mac_keys.control_access() when the tap was made
        self._weakest = 0  # _TAPS to skip: those macOS made and then told nothing
        self._remake = False  # tap thread: make the tap again at the next look
        self._own_pid = os.getpid()
        self._keys: mac_keys.RealKeys | None = None
        self._watch: HoldWatch | None = None
        self._silence: mac_keys.SilentTap | None = None
        self._down_modifiers: set[int] = set()
        # Tap-thread state, used to decide synchronously whether to swallow an event.
        self._hold_tokens = _binding_tokens(hold_key)
        self._down_tokens: set[str] = set()
        self._lock_keycode = _key_keycode(lock_key) if lock_key else None
        self._cancel_keycode = _key_keycode(cancel_key) if cancel_key else None
        self._note_keycode = note_keycode
        self._chord = Chord()  # the paste-last shortcut, held: stepping back (stepback.py)
        self._pause_letter = pause_key  # with Control and Command, while something can be paused
        self._agent_letter = agent_key  # the same, while a coding agent waits
        self._typed_at = float("-inf")  # when a key that is no modifier last went down
        self._app_typed_at = float("-inf")  # and one that the app in front was given
        self._shortcuts = dict(MAC_COMMAND_SHORTCUTS if shortcuts is None else shortcuts)
        # Transforms' shortcuts: keycode -> the modifier flags it is one with (swallowed, so
        # the app in front never sees them).
        self._transform_keys: dict[int, set[int]] = {}
        # keycode -> whether its key-down was queued, for swallowed keys awaiting key-up.
        self._swallowed: dict[int, bool] = {}
        self._button_held = ""  # the talk button while it is down (Mouse_Back)
        self._moved: float | None = None  # when the key being read moved
        self._latest = 0.0  # the last such moment
        self._known_on = 0.0  # when the tap was last seen to be on

    @property
    def tap_error(self) -> str | None:
        return self._tap_error

    @property
    def tap_listen_only(self) -> bool:
        """True when macOS refused an active tap, so Space and shortcuts reach the app too."""
        return self._tap_listen_only

    @property
    def tap_state(self) -> str:
        """working | partly (heard, not kept from the app) | off | unknown (not started)."""

        if self._tap_thread is None:
            return "unknown"
        if self._tap is None or self._tap_deaf or self._turned_off_at_once:
            return "off"
        if not self._tap_thread.is_alive():
            return "off"
        return "partly" if self._tap_listen_only else "working"

    @property
    def _turned_off_at_once(self) -> bool:
        """Without Input Monitoring macOS makes a listening tap all the same and turns it off (seen
        on 26.5), so having one proves nothing. Once may be chance; twice in a row is a no."""

        return self._never_on > 1

    @property
    def running(self) -> bool:
        """The keys are heard. The listener itself lives on without: it is waiting for macOS to
        allow it."""
        return super().running and self.tap_state in {"working", "partly"}

    @property
    def talk_button_reaches_apps(self) -> bool:
        return self._tap_listen_only

    def set_talk_button(self, button: str | None) -> None:
        super().set_talk_button(button)
        self._remake = True  # the tap asks macOS for mouse buttons only when one talks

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

    def set_pause_key(self, key: str | None) -> None:
        """The letter that pauses, or goes on, with Control and Command; None: none."""

        self._pause_letter = key

    def set_agent_key(self, key: str | None) -> None:
        """The letter that goes to a waiting agent, with Control and Command; None: none."""

        self._agent_letter = key

    def _deaf(self, when: float) -> list[HotkeyAction]:
        # An earlier dictation shown for as long as the keys are down: nobody will hear them go up.
        left = self._chord.leave()
        return [*super()._deaf(when), *([HotkeyAction(left, when)] if left else [])]

    def set_panel_key(self, key: str | None) -> None:
        """The key that, with Control and Command, opens the panel over any app (panel.py)."""

        shortcuts = {typed: what for typed, what in self._shortcuts.items() if what != "panel"}
        if key:
            shortcuts[key] = "panel"
        self._shortcuts = shortcuts  # whole: the tap's thread reads it as a key is pressed

    def _interrupt(self) -> None:
        if self._tap_run_loop is not None:
            import Quartz

            Quartz.CFRunLoopStop(self._tap_run_loop)
        self._events.put(None)

    def run_forever(self) -> None:
        self._tap_ready.clear()
        self._tap_thread = threading.Thread(target=self._run_tap, daemon=True)
        self._tap_thread.start()
        self._tap_ready.wait(timeout=5)
        if self._tap_error:
            LOG.warning("The talk key is off for now: %s", self._tap_error)
        while not self._stop.is_set():
            try:
                event = self._events.get(timeout=self._until_tick())
            except queue.Empty:
                event = None
            self._take(event)
            if self._tap_thread and not self._tap_thread.is_alive():
                LOG.warning("Hold hotkey event tap stopped")
                return
            self._tick()

    def _take(self, event: KeyEvent | str | None) -> None:
        """What the tap thread queued: a key's move, or a command by its name."""

        if event == _RELEASE_UNKNOWN:
            with self._lock:
                actions = self.machine.release_unknown(time.monotonic())
            self._emit(actions)
        elif isinstance(event, str):
            self._emit([HotkeyAction(event, time.monotonic())])
        elif event is not None:
            late = time.monotonic() - event.when
            if late >= LATE_SECONDS and event.kind == KEY_PRESS and self._talks(event):
                LOG.warning("The talk key was heard %.1f s late: this Mac is very busy", late)
            self._handle_event(event)

    def _talks(self, event: KeyEvent) -> bool:
        names = {event.key, f"keycode:{event.keycode}"}
        return bool(names & (self._hold_tokens | {self.machine.talk_button}))

    def _on_event(self, event_type: int, keycode: int, flags: int, autorepeat: bool) -> bool:
        """Queue a tap event; return True when the event must be swallowed.

        Runs on the tap thread for every key event system-wide: no locks, no blocking.
        """

        if keycode == _GLOBE_KEYCODE and event_type in (_KEY_DOWN, _KEY_UP):
            # Fn's twin Globe key event: hidden with fn, never queued (fn itself drives
            # dictation through its flags-changed events).
            return self._swallows_fn()
        if self._chord.down and not flags & _SHORTCUT_FLAGS:
            self._command(self._chord.let_go())  # and now what is pasted is ⌘V, nothing else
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
                if keycode == self._cancel_keycode and self._chord.down:
                    self._command(self._chord.leave())
                    self._swallowed[keycode] = False
                    return True
                if keycode == self._cancel_keycode and self.recording and self.resting():
                    return False  # paused, the user is busy in the app: Esc is its own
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
                    and self.commanding()
                ):
                    # Command Mode is listening, begun by a press or from the menu: Esc cancels it.
                    self._swallowed[keycode] = False
                    self._events.put(command_key.CANCEL)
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
                option = _DIGITS.get(keycode, 0)
                if (
                    option
                    and not autorepeat
                    and not flags & _SHORTCUT_FLAGS
                    and not self.recording
                    and option <= self.offers()
                    # In the middle of typing, a digit is part of that.
                    and time.monotonic() - self._typed_at >= TYPING_SECONDS
                ):
                    # One of the answers a coding agent's question offers.
                    self._swallowed[keycode] = False
                    self._events.put(f"answer_{option}")
                    return True
                if (
                    not autorepeat
                    and keycode == self._cancel_keycode
                    and not flags & _SHORTCUT_FLAGS
                    and self.held_up()
                ):
                    # A dictation the pill asks where to paste: Esc leaves it in History. The app
                    # gets the Esc too, since the user may be in the middle of something there.
                    self._events.put("leave_held")
                if (
                    not autorepeat
                    and keycode == self._cancel_keycode
                    and not flags & _SHORTCUT_FLAGS
                    and self.reading()
                ):
                    # Something is being read aloud: Esc stops it, and only it.
                    self._swallowed[keycode] = False
                    self._events.put("read_stop")
                    return True
                if (
                    keycode in _RETURN_KEYCODES
                    and not autorepeat
                    and not flags & _SHORTCUT_FLAGS & ~_SHIFT_FLAG
                    and not self._tap_listen_only  # the app would get it too
                    and self.returns()
                    # In the middle of typing, or of picking from a list, it is part of that.
                    and self._moment() - self._app_typed_at >= TYPING_SECONDS
                ):
                    # Ends the hands-free dictation and sends it; with Shift it is only pasted.
                    self._swallowed[keycode] = False
                    self._events.put("finish_paste" if flags & _SHIFT_FLAG else "finish_send")
                    return True
                if (
                    keycode == _TAB_KEYCODE
                    and not autorepeat
                    and not flags & _SHORTCUT_FLAGS & ~_SHIFT_FLAG
                    and not self._tap_listen_only  # the app would get it too
                    and self.cued()
                    # In the middle of typing it is part of that, as Return is.
                    and self._moment() - self._app_typed_at >= TYPING_SECONDS
                ):
                    # To the next of the mode's cue words, or back to the one before.
                    self._swallowed[keycode] = False
                    self._events.put("cue_back" if flags & _SHIFT_FLAG else "cue_next")
                    return True
                if (
                    not autorepeat
                    and keycode in _CHOICE_KEYCODES
                    and not flags & _SHORTCUT_FLAGS
                    and self.choice_up()
                ):
                    # "Which one?" on the pill: the digit answers it, and isn't typed.
                    self._swallowed[keycode] = False
                    self._events.put(_CHOICE_KEYCODES[keycode])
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
                        if command in {PASTE_LAST, FORWARD}:
                            command = self._chord.press(forward=command == FORWARD)
                        self._command(command)
                    return True
                chord = keycode in {self._lock_keycode, self._note_keycode}
                if not autorepeat and chord and self._hold_is_down(flags):
                    # Fn+Space and Fn+N: the Space or N is Talkies', not the focused app's.
                    self._swallowed[keycode] = True
                    self._queue(KEY_PRESS, keycode)
                    return True
            if autorepeat:
                self._app_typed_at = self._moment()
                return False
            kind = KEY_PRESS
        elif event_type == _KEY_UP:
            kind = KEY_RELEASE
        elif event_type == _FLAGS_CHANGED:
            kind = flags_changed_kind(keycode, flags, keycode in self._down_modifiers)
            if kind == KEY_PRESS:
                self._let_go_unheard(flags)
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
        if event_type == _KEY_DOWN and not (keycode == _TAB_KEYCODE and flags & _COMMAND_FLAG):
            self._app_typed_at = self._typed_at  # ⌘Tab only changes the app
        return False

    def _command(self, command: str) -> None:
        if command:
            self._events.put(command)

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

        if self._button_held:
            return True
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

    def _let_go_unheard(self, flags: int) -> None:
        """Shift let go of while macOS told the tap nothing (a password field) is not held as the
        talk key goes down: a dictation must not be taken for a correction."""

        for keycode in [*self._down_modifiers]:
            shared = _MODIFIER_GENERIC_FLAGS.get(keycode, 0)
            if shared and not flags & shared and mac_key_name(keycode) in self.machine.correct_keys:
                self._down_modifiers.discard(keycode)
                self._queue(KEY_RELEASE, keycode)

    def _queue(self, kind: str, keycode: int) -> None:
        name, when = mac_key_name(keycode), self._moment()
        if kind == KEY_PRESS:
            self._down_tokens.update((name, f"keycode:{keycode}"))
            if keycode not in _MODIFIER_GENERIC_FLAGS:
                self._typed_at = when
        else:
            self._down_tokens.difference_update((name, f"keycode:{keycode}"))
        self._events.put(KeyEvent(kind, name, when, keycode))

    def _moment(self) -> float:
        """When the key moved that is being read, or now for what no event told."""
        return time.monotonic() if self._moved is None else self._moved

    def _reading(self, stamp: int) -> None:
        """The event about to be read moved a key at ``stamp``. On a busy Mac that can be a while
        ago, and a hold read in one go with its release would pass for a tap."""

        now = time.monotonic()
        moved = mac_keys.moment(stamp, now)
        # Never before what was already queued (a release found by asking has the time it was
        # found), or a press could seem to come before the one it follows.
        self._moved = self._latest = max(moved, min(self._latest, now))

    def _on_button(self, event_type: int, number: int) -> bool:
        """Queue the talk button's press or release; True when the app must not see it (a
        browser would go back). Every other button is the app's alone."""

        name = self.machine.talk_button
        if event_type == _BUTTON_UP and self._button_held:
            if number != _BUTTON_NUMBERS[self._button_held]:
                return False
            name, self._button_held = self._button_held, ""
            self._events.put(KeyEvent(KEY_RELEASE, name, self._moment()))
            return True
        if event_type != _BUTTON_DOWN or name is None or number != _BUTTON_NUMBERS[name]:
            return False
        if self._capture_state == "waiting":
            return False
        self._button_held = name
        self._events.put(KeyEvent(KEY_PRESS, name, self._moment()))
        return True

    # ---- keys let go unheard ------------------------------------------------------------

    def _held(self) -> set[int]:
        """The keys whose release Talkies is waiting for, as keycodes (tap thread)."""

        held = {
            code
            for token in self._hold_tokens & self._down_tokens
            if (code := _token_keycode(token)) is not None
        }
        held.update(code for code, queued in self._swallowed.items() if queued)
        if self.shortcuts.active or self._chord.down:
            held.update(self._down_modifiers)
        if self._button_held:
            held.add(_BUTTON_CODE + _BUTTON_NUMBERS[self._button_held])
        return held

    def _is_down(self, code: int) -> bool | None:
        assert self._keys is not None
        if code >= _BUTTON_CODE:
            return self._keys.button(code - _BUTTON_CODE)
        return self._keys.down(code)

    def _let_go(self, codes: set[int]) -> None:
        for code in codes:
            LOG.warning("A key was let go without the event tap hearing of it: released now")
            if code >= _BUTTON_CODE:
                name, self._button_held = self._button_held, ""
                self._events.put(KeyEvent(KEY_RELEASE, name, time.monotonic()))
                continue
            self._down_modifiers.discard(code)
            self._swallowed.pop(code, None)
            self._queue(KEY_RELEASE, code)
        if codes and not self._down_modifiers & _SHORTCUT_KEYCODES:
            self._command(self._chord.let_go())

    def _after_gap(self) -> None:
        """The tap was off for a moment, and whatever moved then went unheard."""

        if self._watch is None or self._keys is None:
            return
        if self._chord.down and not any(self._keys.down(code) for code in _SHORTCUT_KEYCODES):
            # Let go in that moment, or nobody can say: nothing is pasted that wasn't seen chosen.
            self._command(self._chord.leave())
        held = self._held()
        for code in self._down_modifiers - held:  # nothing hangs on these: just keep them true
            if self._keys.down(code) is False:
                self._down_modifiers.discard(code)
                self._queue(KEY_RELEASE, code)
        if not held:
            self._press_unheard()
            return
        gone, unsure = self._watch.after_gap(held)
        self._let_go(gone)
        if unsure:
            # Nobody can say whether it is still held. Forget it here too, so the next press is a
            # press; its recording goes on hands-free (HoldKeyStateMachine.release_unknown).
            LOG.warning("The event tap was off while a key was held: going on hands-free")
            self._events.put(_RELEASE_UNKNOWN)
            for code in unsure:
                self._down_modifiers.discard(code)
                if code >= _BUTTON_CODE:
                    self._button_held = ""
                else:
                    self._down_tokens -= {mac_key_name(code), f"keycode:{code}"}

    def _press_unheard(self) -> None:
        """The talk key went down while the tap was off and is still held: it is pressed now. Not
        with another modifier down beside it, which makes it a shortcut's."""

        assert self._keys is not None
        codes = {_token_keycode(token) for token in self._hold_tokens}
        others = set(_MODIFIER_GENERIC_FLAGS) - codes
        if (
            self._capture_state == "waiting"
            or None in codes
            or not all(self._keys.down(code) for code in codes)
            or any(self._keys.down(code) for code in others)
        ):
            return
        LOG.info("The talk key was pressed while the event tap was off: heard now")
        for code in codes:
            if code in _MODIFIER_GENERIC_FLAGS:
                self._down_modifiers.add(code)
            self._queue(KEY_PRESS, code)

    def _shortcut_command(self, keycode: int, flags: int) -> str | None:
        """The command a key with ⌃⌘ is for, or None when the key is the app's. With Shift too,
        only what steps forward again, once the shortcut is held (stepback.Chord)."""

        if self._chord.down and flags & _SHORTCUT_FLAGS == _FORWARD_FLAGS:
            letter = keylayout.current.letter(keycode) or ""
            return FORWARD if self._shortcuts.get(letter) == PASTE_LAST else None
        if flags & _SHORTCUT_FLAGS != _CONTROL_FLAG | _COMMAND_FLAG:
            return None
        # Read again for the next press: the layout may have been switched since the last one.
        keylayout.current.prepare()
        letter = keylayout.current.letter(keycode) or ""
        if letter and letter == self._pause_letter:
            return "toggle_pause" if self.pausable() else None
        if letter and letter == self._agent_letter:
            return NEXT_AGENT if self.agents_wait() else None
        return self._shortcuts.get(letter)

    def _as_copy(self, keycode: int, flags: int) -> int:
        """The flags ⌘C goes to the app with, pressed while the talk key is held and copies go
        into the dictation (while_talking.py): without the talk key's own. Fn+⌘C or ⌥⌘C is
        another shortcut, or none. Every other key is as it was pressed."""

        if not (flags & _COMMAND_FLAG and self.recording and self.copying()):
            return flags
        plain = flags
        others = 0  # the modifiers held beside it, which the user means
        for code in self._down_modifiers:
            generic = _MODIFIER_GENERIC_FLAGS.get(code, 0)
            if {mac_key_name(code), f"keycode:{code}"} & self._hold_tokens:
                plain &= ~(_MODIFIER_FLAG_BITS.get(code, 0) | generic)
            else:
                others |= generic
        plain |= others & flags
        only = plain & _SHORTCUT_FLAGS == _COMMAND_FLAG
        return plain if only and keylayout.current.letter(keycode) == "c" else flags

    # ---- the tap itself ------------------------------------------------------------

    def _run_tap(self) -> None:
        try:
            import Quartz
        except ImportError:
            self._tap_error = "PyObjC (Quartz) is not installed"
            self._tap_ready.set()
            return
        self._keys = mac_keys.RealKeys(
            Quartz, shared=_MODIFIER_GENERIC_FLAGS, sides=_MODIFIER_FLAG_BITS
        )
        self._watch = HoldWatch(self._is_down)
        self._silence = mac_keys.SilentTap(self._keys.modifiers_moved)
        self._tap_run_loop = Quartz.CFRunLoopGetCurrent()
        served = False  # a tap was there before this one, and only a moment has gone unheard
        while not self._stop.is_set():
            self._remake = False
            control = mac_keys.control_access()
            if control != self._allowed:
                self._weakest = 0
            self._allowed = control
            self._tap = self._make_tap(Quartz)
            self._tap_ready.set()
            if self._tap is None:
                # Wait for a grant. Creating an unallowed tap can itself show a system prompt.
                served = False
                self._stop.wait(self.RETRY_SECONDS)
                continue
            source = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            Quartz.CFRunLoopAddSource(self._tap_run_loop, source, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(self._tap, True)
            self._known_on = time.monotonic()
            if served:
                self._after_gap()
            served = True
            try:
                self._look_after(Quartz)
            finally:
                Quartz.CFRunLoopRemoveSource(
                    self._tap_run_loop, source, Quartz.kCFRunLoopCommonModes
                )
                Quartz.CFMachPortInvalidate(self._tap)
                self._tap = None
            if self._turned_off_at_once:
                served = False
                self._tap_error = self._refusal()
                self._stop.wait(self.RETRY_SECONDS)

    def _look_after(self, quartz: Any) -> None:
        """Serve the tap until it has to be made again, or the listener stops."""

        asked = time.monotonic()
        found_on = False
        while not self._stop.is_set() and not self._remake:
            quartz.CFRunLoopRunInMode(quartz.kCFRunLoopDefaultMode, self.LOOK_SECONDS, False)
            if not quartz.CGEventTapIsEnabled(self._tap):
                quartz.CGEventTapEnable(self._tap, True)
                if not quartz.CGEventTapIsEnabled(self._tap):
                    self._never_on = 0 if found_on else self._never_on + 1
                    if not self._turned_off_at_once:
                        self._log_off("macOS turned the key event tap off: making it again")
                    elif self._never_on == 2:  # said once: this can go on until it is allowed
                        LOG.warning(
                            "macOS turns the key event tap off as soon as it is made (Input "
                            "Monitoring?): trying again every %.0f s",
                            self.RETRY_SECONDS,
                        )
                    return
                self._log_off("macOS had turned the key event tap off: on again")
                self._after_gap()
            if not found_on:
                found_on = True
                if self._turned_off_at_once:
                    LOG.info("macOS leaves the key event tap on now")
                    self._tap_error = None
                self._never_on = 0
            self._known_on = time.monotonic()
            self._let_go(self._watch.look(self._held()))
            self._check_hearing(quartz)
            now = time.monotonic()
            if now - asked >= self.RETRY_SECONDS:
                asked = now
                if self._better_tap_allowed() and not self._held():
                    LOG.info("What macOS allows Talkies changed: making the key event tap again")
                    self._weakest = 0
                    return

    def _log_off(self, what: str) -> None:
        """Keys pressed in that time weren't heard, unless _after_gap found them still down."""

        now = time.monotonic()
        LOG.warning("%s, after at most %.1f s", what, now - self._known_on)
        self._known_on = now

    def _better_tap_allowed(self) -> bool:
        """What Talkies may control has changed since the tap was made (an active tap whose
        leave is taken away can hold up every key), or an active one is allowed and macOS gave
        only a listening one."""

        control = mac_keys.control_access()
        if control != self._allowed:
            return True
        return self._tap_listen_only and control == "granted" and not self._weakest

    def _check_hearing(self, quartz: Any) -> None:
        """Notice a tap that hears nothing (macOS 27.3's limited grant, or a tap gone stale):
        make it again, each time a kind that asks less of macOS, and say so meanwhile."""

        watching = mac_keys.in_front(quartz.CGSessionCopyCurrentDictionary())
        if not self._silence.deaf(watching=watching):
            return
        if not self._tap_deaf:
            LOG.warning("Keys are moving and the event tap hears none of them")
        self._tap_deaf = True
        self._tap_error = (
            "macOS isn't sending Talkies any key presses. In System Settings → Privacy & "
            "Security, let Talkies control every app, not only chosen ones"
        )
        self._silence = mac_keys.SilentTap(self._keys.modifiers_moved)
        if self._weakest < len(_TAPS) - 1:
            self._weakest += 1
            self._remake = True
        else:
            self._tell(self._tap_error)

    def _make_tap(self, quartz: Any) -> Any:
        """The strongest key event tap macOS allows, or None with tap_error saying what to do."""

        control = mac_keys.control_access() == "granted"
        listening = control or mac_keys.listening_access()
        if not listening:
            self._tap_error = (
                f"Allow Input Monitoring for {_permission_subject()} in System Settings → "
                "Privacy & Security to use the talk key."
            )
            return None

        def callback(_proxy, event_type, event, _refcon):
            if event_type in (_TAP_DISABLED_BY_TIMEOUT, _TAP_DISABLED_BY_USER_INPUT):
                if self._tap is not None:
                    quartz.CGEventTapEnable(self._tap, True)
                    late = event_type == _TAP_DISABLED_BY_TIMEOUT
                    self._log_off(
                        "macOS had turned the key event tap off"
                        + (", as Talkies didn't answer in time" if late else "")
                        + ": on again"
                    )
                    try:
                        self._after_gap()
                    except Exception:
                        LOG.exception("Could not read which keys are held")
                return event
            try:
                self._hear()
                self._reading(quartz.CGEventGetTimestamp(event))
                # Our own Command+V paste must reach the app untouched.
                if (
                    quartz.CGEventGetIntegerValueField(event, _TAP_FIELD_SOURCE_PID)
                    == self._own_pid
                ):
                    return event
                if event_type in (_BUTTON_DOWN, _BUTTON_UP):
                    number = quartz.CGEventGetIntegerValueField(
                        event, quartz.kCGMouseEventButtonNumber
                    )
                    return None if self._on_button(int(event_type), int(number)) else event
                keycode = quartz.CGEventGetIntegerValueField(event, quartz.kCGKeyboardEventKeycode)
                autorepeat = bool(
                    quartz.CGEventGetIntegerValueField(event, quartz.kCGKeyboardEventAutorepeat)
                )
                flags = int(quartz.CGEventGetFlags(event))
                swallow = self._on_event(int(event_type), int(keycode), flags, autorepeat)
                if not swallow and event_type in (_KEY_DOWN, _KEY_UP):
                    plain = self._as_copy(int(keycode), flags)
                    if plain != flags:
                        quartz.CGEventSetFlags(event, plain)
            except Exception:
                LOG.exception("Could not read a key event")
                return event
            finally:
                self._moved = None
            return None if swallow else event

        mask = (
            quartz.CGEventMaskBit(_KEY_DOWN)
            | quartz.CGEventMaskBit(_KEY_UP)
            | quartz.CGEventMaskBit(_FLAGS_CHANGED)
        )
        if self.machine.talk_button is not None:
            mask |= quartz.CGEventMaskBit(_BUTTON_DOWN) | quartz.CGEventMaskBit(_BUTTON_UP)
        for level, option in _TAPS[self._weakest :]:
            listen_only = option == "ListenOnly"
            if not listen_only and not control:
                continue
            tap = quartz.CGEventTapCreate(
                getattr(quartz, f"kCG{level}EventTap"),
                quartz.kCGHeadInsertEventTap,
                getattr(quartz, f"kCGEventTapOption{option}"),
                mask,
                callback,
                None,
            )
            if tap is None:
                continue
            if control and listen_only and not self._tap_listen_only:
                LOG.warning(
                    "macOS refused an active key event tap (Accessibility permission?); "
                    "only listening, so Fn+Space and Fn+N also type a space or an n"
                )
            if not (listen_only and self._turned_off_at_once):
                LOG.info("Key event tap at the %s level%s", level, ", listening" * listen_only)
            self._tap_listen_only = listen_only
            if not self._tap_deaf and not self._turned_off_at_once:
                self._tap_error = None
            return tap
        self._tap_error = self._refusal()
        return None

    @staticmethod
    def _refusal() -> str:
        return (
            f"macOS refused the key event tap. Allow Input Monitoring for {_permission_subject()} "
            "in System Settings → Privacy & Security"
        )

    def _hear(self) -> None:
        if self._silence is not None:
            self._silence.heard()
        if self._tap_deaf:
            self._tap_deaf, self._tap_error = False, None
            self._tell("")


# The taps to try, best first. The HID-level tap sees the Fn/Globe key before macOS acts on it, so
# swallowing a lone Fn there keeps the "Press 🌐 key to" action (the emoji picker by default) from
# firing. A session tap is too late for that: the picker opens even when the event is dropped. An
# active tap ("Default") needs Accessibility; one that only listens needs Input Monitoring.
_TAPS = (("HID", "Default"), ("Session", "Default"), ("Session", "ListenOnly"))
LATE_SECONDS = 0.5  # a talk key heard this long after it moved is worth a line in the log
_RELEASE_UNKNOWN = "release_unknown"  # queued by the tap thread for the listener's
_BUTTON_CODE = 1000  # mouse buttons among keycodes: this plus the button's number


def _token_keycode(token: str) -> int | None:
    """A binding part's keycode: "Fn" is 63, "keycode:50" 50."""

    if token.startswith("keycode:"):
        return int(token.removeprefix("keycode:"))
    return _key_keycode(token)


def _permission_subject() -> str:
    """What System Settings lists: Talkies when its app started it, else the resolved Python that
    runs the daemon."""

    import sys

    runs = os.path.realpath(sys.executable)
    return "Talkies" if os.environ.get("TALKIES_APP_BUNDLE") or ".app/" in runs else runs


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
    """Report (and optionally request) the privacy permissions Talkies needs. Input Monitoring is
    what macOS said when this process began; mac_keys.permission_state knows better."""

    try:
        import ApplicationServices
        import Quartz
    except ImportError:
        return {"accessibility": False, "input_monitoring": False}
    if prompt:
        options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        ApplicationServices.AXIsProcessTrustedWithOptions(options)
        input_monitoring = bool(Quartz.CGPreflightListenEventAccess())
        if not input_monitoring:
            input_monitoring = bool(Quartz.CGRequestListenEventAccess())
    else:
        input_monitoring = bool(Quartz.CGPreflightListenEventAccess())
    # Leave to control only chosen apps (macOS 27.3) counts as none: the keys Talkies posts are
    # dropped, and a paste taken for done would be words lost.
    accessibility = mac_keys.control_access(ApplicationServices) == "granted"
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


def write_clipboard(text: str, *, temporary: bool = False) -> bool:
    """Copy ``text``. ``temporary``: only there to be pasted, so clipboard managers are asked to
    leave it out and it is not offered to the user's other devices (macos_pasteboard)."""

    if temporary:
        return macos_pasteboard.put_temporary(text)
    with macos_pasteboard.own():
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
