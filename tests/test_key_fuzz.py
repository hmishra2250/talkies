"""Random hands on the talk key, against the real Mac listener and its real tap code.

Everything runs in made-up time and in lockstep (no sleeping, no races), so a failure repeats from
its seed. The keyboard and the tap are mac_keyboard's; the service is a stand-in that refuses some
starts, is slow over some stops and has recordings begun and ended without the keys.

What must hold, whatever the hands do:
- nothing the keys began goes on recording with no key held, unless it is hands-free;
- a talk key held long enough either records or is refused by a service that says so;
- every second recorded ends in History.
"""

from __future__ import annotations

import random
import threading
from types import SimpleNamespace

import pytest
from mac_keyboard import ESCAPE, FN, NOTE_N, OPTION_R, SPACE, FakeMac

from talkies import hotkeys, macos
from talkies.hotkeys import DEFAULT_START_DELAY_SECONDS

pytestmark = pytest.mark.macos

STEP = 0.02
LETTER, SHIFT = 0, 56
SETTLED = 2.5  # seconds with no hand moving: every look and every slow stop is over
BACK = 3  # the mouse's back button, as Quartz numbers it


class LockstepMac(FakeMac):
    """A Mac whose run loop turns only when the test says so."""

    def __init__(self) -> None:
        super().__init__()
        self._turn, self._turned = threading.Semaphore(0), threading.Semaphore(0)

    def serve(self, _seconds: float) -> None:
        self._turned.release()
        self._turn.acquire()
        super().serve(0)

    def turn(self) -> None:
        self._turn.release()
        assert self._turned.acquire(timeout=20), "the tap thread stopped"


class Service:
    """What the daemon does with the keys' commands, and what it told the user."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.recording: SimpleNamespace | None = None
        self.refuses = False
        self.slow = 0.0  # how long a stop takes (it transcribes)
        self.busy_until = 0.0
        self.history: list[float] = []  # seconds of each recording saved
        self.recorded = 0.0  # seconds recorded in all
        self.refusals: list[float] = []  # when the user was told no

    def begin(self, *, keys: bool, hands_free: bool) -> None:
        self.recording = SimpleNamespace(keys=keys, hands_free=hands_free, since=self.world.now)

    def end(self) -> None:
        seconds = self.world.now - self.recording.since
        self.recorded += seconds
        self.history.append(seconds)
        self.recording = None

    def callback(self, command: str) -> bool:
        listener = self.world.listener
        if command in {"start", "record_note"}:
            if command == "record_note" and self.recording and self.recording.keys:
                self.recording.hands_free = True  # the dictation becomes the note
                return True
            if self.refuses or self.recording:
                self.refusals.append(self.world.now)
                return False
            hands_free = command == "record_note" or listener.current.hands_free
            self.begin(keys=True, hands_free=hands_free)
            return True
        if command == "hands_free":
            if self.recording:
                self.recording.hands_free = True
            return bool(self.recording)
        assert command in {"stop", "cancel"}, command
        if not self.recording:
            return False
        assert self.recording.keys, "the keys ended a recording they didn't begin"
        self.end()
        self.busy_until = self.world.now + self.slow
        return True


class World:
    def __init__(self, monkeypatch, seed: int) -> None:
        self.random = random.Random(seed)
        self.now = 1000.0
        self.did: list[str] = []
        clock = SimpleNamespace(monotonic=lambda: self.now)
        monkeypatch.setattr(hotkeys, "time", clock)
        monkeypatch.setattr(macos, "time", clock)
        self.mac = LockstepMac().install(monkeypatch)
        self.mac.shows_fn = self.random.random() < 0.7
        self.key, name = self.random.choice([(FN, "Fn"), (OPTION_R, "Alt_R")])
        self.service = Service(self)
        self.listener = macos.MacHotkeyListener(
            self.service.callback, hold_key=name, talk_button="back"
        )
        self.listener._worker = threading.current_thread()  # so that actions wait their turn
        self.looked = self.now
        self.press: SimpleNamespace | None = None  # a plain hold being watched
        self.tap = threading.Thread(target=self.listener._run_tap, daemon=True)
        self.tap.start()
        assert self.mac._turned.acquire(timeout=20)

    def close(self) -> None:
        self.listener._stop.set()
        self.mac._turn.release()
        self.tap.join(20)

    # ---- time --------------------------------------------------------------------------------

    def pump(self) -> None:
        """Whatever has come in, as far as it gets at this moment."""

        if self.mac.waiting or self.now - self.looked >= macos.MacHotkeyListener.LOOK_SECONDS:
            self.looked = self.now
            self.mac.turn()
        while not self.listener._events.empty():
            self.listener._take(self.listener._events.get())
        self.listener._tick()
        while self.now >= self.service.busy_until and not self.listener._actions.empty():
            self.listener._do(self.listener._actions.get())

    def wait(self, seconds: float) -> None:
        for _ in range(max(1, round(seconds / STEP))):
            self.now += STEP
            self.pump()

    # ---- the user ------------------------------------------------------------------------------

    def held(self) -> bool:
        return self.key in self.mac.down or BACK in self.mac.buttons

    def move(self, code: int, down: bool) -> None:
        if down != (code in self.mac.down):
            self.mac.key(code, down)
            self.pump()

    def strike(self, code: int) -> None:
        self.move(code, True)
        self.wait(self.random.choice([0.02, 0.06]))
        self.move(code, False)

    def talk(self) -> None:
        self.move(self.key, self.key not in self.mac.down)

    def tap_twice(self) -> None:
        if not self.held():
            for _ in range(2):
                self.strike(self.key)
                self.wait(0.08)

    def side_button(self) -> None:
        self.mac.button(BACK, BACK not in self.mac.buttons)
        self.pump()

    def tap_goes_off(self) -> None:
        self.mac.tap_off(tells=self.random.random() < 0.5)
        if self.random.random() < 0.6:  # and the key moves before anyone notices
            self.mac.key(self.key, self.key not in self.mac.down)
        self.pump()

    def someone_else(self) -> None:
        """The dashboard, a detected meeting, the time limit."""

        if self.service.recording:
            self.service.end()
            self.listener.reset_recording()
        else:
            self.service.begin(keys=False, hands_free=True)

    def change_of_heart(self) -> None:
        self.service.refuses = not self.service.refuses
        self.service.slow = self.random.choice([0.0, 0.0, 0.3, 1.5])

    def do_something(self) -> None:
        acts = {
            "talk": (self.talk, 10),
            "tap twice": (self.tap_twice, 2),
            "side button": (self.side_button, 3),
            "space": (lambda: self.strike(SPACE), 2),
            "n": (lambda: self.strike(NOTE_N), 1),
            "esc": (lambda: self.strike(ESCAPE), 2),
            "letter": (lambda: self.strike(LETTER), 2),
            "shift": (lambda: self.strike(SHIFT), 1),
            "tap off": (self.tap_goes_off, 2),
            "someone else": (self.someone_else, 1),
            "service": (self.change_of_heart, 1),
        }
        name = self.random.choices(list(acts), [weight for _, weight in acts.values()])[0]
        self.did.append(name)
        acts[name][0]()
        self.wait(self.random.choice([0.02, 0.1, 0.2, 0.4, 1.0, 3.0]))

    # ---- what must hold --------------------------------------------------------------------------

    def check(self) -> None:
        recording = self.service.recording
        if recording and recording.keys and not recording.hands_free:
            assert self.held(), "recording with nothing held"
        ours = bool(recording and recording.keys)
        assert self.listener.recording == ours, "the keys and the service disagree"

    def let_go(self) -> None:
        for code in list(self.mac.down):
            self.mac.key(code, False)
        if BACK in self.mac.buttons:
            self.mac.button(BACK, False)
        self.wait(SETTLED)
        # A press made while the service transcribes waits for it, and can come out empty. That
        # is the service's to mend, not the listener's: here it has caught up.
        while self.now < self.service.busy_until or not self.listener._actions.empty():
            self.wait(STEP)

    def hold_and_check(self) -> None:
        """From wherever the hands left things: a plain press must record or be refused aloud."""

        self.let_go()
        self.check()
        if self.listener.machine.locked:  # hands-free: this press ends it
            self.strike(self.key)
            self.wait(SETTLED)
            assert self.service.recording is None or not self.service.recording.keys
        told = len(self.service.refusals)
        elsewhere = self.service.recording
        unheard = self.random.random() < 0.3 and (self.key != FN or self.mac.shows_fn)
        if unheard:  # the tap is off just then, whether or not macOS says so
            self.mac.tap_off(tells=self.random.random() < 0.5)
        self.mac.key(self.key, True)
        self.wait(DEFAULT_START_DELAY_SECONDS + 2 * STEP)
        if unheard:
            self.wait(macos.MacHotkeyListener.LOOK_SECONDS)
        if elsewhere or self.service.refuses:
            assert len(self.service.refusals) == told + 1, "refused without a word"
        else:
            assert self.service.recording is not None, "a held key recorded nothing"
        self.let_go()
        self.check()


@pytest.mark.parametrize("batch", range(8))
def test_whatever_the_hands_do(monkeypatch, batch) -> None:
    for seed in range(batch * 25, (batch + 1) * 25):
        with monkeypatch.context() as patch:
            world = World(patch, seed)
            try:
                for _ in range(40):
                    world.do_something()
                    if world.random.random() < 0.15:
                        world.wait(SETTLED)
                        world.check()
                    if world.random.random() < 0.1:
                        world.hold_and_check()
                world.hold_and_check()
                if world.service.recording:
                    world.service.end()
                assert sum(world.service.history) == pytest.approx(world.service.recorded)
            except AssertionError as error:
                raise AssertionError(f"seed {seed}: {error}; after {world.did[-12:]}") from error
            finally:
                world.close()
