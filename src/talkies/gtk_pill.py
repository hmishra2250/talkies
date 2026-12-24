"""The Linux pill, drawn with GTK 3, Cairo and Pango: anti-aliased, with real transparency.

Talkies' own Python has no PyGObject, so the daemon runs this file under the system Python
(python3-gi, with pycairo), as it does the window and the top-bar icon, and talks to it over its
standard input and output: one JSON object a line in (the overlay states, levels, words so far
and resets that overlay.publish sends), one action a line out ("stop", "undo_paste", ...). The
first line out is "ready", or "unavailable" when GTK 3, Pango or pycairo can't be loaded; the
daemon then uses the Tk pill (overlay._run_overlay) instead.

The window is a GTK popup (override-redirect: it never takes focus), above other windows, with
an RGBA visual where there is a compositor (GNOME always has one): its capsule is the design's
94 % #1C2729 with anti-aliased ends and a soft shadow, and only the capsule takes the pointer.
Without a compositor it is opaque and cut to a capsule with a shape mask. It runs on X11, and on
GNOME's Wayland session through Xwayland (GDK_BACKEND=x11), which lets it place itself and stay
on top. Geometry and words are linux_pill.py's and overlay.pill_content's, shared and tested.

    python3 -I gtk_pill.py
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__" and not __package__:
    # As linux_tray.py: this folder holds Talkies' own platform.py and others, which must not
    # shadow the standard library, and Talkies' site-packages is built for another Python.
    import importlib.util

    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]
    _spec = importlib.util.spec_from_file_location(
        "talkies", os.path.join(_here, "__init__.py"), submodule_search_locations=[_here]
    )
    assert _spec and _spec.loader
    _package = importlib.util.module_from_spec(_spec)
    sys.modules["talkies"] = _package
    _spec.loader.exec_module(_package)
    from talkies.gtk_pill import main as _main

    sys.exit(_main(sys.argv[1:]))

import json
import logging
import math
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import Any

from . import linux_pill as lp
from .gtk_question import QuestionCard
from .overlay import (
    _PILL_FACES,
    LIVE_KINDS,
    PillContent,
    Ring,
    _capsule_rects,
    _pill_font_path,
    _register_bundled_fonts,
    clamp_origin,
    is_drag,
    level_update,
    load_pill_spots,
    pill_content,
    pill_reset_update,
    pill_spot,
    reset_pill_spots,
    ring_update,
    save_pill_spot,
    spot_origin,
    take_pill_updates,
)
from .question_card import card_content

LOG = logging.getLogger("talkies.gtk_pill")
FAMILIES = "Atkinson Hyperlegible Next,Cantarell,Sans"


# ---- type ----------------------------------------------------------------------------------------


class Type:
    """The pill's two faces with Pango: the label at 600, the quiet words at 500, 14 px. The
    bundled static cuts are added to fontconfig first (overlay._register_bundled_fonts), so
    "Atkinson Hyperlegible Next" at those weights is them; Cantarell otherwise."""

    def __init__(self, pango: Any, pangocairo: Any, cairo: Any, registered: set[str]) -> None:
        self.Pango, self.PangoCairo = pango, pangocairo
        self.options = cairo.FontOptions()
        self.options.set_antialias(cairo.ANTIALIAS_GRAY)
        self.options.set_hint_style(cairo.HINT_STYLE_SLIGHT)
        # Unhinted advances: text measured offscreen is as wide as text drawn on screen.
        self.options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        self.scratch = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        self.fonts = {
            "label": self._face(pango.Weight.SEMIBOLD),
            "quiet": self._face(pango.Weight.MEDIUM),
        }
        bundled = "label" in registered
        self.cap = lp.cap_height_fraction(_pill_font_path("label")) if bundled else 0.7

    def _face(self, weight: Any) -> Any:
        face = self.Pango.FontDescription.from_string(FAMILIES)
        face.set_weight(weight)
        face.set_absolute_size(lp.TEXT_PX * self.Pango.SCALE)
        return face

    def layout(self, cr: Any, text: str, role: str, tabular: bool = False) -> Any:
        layout = self.PangoCairo.create_layout(cr)
        self.PangoCairo.context_set_font_options(layout.get_context(), self.options)
        layout.context_changed()
        layout.set_font_description(self.fonts[role])
        layout.set_text(text, -1)
        if tabular:  # the clock's digits all one width: it never nudges the pill
            try:
                attributes = self.Pango.AttrList()
                attributes.insert(self.Pango.attr_font_features_new("tnum"))
                layout.set_attributes(attributes)
            except Exception:
                pass
        return layout

    def measure(self, text: str, role: str, tabular: bool = False) -> float:
        _ink, logical = self.layout(self.scratch, text, role, tabular).get_extents()
        return logical.width / self.Pango.SCALE

    def family(self, role: str) -> str:
        """The face Pango picked, for the preview and the log."""

        fontmap = self.PangoCairo.FontMap.get_default()
        font = fontmap.load_font(fontmap.create_context(), self.fonts[role])
        return str(font.describe().to_string()) if font is not None else "?"

    def draw(
        self, cr: Any, text: str, role: str, x: float, colour: lp.Rgba, tabular: bool = False
    ) -> None:
        layout = self.layout(cr, text, role, tabular)
        baseline = layout.get_baseline() / self.Pango.SCALE
        cr.move_to(x, lp.text_baseline(self.cap * lp.TEXT_PX) - baseline)
        cr.set_source_rgba(*colour)
        self.PangoCairo.show_layout(cr, layout)


# ---- drawing -------------------------------------------------------------------------------------


@dataclass
class View:
    """What to draw: a state's content, laid out, and how it is right now."""

    content: PillContent
    layout: lp.Layout
    bars: list[int] = field(default_factory=lambda: list(lp.BAR_STILL))
    hover: str = ""  # the action of the button under the pointer
    composited: bool = True
    ring: float = 1.0  # how much is left of the ring round the microphone
    icon: Any = None  # the target app's: paints itself at the origin, lp.TARGET square

    @property
    def margin(self) -> int:
        return lp.MARGIN if self.composited else 0


def lay_out(content: PillContent, type_: Type, elapsed: float, floor: int = 0) -> lp.Layout:
    return lp.pill_layout(
        content,
        measure_label=lambda text: type_.measure(text, "label"),
        measure_quiet=lambda text: type_.measure(text, "quiet", tabular=content.clock),
        quiet=lp.quiet_text(content, elapsed),
        floor=floor,
    )


def _capsule(cr: Any, x: float, y: float, width: float, height: float) -> None:
    radius = height / 2
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, math.pi / 2)
    cr.arc(x + radius, y + radius, radius, math.pi / 2, 3 * math.pi / 2)
    cr.close_path()


def _rounded(cr: Any, x: float, y: float, width: float, height: float, radius: float) -> None:
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    cr.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    cr.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _glyph(cr: Any, name: str, x: float) -> None:
    """The design system's 24-unit symbols (docs/design-system/v2, P.mic, P.check, P.clip),
    stroked at 1.5 px in a 16 px box on the middle line."""

    import cairo

    scale = lp.GLYPH / 24
    cr.save()
    cr.new_path()
    cr.translate(x, (lp.HEIGHT - lp.GLYPH) / 2)
    cr.scale(scale, scale)
    cr.set_line_width(lp.STROKE / scale)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if name == "mic":
        cr.set_source_rgba(*lp.MIC)
        _rounded(cr, 9, 3, 6, 11, 3)
        cr.stroke()
        cr.arc_negative(12, 11, 6.5, math.pi, 0)  # the cradle, under the capsule
        cr.stroke()
        cr.move_to(12, 17.5)
        cr.line_to(12, 21)
        cr.stroke()
    elif name == "check":
        cr.set_source_rgba(*lp.OK)
        cr.move_to(5, 12.5)
        cr.line_to(9.5, 17)
        cr.line_to(19, 7)
        cr.stroke()
    elif name == "clipboard":
        cr.set_source_rgba(*lp.INK)
        _rounded(cr, 6, 5, 12, 16, 2)
        cr.stroke()
        cr.move_to(9, 5)
        cr.line_to(9, 4)
        cr.line_to(15, 4)
        cr.line_to(15, 5)
        cr.stroke()
    cr.restore()


def paint(cr: Any, view: View, type_: Type) -> None:
    """Draw the pill into ``cr``, whose origin is the window's (the capsule is ``margin`` in)."""

    import cairo

    layout, content = view.layout, view.content
    width, height, mid = layout.width, lp.HEIGHT, lp.HEIGHT / 2
    cr.save()
    cr.set_operator(cairo.OPERATOR_CLEAR)  # a transparent window, or the shape's background
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.translate(view.margin, view.margin)
    if view.composited:
        # 0 6px 16px -6px: the capsule inset by 6, 6 down, blurred; never under the capsule.
        cr.save()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(-view.margin, -view.margin, width + 2 * view.margin, height + 2 * view.margin)
        _capsule(cr, 0, 0, width, height)
        cr.clip()
        steps = 8
        for step in range(steps):
            grow = -6 + 16 * (step + 0.5) / steps
            cr.set_source_rgba(0, 0, 0, lp.SHADOW[3] * 0.11 * (1 - step / steps))
            _capsule(cr, -grow, 6 - grow, width + 2 * grow, height + 2 * grow)
            cr.fill()
        cr.restore()
        # The outer edge, so a light page behind still shows where the capsule ends.
        cr.set_source_rgba(*lp.EDGE)
        cr.set_line_width(1)
        _capsule(cr, -0.5, -0.5, width + 1, height + 1)
        cr.stroke()
        cr.set_source_rgba(*lp.FILL)
    else:
        cr.set_source_rgba(*lp.FILL_OPAQUE)
    _capsule(cr, 0, 0, width, height)
    cr.fill()
    # The top highlight (inset 0 1px 0) and the rim (inset 0 0 0 .5px).
    cr.save()
    _capsule(cr, 0, 0, width, height)
    cr.clip()
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    _capsule(cr, 0, 0, width, height)
    _capsule(cr, 0, 1, width, height)
    cr.set_source_rgba(*lp.HIGHLIGHT)
    cr.fill()
    cr.restore()
    cr.set_source_rgba(*lp.RIM)
    cr.set_line_width(1)
    _capsule(cr, 0.5, 0.5, width - 1, height - 1)
    cr.stroke()

    glyph = {"pasted": "check", "check": "check", "copied": "clipboard"}.get(content.shape)

    def face(action: str) -> lp.Rgba:
        return lp.CONTROL_HOVER if view.hover == action else lp.CONTROL

    for part in layout.parts:
        cr.new_path()  # text leaves a current point that an arc would draw a line from
        if part.name == "mic":
            _glyph(cr, "mic", part.x)
        elif part.name == "ring":
            middle, radius = part.x + lp.STOP / 2, (lp.STOP - lp.RING_W) / 2
            top = -math.pi / 2
            cr.set_line_width(lp.RING_W)
            cr.set_source_rgba(*lp.RING_TRACK)
            cr.arc(middle, mid, radius, 0, 2 * math.pi)
            cr.stroke()
            if view.ring > 0:  # it opens clockwise from the top
                cr.set_source_rgba(*lp.MIC)
                cr.arc_negative(middle, mid, radius, top, top - 2 * math.pi * view.ring)
                cr.stroke()
            cr.save()  # the microphone, a little smaller
            cr.translate(middle, mid)
            cr.scale(0.85, 0.85)
            cr.translate(-lp.GLYPH / 2, -mid)
            _glyph(cr, "mic", 0)
            cr.restore()
        elif part.name == "target" and view.icon is not None:
            cr.save()
            cr.translate(part.x, (height - lp.TARGET) / 2)
            view.icon(cr, lp.TARGET_FAINT if content.target_note else 1.0)
            cr.restore()
        elif part.name == "note":
            type_.draw(cr, content.target_note, "quiet", part.x, lp.QUIET)
        elif part.name == "bars":
            resting = content.shape == "resting"
            cr.set_source_rgba(*(lp.REST if resting else lp.BARS_COLOUR))
            for index, bar in enumerate(lp.BAR_FLAT if resting else view.bars):
                x = part.x + index * (lp.BAR_W + lp.BAR_GAP)
                _rounded(cr, x, mid - bar / 2, lp.BAR_W, bar, lp.BAR_W / 2)
                cr.fill()
        elif part.name == "dots":
            cr.set_source_rgba(*lp.DOTS_COLOUR)
            for index in range(3):
                cr.new_sub_path()
                cr.arc(part.x + lp.DOT / 2 + index * (lp.DOT + lp.DOT_GAP), mid, lp.DOT / 2, 0, 7)
                cr.fill()
        elif part.name == "glyph" and glyph:
            _glyph(cr, glyph, part.x)
        elif part.name == "error":
            cr.set_source_rgba(*lp.CORAL)
            cr.arc(part.x + lp.ERROR_DOT / 2, mid, lp.ERROR_DOT / 2, 0, 7)
            cr.fill()
        elif part.name == "label":
            type_.draw(cr, layout.label, "label", part.x, lp.INK)
        elif part.name == "quiet":
            hint = content.control == "hint" and view.hover == content.action
            colour = lp.INK if hint else lp.QUIET
            type_.draw(cr, layout.quiet, "quiet", part.x, colour, tabular=content.clock)
        elif part.name == "side":
            cr.set_source_rgba(*face(content.side))
            cr.arc(part.x + lp.STOP / 2, mid, lp.STOP / 2, 0, 7)
            cr.fill()
            cr.new_path()
            cr.set_source_rgba(*lp.INK)
            centre = part.x + lp.STOP / 2
            if content.side == "pause":
                bar, tall = lp.PAUSE_BAR
                for x in (centre - lp.PAUSE_BAR_GAP / 2 - bar, centre + lp.PAUSE_BAR_GAP / 2):
                    _rounded(cr, x, mid - tall / 2, bar, tall, 1)
            else:
                wide, tall = lp.PLAY
                left = centre - wide / 2 + 1  # a triangle looks centred a little to the right
                cr.move_to(left, mid - tall / 2)
                cr.line_to(left + wide, mid)
                cr.line_to(left, mid + tall / 2)
                cr.close_path()
            cr.fill()
        elif part.name == "stop":
            cr.set_source_rgba(*face("stop"))
            cr.arc(part.x + lp.STOP / 2, mid, lp.STOP / 2, 0, 7)
            cr.fill()
            cr.new_path()
            cr.set_source_rgba(*lp.INK)
            square = lp.STOP_SQUARE
            _rounded(cr, part.x + (lp.STOP - square) / 2, mid - square / 2, square, square, 2)
            cr.fill()
        elif part.name == "chip":
            cr.set_source_rgba(*face(content.action))
            _capsule(cr, part.x, (height - lp.CHIP_H) / 2, part.width, lp.CHIP_H)
            cr.fill()
            type_.draw(cr, content.control_text, "label", part.x + lp.CHIP_PAD, lp.INK)
        elif part.name == "second":
            hovered = view.hover == content.second
            cr.set_source_rgba(*(lp.CONTROL_HOVER if hovered else lp.CONTROL))
            _capsule(cr, part.x, (height - lp.CHIP_H) / 2, part.width, lp.CHIP_H)
            cr.fill()
            type_.draw(cr, content.second_text, "label", part.x + lp.CHIP_PAD, lp.INK)
    cr.restore()


def render_png(
    path: str,
    state: dict[str, Any],
    type_: Type,
    *,
    partial: str = "",
    elapsed: float = 0.0,
    bars: list[int] | None = None,
    hover: str = "",
    composited: bool = True,
    backdrop: lp.Rgba | None = None,
) -> lp.Layout:
    """Draw one state to a PNG, offscreen: no display needed. ``backdrop`` fills behind it."""

    import cairo

    content = pill_content(state, partial=partial)
    assert content is not None
    layout = lay_out(content, type_, elapsed)
    pointed = content.action if hover else ""
    view = View(content, layout, bars or list(lp.BAR_STILL), pointed, composited)
    size = (layout.width + 2 * view.margin, lp.HEIGHT + 2 * view.margin)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
    cr = cairo.Context(surface)
    paint(cr, view, type_)
    if backdrop is not None:
        cr.set_operator(cairo.OPERATOR_DEST_OVER)  # the backdrop under what was drawn
        cr.set_source_rgba(*backdrop)
        cr.paint()
    surface.write_to_png(path)
    return layout


# ---- the window ----------------------------------------------------------------------------------


class Pill:
    """The popup window and the overlay states, as the Tk pill handles them."""

    def __init__(self, gi: dict[str, Any], type_: Type, out: Any) -> None:
        self.Gtk, self.Gdk, self.GLib, self.cairo = gi["Gtk"], gi["Gdk"], gi["GLib"], gi["cairo"]
        Gtk = self.Gtk
        self.gi, self.type = gi, type_
        self.out = out
        self.card: QuestionCard | None = None  # made for the first question
        self.composited = False
        window = self._make_window()
        screen = window.get_screen()
        window.connect("draw", self._draw)
        window.connect("button-press-event", self._press)
        window.connect("button-release-event", self._release)
        window.connect("motion-notify-event", self._motion)
        window.connect("enter-notify-event", self._enter)
        window.connect("leave-notify-event", self._leave)
        self.window = window
        # A monitor plugged in or out: a pill that is up goes where it would now open.
        screen.connect("monitors-changed", lambda *_args: self.back_to_default())
        settings = Gtk.Settings.get_default()
        self.animated = bool(settings is None or settings.props.gtk_enable_animations)
        self.motion = lp.BarMotion()
        self.ring = Ring()
        self.icons: dict[str, Any] = {}  # by file, as View has them; None for one not readable
        self.view: View | None = None
        self.current: dict[str, Any] = {}
        self.clock_base = 0.0
        self.words: dict[str, Any] = {"text": "", "floor": 0}
        self.heard = {"level": 0.0, "at": 0.0}
        self.placed: dict[str, Any] = {}
        self.drag: dict[str, Any] = {"start": None, "origin": (0, 0), "moved": False}
        self.pressed_action = ""  # the action of the button that was pressed
        self.hovering = False
        self.hide_id = 0
        self.frame_id = 0
        self.size = (0, 0)
        self.clock = ""

    def _make_window(self) -> Any:
        """A popup of Talkies': above the others, never focused, see-through where it can be."""

        Gtk, Gdk = self.Gtk, self.Gdk
        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        screen = window.get_screen()
        visual = screen.get_rgba_visual()
        self.composited = bool(visual is not None and screen.is_composited())
        if self.composited:
            window.set_visual(visual)
        window.set_app_paintable(True)
        window.set_decorated(False)
        window.set_keep_above(True)
        window.set_accept_focus(False)
        window.set_focus_on_map(False)
        window.set_skip_taskbar_hint(True)
        window.set_skip_pager_hint(True)
        window.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        window.set_title("Talkies")
        window.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        return window

    # ---- states ----------------------------------------------------------------------------

    def receive(self, item: Any) -> bool:
        level = level_update(item)
        if level is not None:
            self.heard.update(level=level, at=time.time())
        elif (left := ring_update(item)) is not None:
            self.ring.take(left, time.monotonic())
        elif pill_reset_update(item):
            self.back_to_default()
        else:
            try:
                latest, changed = take_pill_updates(
                    [item], self.current, self.clock_base, self.words
                )
                if latest is not None:
                    self.show(latest)
                elif changed and self.current.get("kind") in LIVE_KINDS:
                    self.show(dict(self.current))
            except Exception:
                LOG.exception("Could not draw the pill")
        return False  # an idle callback: once

    def show(self, state: dict[str, Any]) -> None:
        question = card_content(state)
        if question is not None:
            self.hide()
            if self.card is None:
                self.card = QuestionCard(
                    self.gi,
                    self.type,
                    self.place_card,
                    self.send,
                    make_window=self._make_window,
                    composited=self.composited,
                )
            self.card.show(question)
            return
        if self.card is not None:
            self.card.hide()
        self._cancel_hide()
        self._stop_frames()
        content = pill_content(state, partial=self.words["text"])
        if content is None:
            self.hide()
            return
        icon = self._icon(content.target)
        if icon is None:
            content = replace(content, target="")
        if not content.live or state.get("started_at") != self.current.get("started_at"):
            self.ring.full()
        was_live = self.current.get("kind") in LIVE_KINDS
        if state["kind"] in LIVE_KINDS:
            if state["started_at"] > 0:
                self.clock_base = state["started_at"]
            elif not was_live:
                self.clock_base = time.time()
        self.current.clear()
        self.current.update(state)
        floor = self.words["floor"] if content.partial else 0
        layout = lay_out(content, self.type, time.time() - self.clock_base, floor)
        if content.partial:
            label = layout.part("label")
            self.words["floor"] = label.width if label else 0
        bars = self.motion.still() if content.live else list(lp.BAR_STILL)
        share = self.ring.share(time.monotonic())
        self.view = View(content, layout, bars, "", self.composited, share, icon)
        self.clock = layout.quiet if content.clock else ""
        x, y = self.place(layout.width)
        self._apply_geometry(layout.width, x, y)
        with suppress(Exception):  # what Orca reads for the pill
            self.window.get_accessible().set_name(content.spoken or "Talkies")
        if content.live:
            self.frame_id = self.GLib.timeout_add(lp.FRAME_MS, self._frame)
        if not self.hovering and content.auto_hide_ms > 0:
            self.hide_id = self.GLib.timeout_add(content.auto_hide_ms, self._hide_timer)

    def _icon(self, path: str) -> Any:
        """What paints the picture at ``path`` (a PNG or an SVG), or None."""

        if not path:
            return None
        if path not in self.icons:
            self.icons[path] = None
            with suppress(Exception):  # no loader for its kind, or no such file any more
                from gi.repository import GdkPixbuf

                size = 2 * lp.TARGET
                picture = GdkPixbuf.Pixbuf.new_from_file_at_size(path, size, size)

                def draw(cr: Any, alpha: float) -> None:
                    cr.scale(lp.TARGET / size, lp.TARGET / size)
                    self.Gdk.cairo_set_source_pixbuf(cr, picture, 0, 0)
                    cr.paint_with_alpha(alpha)

                self.icons[path] = draw
        return self.icons[path]

    def _apply_geometry(self, width: int, x: int, y: int) -> None:
        margin = lp.MARGIN if self.composited else 0
        size = (width + 2 * margin, lp.HEIGHT + 2 * margin)
        window = self.window
        if size != self.size:
            window.set_size_request(*size)
            window.resize(*size)
            self.size = size
            cairo = self.cairo
            rows = [
                cairo.RectangleInt(x + margin, y + margin, w, h)
                for x, y, w, h in _capsule_rects(width, lp.HEIGHT)
            ]
            if self.composited:
                # Only the capsule takes the pointer: its rounded ends' corners and the
                # shadow's margin click through to what is behind.
                window.input_shape_combine_region(cairo.Region(rows))
            else:
                window.shape_combine_region(cairo.Region(rows))
        window.move(x - margin, y - margin)
        if not window.get_visible():
            window.show()
        window.queue_draw()

    def hide(self) -> None:
        self._cancel_hide()
        self._stop_frames()
        self.current.clear()
        self.placed.clear()
        self.view = None
        self.words.update(text="", floor=0)
        self.window.hide()

    def _hide_timer(self) -> bool:
        self.hide_id = 0
        self.hide()
        return False

    def _cancel_hide(self) -> None:
        if self.hide_id:
            self.GLib.source_remove(self.hide_id)
            self.hide_id = 0

    def _stop_frames(self) -> None:
        if self.frame_id:
            self.GLib.source_remove(self.frame_id)
            self.frame_id = 0

    def _frame(self) -> bool:
        view = self.view
        if view is None or not view.content.live:
            self.frame_id = 0
            return False
        now = time.time()
        if self.animated:
            level = self.heard["level"] if now - self.heard["at"] < 0.5 else None
            view.bars = self.motion.tick(level, time.monotonic())
        view.ring = self.ring.share(time.monotonic())
        if view.content.clock:
            text = lp.clock_text(now - self.clock_base)
            if len(text) != len(self.clock):  # 9:59 to 10:00 widens the pill
                self.frame_id = 0
                self.show(dict(self.current))
                return False
            if text != self.clock:
                self.clock = text
                floor = self.words["floor"] if view.content.partial else 0
                laid = lay_out(view.content, self.type, now - self.clock_base, floor)
                if laid.width != view.layout.width:
                    self.frame_id = 0
                    self.show(dict(self.current))
                    return False
                view.layout = laid
        self.window.queue_draw()
        return True

    def _draw(self, _widget: Any, cr: Any) -> bool:
        if self.view is not None:
            paint(cr, self.view, self.type)
        return True

    # ---- place -------------------------------------------------------------------------------

    def _monitor_at(self, x: float, y: float) -> tuple[str, lp.Rect, lp.Rect]:
        display = self.Gdk.Display.get_default()
        monitor = display.get_monitor_at_point(int(x), int(y))
        geometry, work = monitor.get_geometry(), monitor.get_workarea()
        rect = (geometry.x, geometry.y, geometry.width, geometry.height)
        area = lp.usable_area(rect, (work.x, work.y, work.width, work.height), monitor.is_primary())
        name = monitor.get_model() or ""
        if not name:
            count = display.get_n_monitors()
            index = next((i for i in range(count) if display.get_monitor(i) == monitor), 0)
            name = f"monitor-{index}"
        return name, rect, area

    def _pointer(self) -> tuple[int, int]:
        seat = self.Gdk.Display.get_default().get_default_seat()
        _screen, x, y = seat.get_pointer().get_position()
        return x, y

    def place(self, width: int) -> tuple[int, int]:
        """Where a capsule this wide goes: where it is if it is up, else where it was last put
        on the monitor with the pointer, else that monitor's default place."""

        size = (width, lp.HEIGHT)
        if self.placed:
            origin = (self.placed["cx"] - width / 2, self.placed["y"])
            return clamp_origin(self.placed["area"], origin, size)
        name, monitor, area = self._monitor_at(*self._pointer())
        spot = load_pill_spots().get(name) if name else None
        x, y = spot_origin(area, spot, size) if spot else lp.default_origin(width, monitor, area)
        self.placed.update(name=name, area=area, cx=x + width / 2, y=y)
        return x, y

    def place_card(self, width: int, height: int) -> tuple[int, int]:
        """A question's card opens where the pill would, on the monitor with the pointer."""

        name, monitor, area = self._monitor_at(*self._pointer())
        spot = load_pill_spots().get(name) if name else None
        if spot:
            return spot_origin(area, spot, (width, height))
        return clamp_origin(area, lp.default_origin(width, monitor, area), (width, height))

    def back_to_default(self) -> None:
        self.placed.clear()
        if self.current:
            self.show(dict(self.current))

    # ---- the pointer ---------------------------------------------------------------------------

    def _action_at(self, event: Any) -> str:
        """What the button under the pointer sends, or "" (none is there)."""

        view = self.view
        if view is None:
            return ""
        x, y = event.x - view.margin, event.y - view.margin
        layout, content = view.layout, view.content
        for part, action in (
            (layout.side, content.side),
            (layout.control, content.action),
            (layout.second, content.second),
        ):
            hit = layout.hit(part) if part is not None else None
            if hit and hit[0] <= x < hit[0] + hit[2] and hit[1] <= y < hit[1] + hit[3]:
                return action
        return ""

    def _press(self, _widget: Any, event: Any) -> bool:
        if event.button != 1:
            return False
        if event.type == self.Gdk.EventType._2BUTTON_PRESS:
            # GDK sent the second press first: that gesture is this double-click, not a drag.
            self.drag.update(start=None, moved=False)
            self.pressed_action = ""
            if not self._action_at(event):
                reset_pill_spots()  # double-click: back to its own place
                self.back_to_default()
            return True
        if event.type != self.Gdk.EventType.BUTTON_PRESS:
            return True
        x, y = self.window.get_position()
        self.drag.update(start=(event.x_root, event.y_root), origin=(x, y), moved=False)
        self.pressed_action = self._action_at(event)
        return True

    def _motion(self, _widget: Any, event: Any) -> bool:
        start = self.drag["start"]
        if start is not None and self.view is not None:
            point = (event.x_root, event.y_root)
            if self.drag["moved"] or is_drag(start, point):
                self.drag["moved"] = True
                margin = self.view.margin
                width = self.view.layout.width
                name, _monitor, area = self._monitor_at(*point)
                wanted = (
                    self.drag["origin"][0] + margin + point[0] - start[0],
                    self.drag["origin"][1] + margin + point[1] - start[1],
                )
                x, y = clamp_origin(area, wanted, (width, lp.HEIGHT))
                self.placed.update(name=name, area=area, cx=x + width / 2, y=y)
                self.window.move(x - margin, y - margin)
                return True
        hover = self._action_at(event)
        if self.view is not None and hover != self.view.hover:
            self.view.hover = hover
            gdk_window = self.window.get_window()
            if gdk_window is not None:
                cursor = None
                if hover:
                    cursor = self.Gdk.Cursor.new_from_name(gdk_window.get_display(), "pointer")
                gdk_window.set_cursor(cursor)
            self.window.queue_draw()
        return True

    def _release(self, _widget: Any, event: Any) -> bool:
        if event.button != 1:
            return False
        start, moved = self.drag["start"], self.drag["moved"]
        self.drag.update(start=None, moved=False)
        pressed, self.pressed_action = self.pressed_action, ""
        if start is None or self.view is None:
            return True
        if moved:
            if self.placed.get("name"):
                width = self.view.layout.width
                origin = (self.placed["cx"] - width / 2, self.placed["y"])
                spot = pill_spot(self.placed["area"], origin, (width, lp.HEIGHT))
                save_pill_spot(self.placed["name"], spot)
            return True
        # Only the button that was pressed, and only if it is still the one shown there.
        if pressed and pressed == self._action_at(event):
            self.send(pressed)
        return True

    def _enter(self, _widget: Any, _event: Any) -> bool:
        self.hovering = True
        self._cancel_hide()  # hold a finished state while the pointer is on it: Undo stays
        return False

    def _leave(self, _widget: Any, _event: Any) -> bool:
        self.hovering = False
        view = self.view
        if view is not None:
            if view.hover:
                view.hover = ""
                self.window.queue_draw()
            if view.content.auto_hide_ms > 0:
                self._cancel_hide()
                # A held dictation still waits for an answer; a result has been seen.
                wait = view.content.auto_hide_ms if view.content.shape == "held" else 1000
                self.hide_id = self.GLib.timeout_add(wait, self._hide_timer)
        return False

    def send(self, action: str) -> None:
        try:
            self.out.write(action + "\n")
            self.out.flush()
        except (OSError, ValueError):
            pass


# ---- the process ---------------------------------------------------------------------------------


def load_gi() -> dict[str, Any] | None:
    """GTK 3, Gdk, GLib, Pango, PangoCairo and pycairo; None when any is missing."""

    try:
        import gi

        for name, version in (
            ("Gtk", "3.0"),
            ("Gdk", "3.0"),
            ("Pango", "1.0"),
            ("PangoCairo", "1.0"),
        ):
            gi.require_version(name, version)
        import cairo
        from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

        # python3-gi-cairo: without it pycairo imports but no Cairo context reaches a draw
        # handler, and the pill would say "ready" and never draw.
        gi.require_foreign("cairo")
    except (ImportError, ValueError) as exc:
        LOG.info("The GTK pill is unavailable: %s", exc)
        return None
    return {
        "Gtk": Gtk,
        "Gdk": Gdk,
        "GLib": GLib,
        "Pango": Pango,
        "PangoCairo": PangoCairo,
        "cairo": cairo,
    }


def _read_input(pill: Pill, glib: Any, gtk: Any) -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        glib.idle_add(pill.receive, item)
    glib.idle_add(gtk.main_quit)  # the daemon closed the pipe, or went


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    out = sys.stdout
    registered = _register_bundled_fonts()  # before Pango makes its font map
    gi = load_gi()
    if gi is None or not gi["Gtk"].init_check(sys.argv[:1])[0]:
        out.write("unavailable\n")
        out.flush()
        return 0
    type_ = Type(gi["Pango"], gi["PangoCairo"], gi["cairo"], registered)
    pill = Pill(gi, type_, out)
    LOG.info(
        "GTK pill: %s, %s; %s",
        type_.family("label"),
        type_.family("quiet"),
        "composited" if pill.composited else "opaque, shaped",
    )
    if len(registered) < len(_PILL_FACES):
        LOG.info("The pill's own fonts are missing: using the system's")
    out.write("ready\n")
    out.flush()
    threading.Thread(target=_read_input, args=(pill, gi["GLib"], gi["Gtk"]), daemon=True).start()
    gi["Gtk"].main()
    return 0
