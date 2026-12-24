"""A made-up Mac for the talk key's tests: a keyboard, its event taps, and what the user allows.

It stands in for PyObjC's Quartz and ApplicationServices, so the real event tap code runs with no
real keyboard, on any computer. Moving a key changes the hardware's state at once, as macOS keeps
it, and reaches a tap only if that tap is on, isn't deaf and is served by its run loop.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import deque
from types import ModuleType

FN, OPTION_R, SPACE, ESCAPE, NOTE_N = 63, 61, 49, 53, 45
GENERIC = {54: 0x100000, 55: 0x100000, 56: 0x20000, 60: 0x20000, 58: 0x80000, 61: 0x80000}
GENERIC |= {59: 0x40000, 62: 0x40000, 63: 0x800000}
SIDE = {59: 0x1, 56: 0x2, 60: 0x4, 55: 0x8, 54: 0x10, 58: 0x20, 61: 0x40, 62: 0x2000, 63: 0}
KEY_DOWN, KEY_UP, FLAGS_CHANGED, BUTTON_DOWN, BUTTON_UP = 10, 11, 12, 25, 26
BY_TIMEOUT = 0xFFFFFFFE


class Tap:
    def __init__(self, level: str, option: str, mask: int, callback) -> None:
        self.level, self.option, self.mask, self.callback = level, option, mask, callback
        self.enabled = False
        self.was_on = False
        self.gone = False


class FakeMac:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.accessibility = True
        self.input_monitoring = True
        self.every_app = True  # False: macOS 27.3's Choose Apps
        self.has_every_app_question = False  # 27.3 and later
        self.shows_fn = True  # whether the hardware state admits to a held fn
        self.deaf_levels: set[tuple[str, str]] = set()
        self.stays_off = False  # a tap turned off can't be turned on again
        # Without Input Monitoring a listening tap is made all the same, and off a moment later
        # (macOS 26.5). False: it is refused.
        self.makes_it_all_the_same = False
        self.down: set[int] = set()
        self.buttons: set[int] = set()
        self.moves = 0
        self.taps: list[Tap] = []
        self.made: list[tuple[str, str]] = []
        self.to_app: list[tuple[int, int]] = []  # (event type, keycode or button)
        self.flags_to_app: list[int] = []  # and the modifiers it is given with
        self.waiting: deque = deque()
        self.arrived = threading.Condition(self.lock)
        self.session = {"kCGSSessionOnConsoleKey": True}
        self.asked: list[str] = []
        self.busy_until = 0.0  # no program gets to run before this
        self.stamp_unit = 1e-9  # what macOS counts an event's time in, in seconds

    # ---- the user --------------------------------------------------------------------------

    def key(self, code: int, down: bool) -> None:
        with self.lock:
            (self.down.add if down else self.down.discard)(code)
            if code in GENERIC:
                self.moves += 1
                self._send({"type": FLAGS_CHANGED, "code": code, "flags": self.flags()})
            else:
                kind = KEY_DOWN if down else KEY_UP
                self._send({"type": kind, "code": code, "flags": self.flags()})

    def press(self, code: int) -> None:
        self.key(code, True)

    def release(self, code: int) -> None:
        self.key(code, False)

    def button(self, number: int, down: bool) -> None:
        with self.lock:
            (self.buttons.add if down else self.buttons.discard)(number)
            kind = BUTTON_DOWN if down else BUTTON_UP
            self._send({"type": kind, "button": number, "flags": self.flags()})

    def tap_off(self, *, tells: bool = True) -> None:
        """macOS switches the tap off; ``tells``: with the event that says so."""

        with self.lock:
            for tap in self.live():
                tap.enabled = False
                if tells:
                    self.waiting.append((tap, {"type": BY_TIMEOUT}))
            self.arrived.notify_all()

    def busy(self, seconds: float) -> None:
        """The computer has no time for Talkies: what the user does waits to be read."""
        self.busy_until = time.monotonic() + seconds

    # ---- macOS -----------------------------------------------------------------------------

    def flags(self) -> int:
        return sum({GENERIC[code] for code in self.down if code in GENERIC}) | sum(
            SIDE[code] for code in self.down if code in SIDE
        )

    def live(self) -> list[Tap]:
        return [tap for tap in self.taps if not tap.gone]

    def _send(self, event: dict) -> None:
        number = event.get("code", event.get("button", 0))
        event["stamp"] = int(time.monotonic() / self.stamp_unit)
        for tap in self.live():
            heard = tap.enabled and tap.mask & (1 << event["type"])
            if heard and (tap.level, tap.option) not in self.deaf_levels:
                self.waiting.append((tap, event))
                self.arrived.notify_all()
                return
        self.to_app.append((event["type"], number))
        self.flags_to_app.append(event.get("flags", 0))

    def allows(self, option: str) -> bool:
        return self.accessibility if option == "Default" else self.input_monitoring

    def makes(self, option: str) -> bool:
        return self.allows(option) or (option == "ListenOnly" and self.makes_it_all_the_same)

    def serve(self, seconds: float) -> None:
        """One turn of the run loop: what has come in, or a wait for it."""

        with self.lock:
            if not self.waiting:
                self.arrived.wait(seconds)
        while (left := self.busy_until - time.monotonic()) > 0:
            time.sleep(left)
        with self.lock:
            if self.makes_it_all_the_same:
                for tap in self.live():
                    tap.enabled = tap.enabled and self.allows(tap.option)
            batch, self.waiting = list(self.waiting), deque()
        for tap, event in batch:
            if tap.gone:
                continue
            passed = tap.callback(None, event["type"], event, None)
            if passed is not None and event["type"] != BY_TIMEOUT:
                with self.lock:
                    self.to_app.append((event["type"], event.get("code", event.get("button", 0))))
                    self.flags_to_app.append(event.get("flags", 0))

    # ---- the two frameworks ------------------------------------------------------------------

    def quartz(self) -> ModuleType:
        mac, module = self, ModuleType("Quartz")

        def create(level, _place, option, mask, callback, _refcon):
            with mac.lock:
                mac.made.append((level, option))
                if not mac.makes(option):
                    return None
                tap = Tap(level, option, mask, callback)
                mac.taps.append(tap)
                return tap

        def enable(tap, on) -> None:
            with mac.lock:
                tap.enabled = bool(on) and not (mac.stays_off and len(mac.taps) == 1 and on)
                if tap.was_on and not mac.allows(tap.option):
                    tap.enabled = False
                tap.was_on = tap.was_on or tap.enabled

        def invalidate(tap) -> None:
            with mac.lock:
                tap.gone, tap.enabled = True, False

        def flags_state(_state) -> int:
            with mac.lock:
                return mac.flags() & ~(0 if mac.shows_fn else GENERIC[FN])

        fields = {"pid": 41, "button": 3, "code": 9, "autorepeat": 8}
        names = {number: name for name, number in fields.items()}
        module.__dict__.update(
            kCGHIDEventTap="HID",
            kCGSessionEventTap="Session",
            kCGHeadInsertEventTap=0,
            kCGEventTapOptionDefault="Default",
            kCGEventTapOptionListenOnly="ListenOnly",
            kCGMouseEventButtonNumber=fields["button"],
            kCGKeyboardEventKeycode=fields["code"],
            kCGKeyboardEventAutorepeat=fields["autorepeat"],
            kCGEventSourceStateHIDSystemState=1,
            kCGEventFlagsChanged=FLAGS_CHANGED,
            kCFRunLoopCommonModes="common",
            kCFRunLoopDefaultMode="default",
            CGEventMaskBit=lambda kind: 1 << kind,
            CGEventTapCreate=create,
            CGEventTapEnable=enable,
            CGEventTapIsEnabled=lambda tap: tap.enabled,
            CFMachPortCreateRunLoopSource=lambda _a, tap, _o: tap,
            CFMachPortInvalidate=invalidate,
            CFRunLoopGetCurrent=lambda: "loop",
            CFRunLoopAddSource=lambda *_a: None,
            CFRunLoopRemoveSource=lambda *_a: None,
            CFRunLoopStop=lambda _loop: mac.wake(),
            CFRunLoopRunInMode=lambda _mode, seconds, _once: mac.serve(seconds),
            CGEventGetIntegerValueField=lambda event, field: event.get(names[field], 0),
            CGEventGetTimestamp=lambda event: event.get("stamp", 0),
            CGEventGetFlags=lambda event: event.get("flags", 0),
            CGEventSetFlags=lambda event, flags: event.update(flags=flags),
            CGEventSourceFlagsState=flags_state,
            CGEventSourceKeyState=lambda _state, code: code in mac.down,
            CGEventSourceButtonState=lambda _state, number: number in mac.buttons,
            CGEventSourceCounterForEventType=lambda _state, _kind: mac.moves,
            CGSessionCopyCurrentDictionary=lambda: dict(mac.session),
            CGPreflightListenEventAccess=lambda: mac.input_monitoring,
            CGPreflightPostEventAccess=lambda: mac.accessibility,
            CGRequestListenEventAccess=lambda: mac.asked.append("input_monitoring"),
            CGRequestPostEventAccess=lambda: mac.asked.append("post"),
        )
        return module

    def application_services(self) -> ModuleType:
        mac, module = self, ModuleType("ApplicationServices")

        def with_options(options) -> bool:
            if "prompt" in options:
                mac.asked.append("accessibility")
            return mac.accessibility and (mac.every_app or "every app" not in options)

        module.__dict__.update(
            kAXTrustedCheckOptionPrompt="prompt",
            AXIsProcessTrusted=lambda: mac.accessibility,
            AXIsProcessTrustedWithOptions=with_options,
        )
        return module

    def wake(self) -> None:
        with self.lock:
            self.arrived.notify_all()

    def install(self, monkeypatch) -> FakeMac:
        monkeypatch.setitem(sys.modules, "Quartz", self.quartz())
        monkeypatch.setitem(sys.modules, "ApplicationServices", self.application_services())
        return self


def eventually(true, seconds: float = 3.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.005)
    return bool(true())
