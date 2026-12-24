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
    assert ov.PILL_MIN_WIDTH <= width <= ov.PILL_MAX_WIDTH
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


def test_a_dictation_that_ends_by_itself_has_a_ring_round_the_microphone(controller) -> None:
    state = {"kind": "handsfree", "message": "Hands-free", "started_at": 100.0, "ring": True}
    width = _render(controller, state)
    ring, stop, mic = (
        v.frame() for v in (controller.ring_view, controller.stop_view, controller.mic)
    )
    assert not controller.ring_view.isHidden() and not controller.mic.isHidden()
    assert ring.size.width == stop.size.width  # as large, and as far from its own end
    assert ring.origin.x == pytest.approx(width - stop.origin.x - stop.size.width)
    assert mic.origin.x + mic.size.width / 2 == pytest.approx(ring.origin.x + ring.size.width / 2)

    controller.ring.motion.take((1.0, 2.0), time.monotonic())
    controller.ring.tick()
    assert controller.ring.left.strokeEnd() == pytest.approx(0.5, abs=0.05)
    _render(controller, state)  # said again, for another reason: the ring goes on
    controller.ring.tick()
    assert controller.ring.left.strokeEnd() < 0.6
    _render(controller, {**state, "started_at": 200.0})  # the next dictation begins with a full one
    controller.ring.tick()
    assert controller.ring.left.strokeEnd() == 1.0

    _render(controller, {**state, "ring": False})
    assert controller.ring_view.isHidden() and not controller.mic.isHidden()


def test_the_app_the_words_go_to_sits_after_the_clock(controller, tmp_path) -> None:
    from AppKit import NSBitmapImageRep, NSCalibratedRGBColorSpace

    picture = NSBitmapImageRep.alloc()
    picture = picture.initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, 80, 80, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    path = tmp_path / "app.png"
    path.write_bytes(bytes(picture.representationUsingType_properties_(4, None)))
    target = {"name": "Slack", "icon": str(path), "note": ""}
    state = {"kind": "handsfree", "message": "Hands-free", "started_at": 1.0, "target": target}
    plain = _render(controller, {**state, "target": {}})
    assert controller.target_icon.isHidden()
    width = _render(controller, state)
    icon, clock, stop = (
        view.frame() for view in (controller.target_icon, controller.quiet, controller.stop_view)
    )
    assert not controller.target_icon.isHidden() and width > plain
    assert clock.origin.x + clock.size.width <= icon.origin.x + mo.TARGET_EDGE < stop.origin.x
    assert controller.target_icon.toolTip() == "Goes to Slack"
    assert controller.target_icon.alphaValue() == 1.0

    _render(controller, {**state, "target": {**target, "note": "No text field"}})
    assert controller.note.stringValue() == "No text field" and not controller.note.isHidden()
    assert controller.target_icon.alphaValue() == mo.TARGET_FAINT
    _render(controller, {**state, "target": {**target, "icon": str(tmp_path / "gone.png")}})
    assert controller.target_icon.isHidden()  # no gap for a picture that can't be read


def test_a_held_dictation_has_two_buttons_side_by_side(controller) -> None:
    held = {
        "kind": "held",
        "message": "“Could you send me the quarterly plan…”",
        "detail": "Couldn’t check the field",
        "action": "paste_here",
        "second_action": "paste_back",
    }
    width = _render(controller, held)
    shown = [view for view in controller.parts if not view.isHidden()]
    assert shown == [controller.label, controller.quiet, controller.chip, controller.second]
    assert controller.quiet.stringValue() == "Couldn’t check the field"
    assert width <= ov.PILL_HELD_MAX_WIDTH
    here, back = controller.button.frame(), controller.second_button.frame()
    assert not controller.button.isHidden() and not controller.second_button.isHidden()
    assert here.origin.x + here.size.width <= back.origin.x
    assert (controller.target.pending, controller.second_target.pending) == (
        "paste_here",
        "paste_back",
    )
    for button in (controller.button, controller.second_button):  # a click, not a drag's start
        spot = button.frame()
        middle = (spot.origin.x + spot.size.width / 2, spot.origin.y + spot.size.height / 2)
        assert controller.root.hitTest_(middle) is button
    _render(controller, {**held, "second_action": ""})
    assert controller.second_button.isHidden() and controller.second_target.pending == ""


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


@pytest.mark.parametrize(
    ("kind", "side", "name"),
    [("handsfree", "pause", "Pause"), ("paused", "resume", "Resume")],
)
def test_pause_has_a_button_of_its_own_before_stop(kind, side, name) -> None:
    actions: queue.Queue[str] = queue.Queue()
    controller = mo.OverlayController(actions, appearance="dark", reduce_motion=True)
    state = {"kind": kind, "message": "Meeting", "detail": "3:06", "side": side}
    width = _render(controller, state)

    pause, stop = controller.side_view.frame(), controller.stop_view.frame()
    assert not controller.side_view.isHidden() and width <= ov.PILL_MAX_WIDTH
    assert pause.origin.x + pause.size.width < stop.origin.x
    assert controller.side_button.accessibilityLabel() == name
    # Each is pressed by itself.
    controller.side_button.performClick_(None)
    controller.button.performClick_(None)
    assert [actions.get_nowait(), actions.get_nowait()] == [side, "stop"]
    middle = (mo.MARGIN + pause.origin.x + 9, mo.MARGIN + mo.HEIGHT / 2)
    assert controller.root.hitTest_(middle) is controller.side_button

    # And gone with the next state.
    _render(controller, SPEC_STATES["pasted"][0])
    assert controller.side_view.isHidden() and controller.side_button.isHidden()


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


class _FakeScreen:
    def __init__(self, area: tuple[float, float, float, float]) -> None:
        self.area = area

    def visibleFrame(self):  # noqa: N802
        return mo.NSMakeRect(*self.area)

    def frame(self):
        return mo.NSMakeRect(*self.area)

    def localizedName(self):  # noqa: N802
        return "Built-in Display"


def test_the_pill_is_dragged_remembered_and_put_back(controller, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    area = (0.0, 0.0, 1440.0, 875.0)
    screen = _FakeScreen(area)
    monkeypatch.setattr(mo, "_screen_area_at", lambda _point: ("Built-in Display", area))
    monkeypatch.setattr(mo, "_target_screen", lambda _caret=None: screen)
    monkeypatch.setattr(mo, "_caret_rect", lambda: None)
    width = _render(controller, SPEC_STATES["handsfree"][0])
    # Shown, as far as the controller knows; the panel itself is never ordered in.
    controller.visible = True
    try:
        controller.reset_position(forget=False)
        (_, cx, y) = controller.anchor
        assert (cx, y) == pytest.approx((720, ov.PILL_DOCK_GAP), abs=0.5)
        frame = controller.panel.frame()
        start = (frame.origin.x + mo.MARGIN + 10, frame.origin.y + mo.MARGIN + 10)

        controller.drag_begin(start)
        controller.drag_to((start[0] + 2, start[1] + 3))  # a click that wobbled: not a drag
        assert controller.anchor[2] == y
        controller.drag_to((start[0] - 300, start[1] + 500))
        assert controller.anchor[1:] == pytest.approx((cx - 300, y + 500), abs=1)
        assert controller.panel.frame().origin.y == pytest.approx(y + 500 - mo.MARGIN, abs=1)
        controller.drag_to((start[0], start[1] + 5000))  # kept on the screen
        assert controller.anchor[2] == 875 - mo.HEIGHT
        controller.drag_to((start[0] - 300, start[1] + 500))
        controller.drag_end()
        spot = ov.load_pill_spots()["Built-in Display"]
        assert spot == pytest.approx(((cx - 300) / 1440, (y + 500 + 13) / 875), abs=0.002)

        # The next pill on this screen goes where this one was left, whatever its width.
        controller.anchor = None
        controller.reset_position(forget=False)
        assert controller.anchor[1:] == pytest.approx((cx - 300, y + 500), abs=1)

        # Double-click, or Settings' Reset: forgotten, and back above the Dock.
        controller.reset_position()
        assert ov.load_pill_spots() == {}
        assert controller.anchor[1:] == pytest.approx((720, ov.PILL_DOCK_GAP), abs=0.5)
        assert width == controller.width
    finally:
        controller.visible = False


def test_a_result_held_in_a_drag_does_not_vanish_until_let_go(controller, monkeypatch) -> None:
    monkeypatch.setattr(controller, "place", lambda _width: None)
    controller.show({"kind": "done", "message": "42 words", "detail": "Copied"})
    assert controller.hide_timer is not None
    controller.drag_begin((10.0, 10.0))
    assert controller.hide_timer is None  # not while it is held
    controller.drag_end()
    assert controller.hide_timer is not None  # hides again once let go
    controller.hide_timer.invalidate()
    controller.hide_timer = None


def test_a_voice_note_straight_after_the_hold_key_is_not_cut_off(monkeypatch) -> None:
    """The hold key shows a narrow listening pill that slides in for 90 ms; N a moment later
    makes it a voice note, twice as wide. The slide must not put the narrow window back."""

    from AppKit import NSDate, NSRunLoop

    # Placed far off any real screen: the panel is ordered in, but nobody sees it.
    area = (-20000.0, -20000.0, 1440.0, 875.0)
    screen = _FakeScreen(area)
    monkeypatch.setattr(mo, "_target_screen", lambda _caret=None: screen)
    monkeypatch.setattr(mo, "_caret_rect", lambda: None)
    monkeypatch.setattr(mo, "_screen_name", lambda _screen: None)
    controller = mo.OverlayController(queue.Queue(), appearance="dark", reduce_motion=False)

    def pump(seconds: float) -> None:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))

    try:
        started = time.time()
        controller.show({"kind": "live", "message": "Listening", "started_at": started})
        narrow = controller.width
        controller.show({"kind": "handsfree", "message": "Voice note", "started_at": started})
        pump(0.3)
        assert controller.width > narrow + 40
        assert controller.panel.frame().size.width == pytest.approx(
            controller.width + 2 * mo.MARGIN, abs=1
        )
    finally:
        controller.hide()
        pump(0.3)


def test_a_paused_dictation_lies_flat_and_offers_to_go_on_and_to_finish(controller) -> None:
    state = {
        **{"kind": "paused", "message": "Paused", "detail": "0:42"},
        **{"action": "resume", "second_action": "stop"},
    }
    _render(controller, state)
    heights = {bar.frame().size.height for bar in controller.bars.bars}
    assert heights == {mo.BAR_FLAT}
    assert not controller.bars_view.isHidden() and controller.mic.isHidden()
    assert controller.label.stringValue() == "Paused"
    assert controller.quiet.stringValue() == "0:42"
    assert controller.chip_label.stringValue() == "Go on"
    assert controller.second_label.stringValue() == "Finish"
    assert (controller.target.pending, controller.second_target.pending) == ("resume", "stop")
    first, second = controller.button.frame(), controller.second_button.frame()
    assert first.origin.x + first.size.width <= second.origin.x
    _render(controller, {**state, "key": "⌃⌘P"})  # where the keys are heard, the button says so
    assert controller.chip_label.stringValue() == "Go on ⌃⌘P"
    # Going on, the bars are the microphone's again.
    _render(controller, {"kind": "handsfree", "message": "Hands-free", "started_at": time.time()})
    assert len({bar.frame().size.height for bar in controller.bars.bars}) > 1


def test_the_five_minute_reminder_is_never_cut(controller) -> None:
    state = {
        **{"kind": "paused", "message": "Still paused. Your words are safe.", "detail": "12:42"},
        **{"action": "resume", "second_action": "stop"},
    }
    assert _render(controller, state) <= ov.PILL_HELD_MAX_WIDTH
    label = controller.label
    assert label.frame().size.width >= label.fittingSize().width - 0.5
    assert not controller.quiet.isHidden()


def test_an_earlier_dictation_has_a_card_that_holds_still() -> None:
    from talkies.macos_recall import RecallCard
    from talkies.stepback import Card

    card = RecallCard(queue.Queue(), appearance="light", reduce_transparency=True)
    long = card.render(
        Card(text="The review moves to Thursday. " * 8, foot="Slack, 18:46 · 2 of 9")
    )
    assert long.width == 420
    assert [bool(line.stringValue()) for line in card.lines] == [True, True]
    assert card.lines[1].stringValue().endswith("…")
    assert card.title.stringValue() == "Slack, 18:46 · 2 of 9"
    ink = card.lines[0].textColor()
    short = card.render(Card(text="Yes.", foot="Mail, 18:40 · 3 of 9"))
    assert (short.width, short.height) == (long.width, long.height)
    assert [line.stringValue() for line in card.lines] == ["Yes.", ""]
    card.render(Card(text="Private dictation", foot="Mail, 18:40 · 4 of 9"))
    assert card.lines[0].textColor() != ink  # it stands in for the words
    assert not card.visible and card.chip.isHidden() and card.button.isHidden()


def test_the_pill_a_question_and_an_earlier_dictation_take_turns(monkeypatch) -> None:
    from talkies import macos_question, macos_recall

    calls: list[str] = []

    def stand_in(name: str):
        class View:
            def __init__(self, _queue) -> None:
                pass

            def show(self, _content) -> None:
                calls.append(f"{name} up")

            def hide(self) -> None:
                calls.append(f"{name} away")

            def _announce(self, _text) -> None:
                pass

        return View

    monkeypatch.setattr(mo, "OverlayController", stand_in("pill"))
    monkeypatch.setattr(macos_question, "QuestionCard", stand_in("question"))
    monkeypatch.setattr(macos_recall, "RecallCard", stand_in("said"))
    ticks: list = []

    class App:
        @staticmethod
        def sharedApplication():  # noqa: N802
            return App()

        def setActivationPolicy_(self, _policy) -> None:  # noqa: N802
            pass

        def run(self) -> None:
            ticks[0](None)

    class Timer:
        @staticmethod
        def scheduledTimerWithTimeInterval_repeats_block_(_every, _again, block):  # noqa: N802
            ticks.append(block)

    monkeypatch.setattr(mo, "NSApplication", App)
    monkeypatch.setattr(mo, "NSTimer", Timer)
    states: queue.Queue = queue.Queue()
    for state in (
        {"kind": "recall", "message": "earlier", "detail": "Slack, 18:46 · 2 of 9"},
        {"kind": "question", "message": "Which one?"},
        {"kind": "live", "message": "Listening"},
    ):
        states.put(ov._normalise_state(state))
    mo.run_overlay(states, queue.Queue())
    assert calls == [
        *("pill away", "said up"),
        *("said away", "pill away", "question up"),
        *("said away", "question away", "pill up"),
    ]
