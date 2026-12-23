from __future__ import annotations

import random
import time
from pathlib import Path

import pytest

from talkies import linux_pill as lp
from talkies import overlay
from talkies.overlay import pill_content


def measure(text: str) -> float:
    return 7.0 * len(text)  # a stand-in for Pango: 7 px a character


def layout(state: dict, *, elapsed: float = 0.0, partial: str = "", floor: int = 0) -> lp.Layout:
    content = pill_content(state, partial=partial)
    assert content is not None
    return lp.pill_layout(
        content,
        measure_label=measure,
        measure_quiet=measure,
        quiet=lp.quiet_text(content, elapsed),
        floor=floor,
    )


def names(laid: lp.Layout) -> list[str]:
    return [part.name for part in laid.parts]


def test_listening_is_a_microphone_and_bars_and_working_three_dots() -> None:
    listening = layout({"kind": "live", "message": "Listening"})
    assert names(listening) == ["mic", "bars"]
    assert listening.width == lp.PAD * 2 + lp.GLYPH + lp.GAP + lp.BARS_W == 71
    assert listening.control is None  # Esc cancels; the talk key stops
    working = layout({"kind": "work", "message": "Transcribing"})
    assert names(working) == ["dots"] and working.width == lp.MIN_WIDTH
    assert working.parts[0].x == (lp.MIN_WIDTH - lp.DOTS_W) // 2  # centred


def test_a_meeting_has_its_name_the_clock_and_a_stop_button_concentric_with_the_end() -> None:
    laid = layout({"kind": "handsfree", "message": "Meeting", "started_at": 1.0}, elapsed=186)
    assert names(laid) == ["mic", "bars", "label", "quiet", "stop"]
    assert laid.quiet == "3:06" and laid.label == "Meeting"
    stop = laid.part("stop")
    assert stop is not None and laid.control == stop
    # The stop button's centre is the capsule end's centre.
    assert stop.x + lp.STOP / 2 == laid.width - lp.HEIGHT / 2
    left, top, width, height = laid.hit()
    assert (width, height) == (lp.STOP + 8, lp.HIT) and left + width <= laid.width
    assert top == (lp.HEIGHT - lp.HIT) // 2


def test_a_recording_that_can_be_paused_has_a_button_for_it_before_stop() -> None:
    state = {"kind": "handsfree", "message": "Meeting", "started_at": 1.0, "side": "pause"}
    laid = layout(state, elapsed=186)
    assert names(laid) == ["mic", "bars", "label", "quiet", "side", "stop"]
    # Stop stays where it was, at the end, and a click on one never lands on the other.
    assert laid.control == laid.part("stop") and laid.side == laid.part("side")
    side, stop = laid.hit(laid.side), laid.hit()
    assert side[0] + side[2] <= stop[0] + 2
    assert laid.width <= lp.MAX_WIDTH

    paused = layout({"kind": "paused", "message": "Paused", "detail": "3:06", "side": "resume"})
    assert names(paused) == ["bars", "label", "quiet", "side", "stop"]  # the bars lie flat
    assert len(set(lp.BAR_FLAT)) == 1 and paused.quiet == "3:06"
    content = pill_content({"kind": "paused", "detail": "3:06", "side": "resume"})
    assert (content.side, content.side_name, content.action) == ("resume", "Resume", "stop")


def test_the_ring_round_the_microphone_is_as_large_as_stop_and_as_far_from_its_end() -> None:
    state = {"kind": "handsfree", "message": "Hands-free", "started_at": 1.0, "ring": True}
    laid = layout(state, elapsed=42)
    assert names(laid) == ["ring", "bars", "quiet", "stop"]
    ring, stop = laid.part("ring"), laid.part("stop")
    assert ring.width == stop.width == lp.STOP
    assert ring.x == laid.width - (stop.x + stop.width)


def test_the_app_the_words_go_to_sits_before_the_buttons() -> None:
    target = {"name": "Slack", "icon": "/icons/slack.png", "note": ""}
    state = {"kind": "handsfree", "message": "Hands-free", "started_at": 1.0, "side": "pause"}
    laid = layout({**state, "target": target}, elapsed=42)
    assert names(laid) == ["mic", "bars", "quiet", "target", "side", "stop"]
    assert laid.part("target").width == lp.TARGET and laid.width <= lp.MAX_WIDTH
    laid = layout({**state, "target": {**target, "note": "Will ask"}}, elapsed=42)
    assert names(laid) == ["mic", "bars", "quiet", "target", "note", "side", "stop"]
    assert names(layout({"kind": "live", "target": target})) == ["mic", "bars", "target"]


@pytest.mark.parametrize(
    "state",
    [
        {"kind": "live", "message": "Listening", "side": "pause"},  # a dictation
        {"kind": "done", "message": "42 words", "side": "pause"},
        {"kind": "handsfree", "message": "Meeting", "side": "shutdown"},  # not one of them
        {"kind": "handsfree", "message": "Meeting"},
    ],
)
def test_no_other_state_has_a_second_button(state) -> None:
    assert layout(state).side is None


def test_pasted_says_where_with_ctrl_z_and_copied_is_a_clipboard() -> None:
    pasted = layout(
        {"kind": "done", "message": "42 words", "detail": "→ Slack", "action": "undo_paste"}
    )
    assert names(pasted) == ["glyph", "label", "quiet"]
    assert pasted.label == "Pasted in Slack" and pasted.quiet == "Ctrl+Z"  # not ⌘Z on Linux
    assert pasted.control == pasted.part("quiet")  # the hint is the undo control
    copied = layout({"kind": "done", "message": "42 words", "detail": "Copied"})
    assert names(copied) == ["glyph", "label"] and copied.label == "Copied"


def test_errors_are_a_coral_dot_and_chips_are_controls() -> None:
    miss = layout({"kind": "quiet", "message": "Didn’t catch that"})
    assert names(miss) == ["error", "label"] and miss.control is None
    record = layout({"kind": "info", "message": "Zoom call", "action": "record_meeting"})
    assert names(record) == ["label", "chip"]
    chip = record.part("chip")
    assert chip is not None and chip.width == 7 * len("Record") + 2 * lp.CHIP_PAD
    assert record.control == chip


def test_long_results_drop_the_detail_then_cut_the_label_within_the_widest() -> None:
    state = {
        "kind": "error",
        "message": "Allow Accessibility so Talkies can paste",
        "detail": "The words are on the clipboard",
        "action": "open_permissions",
    }
    laid = layout(state)
    assert laid.width <= lp.MAX_WIDTH
    assert "quiet" not in names(laid)
    assert laid.label.endswith(overlay.ELLIPSIS) and measure(laid.label) <= laid.part("label").width


def test_the_words_so_far_are_cut_from_the_left_and_never_shrink() -> None:
    words = "and then we can ship the pill on Friday after the review with everyone"
    laid = layout({"kind": "live", "message": "Listening"}, partial=words)
    assert laid.width <= lp.WORDS_MAX_WIDTH
    assert laid.label.startswith(overlay.ELLIPSIS) and laid.label.endswith("everyone")
    short = layout({"kind": "live", "message": "Listening"}, partial="and", floor=120)
    assert short.part("label").width == 120


def test_the_clock_and_a_cut_label() -> None:
    assert lp.clock_text(4.9) == "0:04" and lp.clock_text(3720) == "62:00"
    assert lp.clock_text(-3) == "0:00"
    assert lp.fit_right("Hello world", 1000, measure) == "Hello world"
    assert lp.fit_right("Hello world", 7 * 6, measure) == "Hello" + overlay.ELLIPSIS
    assert lp.fit_right("Hello", 1, measure) == overlay.ELLIPSIS


def test_bars_follow_the_level_in_whole_even_pixels_and_hold_still_without_one() -> None:
    motion = lp.BarMotion(random.Random(4))
    assert motion.tick(None, 0.0) == list(lp.BAR_STILL)
    quiet = [motion.tick(0.0, step * 0.033) for step in range(30)][-1]
    loud = [motion.tick(1.0, 1 + step * 0.033) for step in range(30)][-1]
    assert sum(loud) > sum(quiet)
    for heights in (quiet, loud):
        assert all(lp.BAR_MIN_H <= h <= lp.BAR_MAX_H and h % 2 == 0 for h in heights)
    assert lp.bar_heights([0, 0.5, 1, 2, -1]) == [4, 8, 14, 14, 4]


def test_the_default_place_is_under_the_top_bar_on_the_monitor_with_the_pointer() -> None:
    # A 3440x1440 monitor above a 1920x1200 laptop panel; the top bar on the laptop.
    laptop, big = (762, 1440, 1920, 1200), (0, 0, 3440, 1440)
    work = lp.usable_area(laptop, (762, 1472, 1920, 1168), True)
    assert work == (762, 1472, 1920, 1168)
    assert lp.default_origin(200, laptop, work) == (762 + 860, 1472 + lp.TOP_GAP)
    assert lp.default_origin(200, big, lp.usable_area(big, big, False)) == (1620, lp.TOP_GAP)
    # A work area that is the whole X screen (_NET_WORKAREA) says nothing: a bar's height.
    screen = (0, 0, 3440, 2640)
    assert lp.usable_area(laptop, screen, True) == (762, 1440 + lp.TOP_BAR, 1920, 1200 - 32)
    assert lp.usable_area(big, screen, False) == big
    assert lp.usable_area(big, None, False) == big


def test_capitals_sit_on_the_middle_line() -> None:
    cut = Path(overlay.__file__).parent / "assets" / "pill-fonts"
    fraction = lp.cap_height_fraction(cut / "AtkinsonHyperlegibleNext-SemiBold.ttf")
    assert fraction == pytest.approx(0.668)
    assert lp.cap_height_fraction(cut / "missing.ttf") == 0.7
    baseline = lp.text_baseline(fraction * lp.TEXT_PX)
    assert baseline == 21 and abs((baseline - fraction * lp.TEXT_PX / 2) - lp.HEIGHT / 2) < 0.5


def test_every_state_fits_and_keeps_its_parts_inside() -> None:
    states = [
        {"kind": kind, "message": message}
        for kind in overlay.KINDS
        for message in ("", "Short", "A much longer message than the pill can hold at all")
    ]
    for state in states:
        state["started_at"] = time.time()
        content = pill_content(state)
        if content is None:
            continue
        laid = layout(state)
        widest = {
            **dict.fromkeys(("held", "fixed", "choose", "reading", "agent"), lp.HELD_MAX_WIDTH),
            "fixing": lp.WORDS_MAX_WIDTH,
        }.get(state["kind"], lp.MAX_WIDTH)
        assert lp.MIN_WIDTH <= laid.width <= widest
        right = max(part.x + part.width for part in laid.parts) if laid.parts else 0
        assert all(part.x >= lp.PAD - 1 for part in laid.parts)
        round_end = content.control == "stop" or content.second
        assert right <= laid.width - (5 if round_end else lp.PAD - 1)


def test_the_gtk_pill_draws_offscreen(tmp_path: Path) -> None:
    pytest.importorskip("cairo")
    gi = pytest.importorskip("gi")
    del gi
    from talkies import gtk_pill

    loaded = gtk_pill.load_gi()
    if loaded is None:
        pytest.skip("no GTK 3 and Pango here")
    type_ = gtk_pill.Type(
        loaded["Pango"], loaded["PangoCairo"], loaded["cairo"], overlay._register_bundled_fonts()
    )
    state = {"kind": "handsfree", "message": "Meeting", "started_at": time.time() - 186}
    path = tmp_path / "meeting.png"
    laid = gtk_pill.render_png(str(path), state, type_, elapsed=186)
    assert laid.quiet == "3:06" and path.stat().st_size > 0
    # The pause and resume buttons are drawn, and light up under the pointer.
    drawn = set()
    for side in ("pause", "resume"):
        kind = "handsfree" if side == "pause" else "paused"
        for hover in ("", side):
            state = {"kind": kind, "message": "Meeting", "detail": "3:06", "side": side}
            assert gtk_pill.render_png(str(path), state, type_, elapsed=186, hover=hover).side
            drawn.add(path.read_bytes())
    assert len(drawn) == 4


HELD = {
    "kind": "held",
    "message": "“Could you send me the quarterly plan…”",
    "detail": "Couldn’t check the field",
    "action": "paste_here",
    "second_action": "paste_back",
}


def test_a_held_dictation_shows_why_and_two_buttons_that_dont_overlap() -> None:
    laid = layout(HELD)
    assert [part.name for part in laid.parts] == ["label", "quiet", "chip", "second"]
    assert laid.quiet == "Couldn’t check the field"  # never dropped for room: the words are cut
    assert laid.width <= lp.HELD_MAX_WIDTH
    first, second = laid.hit(laid.control), laid.hit(laid.second)
    assert first[0] + first[2] <= second[0]  # a click is never on both
    alone = layout({**HELD, "second_action": ""})
    assert alone.second is None and [part.name for part in alone.parts][-1] == "chip"


def test_only_a_held_pill_has_a_second_button() -> None:
    content = pill_content({"kind": "done", "action": "undo_paste", "second_action": "paste_back"})
    assert content.second == "" and content.action == "undo_paste"


def test_a_long_dictation_is_undone_or_looked_over() -> None:
    state = {"kind": "done", "message": "212 words", "detail": "→ Ghostty"}
    state |= {"action": "undo_paste", "second_action": "look_over"}
    content = pill_content(state)
    assert (content.action, content.second) == ("undo_paste", "look_over")
    assert content.second_text == "Look it over"
    assert names(layout(state))[-1] == "second"


def test_a_paused_dictation_offers_to_go_on_and_to_finish() -> None:
    state = {
        **{"kind": "paused", "message": "Paused", "detail": "0:42"},
        **{"action": "resume", "second_action": "stop"},
    }
    laid = layout(state)
    assert names(laid) == ["bars", "label", "quiet", "chip", "second"]
    content = pill_content(state)
    assert (content.control_text, content.second_text) == ("Go on", "Finish")
    assert (content.action, content.second) == ("resume", "stop")
    # The reminder is a sentence, and all of it is there.
    long = layout({**state, "message": "Still paused. Your words are safe."})
    assert long.label == "Still paused. Your words are safe." and long.quiet == "0:42"
    assert long.width <= lp.HELD_MAX_WIDTH
