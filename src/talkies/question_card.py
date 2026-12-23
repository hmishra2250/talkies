"""The card that shows a coding agent's question (questions.py), where the pill would be.

A question has to be read whole, which the pill's one short line can't do, so it is a small card
in the pill's colours and type instead: who asks, the question on as many lines as it needs, how
to answer, and Decline. What is on it and where is worked out here, in plain Python with y counted
down from the top, and drawn by each desktop's own pill process: macos_question.py, gtk_question.py
and, where GTK is missing, ``tk_card``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .overlay import ELLIPSIS

MAX_LINES = 7  # of the question; its 200 characters take four or five
DECLINE = "Decline"
DECLINE_NAME = "Decline to answer"

Measure = Callable[[str], float]


@dataclass(frozen=True, slots=True)
class CardContent:
    title: str  # "Claude Code asks"
    question: str
    hint: str  # "Hold fn to answer, Esc to decline"
    action: str

    @property
    def spoken(self) -> str:
        """What a screen reader says as it appears."""

        return f"{self.title}: {self.question} {self.hint}".strip()


@dataclass(frozen=True, slots=True)
class Sizes:
    """One desktop's measures, in its own units. The line heights are those of its fonts."""

    max_width: float
    min_width: float
    pad_x: float
    pad_y: float
    gap: float  # between the title, the question and the last row
    quiet_line: float
    question_line: float
    button_height: float
    button_pad: float


@dataclass(frozen=True, slots=True)
class CardLayout:
    width: int
    height: int
    title: str
    lines: tuple[str, ...]  # the question, wrapped
    hint: str
    x: float  # the left edge of every line
    title_y: float
    question_y: float
    hint_y: float
    button: tuple[float, float, float, float]  # x, y, width, height


def card_content(state: dict[str, Any]) -> CardContent | None:
    """What a normalised overlay state puts on the card; None when it isn't a question."""

    if state.get("kind") != "question" or state.get("status") == "hidden":
        return None
    return CardContent(
        title=str(state.get("detail") or "An assistant asks"),
        question=str(state.get("message") or ""),
        hint=str(state.get("hint") or ""),
        action=str(state.get("action") or ""),
    )


def wrap(text: str, width: float, measure: Measure, max_lines: int = MAX_LINES) -> list[str]:
    """``text`` on lines that each fit ``width``, broken between words, or inside one that is
    longer than a line (a path, or a language written without spaces)."""

    lines: list[str] = []
    line = ""
    for word in text.split():
        joined = f"{line} {word}" if line else word
        if measure(joined) <= width:
            line = joined
            continue
        if line:
            lines.append(line)
        while measure(word) > width and len(word) > 1:
            fits = _fitting(word, width, measure)
            lines.append(word[:fits])
            word = word[fits:]
        line = word
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and measure(last + ELLIPSIS) > width:
            last = last[:-1]
        lines = [*lines[: max_lines - 1], last.rstrip() + ELLIPSIS]
    return lines


def _fitting(word: str, width: float, measure: Measure) -> int:
    """How many of its first characters fit; one at least, so wrapping always gets on."""

    count = 1
    while count < len(word) and measure(word[: count + 1]) <= width:
        count += 1
    return count


def lay_out(
    content: CardContent, sizes: Sizes, *, measure_question: Measure, measure_quiet: Measure
) -> CardLayout:
    """The card for one question: as narrow as its longest line, and never wider than allowed."""

    room = sizes.max_width - 2 * sizes.pad_x
    lines = wrap(content.question, room, measure_question)
    button_width = measure_quiet(DECLINE) + 2 * sizes.button_pad
    hint = wrap(content.hint, room - button_width - sizes.gap, measure_quiet, 1)
    title = wrap(content.title, room, measure_quiet, 1)
    row = (measure_quiet(hint[0]) if hint else 0.0) + sizes.gap + button_width
    widest = max(
        [measure_question(line) for line in lines]
        + [measure_quiet(line) for line in title]
        + [row, sizes.min_width - 2 * sizes.pad_x]
    )
    width = math.ceil(min(widest, room) + 2 * sizes.pad_x)
    title_y = sizes.pad_y
    question_y = title_y + sizes.quiet_line + sizes.gap / 2
    button_y = question_y + len(lines) * sizes.question_line + sizes.gap
    return CardLayout(
        width=width,
        height=math.ceil(button_y + sizes.button_height + sizes.pad_y),
        title=title[0] if title else "",
        lines=tuple(lines),
        hint=hint[0] if hint else "",
        x=sizes.pad_x,
        title_y=title_y,
        question_y=question_y,
        hint_y=button_y + (sizes.button_height - sizes.quiet_line) / 2,
        button=(
            width - sizes.pad_x - button_width,
            button_y,
            button_width,
            sizes.button_height,
        ),
    )


def on_button(layout: CardLayout, x: float, y: float) -> bool:
    left, top, width, height = layout.button
    return left <= x < left + width and top <= y < top + height


# Pixels for the GNOME card and the Tk one: the pill's 14 px type, and a pixel more for the
# question itself.
QUIET_PX = 14
QUESTION_PX = 15


def pixel_sizes(quiet_line: float, question_line: float) -> Sizes:
    return Sizes(
        max_width=420,
        min_width=300,
        pad_x=16,
        pad_y=14,
        gap=12,
        quiet_line=quiet_line,
        question_line=question_line,
        button_height=26,
        button_pad=12,
    )


def tk_card(
    root: Any,
    faces: dict[str, Any],
    place: Callable[[int, int], tuple[int, int]],
    decline: Callable[[str], None],
) -> tuple[Callable[[CardContent], None], Callable[[], None]]:
    """The card on a desktop without GTK: how to show one, and how to put it away. A plain
    rectangle, as Tk draws no transparency."""

    import tkinter as tk
    from tkinter import font

    from .overlay import (
        _OSD_BG,
        _OSD_BUTTON_BG,
        _OSD_BUTTON_HOVER,
        _OSD_EDGE,
        _OSD_META,
        _OSD_TEXT,
    )

    label, quiet = faces["label"], faces["quiet"]
    question_font = font.Font(root, family=label.family, size=-QUESTION_PX, weight=label.weight)
    quiet_font = font.Font(root, family=quiet.family, size=-QUIET_PX, weight=quiet.weight)
    window = tk.Toplevel(root)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    window.configure(bg=_OSD_BG, takefocus=0)
    canvas = tk.Canvas(window, bg=_OSD_BG, highlightthickness=1, borderwidth=0, takefocus=0)
    canvas.configure(highlightbackground=_OSD_EDGE)
    canvas.pack()
    sizes = pixel_sizes(quiet_font.metrics("linespace"), question_font.metrics("linespace"))

    def show(content: CardContent) -> None:
        laid = lay_out(
            content, sizes, measure_question=question_font.measure, measure_quiet=quiet_font.measure
        )
        canvas.delete("all")
        canvas.configure(width=laid.width, height=laid.height)

        def write(text: str, y: float, face: Any, colour: str) -> None:
            canvas.create_text(laid.x, y, text=text, anchor="nw", font=face, fill=colour)

        write(laid.title, laid.title_y, quiet_font, _OSD_META)
        for number, line in enumerate(laid.lines):
            y = laid.question_y + number * sizes.question_line
            write(line, y, question_font, _OSD_TEXT)
        write(laid.hint, laid.hint_y, quiet_font, _OSD_META)
        x, y, width, height = laid.button
        canvas.create_rectangle(
            x, y, x + width, y + height, fill=_OSD_BUTTON_BG, width=0, tags=("button", "face")
        )
        canvas.create_text(
            x + width / 2,
            y + height / 2,
            text=DECLINE,
            font=quiet_font,
            fill=_OSD_TEXT,
            tags="button",
        )
        canvas.tag_bind("button", "<ButtonRelease-1>", lambda _event: decline(content.action))
        for event, colour in (("<Enter>", _OSD_BUTTON_HOVER), ("<Leave>", _OSD_BUTTON_BG)):
            canvas.tag_bind(
                "button", event, lambda _e, c=colour: canvas.itemconfigure("face", fill=c)
            )
        left, top = place(laid.width, laid.height)
        window.geometry(f"{laid.width + 2}x{laid.height + 2}+{left}+{top}")
        window.deiconify()
        window.lift()

    return show, window.withdraw
