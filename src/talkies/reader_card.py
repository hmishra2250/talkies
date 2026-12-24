"""The player that takes the pill's place while something is read aloud (readback.py): the sentence
being read, the word it has come to brighter than the rest, and one row of controls. What is on it
and where is worked out here, in plain Python, y counted down from the top; macos_reader.py draws
it. Linux's pill shows the same on its one line (``content``)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .overlay import PillContent

KIND, WORD_KIND = "reading", "read_word"
ACTIONS = ("read_back", "read_pause", "read_speed", "read_stop")
NAMES = {
    "read_back": "One sentence back",
    "read_pause": "Pause",
    "read_speed": "Reading speed",
    "read_stop": "Stop reading",
}
LINES = 3  # of the sentence in view; a longer one moves on with the word
LEAST_LINES = 1  # the card grows for a longer sentence, and keeps its height after
QUIET_ALPHA = 0.66  # the words around the one being read: 5:1 on the card, light or dark

Measure = Callable[[str], float]


def kept(state: dict[str, Any], kind: str) -> dict[str, Any]:
    """What this state has beside every other's (overlay._normalise_state keeps it)."""

    if kind != KIND:
        return {}
    word = [int(part) for part in state.get("word") or (0, 0)][:2]
    return {
        "place": str(state.get("place") or ""),
        "paused": bool(state.get("paused")),
        "speed": float(state.get("speed") or 1.0),
        "word": word if len(word) == 2 else [0, 0],
        "follows": bool(state.get("follows")),
    }


def word_update(item: Any) -> tuple[int, int] | None:
    """The word a queue item says the voice has come to, when it says only that."""

    if isinstance(item, dict) and item.get("kind") == WORD_KIND:
        return int(item.get("start") or 0), int(item.get("length") or 0)
    return None


def speed_label(speed: float) -> str:
    return f"{speed:g}×"


def content(state: dict[str, Any]) -> PillContent:
    """On a one-line pill: how the sentence begins, Pause and Stop."""

    from .overlay import PILL_HELD_MAX_WIDTH, PillContent

    paused = state["paused"]
    return PillContent(
        shape="plain",
        text=state["message"],
        detail="",
        clock=False,
        action="read_pause",
        control="chip",
        control_text="Go on" if paused else "Pause",
        control_name="Go on reading" if paused else NAMES["read_pause"],
        spoken="",  # it is being read out already
        auto_hide_ms=0,
        second="read_stop",
        second_text="Stop",
        max_width=PILL_HELD_MAX_WIDTH,
    )


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    start: int  # where it begins in the sentence


@dataclass(frozen=True, slots=True)
class Sizes:
    width: float
    pad_x: float
    pad_y: float
    gap: float  # between the sentence and the controls
    line: float  # a line of the sentence
    quiet_line: float
    control: float  # a control's height, and a round one's width
    control_gap: float
    chip_pad: float


@dataclass(frozen=True, slots=True)
class Layout:
    height: float
    lines: tuple[Line, ...]  # those in view
    text_y: float
    controls_y: float
    controls: dict[str, tuple[float, float]]  # action -> x and width
    place_x: float  # the right edge of "2 of 14"


def wrapped(sentence: str, width: float, measure: Measure) -> list[Line]:
    """The sentence on lines that fit, each with where it begins."""

    from .question_card import wrap

    lines, at = [], 0
    for text in wrap(sentence, width, measure, max_lines=1_000):
        start = max(sentence.find(text, at), at)
        lines.append(Line(text, start))
        at = start + len(text)
    return lines or [Line("", 0)]


def in_view(lines: list[Line], at: int, count: int = LINES) -> list[Line]:
    """The lines around the word at ``at``: the one before it stays in view, and so does what is
    coming."""

    on = max((n for n, line in enumerate(lines) if line.start <= at), default=0)
    first = max(0, min(on - 1, len(lines) - count))
    return lines[first : first + count]


def lit(line: Line, word: tuple[int, int]) -> tuple[int, int]:
    """The part of a line that is the word being read: where in it, and how long (0: none)."""

    start, length = word
    left = max(start, line.start)
    right = min(start + length, line.start + len(line.text))
    while left < right and not line.text[left - line.start].isalnum():
        left += 1  # some voices give the comma before a word with it
    return (left - line.start, right - left) if right > left else (0, 0)


def lay_out(
    lines: list[Line],
    word_at: int,
    sizes: Sizes,
    *,
    speed: str,
    stop: str,
    measure_quiet: Measure,
    least: int = LEAST_LINES,
) -> Layout:
    """``least``: how many lines there is room for however short the sentence, so that the card
    doesn't change its height with each."""

    shown = in_view(lines, word_at)
    room = max(least, len(shown))
    controls_y = sizes.pad_y + room * sizes.line + sizes.gap
    x = sizes.pad_x
    controls = {}
    chip = measure_quiet(speed) + 2 * sizes.chip_pad
    for action, width in (
        ("read_back", sizes.control),
        ("read_pause", sizes.control),
        ("read_speed", max(chip, sizes.control * 1.8)),
    ):
        controls[action] = (x, width)
        x += width + sizes.control_gap
    stop_width = measure_quiet(stop) + 2 * sizes.chip_pad
    stop_x = sizes.width - sizes.pad_x - stop_width
    controls["read_stop"] = (stop_x, stop_width)
    return Layout(
        height=math.ceil(controls_y + sizes.control + sizes.pad_y),
        lines=tuple(shown),
        text_y=sizes.pad_y,
        controls_y=controls_y,
        controls=controls,
        place_x=stop_x - sizes.gap,
    )
