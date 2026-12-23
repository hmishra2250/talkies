"""Paste, copy and undo press the key that types V, C or Z in the layout in use."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import keylayout, macos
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


def pressed(monkeypatch, layout: dict[str, int]) -> list[int]:
    sent: list[int] = []
    monkeypatch.setattr(keylayout, "current", KeyLayout(read=lambda: layout))
    monkeypatch.setattr(macos, "_send_command_key", sent.append)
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
        ({}, [9, 8, 6]),  # nothing read: a US keyboard's keys, as before
    ],
)
def test_paste_copy_and_undo_press_the_layouts_own_keys(monkeypatch, layout, keys) -> None:
    assert pressed(monkeypatch, layout) == keys


def test_letters_come_from_what_each_key_types() -> None:
    typed = {9: "k", 47: "V", 93: "v", 6: ";", 7: None, 8: "ch", 10: "é", 20: "v"}
    # Capitals count, the keypad's keys and anything but one letter don't, the first key wins.
    assert letters_by_key(typed.get) == {"k": 9, "v": 20}


def test_a_reading_serves_the_next_minute_and_then_is_taken_again() -> None:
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


@pytest.mark.parametrize(
    "error",
    [
        OSError("no python"),
        ValueError("not JSON"),
        subprocess.TimeoutExpired("python", 1.5),
        subprocess.CalledProcessError(-5, "python"),
    ],
)
def test_a_layout_that_cannot_be_read_never_stops_a_paste(error) -> None:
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
