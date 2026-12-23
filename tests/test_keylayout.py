"""Paste, copy and undo press the key that types V, C or Z in the layout in use."""

import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import injector, keylayout, macos
from talkies.keylayout import KeyLayout, letters_by_key

# What Apple's layouts type with Command held, for the keys these tests press (read once from
# macOS 26 with UCKeyTranslate). Dvorak - QWERTY ⌘ types K on key 9 alone, V with Command.
US = {"c": 8, "l": 37, "m": 46, "v": 9, "z": 6}
DVORAK = {"c": 34, "v": 47, "z": 44, "k": 9}
DVORAK_QWERTY_COMMAND = {"c": 8, "v": 9, "z": 6}
FRENCH = {"c": 8, "v": 9, "w": 6, "z": 13}
TURKISH_F = {"c": 9, "v": 8, "z": 45}


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def sent(monkeypatch) -> list[int]:
    """The keys pressed with Command."""

    keys: list[int] = []
    monkeypatch.setattr(macos, "_send_command_key", keys.append)
    return keys


def pressed(monkeypatch, sent: list[int], layout: dict[str, int]) -> list[int]:
    monkeypatch.setattr(keylayout, "current", KeyLayout(read=lambda: layout))
    macos.send_paste()
    macos.send_copy()
    macos.send_undo()
    return sent


@pytest.mark.parametrize(
    ("layout", "keys"),
    [
        (US, [9, 8, 6]),
        (DVORAK, [47, 34, 44]),
        (DVORAK_QWERTY_COMMAND, [9, 8, 6]),
        (FRENCH, [9, 8, 13]),  # key 6 is W there: an undo closed the window
        (TURKISH_F, [8, 9, 45]),
        # No Latin letters under Command, or nothing read: a US keyboard's V and C, as before,
        # and no undo.
        ({}, [9, 8]),
    ],
)
def test_paste_copy_and_undo_press_the_layouts_own_keys(monkeypatch, sent, layout, keys) -> None:
    assert pressed(monkeypatch, sent, layout) == keys


def test_undo_reads_the_layout_of_that_moment(monkeypatch, sent) -> None:
    layouts, clock = [US, FRENCH], Clock()
    monkeypatch.setattr(keylayout, "current", KeyLayout(lambda: layouts.pop(0), clock))
    macos.send_paste()
    clock.now += 1  # the user switches to a French layout, where the US Z is W
    assert macos.send_undo() is True
    assert sent == [9, 13]


@pytest.mark.parametrize("before", [None, US])
def test_undo_presses_nothing_when_the_layout_cannot_be_read(monkeypatch, sent, before) -> None:
    answers = [before] if before else []

    def read() -> dict[str, int]:
        if answers:
            return answers.pop()
        raise OSError("no python")

    monkeypatch.setattr(keylayout, "current", KeyLayout(read))
    if before:
        keylayout.current.key("v")  # an earlier reading doesn't stand in for this one
    assert macos.send_undo() is False
    assert macos.send_undo() is False  # nor is the failure trusted, or US keys instead
    assert sent == []


def test_a_failed_undo_reading_is_tried_again_at_the_next_undo(monkeypatch, sent) -> None:
    answers = [ValueError("not JSON"), FRENCH]

    def read() -> dict[str, int]:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(keylayout, "current", KeyLayout(read, Clock()))  # no time passes
    assert (macos.send_undo(), macos.send_undo()) == (False, True)
    assert sent == [13]


def test_an_undo_not_pressed_says_to_press_it_by_hand(monkeypatch, sent) -> None:
    monkeypatch.setattr(injector, "IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": True})
    monkeypatch.setattr(keylayout, "current", KeyLayout(read=dict))
    with pytest.raises(injector.UndoByHand, match="Nothing was undone.*Press ⌘Z yourself"):
        injector.TextInjector().undo()
    assert sent == []


def test_letters_come_from_what_each_key_types() -> None:
    typed = {9: "k", 47: "V", 93: "v", 6: ";", 7: None, 8: "ch", 10: "é", 20: "v"}
    # Capitals count, the keypad's keys and anything but one letter don't, the first key wins.
    assert letters_by_key(typed.get) == {"k": 9, "v": 20}


@pytest.fixture
def patient(monkeypatch) -> None:
    """A machine too busy to start a thread in 150 ms doesn't fail a test that isn't about it."""

    monkeypatch.setattr(keylayout, "PATIENCE_SECONDS", 30)


def test_a_reading_serves_the_next_minute_and_then_is_taken_again(patient) -> None:
    clock, layouts = Clock(), [DVORAK, FRENCH]
    layout = KeyLayout(read=lambda: layouts.pop(0), clock=clock)
    assert layout.key("z") == 44
    clock.now += 30
    assert layout.key("z") == 44  # not read again
    clock.now += 31
    assert layout.key("z") == 13  # the user has switched to a French keyboard since


def test_a_dictation_reads_the_layout_ahead_of_its_paste() -> None:
    clock, reads = Clock(), []
    layout = KeyLayout(read=lambda: reads.append(1) or DVORAK, clock=clock)
    layout.prepare().join(5)
    assert layout.prepare() is None  # just read
    assert layout.key("v") == 47
    assert reads == [1]


class SlowReadings:
    """A reading that answers at once, then ones that don't until ``done``."""

    def __init__(self, *layouts: dict[str, int]) -> None:
        self.layouts, self.done, self.taken = list(layouts), threading.Event(), 0

    def __call__(self) -> dict[str, int]:
        self.taken += 1
        if self.taken > 1:
            assert self.done.wait(60)
        return self.layouts.pop(0)


def test_a_paste_after_90_seconds_does_not_wait_for_a_slow_reading(monkeypatch, sent) -> None:
    clock, read = Clock(), SlowReadings(DVORAK, FRENCH)
    layout = KeyLayout(read, clock)
    monkeypatch.setattr(keylayout, "current", layout)
    layout.prepare().join(5)  # as the dictation starts
    clock.now += 90
    reading = layout.prepare()  # as its key goes up
    macos.send_paste()
    macos.send_copy()
    assert sent == [47, 34]  # the last reading's keys
    assert reading.is_alive() and read.taken == 2  # pressed without it, and it isn't doubled
    read.done.set()
    reading.join(5)
    macos.send_paste()
    assert sent[-1] == 9


def test_a_paste_uses_a_reading_that_ends_in_a_moment(monkeypatch, sent, patient) -> None:
    clock, read = Clock(), SlowReadings(DVORAK, FRENCH)
    monkeypatch.setattr(keylayout, "current", KeyLayout(read, clock))
    keylayout.current.prepare().join(5)
    clock.now += 90
    keylayout.current.prepare()
    threading.Timer(0.05, read.done.set).start()
    macos.send_paste()
    assert sent == [9]


def test_the_first_paste_ever_waits_as_there_is_no_last_reading(monkeypatch, sent) -> None:
    read = SlowReadings(DVORAK)
    read.taken = 1  # so that this one is slow
    monkeypatch.setattr(keylayout, "PATIENCE_SECONDS", 0.0)
    monkeypatch.setattr(keylayout, "current", KeyLayout(read, Clock()))
    threading.Timer(0.2, read.done.set).start()
    macos.send_paste()
    assert sent == [47]  # not a US keyboard's 9


def test_an_undo_waits_for_its_own_reading_however_slow(monkeypatch, sent) -> None:
    clock, read = Clock(), SlowReadings(US, US, FRENCH)
    layout = KeyLayout(read, clock)
    monkeypatch.setattr(keylayout, "current", layout)
    layout.prepare().join(5)
    clock.now += 90
    layout.prepare()  # begun before the undo, so it could miss a layout switched since
    threading.Timer(0.3, read.done.set).start()
    assert macos.send_undo()
    assert sent == [13]


@pytest.mark.parametrize(
    "error",
    [
        OSError("no python"),
        ValueError("not JSON"),
        subprocess.TimeoutExpired("python", 1.5),
        subprocess.CalledProcessError(-5, "python"),
    ],
)
def test_a_layout_that_cannot_be_read_never_stops_a_paste(error, patient) -> None:
    clock = Clock()
    answers = [error, DVORAK, error]

    def read():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    layout = KeyLayout(read=read, clock=clock)
    assert layout.key("v") == 9
    assert layout.key("v") == 9  # nor is it tried at every key press
    clock.now += 61
    assert layout.key("v") == 47
    clock.now += 61
    assert layout.key("v") == 47  # the last reading beats a guess


def test_the_child_process_answers_in_json(monkeypatch) -> None:
    ran = []

    def run(command, **options):
        ran.append((command, options))
        return SimpleNamespace(stdout=json.dumps({"v": 47}))

    monkeypatch.setattr(keylayout.subprocess, "run", run)
    assert keylayout._run_child() == {"v": 47}
    command, options = ran[0]
    assert command[-2:] == ["-m", "talkies.keylayout"]
    assert options["timeout"] < 2 and options["check"]


def shortcut(listener, keycode: int) -> str | None:
    return listener._shortcut_command(keycode, macos._CONTROL_FLAG | macos._COMMAND_FLAG)


def test_control_command_v_follows_the_letter_not_the_us_position(monkeypatch) -> None:
    listener = macos.MacHotkeyListener(lambda _action: None)
    assert shortcut(listener, 9) == "paste_last"
    layout = KeyLayout(read=lambda: DVORAK)
    layout.key("v")
    monkeypatch.setattr(keylayout, "current", layout)
    assert shortcut(listener, 47) == "paste_last"
    assert shortcut(listener, 34) == "copy_last"
    assert shortcut(listener, 9) is None  # Control+Command+K is another app's to have


@pytest.mark.skipif(sys.platform != "darwin", reason="reads the Mac's own layout")
def test_the_real_layout_can_be_read_in_a_process_of_its_own() -> None:
    source = str(Path(keylayout.__file__).parents[1])
    code = f"import sys, runpy; sys.path.insert(0, {source!r}); "
    code += "runpy.run_module('talkies.keylayout', run_name='__main__')"
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, timeout=30
    )
    letters = json.loads(done.stdout)
    assert all("a" <= letter <= "z" and 0 <= key < 51 for letter, key in letters.items())
