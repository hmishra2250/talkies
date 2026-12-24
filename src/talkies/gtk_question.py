"""GNOME's card for a coding agent's question: a window of the pill's process (gtk_pill.py),
drawn as the pill is with Cairo and Pango. Its layout is question_card.py's."""

from __future__ import annotations

import math
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from . import linux_pill as lp
from .question_card import (
    DECLINE,
    KEY_GAP,
    KEY_RADIUS,
    OPTION_REACH,
    QUESTION_PX,
    QUIET_PX,
    CardContent,
    CardLayout,
    lay_out,
    on_button,
    on_option,
    pixel_sizes,
)

RADIUS = 16
Place = Callable[[int, int], tuple[int, int]]  # a card's width and height to its origin


class CardType:
    """The card's two faces, from the pill's (gtk_pill.Type)."""

    def __init__(self, type_: Any) -> None:
        self.type = type_
        pango = type_.Pango
        self.fonts = {}
        for role, face, pixels in (
            ("question", "label", QUESTION_PX),
            ("option", "quiet", QUESTION_PX),
            ("quiet", "quiet", QUIET_PX),
        ):
            font = type_.fonts[face].copy()
            font.set_absolute_size(pixels * pango.SCALE)
            self.fonts[role] = font
        self.sizes = pixel_sizes(self._line("quiet"), self._line("question"))

    def layout(self, cr: Any, text: str, role: str) -> Any:
        layout = self.type.layout(cr, text, "quiet")
        layout.set_font_description(self.fonts[role])
        return layout

    def _line(self, role: str) -> int:
        _ink, logical = self.layout(self.type.scratch, "Ag", role).get_extents()
        return math.ceil(logical.height / self.type.Pango.SCALE) + 1

    def measure(self, text: str, role: str) -> float:
        _ink, logical = self.layout(self.type.scratch, text, role).get_extents()
        return logical.width / self.type.Pango.SCALE

    def lay_out(self, content: CardContent) -> CardLayout:
        return lay_out(
            content,
            self.sizes,
            measure_question=lambda text: self.measure(text, "question"),
            measure_quiet=lambda text: self.measure(text, "quiet"),
        )

    def draw(self, cr: Any, text: str, role: str, x: float, y: float, colour: lp.Rgba) -> None:
        cr.move_to(x, y)
        cr.set_source_rgba(*colour)
        self.type.PangoCairo.show_layout(cr, self.layout(cr, text, role))


def paint_card(
    cr: Any,
    layout: CardLayout,
    type_: CardType,
    *,
    composited: bool = True,
    hover: bool = False,
    over: int = 0,
) -> None:
    """Draw the card into ``cr``, whose origin is the window's (the card is its margin in).
    ``over``: the option under the pointer."""

    import cairo

    from .gtk_pill import _rounded

    width, height = layout.width, layout.height
    cr.save()
    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    if composited:
        cr.translate(lp.MARGIN, lp.MARGIN)
        steps = 8  # the pill's shadow, on a rounded rectangle and never under it
        cr.save()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(-lp.MARGIN, -lp.MARGIN, width + 2 * lp.MARGIN, height + 2 * lp.MARGIN)
        _rounded(cr, 0, 0, width, height, RADIUS)
        cr.clip()
        for step in range(steps):
            grow = -6 + 16 * (step + 0.5) / steps
            cr.set_source_rgba(0, 0, 0, lp.SHADOW[3] * 0.11 * (1 - step / steps))
            _rounded(
                cr, -grow, 6 - grow, width + 2 * grow, height + 2 * grow, max(1, RADIUS + grow)
            )
            cr.fill()
        cr.restore()
        cr.set_source_rgba(*lp.FILL)
        _rounded(cr, 0, 0, width, height, RADIUS)
    else:
        cr.set_source_rgba(*lp.FILL_OPAQUE)
        cr.rectangle(0, 0, width, height)
    cr.fill()
    cr.set_source_rgba(*lp.RIM)
    cr.set_line_width(1)
    if composited:
        _rounded(cr, 0.5, 0.5, width - 1, height - 1, RADIUS - 0.5)
    else:
        cr.rectangle(0.5, 0.5, width - 1, height - 1)
    cr.stroke()

    type_.draw(cr, layout.title, "quiet", layout.x, layout.title_y, lp.QUIET)
    for number, line in enumerate(layout.lines):
        y = layout.question_y + number * type_.sizes.question_line
        type_.draw(cr, line, "question", layout.x, y, lp.INK)
    sizes = type_.sizes
    for row in layout.options:
        cr.new_path()
        if row.number == over:
            cr.set_source_rgba(*lp.CONTROL)
            left, reach = layout.x - OPTION_REACH, 2 * OPTION_REACH
            _rounded(cr, left, row.y, width - 2 * layout.x + reach, sizes.option_height, 8)
            cr.fill()
        key, middle = sizes.key_size, row.y + sizes.option_height / 2
        cr.set_source_rgba(*lp.CONTROL)
        _rounded(cr, layout.x, middle - key / 2, key, key, KEY_RADIUS)
        cr.fill()
        number = str(row.number)
        number_x = layout.x + (key - type_.measure(number, "quiet")) / 2
        type_.draw(cr, number, "quiet", number_x, middle - sizes.quiet_line / 2, lp.INK)
        words_x, words_y = layout.x + key + KEY_GAP, middle - sizes.question_line / 2
        type_.draw(cr, row.text, "option", words_x, words_y, lp.INK)
    type_.draw(cr, layout.hint, "quiet", layout.x, layout.hint_y, lp.QUIET)
    x, y, button_width, button_height = layout.button
    cr.new_path()  # text leaves a current point that an arc would draw a line from
    cr.set_source_rgba(*(lp.CONTROL_HOVER if hover else lp.CONTROL))
    _rounded(cr, x, y, button_width, button_height, button_height / 2)
    cr.fill()
    label_x = x + type_.sizes.button_pad
    label_y = y + (button_height - type_.sizes.quiet_line) / 2
    type_.draw(cr, DECLINE, "quiet", label_x, label_y, lp.INK)
    cr.restore()


class QuestionCard:
    """The card's window. Like the pill's it never takes the focus, and only the card itself
    takes the pointer, not its shadow."""

    def __init__(
        self,
        gi: dict[str, Any],
        type_: Any,
        place: Place,
        send: Callable[[str], None],
        *,
        make_window: Callable[[], Any],
        composited: bool,
    ) -> None:
        self.Gdk, self.cairo = gi["Gdk"], gi["cairo"]
        self.type = CardType(type_)
        self.place, self.send = place, send
        self.composited = composited
        self.layout: CardLayout | None = None
        self.action = ""
        self.hover = False
        self.option = 0  # the one under the pointer
        window = make_window()
        window.connect("draw", self._draw)
        window.connect("button-release-event", self._release)
        window.connect("motion-notify-event", self._motion)
        window.connect("leave-notify-event", self._motion)
        self.window = window

    @property
    def margin(self) -> int:
        return lp.MARGIN if self.composited else 0

    def show(self, content: CardContent) -> None:
        layout = self.type.lay_out(content)
        self.layout, self.action, self.hover = layout, content.action, False
        self.option = 0
        margin, window = self.margin, self.window
        size = (layout.width + 2 * margin, layout.height + 2 * margin)
        window.set_size_request(*size)
        window.resize(*size)
        if self.composited:
            card = self.cairo.RectangleInt(margin, margin, layout.width, layout.height)
            window.input_shape_combine_region(self.cairo.Region([card]))
        x, y = self.place(layout.width, layout.height)
        window.move(x - margin, y - margin)
        with suppress(Exception):  # what Orca reads for the card
            window.get_accessible().set_name(content.spoken)
        window.show()
        window.queue_draw()

    def hide(self) -> None:
        self.layout = None
        self.window.hide()

    def _draw(self, _widget: Any, cr: Any) -> bool:
        if self.layout is not None:
            looks = {"composited": self.composited, "hover": self.hover, "over": self.option}
            paint_card(cr, self.layout, self.type, **looks)
        return True

    def _over(self, event: Any) -> bool:
        layout, margin = self.layout, self.margin
        return layout is not None and on_button(layout, event.x - margin, event.y - margin)

    def _option(self, event: Any) -> Any:
        layout, margin = self.layout, self.margin
        if layout is None:
            return None
        return on_option(layout, self.type.sizes, event.x - margin, event.y - margin)

    def _motion(self, _widget: Any, event: Any) -> bool:
        over, row = self._over(event), self._option(event)
        option = row.number if row is not None else 0
        if (over, option) != (self.hover, self.option):
            self.hover, self.option = over, option
            self.window.queue_draw()
        return False

    def _release(self, _widget: Any, event: Any) -> bool:
        if event.button == 1 and self._over(event):
            self.send(self.action)
        elif event.button == 1 and (row := self._option(event)) is not None:
            self.send(row.action)
        return True


def render_card_png(path: str, content: CardContent, type_: Any) -> CardLayout:
    """Draw a card to a PNG, offscreen: no display needed."""

    import cairo

    card_type = CardType(type_)
    layout = card_type.lay_out(content)
    size = (layout.width + 2 * lp.MARGIN, layout.height + 2 * lp.MARGIN)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
    paint_card(cairo.Context(surface), layout, card_type)
    surface.write_to_png(path)
    return layout
