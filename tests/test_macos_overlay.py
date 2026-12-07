from __future__ import annotations

import queue
import sys
import time

import pytest

if sys.platform != "darwin":
    pytest.skip("the macOS pill needs AppKit", allow_module_level=True)
pytest.importorskip("AppKit")

from talkies import macos_fonts  # noqa: E402
from talkies import macos_overlay as mo  # noqa: E402
from talkies import overlay as ov  # noqa: E402
from talkies.overlay import pill_content  # noqa: E402

pytestmark = pytest.mark.macos

# (state, the spec's drawn width, or None for "at most 200")
SPEC_STATES = {
    "listening": ({"kind": "live", "message": "Listening", "action": "cancel"}, 56),
    "working": ({"kind": "work", "message": "Transcribing"}, 44),
    "pasted": (
        {"kind": "done", "message": "42 words", "detail": "→ Mail", "action": "undo_paste"},
        138,
    ),
    "copied": ({"kind": "done", "message": "42 words", "detail": "Copied"}, 76),
    "handsfree": (
        {"kind": "handsfree", "message": "Hands-free", "started_at": time.time() - 84},
        None,
    ),
    "miss": ({"kind": "quiet", "message": "Didn’t catch that"}, 120),
    "permissions": (
        {
            "kind": "error",
            "message": "Allow Accessibility",
            "detail": "Text is on the clipboard",
            "action": "open_permissions",
        },
        None,
    ),
}


@pytest.fixture
def controller() -> mo.OverlayController:
    return mo.OverlayController(queue.Queue(), appearance="light", reduce_motion=True)


def _render(controller: mo.OverlayController, state: dict) -> float:
    return controller.render(pill_content(state), state)


def test_elapsed_clock_format() -> None:
    assert mo.format_elapsed(4.9) == "0:04"
    assert mo.format_elapsed(72) == "1:12"
    assert mo.format_elapsed(600) == "10:00"


@pytest.mark.parametrize("name", sorted(SPEC_STATES))
def test_every_state_is_26_tall_and_as_wide_as_drawn(controller, name: str) -> None:
    state, drawn = SPEC_STATES[name]
    width = _render(controller, state)

    assert controller.body.frame().size.height == mo.HEIGHT == 26
    assert controller.body.layer().cornerRadius() == 13
    assert controller.body.frame().size.width == width
    assert ov.PILL_MIN_WIDTH <= width <= mo.PILL_MAX_WIDTH
    if drawn is not None:
        assert width == pytest.approx(drawn, abs=2)
    for view in controller.parts:
        if not view.isHidden():
            frame = view.frame()
            assert frame.origin.x >= 0 and frame.origin.x + frame.size.width <= width + 2.5
            assert frame.origin.y + frame.size.height / 2 == pytest.approx(mo.HEIGHT / 2, abs=0.5)


def test_listening_shows_microphone_and_bars_only(controller) -> None:
    _render(controller, SPEC_STATES["listening"][0])

    shown = [view for view in controller.parts if not view.isHidden()]
    assert shown == [controller.mic, controller.bars_view]
    assert controller.button.isHidden()


def test_working_is_three_centred_dots(controller) -> None:
    _render(controller, SPEC_STATES["working"][0])

    assert [view for view in controller.parts if not view.isHidden()] == [controller.dots_view]
    assert controller.dots_view.frame().origin.x == 13


def test_hands_free_stop_has_a_28_point_hit_area(controller) -> None:
    width = _render(controller, SPEC_STATES["handsfree"][0])

    stop = controller.stop_view.frame()
    assert stop.size.width == stop.size.height == 18
    assert stop.origin.x + stop.size.width == width - (ov.PILL_PAD - ov.PILL_STOP_OVERHANG)
    hit = controller.button.frame()
    assert not controller.button.isHidden()
    assert hit.size.height == 28 and hit.size.width >= 28
    assert hit.origin.x - mo.MARGIN + hit.size.width / 2 == pytest.approx(
        stop.origin.x + stop.size.width / 2
    )
    assert controller.quiet.stringValue().count(":") == 1


def test_pasted_shows_the_undo_hint(controller) -> None:
    _render(controller, SPEC_STATES["pasted"][0])

    assert controller.label.stringValue() == "Pasted in Mail"
    assert controller.quiet.stringValue() == "⌘Z"
    assert not controller.glyph.isHidden() and not controller.button.isHidden()


def test_pasted_as_spoken_shows_why_beside_the_undo_hint(controller) -> None:
    width = _render(
        controller,
        {
            "kind": "done",
            "message": "Pasted as spoken",
            "detail": "No local model running",
            "action": "undo_paste",
        },
    )

    assert controller.label.stringValue() == "No local model running"
    assert controller.quiet.stringValue() == "⌘Z" and not controller.quiet.isHidden()
    assert width <= 200


def test_undo_goes_when_it_is_no_longer_safe(controller) -> None:
    _render(controller, SPEC_STATES["pasted"][0])
    before = controller.width

    controller._drop_undo()

    assert controller.button.isHidden() and controller.quiet.isHidden()
    assert controller.label.stringValue() == "Pasted in Mail"
    assert controller.width < before


def test_long_results_drop_the_detail_then_stay_within_200(controller) -> None:
    width = _render(
        controller,
        {"kind": "error", "message": "Allow Accessibility", "detail": "Text is on the clipboard"}
        | {"action": "open_permissions"},
    )

    assert width <= 200
    assert controller.quiet.isHidden()
    assert not controller.chip.isHidden()
    long = _render(controller, {"kind": "info", "message": "x" * 120})
    assert long == 200


def test_the_type_is_atkinson_hyperlegible_next(controller) -> None:
    for field in (controller.label, controller.quiet, controller.chip_label):
        assert field.font().familyName() == macos_fonts.UI_FAMILY
        assert field.font().pointSize() == 11.5


@pytest.mark.parametrize("look", ["light", "dark"])
def test_glass_or_opaque_by_reduce_transparency(look: str) -> None:
    glass = mo.OverlayController(queue.Queue(), appearance=look, reduce_transparency=False)
    glass.forced_contrast = False
    glass.restyle()
    opaque = mo.OverlayController(queue.Queue(), appearance=look, reduce_transparency=True)

    assert not glass.glass.isHidden() and opaque.glass.isHidden()
    assert glass.dark == (look == "dark")
    top, bottom = glass.fill.colors()
    assert _alpha(top) == pytest.approx(mo.PALETTE[look]["fill_top"][1])
    assert _alpha(bottom) == pytest.approx(mo.PALETTE[look]["fill_bottom"][1])
    assert all(_alpha(colour) == 1.0 for colour in opaque.fill.colors())


def test_regular_glass_on_macos_26() -> None:
    if mo._glass_class() is None:
        pytest.skip("Liquid Glass needs macOS 26")
    controller = mo.OverlayController(queue.Queue(), reduce_transparency=False)

    assert controller.glass.style() == 0  # regular, not clear


@pytest.mark.parametrize(
    "state",
    [
        {"kind": "handsfree"},
        {"kind": "done", "detail": "→ Mail", "action": "undo_paste"},
        {"kind": "error", "message": "Allow", "action": "open_permissions"},
        {"kind": "info", "message": "Zoom call", "action": "record_meeting"},
    ],
)
def test_the_control_puts_its_action_on_the_queue(state: dict) -> None:
    actions: queue.Queue[str] = queue.Queue()
    controller = mo.OverlayController(actions, reduce_motion=True)
    controller.render(pill_content(state), state)

    controller.button.performClick_(None)

    assert actions.get_nowait() == pill_content(state).action
    assert controller.button.acceptsFirstMouse_(None)


def test_legacy_cancel_selector_still_cancels() -> None:
    actions: queue.Queue[str] = queue.Queue()
    target = mo._CancelTarget.alloc().initWithQueue_(actions)

    target.cancel_(None)

    assert actions.get_nowait() == "cancel"


def _alpha(colour) -> float:
    import Quartz

    return float(Quartz.CGColorGetAlpha(colour))


def test_the_words_so_far_sit_beside_the_bars_cut_from_the_left(controller, monkeypatch) -> None:
    monkeypatch.setattr(controller, "place", lambda _width: None)
    listening = {"kind": "live", "message": "Listening", "started_at": time.time()}
    controller.show(listening)
    plain = controller.width
    controller.show_words("hello there")

    shown = [view for view in controller.parts if not view.isHidden()]
    assert shown == [controller.mic, controller.bars_view, controller.label]  # bars stay
    assert controller.label.stringValue() == "hello there"
    assert controller.label.lineBreakMode() == 3  # the newest words stay in view
    assert controller.width > plain
    grown = controller.width
    controller.show_words("…" + "wordy " * 20 + "newest")
    assert controller.width == ov.PILL_WORDS_MAX_WIDTH
    controller.show_words("short")  # a shorter line keeps the width: the pill doesn't twitch
    assert controller.width == ov.PILL_WORDS_MAX_WIDTH > grown
    # A warning keeps its words over the partial ones.
    controller.show({**listening, "message": "Microphone is silent"})
    assert controller.label.stringValue() == "Microphone is silent"
    assert controller.label.lineBreakMode() == 4

    # The final text replaces them, and a late partial can't bring them back.
    controller.show({"kind": "done", "message": "3 words", "detail": "→ Mail"})
    assert controller.label.stringValue() == "Pasted in Mail" and controller.partial == ""
    controller.show_words("late words")
    assert controller.label.stringValue() == "Pasted in Mail"
    controller.show({**listening, "started_at": time.time() + 5})  # the next dictation
    assert controller.label.isHidden() and controller.width == plain


def test_a_new_recording_starts_without_the_last_ones_words(controller, monkeypatch) -> None:
    monkeypatch.setattr(controller, "place", lambda _width: None)
    first = {"kind": "live", "message": "Listening", "started_at": 100.0}
    controller.show(first)
    controller.show_words("from the first")
    controller.show({**first, "started_at": 200.0})
    assert controller.partial == "" and controller.label.isHidden()
