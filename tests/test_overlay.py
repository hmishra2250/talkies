from __future__ import annotations

import queue
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from talkies import overlay, reader_card, second_pill


class FakeProcess:
    def __init__(self, *, alive: bool = True) -> None:
        self.alive = alive
        self.terminated = False

    def is_alive(self) -> bool:
        return self.alive

    def join(self, timeout: float | None = None) -> None:
        return None

    def terminate(self) -> None:
        self.terminated = True
        self.alive = False


def test_recording_state_defaults_to_cancelable() -> None:
    state = overlay._normalise_state("recording")

    assert state["status"] == "recording"
    assert state["message"] == "Listening"
    assert state["show_cancel"] is True
    assert state["auto_hide_ms"] == 0


def test_ready_state_hides_without_cancel() -> None:
    state = overlay._normalise_state({"status": "ready", "message": "Pasted", "detail": "12 words"})

    assert state["message"] == "Pasted"
    assert state["detail"] == "12 words"
    assert state["show_cancel"] is False
    assert state["auto_hide_ms"] > 0


def test_handle_publish_enqueues_normalised_state() -> None:
    states: queue.Queue[dict[str, Any]] = queue.Queue()
    actions: queue.Queue[str] = queue.Queue()
    handle = overlay.OverlayHandle(
        state_queue=states,
        action_queue=actions,
        process=FakeProcess(),
        reader_thread=None,
        callback=lambda _action: None,
    )

    handle.publish({"status": "transcribing", "detail": "small.en"})

    state = states.get_nowait()
    assert state["status"] == "transcribing"
    assert state["message"] == "Transcribing"
    assert state["detail"] == "small.en"
    assert state["show_cancel"] is False


def test_action_reader_forwards_cancel_without_escape_binding() -> None:
    states: queue.Queue[object] = queue.Queue()
    actions: queue.Queue[str] = queue.Queue()
    received: list[str] = []
    handle = overlay.OverlayHandle(
        state_queue=states,
        action_queue=actions,
        process=FakeProcess(),
        reader_thread=None,
        callback=received.append,
    )
    actions.put("cancel")
    actions.put(overlay._STOP)

    overlay._read_actions(handle)

    assert received == ["cancel"]


def test_stop_signals_overlay_and_terminates_stubborn_process() -> None:
    states: queue.Queue[str] = queue.Queue()
    actions: queue.Queue[str] = queue.Queue()
    process = FakeProcess()
    handle = overlay.OverlayHandle(
        state_queue=states,
        action_queue=actions,
        process=process,
        reader_thread=None,
        callback=lambda _action: None,
    )

    handle.stop()

    assert states.get_nowait() == overlay._STOP
    assert actions.get_nowait() == overlay._STOP
    assert process.terminated is True


def test_start_overlay_falls_back_to_noop_when_process_cannot_start(monkeypatch) -> None:
    overlay.stop_overlay()
    monkeypatch.setenv("TALKIES_PILL", "tk")  # not the GTK pill, on a Linux host

    def fail_context(_method: str) -> object:
        raise RuntimeError("spawn unavailable")

    monkeypatch.setattr(overlay.multiprocessing, "get_context", fail_context)

    handle = overlay.start_overlay(lambda _action: None)
    overlay.publish("recording")

    assert handle.process is None
    assert handle.running is False

    overlay.stop_overlay()


def test_old_statuses_derive_kinds_and_defaults() -> None:
    expected = {
        "recording": ("live", "Listening", "cancel", 0),
        "transcribing": ("work", "Transcribing", "", 0),
        "ready": ("info", "Ready", "", 1400),
        "cancelled": ("quiet", "Cancelled", "", 1400),
    }
    for status, (kind, message, action, auto_hide) in expected.items():
        state = overlay._normalise_state(status)
        assert state["kind"] == kind, status
        assert state["status"] == status
        assert state["message"] == message
        assert state["action"] == action
        assert state["show_cancel"] is (action == "cancel")
        assert state["auto_hide_ms"] == auto_hide


def test_every_state_carries_the_full_contract() -> None:
    keys = {
        "kind",
        "status",
        "message",
        "detail",
        "action",
        "second_action",
        "show_cancel",
        "auto_hide_ms",
        "started_at",
        "side",
    }
    for kind in overlay.KINDS:
        state = overlay._normalise_state({"kind": kind})
        own = {
            "question": {"hint"},
            second_pill.FIXED: {"old"},
            second_pill.CHOOSE: {"places"},
            reader_card.KIND: {"follows", "paused", "place", "speed", "word"},
        }.get(kind, set())
        assert set(state) == keys | own, kind
        assert state["kind"] == kind
        assert state["message"]


def test_kind_defaults_for_messages_actions_and_timing() -> None:
    expected = {
        "live": ("recording", "Listening", "cancel", 0),
        "handsfree": ("recording", "Hands-free", "stop", 0),
        "work": ("transcribing", "Transcribing", "", 0),
        "done": ("ready", "Done", "", 1500),
        "quiet": ("cancelled", "Cancelled", "", 1400),
        "error": ("ready", "Something went wrong", "", 6000),
        "info": ("ready", "Ready", "", 1400),
    }
    for kind, (status, message, action, auto_hide) in expected.items():
        state = overlay._normalise_state({"kind": kind})
        assert (state["status"], state["message"], state["action"], state["auto_hide_ms"]) == (
            status,
            message,
            action,
            auto_hide,
        ), kind
        assert state["show_cancel"] is (action in {"cancel", "stop"})


def test_done_offers_undo_only_after_a_paste() -> None:
    pasted = overlay._normalise_state(
        {"kind": "done", "message": "42 words", "detail": "→ Mail", "pasted": True}
    )
    assert pasted["action"] == "undo_paste"
    assert pasted["show_cancel"] is False
    assert pasted["detail"] == "→ Mail"
    copied = overlay._normalise_state({"kind": "done", "message": "Note saved"})
    assert copied["action"] == ""


def test_explicit_action_wins_and_unknown_actions_are_dropped() -> None:
    error = overlay._normalise_state(
        {"kind": "error", "message": "Allow Accessibility", "action": "open_permissions"}
    )
    assert error["action"] == "open_permissions"
    assert error["show_cancel"] is False
    offer = overlay._normalise_state(
        {"kind": "info", "message": "Zoom call", "action": "record_meeting"}
    )
    assert offer["action"] == "record_meeting"  # the daemon starts a meeting recording
    assert overlay._normalise_state({"kind": "live", "action": "rm -rf"})["action"] == ""
    assert overlay._normalise_state({"kind": "live", "action": None})["action"] == ""


def test_kind_aliases_and_unknown_kinds() -> None:
    assert overlay._normalise_state({"kind": "err"})["kind"] == "error"
    assert overlay._normalise_state({"kind": "hands_free"})["kind"] == "handsfree"
    # An unknown kind falls back to the status, then to info.
    assert overlay._normalise_state({"kind": "sparkle", "status": "recording"})["kind"] == "live"
    assert overlay._normalise_state({"kind": "sparkle"})["kind"] == "info"


def test_old_show_cancel_flag_still_controls_the_button() -> None:
    assert overlay._normalise_state({"status": "recording", "show_cancel": False})["action"] == ""
    forced = overlay._normalise_state({"status": "ready", "show_cancel": True})
    assert forced["action"] == "cancel"
    assert forced["show_cancel"] is True


def test_hidden_status_hides_without_actions() -> None:
    state = overlay._normalise_state("hidden")
    assert state["status"] == "hidden"
    assert state["message"] == ""
    assert state["action"] == ""
    assert state["auto_hide_ms"] == 0


def test_started_at_is_kept_only_for_live_kinds() -> None:
    live = overlay._normalise_state({"kind": "handsfree", "started_at": 1700000000.5})
    assert live["started_at"] == 1700000000.5
    assert overlay._normalise_state({"kind": "work", "started_at": 5})["started_at"] == 0.0
    assert overlay._normalise_state({"kind": "live", "started_at": "soon"})["started_at"] == 0.0


def test_explicit_auto_hide_overrides_the_kind_default() -> None:
    assert overlay._normalise_state({"kind": "done", "auto_hide_ms": 0})["auto_hide_ms"] == 0
    assert overlay._normalise_state({"kind": "error", "auto_hide_ms": -5})["auto_hide_ms"] == 0


def test_osd_label_shares_one_left_edge_in_every_state() -> None:
    layouts = [
        overlay._osd_layout(70, level=True, meta_width=38, button_width=32),  # live
        overlay._osd_layout(95, level=False, meta_width=0, button_width=0),  # work
        overlay._osd_layout(72, level=False, meta_width=50, button_width=54),  # done
        overlay._osd_layout(140, level=False, meta_width=0, button_width=0),  # quiet
        overlay._osd_layout(150, level=False, meta_width=0, button_width=56),  # error
    ]
    assert {layout.label_x for layout in layouts} == {16 + 20 + 12}
    assert all(layout.width >= 252 for layout in layouts)


def test_osd_layout_right_aligns_everything_after_the_label() -> None:
    short = overlay._osd_layout(40, level=False, meta_width=30, button_width=54)
    assert short.width == 252
    assert short.button_x == 252 - 8 - 54
    assert short.meta_right == short.button_x - 12
    live = overlay._osd_layout(70, level=True, meta_width=38, button_width=32)
    assert live.width == 16 + 20 + 12 + 70 + 12 + 84 + 12 + 38 + 12 + 32 + 8
    assert live.level_x == live.label_x + 70 + 12
    assert live.meta_right == live.level_x + 84 + 12 + 38
    bare = overlay._osd_layout(300, level=False, meta_width=0, button_width=0)
    assert bare.width == 48 + 300 + 20
    assert (bare.level_x, bare.meta_right, bare.button_x) == (None, None, None)


def test_capsule_shape_is_fully_rounded_and_symmetric() -> None:
    insets = overlay._capsule_insets(48)
    assert insets == insets[::-1]
    assert insets[23] == insets[24] == 0
    assert insets[0] > 15
    rects = overlay._capsule_rects(252, 48)
    assert sum(h for _x, _y, _w, h in rects) == 48
    assert all(x + w == 252 - x for x, _y, w, _h in rects)


def test_capsule_ring_follows_the_edge_without_gaps() -> None:
    width, height = 252, 48
    insets = overlay._capsule_insets(height)
    pixels = {
        (x + dx, y) for x, y, w, _h in overlay._capsule_ring(width, height) for dx in range(w)
    }
    for row, inset in enumerate(insets):
        assert (inset, row) in pixels and (width - 1 - inset, row) in pixels
    assert all((x, 0) in pixels for x in range(insets[0], width - insets[0]))


def test_osd_clock_and_level_animation() -> None:
    assert overlay.clock_text(4.9) == "0:04"
    assert overlay.clock_text(72) == "1:12"
    assert overlay.clock_text(-3) == "0:00"
    assert overlay._osd_level(0.0) == overlay._osd_level(1.0) == 0.22
    assert overlay._osd_level(0.8) == 0.92
    assert all(0.2 <= overlay._osd_level(step / 50) <= 0.93 for step in range(50))


# ---- the pill's content (docs/design-system/v2, "The pill") ------------------------------------


def _content(state: dict[str, Any], **options: Any) -> overlay.PillContent:
    content = overlay.pill_content(state, **options)
    assert content is not None
    return content


def test_listening_is_symbols_only_and_esc_cancels() -> None:
    content = _content({"kind": "live", "message": "Listening", "action": "cancel"})

    assert (content.shape, content.text, content.clock) == ("listening", "", False)
    # No ✕ on the pill: Esc cancels and the talk key stops.
    assert (content.action, content.control) == ("", "")
    assert content.spoken == "Listening"


def test_listening_with_labels_is_the_optional_variant() -> None:
    content = _content({"kind": "live"}, labels=True)

    assert (content.shape, content.text) == ("listening", "Listening")


def test_voice_note_and_meeting_keep_their_words_and_the_clock() -> None:
    content = _content({"kind": "live", "message": "Voice note", "started_at": 5.0})

    assert (content.shape, content.text, content.clock) == ("listening", "Voice note", True)


def test_hands_free_has_the_clock_and_a_stop_button() -> None:
    content = _content({"kind": "handsfree", "message": "Hands-free"})

    assert (content.shape, content.text, content.clock) == ("listening", "", True)
    assert (content.action, content.control, content.control_name) == ("stop", "stop", "Stop")
    assert content.spoken == "Listening hands-free"


def test_working_is_three_dots_without_the_default_word() -> None:
    plain = _content({"kind": "work", "message": "Transcribing", "detail": "small.en"})
    named = _content({"kind": "work", "message": "Working on it", "detail": "llama3"})

    assert (plain.shape, plain.text, plain.detail, plain.spoken) == ("working", "", "", "Working")
    assert (named.shape, named.text, named.detail) == ("working", "Working on it", "")


def test_pasted_says_where_and_offers_undo() -> None:
    content = _content(
        {"kind": "done", "message": "42 words", "detail": "→ Mail", "action": "undo_paste"}
    )

    assert (content.shape, content.text, content.detail) == ("pasted", "Pasted in Mail", "")
    assert (content.control, content.control_text, content.action) == ("hint", "⌘Z", "undo_paste")
    assert content.spoken == "Pasted in Mail"
    assert _content({"kind": "done", "detail": "", "action": "undo_paste"}).text == "Pasted"


def test_a_note_on_the_paste_is_not_taken_for_where_it_went() -> None:
    # The Mac pill showed "Pasted in No local model running": only "→ App" names the app.
    spoken = _content(
        {
            "kind": "done",
            "message": "Pasted as spoken",
            "detail": "No local model running",
            "action": "undo_paste",
        }
    )
    assert (spoken.shape, spoken.text, spoken.detail) == ("pasted", "No local model running", "")
    assert spoken.control == "hint"
    rewritten = _content(
        {
            "kind": "done",
            "message": "12 words",
            "detail": "Rewritten for Slack",
            "action": "undo_paste",
        }
    )
    assert (rewritten.text, rewritten.detail) == ("Rewritten for Slack", "")
    missing = _content(
        {
            "kind": "done",
            "message": "10 words",
            "detail": "Words may be missing",
            "action": "undo_paste",
        }
    )
    assert (missing.shape, missing.text, missing.control) == (
        "pasted",
        "Words may be missing",
        "hint",
    )
    copied = _content({"kind": "done", "message": "Copied", "detail": "Words may be missing"})
    assert (copied.shape, copied.text, copied.detail) == (
        "copied",
        "Copied",
        "Words may be missing",
    )
    copied = _content(
        {"kind": "done", "message": "Copied as spoken", "detail": "No local model running"}
    )
    assert (copied.shape, copied.text, copied.detail) == (
        "copied",
        "Copied as spoken",
        "No local model running",
    )


def test_copied_is_a_clipboard() -> None:
    copied = _content({"kind": "done", "message": "42 words", "detail": "Copied"})
    meeting = _content({"kind": "done", "message": "Meeting copied", "detail": "12 lines"})

    assert (copied.shape, copied.text, copied.detail) == ("copied", "Copied", "")
    assert (meeting.shape, meeting.text, meeting.detail) == ("copied", "Meeting copied", "12 lines")


def test_other_results_are_a_check_and_their_words() -> None:
    content = _content({"kind": "done", "message": "Note saved", "detail": "42 words"})

    assert (content.shape, content.text, content.detail, content.control) == (
        "check",
        "Note saved",
        "42 words",
        "",
    )


def test_misses_and_errors_are_a_coral_dot() -> None:
    miss = _content({"kind": "quiet", "message": "Didn’t catch that", "detail": "Sound kept"})
    silent = _content({"kind": "quiet", "message": "Microphone is silent", "detail": "Check"})
    error = _content(
        {
            "kind": "error",
            "message": "Allow Accessibility",
            "detail": "Text is on the clipboard",
            "action": "open_permissions",
        }
    )

    assert (miss.shape, miss.text, miss.detail) == ("error", "Didn’t catch that", "")
    assert silent.shape == "error"
    assert (error.shape, error.text, error.detail) == (
        "error",
        "Allow Accessibility",
        "Text is on the clipboard",
    )
    assert (error.control, error.control_text) == ("chip", "Open")


def test_quiet_and_info_states_are_plain_words() -> None:
    cancelled = _content({"kind": "quiet", "message": "Cancelled", "detail": "Saved in history"})
    offer = _content(
        {
            "kind": "info",
            "message": "Zoom call",
            "detail": "Record this meeting?",
            "action": "record_meeting",
        }
    )

    assert (cancelled.shape, cancelled.text, cancelled.detail) == (
        "plain",
        "Cancelled",
        "Saved in history",
    )
    assert (offer.shape, offer.control, offer.control_text) == ("plain", "chip", "Record")
    assert offer.control_name == "Record this meeting"
    # A minute before a calendar meeting: Join opens its call and records it.
    join = _content(
        {
            "kind": "info",
            "message": "In 1 min: Weekly sync",
            "detail": "Join and record",
            "action": "join_meeting",
        }
    )
    assert (join.action, join.control, join.control_text) == ("join_meeting", "chip", "Join")
    assert join.control_name == "Join and record this meeting"


def test_hidden_state_has_no_pill_content() -> None:
    assert overlay.pill_content({"status": "hidden"}) is None


def test_every_kind_maps_to_a_known_shape_and_control() -> None:
    for kind in overlay.KINDS:
        for action in overlay.ACTIONS:
            content = _content({"kind": kind, "action": action})
            assert content.shape in overlay.PILL_SHAPES
            assert content.control in overlay.PILL_CONTROLS
            assert bool(content.control) == bool(content.action)
            # VoiceOver doesn't talk over what is being read aloud.
            assert bool(content.spoken) == (kind != reader_card.KIND), kind


def test_pill_row_matches_the_drawn_widths() -> None:
    # Listening: microphone 12 + bars 18; Working: dots 18 (centred at the 44 minimum).
    assert overlay.pill_row([12, 18]).width == 56
    working = overlay.pill_row([18])
    assert working.width == overlay.PILL_MIN_WIDTH == 44
    assert working.xs == (13,)
    # Hands-free: the stop button sits 5 pt nearer the end.
    hands_free = overlay.pill_row([12, 18, 24.5, 18], tight_end=True)
    assert hands_free.width == 10 + 12 + 6 + 18 + 6 + 24.5 + 6 + 18 - 5 + 10
    assert hands_free.xs == (10, 28, 52, 82.5)


def test_pill_always_goes_above_the_dock() -> None:
    visible = (0.0, 80.0, 1440.0, 800.0)  # the Dock takes the bottom 80

    assert overlay.pill_origin(visible, 56, (300.0, 500.0, 2.0, 16.0)) == (692, 90)
    # Always at the bottom: with the caret unknown, or low on the screen, too.
    assert overlay.pill_origin(visible, 56, None) == (692, 90)
    assert overlay.pill_origin(visible, 56, (300.0, 120.0, 2.0, 16.0)) == (692, 90)


def test_linux_font_registration_uses_fontconfig_and_never_raises() -> None:
    calls: list[tuple[Any, ...]] = []

    class FakeFontconfig:
        class _Fn:
            def __init__(self, name: str, result: Any) -> None:
                self.name, self.result = name, result

            def __call__(self, *args: Any) -> Any:
                calls.append((self.name, *args))
                return self.result

        FcConfigGetCurrent = _Fn("current", 1234)
        FcConfigAppFontAddFile = _Fn("add", 1)

    assert overlay._register_bundled_fonts(lambda _name: FakeFontconfig()) == {"label", "quiet"}
    assert calls[0] == ("current",)
    added = sorted(call[2].decode() for call in calls[1:])
    assert [Path(name).name for name in added] == [
        "AtkinsonHyperlegibleNext-Medium.ttf",
        "AtkinsonHyperlegibleNext-SemiBold.ttf",
    ]

    def missing(_name: str) -> Any:
        raise OSError("no fontconfig")

    assert overlay._register_bundled_fonts(missing) == set()


def _family_names(path: Path) -> set[str]:
    """The family names (name IDs 1 and 16) in a font's name table."""

    import struct

    data = path.read_bytes()
    (tables,) = struct.unpack(">H", data[4:6])
    for i in range(tables):
        tag, _sum, offset, _length = struct.unpack(">4sIII", data[12 + 16 * i : 28 + 16 * i])
        if tag == b"name":
            break
    _format, count, strings = struct.unpack(">HHH", data[offset : offset + 6])
    names = set()
    for i in range(count):
        record = data[offset + 6 + 12 * i : offset + 18 + 12 * i]
        platform, _enc, _lang, name_id, length, start = struct.unpack(">HHHHHH", record)
        if name_id in (1, 16) and platform == 3:
            raw = data[offset + strings + start : offset + strings + start + length]
            names.add(raw.decode("utf-16-be"))
    return names


def test_the_pill_fonts_are_static_cuts_named_as_tk_asks_for_them() -> None:
    web = Path(overlay.__file__).parent / "web" / "fonts" / "AtkinsonHyperlegibleNext.ttf"
    assert overlay.font_file_is_variable(web)  # the cause of the ghosted label
    for role, (_file, family) in overlay._PILL_FACES.items():
        path = overlay._pill_font_path(role)
        assert path.is_file() and not overlay.font_file_is_variable(path)
        assert family in _family_names(path)
        assert (path.parent / "AtkinsonHyperlegibleNext-OFL.txt").is_file()
    assert overlay.font_file_is_variable(Path("/no/such/font.ttf"))


def test_the_pill_never_asks_for_bold_from_a_variable_face() -> None:
    families = {"Cantarell", "Ubuntu Sans", "Noto Sans", "Adwaita Sans"}
    static = {"Cantarell", "Noto Sans"}  # Adwaita Sans and Ubuntu Sans are variable
    every = overlay.pill_fonts({"label", "quiet"}, families, static.__contains__)
    assert every == {
        "label": overlay.PillFont("Atkinson Hyperlegible Next SemiBold", "normal"),
        "quiet": overlay.PillFont("Atkinson Hyperlegible Next Medium", "normal"),
    }
    # Without the files: bold only from a static cut, so Cantarell, not Adwaita Sans.
    none = overlay.pill_fonts(set(), families, static.__contains__)
    assert none["label"] == overlay.PillFont("Cantarell", "bold")
    assert none["quiet"] == overlay.PillFont("Adwaita Sans", "normal")
    # Only variable faces: regular weight, never a smeared bold.
    variable = overlay.pill_fonts(set(), {"Adwaita Sans"}, lambda _f: False)
    assert variable["label"] == overlay.PillFont("Adwaita Sans", "normal")
    assert overlay.pill_fonts(set(), set(), lambda _f: True, "Sans")["label"] == (
        overlay.PillFont("Sans", "normal")
    )
    for registered in (set(), {"label"}, {"quiet"}, {"label", "quiet"}):
        for chosen in overlay.pill_fonts(registered, families, static.__contains__).values():
            assert chosen.weight == "normal" or chosen.family in static
            assert not (chosen.family.startswith("Atkinson") and chosen.weight == "bold")


def test_a_static_bold_is_told_from_a_variable_one(tmp_path: Path) -> None:
    web = Path(overlay.__file__).parent / "web" / "fonts" / "AtkinsonHyperlegibleNext.ttf"
    cut = overlay._pill_font_path("label")
    answers = {"Cantarell": f"Cantarell\n{cut}", "Ubuntu Sans": f"Ubuntu Sans\n{web}"}
    answers["Adwaita Sans"] = f"Noto Sans\n{cut}"  # substituted: not its own bold

    def run(cmd: list[str], **_kwargs: Any) -> Any:
        return SimpleNamespace(stdout=answers[cmd[-1].split(":")[0]])

    assert overlay._static_bold("Cantarell", run)
    assert not overlay._static_bold("Ubuntu Sans", run)
    assert not overlay._static_bold("Adwaita Sans", run)
    assert not overlay._static_bold("Inter", lambda *a, **k: (_ for _ in ()).throw(OSError()))


def test_the_pill_level_follows_the_microphone() -> None:
    assert overlay.mic_level(0.0) == 0.0
    assert overlay.mic_level(10 ** (-60 / 20)) == 0.0  # a quiet room: still
    assert overlay.mic_level(10 ** (-12 / 20)) == pytest.approx(1.0)  # close speech: full
    middle = overlay.mic_level(10 ** (-31 / 20))
    assert 0.4 < middle < 0.6
    assert overlay.level_update({"kind": "level", "level": 0.42}) == 0.42
    assert overlay.level_update({"kind": "level", "level": 7}) == 1.0
    assert overlay.level_update({"kind": "record", "message": "Listening"}) is None


def test_a_level_reaches_the_pill_as_a_level_not_as_a_ready_state() -> None:
    # The bug: publish() normalised the level into a state of unknown kind, which the pill
    # drew as "Ready", over "Listening", a dozen times a second.
    states: queue.Queue = queue.Queue()
    handle = overlay.OverlayHandle(states, queue.Queue(), None, None, lambda _action: None)
    handle.publish({"kind": "live", "message": "Listening…"})
    handle.publish({"kind": "level", "level": 0.6})
    first, second = states.get_nowait(), states.get_nowait()
    assert overlay.pill_content(first).shape == "listening"
    assert overlay.level_update(second) == 0.6
    assert second == {"kind": "level", "level": 0.6}


def test_the_linux_pill_sits_at_the_top_of_the_monitor_with_the_pointer() -> None:
    # ubunex: a 3440x1440 monitor above a 1920x1200 laptop panel, one 3440x2640 X screen; GNOME's
    # 32 px top bar is on the laptop (primary) panel only.
    listing = (
        "Monitors: 2\n 0: +*eDP-1 1920/344x1200/215+762+1440  eDP-1\n"
        " 1: +HDMI-1-0 3440/797x1440/334+0+0  HDMI-1-0\n"
    )
    monitors = overlay.x_monitors(lambda *a, **k: SimpleNamespace(stdout=listing))
    assert monitors == [(762, 1440, 1920, 1200), (0, 0, 3440, 1440)]
    props = {
        "_NET_CURRENT_DESKTOP": "_NET_CURRENT_DESKTOP(CARDINAL) = 1\n",
        "_GTK_WORKAREAS_D1": "_GTK_WORKAREAS_D1(CARDINAL) = "
        "0, 0, 3440, 1440, 762, 1472, 1920, 1168\n",
    }
    workareas = overlay.x_workareas(lambda cmd, **k: SimpleNamespace(stdout=props.get(cmd[2], "")))
    assert workareas == [(0, 0, 3440, 1440), (762, 1472, 1920, 1168)]
    laptop, big = monitors
    gap = overlay._OSD_TOP_GAP
    assert overlay.work_area(laptop, workareas) == (762, 1472, 1920, 1168)
    assert overlay.osd_origin(200, laptop, overlay.work_area(laptop, workareas)) == (
        762 + 860,
        1472 + gap,
    )
    assert overlay.osd_origin(200, big, overlay.work_area(big, workareas)) == (1620, gap)
    # Without Mutter's work areas: a top bar's height is left on every monitor.
    bar = overlay._OSD_TOP_BAR
    assert overlay.work_area(big, []) == (0, bar, 3440, 1440 - bar)
    assert overlay.osd_origin(200, big, overlay.work_area(big, [])) == (1620, bar + gap)
    # No xprop, or no such property: unknown.
    assert overlay.x_workareas(lambda *a, **k: (_ for _ in ()).throw(OSError())) == []
    assert overlay.x_workareas(lambda *a, **k: SimpleNamespace(stdout="")) == []
    assert overlay.x_monitors(lambda *a, **k: (_ for _ in ()).throw(OSError())) == []


def test_the_words_so_far_reach_the_pill_as_words_not_as_a_ready_state() -> None:
    # As with the level: normalised into a state, the words would become a "Ready" pill.
    states: queue.Queue = queue.Queue()
    handle = overlay.OverlayHandle(states, queue.Queue(), None, None, lambda _action: None)
    handle.publish({"kind": "live", "message": "Listening"})
    handle.publish({"kind": "partial", "text": "hello there"})
    first, second = states.get_nowait(), states.get_nowait()
    assert overlay.pill_content(first).shape == "listening"
    assert second == {"kind": "partial", "text": "hello there"}
    assert overlay.partial_update(second) == "hello there"
    assert overlay.partial_update({"kind": "partial"}) == ""
    assert overlay.partial_update({"kind": "level", "level": 0.3}) is None
    assert overlay.level_update(second) is None


def test_the_pill_keeps_the_last_eight_words_cut_from_the_left() -> None:
    said = "one two three four five six seven eight nine ten"
    assert overlay.partial_tail(said) == "…three four five six seven eight nine ten"
    assert overlay.partial_tail("  just   this ") == "just this"
    assert overlay.partial_tail("") == ""

    def measure(text: str) -> float:
        return 7.0 * len(text)

    assert overlay.fit_from_left("short", 100, measure) == "short"
    fitted = overlay.fit_from_left("…three four five six seven", 105, measure)
    assert fitted == "…five six seven" and measure(fitted) <= 105
    assert overlay.fit_from_left("supercalifragilistic", 70, measure) == "…agilistic"
    assert overlay.fit_from_left("anything", 1, measure) == "…"


def test_the_listening_pill_shows_the_words_so_far_beside_its_bars() -> None:
    listening = {"kind": "live", "message": "Listening", "started_at": 1.0}
    plain = overlay.pill_content(listening)
    assert plain.text == "" and not plain.partial
    with_words = overlay.pill_content(listening, partial="…said so far")
    assert with_words.shape == "listening"  # the microphone and the bars stay
    assert with_words.text == "…said so far" and with_words.partial
    assert with_words.spoken == "Listening"  # VoiceOver isn't read every partial
    assert not with_words.clock and with_words.action == ""
    handsfree = overlay.pill_content(
        {"kind": "handsfree", "message": "Hands-free"}, partial="said so far"
    )
    assert handsfree.text == "said so far" and handsfree.control == "stop" and handsfree.clock
    # A warning or a voice note keeps its words, and a result is never the partial.
    warning = overlay.pill_content(
        {"kind": "live", "message": "Microphone is silent"}, partial="said so far"
    )
    assert warning.text == "Microphone is silent" and not warning.partial
    done = overlay.pill_content({"kind": "done", "message": "3 words"}, partial="said so far")
    assert done.text == "3 words" and not done.partial
    assert overlay.live_words_label({"kind": "work", "message": "Transcribing"}, "x") == ""
    assert overlay.live_words_label({"kind": "live", "message": "Listening"}, "") == ""


def test_the_first_words_of_the_next_recording_stay_when_drained_with_its_start() -> None:
    # One poll of the Linux pill took the new recording's state and its first words while the
    # last result was showing; clearing for the new recording after both erased those words.
    shown = overlay._normalise_state({"kind": "done", "message": "3 words"})
    words = {"text": "", "floor": 0}
    latest, changed = overlay.take_pill_updates(
        [
            {"kind": "live", "message": "Listening", "started_at": 200.0},
            {"kind": "partial", "text": "hello there"},
        ],
        shown,
        100.0,
        words,
    )
    assert latest["kind"] == "live" and changed
    assert words["text"] == "hello there"

    # A later state of the same recording (a warning) keeps them, and the result clears them.
    listening = latest
    latest, _ = overlay.take_pill_updates(
        [{"kind": "live", "message": "Microphone is silent", "started_at": 200.0}],
        listening,
        200.0,
        words,
    )
    assert words["text"] == "hello there"
    words["floor"] = 80
    latest, changed = overlay.take_pill_updates(
        [
            {"kind": "partial", "text": "hello there again"},
            {"kind": "done", "message": "3 words"},
            {"kind": "partial", "text": "too late"},
        ],
        listening,
        200.0,
        words,
    )
    assert latest["kind"] == "done" and changed
    assert words == {"text": "", "floor": 0}  # a late partial doesn't bring them back


# ---- moving the pill -----------------------------------------------------------------------


def test_a_press_becomes_a_drag_after_four_pixels() -> None:
    assert not overlay.is_drag((100, 100), (103, 97))
    assert overlay.is_drag((100, 100), (104, 100))
    assert overlay.is_drag((100, 100), (100, 95))


def test_a_dropped_pill_is_remembered_per_screen_and_forgotten_on_reset(tmp_path: Path) -> None:
    path = tmp_path / "state" / "pill-position"
    assert overlay.load_pill_spots(path) == {}
    overlay.save_pill_spot("eDP-1", (0.5, 0.1), path)
    overlay.save_pill_spot("HDMI-1-0", (0.25, 0.9), path)
    assert overlay.load_pill_spots(path) == {"eDP-1": (0.5, 0.1), "HDMI-1-0": (0.25, 0.9)}
    overlay.save_pill_spot("eDP-1", (0.75, 0.5), path)
    assert overlay.load_pill_spots(path)["eDP-1"] == (0.75, 0.5)
    assert overlay.reset_pill_spots(path) is True
    assert overlay.load_pill_spots(path) == {}
    assert overlay.reset_pill_spots(path) is False


def test_a_damaged_position_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "pill-position"
    path.write_text("not json", encoding="utf-8")
    assert overlay.load_pill_spots(path) == {}
    path.write_text(
        '{"screens": {"a": {"x": 2, "y": -1}, "b": {"x": "nan", "y": 0}, "c": [1]}}',
        encoding="utf-8",
    )
    assert overlay.load_pill_spots(path) == {"a": (1.0, 0.0)}


def test_the_position_lives_in_the_state_folder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert overlay.pill_position_path() == tmp_path / "talkies" / "pill-position"


def test_a_spot_survives_a_change_of_resolution_and_stays_on_screen() -> None:
    area, size = (0, 0, 1920, 1080), (120, 32)
    spot = overlay.pill_spot(area, (900, 40), size)
    assert overlay.spot_origin(area, spot, size) == (900, 40)
    # The same screen at 2560 x 1440: the same place, relatively.
    assert overlay.spot_origin((0, 0, 2560, 1440), spot, size) == (1220, 59)
    # A wider pill at the same spot grows about its centre.
    assert overlay.spot_origin(area, spot, (200, 32)) == (860, 40)
    # Never off the screen, however it was saved or dragged.
    assert overlay.spot_origin(area, (1.0, 1.0), size) == (1800, 1048)
    assert overlay.clamp_origin((762, 1440, 1920, 1200), (-50, 5000), size) == (762, 2608)


def test_named_monitors_and_the_one_under_a_point() -> None:
    listing = (
        "Monitors: 2\n 0: +*eDP-1 1920/344x1200/215+762+1440  eDP-1\n"
        " 1: +HDMI-1-0 3440/797x1440/334+0+0  HDMI-1-0\n"
    )
    screens = overlay.x_screens(lambda *a, **k: SimpleNamespace(stdout=listing))
    assert screens == [("eDP-1", (762, 1440, 1920, 1200)), ("HDMI-1-0", (0, 0, 3440, 1440))]
    assert overlay.screen_at((1000, 2000), screens, (3440, 2640))[0] == "eDP-1"
    assert overlay.screen_at((10, 10), screens, (3440, 2640))[0] == "HDMI-1-0"
    # Off every monitor (the dead corner of the X screen): the first.
    assert overlay.screen_at((100, 2000), screens, (3440, 2640))[0] == "eDP-1"
    assert overlay.screen_at((5, 5), [], (1920, 1080)) == ("", (0, 0, 1920, 1080))


def test_reset_reaches_the_pill_as_itself_not_as_a_ready_state(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    overlay.save_pill_spot("eDP-1", (0.5, 0.5))
    states: queue.Queue = queue.Queue()
    handle = overlay.OverlayHandle(states, queue.Queue(), None, None, lambda _action: None)
    monkeypatch.setattr(overlay, "_current_overlay", handle)
    overlay.reset_pill_position()
    assert overlay.load_pill_spots() == {}
    item = states.get_nowait()
    assert overlay.pill_reset_update(item) and item == {"kind": overlay.PILL_RESET_KIND}


# ---- the GTK pill's process ----------------------------------------------------------------


class _FakePill:
    """A GTK pill process: says its first line, then sends ``actions``; keeps what it is sent."""

    def __init__(self, first: bytes, actions: list[bytes] = ()) -> None:
        import io
        import os

        read, write = os.pipe()
        self.stdin = os.fdopen(write, "wb", buffering=0)
        self.inbox = os.fdopen(read, "rb")
        self.stdout = io.BytesIO(first + b"".join(actions))
        self.killed = False
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, _timeout: float | None = None) -> int:
        self.returncode = 0
        return 0

    def terminate(self) -> None:
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True


def test_the_gtk_pill_is_sent_json_lines_and_its_actions_come_back(tmp_path: Path) -> None:
    import json
    import threading

    python = tmp_path / "python3"
    python.write_text("")
    pill = _FakePill(b"ready\n", [b"stop\n"])
    commands: list[Any] = []
    acted = threading.Event()
    actions: list[str] = []

    def popen(command: list[str], **kwargs: Any) -> _FakePill:
        commands.append((command, kwargs["env"]))
        return pill

    def callback(action: str) -> None:
        actions.append(action)
        acted.set()

    handle = overlay._start_gtk_pill(
        callback, env={"TALKIES_GNOME_PYTHON": str(python)}, popen=popen, timeout=2
    )
    assert handle is not None and handle.running
    ((command, env),) = commands
    assert command[:2] == [str(python), "-I"] and command[2].endswith("gtk_pill.py")
    assert env["GDK_BACKEND"] == "x11"  # Xwayland under GNOME's Wayland session
    assert acted.wait(2) and actions == ["stop"]
    handle.publish({"kind": "handsfree", "message": "Meeting", "started_at": 5.0})
    handle.publish({"kind": "level", "level": 0.5})
    first = json.loads(pill.inbox.readline())
    assert first["kind"] == "handsfree" and first["action"] == "stop"
    assert json.loads(pill.inbox.readline()) == {"kind": "level", "level": 0.5}
    handle.stop()
    assert pill.inbox.read() == b""  # its input closed: the pill quits


def test_without_gtk_the_tk_pill_is_used(tmp_path: Path) -> None:
    python = tmp_path / "python3"
    python.write_text("")
    env = {"TALKIES_GNOME_PYTHON": str(python)}
    pill = _FakePill(b"unavailable\n")
    assert overlay._start_gtk_pill(lambda _a: None, env=env, popen=lambda *a, **k: pill) is None
    assert pill.returncode is not None  # stopped and reaped, not left a zombie
    silent = _FakePill(b"")
    assert overlay._start_gtk_pill(lambda _a: None, env=env, popen=lambda *a, **k: silent) is None

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("no such file")

    assert overlay._start_gtk_pill(lambda _a: None, env=env, popen=broken) is None
    assert overlay.gtk_pill_command({**env, "TALKIES_PILL": "tk"}) is None
    assert overlay.gtk_pill_command({"TALKIES_GNOME_PYTHON": str(tmp_path / "none")}) is None


def test_the_gtk_pill_script_says_unavailable_without_gi(tmp_path: Path) -> None:
    import subprocess
    import sys

    script = Path(overlay.__file__).with_name("gtk_pill.py")
    try:
        import gi  # noqa: F401

        pytest.skip("this Python has PyGObject")
    except ImportError:
        pass
    done = subprocess.run(
        [sys.executable, "-I", str(script)],
        input="",
        capture_output=True,
        text=True,
        timeout=30,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )
    assert done.returncode == 0
    assert done.stdout.splitlines()[0] == "unavailable"


def test_the_daemon_never_waits_for_the_gtk_pill_and_falls_back_to_tk(tmp_path: Path) -> None:
    import threading

    python = tmp_path / "python3"
    python.write_text("")
    pill = _FakePill(b"unavailable\n")
    fell_back = threading.Event()
    handed: list[Any] = []

    def fallback(handle: Any) -> None:
        handed.append(handle)
        fell_back.set()

    handle = overlay._start_gtk_pill(
        lambda _a: None,
        env={"TALKIES_GNOME_PYTHON": str(python)},
        popen=lambda *a, **k: pill,
        fallback=fallback,
    )
    assert handle is not None  # at once, before the pill has answered
    assert fell_back.wait(2) and handed == [handle]
    handle.stop()


def test_lines_to_the_gtk_pill_are_whole_and_levels_go_first_when_it_is_behind() -> None:
    import json
    import threading

    class Stuck:
        def __init__(self) -> None:
            self.lines: list[bytes] = []
            self.closed = False
            self.release = threading.Event()

        def write(self, data: bytes) -> None:
            self.release.wait(2)
            self.lines.append(data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            self.closed = True

    pipe = Stuck()
    lines = overlay._PipeQueue(pipe)
    for _ in range(overlay._PipeQueue.LIMIT):
        lines.put({"kind": "level", "level": 0.5})
    lines.put({"kind": "work", "message": "Transcribing"})  # never dropped for levels
    assert lines.lines.qsize() <= overlay._PipeQueue.LIMIT // 2 + 2
    pipe.release.set()
    lines.put(overlay._STOP)
    lines.writer.join(2)
    assert pipe.closed
    assert all(line.endswith(b"\n") for line in pipe.lines)
    assert json.loads(pipe.lines[-1])["kind"] == "work"


def test_a_helper_that_ignores_terminate_is_killed_and_reaped() -> None:
    import subprocess

    class Stubborn:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.returncode: int | None = None

        def terminate(self) -> None:
            self.calls.append("terminate")

        def kill(self) -> None:
            self.calls.append("kill")
            self.returncode = -9

        def wait(self, timeout: float | None = None) -> int:
            self.calls.append("wait")
            if self.returncode is None:
                raise subprocess.TimeoutExpired("pill", timeout or 0)
            return self.returncode

        def poll(self) -> int | None:
            return self.returncode

    process = Stubborn()
    helper = overlay._HelperProcess(process)
    helper.terminate()
    assert process.calls == ["terminate", "wait", "kill", "wait"]
    assert not helper.is_alive()


ORPHAN = """
import multiprocessing, os, sys, time
from talkies.overlay import service_gone

def pill(queue, path):
    assert not service_gone()
    open(path + ".up", "w").close()
    until = time.monotonic() + 20
    while time.monotonic() < until and not service_gone():
        time.sleep(0.05)
    with open(path, "w") as done:
        done.write("gone" if service_gone() else "still there")

if __name__ == "__main__":
    spawn = multiprocessing.get_context("spawn")
    queue = spawn.Queue()
    spawn.Process(target=pill, args=(queue, sys.argv[1]), daemon=True).start()
    while not os.path.exists(sys.argv[1] + ".up"):
        time.sleep(0.05)
    os.kill(os.getpid(), 9)  # this process alone: a service that crashes
"""


def test_a_pill_knows_that_its_service_has_crashed(tmp_path) -> None:
    script, done = tmp_path / "orphan.py", tmp_path / "done"
    script.write_text(ORPHAN)
    subprocess.run([sys.executable, str(script), str(done)], check=False, timeout=30)
    until = time.monotonic() + 10
    while not (done.exists() and done.read_text()) and time.monotonic() < until:
        time.sleep(0.05)
    assert done.read_text() == "gone"
    assert not overlay.service_gone()  # not a pill's process at all


@pytest.mark.parametrize("pill", ["overlay.py", "macos_overlay.py"])
def test_each_pill_looks_whether_its_service_is_there(pill) -> None:
    source = (Path(overlay.__file__).parent / pill).read_text(encoding="utf-8")
    assert "except queue.Empty:\n                if service_gone():" in source
