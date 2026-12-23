"""The keys and the service: what is pressed is timed and kept while the service is busy, and a
recording the service refused never leaves the keys believing one is running."""

from __future__ import annotations

import threading
import time

from talkies.hotkeys import HotkeyListener, KeyEvent


class Keys(HotkeyListener):
    """A listener fed by the test: its thread only ticks, as the real ones do between events."""

    def __init__(self, callback, **options) -> None:
        super().__init__(
            callback, hold_key="Fn", lock_key="space", cancel_key="Escape", note_key="n", **options
        )
        self.dies = threading.Event()

    def run_forever(self) -> None:
        while not self._stop.is_set() and not self.dies.is_set():
            time.sleep(0.005)

    def press(self, key: str, when: float) -> None:
        self._handle_event(KeyEvent("press", key, when))

    def release(self, key: str, when: float) -> None:
        self._handle_event(KeyEvent("release", key, when))

    def tick(self, when: float) -> None:
        with self._lock:
            actions = self.machine.tick(when)
        self._emit(actions)


def _settle(listener: HotkeyListener) -> None:
    for _ in range(400):
        if not listener.waiting and listener.current is None:
            return
        time.sleep(0.005)
    raise AssertionError("the key worker didn't finish")


def _refusing(refuse: set[str], said: list[str]):
    def callback(command: str) -> bool:
        said.append(command)
        return command not in refuse

    return callback


def test_a_refused_hands_free_start_does_not_cost_the_next_dictation() -> None:
    said: list[str] = []
    refuse = {"start"}
    keys = Keys(_refusing(refuse, said))
    keys.press("Fn", 0.0)
    keys.release("Fn", 0.08)
    keys.press("Fn", 0.25)  # a double tap, which the service refuses
    assert said == ["start"]
    assert not keys.recording  # so Escape is the app's again, too
    keys.release("Fn", 0.33)
    refuse.clear()
    keys.press("Fn", 5.0)
    keys.tick(5.3)
    keys.release("Fn", 7.0)
    assert said == ["start", "start", "stop"]


def test_the_release_after_a_refused_start_stops_nothing() -> None:
    # Refused beside a meeting: letting go of the talk key must not end the meeting.
    said: list[str] = []
    keys = Keys(_refusing({"start"}, said))
    keys.press("Fn", 0.0)
    keys.tick(0.2)
    keys.release("Fn", 1.0)
    assert said == ["start"]


def test_a_late_refusal_leaves_a_newer_recording_alone() -> None:
    keys = Keys(lambda _command: True)
    machine = keys.machine
    machine.feed(KeyEvent("press", "Fn", 0.0))
    machine.feed(KeyEvent("press", "space", 0.05))  # hands-free from 0.05
    machine.feed(KeyEvent("release", "Fn", 0.1))
    machine.feed(KeyEvent("press", "Fn", 2.0))  # ended by the keys
    machine.feed(KeyEvent("release", "Fn", 2.1))
    machine.feed(KeyEvent("press", "Fn", 3.0))
    assert [a.command for a in machine.tick(3.2)] == ["start"]
    machine.refused(0.05)
    assert machine.recording
    machine.refused(3.2)
    assert not machine.recording


def test_keys_pressed_while_the_service_is_busy_keep_their_order_and_their_time() -> None:
    busy = threading.Event()
    done: list[tuple[str, float]] = []

    def callback(command: str) -> bool:
        assert keys.current is not None
        done.append((command, keys.current.when))
        if len(done) == 2:
            busy.wait(5)  # the first dictation is being transcribed
        return True

    keys = Keys(callback)
    keys.start()
    try:
        keys.press("Fn", 0.0)
        keys.tick(0.2)
        keys.release("Fn", 1.0)
        started = time.monotonic()
        keys.press("Fn", 1.2)
        keys.tick(1.4)
        keys.release("Fn", 2.2)
        assert time.monotonic() - started < 1  # the keys never waited for it
        assert keys.waiting
        busy.set()
        _settle(keys)
        assert done == [("start", 0.2), ("stop", 1.0), ("start", 1.4), ("stop", 2.2)]
    finally:
        busy.set()
        keys.stop()


def test_hands_free_is_what_it_was_when_the_keys_were_pressed() -> None:
    seen: list[tuple[str, bool]] = []
    keys = Keys(lambda command: seen.append((command, keys.current.hands_free)))
    keys.press("Fn", 0.0)
    keys.press("space", 0.05)
    keys.release("Fn", 0.1)
    keys.press("Fn", 3.0)
    assert seen == [("start", True), ("stop", False)]


def test_a_recording_held_when_the_keys_go_deaf_is_ended() -> None:
    # xinput died, or the event tap did: the release will never be heard.
    said: list[str] = []
    keys = Keys(_refusing(set(), said))
    keys.start()
    keys.press("Fn", 0.0)
    keys.tick(0.2)
    keys.dies.set()
    for _ in range(400):
        if said == ["start", "stop"]:
            break
        time.sleep(0.005)
    assert said == ["start", "stop"]
    assert not keys.recording


def test_hands_free_goes_on_when_the_keys_go_deaf() -> None:
    said: list[str] = []
    keys = Keys(_refusing(set(), said))
    keys.start()
    keys.press("Fn", 0.0)
    keys.press("space", 0.05)
    keys.release("Fn", 0.1)
    keys.dies.set()
    assert keys._thread is not None
    keys._thread.join(5)
    _settle(keys)
    assert said == ["start"]


def test_a_failing_start_is_a_refused_one() -> None:
    def broken(command: str) -> bool:
        if command == "start":
            raise RuntimeError("no microphone")
        raise AssertionError(command)

    keys = Keys(broken)
    keys.press("Fn", 0.0)
    keys.tick(0.2)
    assert not keys.recording
    keys.release("Fn", 1.0)


def test_a_simulated_key_waits_for_a_modifier_that_is_the_talk_key() -> None:
    keys = Keys(lambda _action: True)
    keys.set_hold_key("Control_R")
    keys.wait_for_release()  # nothing listens: nothing to wait for
    keys.start()
    passed = threading.Event()

    def wait() -> None:
        keys.wait_for_release()
        passed.set()

    try:
        keys.press("Control_R", time.monotonic())
        threading.Thread(target=wait, daemon=True).start()
        assert not passed.wait(0.1)
        keys.release("Control_R", time.monotonic())
        assert passed.wait(5)
        keys.set_hold_key("F9")  # goes together with no other key
        keys.press("F9", time.monotonic())
        passed.clear()
        wait()
        assert passed.is_set()
    finally:
        keys.stop()
