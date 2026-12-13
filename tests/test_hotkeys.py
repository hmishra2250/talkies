import threading
import time

from talkies.hotkeys import (
    HoldKeyStateMachine,
    KeyEvent,
    XInputEventParser,
    XInputHotkeyListener,
    iter_xinput_events,
    parse_xmodmap,
    recommendation,
    validate_binding,
)


def commands(actions):
    return [action.command for action in actions]


def event(kind: str, key: str, when: float) -> KeyEvent:
    return KeyEvent(kind, key, when)


class TrackingLock:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.depth = 0

    def __enter__(self):
        self._lock.acquire()
        self.depth += 1
        return self

    def __exit__(self, *args):
        self.depth -= 1
        self._lock.release()


def test_hold_release_starts_after_delay_and_stops_on_release() -> None:
    machine = HoldKeyStateMachine(start_delay_seconds=0.12)
    assert commands(machine.feed(event("press", "Control_R", 10.0))) == []
    assert commands(machine.tick(10.11)) == []
    assert commands(machine.tick(10.12)) == ["start"]
    assert commands(machine.feed(event("release", "Control_R", 10.8))) == ["stop"]


def test_keycode_binding_can_hold_and_release() -> None:
    machine = HoldKeyStateMachine("keycode:207", start_delay_seconds=0.12)
    assert commands(machine.feed(KeyEvent("press", "Hyper_L", 10.0, 207))) == []
    assert commands(machine.tick(10.12)) == ["start"]
    assert commands(machine.feed(KeyEvent("release", "Hyper_L", 10.8, 207))) == ["stop"]


def test_chord_binding_waits_for_all_parts_and_stops_on_release() -> None:
    machine = HoldKeyStateMachine("Super_L+Shift_L+F23", start_delay_seconds=0.12)
    assert commands(machine.feed(KeyEvent("press", "Super_L", 1.0, 133))) == []
    assert commands(machine.feed(KeyEvent("press", "Shift_L", 1.01, 50))) == []
    assert commands(machine.feed(KeyEvent("press", "F23", 1.02, 191))) == []
    assert commands(machine.tick(1.14)) == ["start"]
    assert commands(machine.feed(KeyEvent("release", "F23", 1.5, 191))) == ["stop"]


def test_set_hold_key_resets_state_and_uses_new_binding() -> None:
    machine = HoldKeyStateMachine("Control_R", start_delay_seconds=0.12)
    assert commands(machine.feed(event("press", "Control_R", 1.0))) == []
    machine.set_hold_key("Hyper_L")
    assert commands(machine.tick(1.2)) == []
    assert commands(machine.feed(event("press", "Hyper_L", 2.0))) == []
    assert commands(machine.tick(2.12)) == ["start"]


def test_quick_double_tap_locks_then_next_tap_stops() -> None:
    machine = HoldKeyStateMachine()
    assert commands(machine.feed(event("press", "Control_R", 1.0))) == []
    assert commands(machine.feed(event("release", "Control_R", 1.05))) == []
    assert commands(machine.feed(event("press", "Control_R", 1.2))) == ["start"]
    assert machine.locked is True
    assert commands(machine.feed(event("release", "Control_R", 1.25))) == []
    assert commands(machine.feed(event("press", "Control_R", 3.0))) == ["stop"]
    assert machine.locked is False


def test_slow_second_tap_does_not_lock() -> None:
    machine = HoldKeyStateMachine(double_tap_seconds=0.35)
    assert commands(machine.feed(event("press", "Control_R", 1.0))) == []
    assert commands(machine.feed(event("release", "Control_R", 1.05))) == []
    assert commands(machine.feed(event("press", "Control_R", 1.5))) == []
    assert machine.locked is False


def test_right_ctrl_modifier_shortcut_does_not_start_or_stop() -> None:
    machine = HoldKeyStateMachine(start_delay_seconds=0.12)
    assert commands(machine.feed(event("press", "Control_R", 20.0))) == []
    assert commands(machine.feed(event("press", "s", 20.04))) == []
    assert commands(machine.tick(20.2)) == []
    assert commands(machine.feed(event("release", "s", 20.25))) == []
    assert commands(machine.feed(event("release", "Control_R", 20.3))) == []
    assert machine.recording is False


def test_key_repeat_is_ignored_while_hold_key_is_down() -> None:
    machine = HoldKeyStateMachine(start_delay_seconds=0.12)
    assert commands(machine.feed(event("press", "Control_R", 1.0))) == []
    assert commands(machine.feed(event("press", "Control_R", 1.02))) == []
    assert commands(machine.tick(1.13)) == ["start"]
    assert commands(machine.feed(event("release", "Control_R", 1.4))) == ["stop"]


def test_parse_xmodmap_ignores_no_symbol_entries() -> None:
    keymap = parse_xmodmap(
        [
            "keycode 105 = Control_R NoSymbol Control_R",
            "keycode 38 = a A a A",
        ]
    )
    assert keymap[105] == ("Control_R", "Control_R")
    assert keymap[38] == ("a", "A", "a", "A")


def test_iter_xinput_events_reads_keypress_and_keyrelease_details() -> None:
    lines = [
        "EVENT type 2 (KeyPress)",
        "    device: 3 (10)",
        "    detail: 105",
        "EVENT type 3 (KeyRelease)",
        "    detail: 105",
    ]
    events = list(iter_xinput_events(lines, keymap={105: ("Control_R",)}, clock=lambda: 42.0))
    assert events == [
        KeyEvent("press", "Control_R", 42.0, 105),
        KeyEvent("release", "Control_R", 42.0, 105),
    ]


def test_iter_xinput_events_ignores_unknown_keycodes() -> None:
    lines = ["EVENT type 2 (KeyPress)", "    detail: 999"]
    assert list(iter_xinput_events(lines, keymap={})) == []


def test_parser_can_return_unknown_keycodes_for_listener_capture() -> None:
    parser = XInputEventParser(keymap={}, include_unknown=True, clock=lambda: 7.0)
    assert parser.feed_line("EVENT type 2 (KeyPress)") is None
    assert parser.feed_line("    detail: 207") == KeyEvent("press", "keycode:207", 7.0, 207)


def test_validate_binding_accepts_names_chords_and_keycodes() -> None:
    assert validate_binding("Control_R") is True
    assert validate_binding("Super_L+Shift_L+F23") is True
    assert validate_binding("keycode:207") is True
    assert validate_binding("") is False
    assert validate_binding("a++b") is False
    assert validate_binding("+Control_R") is False
    assert validate_binding("Control_R+") is False
    assert validate_binding("keycode:0") is False
    assert validate_binding("Control-R") is False
    assert validate_binding("a+b+c+d+e+f") is False
    assert validate_binding("Super_L+Super_L") is False


def test_recommendation_prefers_copilot_like_key() -> None:
    keymap = {
        105: ("Control_R",),
        207: ("Hyper_L",),
    }
    assert recommendation(keymap) == "Hyper_L"


def test_listener_capture_records_copilot_chord() -> None:
    captured: list[str] = []
    listener = XInputHotkeyListener(captured.append)
    listener.begin_capture()
    listener._handle_event(KeyEvent("press", "Super_L", 1.0, 133))
    listener._handle_event(KeyEvent("press", "Shift_L", 1.01, 50))
    listener._handle_event(KeyEvent("press", "F23", 1.02, 191))
    assert listener.capture_status() == {
        "state": "captured",
        "binding": "Super_L+Shift_L+F23",
    }
    assert captured == []


def test_listener_capture_keeps_copilot_chord_when_modifiers_release_after_capture() -> None:
    listener = XInputHotkeyListener(lambda _command: None)
    listener.begin_capture()
    listener._handle_event(KeyEvent("press", "Super_L", 1.0, 133))
    listener._handle_event(KeyEvent("press", "Shift_L", 1.01, 50))
    listener._handle_event(KeyEvent("press", "F23", 1.02, 191))
    listener._handle_event(KeyEvent("release", "Super_L", 1.03, 133))
    listener._handle_event(KeyEvent("release", "Shift_L", 1.04, 50))
    assert listener.capture_status() == {
        "state": "captured",
        "binding": "Super_L+Shift_L+F23",
    }


def test_listener_capture_records_single_modifier_on_release() -> None:
    listener = XInputHotkeyListener(lambda _command: None)
    now = time.monotonic()
    listener.begin_capture()
    listener._handle_event(KeyEvent("press", "Hyper_L", now, 207))
    assert listener.capture_status() == {"state": "waiting"}
    listener._handle_event(KeyEvent("release", "Hyper_L", now + 0.05, 207))
    assert listener.capture_status() == {"state": "waiting"}
    listener._pending_capture_deadline = 0
    assert listener.capture_status() == {"state": "captured", "binding": "Hyper_L"}


def test_listener_capture_replaces_transient_modifier_with_following_hyper_key() -> None:
    listener = XInputHotkeyListener(lambda _command: None, capture_modifier_debounce_seconds=0.2)
    now = time.monotonic()
    listener.begin_capture()
    listener._handle_event(KeyEvent("press", "Shift_L", now, 50))
    listener._handle_event(KeyEvent("release", "Shift_L", now + 0.02, 50))
    assert listener.capture_status() == {"state": "waiting"}
    listener._handle_event(KeyEvent("press", "Hyper_L", now + 0.10, 207))
    listener._handle_event(KeyEvent("release", "Hyper_L", now + 0.12, 207))
    listener._pending_capture_deadline = 0
    assert listener.capture_status() == {"state": "captured", "binding": "Hyper_L"}
    assert listener.recommendation() == "Hyper_L"


def test_listener_recommends_bare_hyper_even_with_synthetic_modifiers() -> None:
    listener = XInputHotkeyListener(lambda _command: None)
    now = time.monotonic()
    listener.begin_capture(timeout_seconds=0.1)
    listener._handle_event(KeyEvent("press", "Shift_L", now, 50))
    listener._handle_event(KeyEvent("press", "Super_L", now + 0.01, 133))
    listener._handle_event(KeyEvent("press", "Hyper_L", now + 0.02, 207))
    listener._capture_deadline = 0
    assert listener.capture_status() == {"state": "timeout"}
    assert listener.recommendation() == "Hyper_L"


def test_listener_capture_does_not_recommend_accidental_shift() -> None:
    listener = XInputHotkeyListener(lambda _command: None, capture_modifier_debounce_seconds=0.2)
    listener.begin_capture()
    listener._handle_event(KeyEvent("press", "Shift_L", 1.0, 50))
    listener._handle_event(KeyEvent("release", "Shift_L", 1.02, 50))
    listener._pending_capture_deadline = 0
    assert listener.capture_status() == {"state": "captured", "binding": "Shift_L"}
    assert listener.recommendation() == "Control_R"


def test_listener_capture_timeout_resets_pressed_state_before_normal_use() -> None:
    captured: list[str] = []
    listener = XInputHotkeyListener(captured.append, hold_key="Hyper_L")
    listener.begin_capture(timeout_seconds=0.1)
    listener._handle_event(KeyEvent("press", "Hyper_L", 1.0, 207))
    listener._capture_deadline = 0
    assert listener.capture_status() == {"state": "timeout"}
    listener._emit(listener.machine.tick(1.3))
    listener._handle_event(KeyEvent("release", "Hyper_L", 1.4, 207))
    assert captured == []


def test_listener_set_hold_key_rebinds_without_restart() -> None:
    captured: list[str] = []
    listener = XInputHotkeyListener(captured.append)
    listener.set_hold_key("Hyper_L")
    listener._handle_event(KeyEvent("press", "Control_R", 1.0, 105))
    listener._handle_event(KeyEvent("release", "Control_R", 1.2, 105))
    assert captured == []
    listener._handle_event(KeyEvent("press", "Hyper_L", 2.0, 207))
    listener._emit(listener.machine.tick(2.12))
    listener._handle_event(KeyEvent("release", "Hyper_L", 2.5, 207))
    assert captured == ["start", "stop"]


def test_listener_emits_callback_after_releasing_lock() -> None:
    tracker = TrackingLock()
    emitted: list[tuple[str, int]] = []

    def callback(command: str) -> None:
        emitted.append((command, tracker.depth))

    listener = XInputHotkeyListener(callback, hold_key="Hyper_L")
    listener._lock = tracker
    listener._handle_event(KeyEvent("press", "Hyper_L", 1.0, 207))
    listener._handle_event(KeyEvent("release", "Hyper_L", 1.2, 207))

    assert emitted == [("start", 0), ("stop", 0)]


def wispr_machine() -> HoldKeyStateMachine:
    return HoldKeyStateMachine(
        "Fn", start_delay_seconds=0.12, lock_key="space", cancel_key="Escape"
    )


def test_fn_hold_records_and_release_stops() -> None:
    machine = wispr_machine()
    assert commands(machine.feed(KeyEvent("press", "Fn", 1.0, 63))) == []
    assert commands(machine.tick(1.12)) == ["start"]
    assert commands(machine.feed(KeyEvent("release", "Fn", 2.0, 63))) == ["stop"]


def test_fn_space_before_start_locks_immediately_and_next_fn_press_stops() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.feed(KeyEvent("press", "space", 1.05, 49))) == ["start"]
    assert machine.locked
    assert commands(machine.feed(KeyEvent("release", "space", 1.1, 49))) == []
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.2, 63))) == []
    assert commands(machine.tick(5.0)) == []
    assert commands(machine.feed(KeyEvent("press", "Fn", 6.0, 63))) == ["stop"]
    assert commands(machine.feed(KeyEvent("release", "Fn", 6.1, 63))) == []
    assert not machine.recording


def test_fn_space_while_recording_locks_and_reports_hands_free() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.tick(1.2)) == ["start"]
    assert commands(machine.feed(KeyEvent("press", "space", 1.5, 49))) == ["hands_free"]
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.6, 63))) == []
    assert machine.locked
    assert commands(machine.feed(KeyEvent("press", "Fn", 3.0, 63))) == ["stop"]


def test_fn_arrow_cancels_the_pending_start() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.feed(KeyEvent("press", "Up", 1.05, 126))) == []
    assert commands(machine.feed(KeyEvent("release", "Up", 1.1, 126))) == []
    assert commands(machine.tick(1.5)) == []
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.6, 63))) == []
    # A later quick Fn tap is not mistaken for the second half of a double tap.
    machine.feed(KeyEvent("press", "Fn", 1.7, 63))
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.75, 63))) == []
    assert not machine.recording


def test_space_without_fn_does_nothing() -> None:
    machine = wispr_machine()
    assert commands(machine.feed(KeyEvent("press", "space", 1.0, 49))) == []
    assert commands(machine.tick(2.0)) == []


def test_double_tap_fn_still_locks() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.feed(KeyEvent("release", "Fn", 1.05, 63))
    assert commands(machine.feed(KeyEvent("press", "Fn", 1.2, 63))) == ["start"]
    assert commands(machine.feed(KeyEvent("press", "space", 1.25, 49))) == []
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.3, 63))) == []
    assert commands(machine.feed(KeyEvent("press", "Fn", 4.0, 63))) == ["stop"]


def test_escape_cancels_a_held_recording_and_release_does_nothing() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.tick(1.2)
    assert commands(machine.feed(KeyEvent("press", "Escape", 1.5, 53))) == ["cancel"]
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.6, 63))) == []
    assert not machine.recording


def test_escape_cancels_a_locked_recording() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.feed(KeyEvent("press", "space", 1.05, 49))
    machine.feed(KeyEvent("release", "Fn", 1.2, 63))
    assert commands(machine.feed(KeyEvent("press", "Escape", 3.0, 53))) == ["cancel"]
    # The next Fn press starts a fresh hold instead of stopping.
    assert commands(machine.feed(KeyEvent("press", "Fn", 4.0, 63))) == []
    assert commands(machine.tick(4.2)) == ["start"]


def test_escape_is_ignored_when_not_recording() -> None:
    machine = wispr_machine()
    assert commands(machine.feed(KeyEvent("press", "Escape", 1.0, 53))) == []
    machine.feed(KeyEvent("press", "Fn", 2.0, 63))
    # Esc during the pending start is just another key: no start, no cancel.
    assert commands(machine.feed(KeyEvent("press", "Escape", 2.05, 53))) == []
    assert commands(machine.tick(2.5)) == []


def test_linux_default_machine_has_no_lock_or_cancel_key() -> None:
    machine = HoldKeyStateMachine(start_delay_seconds=0.12)
    machine.feed(event("press", "Control_R", 1.0))
    assert commands(machine.feed(event("press", "space", 1.05))) == []
    assert commands(machine.tick(1.5)) == []
    assert commands(machine.feed(event("release", "Control_R", 1.6))) == []
    machine.feed(event("press", "Control_R", 2.0))
    machine.tick(2.2)
    assert commands(machine.feed(event("press", "Escape", 2.5))) == []
    assert commands(machine.feed(event("release", "Control_R", 3.0))) == ["stop"]


def test_xinput_listener_keeps_linux_behaviour() -> None:
    listener = XInputHotkeyListener(lambda _command: None)
    assert listener.machine.lock_key is None
    assert listener.machine.cancel_key is None
    assert listener.hold_key == "Control_R"


def test_reset_after_an_outside_stop_starts_fresh() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.feed(KeyEvent("press", "space", 1.05, 49))
    machine.feed(KeyEvent("release", "Fn", 1.2, 63))
    assert machine.locked
    # The overlay's stop button ended the recording; the next Fn press must not "stop" again.
    machine.reset()
    assert not machine.recording
    assert commands(machine.feed(KeyEvent("press", "Fn", 4.0, 63))) == []
    assert commands(machine.tick(4.2)) == ["start"]


def test_reset_while_the_hold_key_is_down_ignores_its_release() -> None:
    machine = wispr_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.tick(1.2)
    machine.reset()
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.3, 63))) == []
    # The release was not a tap, so a quick press is not a double tap.
    assert commands(machine.feed(KeyEvent("press", "Fn", 1.4, 63))) == []
    assert not machine.locked


def note_machine() -> HoldKeyStateMachine:
    return HoldKeyStateMachine(
        "Fn", start_delay_seconds=0.12, lock_key="space", cancel_key="Escape", note_key="n"
    )


def test_fn_n_records_a_note_and_the_next_fn_press_saves_it() -> None:
    machine = note_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.feed(KeyEvent("press", "n", 1.05, 45))) == ["record_note"]
    assert machine.locked
    assert commands(machine.feed(KeyEvent("release", "n", 1.1, 45))) == []
    # Letting go of fn neither stops the note nor counts as a tap; no dictation starts.
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.2, 63))) == []
    assert commands(machine.tick(5.0)) == []
    assert commands(machine.feed(KeyEvent("press", "Fn", 6.0, 63))) == ["stop"]
    # fn + N again: fn has already saved the note, so the N does nothing more.
    assert commands(machine.feed(KeyEvent("press", "n", 6.05, 45))) == []
    assert commands(machine.feed(KeyEvent("release", "Fn", 6.1, 63))) == []
    assert not machine.recording


def test_fn_n_after_the_dictation_started_turns_it_into_the_note() -> None:
    machine = note_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.tick(1.2)) == ["start"]
    assert commands(machine.feed(KeyEvent("press", "n", 1.3, 45))) == ["record_note"]
    # The release that would have stopped (and pasted) the dictation does nothing.
    assert commands(machine.feed(KeyEvent("release", "Fn", 1.4, 63))) == []
    assert machine.recording
    assert commands(machine.feed(KeyEvent("press", "Fn", 9.0, 63))) == ["stop"]


def test_n_again_while_fn_is_still_held_saves_the_note() -> None:
    machine = note_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    assert commands(machine.feed(KeyEvent("press", "n", 1.05, 45))) == ["record_note"]
    machine.feed(KeyEvent("release", "n", 1.1, 45))
    assert commands(machine.feed(KeyEvent("press", "n", 4.0, 45))) == ["stop"]
    assert commands(machine.feed(KeyEvent("release", "Fn", 4.1, 63))) == []
    assert not machine.recording
    # The release was not a tap: a quick press after it starts a fresh hold.
    assert commands(machine.feed(KeyEvent("press", "Fn", 4.2, 63))) == []
    assert commands(machine.tick(4.4)) == ["start"]


def test_escape_cancels_a_note_from_the_keys() -> None:
    machine = note_machine()
    machine.feed(KeyEvent("press", "Fn", 1.0, 63))
    machine.feed(KeyEvent("press", "n", 1.05, 45))
    machine.feed(KeyEvent("release", "Fn", 1.2, 63))
    assert commands(machine.feed(KeyEvent("press", "Escape", 3.0, 53))) == ["cancel"]
    assert not machine.recording


def test_n_without_fn_or_without_a_note_key_is_just_typing() -> None:
    machine = note_machine()
    assert commands(machine.feed(KeyEvent("press", "n", 1.0, 45))) == []
    assert not machine.recording
    plain = wispr_machine()
    plain.feed(KeyEvent("press", "Fn", 2.0, 63))
    assert commands(plain.feed(KeyEvent("press", "n", 2.05, 45))) == []
    assert commands(plain.tick(2.5)) == []  # fn + another key is not a dictation
    assert XInputHotkeyListener(lambda _command: None).machine.note_key is None


def test_double_tap_can_lock_after_first_tap_passes_start_delay() -> None:
    machine = wispr_machine()
    machine.feed(event("press", "Fn", 1.0))
    assert commands(machine.tick(1.12)) == ["start"]
    assert commands(machine.feed(event("release", "Fn", 1.21))) == ["stop"]
    assert commands(machine.feed(event("press", "Fn", 1.28))) == ["start"]
    assert machine.locked
    assert not machine.feed(event("release", "Fn", 1.36))
    assert commands(machine.feed(event("press", "Fn", 211.0))) == ["stop"]
    assert not machine.locked


def test_normal_hold_or_shortcut_never_arms_hands_free() -> None:
    for duration, modified in ((0.6, False), (0.2, True)):
        machine = wispr_machine()
        machine.feed(event("press", "Fn", 1.0))
        machine.tick(1.13)
        if modified:
            machine.feed(event("press", "Up", 1.16))
        machine.feed(event("release", "Fn", 1.0 + duration))
        assert not machine.feed(event("press", "Fn", 1.06 + duration))
        assert not machine.locked
