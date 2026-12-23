from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import audio, injector, install, macos
from talkies.config import AudioConfig
from talkies.hotkeys import KEY_PRESS, KEY_RELEASE, KeyEvent

pytestmark = pytest.mark.macos

RIGHT_OPTION = 61
RIGHT_OPTION_BIT = 0x40


def test_mac_keycodes_use_x11_style_names() -> None:
    assert macos.mac_key_name(RIGHT_OPTION) == "Alt_R"
    assert macos.mac_key_name(54) == "Super_R"
    assert macos.mac_key_name(79) == "F18"
    assert macos.mac_key_name(18) == "1"  # digits, for transform shortcuts
    assert macos.mac_key_name(50) == "keycode:50"  # ` is not one Talkies names


def test_flags_changed_uses_the_device_specific_bit() -> None:
    assert macos.flags_changed_kind(RIGHT_OPTION, 0x80000 | RIGHT_OPTION_BIT, False) == KEY_PRESS
    # Left Option still held (generic Option flag set) while Right Option is released.
    assert macos.flags_changed_kind(RIGHT_OPTION, 0x80000 | 0x20, True) == KEY_RELEASE


def drain(listener: macos.MacHotkeyListener) -> None:
    while not listener._events.empty():
        listener._handle_event(listener._events.get_nowait())


def test_hold_right_option_starts_then_stops(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append, hold_key="Alt_R")
    clock = iter([10.0, 10.5])
    monkeypatch.setattr(macos.time, "monotonic", lambda: next(clock))
    listener._on_event(macos._FLAGS_CHANGED, RIGHT_OPTION, RIGHT_OPTION_BIT, False)
    drain(listener)
    listener._emit(listener.machine.tick(10.3))
    listener._on_event(macos._FLAGS_CHANGED, RIGHT_OPTION, 0, False)
    drain(listener)
    assert actions == ["start", "stop"]


def test_autorepeat_key_down_is_ignored() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None)
    listener._on_event(macos._KEY_DOWN, 0, 0, True)
    assert listener._events.empty()
    listener._on_event(macos._KEY_DOWN, 0, 0, False)
    event = listener._events.get_nowait()
    assert (event.kind, event.key, event.keycode) == (KEY_PRESS, "a", 0)


def test_option_letter_combination_does_not_start_dictation() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append, hold_key="Alt_R")
    for event in (
        KeyEvent(KEY_PRESS, "Alt_R", 1.0, RIGHT_OPTION),
        KeyEvent(KEY_PRESS, "e", 1.05, 14),
        KeyEvent(KEY_RELEASE, "e", 1.1, 14),
    ):
        listener._handle_event(event)
    listener._emit(listener.machine.tick(1.5))
    listener._handle_event(KeyEvent(KEY_RELEASE, "Alt_R", 1.6, RIGHT_OPTION))
    assert actions == []


def test_capture_records_a_lone_right_option() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None, capture_modifier_debounce_seconds=0)
    listener.begin_capture()
    listener._handle_event(KeyEvent(KEY_PRESS, "Alt_R", 1.0, RIGHT_OPTION))
    listener._handle_event(KeyEvent(KEY_RELEASE, "Alt_R", 1.1, RIGHT_OPTION))
    assert listener.capture_status() == {"state": "captured", "binding": "Alt_R"}


FN = 63
FN_FLAG = 0x800000
SPACE = 49
ESCAPE = 53
CONTROL_COMMAND = 0x40000 | 0x100000


def drain_all(listener: macos.MacHotkeyListener) -> None:
    """Run what run_forever() does with queued tap events."""
    while not listener._events.empty():
        item = listener._events.get_nowait()
        if isinstance(item, str):
            listener._emit([macos.HotkeyAction(item, 0.0)])
        else:
            listener._handle_event(item)


def test_wispr_flow_defaults_on_macos() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None)
    assert listener.hold_key == "Fn"
    assert listener.machine.lock_key == "space"
    assert listener.machine.cancel_key == "Escape"
    assert listener.recommendation() == "Fn"
    assert next(iter(macos.MAC_KEY_LABELS)) == "Fn"


def test_fn_flags_changed_is_a_press_then_release() -> None:
    assert macos.flags_changed_kind(FN, FN_FLAG | 0x100, False) == KEY_PRESS
    assert macos.flags_changed_kind(FN, 0x100, True) == KEY_RELEASE


def test_hold_fn_starts_then_stops(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    clock = iter([10.0, 10.5])
    monkeypatch.setattr(macos.time, "monotonic", lambda: next(clock))
    assert listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False) is True
    drain_all(listener)
    listener._emit(listener.machine.tick(10.3))
    assert listener._on_event(macos._FLAGS_CHANGED, FN, 0, False) is True
    drain_all(listener)
    assert actions == ["start", "stop"]


def test_fn_space_locks_and_swallows_the_space(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    clock = iter([1.0, 1.05, 1.1, 1.2, 1.3, 5.0, 5.1])
    monkeypatch.setattr(macos.time, "monotonic", lambda: next(clock))
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    assert listener._on_event(macos._KEY_DOWN, SPACE, FN_FLAG, False) is True
    # Auto-repeat and the key-up stay swallowed, even after Fn is released first.
    assert listener._on_event(macos._KEY_DOWN, SPACE, FN_FLAG, True) is True
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    assert listener._on_event(macos._KEY_UP, SPACE, 0, False) is True
    drain_all(listener)
    assert actions == ["start"]
    assert listener.machine.locked
    # Space without Fn reaches the app; the next Fn press stops and pastes.
    assert listener._on_event(macos._KEY_DOWN, SPACE, 0, False) is False
    assert listener._on_event(macos._KEY_UP, SPACE, 0, False) is False
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    drain_all(listener)
    assert actions == ["start", "stop"]


def test_space_is_not_swallowed_when_fn_release_was_missed(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    drain_all(listener)
    listener._emit(listener.machine.tick(time_after_start(listener)))
    # Fn's release never arrived, but the Space event's flags show Fn is up.
    assert listener._on_event(macos._KEY_DOWN, SPACE, 0, False) is False
    drain_all(listener)
    assert actions == ["start", "stop"]
    assert not listener.machine.locked


def time_after_start(listener: macos.MacHotkeyListener) -> float:
    return listener.machine._press_time + 1


def test_fn_arrow_does_not_start_or_swallow() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    # Arrow keys carry the SecondaryFn flag themselves (Fn+Up = Page Up).
    assert listener._on_event(macos._KEY_DOWN, 126, FN_FLAG | 0x200000, False) is False
    assert listener._on_event(macos._KEY_UP, 126, FN_FLAG | 0x200000, False) is False
    drain_all(listener)
    listener._emit(listener.machine.tick(time_after_start(listener)))
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    drain_all(listener)
    assert actions == []


def test_arrow_alone_does_not_look_like_fn() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    assert listener._on_event(macos._KEY_DOWN, 126, FN_FLAG | 0x200000, False) is False
    listener._on_event(macos._KEY_UP, 126, FN_FLAG | 0x200000, False)
    drain_all(listener)
    listener._emit(listener.machine.tick(100.0))
    assert actions == []
    assert "Fn" not in listener._down_tokens


def test_escape_cancels_and_is_swallowed_only_while_recording() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False
    assert listener._on_event(macos._KEY_UP, ESCAPE, 0, False) is False
    drain_all(listener)
    assert actions == []
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    drain_all(listener)
    listener._emit(listener.machine.tick(time_after_start(listener)))
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, FN_FLAG, False) is True
    assert listener._on_event(macos._KEY_UP, ESCAPE, FN_FLAG, False) is True
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    drain_all(listener)
    assert actions == ["start", "cancel"]
    # Recording is over: Esc reaches apps again.
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False


def test_escape_declines_a_question_and_only_while_one_is_up() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    up = [True]
    listener.question_up = lambda: up[0]
    # Esc with a modifier is another shortcut, and one held down since before is the app's.
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, CONTROL_COMMAND, False) is False
    listener._on_event(macos._KEY_UP, ESCAPE, CONTROL_COMMAND, False)
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, True) is False
    drain_all(listener)
    assert actions == []
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is True
    up[0] = False
    # The app in front hears nothing of that press, its key-up included.
    assert listener._on_event(macos._KEY_UP, ESCAPE, 0, False) is True
    drain_all(listener)
    assert actions == ["decline_question"]
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False


def test_escape_leaves_a_held_dictation_and_still_reaches_the_app() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    held, asked = [True], [True]
    listener.held_up, listener.question_up = lambda: held[0], lambda: asked[0]
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is True  # the question's
    assert listener._on_event(macos._KEY_UP, ESCAPE, 0, False) is True
    asked[0] = False
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, CONTROL_COMMAND, False) is False
    listener._on_event(macos._KEY_UP, ESCAPE, CONTROL_COMMAND, False)
    drain_all(listener)
    assert actions == ["decline_question"]
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, True) is False  # a repeat says nothing
    assert listener._on_event(macos._KEY_UP, ESCAPE, 0, False) is False
    held[0] = False
    listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False)
    drain_all(listener)
    assert actions == ["decline_question", "leave_held"]


def test_lone_fn_is_hidden_from_the_system_when_it_is_the_hold_key() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    assert listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False) is True
    assert listener._on_event(macos._FLAGS_CHANGED, FN, 0, False) is True
    drain_all(listener)
    assert "Fn" not in listener._down_tokens


def test_globe_key_event_is_hidden_with_fn() -> None:
    # A tap or double tap of fn also sends keycode 179 down/up; that opens the emoji picker.
    listener = macos.MacHotkeyListener(lambda _command: None)
    for _ in range(2):
        assert listener._on_event(macos._KEY_DOWN, macos._GLOBE_KEYCODE, 0x100, False) is True
        assert listener._on_event(macos._KEY_UP, macos._GLOBE_KEYCODE, 0x100, False) is True
    drain_all(listener)
    assert not listener._down_tokens
    listener.set_hold_key("Alt_R")
    assert listener._on_event(macos._KEY_DOWN, macos._GLOBE_KEYCODE, 0x100, False) is False


def test_fn_passes_through_when_another_hold_key_is_chosen() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None, hold_key="Alt_R")
    assert listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False) is False
    listener.set_hold_key("Fn")
    assert listener._on_event(macos._FLAGS_CHANGED, FN, 0, False) is True


def test_fn_is_not_hidden_while_the_dashboard_captures_a_key() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None)
    listener.begin_capture()
    assert listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False) is False


def test_control_command_v_and_c_are_swallowed_and_emitted() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    for keycode, command in ((9, "paste_last"), (8, "copy_last")):
        flags = CONTROL_COMMAND | 0x8 | 0x1  # left Command and left Control device bits
        assert listener._on_event(macos._KEY_DOWN, keycode, flags, False) is True
        assert listener._on_event(macos._KEY_DOWN, keycode, flags, True) is True
        assert listener._on_event(macos._KEY_UP, keycode, 0, False) is True
        drain_all(listener)
        assert actions[-1] == command
    assert actions == ["paste_last", "copy_last"]
    # Plain Command+V, and Control+Command+Shift+V, pass through untouched.
    assert listener._on_event(macos._KEY_DOWN, 9, 0x100000, False) is False
    assert listener._on_event(macos._KEY_DOWN, 9, CONTROL_COMMAND | 0x20000, False) is False
    drain_all(listener)
    assert actions == ["paste_last", "copy_last"]


def test_nothing_is_swallowed_while_capturing_a_new_key() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None, capture_modifier_debounce_seconds=0)
    listener.begin_capture()
    assert listener._on_event(macos._KEY_DOWN, 9, CONTROL_COMMAND, False) is False
    listener._on_event(macos._KEY_UP, 9, CONTROL_COMMAND, False)
    drain_all(listener)
    assert listener.capture_status() == {"state": "captured", "binding": "v"}


def test_set_hold_key_moves_the_space_lock_to_the_new_key() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None)
    listener.set_hold_key("Alt_R")
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    assert listener._on_event(macos._KEY_DOWN, SPACE, FN_FLAG, False) is False
    assert listener._on_event(macos._KEY_UP, SPACE, FN_FLAG, False) is False
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    listener._on_event(macos._FLAGS_CHANGED, RIGHT_OPTION, 0x80000 | RIGHT_OPTION_BIT, False)
    assert listener._on_event(macos._KEY_DOWN, SPACE, 0x80000 | RIGHT_OPTION_BIT, False) is True
    drain_all(listener)
    assert listener.machine.locked


def test_fn_key_system_action_reads_the_globe_preference() -> None:
    def fake(value: str | None):
        def run(*_args, **_kwargs):
            if value is None:
                return SimpleNamespace(returncode=1, stdout="", stderr="does not exist")
            return SimpleNamespace(returncode=0, stdout=f"{value}\n", stderr="")

        return run

    assert macos.fn_key_system_action(fake(None)) == "Show Emoji & Symbols"
    assert macos.fn_key_system_action(fake("0")) is None
    assert macos.fn_key_system_action(fake("1")) == "Change Input Source"
    assert macos.fn_key_system_action(fake("3")).startswith("Start Dictation")

    def missing(*_args, **_kwargs):
        raise FileNotFoundError

    assert macos.fn_key_system_action(missing) is None


def test_paste_last_and_copy_last_deliver_the_latest_dictation(tmp_path, monkeypatch) -> None:
    from talkies.config import Config
    from talkies.daemon import TalkiesService

    for variable in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(variable, str(tmp_path / variable))
    monkeypatch.setattr("talkies.daemon.notify", lambda *_args, **_kwargs: None)
    instance = TalkiesService(Config())
    delivered: list[tuple[str, bool]] = []
    instance.injector = SimpleNamespace(
        inject=lambda text, *, paste=True, target_window_id=None: delivered.append((text, paste))
    )
    assert instance.handle({"command": "paste_last"})["ok"] is False
    saved = {"audio_path": None, "note_path": None, "metadata": {}}
    instance.store.save(mode="dictation", text="older", status="pasted", **saved)
    latest = instance.store.save(mode="dictation", text="latest", status="cancelled", **saved)
    instance.store.save(mode="note", text="a note", status="saved", **saved)
    instance.store.save(mode="dictation", text="", status="saved", **saved)
    result = instance.handle({"command": "paste_last", "mode": "dictation"})
    assert result["transcript_id"] == latest
    assert instance.handle({"command": "copy_last"})["delivery"] == "clipboard"
    assert delivered == [("latest", True), ("latest", False)]


def test_avfoundation_recording_command() -> None:
    command = audio.recording_command(Path("voice.wav"), AudioConfig(), macos=True)
    assert command[command.index("-f") + 1] == "avfoundation"
    assert command[command.index("-i") + 1] == ":default"


def test_meeting_mixes_loopback_device_on_macos() -> None:
    command = audio.recording_command(
        Path("m.wav"), AudioConfig(), True, "BlackHole 2ch", macos=True
    )
    inputs = [command[i + 1] for i, part in enumerate(command) if part == "-i"]
    assert inputs == [":default", ":BlackHole 2ch"]


def test_loopback_device_is_found_in_avfoundation_listing(monkeypatch) -> None:
    listing = "\n".join(
        [
            "[AVFoundation indev @ 0x1] AVFoundation video devices:",
            "[AVFoundation indev @ 0x1] [0] FaceTime HD Camera",
            "[AVFoundation indev @ 0x1] AVFoundation audio devices:",
            "[AVFoundation indev @ 0x1] [0] MacBook Air Microphone",
            "[AVFoundation indev @ 0x1] [1] BlackHole 2ch",
        ]
    )
    monkeypatch.setattr(audio, "IS_MACOS", True)

    def run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr=listing)

    assert audio.avfoundation_audio_devices(run) == ["MacBook Air Microphone", "BlackHole 2ch"]
    assert audio.default_monitor_source(run) == "BlackHole 2ch"


class FakeMac:
    def __init__(self, *, trusted: bool = True, clipboard: str = "previous") -> None:
        self.trusted = trusted
        self.clipboard = clipboard
        self.writes: list[str] = []
        self.pastes = 0

    def install(self, monkeypatch) -> None:
        monkeypatch.setattr(injector, "IS_MACOS", True)
        monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": self.trusted})
        monkeypatch.setattr(macos, "read_clipboard", lambda: self.clipboard)
        monkeypatch.setattr(macos, "write_clipboard", self.write)
        monkeypatch.setattr(macos, "frontmost_app", lambda: ("42", "Notes"))
        monkeypatch.setattr(macos, "send_paste", self.paste)
        # The pasteboard as AppKit shows it: never the real one in a test.
        monkeypatch.setattr(injector, "_general_pasteboard", lambda: self)
        monkeypatch.setattr(injector, "_mac_pasteboard_items", lambda _board: self.items())
        monkeypatch.setattr(injector, "_mac_restore_pasteboard", self.restore)
        self.count = 0

    def write(self, text: str, *, temporary: bool = False) -> bool:
        self.writes.append(text)
        self.clipboard = text
        self.count += 1
        return True

    def changeCount(self) -> int:  # noqa: N802 - NSPasteboard's name
        return self.count

    def items(self) -> list[dict[str, object]]:
        return [{"public.utf8-plain-text": self.clipboard}] if self.clipboard else []

    def restore(self, _board, saved) -> None:
        self.clipboard = saved[0]["public.utf8-plain-text"] if saved else ""
        self.count += 1

    def paste(self) -> None:
        self.pastes += 1


def test_mac_paste_restores_the_clipboard(monkeypatch) -> None:
    fake = FakeMac()
    fake.install(monkeypatch)
    injector.TextInjector(restore_delay_ms=0).inject("hello", target_window_id="42")
    assert fake.pastes == 1
    assert fake.writes == ["hello"] and fake.clipboard == "previous"


def test_mac_paste_without_accessibility_leaves_text_on_clipboard(monkeypatch) -> None:
    fake = FakeMac(trusted=False)
    fake.install(monkeypatch)
    with pytest.raises(injector.InjectionError, match="Accessibility"):
        injector.TextInjector(restore_delay_ms=0).inject("hello")
    assert fake.pastes == 0
    assert fake.clipboard == "hello"


def test_launch_agent_runs_the_daemon_and_restarts_on_crash(tmp_path) -> None:
    agent = install._launch_agent(tmp_path / "daemon.log")
    assert agent["Label"] == install.LAUNCH_AGENT_LABEL
    assert agent["ProgramArguments"][-2:] == ["talkies", "daemon"]
    assert agent["KeepAlive"] == {"SuccessfulExit": False}
    assert "/opt/homebrew/bin" in agent["EnvironmentVariables"]["PATH"]


def test_running_fn_dictation_apps_reports_wispr_flow() -> None:
    def run(command, **_kwargs):
        return SimpleNamespace(returncode=0 if command[-1] == "Wispr Flow" else 1)

    assert macos.running_fn_dictation_apps(run) == ["Wispr Flow"]


def test_mac_paste_without_accessibility_is_a_permission_error(monkeypatch) -> None:
    FakeMac(trusted=False).install(monkeypatch)
    with pytest.raises(injector.AccessibilityRequired):
        injector.TextInjector(restore_delay_ms=0).inject("hello")


def test_mac_undo_sends_command_z(monkeypatch) -> None:
    FakeMac().install(monkeypatch)
    undos: list[bool] = []
    monkeypatch.setattr(macos, "send_undo", lambda: undos.append(True) or True)
    injector.TextInjector().undo()
    assert undos == [True]


def test_mac_undo_needs_accessibility(monkeypatch) -> None:
    FakeMac(trusted=False).install(monkeypatch)
    monkeypatch.setattr(macos, "send_undo", lambda: pytest.fail("must not send keys"))
    with pytest.raises(injector.AccessibilityRequired):
        injector.TextInjector().undo()


def test_undo_and_paste_post_command_key_codes(monkeypatch) -> None:
    sent: list[int] = []
    monkeypatch.setattr(macos, "_send_command_key", sent.append)
    macos.send_paste()
    macos.send_copy()
    macos.send_undo()
    assert sent == [9, 8, 6]  # kVK_ANSI_V, _C and _Z: a US keyboard


def test_open_accessibility_settings_opens_the_privacy_pane() -> None:
    calls: list[list[str]] = []
    macos.open_accessibility_settings(lambda command, **_kwargs: calls.append(command))
    assert calls == [
        ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"]
    ]


def test_control_command_m_pastes_the_meeting_so_far() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    flags = CONTROL_COMMAND | 0x8 | 0x1
    assert listener._on_event(macos._KEY_DOWN, 46, flags, False) is True
    assert listener._on_event(macos._KEY_UP, 46, 0, False) is True
    drain_all(listener)
    assert actions == ["paste_context"]
    # Command+M (minimise) is not touched.
    assert listener._on_event(macos._KEY_DOWN, 46, 0x100000, False) is False


def test_control_command_l_shows_or_hides_the_live_panel() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    assert listener._on_event(macos._KEY_DOWN, 37, CONTROL_COMMAND, False) is True
    assert listener._on_event(macos._KEY_UP, 37, 0, False) is True
    drain_all(listener)
    assert actions == ["live_panel"]
    # Command+L (an address bar, a Go to Line) is not touched.
    assert listener._on_event(macos._KEY_DOWN, 37, 0x100000, False) is False
    assert macos.mac_key_name(37) == "l"


N_KEY = 45


def test_fn_n_records_a_note_and_the_n_never_reaches_the_app(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    assert listener.machine.note_key == "n"
    clock = iter([1.0, 1.05, 1.1, 1.2, 3.0, 3.1, 5.0])
    monkeypatch.setattr(macos.time, "monotonic", lambda: next(clock))
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    assert listener._on_event(macos._KEY_DOWN, N_KEY, FN_FLAG, False) is True
    assert listener._on_event(macos._KEY_DOWN, N_KEY, FN_FLAG, True) is True  # auto-repeat
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    assert listener._on_event(macos._KEY_UP, N_KEY, 0, False) is True
    drain_all(listener)
    assert actions == ["record_note"]
    # N without fn is typing; the next fn press saves the note.
    assert listener._on_event(macos._KEY_DOWN, N_KEY, 0, False) is False
    assert listener._on_event(macos._KEY_UP, N_KEY, 0, False) is False
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    drain_all(listener)
    assert actions == ["record_note", "stop"]


def test_the_note_key_follows_the_setting() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append, note_key="j")
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    assert listener._on_event(macos._KEY_DOWN, N_KEY, FN_FLAG, False) is False
    assert listener._on_event(macos._KEY_DOWN, 38, FN_FLAG, False) is True  # J
    drain_all(listener)
    assert actions == ["record_note"]
    # Off, or a key the tap can't name: fn + N is left to macOS.
    for off in (None, "keycode:300"):
        listener = macos.MacHotkeyListener(lambda _command: None, note_key=off)
        assert listener.machine.note_key is None
        listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
        assert listener._on_event(macos._KEY_DOWN, N_KEY, FN_FLAG, False) is False


P_KEY = 35


def test_control_command_p_pauses_only_what_can_be_paused() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    # Nothing to pause: the app in front has the key.
    assert listener._on_event(macos._KEY_DOWN, P_KEY, CONTROL_COMMAND, False) is False
    listener._on_event(macos._KEY_UP, P_KEY, 0, False)
    listener.pausable = lambda: True
    for _ in range(2):  # pause, then go on
        assert listener._on_event(macos._KEY_DOWN, P_KEY, CONTROL_COMMAND, False) is True
        assert listener._on_event(macos._KEY_DOWN, P_KEY, CONTROL_COMMAND, True) is True
        assert listener._on_event(macos._KEY_UP, P_KEY, 0, False) is True
    assert listener._on_event(macos._KEY_DOWN, P_KEY, 0x100000, False) is False  # ⌘P prints
    drain_all(listener)
    assert actions == ["toggle_pause", "toggle_pause"]


def test_the_pause_key_follows_the_setting() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    listener.pausable = lambda: True
    listener.set_pause_key("j")
    assert listener._on_event(macos._KEY_DOWN, P_KEY, CONTROL_COMMAND, False) is False
    assert listener._on_event(macos._KEY_DOWN, 38, CONTROL_COMMAND, False) is True
    drain_all(listener)
    assert actions == ["toggle_pause"]
    listener.set_pause_key(None)
    listener._on_event(macos._KEY_UP, 38, 0, False)
    assert listener._on_event(macos._KEY_DOWN, 38, CONTROL_COMMAND, False) is False


J_KEY = 38


def test_control_command_j_is_talkies_only_while_an_agent_waits() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    # Nobody waits: Xcode's Jump to Definition, for one, has the key.
    assert listener._on_event(macos._KEY_DOWN, J_KEY, CONTROL_COMMAND, False) is False
    listener._on_event(macos._KEY_UP, J_KEY, 0, False)
    listener.agents_wait = lambda: True
    assert listener._on_event(macos._KEY_DOWN, J_KEY, CONTROL_COMMAND, False) is True
    assert listener._on_event(macos._KEY_DOWN, J_KEY, CONTROL_COMMAND, True) is True
    assert listener._on_event(macos._KEY_UP, J_KEY, 0, False) is True
    assert listener._on_event(macos._KEY_DOWN, J_KEY, 0x100000, False) is False  # ⌘J
    drain_all(listener)
    assert actions == ["next_agent"]
    listener._on_event(macos._KEY_UP, J_KEY, 0, False)
    listener.set_agent_key("g")
    assert listener._on_event(macos._KEY_DOWN, J_KEY, CONTROL_COMMAND, False) is False
    assert listener._on_event(macos._KEY_DOWN, 5, CONTROL_COMMAND, False) is True
    listener._on_event(macos._KEY_UP, 5, 0, False)
    listener.set_agent_key(None)
    assert listener._on_event(macos._KEY_DOWN, 5, CONTROL_COMMAND, False) is False


def test_a_digit_answers_a_question_that_offers_as_many(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    now, offers = [100.0], [3]
    monkeypatch.setattr(macos.time, "monotonic", lambda: now[0])
    listener.offers = lambda: offers[0]

    def press(keycode: int, flags: int = 0, *, repeat: bool = False) -> bool:
        taken = listener._on_event(macos._KEY_DOWN, keycode, flags, repeat)
        assert listener._on_event(macos._KEY_UP, keycode, flags, False) is taken
        now[0] += 5
        drain_all(listener)
        return taken

    two, four, pad_three = 19, 21, 85
    assert press(two) and press(pad_three)
    assert actions == ["answer_2", "answer_3"]
    assert not press(four)  # there is no fourth
    assert not press(two, 0x100000) and not press(two, repeat=True)  # ⌘2, and one held before
    # In the middle of typing "x = 2" a digit is the app's.
    press(7)
    now[0] -= 4
    assert not press(two)
    assert press(two)
    offers[0] = 0
    assert not press(two)
    assert actions == ["answer_2", "answer_3", "answer_2"]


def test_escape_is_the_apps_while_a_recording_is_paused(monkeypatch) -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    clock = iter([1.0, 1.05, 1.1, 1.2, 1.3, 5.0, 5.1, 6.0, 6.1, 7.0, 7.1])
    monkeypatch.setattr(macos.time, "monotonic", lambda: next(clock))
    listener._on_event(macos._FLAGS_CHANGED, FN, FN_FLAG, False)
    listener._on_event(macos._KEY_DOWN, SPACE, FN_FLAG, False)
    listener._on_event(macos._KEY_UP, SPACE, FN_FLAG, False)
    listener._on_event(macos._FLAGS_CHANGED, FN, 0, False)
    drain_all(listener)
    assert actions == ["start"] and listener.recording
    paused = [True]
    listener.resting = lambda: paused[0]
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False
    listener._on_event(macos._KEY_UP, ESCAPE, 0, False)
    drain_all(listener)
    assert actions == ["start"] and listener.recording  # what was said is still there
    paused[0] = False
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is True
    drain_all(listener)
    assert actions == ["start", "cancel"]
