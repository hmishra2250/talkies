"""The GNOME pill's geometry: sizes, colours, layout and the level bars' motion.

Plain Python and the standard library only: gtk_pill.py draws with it under the system Python
(PyGObject and pycairo), and the tests run it anywhere.

Design: docs/design-system/v2/index.html, "The pill", for GNOME. The Mac pill's states, symbols
and words (overlay.pill_content decides them for both pills): a microphone and live level bars
while listening, three dots while working, a check and where the words went once pasted, a
clipboard when copied, a coral dot for an error, a round stop button for hands-free, a meeting or
a voice note. The spec's 78 % #1C2729 assumes a blur behind it, which GTK can't do: unblurred,
a window title showed through. So it is #1C2729 at 94 %, with the Mac pill's rim: nothing behind
it is legible, and the anti-aliased edge stays (opaque where there is no compositor).

Size: the Mac pill is 26 pt. This one is 32 px tall, the height of GNOME Shell's top bar (2.2 em
of 11 pt Cantarell), which it sits just under, and its type is 14 px, GNOME's 11 pt interface
size: the same 44 % of the height as the Mac pill's 11.5 pt in 26. GNOME's own on-screen display
(the volume pill) is 56 px with a 32 px icon, but it is up for a second; this pill can be up for
an hour's meeting, so it takes the smaller size of the Shell's chrome. The rest is the Mac pill
scaled by 32/26, rounded to whole pixels so straight edges stay sharp at 100 % scale.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .overlay import (
    ELLIPSIS,
    PILL_HELD_MAX_WIDTH,
    PillContent,
    clamp_origin,
    clock_text,
    fit_from_left,
    pill_row,
)

# ---- geometry, in pixels -------------------------------------------------------------------------

HEIGHT = 32
RADIUS = HEIGHT / 2
PAD = 12  # the Mac's 10 pt
GAP = 8  # the Mac's 6 pt
MIN_WIDTH = 56  # Working: three dots
MAX_WIDTH = 248  # results; the Mac's 200 pt
WORDS_MAX_WIDTH = 392  # listening with the words so far; the Mac's 320 pt
HELD_MAX_WIDTH = 564  # a held dictation with its two buttons; the Mac's 460 pt
TEXT_PX = 14
TEXT_WEIGHT = 600  # the label, as on the Mac
QUIET_WEIGHT = 500  # the clock, Ctrl+Z and details
GLYPH = 16  # the microphone, check and clipboard (a 24-unit drawing, scaled)
STROKE = 1.5  # their line width
ERROR_DOT = 8
BARS = 5
BAR_W = 3
BAR_GAP = 2
BARS_W = BARS * BAR_W + (BARS - 1) * BAR_GAP  # 23
BAR_MAX_H = 14
BAR_MIN_H = 4
BAR_FLAT = (6, 6, 6, 6, 6)  # paused: all alike
BAR_STILL = (4, 10, 14, 10, 4)  # the drawing's bars: shown when no level is heard
DOT = 5
DOT_GAP = 4
DOTS_W = 3 * DOT + 2 * DOT_GAP  # 23
STOP = 22
STOP_SQUARE = 8
PAUSE_BAR = (3, 9)  # each of the pause button's two bars: width, height
PAUSE_BAR_GAP = 3
PLAY = (8, 10)  # the resume button's triangle
# The stop button's centre is the capsule end's: 5 px from its top, bottom and end.
STOP_OVERHANG = PAD - (HEIGHT - STOP) // 2  # 7
RING_W = 1.75  # the ring round the microphone, as large as the stop button
TARGET = 18  # the icon of the app the words will go to
TARGET_FAINT = 0.45  # when they may not get there
HIT = 28  # the controls' hit area, as on the Mac
CHIP_H = 22
CHIP_PAD = 10
MARGIN = 12  # transparent room around the capsule for its shadow (with a compositor)
TOP_GAP = 8  # below GNOME's top bar
TOP_BAR = 32  # GNOME Shell's top bar when the work area doesn't say where it is
FRAME_MS = 33

# ---- colour: the Mac pill's dark tokens (docs/design-system/v2, .D .gp) --------------------------

Rgba = tuple[float, float, float, float]


def rgba(hex_colour: str, alpha: float = 1.0) -> Rgba:
    red, green, blue = (int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return red, green, blue, alpha


FILL = rgba("#1C2729", 0.94)  # nothing behind it legible: there is no blur
FILL_OPAQUE = rgba("#1C2729")  # without a compositor
RIM = rgba("#FFFFFF", 0.14)  # inset 0 0 0 .5px at 22 %: 1 px, a little lighter
HIGHLIGHT = rgba("#FFFFFF", 0.16)  # inset 0 1px 0, softened: GNOME's chrome has no gloss
EDGE = rgba("#000000", 0.2)  # 0 0 0 .5px rgba(0,0,0,.4) outside: 1 px at half the alpha
SHADOW = rgba("#000000", 0.6)  # 0 6px 16px -6px
INK = rgba("#F4F2EE")
QUIET = rgba("#F4F2EE", 0.75)
DOTS_COLOUR = rgba("#F4F2EE", 0.6)
MIC = rgba("#9DDDDD")
BARS_COLOUR = rgba("#85CED1")  # Aqua Splash
RING_TRACK = rgba("#F4F2EE", 0.18)
REST = rgba("#98A3A5")  # the bars of a paused recording
OK = rgba("#7FD6AA")
CORAL = rgba("#E0574A")
CONTROL = rgba("#7F7F7F", 0.25)  # the stop button and chips
CONTROL_HOVER = rgba("#7F7F7F", 0.4)

# The control's words on Linux (the Mac shows ⌘Z for undo).
CONTROL_TEXT = {"undo_paste": "Ctrl+Z"}

# ---- layout --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Part:
    # mic, ring (with the microphone in it), bars, dots, glyph, error, label, quiet, target, note,
    # side, stop, chip, second
    name: str
    x: int
    width: int


@dataclass(frozen=True, slots=True)
class Layout:
    width: int
    parts: tuple[Part, ...]
    label: str  # the label's text, cut to fit
    quiet: str  # the clock, Ctrl+Z or the detail ("" when not shown)
    control: Part | None  # what a click acts on
    second: Part | None = None  # and a held pill's other chip
    side: Part | None = None  # the pause or resume button, before the stop button

    def part(self, name: str) -> Part | None:
        return next((part for part in self.parts if part.name == name), None)

    def hit(self, part: Part | None = None) -> tuple[int, int, int, int] | None:
        """The control's hit area (x, y, w, h), or that of ``part`` (the side button, a held
        pill's other chip): 28 px, wider than the drawn control. Two round buttons' areas meet
        and don't overlap."""

        control = part or self.control
        if control is None:
            return None
        if self.second is not None:  # two side by side: each only as wide as it is drawn
            return control.x, (HEIGHT - HIT) // 2, control.width, HIT
        width = max(HIT, control.width + 8)
        left = max(0, control.x + control.width // 2 - width // 2)
        width = min(width, self.width - left)
        return left, (HEIGHT - HIT) // 2, width, HIT


def fit_right(text: str, max_width: float, measure: Callable[[str], float]) -> str:
    """``text`` cut at the right, with an ellipsis, until ``measure`` says it fits."""

    if measure(text) <= max_width:
        return text
    for end in range(len(text) - 1, 0, -1):
        cut = text[:end].rstrip() + ELLIPSIS
        if measure(cut) <= max_width:
            return cut
    return ELLIPSIS


def quiet_text(content: PillContent, elapsed: float) -> str:
    """The quiet words after the label: the clock, the undo key, or the detail."""

    if content.clock:
        return clock_text(elapsed)
    if content.control == "hint":
        return CONTROL_TEXT.get(content.action, content.control_text)
    return content.detail


def pill_layout(
    content: PillContent,
    *,
    measure_label: Callable[[str], float],
    measure_quiet: Callable[[str], float],
    quiet: str,
    floor: int = 0,
) -> Layout:
    """Lay a state's parts out as the Mac pill does (overlay.pill_row): the symbol, the label,
    the quiet text and the control. Past the widest a pill may be, the detail goes first, then
    the label is cut (from the left for the words so far, so the newest stay). ``floor`` is the
    narrowest the words so far may be: the pill grows while they come, it doesn't twitch."""

    chip_text = content.control_text if content.control == "chip" else ""
    held = content.shape == "held" or bool(content.second)  # nothing of it is dropped to fit
    wide = held or content.max_width == PILL_HELD_MAX_WIDTH  # or two buttons (second_pill.py)

    def parts(detail: bool, label_width: int | None = None) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        if content.shape == "listening":
            microphone = ("ring", STOP) if content.ring else ("mic", GLYPH)
            found += [microphone, ("bars", BARS_W)]
        elif content.shape == "resting":
            found.append(("bars", BARS_W))
        elif content.shape == "working":
            found.append(("dots", DOTS_W))
        elif content.shape in {"pasted", "copied", "check"}:
            found.append(("glyph", GLYPH))
        elif content.shape == "error":
            found.append(("error", ERROR_DOT))
        if content.text:
            width = math.ceil(measure_label(content.text))
            if content.partial:
                width = max(width, floor)
            found.append(("label", width if label_width is None else label_width))
        if quiet and (detail or content.clock or content.control == "hint"):
            found.append(("quiet", math.ceil(measure_quiet(quiet))))
        if content.target:
            found.append(("target", TARGET))
        if content.target_note:
            found.append(("note", math.ceil(measure_quiet(content.target_note))))
        if content.side:
            found.append(("side", STOP))
        if content.control == "stop":
            found.append(("stop", STOP))
        elif chip_text:
            found.append(("chip", math.ceil(measure_label(chip_text)) + 2 * CHIP_PAD))
        if content.second:
            found.append(("second", math.ceil(measure_label(content.second_text)) + 2 * CHIP_PAD))
        return found

    def row(found: list[tuple[str, int]]) -> Any:
        return pill_row(
            [width for _, width in found],
            tight_end=content.control == "stop" or bool(content.second),
            tight_start=content.ring,
            pad=PAD,
            gap=GAP,
            min_width=MIN_WIDTH,
            overhang=STOP_OVERHANG,
        )

    limit = (
        HELD_MAX_WIDTH
        if wide
        else WORDS_MAX_WIDTH
        if content.partial or content.target_note
        else MAX_WIDTH
    )
    shows_detail = True
    found = parts(detail=True)
    laid = row(found)
    if laid.width > limit and content.detail and not content.clock and not held:
        shows_detail = False
        found = parts(detail=False)
        laid = row(found)
    label = content.text
    if laid.width > limit and any(name == "label" for name, _ in found):
        fitted = max(24, int(dict(found)["label"] - (laid.width - limit)))
        cut = fit_from_left if content.partial else fit_right
        label = cut(content.text, fitted, measure_label)
        found = parts(detail=shows_detail, label_width=fitted)
        laid = row(found)
    placed = tuple(
        Part(name, round(x), width) for (name, width), x in zip(found, laid.xs, strict=True)
    )
    shown_quiet = quiet if any(part.name == "quiet" for part in placed) else ""
    control = next((part for part in placed if part.name in {"stop", "chip"}), None)
    if control is None and content.control == "hint":
        control = next((part for part in placed if part.name == "quiet"), None)
    return Layout(
        width=round(laid.width),
        parts=placed,
        label=label,
        quiet=shown_quiet,
        control=control,
        second=next((part for part in placed if part.name == "second"), None),
        side=next((part for part in placed if part.name == "side"), None),
    )


# ---- the level bars ------------------------------------------------------------------------------


def bar_heights(fractions: Iterable[float]) -> list[int]:
    """Bar heights in whole, even pixels, so each is centred on the middle line, sharp."""

    heights = []
    for fraction in fractions:
        height = BAR_MAX_H * max(0.0, min(float(fraction), 1.0))
        heights.append(max(BAR_MIN_H, min(BAR_MAX_H, 2 * round(height / 2))))
    return heights


class BarMotion:
    """The bars follow the microphone's level as the Mac pill's do: five targets under the
    drawing's envelope, scaled by the level, picked again every 90-160 ms and eased towards.
    No level heard (or animations off) holds the drawing's still bars: nothing moves that
    isn't the microphone."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.envelope = [h / BAR_MAX_H for h in BAR_STILL]
        self.levels = list(self.envelope)
        self.targets = list(self.envelope)
        self.next_target_at = 0.0

    def still(self) -> list[int]:
        self.levels = list(self.envelope)
        self.next_target_at = 0.0
        return bar_heights(self.levels)

    def tick(self, level: float | None, now: float) -> list[int]:
        if level is None:
            return self.still()
        if now >= self.next_target_at:
            spread = [(0.15 + 0.85 * level) * self.rng.uniform(0.75, 1.0) for _ in range(BARS)]
            self.targets = [max(0.2, e * s) for e, s in zip(self.envelope, spread, strict=True)]
            self.next_target_at = now + self.rng.uniform(0.09, 0.16)
        self.levels = [
            value + (target - value) * 0.32
            for value, target in zip(self.levels, self.targets, strict=True)
        ]
        return bar_heights(self.levels)


# ---- where it goes -------------------------------------------------------------------------------

Rect = tuple[int, int, int, int]  # x, y, width, height


def usable_area(monitor: Rect, workarea: Rect | None, primary: bool) -> Rect:
    """The part of a monitor the pill may use. GDK's work area (Mutter's per-monitor
    _GTK_WORKAREAS) is trusted when it lies inside the monitor; one that doesn't is the old
    whole-screen _NET_WORKAREA, so a top bar's height is left on the primary monitor instead."""

    mx, my, mw, mh = monitor
    if workarea is not None:
        wx, wy, ww, wh = workarea
        if mx <= wx and my <= wy and wx + ww <= mx + mw and wy + wh <= my + mh and ww and wh:
            return workarea
    bar = TOP_BAR if primary else 0
    return mx, my + bar, mw, mh - bar


def default_origin(width: int, monitor: Rect, area: Rect) -> tuple[int, int]:
    """The capsule's default place: centred on the monitor (under GNOME's clock), just below the
    top bar. Every pill goes there, a short dictation as well as an hour's meeting: one place
    to glance at, and clear of what is usually at the bottom of the screen, a call's controls
    (Zoom, Meet, Teams) and the box you are typing into in a chat."""

    x = monitor[0] + (monitor[2] - width) // 2
    return clamp_origin(area, (x, area[1] + TOP_GAP), (width, HEIGHT))


# ---- type ----------------------------------------------------------------------------------------


def text_baseline(cap_height: float) -> int:
    """The baseline, on a whole pixel, that centres capitals this tall on the middle line."""

    return round(HEIGHT / 2 + cap_height / 2)


def cap_height_fraction(path: Any, default: float = 0.7) -> float:
    """A font's capital height in ems (OS/2 sCapHeight over unitsPerEm), else ``default``."""

    import struct

    try:
        with open(path, "rb") as handle:
            data = handle.read()
        (count,) = struct.unpack(">H", data[4:6])
        tables = {}
        for i in range(count):
            tag, _sum, offset, _length = struct.unpack(">4sIII", data[12 + 16 * i : 28 + 16 * i])
            tables[tag] = offset
        head, os2 = tables[b"head"], tables[b"OS/2"]
        (units,) = struct.unpack(">H", data[head + 18 : head + 20])
        (version,) = struct.unpack(">H", data[os2 : os2 + 2])
        (cap,) = struct.unpack(">h", data[os2 + 88 : os2 + 90])
    except (OSError, KeyError, struct.error):
        return default
    return cap / units if version >= 2 and cap > 0 and units else default
