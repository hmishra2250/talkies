"""The Mac's card for stepping back through what was said (stepback.py): the question card's glass,
type and place, with two lines of a dictation, where and when it was said, and how to choose."""

from __future__ import annotations

from typing import Any

from AppKit import NSMakeRect

from . import macos_fonts
from . import macos_overlay as pill
from .macos_question import QuestionCard
from .stepback import LINES, PRIVATE, Card, lay_out

WIDTH = 420.0
PAD_X = 16.0
PAD_Y = 13.0
GAP = 9.0  # between the text and the line under it
COLUMN = 12.0  # and between that line's two ends, at least
TEXT_PT = 13.0
TEXT_WEIGHT = 500  # words to read, two lines of them: lighter than a question put to the user


class RecallCard(QuestionCard):
    """Like the pill it never takes the keyboard from the app in front."""

    def __init__(self, action_queue: Any, **look: Any) -> None:
        super().__init__(action_queue, **look)
        self.chip.setHidden_(True)
        self.button.setHidden_(True)
        self.hint.setAlignment_(2)  # NSTextAlignmentRight
        self.question_font = macos_fonts.ui_font(TEXT_PT, TEXT_WEIGHT)
        self._question_ruler.setFont_(self.question_font)
        self._stands_in = False

    def restyle(self) -> None:
        super().restyle()
        if getattr(self, "_stands_in", False):  # "Private dictation" isn't what was said
            for label in self.lines:
                label.setTextColor_(self.title.textColor())

    def render(self, content: Card) -> Any:  # type: ignore[override]
        """Apply a dictation to the views, without showing the window."""

        room = WIDTH - 2 * PAD_X
        laid = lay_out(
            content,
            room,
            COLUMN,
            measure_text=lambda text: self._width(self._question_ruler, text),
            measure_quiet=lambda text: self._width(self._quiet_ruler, text),
        )
        line, quiet = self.sizes.question_line, self.sizes.quiet_line
        height = PAD_Y + LINES * line + GAP + quiet + PAD_Y
        whole = NSMakeRect(0, 0, WIDTH, height)
        self.root.setFrameSize_((WIDTH, height))
        self.glass.setFrame_(whole)
        self.body.setFrame_(whole)
        while len(self.lines) < LINES:
            label = pill._label(self.question_font)
            self.root.addSubview_(label)
            self.lines.append(label)
        for number, label in enumerate(self.lines):
            text = laid.lines[number] if number < len(laid.lines) else ""
            self._set(label, text, PAD_Y + number * line, line)
        foot_y = PAD_Y + LINES * line + GAP
        self._set(self.title, laid.foot, foot_y, quiet)
        self._set(self.hint, laid.how, foot_y, quiet)
        self._stands_in = content.text == PRIVATE
        self.layout = _Size(WIDTH, height)
        self.restyle()
        return self.layout

    @staticmethod
    def _set(label: Any, text: str, y: float, height: float) -> None:
        inset = pill.TEXT_INSET
        label.setStringValue_(text)
        label.setFrame_(NSMakeRect(PAD_X - inset, y, WIDTH - 2 * PAD_X + 2 * inset, height))


class _Size:
    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
