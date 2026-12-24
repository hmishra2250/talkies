"""The Mac's card for a coding agent's question: a window of the pill's process
(macos_overlay.py), in the pill's glass, colours and type. Its layout is question_card.py's."""

from __future__ import annotations

from typing import Any

import objc
import Quartz
from AppKit import (
    NSAppearance,
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSBackingStoreBuffered,
    NSColor,
    NSMakeRect,
    NSPanel,
    NSStatusWindowLevel,
    NSTrackingActiveAlways,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)

from . import macos_fonts
from . import macos_overlay as pill
from .overlay import load_pill_spots, pill_origin, spot_origin
from .question_card import (
    DECLINE,
    DECLINE_NAME,
    KEY_GAP,
    KEY_RADIUS,
    OPTION_REACH,
    CardContent,
    CardLayout,
    OptionRow,
    Sizes,
    lay_out,
)

RADIUS = 14.0
QUESTION_PT = 13.0
QUIET_PT = 11.5
OVER_ALPHA = 0.14  # an option's line under the pointer


class _CardView(NSView):
    """The card's content, laid out from the top; redrawn in the right colours when the system
    changes between light and dark."""

    card = None

    def isFlipped(self):  # noqa: N802
        return True

    def viewDidChangeEffectiveAppearance(self):  # noqa: N802
        if self.card is not None:
            self.card.restyle()


class _OptionButton(pill._ActionButton):
    """The whole line of an option. The line is tinted under the pointer."""

    line = None

    def updateTrackingAreas(self):  # noqa: N802
        objc.super(_OptionButton, self).updateTrackingAreas()
        for area in list(self.trackingAreas()):
            self.removeTrackingArea_(area)
        options = NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect
        area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), options, self, None
        )
        self.addTrackingArea_(area)

    def mouseEntered_(self, _event):  # noqa: N802
        self._tint(True)

    def mouseExited_(self, _event):  # noqa: N802
        self._tint(False)

    @objc.python_method
    def _tint(self, over: bool) -> None:
        if self.line is not None:
            fill = pill._cg((pill.CONTROL_FILL[0], OVER_ALPHA)) if over else None
            self.line.layer().setBackgroundColor_(fill)


class _Option:
    """One option's views: its line, its number in a key's cap, its words, and the button over
    them all. Made once for each number, and shown for the questions that have as many."""

    def __init__(self, card: QuestionCard, number: int) -> None:
        rect = NSMakeRect(0, 0, 10, 10)
        self.line = pill._layer_view(rect)
        self.line.layer().setCornerRadius_(7)
        self.key = pill._layer_view(rect)
        self.key.layer().setCornerRadius_(KEY_RADIUS)
        self.number = pill._label(card.quiet_font)
        self.number.setStringValue_(str(number))
        self.words = pill._label(card.option_font)
        self.target = pill._ActionTarget.alloc().initWithQueue_(card.action_queue)
        self.button = _OptionButton.alloc().initWithFrame_(rect)
        self.button.setBordered_(False)
        self.button.setTitle_("")
        self.button.setTransparent_(True)
        self.button.setTarget_(self.target)
        self.button.setAction_("act:")
        self.button.line = self.line
        self.views = (self.line, self.key, self.number, self.words, self.button)
        for view in self.views:
            card.root.addSubview_(view)

    def put(self, row: OptionRow | None, laid: CardLayout, sizes: Sizes, number: float) -> None:
        """``row``: None for a question with fewer. ``number``: how wide its digit is."""

        for view in self.views:
            view.setHidden_(row is None)
        self.target.pending = row.action if row is not None else ""
        self.line.layer().setBackgroundColor_(None)
        if row is None:
            return
        key, inset, middle = sizes.key_size, pill.TEXT_INSET, row.y + sizes.option_height / 2
        whole = NSMakeRect(
            *(laid.x - OPTION_REACH, row.y),
            *(laid.width - 2 * laid.x + 2 * OPTION_REACH, sizes.option_height),
        )
        self.line.setFrame_(whole)
        self.button.setFrame_(whole)
        self.key.setFrame_(NSMakeRect(laid.x, middle - key / 2, key, key))
        self.number.setFrame_(
            NSMakeRect(
                *(laid.x + (key - number) / 2 - inset, middle - sizes.quiet_line / 2),
                *(number + 2 * inset, sizes.quiet_line),
            )
        )
        words_x = laid.x + key + KEY_GAP
        self.words.setFrame_(
            NSMakeRect(
                *(words_x - inset, middle - sizes.question_line / 2),
                *(laid.width - laid.x - words_x + 2 * inset, sizes.question_line),
            )
        )
        self.words.setStringValue_(row.text)
        self.button.setAccessibilityLabel_(f"{row.number}, {row.text}")


class QuestionCard:
    """Shows one question. Like the pill it never takes the keyboard from the app in front."""

    def __init__(
        self,
        action_queue: Any,
        *,
        appearance: str | None = None,
        reduce_transparency: bool | None = None,
        increase_contrast: bool | None = None,
    ) -> None:
        macos_fonts.register_fonts()
        self.forced_appearance = appearance
        self.forced_transparency = reduce_transparency
        self.forced_contrast = increase_contrast
        self.visible = False
        self.layout: CardLayout | None = None

        rect = NSMakeRect(0, 0, 320, 120)
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setMovableByWindowBackground_(True)  # out of the way of what it covers
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        panel.setTitle_("Talkies")
        if appearance is not None:
            name = NSAppearanceNameDarkAqua if appearance == "dark" else NSAppearanceNameAqua
            panel.setAppearance_(NSAppearance.appearanceNamed_(name))
        self.panel = panel

        root = _CardView.alloc().initWithFrame_(rect)
        root.setWantsLayer_(True)
        panel.setContentView_(root)
        self.root = root

        glass = NSVisualEffectView.alloc().initWithFrame_(rect)
        glass.setMaterial_(6)  # NSVisualEffectMaterialPopover, as the pill's
        glass.setBlendingMode_(0)  # behind window
        glass.setState_(1)  # always active, though the panel is never key
        glass.setWantsLayer_(True)
        glass.layer().setCornerRadius_(RADIUS)
        glass.layer().setMasksToBounds_(True)
        self.glass = glass
        body = pill._layer_view(rect)
        body.layer().setCornerRadius_(RADIUS)
        body.layer().setBorderWidth_(0.5)
        self.body = body

        self.question_font = macos_fonts.ui_font(QUESTION_PT, pill.TEXT_WEIGHT)
        self.quiet_font = macos_fonts.ui_font(QUIET_PT, pill.QUIET_WEIGHT)
        self.option_font = macos_fonts.ui_font(QUESTION_PT, pill.QUIET_WEIGHT)
        self.title = pill._label(self.quiet_font)
        self.hint = pill._label(self.quiet_font)
        self.lines: list[Any] = []  # one label a line: the layout has already wrapped them
        self.chip = pill._layer_view(rect)
        self.chip_label = pill._label(self.quiet_font)
        self.chip_label.setStringValue_(DECLINE)
        self.chip.addSubview_(self.chip_label)
        self._question_ruler = pill._label(self.question_font)
        self._quiet_ruler = pill._label(self.quiet_font)

        self.action_queue = action_queue
        self.options: list[_Option] = []  # made for the first question that offers some
        self.target = pill._ActionTarget.alloc().initWithQueue_(action_queue)
        button = pill._ActionButton.alloc().initWithFrame_(rect)
        button.setBordered_(False)
        button.setTitle_("")
        button.setTransparent_(True)
        button.setTarget_(self.target)
        button.setAction_("act:")
        button.setToolTip_(DECLINE_NAME)
        button.setAccessibilityLabel_(DECLINE_NAME)
        self.button = button
        for view in (glass, body, self.title, self.hint, self.chip, button):
            root.addSubview_(view)
        self.sizes = Sizes(
            max_width=340,
            min_width=250,
            pad_x=14,
            pad_y=12,
            gap=10,
            quiet_line=self._height(self._quiet_ruler),
            question_line=self._height(self._question_ruler) + 1,
            button_height=22,
            button_pad=10,
        )
        root.card = self
        self.restyle()

    @staticmethod
    def _height(ruler: Any) -> float:
        ruler.setStringValue_("Ag")
        return float(ruler.fittingSize().height)

    @staticmethod
    def _width(ruler: Any, text: str) -> float:
        ruler.setStringValue_(text)
        return pill._text_width(ruler)

    def _is_dark(self) -> bool:
        if self.forced_appearance is not None:
            return self.forced_appearance == "dark"
        best = self.root.effectiveAppearance().bestMatchFromAppearancesWithNames_(
            [NSAppearanceNameAqua, NSAppearanceNameDarkAqua]
        )
        return best == NSAppearanceNameDarkAqua

    def restyle(self) -> None:
        """Light or dark, glass or opaque, as the pill (OverlayController.restyle)."""

        flag, forced = pill._workspace_flag, self.forced_contrast
        contrast = flag("accessibilityDisplayShouldIncreaseContrast") if forced is None else forced
        forced = self.forced_transparency
        reduce = flag("accessibilityDisplayShouldReduceTransparency") if forced is None else forced
        tokens = pill.PALETTE["dark" if self._is_dark() else "light"]
        opaque = reduce or contrast
        self.glass.setHidden_(opaque)
        pill._no_actions()
        layer = self.body.layer()
        layer.setBackgroundColor_(pill._cg(tokens["opaque"] if opaque else tokens["fill_top"]))
        layer.setBorderColor_(pill._cg(tokens["edge_contrast"] if contrast else tokens["rim"]))
        for fill in (self.chip, *(option.key for option in self.options)):
            fill.layer().setBackgroundColor_(pill._cg(pill.CONTROL_FILL))
        Quartz.CATransaction.commit()
        ink = pill._colour(tokens["ink"])
        quiet = pill._colour(tokens["ink"], pill.QUIET_ALPHA)
        for label in (*self.lines, self.chip_label):
            label.setTextColor_(ink)
        for option in self.options:
            option.number.setTextColor_(ink)
            option.words.setTextColor_(ink)
        for label in (self.title, self.hint):
            label.setTextColor_(quiet)

    def render(self, content: CardContent) -> CardLayout:
        """Apply a question to the views, without showing the window."""

        laid = lay_out(
            content,
            self.sizes,
            measure_question=lambda text: self._width(self._question_ruler, text),
            measure_quiet=lambda text: self._width(self._quiet_ruler, text),
        )
        self.layout = laid
        whole = NSMakeRect(0, 0, laid.width, laid.height)
        self.root.setFrameSize_((laid.width, laid.height))
        self.glass.setFrame_(whole)
        self.body.setFrame_(whole)
        for line in self.lines:
            line.removeFromSuperview()
        self.lines = []
        quiet, question = self.sizes.quiet_line, self.sizes.question_line
        self._put(self.title, laid.title, laid.title_y, quiet, laid)
        self._put(self.hint, laid.hint, laid.hint_y, quiet, laid)
        for number, text in enumerate(laid.lines):
            line = pill._label(self.question_font)
            self.root.addSubview_(line)
            self.lines.append(line)
            self._put(line, text, laid.question_y + number * question, question, laid)
        while len(self.options) < len(laid.options):
            self.options.append(_Option(self, len(self.options) + 1))
        for index, option in enumerate(self.options):
            row = laid.options[index] if index < len(laid.options) else None
            option.put(row, laid, self.sizes, self._width(self._quiet_ruler, str(index + 1)))
        x, y, width, height = laid.button
        self.chip.setFrame_(NSMakeRect(x, y, width, height))
        self.chip.layer().setCornerRadius_(height / 2)
        self.chip_label.setFrame_(
            NSMakeRect(
                self.sizes.button_pad - pill.TEXT_INSET,
                (height - quiet) / 2,
                width - 2 * self.sizes.button_pad + 2 * pill.TEXT_INSET,
                quiet,
            )
        )
        hit = max(pill.HIT, height)
        self.button.setFrame_(NSMakeRect(x - 4, y + height / 2 - hit / 2, width + 8, hit))
        self.target.pending = content.action
        self.restyle()
        return laid

    @staticmethod
    def _put(label: Any, text: str, y: float, height: float, laid: CardLayout) -> None:
        label.setStringValue_(text)
        inset = pill.TEXT_INSET
        width = laid.width - 2 * laid.x + 2 * inset
        label.setFrame_(NSMakeRect(laid.x - inset, y, width, height))

    def show(self, content: CardContent) -> None:
        laid = self.render(content)
        screen = pill._target_screen(pill._caret_rect())
        area, name = pill._visible_area(screen), pill._screen_name(screen)
        spot = load_pill_spots().get(name) if name else None
        size = (float(laid.width), float(laid.height))
        x, y = spot_origin(area, spot, size) if spot else pill_origin(area, laid.width, None)
        self.panel.setFrame_display_(NSMakeRect(x, y, *size), True)
        self.panel.orderFrontRegardless()
        self.panel.invalidateShadow()
        self.visible = True

    def hide(self) -> None:
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)
