"""Shift with the talk key: a correction of the last dictation, on each kind of listener, and
everything the talk key did before left as it was."""

from __future__ import annotations

import pytest

from talkies import macos
from talkies.hotkeys import (
    CORRECT_DELAY_SECONDS,
    KEY_PRESS,
    KEY_RELEASE,
    HoldKeyStateMachine,
    HotkeyListener,
    KeyEvent,
)


def machine(**options) -> HoldKeyStateMachine:
    options = {"lock_key": "space", "cancel_key": "Escape", "note_key": "n", **options}
    return HoldKeyStateMachine("Fn", **{"correct_key": "Shift", **options})


def play(keys: HoldKeyStateMachine, *moves: tuple[str, float]) -> list[str]:
    """("+Fn", 0.0) presses, ("-Fn", 1.0) lets go, ("", 0.5) only looks at the time."""

    done = []
    for move, when in moves:
        if not move:
            done += keys.tick(when)
            continue
        kind = KEY_PRESS if move[0] == "+" else KEY_RELEASE
        done += keys.feed(KeyEvent(kind, move[1:], when))
    return [action.command for action in done]


@pytest.mark.parametrize("side", ["Shift_L", "Shift_R"])
def test_shift_and_the_talk_key_correct(side) -> None:
    keys = machine()
    assert play(keys, (f"+{side}", 0), ("+Fn", 0.1), ("", 0.1 + CORRECT_DELAY_SECONDS)) == [
        "correct"
    ]
    assert keys.correcting
    # Which of the two is let go first makes no difference; the talk key ends it.
    assert play(keys, (f"-{side}", 1), ("-Fn", 1.2)) == ["stop"]
    assert not keys.recording


def test_shift_a_moment_after_the_talk_key_corrects_too() -> None:
    keys = machine()
    assert play(keys, ("+Fn", 0), ("+Shift_L", 0.08), ("", 0.3), ("-Fn", 1)) == ["correct", "stop"]


def test_shift_still_down_from_a_capital_letter_is_a_dictation_all_the_same() -> None:
    """Fast typists press the talk key while Shift is on its way up: the words were taken for a
    correction, fitted nothing and were gone."""

    keys = machine()
    up_late = (("+Shift_L", 0), ("+Fn", 0.1), ("-Shift_L", 0.13), ("", 0.3), ("-Fn", 3))
    assert play(keys, *up_late) == ["start", "stop"]
    # So does fn + space, which has no correction to lock.
    up_late = (("+Shift_L", 5), ("+Fn", 5.1), ("-Shift_L", 5.13), ("+space", 5.4), ("-Fn", 5.6))
    assert play(keys, *up_late) == ["start", "hands_free"]
    play(keys, ("+Fn", 8), ("-Fn", 8.1))
    # Shift that has made a capital letter isn't held for a correction, however long it stays.
    typed = (("+Shift_L", 10), ("+i", 10.1), ("-i", 10.2), ("+Fn", 10.3), ("", 10.6), ("-Fn", 12))
    assert play(keys, *typed) == ["start", "stop"]
    # Held on its own, it is one still, also when the other Shift goes up.
    both = (("+Shift_L", 20), ("+Shift_R", 20), ("+Fn", 20.1), ("-Shift_R", 20.15), ("", 20.4))
    assert play(keys, *both) == ["correct"]


def test_shift_once_the_dictation_runs_changes_nothing() -> None:
    keys = machine()
    assert play(keys, ("+Fn", 0), ("", 0.2), ("+Shift_L", 0.4), ("-Shift_L", 0.5), ("-Fn", 2)) == [
        "start",
        "stop",
    ]


def test_the_next_press_is_a_dictation_again() -> None:
    keys = machine()
    play(keys, ("+Shift_L", 0), ("+Fn", 0.1), ("", 0.4), ("-Shift_L", 1), ("-Fn", 1.1))
    assert play(keys, ("+Fn", 1.2), ("", 1.4), ("-Fn", 3)) == ["start", "stop"]


def test_another_programs_shortcut_is_not_a_correction() -> None:
    keys = machine()
    # Pressed at once: nothing began. Pressed after a moment: what began is dropped.
    assert play(keys, ("+Shift_L", 0), ("+Fn", 0.05), ("+Left", 0.1), ("", 1), ("-Fn", 2)) == []
    play(keys, ("-Left", 2.1), ("-Shift_L", 2.2), ("+Shift_L", 2.9))
    assert play(keys, ("+Fn", 3), ("", 3.3), ("+Left", 3.4), ("-Left", 3.5), ("-Fn", 4)) == [
        "correct",
        "drop_correct",
    ]


def test_escape_cancels_and_the_hands_free_keys_do_nothing() -> None:
    keys = machine()
    assert play(keys, ("+Shift_L", 0), ("+Fn", 0.05), ("", 0.3), ("+space", 0.5), ("+n", 0.6)) == [
        "correct"
    ]
    assert play(keys, ("+Escape", 0.8), ("-Fn", 1)) == ["cancel"]


def test_space_at_once_is_hands_free_as_before() -> None:
    keys = machine()
    assert play(keys, ("+Shift_L", 0), ("+Fn", 0.05), ("+space", 0.1)) == ["start"]
    assert keys.locked
    assert play(keys, ("-Fn", 0.3), ("-Shift_L", 0.3), ("+Shift_L", 5), ("+Fn", 5.1)) == ["stop"]


def test_two_quick_presses_with_shift_do_not_lock() -> None:
    keys = machine()
    moves = [("+Shift_L", 0), ("+Fn", 0.05), ("-Fn", 0.1), ("+Fn", 0.2), ("-Fn", 0.25), ("", 1)]
    assert play(keys, *moves) == []
    assert not keys.locked


def test_off_leaves_shift_alone() -> None:
    keys = machine(correct_key=None)
    assert play(keys, ("+Shift_L", 0), ("+Fn", 0.05), ("", 0.18), ("-Fn", 1)) == ["start", "stop"]


def test_a_talk_key_that_is_a_shift_uses_the_other_one() -> None:
    keys = HoldKeyStateMachine("Shift_R", correct_key="Shift")
    assert play(keys, ("+Shift_R", 0), ("", 0.2), ("-Shift_R", 1)) == ["start", "stop"]
    assert play(keys, ("+Shift_L", 2), ("+Shift_R", 2.1), ("", 2.4), ("-Shift_R", 3)) == [
        "correct",
        "stop",
    ]


def test_a_release_nobody_heard_ends_the_correction() -> None:
    keys = machine()
    assert play(keys, ("+Shift_L", 0), ("+Fn", 0.05), ("", 0.3)) == ["correct"]
    assert [action.command for action in keys.release_unknown(2)] == ["stop"]
    assert not keys.locked


def test_a_transforms_shortcut_wins_over_a_correction() -> None:
    done: list[str] = []
    keys = HotkeyListener(done.append, hold_key="Control_R", correct_key="shift")
    keys.set_shortcuts({"Fix": "Control+Shift+f"})
    for kind, key, when in [
        (KEY_PRESS, "Shift_L", 0.0),
        (KEY_PRESS, "Control_R", 0.05),
        (None, "", 0.3),
        (KEY_PRESS, "f", 0.4),
        (KEY_RELEASE, "f", 0.5),
        (KEY_RELEASE, "Control_R", 0.6),
    ]:
        if kind is None:
            keys._emit(keys.machine.tick(when))
        else:
            keys._handle_event(KeyEvent(kind, key, when))
    assert done == ["correct", "drop_correct", "transform_tap:Fix"]


def test_a_refused_correction_is_forgotten() -> None:
    done: list[str] = []

    def callback(action: str) -> bool:
        done.append(action)
        return False

    keys = HotkeyListener(callback, hold_key="Fn", correct_key="shift")
    for kind, key, when in [(KEY_PRESS, "Shift_L", 0.0), (KEY_PRESS, "Fn", 0.1)]:
        keys._handle_event(KeyEvent(kind, key, when))
    keys._handle_event(KeyEvent(KEY_RELEASE, "Shift_L", 0.5))
    keys._handle_event(KeyEvent(KEY_RELEASE, "Fn", 1.0))
    assert done == ["correct"]
    assert not keys.recording


def test_it_can_be_changed_and_switched_off() -> None:
    keys = HotkeyListener(lambda _action: None, hold_key="Fn", correct_key="shift")
    keys.set_correct_key("super")
    assert keys.machine.correct_keys == {"Super_L", "Super_R", "Meta_L", "Meta_R"}
    keys.set_correct_key("off")
    assert keys.machine.correct_keys == frozenset()


# ---- the Mac's tap ---------------------------------------------------------------------------

FN, SHIFT, ESCAPE, ONE, TWO = 63, 56, 53, 18, 84
FN_FLAG, SHIFT_FLAGS = 0x00800000, 0x00020002


def mac() -> macos.MacHotkeyListener:
    return macos.MacHotkeyListener(lambda _action: None, correct_key="shift")


def heard(listener: macos.MacHotkeyListener) -> list[str]:
    found = []
    while not listener._events.empty():
        event = listener._events.get()
        found.append(event if isinstance(event, str) else f"{event.kind} {event.key}")
    return found


def test_a_shift_let_go_unheard_makes_no_dictation_a_correction() -> None:
    listener = mac()
    listener._on_event(macos._FLAGS_CHANGED, SHIFT, SHIFT_FLAGS, False)
    # Its release went by in a password field. Fn's own event says that Shift is up.
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    assert heard(listener) == ["press Shift_L", "release Shift_L", "press Fn"]


def test_shift_held_stays_held_for_the_talk_key() -> None:
    listener = mac()
    listener._on_event(macos._FLAGS_CHANGED, SHIFT, SHIFT_FLAGS, False)
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG | SHIFT_FLAGS, False)
    assert heard(listener) == ["press Shift_L", "press Fn"]


def test_the_digits_choose_only_while_the_pill_asks() -> None:
    listener = mac()
    assert listener._on_event(macos._KEY_DOWN, ONE, 0, False) is False
    heard(listener)
    listener.choice_up = lambda: True
    assert listener._on_event(macos._KEY_DOWN, ONE, 0, False) is True
    assert listener._on_event(macos._KEY_UP, ONE, 0, False) is True
    assert listener._on_event(macos._KEY_DOWN, TWO, 0, False) is True
    assert heard(listener) == ["choose_1", "choose_2"]
    # With a modifier it is another program's shortcut.
    assert listener._on_event(macos._KEY_DOWN, ONE, 0x00100008, False) is False


def test_escape_stops_the_reading_and_only_it() -> None:
    listener = mac()
    listener.reading = lambda: True
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is True
    assert heard(listener) == ["read_stop"]
