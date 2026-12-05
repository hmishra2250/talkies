from __future__ import annotations

import queue
from typing import Any

from talkies import overlay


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
        "show_cancel",
        "auto_hide_ms",
        "started_at",
    }
    for kind in overlay.KINDS:
        state = overlay._normalise_state({"kind": kind})
        assert set(state) == keys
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
    assert overlay._osd_clock(4.9) == "0:04"
    assert overlay._osd_clock(72) == "1:12"
    assert overlay._osd_clock(-3) == "0:00"
    assert overlay._osd_level(0.0) == overlay._osd_level(1.0) == 0.22
    assert overlay._osd_level(0.8) == 0.92
    assert all(0.2 <= overlay._osd_level(step / 50) <= 0.93 for step in range(50))
