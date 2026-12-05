from __future__ import annotations

import queue
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("the macOS pill needs AppKit", allow_module_level=True)
pytest.importorskip("AppKit")

from talkies import macos_overlay as mo  # noqa: E402

pytestmark = pytest.mark.macos

SPEC_STATES = [
    {"status": "recording", "kind": "live", "message": "Listening", "action": "cancel"},
    {"status": "recording", "kind": "handsfree", "message": "Hands-free", "action": "stop"},
    {"status": "transcribing", "kind": "work", "message": "Transcribing", "action": ""},
    {
        "status": "ready",
        "kind": "done",
        "message": "42 words",
        "detail": "→ Mail",
        "action": "undo_paste",
    },
    {"status": "ready", "kind": "quiet", "message": "Didn’t catch that", "action": ""},
    {
        "status": "ready",
        "kind": "error",
        "message": "Allow Accessibility",
        "action": "open_permissions",
    },
]


# ---- model ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind", "action"),
    [
        ("recording", "live", "cancel"),
        ("transcribing", "work", ""),
        ("ready", "info", ""),
        ("cancelled", "quiet", ""),
    ],
)
def test_legacy_state_derives_kind_and_action(status: str, kind: str, action: str) -> None:
    model = mo.pill_model({"status": status})

    assert model is not None
    assert model.kind == kind
    assert model.action == action


def test_legacy_show_cancel_maps_to_cancel_action() -> None:
    model = mo.pill_model({"status": "transcribing", "show_cancel": True})

    assert model is not None and model.action == "cancel"


def test_legacy_hands_free_detail_is_handsfree() -> None:
    model = mo.pill_model({"status": "recording", "detail": "Hands-free"})

    assert model is not None and model.kind == "handsfree"


def test_hidden_state_has_no_model() -> None:
    assert mo.pill_model({"status": "hidden"}) is None


def test_explicit_kind_and_action_win() -> None:
    model = mo.pill_model(
        {
            "status": "ready",
            "kind": "done",
            "message": "42 words",
            "detail": "→ Mail",
            "action": "undo_paste",
            "show_cancel": True,
            "auto_hide_ms": 1500,
        }
    )

    assert model == mo.PillModel("done", "42 words", "→ Mail", "undo_paste", 1500)


def test_unknown_action_and_kind_are_ignored() -> None:
    model = mo.pill_model({"status": "ready", "kind": "party", "action": "explode"})

    assert model is not None
    assert model.kind == "info"
    assert model.action == ""


def test_live_states_drop_detail_for_the_clock() -> None:
    model = mo.pill_model({"status": "recording", "kind": "live", "detail": "Dictation"})

    assert model is not None and model.meta == ""


def test_level_is_clamped() -> None:
    assert mo.pill_model({"status": "recording", "level": 3}).level == 1.0
    assert mo.pill_model({"status": "recording", "level": "loud"}).level is None


def test_elapsed_clock_format() -> None:
    assert mo.format_elapsed(4.9) == "0:04"
    assert mo.format_elapsed(72) == "1:12"
    assert mo.format_elapsed(600) == "10:00"


# ---- layout ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label_w", "meta_w", "action_w"),
    [(60, 30, 28), (88, 0, 0), (60, 45, 36), (130, 0, 49), (300, 120, 49)],
)
def test_label_always_starts_after_the_fixed_indicator_slot(
    label_w: float, meta_w: float, action_w: float
) -> None:
    layout = mo.pill_layout(label_w, meta_w, action_w)

    assert layout.slot_x == mo.PAD_LEFT
    assert layout.label_x == mo.PAD_LEFT + mo.SLOT + mo.GAP == 42
    assert layout.width >= mo.MIN_WIDTH


def test_short_content_keeps_minimum_width_and_label_takes_the_slack() -> None:
    layout = mo.pill_layout(60, 30, 28)

    assert layout.width == mo.MIN_WIDTH
    assert layout.action_x == mo.MIN_WIDTH - mo.PAD_RIGHT_ACTION - 28
    assert layout.meta_x + 30 + mo.GAP == layout.action_x


def test_right_padding_depends_on_the_action_button() -> None:
    with_action = mo.pill_layout(200, 0, 28)
    plain = mo.pill_layout(200, 0, 0)

    assert with_action.width == 42 + 200 + mo.GAP + 28 + mo.PAD_RIGHT_ACTION
    assert plain.width == 42 + 200 + mo.PAD_RIGHT_PLAIN


# ---- views (offscreen: render() never orders the panel front) -----------------------------


@pytest.fixture(scope="module")
def controller() -> mo.OverlayController:
    controller = mo.OverlayController(queue.Queue())
    controller.reduce_motion = True
    return controller


@pytest.mark.parametrize("state", SPEC_STATES, ids=[s["kind"] for s in SPEC_STATES])
def test_every_state_lines_up_and_centres(controller: mo.OverlayController, state) -> None:
    model = mo.pill_model(state)
    width = controller.render(model)

    label = controller.label.frame()
    assert label.origin.x + mo.TEXT_INSET == 42
    assert label.origin.y + label.size.height / 2 == pytest.approx(mo.HEIGHT / 2, abs=0.5)
    assert controller.slot.frame().origin.x == mo.PAD_LEFT
    assert width >= mo.MIN_WIDTH
    assert controller.body.frame().size.width == width
    assert controller.button.isHidden() == (not state["action"])
    if state["action"]:
        button = controller.button.frame()
        assert button.size.height == mo.BUTTON_H
        assert button.origin.y + button.size.height / 2 == mo.HEIGHT / 2
        assert button.origin.x + button.size.width == width - mo.PAD_RIGHT_ACTION
    glow = state["kind"] in mo.LIVE_KINDS
    assert controller.glow.isHidden() is not glow
    assert controller.ring.isHidden() is not glow


def test_live_meta_is_the_clock(controller: mo.OverlayController) -> None:
    controller.kind = ""
    controller.live_started = None
    controller.render(mo.pill_model(SPEC_STATES[0]))

    assert controller.meta.stringValue() == "0:00"


def test_done_meta_is_the_detail(controller: mo.OverlayController) -> None:
    controller.render(mo.pill_model(SPEC_STATES[3]))

    assert controller.meta.stringValue() == "→ Mail"
    assert not controller.check.isHidden()


@pytest.mark.parametrize("action", sorted(mo.ACTIONS))
def test_action_button_puts_its_action_on_the_queue(action: str) -> None:
    actions: queue.Queue[str] = queue.Queue()
    controller = mo.OverlayController(actions)
    controller.render(mo.pill_model({"status": "ready", "kind": "info", "action": action}))

    controller.button.performClick_(None)

    assert actions.get_nowait() == action
    assert controller.button.acceptsFirstMouse_(None)


def test_legacy_cancel_selector_still_cancels() -> None:
    actions: queue.Queue[str] = queue.Queue()
    target = mo._CancelTarget.alloc().initWithQueue_(actions)

    target.cancel_(None)

    assert actions.get_nowait() == "cancel"
