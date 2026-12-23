"""The card a coding agent's question is shown on (question_card.py), and how it is put away."""

from __future__ import annotations

import queue

import pytest

from talkies import overlay
from talkies.platform import IS_MACOS
from talkies.question_card import (
    CardContent,
    card_content,
    lay_out,
    on_button,
    pixel_sizes,
    wrap,
)

STATE = {
    "kind": "question",
    "message": "Rename the column, or keep both?",
    "detail": "Claude Code asks (webshop)",
    "hint": "Hold fn to answer, Esc to decline",
}


def measure(text: str) -> float:
    return 8.0 * len(text)


def content(question: str = STATE["message"], hint: str = STATE["hint"]) -> CardContent:
    return CardContent(STATE["detail"], question, hint, "decline_question")


def laid_out(shown: CardContent):
    return lay_out(shown, pixel_sizes(18, 20), measure_question=measure, measure_quiet=measure)


def test_only_a_question_has_a_card() -> None:
    card = card_content(overlay._normalise_state(STATE))
    assert card == content()
    assert card.spoken.startswith("Claude Code asks (webshop): Rename")
    for kind in overlay.KINDS:
        if kind != "question":
            assert card_content(overlay._normalise_state({"kind": kind})) is None
    assert card_content(overlay._normalise_state({**STATE, "status": "hidden"})) is None


def test_a_question_wraps_between_words() -> None:
    assert wrap("one two three four", 8 * 9, measure) == ["one two", "three", "four"]
    assert wrap("", 80, measure) == []


def test_a_word_longer_than_a_line_is_broken_and_nothing_is_lost() -> None:
    path = "src/a/very/long/path/without/spaces.py"
    lines = wrap(f"See {path} now", 8 * 12, measure)
    assert all(len(line) <= 12 for line in lines)
    assert "".join(lines).replace(" ", "") == f"See{path}now"
    assert wrap("wide", 1, measure) == list("wide")  # never stuck, however narrow


def test_more_lines_than_there_is_room_for_end_in_an_ellipsis() -> None:
    lines = wrap("word " * 40, 8 * 9, measure, max_lines=3)
    assert len(lines) == 3 and lines[-1].endswith("…") and measure(lines[-1]) <= 8 * 9


@pytest.mark.parametrize("words", [1, 8, 40])
def test_everything_on_the_card_is_inside_it(words) -> None:
    laid, sizes = laid_out(content("word " * words)), pixel_sizes(18, 20)
    room = laid.width - 2 * sizes.pad_x
    assert sizes.min_width <= laid.width <= sizes.max_width
    assert all(measure(line) <= room for line in (*laid.lines, laid.title, laid.hint))
    x, y, width, height = laid.button
    assert x + width == laid.width - sizes.pad_x and y + height + sizes.pad_y == laid.height
    assert laid.x + measure(laid.hint) <= x  # the hint stops short of the button
    assert laid.question_y + len(laid.lines) * sizes.question_line <= y
    assert on_button(laid, x + 1, y + 1) and not on_button(laid, laid.x, laid.title_y)


def test_the_pill_says_what_kind_of_state_it_shows(monkeypatch) -> None:
    handle = overlay.OverlayHandle(queue.Queue(), queue.Queue(), None, None, lambda _action: None)
    now = [50.0]
    monkeypatch.setattr(overlay.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(overlay, "_current_overlay", None)
    assert overlay.pill_kind() == ""
    monkeypatch.setattr(overlay, "_current_overlay", handle)
    assert overlay.pill_kind() == ""
    handle.publish(STATE)
    now[0] += 3600
    assert overlay.pill_kind() == "question"  # until something else is shown
    handle.publish({"kind": "level", "level": 0.4})
    assert overlay.pill_kind() == "question"
    handle.publish({"kind": "done", "message": "Answered Claude Code"})
    assert overlay.pill_kind() == "done"
    now[0] += 2
    assert overlay.pill_kind() == ""  # it has hidden by itself
    handle.publish(STATE)
    handle.publish({"status": "hidden"})
    assert overlay.pill_kind() == ""


# ---- the Mac's -------------------------------------------------------------------------------


@pytest.mark.skipif(not IS_MACOS, reason="AppKit")
@pytest.mark.parametrize("look", ["light", "dark"])
def test_the_mac_card_draws_every_line_in_its_window(look) -> None:
    from talkies.macos_question import QuestionCard

    actions: queue.Queue = queue.Queue()
    card = QuestionCard(actions, appearance=look, reduce_transparency=True)
    for question in ("Which port?", "word " * 40, "Which port?"):  # and back to a short one
        laid = card.render(content(question))
        assert [str(line.stringValue()) for line in card.lines] == list(laid.lines)
        size = card.root.frame().size
        assert (size.width, size.height) == (laid.width, laid.height)
        for view in (*card.lines, card.title, card.hint, card.chip, card.button):
            frame = view.frame()
            assert frame.origin.y >= 0 and frame.origin.y + frame.size.height <= laid.height
        # Not cut short: each line's text fits the label it is in.
        assert all(line.fittingSize().width <= line.frame().size.width + 0.5 for line in card.lines)
    assert card.button.accessibilityLabel() == "Decline to answer"
    card.button.performClick_(None)
    assert actions.get_nowait() == "decline_question"


@pytest.mark.skipif(not IS_MACOS, reason="AppKit")
def test_the_mac_card_never_takes_the_keyboard() -> None:
    from AppKit import NSWindowStyleMaskNonactivatingPanel

    from talkies.macos_question import QuestionCard

    panel = QuestionCard(queue.Queue()).panel
    assert panel.styleMask() & NSWindowStyleMaskNonactivatingPanel
    assert not panel.canBecomeKeyWindow() and not panel.canBecomeMainWindow()
