"""The Mac's player for reading aloud: a small window of the pill's process (macos_overlay.py), in
the pill's glass, colours and type and in its place. Its layout is reader_card.py's."""

from __future__ import annotations

from typing import Any

import Quartz
from AppKit import NSImageView, NSMakeRect, NSTextAlignmentRight
from Foundation import NSMutableAttributedString

from . import macos_fonts, reader_card
from . import macos_overlay as pill
from .macos_question import QuestionCard
from .overlay import load_pill_spots, pill_origin, spot_origin

SENTENCE_PT = 14.0
STOP = "Stop  esc"
SYMBOLS = {"read_back": ("backward.end.fill",), "read_pause": ("pause.fill",)}
GO_ON = ("play.fill",)


class ReaderCard(QuestionCard):
    """Shows what is being read. Its window, glass and colours are the question's card's."""

    def __init__(self, action_queue: Any, **looks: Any) -> None:
        self.state: dict[str, Any] | None = None
        self.all_lines: list[reader_card.Line] = []
        self.wrapped_for = ""
        self.word = (0, 0)
        self.room = reader_card.LEAST_LINES
        self.controls: dict[str, dict[str, Any]] = {}
        super().__init__(action_queue, **looks)
        for view in (self.title, self.hint, self.chip, self.button):
            view.removeFromSuperview()  # the question's
        self.sentence_font = macos_fonts.ui_font(SENTENCE_PT, pill.QUIET_WEIGHT)
        self._sentence_ruler = pill._label(self.sentence_font)
        self.sizes = reader_card.Sizes(
            width=380,
            pad_x=16,
            pad_y=13,
            gap=11,
            line=self._height(self._sentence_ruler) + 2,
            quiet_line=self._height(self._quiet_ruler),
            control=24,
            control_gap=6,
            chip_pad=10,
        )
        for action in reader_card.ACTIONS:
            self.controls[action] = self._control(action, action_queue)
        self.place = pill._label(self.quiet_font)
        self.place.setAlignment_(NSTextAlignmentRight)
        self.root.addSubview_(self.place)
        self.restyle()

    def _control(self, action: str, action_queue: Any) -> dict[str, Any]:
        rect = NSMakeRect(0, 0, 24, 24)
        back = pill._layer_view(rect)
        back.layer().setCornerRadius_(self.sizes.control / 2)
        image = None
        label = None
        if action in SYMBOLS:
            image = NSImageView.alloc().initWithFrame_(rect)
            image.setImageScaling_(2)  # its own point size
            back.addSubview_(image)
        else:
            label = pill._label(self.quiet_font)
            back.addSubview_(label)
        target = pill._ActionTarget.alloc().initWithQueue_(action_queue)
        target.pending = action
        button = pill._ActionButton.alloc().initWithFrame_(rect)
        button.setBordered_(False)
        button.setTitle_("")
        button.setTransparent_(True)
        button.setTarget_(target)
        button.setAction_("act:")
        self.root.addSubview_(back)
        self.root.addSubview_(button)
        return {"back": back, "image": image, "label": label, "target": target, "button": button}

    def restyle(self) -> None:
        super().restyle()
        if not self.controls:
            return
        tokens = pill.PALETTE["dark" if self._is_dark() else "light"]
        ink = pill._colour(tokens["ink"])
        pill._no_actions()
        for control in self.controls.values():
            control["back"].layer().setBackgroundColor_(pill._cg(pill.CONTROL_FILL))
            if control["label"] is not None:
                control["label"].setTextColor_(ink)
        Quartz.CATransaction.commit()
        self.place.setTextColor_(pill._colour(tokens["ink"], pill.QUIET_ALPHA))
        if self.state is not None:
            self._draw()

    # ---- what it shows -----------------------------------------------------------------------

    def render(self, state: dict[str, Any]) -> tuple[float, float]:  # type: ignore[override]
        """Apply a state to the views, without showing the window; the card's size."""

        self.state = state
        sentence = state["message"]
        if sentence != self.wrapped_for:
            self.all_lines = reader_card.wrapped(
                sentence,
                self.sizes.width - 2 * self.sizes.pad_x,
                lambda text: self._width(self._sentence_ruler, text),
            )
            self.wrapped_for = sentence
        self.word = tuple(state["word"])  # type: ignore[assignment]
        self.room = max(self.room, min(len(self.all_lines), reader_card.LINES))
        return self._draw()

    def follow(self, word: tuple[int, int]) -> None:
        """The voice has come to another word."""

        if self.state is not None:
            self.word = word
            self._draw()

    def _draw(self) -> tuple[float, float]:
        assert self.state is not None
        state, sizes = self.state, self.sizes
        speed = reader_card.speed_label(state["speed"])
        laid = reader_card.lay_out(
            self.all_lines,
            self.word[0],
            sizes,
            speed=speed,
            stop=STOP,
            measure_quiet=lambda text: self._width(self._quiet_ruler, text),
            least=self.room,
        )
        self.layout = laid
        size = (sizes.width, laid.height)
        self.root.setFrameSize_(size)
        self.glass.setFrame_(NSMakeRect(0, 0, *size))
        self.body.setFrame_(NSMakeRect(0, 0, *size))
        self._draw_sentence(laid, follows=state["follows"])
        tokens = pill.PALETTE["dark" if self._is_dark() else "light"]
        words = {"read_speed": speed, "read_stop": STOP}
        for action, (x, width) in laid.controls.items():
            control = self.controls[action]
            control["back"].setFrame_(NSMakeRect(x, laid.controls_y, width, sizes.control))
            name = reader_card.NAMES[action]
            if control["image"] is not None:
                paused = action == "read_pause" and state["paused"]
                symbol = GO_ON if paused else SYMBOLS[action]
                name = "Go on reading" if paused else name
                control["image"].setFrame_(NSMakeRect(0, 0, width, sizes.control))
                control["image"].setImage_(pill._symbol(symbol, 10.5, pill._colour(tokens["ink"])))
            else:
                self._draw_words(control["label"], words[action], width, tokens)
                name = f"{name}: {speed}" if action == "read_speed" else name
            hit = pill.HIT
            control["button"].setFrame_(
                NSMakeRect(x - 2, laid.controls_y + (sizes.control - hit) / 2, width + 4, hit)
            )
            control["button"].setToolTip_(name)
            control["button"].setAccessibilityLabel_(name)
        self.place.setStringValue_("Paused" if state["paused"] else state["place"])
        self.place.setFrame_(
            NSMakeRect(
                laid.place_x - 120,
                laid.controls_y + (sizes.control - sizes.quiet_line) / 2,
                120 + pill.TEXT_INSET,
                sizes.quiet_line,
            )
        )
        return size

    def _draw_words(self, label: Any, text: str, width: float, tokens: dict[str, Any]) -> None:
        """A chip's words, its key quieter than what it does."""

        shown = self._width(self._quiet_ruler, text)
        label.setStringValue_(text)
        name, _, key = text.partition("  ")
        if key:
            written = NSMutableAttributedString.alloc().initWithAttributedString_(
                label.attributedStringValue()
            )
            quiet = pill._colour(tokens["ink"], pill.QUIET_ALPHA)
            written.addAttribute_value_range_("NSColor", quiet, (len(name), len(key) + 2))
            label.setAttributedStringValue_(written)
        height = self.sizes.quiet_line
        inset = pill.TEXT_INSET
        label.setFrame_(
            NSMakeRect(
                (width - shown) / 2 - inset,
                (self.sizes.control - height) / 2,
                shown + 2 * inset,
                height,
            )
        )

    def _draw_sentence(self, laid: reader_card.Layout, *, follows: bool) -> None:
        while len(self.lines) < len(laid.lines):
            line = pill._label(self.sentence_font)
            self.root.addSubview_(line)
            self.lines.append(line)
        tokens = pill.PALETTE["dark" if self._is_dark() else "light"]
        ink = pill._colour(tokens["ink"])
        quiet = pill._colour(tokens["ink"], reader_card.QUIET_ALPHA) if follows else ink
        inset, height = pill.TEXT_INSET, self.sizes.line
        for number, label in enumerate(self.lines):
            label.setHidden_(number >= len(laid.lines))
            if number >= len(laid.lines):
                continue
            line = laid.lines[number]
            label.setTextColor_(quiet)
            label.setStringValue_(line.text)
            start, length = reader_card.lit(line, self.word)
            if length and follows:
                text = NSMutableAttributedString.alloc().initWithAttributedString_(
                    label.attributedStringValue()
                )
                # Counted as Cocoa counts, in UTF-16.
                before = len(line.text[:start].encode("utf-16-le")) // 2
                units = len(line.text[start : start + length].encode("utf-16-le")) // 2
                text.addAttribute_value_range_("NSColor", ink, (before, units))
                label.setAttributedStringValue_(text)
            label.setFrame_(
                NSMakeRect(
                    self.sizes.pad_x - inset,
                    laid.text_y + number * height,
                    self.sizes.width - 2 * self.sizes.pad_x + 2 * inset,
                    height,
                )
            )

    def show(self, state: dict[str, Any]) -> None:  # type: ignore[override]
        size = self.render(state)
        if self.visible:
            frame = self.panel.frame()  # where the user may have dragged it: it grows upwards
            x, y = frame.origin.x, frame.origin.y
        else:
            screen = pill._target_screen(pill._caret_rect())
            area, name = pill._visible_area(screen), pill._screen_name(screen)
            spot = load_pill_spots().get(name) if name else None
            x, y = spot_origin(area, spot, size) if spot else pill_origin(area, size[0], None)
        self.panel.setFrame_display_(NSMakeRect(x, y, *size), True)
        if not self.visible:
            self.panel.orderFrontRegardless()
        self.panel.invalidateShadow()
        self.visible = True

    def hide(self) -> None:
        super().hide()
        self.room = reader_card.LEAST_LINES
        self.state = None
