from __future__ import annotations

import logging
import os
import queue
import re
import selectors
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Literal

LOG = logging.getLogger(__name__)

# Told each command the keys give. False means it was refused (a start with no speech model, or
# beside a meeting), so the keys forget the recording they took it to have begun.
HotkeyCallback = Callable[[str], bool | None]

KEY_PRESS = "press"
KEY_RELEASE = "release"
DEFAULT_HOLD_KEY = "Control_R"
DEFAULT_DOUBLE_TAP_SECONDS = 0.35
DEFAULT_START_DELAY_SECONDS = 0.12
DEFAULT_TAP_MAX_SECONDS = 0.25
DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS = 0.2
# With no key held there is nothing to time: a listener wakes this rarely (a key wakes it at
# once), instead of 50 times a second all day.
IDLE_POLL_SECONDS = 0.5

_EVENT_RE = re.compile(r"EVENT type \d+ \((KeyPress|KeyRelease)\)")
_DETAIL_RE = re.compile(r"detail:\s+(\d+)")
_XMODMAP_RE = re.compile(r"keycode\s+(\d+)\s+=\s+(.+)")
_KEYCODE_BINDING_RE = re.compile(r"keycode:(\d+)\Z")
# X11 keysym names; digits too ("1"), which the Mac names its number keys.
_KEYSYM_BINDING_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]*\Z")
MAX_BINDING_PARTS = 5

# behavior.correct_key: the modifier that turns the talk key to correcting the last dictation.
CORRECT_KEYS = {"shift": "Shift", "control": "Control", "alt": "Alt", "super": "Super"}
# behavior.talk_button: a mouse's side buttons, by the names Talkies' key events use.
TALK_BUTTONS = {"back": "Mouse_Back", "forward": "Mouse_Forward"}

CaptureState = Literal["idle", "waiting", "captured", "timeout"]
_BEGINS_A_RECORDING = frozenset({"start", "record_note", "correct"})
_ENDS_A_RECORDING = frozenset({"stop", "cancel", "hands_free", "drop_correct"})
# A correction waits a little longer than a dictation: Shift and the talk key can be the first two
# keys of another program's shortcut.
CORRECT_DELAY_SECONDS = 0.2

_MODIFIER_KEYS = {
    "Shift_L",
    "Shift_R",
    "Control_L",
    "Control_R",
    "Alt_L",
    "Alt_R",
    "Meta_L",
    "Meta_R",
    "Super_L",
    "Super_R",
    "Hyper_L",
    "Hyper_R",
    "ISO_Level3_Shift",
    "Mode_switch",
    "Caps_Lock",
    "Fn",
}

_RECOMMENDED_KEYS = (
    "F23",
    "F24",
    "Hyper_L",
    "Hyper_R",
    "XF86Assistant",
    "XF86Copilot",
    "XF86LaunchA",
    "XF86LaunchB",
    "XF86Tools",
    "Super_R",
    "Meta_R",
    "Alt_R",
    "Control_R",
    "Menu",
)

_OBSERVED_RECOMMENDATION_KEYS = {
    "F23",
    "F24",
    "Hyper_L",
    "Hyper_R",
    "XF86Assistant",
    "XF86Copilot",
}

_BARE_OBSERVED_RECOMMENDATION_KEYS = {
    "Hyper_L",
    "Hyper_R",
}


@dataclass(frozen=True, slots=True)
class KeyEvent:
    kind: str
    key: str
    when: float
    keycode: int | None = None


@dataclass(frozen=True, slots=True)
class HotkeyAction:
    command: str
    when: float  # when the keys gave it, whatever kept it waiting since
    hands_free: bool = False  # a start that is locked from its first moment


@dataclass(frozen=True, slots=True)
class HotkeyBinding:
    value: str
    parts: tuple[str, ...]

    @property
    def is_chord(self) -> bool:
        return len(self.parts) > 1


def normalize_binding(binding: str) -> str:
    parts = _parse_binding_parts(binding)
    return "+".join(parts)


def validate_binding(binding: str) -> bool:
    try:
        _parse_binding_parts(binding)
    except ValueError:
        return False
    return True


def parse_binding(binding: str) -> HotkeyBinding:
    parts = _parse_binding_parts(binding)
    return HotkeyBinding("+".join(parts), parts)


def recommended_hold_binding(keymap: dict[int, tuple[str, ...]] | None = None) -> str:
    mapping = resolve_keymap() if keymap is None else keymap
    available = {name for names in mapping.values() for name in names}
    for name in _RECOMMENDED_KEYS:
        if name in available:
            return name
    return DEFAULT_HOLD_KEY


def recommendation(keymap: dict[int, tuple[str, ...]] | None = None) -> str:
    return recommended_hold_binding(keymap)


def _parse_binding_parts(binding: str) -> tuple[str, ...]:
    parts = tuple(part.strip() for part in binding.split("+"))
    if not parts:
        raise ValueError("Hotkey binding cannot be empty")
    if len(parts) > MAX_BINDING_PARTS:
        raise ValueError("Hotkey binding has too many parts")
    seen: set[str] = set()
    for part in parts:
        if not part:
            raise ValueError("Hotkey binding cannot contain empty parts")
        if part in seen:
            raise ValueError(f"Duplicate hotkey binding part: {part}")
        seen.add(part)
        match = _KEYCODE_BINDING_RE.match(part)
        if match:
            if int(match.group(1)) <= 0:
                raise ValueError(f"Invalid keycode binding part: {part}")
            continue
        if not _KEYSYM_BINDING_RE.match(part):
            raise ValueError(f"Invalid hotkey binding part: {part}")
    return parts


# Transform shortcuts (see ShortcutMachine) name modifiers either side: "Control" is either
# Control key. The Mac's Command keys are Super, its Option keys Alt, as in MAC_KEY_NAMES.
GENERIC_MODIFIERS: dict[str, tuple[str, ...]] = {
    "Control": ("Control_L", "Control_R"),
    "Alt": ("Alt_L", "Alt_R"),
    "Shift": ("Shift_L", "Shift_R"),
    "Super": ("Super_L", "Super_R", "Meta_L", "Meta_R"),
}
_SIDED_MODIFIERS = {side: name for name, sides in GENERIC_MODIFIERS.items() for side in sides}
# What people type for a modifier, in any case.
_MODIFIER_ALIASES = {
    "ctrl": "Control",
    "control": "Control",
    "alt": "Alt",
    "option": "Alt",
    "opt": "Alt",
    "shift": "Shift",
    "super": "Super",
    "cmd": "Super",
    "command": "Super",
    "meta": "Super",
    "win": "Super",
}
# A shortcut of one key with no modifier must be one no one types with.
_LONE_KEY = re.compile(r"(F\d{1,2}|XF86\w+|Pause|Menu|Help)\Z")
# A tap shorter than this rewrites the selection; held longer, Talkies listens.
SHORTCUT_HOLD_SECONDS = 0.3


TALK_KEY_TAKEN = "That's the talk key"
_SHORTCUT_PART_RE = re.compile(r"(keycode:[1-9]\d*|[A-Za-z0-9][A-Za-z0-9_]*)\Z")


def _shortcut_tokens(binding: str) -> tuple[str, ...]:
    """A shortcut's parts: the hold key's key names, and digits ("Control+Alt+1") too."""

    parts = tuple(part.strip() for part in str(binding).split("+"))
    if len(parts) > MAX_BINDING_PARTS:
        raise ValueError("Hotkey binding has too many parts")
    for part in parts:
        if not _SHORTCUT_PART_RE.match(part):
            raise ValueError(f"Invalid hotkey binding part: {part or '(empty)'}")
    if len(set(parts)) != len(parts):
        raise ValueError("Hotkey binding repeats a key")
    return parts


def check_shortcut(
    binding: str,
    *,
    hold_key: str = "",
    taken: dict[str, str] | None = None,
    known: Callable[[str], bool] | None = None,
) -> str:
    """A transform's shortcut, normalised ("ctrl+alt+G" -> "Control+Alt+g"), or ValueError.

    Modifiers first, either side ("Control", "Alt", "Shift", "Super"), then one other key. A
    key alone must be a function key. It may not be the talk key, use the talk key's own key,
    or be a shortcut in ``taken`` (name -> binding). ``known`` says whether this computer can
    listen for a key (the Mac knows a fixed set).
    """

    parts = list(_shortcut_tokens(binding))
    modifiers: list[str] = []
    keys: list[str] = []
    for part in parts:
        generic = _MODIFIER_ALIASES.get(part.casefold()) or _SIDED_MODIFIERS.get(part)
        if generic:
            if generic not in modifiers:
                modifiers.append(generic)
        elif part in _MODIFIER_KEYS:
            raise ValueError(f"{part} can't be part of a transform's shortcut")
        else:
            keys.append(part.lower() if len(part) == 1 else part)
    if len(keys) != 1:
        raise ValueError("A shortcut is modifiers and one other key, such as Control+Alt+G")
    key = keys[0]
    if not modifiers and not _LONE_KEY.match(key):
        raise ValueError("Add a modifier (Control, Alt, Shift or Super) to that key")
    if known is not None and not known(key):
        raise ValueError(f"Talkies can't listen for {key} here")
    order = list(GENERIC_MODIFIERS)
    value = "+".join([*sorted(modifiers, key=order.index), key])
    if hold_key:
        hold = _parse_binding_parts(hold_key)
        if key in hold or value == normalize_binding(hold_key):
            raise ValueError(TALK_KEY_TAKEN)
    for name, other in (taken or {}).items():
        try:
            same = _shortcut_parts(other) == _shortcut_parts(value)
        except ValueError:
            continue
        if same:
            raise ValueError(f"{name} already has that shortcut")
    return value


def _shortcut_parts(binding: str) -> tuple[frozenset[str], str]:
    """A shortcut as (its modifiers, either side, and its key): how two are compared."""

    modifiers: set[str] = set()
    keys: list[str] = []
    for part in _shortcut_tokens(binding):
        generic = _MODIFIER_ALIASES.get(part.casefold()) or _SIDED_MODIFIERS.get(part)
        if generic:
            modifiers.add(generic)
        else:
            keys.append(part.lower() if len(part) == 1 else part)
    if len(keys) != 1:
        raise ValueError("A shortcut is modifiers and one other key")
    return frozenset(modifiers), keys[0]


class ShortcutMachine:
    """Transforms' shortcuts: a tap rewrites the selection, a hold dictates and then rewrites.

    Fed the same key events as the hold key (any backend: the Mac's event tap, X11's xinput,
    evdev), it emits "transform_tap:<name>" when a shortcut is let go within
    SHORTCUT_HOLD_SECONDS, "transform_start:<name>" once it has been held that long, and
    "transform_stop:<name>" when it is let go after that. A shortcut is its modifiers (either
    side) and one key, completed by pressing that key with exactly those modifiers down.
    """

    def __init__(
        self,
        shortcuts: dict[str, str] | None = None,
        *,
        hold_seconds: float = SHORTCUT_HOLD_SECONDS,
    ) -> None:
        self.hold_seconds = hold_seconds
        self._shortcuts: dict[tuple[frozenset[str], str], str] = {}
        self._down: set[str] = set()
        self._active: str | None = None
        self._key = ""
        self._mods: frozenset[str] = frozenset()
        self._since = 0.0
        self._started = False
        self._spent = False
        self.set_shortcuts(shortcuts or {})

    @property
    def recording(self) -> bool:
        """A shortcut is held and Talkies is listening for it."""
        return self._active is not None and self._started and not self._spent

    @property
    def active(self) -> bool:
        return self._active is not None

    @property
    def active_name(self) -> str:
        return self._active or ""

    def key_names(self) -> set[str]:
        """Every key name the shortcuts need to see: their keys and each side of their
        modifiers (a listener that names only the keys it needs, as evdev's does)."""

        names: set[str] = set()
        for mods, key in self._shortcuts:
            names.add(key)
            for modifier in mods:
                names.update(GENERIC_MODIFIERS.get(modifier, ()))
        return names

    @property
    def shortcuts(self) -> dict[str, str]:
        return {
            name: "+".join([*sorted(mods), key]) for (mods, key), name in self._shortcuts.items()
        }

    def set_shortcuts(self, shortcuts: dict[str, str]) -> None:
        parsed: dict[tuple[frozenset[str], str], str] = {}
        for name, binding in shortcuts.items():
            try:
                parsed[_shortcut_parts(binding)] = name
            except ValueError:
                LOG.warning("Transform %s has a shortcut Talkies can't read: %s", name, binding)
        # A shortcut held right now carries on to its release (its keys are kept in _key and
        # _mods), so changing the shortcuts mid-hold can't leave a dictation running.
        self._shortcuts = parsed

    def cancel(self) -> None:
        """The held shortcut's release does nothing (Esc cancelled what it started)."""
        if self._active is not None:
            self._spent = True

    def forget_keys(self) -> None:
        """Nothing is held any more, as far as anyone can tell."""
        self._down.clear()
        self._active = None
        self._started = self._spent = False

    def feed(self, event: KeyEvent) -> list[HotkeyAction]:
        actions = self.tick(event.when)
        tokens = {event.key}
        if event.keycode is not None:
            tokens.add(f"keycode:{event.keycode}")
        if event.kind == KEY_PRESS:
            self._down |= tokens
            if self._active is None:
                name = self._completed(tokens)
                if name is not None:
                    self._active, self._since = name, event.when
                    self._key = next(iter(tokens & self._keys_of(name)), event.key)
                    self._mods = self._modifiers_down()
                    self._started = self._spent = False
        elif event.kind == KEY_RELEASE:
            self._down -= tokens
            if self._active is not None and not self._held():
                actions.extend(self._end(event.when))
        return actions

    def tick(self, when: float | None = None) -> list[HotkeyAction]:
        current = time.monotonic() if when is None else when
        if (
            self._active is not None
            and not self._started
            and not self._spent
            and current - self._since >= self.hold_seconds
        ):
            self._started = True
            return [HotkeyAction(f"transform_start:{self._active}", current)]
        return []

    def _keys_of(self, name: str) -> set[str]:
        return {key for (_mods, key), saved in self._shortcuts.items() if saved == name}

    def _modifiers_down(self) -> frozenset[str]:
        down = {
            generic
            for generic, sides in GENERIC_MODIFIERS.items()
            if any(side in self._down for side in sides)
        }
        if "Fn" in self._down:
            down.add("Fn")  # held, it makes another shortcut: Fn+Control+G is not Control+G
        return frozenset(down)

    def _completed(self, pressed: set[str]) -> str | None:
        modifiers = self._modifiers_down()
        for (mods, key), name in self._shortcuts.items():
            if key in pressed and mods == modifiers:
                return name
        return None

    def _held(self) -> bool:
        return self._key in self._down and self._mods <= self._modifiers_down()

    def _end(self, when: float) -> list[HotkeyAction]:
        name, started, spent = self._active, self._started, self._spent
        self._active = None
        self._started = self._spent = False
        if spent or name is None:
            return []
        return [HotkeyAction(f"transform_{'stop' if started else 'tap'}:{name}", when)]


class HoldKeyStateMachine:
    """Turn a solo hold key into start/stop actions without stealing modifier shortcuts.

    Optional keys mirror Wispr Flow on macOS: ``lock_key`` pressed while the hold key is down
    switches to hands-free (locked) recording, and ``cancel_key`` pressed while recording emits
    "cancel". ``note_key`` pressed while the hold key is down emits "record_note": a voice note,
    which keeps recording until the hold key is pressed again (or the note key, while the hold
    key is still down). ``talk_button``, a mouse's side button (TALK_BUTTONS), does all the hold
    key does, beside it: either may be held, and letting go means letting go of both.
    ``correct_key``, a modifier's name in GENERIC_MODIFIERS, held as the hold key goes down (or
    pressed before the recording begins) emits "correct": what is said then corrects the last
    dictation. Any other key pressed meanwhile was a shortcut for another program, and
    "drop_correct" drops it. All default to None, which keeps the plain hold/double-tap behaviour.
    """

    def __init__(
        self,
        hold_key: str = DEFAULT_HOLD_KEY,
        *,
        double_tap_seconds: float = DEFAULT_DOUBLE_TAP_SECONDS,
        start_delay_seconds: float = DEFAULT_START_DELAY_SECONDS,
        tap_max_seconds: float = DEFAULT_TAP_MAX_SECONDS,
        lock_key: str | None = None,
        cancel_key: str | None = None,
        note_key: str | None = None,
        talk_button: str | None = None,
        correct_key: str | None = None,
    ) -> None:
        self.hold_key = normalize_binding(hold_key)
        self._binding = parse_binding(hold_key)
        self.talk_button = talk_button
        self._button_down = False
        self.lock_key = lock_key
        self.cancel_key = cancel_key
        self.note_key = note_key
        self.correct_key = correct_key
        self._correct_down: set[str] = set()  # the sides of it that are down
        self._correct = False  # this press of the hold key is for a correction
        self.double_tap_seconds = double_tap_seconds
        self.start_delay_seconds = start_delay_seconds
        self.tap_max_seconds = tap_max_seconds
        self._binding_down_parts: set[str] = set()
        self._hold_down = False
        self._pending_start = False
        self._started_by_hold = False
        self._locked = False
        self._note_held = False  # a note started by this press of the hold key
        self._modified = False
        self._press_time = 0.0
        self._last_tap_time: float | None = None
        self.presses = 0  # of the hold key, since it was started: setup lights its keycap
        self._since: float | None = None  # when the keys began the recording going on
        self._in_doubt = False  # hands-free only because a release may have gone unheard

    @property
    def held(self) -> bool:
        """The hold key is down now, whether or not it records anything."""
        return self._hold_down

    @property
    def locked(self) -> bool:
        return self._locked

    @property
    def recording(self) -> bool:
        return self._started_by_hold or self._locked

    def set_hold_key(self, hold_key: str) -> None:
        self.hold_key = normalize_binding(hold_key)
        self._binding = parse_binding(hold_key)
        self.forget_keys()
        self._reset_recording()

    def set_talk_button(self, button: str | None) -> None:
        if button != self.talk_button:
            self.talk_button = button
            self.forget_keys()
            self._reset_recording()

    @property
    def correct_keys(self) -> frozenset[str]:
        """Each side of the correction's modifier, but for one that is the hold key's own."""
        sides = GENERIC_MODIFIERS.get(self.correct_key or "", ())
        return frozenset(sides) - set(self._binding.parts)

    @property
    def correcting(self) -> bool:
        """What is said now corrects the last dictation."""
        return self._correct and self._started_by_hold

    def forget_keys(self) -> None:
        """Nothing is held any more, as far as anyone can tell."""
        self._correct_down.clear()
        self._binding_down_parts.clear()
        self._button_down = False
        self._hold_down = False

    @property
    def holding(self) -> bool:
        """Whether the hold key, or a part of it, is down as far as the keys have said."""
        return bool(self._binding_down_parts)

    @property
    def holds_modifier(self) -> bool:
        """Whether a modifier of the hold key is down (or a key known only by its number, which
        may be one): what is pressed for the user now would be pressed together with it."""
        return any(
            _is_modifier(part) or part.startswith("keycode:") for part in self._binding_down_parts
        )

    @property
    def waiting(self) -> bool:
        """A press is waiting for the start delay, so tick() has something to do."""
        return self._pending_start

    def feed(self, event: KeyEvent) -> list[HotkeyAction]:
        actions = self.tick(event.when)
        if event.kind == KEY_PRESS:
            actions.extend(self._press(event))
        elif event.kind == KEY_RELEASE:
            actions.extend(self._release(event))
        return actions

    def tick(self, when: float | None = None) -> list[HotkeyAction]:
        current = time.monotonic() if when is None else when
        elapsed = round(current - self._press_time, 6)
        if (
            self._pending_start
            and self._hold_down
            and not self._modified
            and elapsed >= (CORRECT_DELAY_SECONDS if self._correct else self.start_delay_seconds)
        ):
            self._pending_start = False
            self._started_by_hold = True
            self._last_tap_time = None
            return [self._begin("correct" if self._correct else "start", current)]
        return []

    def _press(self, event: KeyEvent) -> list[HotkeyAction]:
        self._in_doubt = False
        if event.key in self.correct_keys:
            self._correct_down.add(event.key)
            if self._pending_start or self.correcting:
                self._correct = True
                return []
        elif (
            self._correct_down
            and event.key != self.talk_button
            and not self._matching_binding_parts(event)
        ):
            self._correct_down.clear()  # it was held for a capital letter, not for a correction
        if self.talk_button is not None and event.key == self.talk_button:
            self._button_down = True
            return self._press_hold(event.when)  # nothing when the key is already held
        matches = self._matching_binding_parts(event)
        if matches:
            was_active = self._binding_is_down()
            self._binding_down_parts.update(matches)
            if not was_active and self._binding_is_down():
                return self._press_hold(event.when)
            return []
        if self.note_key is not None and event.key == self.note_key and self._hold_down:
            return self._note_from_hold(event.when)
        if self.lock_key is not None and event.key == self.lock_key and self._hold_down:
            return self._lock_from_hold(event.when)
        if self.cancel_key is not None and event.key == self.cancel_key and self.recording:
            return self._cancel(event.when)
        if self.correcting:
            return self.drop_correct(event.when)
        if self._binding_is_down() or self._hold_down:
            self._modified = True
            self._pending_start = False
        if self._binding.value == event.key:
            return self._press_hold(event.when)
        return []

    def _press_hold(self, when: float) -> list[HotkeyAction]:
        if self._hold_down:
            return []
        self.presses += 1
        if self._locked:
            self._locked = False
            self._last_tap_time = None
            return [HotkeyAction("stop", when)]
        self._correct = bool(self._correct_down)
        if (
            self._last_tap_time is not None
            and when - self._last_tap_time <= self.double_tap_seconds
            and not self._correct
        ):
            self._hold_down = True
            self._modified = False
            self._pending_start = False
            self._locked = True
            self._last_tap_time = None
            return [self._begin("start", when)]
        self._hold_down = True
        self._modified = False
        self._pending_start = True
        self._press_time = when
        return []

    def _lock_from_hold(self, when: float) -> list[HotkeyAction]:
        """Hold key + lock key: keep recording after the hold key is released."""
        if self._locked or self.correcting:
            return []
        self._locked = True
        self._last_tap_time = None
        if self._started_by_hold:
            # Already recording: tell the daemon the recording is now hands-free.
            self._started_by_hold = False
            return [HotkeyAction("hands_free", when)]
        self._pending_start = False
        return [self._begin("start", when)]

    def _note_from_hold(self, when: float) -> list[HotkeyAction]:
        """Hold key + note key: record a voice note, hands-free like the lock key.

        A dictation the hold key already started becomes the note (the daemon turns it into
        one), so holding the hold key a moment before the note key loses nothing. Pressing
        the note key again before the hold key is let go stops the note.
        """
        if self.correcting:
            return []
        if self._note_held:
            self._reset_recording()
            self._modified = True  # the hold key's release is not a tap
            return [HotkeyAction("stop", when)]
        self._pending_start = False
        self._started_by_hold = False
        self._locked = True
        self._note_held = True
        self._last_tap_time = None
        return [self._begin("record_note", when)]

    def _begin(self, command: str, when: float) -> HotkeyAction:
        self._since = when
        return HotkeyAction(command, when, hands_free=self._locked)

    def _cancel(self, when: float) -> list[HotkeyAction]:
        self._reset_recording()
        if self._hold_down:
            # The hold key's release must not count as a tap or stop anything.
            self._modified = True
        return [HotkeyAction("cancel", when)]

    def drop_correct(self, when: float) -> list[HotkeyAction]:
        """Another program's shortcut after all: nothing said so far is a correction."""
        if not self.correcting:
            return []
        self._reset_recording()
        self._modified = True
        return [HotkeyAction("drop_correct", when)]

    def _release(self, event: KeyEvent) -> list[HotkeyAction]:
        self._correct_down.discard(event.key)
        if self._pending_start and event.key in self.correct_keys and not self._correct_down:
            self._correct = False  # on its way up from a capital letter as the talk key went down
        if self.talk_button is not None and event.key == self.talk_button:
            self._button_down = False
            if self._in_doubt:
                return self._held_after_all(event.when)
            return [] if self._binding_is_down() else self._release_hold(event.when)
        matches = self._matching_binding_parts(event)
        if matches and self._in_doubt:
            return self._held_after_all(event.when)
        if matches:
            was_active = self._binding_is_down()
            self._binding_down_parts.difference_update(matches)
            if was_active and not self._binding_is_down() and not self._button_down:
                return self._release_hold(event.when)
            return []
        return []

    def release_unknown(self, when: float) -> list[HotkeyAction]:
        """The hold key may have been let go unheard (the listener was cut off for a moment, and
        the system can't say). Its recording goes on hands-free: nothing said is lost, the pill
        says so, and the next press ends it. If the key was held all along, letting go of it is
        the next thing heard, and that ends the recording as it always does."""

        held = self._hold_down
        self.forget_keys()  # even after a press that ended a recording, or the next is a repeat
        if not held:
            return []
        self._note_held = False
        if self._correct and not self._locked:
            # A few words, never hands-free: what was said so far is the correction.
            began = self._started_by_hold
            self._reset_recording()
            return [HotkeyAction("stop", when)] if began else []
        self._in_doubt = not self._locked
        if self._pending_start:
            self._pending_start = False
            self._locked = True
            return [self._begin("start", when)]
        if self._started_by_hold:
            self._started_by_hold = False
            self._locked = True
            return [HotkeyAction("hands_free", when)]
        self._in_doubt = False
        return []

    def _held_after_all(self, when: float) -> list[HotkeyAction]:
        """The release release_unknown() thought might be lost."""

        self._reset_recording()
        return [HotkeyAction("stop", when)]

    def _release_hold(self, when: float) -> list[HotkeyAction]:
        if not self._hold_down:
            return []
        self._hold_down = False
        self._note_held = False
        was_pending = self._pending_start
        self._pending_start = False
        if self._locked:
            return []
        # A first tap may outlast the start delay but still be a tap. Stop its
        # short capture and let the second press lock hands-free as usual.
        tap = not self._modified and when - self._press_time <= self.tap_max_seconds
        tap = tap and not self._correct
        self._last_tap_time = when if tap and (was_pending or self._started_by_hold) else None
        if self._started_by_hold:
            self._started_by_hold = False
            return [HotkeyAction("stop", when)]
        return []

    def _matching_binding_parts(self, event: KeyEvent) -> set[str]:
        event_tokens = {event.key}
        if event.keycode is not None:
            event_tokens.add(f"keycode:{event.keycode}")
        return set(self._binding.parts).intersection(event_tokens)

    def _binding_is_down(self) -> bool:
        return set(self._binding.parts).issubset(self._binding_down_parts)

    def yield_to_shortcut(self) -> None:
        """A transform's shortcut began while the hold key is down: no dictation starts from
        this press (one already started carries on)."""
        if self._pending_start:
            self._pending_start = False
            self._modified = True

    def reset(self) -> None:
        """Forget the current recording after something other than the keys ended it.

        A held hold key's release must not then count as a tap, and the next press starts a
        fresh recording instead of stopping one that no longer exists.
        """
        self._reset_recording()
        if self._hold_down:
            self._modified = True

    def refused(self, when: float) -> None:
        """The recording the keys began at ``when`` never started (the service said no).

        Without this a refused hands-free start left the machine locked: the next press only
        "stopped" a recording that didn't exist, and nothing said into it was kept. The answer
        can come late, so a newer recording, or a press under way, is left alone.
        """
        if self.recording and self._since == when:
            self.reset()

    def _reset_recording(self) -> None:
        self._pending_start = False
        self._started_by_hold = False
        self._locked = False
        self._note_held = False
        self._last_tap_time = None
        self._in_doubt = False


class HotkeyListener:
    """Turn a stream of key events into hotkey actions and dashboard key captures.

    Subclasses supply the platform event source by implementing run_forever(), which feeds
    events to _handle_event() and calls _tick() at least every poll_seconds.
    """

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
        talk_button: str | None = None,
        correct_key: str | None = None,
    ) -> None:
        self.callback = callback
        self.hold_key = hold_key
        self.poll_seconds = poll_seconds
        self.capture_modifier_debounce_seconds = capture_modifier_debounce_seconds
        self.machine = HoldKeyStateMachine(
            hold_key,
            lock_key=lock_key,
            cancel_key=cancel_key,
            note_key=note_key,
            talk_button=TALK_BUTTONS.get(talk_button or ""),
            correct_key=CORRECT_KEYS.get(correct_key or ""),
        )
        self.shortcuts = ShortcutMachine()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._keymap: dict[int, tuple[str, ...]] = {}
        self._pressed: dict[str, KeyEvent] = {}
        self._capture_state: CaptureState = "idle"
        self._capture_binding: str | None = None
        self._capture_deadline = 0.0
        self._capture_events: list[KeyEvent] = []
        self._pending_capture_binding: str | None = None
        self._pending_capture_deadline = 0.0
        self._observed_recommendation: str | None = None
        # What the keys said, waiting to be done: the service can take seconds over one (it
        # waits for a transcription), and the keys must be heard and timed meanwhile.
        self._actions: queue.SimpleQueue[HotkeyAction | None] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        self.current: HotkeyAction | None = None  # the one being done, for the callback
        self._began = False  # the keys began the recording going on, and it was not refused
        # The daemon's: told, in words for the user, that the keys can no longer be heard.
        self.trouble: Callable[[str], None] | None = None
        self._told = ""
        # Whether a coding agent's question is up, which Esc declines on the Mac (questions.py).
        self.question_up: Callable[[], bool] = lambda: False
        # How many options it has to choose from: that many digits are its answers (Mac).
        self.offers: Callable[[], int] = lambda: 0
        # Whether a coding agent waits, so that the key that goes there is Talkies' (Mac).
        self.agents_wait: Callable[[], bool] = lambda: False
        # Whether a dictation waits on the pill to be pasted, which Esc leaves in History (Mac).
        self.held_up: Callable[[], bool] = lambda: False
        # Whether what is being recorded can be paused, so that the pause key is Talkies' (Mac);
        # and whether it is paused: the user is busy elsewhere, and Esc is the app's.
        self.pausable: Callable[[], bool] = lambda: False
        self.resting: Callable[[], bool] = lambda: False
        # Whether Return ends the dictation being recorded, and isn't the app's (Mac).
        self.returns: Callable[[], bool] = lambda: False
        # Whether a mode's cue words are up, which Tab goes through (cues.py; the Mac only).
        self.cued: Callable[[], bool] = lambda: False
        # Whether two places wait to be chosen between on the pill, which 1 and 2 do (Mac).
        self.choice_up: Callable[[], bool] = lambda: False
        # Whether something is being read aloud, which Esc stops (Mac).
        self.reading: Callable[[], bool] = lambda: False
        # Whether Command Mode is listening, which Esc cancels (command_key.py; the Mac only).
        self.commanding: Callable[[], bool] = lambda: False
        # Whether what is copied now goes into the dictation (while_talking.py).
        self.copying: Callable[[], bool] = lambda: False

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def waiting(self) -> bool:
        """The keys have said something the service hasn't been told yet."""
        return not self._actions.empty()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._actions = actions = queue.SimpleQueue()
        self._worker = threading.Thread(
            target=self._work, args=(actions,), name="talkies-keys", daemon=True
        )
        self._worker.start()
        self._thread = threading.Thread(
            target=self._listen_until_stopped, args=(actions,), daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._interrupt()
        if self._thread:
            self._thread.join(timeout=1)

    def _listen_until_stopped(self, actions: queue.SimpleQueue[HotkeyAction | None]) -> None:
        try:
            self.run_forever()
        finally:
            try:
                self._emit(self._deaf(time.monotonic()))
            finally:
                actions.put(None)  # the worker does what is left, then ends

    def _deaf(self, when: float) -> list[HotkeyAction]:
        """No more keys will be heard, so a held key's release never will be either: end its
        recording now, with every word so far. Hands-free ones go on, as they would anyway."""

        with self._lock:
            actions = []
            if self.shortcuts.recording:
                actions.append(HotkeyAction(f"transform_stop:{self.shortcuts.active_name}", when))
            if self.machine.recording and not self.machine.locked:
                actions.append(HotkeyAction("stop", when))
                self.machine.reset()
            self.shortcuts.forget_keys()
            self.machine.forget_keys()
        return actions

    def _tell(self, trouble: str) -> None:
        """Let the user know once that the keys aren't heard; "" when they are again."""

        if trouble and trouble != self._told and self.trouble is not None:
            # On its own thread: showing it can take a moment, and this one serves the keys.
            threading.Thread(target=self.trouble, args=(trouble,), daemon=True).start()
        self._told = trouble

    def _interrupt(self) -> None:
        """Wake run_forever() so it notices the stop request."""

    def run_forever(self) -> None:
        raise NotImplementedError

    def set_hold_key(self, binding: str) -> None:
        normalized = normalize_binding(binding)
        with self._lock:
            self.hold_key = normalized
            self.machine.set_hold_key(normalized)

    def set_talk_button(self, button: str | None) -> None:
        """The mouse button that also talks: "back", "forward", or anything else for none."""
        with self._lock:
            self.machine.set_talk_button(TALK_BUTTONS.get(button or ""))

    def set_correct_key(self, key: str | None) -> None:
        """The modifier that makes the talk key correct the last dictation (CORRECT_KEYS)."""
        with self._lock:
            self.machine.correct_key = CORRECT_KEYS.get(key or "")
            self.machine.forget_keys()

    @property
    def talk_button_reaches_apps(self) -> bool:
        """The app in front gets the button's own meaning too (a browser goes back)."""
        return False

    def set_shortcuts(self, shortcuts: dict[str, str]) -> None:
        """Transform name -> shortcut: the ones to react to from now on."""
        with self._lock:
            self.shortcuts.set_shortcuts(shortcuts)

    @property
    def recording(self) -> bool:
        """The keys started a recording that is still going (the hold key or a shortcut)."""
        return self.machine.recording or self.shortcuts.recording

    def reset_recording(self) -> None:
        """Sync the hold-key state after a recording ended without the keys (overlay, CLI)."""
        with self._lock:
            self._began = False
            self.machine.reset()
            self.shortcuts.cancel()

    def wait_for_release(self) -> None:
        """Return once no modifier used as the talk key is down. On Linux a simulated Ctrl+V
        would be pressed together with it, or let go of it for the recording it holds."""

        while self.running and self.machine.holds_modifier:
            time.sleep(self.poll_seconds)

    def begin_capture(self, timeout_seconds: float = 8) -> dict[str, str]:
        with self._lock:
            self._capture_state = "waiting"
            self._capture_binding = None
            self._capture_deadline = time.monotonic() + timeout_seconds
            self._capture_events.clear()
            self._pending_capture_binding = None
            self._pending_capture_deadline = 0.0
            self._pressed.clear()
            self.machine.set_hold_key(self.hold_key)
            return self.capture_status()

    def capture_status(self) -> dict[str, str]:
        with self._lock:
            now = time.monotonic()
            self._expire_capture(now)
            self._finalize_pending_capture(now)
            status = {"state": self._capture_state}
            if self._capture_binding:
                status["binding"] = self._capture_binding
            return status

    def recommendation(self) -> str:
        with self._lock:
            if self._observed_recommendation:
                return self._observed_recommendation
            return recommended_hold_binding(self._keymap)

    def _until_tick(self) -> float:
        """How long to wait for a key before the next _tick(): a moment while a press or a key
        capture is timed, longer when only another key can change anything."""

        timing = self.machine.waiting or self.shortcuts.active or self._capture_state == "waiting"
        return self.poll_seconds if timing else max(self.poll_seconds, IDLE_POLL_SECONDS)

    def _tick(self) -> None:
        with self._lock:
            now = time.monotonic()
            self._expire_capture(now)
            self._finalize_pending_capture(now)
            if self._capture_state == "waiting":
                return
            actions = self.machine.tick() + self.shortcuts.tick()
        self._emit(actions)

    def _handle_event(self, event: KeyEvent) -> None:
        actions: list[HotkeyAction] = []
        with self._lock:
            self._track_pressed(event)
            self._observe_recommendation(event)
            if self._capture_state == "waiting":
                self._handle_capture_event(event)
                return
            actions, taken = self._feed_shortcuts(event)
            if not taken:
                actions += self.machine.feed(event)
        self._emit(actions)

    def _feed_shortcuts(self, event: KeyEvent) -> tuple[list[HotkeyAction], bool]:
        """Transform shortcuts first: Esc while one listens cancels it; a shortcut beginning
        keeps the hold key from starting a dictation. The actions, and whether the event was
        the shortcuts' (else the hold key's machine sees it as before)."""

        actions = self.shortcuts.tick(event.when)
        if self.machine.recording and not self.shortcuts.active and not self.machine.correcting:
            # Dictating with the talk key: its keys are the talk key's until it ends.
            return actions, False
        cancel = self.machine.cancel_key
        active = self.shortcuts.active_name
        if (
            event.kind == KEY_PRESS
            and cancel is not None
            and event.key == cancel
            and self.shortcuts.recording
        ):
            # Its own action: the service cancels only a recording this shortcut started.
            self.shortcuts.cancel()
            return [*actions, HotkeyAction(f"transform_cancel:{active}", event.when)], True
        was_active = self.shortcuts.active
        actions += self.shortcuts.feed(event)
        if self.shortcuts.active and not was_active:
            # The key completing a shortcut is the shortcut's: with Control_R as the talk key,
            # Control+Space must not also be the talk key's hands-free chord.
            self.machine.yield_to_shortcut()
            return actions + self.machine.drop_correct(event.when), True
        if actions:
            # The shortcut's own release (or a tick's start) also goes to the hold machine,
            # whose own actions (the talk key let go meanwhile) still count.
            return actions + self.machine.feed(event), True
        return actions, False

    def _track_pressed(self, event: KeyEvent) -> None:
        token = _event_binding_token(event)
        if event.kind == KEY_PRESS:
            self._pressed[token] = event
        elif event.kind == KEY_RELEASE:
            self._pressed.pop(token, None)

    def _handle_capture_event(self, event: KeyEvent) -> None:
        now = event.when
        if self._expire_capture(now):
            return
        if self._pending_capture_binding:
            if self._finalize_pending_capture(now):
                return
            self._pending_capture_binding = None
            self._pending_capture_deadline = 0.0
            self._capture_events.clear()
        if event.kind == KEY_PRESS:
            if not any(_same_physical_key(event, previous) for previous in self._capture_events):
                self._capture_events.append(event)
            if not _is_modifier(event.key):
                self._finish_capture(_binding_from_events(self._capture_events, event))
        elif event.kind == KEY_RELEASE and self._capture_events:
            pressed_keys = {_event_binding_token(pressed) for pressed in self._capture_events}
            if _event_binding_token(event) in pressed_keys and all(
                _is_modifier(pressed.key) for pressed in self._capture_events
            ):
                self._pending_capture_binding = _event_binding_token(self._capture_events[0])
                self._pending_capture_deadline = now + self.capture_modifier_debounce_seconds

    def _expire_capture(self, now: float) -> bool:
        if self._capture_state == "waiting" and now >= self._capture_deadline:
            self._capture_state = "timeout"
            self._capture_binding = None
            self._capture_events.clear()
            self._pending_capture_binding = None
            self._pending_capture_deadline = 0.0
            self._pressed.clear()
            self.machine.set_hold_key(self.hold_key)
            return True
        return False

    def _finalize_pending_capture(self, now: float) -> bool:
        if (
            self._capture_state == "waiting"
            and self._pending_capture_binding
            and now >= self._pending_capture_deadline
        ):
            self._finish_capture(self._pending_capture_binding)
            self._pending_capture_binding = None
            self._pending_capture_deadline = 0.0
            return True
        return False

    def _finish_capture(self, binding: str) -> None:
        try:
            self._capture_binding = normalize_binding(binding)
        except ValueError:
            # A key Talkies can't name: the capture ends without one, the listener carries on.
            LOG.warning("Detected a key Talkies can't use: %s", binding)
            self._capture_state = "timeout"
            self._capture_binding = None
            self._capture_events.clear()
            self._pending_capture_binding = None
            self._pending_capture_deadline = 0.0
            return
        if _is_observed_recommendation_binding(self._capture_binding):
            self._observed_recommendation = self._capture_binding
        self._capture_state = "captured"
        self._capture_events.clear()
        self._pending_capture_binding = None
        self._pending_capture_deadline = 0.0

    def _observe_recommendation(self, event: KeyEvent) -> None:
        if self._observed_recommendation or event.kind != KEY_PRESS:
            return
        if event.key in _BARE_OBSERVED_RECOMMENDATION_KEYS:
            self._observed_recommendation = _event_binding_token(event)
        elif event.key in _OBSERVED_RECOMMENDATION_KEYS:
            modifiers = [
                pressed
                for token, pressed in self._pressed.items()
                if token != _event_binding_token(event) and _is_modifier(pressed.key)
            ]
            self._observed_recommendation = _binding_from_events([*modifiers, event], event)

    def _emit(self, actions: Iterable[HotkeyAction]) -> None:
        for action in actions:
            if self._worker is not None:
                self._actions.put(action)
            else:
                self._do(action)

    def _work(self, actions: queue.SimpleQueue[HotkeyAction | None]) -> None:
        """Do what the keys say, one thing at a time and in order, off the key thread."""

        while (action := actions.get()) is not None:
            self._do(action)

    def _do(self, action: HotkeyAction) -> None:
        if action.command in _ENDS_A_RECORDING and not self._began:
            # The release (or Esc) after a start that was refused, or after something else
            # ended the recording: a meeting it was refused beside must carry on.
            return
        begins = action.command in _BEGINS_A_RECORDING
        if begins:
            self._began = True
        self.current = action
        try:
            answer = self.callback(action.command)
        except Exception:
            LOG.exception("Hotkey callback failed for %s", action.command)
            answer = False
        finally:
            self.current = None
        if begins and answer is False:
            self._began = False
            with self._lock:
                self.machine.refused(action.when)
        elif action.command in {"stop", "cancel", "drop_correct"}:
            self._began = False


class XInputHotkeyListener(HotkeyListener):
    """Listen to X11 key events from xinput and call back with hotkey actions.

    xinput is started again if it ends by itself. The X server is asked beside it (x11_keys.py)
    whether a held key is still down, and for the mouse button that talks.
    """

    RETRY_SECONDS = (2.0, 30.0)  # before xinput is started again: the first wait, the longest
    # xinput lists the devices before it finds that another program has the keyboard, and ends.
    SETTLED_SECONDS = 0.3

    def __init__(
        self,
        callback: HotkeyCallback,
        *,
        hold_key: str = DEFAULT_HOLD_KEY,
        xinput_command: tuple[str, ...] = ("xinput", "test-xi2", "--root"),
        poll_seconds: float = 0.02,
        capture_modifier_debounce_seconds: float = DEFAULT_CAPTURE_MODIFIER_DEBOUNCE_SECONDS,
        talk_button: str | None = None,
        correct_key: str | None = None,
    ) -> None:
        super().__init__(
            callback,
            hold_key=hold_key,
            poll_seconds=poll_seconds,
            capture_modifier_debounce_seconds=capture_modifier_debounce_seconds,
            talk_button=talk_button,
            correct_key=correct_key,
        )
        self.xinput_command = xinput_command
        self._process: subprocess.Popen[bytes] | None = None
        self._hearing = False
        self._server: Any = None  # x11_keys.XKeys, on the listener's thread
        self._taken = ""  # the mouse button Talkies has asked the X server for

    @property
    def running(self) -> bool:
        return super().running and self._hearing

    def _interrupt(self) -> None:
        if self._process and self._process.poll() is None:
            self._process.terminate()

    def run_forever(self) -> None:
        wait, longest = self.RETRY_SECONDS
        while not self._stop.is_set():
            began = time.monotonic()
            # xinput's errors go to a file, read if it stops: a pipe nobody reads could fill.
            with tempfile.TemporaryFile() as errors:
                again = self._listen(errors)
            self._hearing = False
            if not again or self._stop.is_set():
                return
            self._emit(self._deaf(time.monotonic()))
            if time.monotonic() - began > longest:
                wait = self.RETRY_SECONDS[0]  # it had been working
            self._stop.wait(wait)
            wait = min(wait * 2, longest)

    def _listen(self, errors: Any) -> bool:
        """Until told to stop, or xinput ends. Whether it is worth starting again."""

        from .held_keys import HoldWatch
        from .x11_keys import XKeys

        keymap = resolve_keymap()
        with self._lock:
            self._keymap = keymap
            self._pressed.clear()
        if not _binding_found_in_keymap(self.hold_key, keymap):
            LOG.warning("Hold key %s was not found in the X11 keymap", self.hold_key)
        try:
            self._process = subprocess.Popen(
                self.xinput_command,
                stdout=subprocess.PIPE,
                stderr=errors,
                bufsize=0,
            )
        except FileNotFoundError:
            LOG.warning("xinput is not installed; hold hotkey listener is disabled")
            return False
        if self._process.stdout is None:
            return False
        self._server = XKeys.open()
        watch = HoldWatch(self._server.down) if self._server else None
        self._taken = ""
        selector = selectors.DefaultSelector()
        try:
            parser = XInputEventParser(keymap=keymap, include_unknown=True)
            selector.register(self._process.stdout, selectors.EVENT_READ)
            if self._server:
                selector.register(self._server, selectors.EVENT_READ)
            pending = b""
            spoke: float | None = None  # when xinput first wrote anything
            while not self._stop.is_set() and self._process.poll() is None:
                if spoke is not None and time.monotonic() - spoke >= self.SETTLED_SECONDS:
                    self._now_hearing()
                self._take_button()
                for key, _mask in selector.select(timeout=self._until_tick()):
                    if key.fileobj is self._server:
                        continue
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        break
                    if spoke is None:
                        spoke = time.monotonic()
                    pending += chunk
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        event = parser.feed_line(line.decode("utf-8", errors="replace"))
                        if event:
                            self._now_hearing()
                            self._handle_event(event)
                if self._server:
                    self._hear_button()
                    self._release_unheard(watch)
                self._tick()
        finally:
            selector.close()
            if self._server:
                self._server.close()
                self._server = None
            if self._process.poll() is None:
                self._process.terminate()
            code = self._process.wait(timeout=1)
            if not self._stop.is_set():
                self._tell(self._log_stopped(code, errors))
        return True

    def _now_hearing(self) -> None:
        if not self._hearing:
            self._hearing = True
            self._tell("")

    def _take_button(self) -> None:
        """Ask the X server for the mouse button that talks, once, when the setting changes."""

        from .x11_keys import BUTTON_NUMBERS

        wanted = self.machine.talk_button or ""
        if wanted == self._taken or not self._server:
            return
        self._taken = wanted
        if not self._server.take_button(BUTTON_NUMBERS.get(wanted, 0)):
            self._tell("Another program has the mouse button you chose to talk with")

    def _hear_button(self) -> None:
        for kind, _number in self._server.button_moves():
            if self._taken:
                self._handle_event(KeyEvent(kind, self._taken, time.monotonic()))

    def _release_unheard(self, watch: Any) -> None:
        """Let go of the keys the X server says are up, though xinput never said so (an app that
        grabs the keyboard hides their release)."""

        with self._lock:
            # The hold key also with nothing recording: its next press would count for nothing.
            machine = self.machine
            heeded = (
                machine.recording or machine.waiting or machine.holding or self.shortcuts.active
            )
            held = {
                event.keycode: event
                for event in self._pressed.values()
                if heeded and event.keycode is not None and event.key != self._taken
            }
        for keycode in watch.look(held):
            LOG.info("A key was let go without xinput hearing of it: released now")
            key = held[keycode].key
            self._handle_event(KeyEvent(KEY_RELEASE, key, time.monotonic(), keycode))

    def _log_stopped(self, code: int | None, errors: Any) -> str:
        """xinput stopped by itself: the keys no longer work, so say why, once for as long as it
        stays so. BadAccess is another program already listening to the whole screen (often
        another Talkies)."""

        errors.seek(0)
        said = errors.read().decode("utf-8", errors="replace").strip().splitlines()
        reason = said[0] if said else f"exit status {code}"
        hint = (
            " Another program is already listening to the keyboard this way, often another "
            "Talkies running for this display."
            if any("BadAccess" in line for line in said)
            else ""
        )
        words = hint.strip() or f"X11's key listener stopped ({reason}). Talkies is trying again."
        if words != self._told:
            LOG.warning(
                "The talk key and shortcuts stopped working: xinput ended (%s).%s", reason, hint
            )
        return words


def resolve_keymap() -> dict[int, tuple[str, ...]]:
    try:
        result = subprocess.run(
            ("xmodmap", "-pke"),
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return {}
    if result.returncode != 0:
        return {}
    return parse_xmodmap(result.stdout.splitlines())


def parse_xmodmap(lines: Iterable[str]) -> dict[int, tuple[str, ...]]:
    keymap: dict[int, tuple[str, ...]] = {}
    for line in lines:
        match = _XMODMAP_RE.match(line.strip())
        if not match:
            continue
        names = tuple(name for name in match.group(2).split() if name != "NoSymbol")
        if names:
            keymap[int(match.group(1))] = names
    return keymap


class XInputEventParser:
    def __init__(
        self,
        *,
        keymap: dict[int, tuple[str, ...]],
        clock: Callable[[], float] = time.monotonic,
        include_unknown: bool = False,
    ) -> None:
        self.keymap = keymap
        self.clock = clock
        self.include_unknown = include_unknown
        self._event_kind: str | None = None

    def feed_line(self, line: str) -> KeyEvent | None:
        event_match = _EVENT_RE.search(line)
        if event_match:
            self._event_kind = KEY_PRESS if event_match.group(1) == "KeyPress" else KEY_RELEASE
            return None
        if self._event_kind is None:
            return None
        detail_match = _DETAIL_RE.search(line)
        if not detail_match:
            return None
        kind = self._event_kind
        self._event_kind = None
        keycode = int(detail_match.group(1))
        names = self.keymap.get(keycode, ())
        if not names:
            if self.include_unknown:
                return KeyEvent(kind, f"keycode:{keycode}", self.clock(), keycode)
            return None
        return KeyEvent(kind, names[0], self.clock(), keycode)


def iter_xinput_events(
    lines: Iterable[str],
    *,
    keymap: dict[int, tuple[str, ...]],
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[KeyEvent]:
    parser = XInputEventParser(keymap=keymap, clock=clock)
    for line in lines:
        event = parser.feed_line(line)
        if event:
            yield event


def _binding_found_in_keymap(binding: str, keymap: dict[int, tuple[str, ...]]) -> bool:
    try:
        parsed = parse_binding(binding)
    except ValueError:
        return False
    available = {name for names in keymap.values() for name in names}
    available.update(f"keycode:{keycode}" for keycode in keymap)
    return all(part in available for part in parsed.parts)


def _event_binding_token(event: KeyEvent) -> str:
    if event.key.startswith("keycode:"):
        return event.key
    return event.key


def _same_physical_key(left: KeyEvent, right: KeyEvent) -> bool:
    if left.keycode is not None and right.keycode is not None:
        return left.keycode == right.keycode
    return left.key == right.key


def _is_modifier(key: str) -> bool:
    return key in _MODIFIER_KEYS


def _is_observed_recommendation_binding(binding: str) -> bool:
    try:
        parsed = parse_binding(binding)
    except ValueError:
        return False
    return any(part in _OBSERVED_RECOMMENDATION_KEYS for part in parsed.parts)


def _binding_from_events(events: Iterable[KeyEvent], base_event: KeyEvent) -> str:
    base_token = _event_binding_token(base_event)
    modifiers: list[str] = []
    for event in events:
        token = _event_binding_token(event)
        if token == base_token or not _is_modifier(event.key):
            continue
        if token not in modifiers:
            modifiers.append(token)
    return "+".join([*modifiers, base_token])
