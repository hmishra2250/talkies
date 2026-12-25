"""Native macOS status overlay: the pill.

Runs in its own spawned process (see overlay.py). It uses a non-activating NSPanel, so showing
it, or clicking its control, never takes keyboard focus from the app the user is dictating into,
and the accessory activation policy keeps it out of the Dock and the app switcher.

Design: docs/design-system/v2/index.html, "The pill". 26 pt tall and only as wide as its state:
a microphone and bars while listening, three dots while working, a check and where the words
went once pasted, a clipboard when copied, a coral dot for an error. Regular Liquid Glass with
a frosted fill over it, opaque Cloud Dancer or #1C2729 with Reduce Transparency, the type in
Atkinson Hyperlegible Next. What each state shows is decided in overlay.pill_content.
"""

from __future__ import annotations

import math
import queue
import random
import time
from contextlib import suppress
from typing import Any

import objc
import Quartz
from AppKit import (
    NSAnimationContext,
    NSAppearance,
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSEvent,
    NSImage,
    NSImageView,
    NSMakeRect,
    NSPanel,
    NSPointInRect,
    NSRunningApplication,
    NSScreen,
    NSShadow,
    NSStatusWindowLevel,
    NSTextField,
    NSTimer,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
    NSWorkspace,
)
from Foundation import NSAttributedString, NSMutableAttributedString, NSObject

from . import macos_fonts, reader_card, second_pill
from .overlay import (
    _STOP,
    LIVE_KINDS,
    PILL_HEIGHT,
    PillContent,
    Ring,
    _normalise_state,
    clamp_origin,
    copies_update,
    is_drag,
    level_update,
    load_pill_spots,
    partial_update,
    pill_content,
    pill_origin,
    pill_reset_update,
    pill_row,
    pill_spot,
    reset_pill_spots,
    ring_update,
    save_pill_spot,
    service_gone,
    spot_origin,
)
from .question_card import card_content
from .stepback import card as recall_content

# ---- tokens (docs/design-system/v2/index.html, .gp) -------------------------------------------

# (colour, alpha) pairs; light and dark follow the system appearance.
PALETTE: dict[str, dict[str, Any]] = {
    "light": {
        "ink": "#132224",
        "mic": "#0F7377",
        "bars": "#0F7377",
        "rest": "#6B7678",  # the bars of a paused recording
        "ok": "#21704C",
        "fill_top": ("#FCFCFA", 0.82),
        "fill_bottom": ("#F4F5F3", 0.74),
        "opaque": "#F0EEE9",  # Cloud Dancer
        "rim": ("#FFFFFF", 0.8),
        "highlight": ("#FFFFFF", 0.95),
        "edge": ("#000000", 0.12),
        "edge_contrast": ("#000000", 0.5),
        "shadow": 0.3,
    },
    "dark": {
        "ink": "#F4F2EE",
        "mic": "#9DDDDD",
        "bars": "#85CED1",
        "rest": "#98A3A5",
        "ok": "#7FD6AA",
        "fill_top": ("#3A4446", 0.62),
        "fill_bottom": ("#283032", 0.56),
        "opaque": "#1C2729",
        "rim": ("#FFFFFF", 0.22),
        "highlight": ("#FFFFFF", 0.3),
        "edge": ("#000000", 0.4),
        "edge_contrast": ("#FFFFFF", 0.5),
        "shadow": 0.6,
    },
}
CORAL = "#E0574A"
CONTROL_FILL = ("#7F7F7F", 0.25)  # the stop button and chips: rgba(127,127,127,.25)

HEIGHT = PILL_HEIGHT
RADIUS = HEIGHT / 2
TEXT_PT = 11.5
TEXT_WEIGHT = 600
QUIET_WEIGHT = 500  # the clock, ⌘Z and details
QUIET_ALPHA = 0.75
NEXT_ALPHA = 0.65  # the cue after the present one (cues.py): seen, and not read by mistake
CUE_S = 0.15  # one cue gives way to the next
DOT_ALPHA = 0.6
GLYPH = 12.0  # the microphone, check and clipboard box
ERROR_DOT = 6.0
BARS = 5
BAR_W = 2.0
BAR_GAP = 2.0
BARS_W = BARS * BAR_W + (BARS - 1) * BAR_GAP  # 18
BAR_MAX_H = 12.0
BAR_MIN_H = 2.0
BAR_FLAT = 5.0  # paused: all alike
BAR_STILL = (4, 9, 12, 8, 4)  # the drawing's bars, also shown with Reduce Motion
DOTS = 3
DOT = 4.0
DOT_GAP = 3.0
DOTS_W = DOTS * DOT + (DOTS - 1) * DOT_GAP  # 18
STOP = 18.0  # drawn
STOP_SQUARE = 6.0
RING = 18.0  # round the microphone, as large as the stop button at the other end
RING_W = 1.5
RING_TRACK = 0.18  # the ink's, where the ring has emptied
TARGET = 14.0  # the icon of the app the words will go to
TARGET_EDGE = 1.0  # room for its shadow, without which a white icon has no edge on a light pill
TARGET_FAINT = 0.5  # when they may not get there
HIT = 28.0  # the stop button's and other controls' hit area
CHIP_H = 18.0
CHIP_PAD = 8.0
TEXT_INSET = 2.0  # NSTextField labels draw their text 2 pt in from each side of the frame
MARGIN = 24.0  # transparent room around the capsule for its shadow and the controls' hit area
SLIDE = 6.0

FRAME_INTERVAL = 1 / 30
APPEAR_S = 0.09  # press 90 ms: visible within 100 ms of the key
HIDE_S = 0.22  # pane 220 ms

# What the pill's buttons can send.
ACTIONS = (
    "cancel",
    "stop",
    "undo_paste",
    "open_permissions",
    "record_meeting",
    "join_meeting",
    "paste_here",
    "paste_back",
    "use_builtin_mic",
    "pause",
    "resume",
    "always_record",
    "bring_back",
    "use_return",
    "look_over",
    *second_pill.ACTIONS,
)


def format_elapsed(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


# ---- AppKit helpers -------------------------------------------------------------------------


def _colour(value: str | tuple[str, float], alpha: float = 1.0) -> NSColor:
    if isinstance(value, tuple):
        value, alpha = value
    hex_value = value.lstrip("#")
    red, green, blue = (int(hex_value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, alpha)


def _cg(value: str | tuple[str, float], alpha: float = 1.0) -> Any:
    return _colour(value, alpha).CGColor()


def _workspace_flag(name: str) -> bool:
    try:
        return bool(getattr(NSWorkspace.sharedWorkspace(), name)())
    except Exception:
        return False


def _backing_scale() -> float:
    try:
        return float(NSScreen.mainScreen().backingScaleFactor())
    except Exception:
        return 2.0


def _symbol(names: tuple[str, ...], point_size: float, colour: NSColor) -> NSImage | None:
    """The first SF Symbol that exists, at a size, medium weight, in one colour."""

    for name in names:
        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if image is not None:
            break
    else:
        return None
    try:
        from AppKit import NSImageSymbolConfiguration

        config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(point_size, 0.23)
        palette = NSImageSymbolConfiguration.configurationWithPaletteColors_([colour])
        image = (
            image.imageWithSymbolConfiguration_(
                config.configurationByApplyingConfiguration_(palette)
            )
            or image
        )
    except Exception:
        pass
    return image


def _edged_icon(path: str) -> NSImage | None:
    """The picture at ``path``, TARGET points large, with a thin shadow round its own shape."""

    icon = NSImage.alloc().initWithContentsOfFile_(path)
    if icon is None:
        return None
    side = TARGET + 2 * TARGET_EDGE

    def draw(_rect) -> bool:
        shadow = NSShadow.alloc().init()
        shadow.setShadowColor_(_colour("#000000", 0.45))
        shadow.setShadowBlurRadius_(TARGET_EDGE)
        shadow.setShadowOffset_((0, 0))
        shadow.set()
        place = NSMakeRect(TARGET_EDGE, TARGET_EDGE, TARGET, TARGET)
        icon.drawInRect_(place)
        return True

    return NSImage.imageWithSize_flipped_drawingHandler_((side, side), False, draw)


def _capsule_path(rect: Any) -> Any:
    (x, y), (w, h) = rect
    radius = min(w, h) / 2
    return Quartz.CGPathCreateWithRoundedRect(((x, y), (w, h)), radius, radius, None)


def _layer_view(frame: Any) -> NSView:
    view = NSView.alloc().initWithFrame_(frame)
    view.setWantsLayer_(True)
    return view


def _hosting_view(frame: Any, layer: Any) -> NSView:
    """A layer-hosting view: its layer tree is ours to manage."""

    view = NSView.alloc().initWithFrame_(frame)
    view.setLayer_(layer)
    view.setWantsLayer_(True)
    return view


def _label(font: Any) -> NSTextField:
    field = NSTextField.labelWithString_("")
    field.setFont_(font)
    field.setLineBreakMode_(4)  # NSLineBreakByTruncatingTail
    field.setWantsLayer_(True)
    return field


def _text_width(field: NSTextField) -> float:
    """The text's width, rounded up to a half point so every edge lands on a device pixel."""

    return math.ceil((float(field.fittingSize().width) - 2 * TEXT_INSET) * 2) / 2


def _no_actions() -> None:
    Quartz.CATransaction.begin()
    Quartz.CATransaction.setDisableActions_(True)


def _ease_out() -> Any:
    return Quartz.CAMediaTimingFunction.functionWithControlPoints____(0.2, 0.8, 0.2, 1.0)


def _side_path(side: str) -> Any:
    """The pause button's two bars, or the resume button's triangle, in the button's square."""

    path = Quartz.CGPathCreateMutable()
    middle = STOP / 2
    if side == "pause":
        width, height, gap = 2.0, 7.0, 2.0
        for x in (middle - gap / 2 - width, middle + gap / 2):
            Quartz.CGPathAddRect(path, None, ((x, middle - height / 2), (width, height)))
        return path
    width, height = 6.5, 7.5
    left = middle - width / 2 + 0.75  # a triangle looks centred a little to the right
    Quartz.CGPathMoveToPoint(path, None, left, middle - height / 2)
    Quartz.CGPathAddLineToPoint(path, None, left + width, middle)
    Quartz.CGPathAddLineToPoint(path, None, left, middle + height / 2)
    Quartz.CGPathCloseSubpath(path)
    return path


# ---- views ----------------------------------------------------------------------------------


class _ActionButton(NSButton):
    """An invisible hit area over the drawn control (28 pt even where the drawing is 18)."""

    def acceptsFirstMouse_(self, _event):  # noqa: N802 - click works without activating
        return True


class _ActionTarget(NSObject):
    """Puts the pill's current action (stop, undo_paste, ...) on the action queue."""

    def initWithQueue_(self, action_queue: Any):  # noqa: N802 - Objective-C selector
        self = objc.super(_ActionTarget, self).init()
        if self is None:
            return None
        self.action_queue = action_queue
        self.pending = ""
        return self

    def act_(self, _sender) -> None:
        if self.pending:
            self.action_queue.put(self.pending)

    def cancel_(self, _sender) -> None:  # legacy selector
        self.action_queue.put("cancel")


_CancelTarget = _ActionTarget  # the old name


class _RootView(NSView):
    """The panel's content view; restyles the pill when the system appearance changes, and
    moves it when it is dragged (anywhere but its control, which keeps its clicks)."""

    controller = None

    def viewDidChangeEffectiveAppearance(self):  # noqa: N802
        controller = self.controller
        if controller is not None:
            controller.restyle()

    def acceptsFirstMouse_(self, _event):  # noqa: N802 - drags without activating Talkies
        return True

    def hitTest_(self, point):  # noqa: N802
        hit = objc.super(_RootView, self).hitTest_(point)
        controller = self.controller
        if hit is None or controller is None or hit in controller.buttons:
            return hit
        return self  # the labels and symbols don't swallow the press that starts a drag

    def mouseDown_(self, event):  # noqa: N802
        controller = self.controller
        if controller is None:
            return
        if event.clickCount() == 2:
            controller.reset_position()
            return
        location = NSEvent.mouseLocation()
        controller.drag_begin((float(location.x), float(location.y)))

    def mouseDragged_(self, _event):  # noqa: N802
        controller = self.controller
        if controller is not None:
            location = NSEvent.mouseLocation()
            controller.drag_to((float(location.x), float(location.y)))

    def mouseUp_(self, _event):  # noqa: N802
        controller = self.controller
        if controller is not None:
            controller.drag_end()


class _Ring:
    """The thin ring round the microphone of a dictation that ends by itself: a faint track, and
    what is left of it over that, which opens clockwise from the top."""

    def __init__(self, scale: float) -> None:
        self.root = Quartz.CALayer.layer()
        self.root.setFrame_(((0, 0), (RING, HEIGHT)))
        middle, radius = (RING / 2, HEIGHT / 2), (RING - RING_W) / 2
        self.track, self.left = Quartz.CAShapeLayer.layer(), Quartz.CAShapeLayer.layer()
        path = Quartz.CGPathCreateMutable()
        # From the top, anticlockwise: what goes first is just right of the top.
        Quartz.CGPathAddArc(path, None, *middle, radius, math.pi / 2, math.pi * 5 / 2, False)
        for layer in (self.track, self.left):
            layer.setFrame_(((0, 0), (RING, HEIGHT)))
            layer.setContentsScale_(scale)
            layer.setPath_(path)
            layer.setFillColor_(None)
            layer.setLineWidth_(RING_W)
            layer.setLineCap_(Quartz.kCALineCapRound)
            self.root.addSublayer_(layer)
        self.motion = Ring()
        self.share = 1.0

    def set_colours(self, left: Any, track: Any) -> None:
        self.left.setStrokeColor_(left)
        self.track.setStrokeColor_(track)

    def full(self) -> None:
        self.motion.full()
        self.draw(1.0)

    def tick(self) -> None:
        self.draw(self.motion.share(time.monotonic()))

    def draw(self, share: float) -> None:
        if share == self.share:
            return
        self.share = share
        _no_actions()
        self.left.setStrokeEnd_(share)
        Quartz.CATransaction.commit()


class _Bars:
    """Five 2 pt bars, 12 pt at most: the microphone's level."""

    def __init__(self, scale: float) -> None:
        self.root = Quartz.CALayer.layer()
        self.root.setFrame_(((0, 0), (BARS_W, HEIGHT)))
        self.root.setContentsScale_(scale)
        self.bars = []
        x = 0.0
        for _ in range(BARS):
            bar = Quartz.CALayer.layer()
            bar.setContentsScale_(scale)
            bar.setCornerRadius_(BAR_W / 2)
            bar.setFrame_(((x, 0), (BAR_W, BAR_MAX_H)))
            self.root.addSublayer_(bar)
            self.bars.append(bar)
            x += BAR_W + BAR_GAP
        self.levels = [h / BAR_MAX_H for h in BAR_STILL]
        self.targets = list(self.levels)
        self.next_target_at = 0.0
        self.set_heights(self.levels)

    def set_colour(self, colour: Any) -> None:
        _no_actions()
        for bar in self.bars:
            bar.setBackgroundColor_(colour)
        Quartz.CATransaction.commit()

    def set_heights(self, fractions: Any) -> None:
        _no_actions()
        for bar, fraction in zip(self.bars, fractions, strict=True):
            height = max(BAR_MIN_H, BAR_MAX_H * max(0.0, min(float(fraction), 1.0)))
            height = round(height * 2) / 2
            (x, _), _ = bar.frame()
            bar.setFrame_(((x, (HEIGHT - height) / 2), (BAR_W, height)))
        Quartz.CATransaction.commit()

    def still(self) -> None:
        self.levels = [h / BAR_MAX_H for h in BAR_STILL]
        self.set_heights(self.levels)

    def flat(self) -> None:
        """Paused: nothing is heard, and nothing moves."""

        self.levels = [BAR_FLAT / BAR_MAX_H] * BARS
        self.set_heights(self.levels)

    def tick(self, level: float | None) -> None:
        now = time.monotonic()
        if now >= self.next_target_at:
            envelope = [h / BAR_MAX_H for h in BAR_STILL]
            if level is None:  # no level in the state: a speech-like activity
                spread = [random.uniform(0.3, 1.0) for _ in range(BARS)]
            else:
                spread = [(0.15 + 0.85 * level) * random.uniform(0.75, 1.0) for _ in range(BARS)]
            self.targets = [max(0.2, envelope[i] * spread[i]) for i in range(BARS)]
            self.next_target_at = now + random.uniform(0.09, 0.16)
        self.levels = [
            value + (target - value) * 0.32
            for value, target in zip(self.levels, self.targets, strict=True)
        ]
        self.set_heights(self.levels)


class OverlayController:
    """Builds the pill and applies normalised overlay states to it (main thread only).

    ``appearance`` ("light" or "dark"), ``reduce_transparency``, ``increase_contrast`` and
    ``reduce_motion`` override the system settings; None follows them.
    """

    def __init__(
        self,
        action_queue: Any,
        *,
        appearance: str | None = None,
        reduce_transparency: bool | None = None,
        increase_contrast: bool | None = None,
        reduce_motion: bool | None = None,
        labels: bool = False,
    ) -> None:
        macos_fonts.register_fonts()
        self.forced_appearance = appearance
        self.forced_transparency = reduce_transparency
        self.forced_contrast = increase_contrast
        self.reduce_motion = (
            _workspace_flag("accessibilityDisplayShouldReduceMotion")
            if reduce_motion is None
            else reduce_motion
        )
        self.labels = labels
        self.scale = _backing_scale()
        self.visible = False
        self.content: PillContent | None = None
        self.state: dict[str, Any] = {}
        self.level: float | None = None
        self.started: float | None = None  # epoch seconds the recording began
        self.partial = ""  # the words heard so far in this dictation (never stored elsewhere)
        self.words_width = 0.0  # their label only grows while they come, so the pill holds still
        self.hide_timer: Any = None
        self.frame_timer: Any = None
        self.generation = 0
        self.final_rect: Any = None  # where the last place() put the window
        self.width = HEIGHT
        # While shown: the screen's visible frame (x, y, w, h), the capsule's centre x and its y.
        self.anchor: tuple[tuple[float, float, float, float], float, float] | None = None
        self.screen_name = ""  # the screen the pill is on, for remembering where it was put
        self.drag: dict[str, Any] | None = None  # a press on the pill, until it is let go
        self.spoken = ""
        self.undo_monitors: list[Any] = []
        self.moved: Any = lambda: None  # told where the pill goes, and that it goes away
        self.dark = False
        self.opaque = False
        self.contrast = False

        rect = self._panel_rect(0, 0, self.width)
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)  # the pill draws its own shadow in the margin
        panel.setHidesOnDeactivate_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setMovable_(False)
        panel.setAlphaValue_(0.0)
        if appearance is not None:
            name = NSAppearanceNameDarkAqua if appearance == "dark" else NSAppearanceNameAqua
            panel.setAppearance_(NSAppearance.appearanceNamed_(name))
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        panel.setTitle_("Talkies")
        self.panel = panel

        root = _RootView.alloc().initWithFrame_(rect)
        root.setWantsLayer_(True)
        root.setAutoresizesSubviews_(False)
        panel.setContentView_(root)
        self.root = root

        self.font = macos_fonts.ui_font(TEXT_PT, TEXT_WEIGHT)
        self.quiet_font = macos_fonts.ui_font(TEXT_PT, QUIET_WEIGHT, tabular=True)
        self._build_halo()
        self._build_glass()
        self._build_body(action_queue)
        root.controller = self
        self.restyle()

    # ---- construction -----------------------------------------------------------------------

    @staticmethod
    def _panel_rect(x: float, y: float, width: float) -> Any:
        return NSMakeRect(x - MARGIN, y - MARGIN, width + 2 * MARGIN, HEIGHT + 2 * MARGIN)

    def _build_halo(self) -> None:
        """The drop shadow and the 0.5 pt outer edge, masked out of the capsule (the fill is
        translucent, and CSS box-shadow never shows through the element)."""

        halo = Quartz.CALayer.layer()
        self.shadow = Quartz.CALayer.layer()
        self.shadow.setShadowColor_(_cg("#000000"))
        self.shadow.setShadowRadius_(8)  # CSS 0 6px 16px -6px
        self.shadow.setShadowOffset_((0, -6))
        self.edge = Quartz.CALayer.layer()
        self.edge.setContentsScale_(self.scale)
        self.halo_mask = Quartz.CAShapeLayer.layer()
        self.halo_mask.setFillRule_(Quartz.kCAFillRuleEvenOdd)
        self.halo_mask.setContentsScale_(self.scale)
        halo.addSublayer_(self.shadow)
        halo.addSublayer_(self.edge)
        halo.setMask_(self.halo_mask)
        self.halo_view = _hosting_view(self.root.bounds(), halo)
        self.root.addSubview_(self.halo_view)

    def _build_glass(self) -> None:
        frame = NSMakeRect(MARGIN, MARGIN, self.width, HEIGHT)
        glass = None
        glass_class = _glass_class()
        if glass_class is not None:
            try:  # macOS 26+: regular Liquid Glass, no tint
                glass = glass_class.alloc().initWithFrame_(frame)
                glass.setStyle_(0)  # NSGlassEffectViewStyleRegular
                glass.setCornerRadius_(RADIUS)
            except Exception:
                glass = None
        if glass is None:
            glass = NSVisualEffectView.alloc().initWithFrame_(frame)
            glass.setMaterial_(6)  # NSVisualEffectMaterialPopover: follows light and dark
            glass.setBlendingMode_(0)  # behind window
            glass.setState_(1)  # always active, even though the panel is never key
            glass.setWantsLayer_(True)
            glass.layer().setCornerRadius_(RADIUS)
            glass.layer().setMasksToBounds_(True)
        self.glass = glass
        self.root.addSubview_(glass)

    def _build_body(self, action_queue: Any) -> None:
        body = _layer_view(NSMakeRect(MARGIN, MARGIN, self.width, HEIGHT))
        body.setAutoresizesSubviews_(False)
        layer = body.layer()
        layer.setCornerRadius_(RADIUS)
        layer.setMasksToBounds_(True)
        layer.setBorderWidth_(0.5)  # inset 0 0 0 .5px: the rim
        self.body = body
        self.root.addSubview_(body)

        self.fill = Quartz.CAGradientLayer.layer()
        self.fill.setStartPoint_((0.5, 1.0))  # top
        self.fill.setEndPoint_((0.5, 0.0))
        layer.addSublayer_(self.fill)
        # inset 0 1px 0: a one-point highlight along the top inner edge
        self.highlight = Quartz.CAShapeLayer.layer()
        self.highlight.setFillRule_(Quartz.kCAFillRuleEvenOdd)
        self.highlight.setContentsScale_(self.scale)
        layer.addSublayer_(self.highlight)

        self.mic = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, GLYPH, HEIGHT))
        self.mic.setImageScaling_(2)  # NSImageScaleNone: the symbol's own point size
        self.glyph = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, GLYPH, HEIGHT))
        self.glyph.setImageScaling_(2)
        self.ring = _Ring(self.scale)
        self.ring_view = _hosting_view(NSMakeRect(0, 0, RING, HEIGHT), self.ring.root)
        edged = TARGET + 2 * TARGET_EDGE
        self.target_icon = NSImageView.alloc().initWithFrame_(
            NSMakeRect(0, (HEIGHT - edged) / 2, edged, edged)
        )
        self.target_icon.setImageScaling_(2)
        self.target_file = ""
        self.bars = _Bars(self.scale)
        self.bars_view = _hosting_view(NSMakeRect(0, 0, BARS_W, HEIGHT), self.bars.root)
        self.dots_view = _layer_view(NSMakeRect(0, 0, DOTS_W, HEIGHT))
        self.dots = []
        for index in range(DOTS):
            dot = Quartz.CALayer.layer()
            dot.setFrame_(((index * (DOT + DOT_GAP), (HEIGHT - DOT) / 2), (DOT, DOT)))
            dot.setCornerRadius_(DOT / 2)
            self.dots_view.layer().addSublayer_(dot)
            self.dots.append(dot)
        self.error_dot = _layer_view(NSMakeRect(0, (HEIGHT - ERROR_DOT) / 2, ERROR_DOT, ERROR_DOT))
        self.error_dot.layer().setCornerRadius_(ERROR_DOT / 2)
        self.error_dot.layer().setBackgroundColor_(_cg(CORAL))

        self.label = _label(self.font)
        self.quiet = _label(self.quiet_font)  # the clock, ⌘Z or a detail
        self.note = _label(self.quiet_font)  # about the place the words will go to

        self.stop_view = _layer_view(NSMakeRect(0, (HEIGHT - STOP) / 2, STOP, STOP))
        self.stop_view.layer().setCornerRadius_(STOP / 2)
        self.stop_square = Quartz.CALayer.layer()
        offset = (STOP - STOP_SQUARE) / 2
        self.stop_square.setFrame_(((offset, offset), (STOP_SQUARE, STOP_SQUARE)))
        self.stop_square.setCornerRadius_(1.5)
        self.stop_view.layer().addSublayer_(self.stop_square)
        # Pause, or resume, before the stop button and drawn as it is.
        self.side_view = _layer_view(NSMakeRect(0, (HEIGHT - STOP) / 2, STOP, STOP))
        self.side_view.layer().setCornerRadius_(STOP / 2)
        self.side_mark = Quartz.CAShapeLayer.layer()
        self.side_mark.setFrame_(((0, 0), (STOP, STOP)))
        self.side_view.layer().addSublayer_(self.side_mark)
        self.chip, self.chip_label = self._chip()
        self.second, self.second_label = self._chip()  # a held pill's other one

        self.parts = (
            self.ring_view,
            self.mic,
            self.glyph,
            self.bars_view,
            self.dots_view,
            self.error_dot,
            self.label,
            self.quiet,
            self.target_icon,
            self.note,
            self.side_view,
            self.stop_view,
            self.chip,
            self.second,
        )
        for view in self.parts:
            view.setHidden_(True)
            body.addSubview_(view)

        # The hit area sits on the root view: 28 pt is taller than the 26 pt capsule.
        self.target = _ActionTarget.alloc().initWithQueue_(action_queue)
        self.side_target = _ActionTarget.alloc().initWithQueue_(action_queue)
        self.second_target = _ActionTarget.alloc().initWithQueue_(action_queue)
        self.button = self._hit_area(self.target)
        self.side_button = self._hit_area(self.side_target)
        self.second_button = self._hit_area(self.second_target)
        self.buttons = (self.button, self.side_button, self.second_button)

    def _chip(self) -> tuple[NSView, NSTextField]:
        chip = _layer_view(NSMakeRect(0, (HEIGHT - CHIP_H) / 2, CHIP_H, CHIP_H))
        chip.layer().setCornerRadius_(CHIP_H / 2)
        label = _label(self.font)
        chip.addSubview_(label)
        return chip, label

    def _hit_area(self, target: Any) -> Any:
        button = _ActionButton.alloc().initWithFrame_(NSMakeRect(0, 0, HIT, HIT))
        button.setBordered_(False)
        button.setTitle_("")
        button.setTransparent_(True)
        button.setTarget_(target)
        button.setAction_("act:")
        button.setHidden_(True)
        self.root.addSubview_(button)
        return button

    def _place_hit_area(
        self, button: Any, frame: tuple[float, float] | None, *, as_drawn: bool = False
    ) -> None:
        """Put a button's hit area over the control drawn at (x, width), or take it away.
        ``as_drawn``: no wider than that, for two chips side by side."""

        if frame is None:
            button.setHidden_(True)
            return
        x, width = frame
        hit_w = width if as_drawn else max(HIT, width + 8)
        button.setFrame_(
            NSMakeRect(MARGIN + x + width / 2 - hit_w / 2, MARGIN + (HEIGHT - HIT) / 2, hit_w, HIT)
        )
        button.setHidden_(False)

    # ---- appearance -------------------------------------------------------------------------

    def _is_dark(self) -> bool:
        if self.forced_appearance is not None:
            return self.forced_appearance == "dark"
        best = self.root.effectiveAppearance().bestMatchFromAppearancesWithNames_(
            [NSAppearanceNameAqua, NSAppearanceNameDarkAqua]
        )
        return best == NSAppearanceNameDarkAqua

    def restyle(self) -> None:
        """Apply light or dark, opaque or glass, from the appearance and accessibility settings."""

        self.dark = self._is_dark()
        self.contrast = (
            _workspace_flag("accessibilityDisplayShouldIncreaseContrast")
            if self.forced_contrast is None
            else self.forced_contrast
        )
        reduce = (
            _workspace_flag("accessibilityDisplayShouldReduceTransparency")
            if self.forced_transparency is None
            else self.forced_transparency
        )
        self.opaque = reduce or self.contrast
        tokens = PALETTE["dark" if self.dark else "light"]
        self.tokens = tokens
        self.glass.setHidden_(self.opaque)
        _no_actions()
        if self.opaque:
            opaque = _cg(tokens["opaque"])
            self.fill.setColors_([opaque, opaque])
        else:
            self.fill.setColors_([_cg(tokens["fill_top"]), _cg(tokens["fill_bottom"])])
        self.body.layer().setBorderColor_(_cg(tokens["rim"]))
        self.highlight.setFillColor_(_cg(tokens["highlight"]))
        self.highlight.setHidden_(self.opaque)
        edge = tokens["edge_contrast"] if self.contrast else tokens["edge"]
        self.edge.setBorderColor_(_cg(edge))
        self.edge.setBorderWidth_(1.0 if self.contrast else 0.5)
        self.shadow.setShadowOpacity_(tokens["shadow"])
        ink = _cg(tokens["ink"])
        for dot in self.dots:
            dot.setBackgroundColor_(_cg(tokens["ink"], DOT_ALPHA))
        self.stop_view.layer().setBackgroundColor_(_cg(CONTROL_FILL))
        self.stop_square.setBackgroundColor_(ink)
        self.side_view.layer().setBackgroundColor_(_cg(CONTROL_FILL))
        self.side_mark.setFillColor_(ink)
        self.ring.set_colours(_cg(tokens["mic"]), _cg(tokens["ink"], RING_TRACK))
        self.chip.layer().setBackgroundColor_(_cg(CONTROL_FILL))
        self.second.layer().setBackgroundColor_(_cg(CONTROL_FILL))
        Quartz.CATransaction.commit()
        self._colour_bars()
        self.label.setTextColor_(_colour(tokens["ink"]))
        self.chip_label.setTextColor_(_colour(tokens["ink"]))
        self.second_label.setTextColor_(_colour(tokens["ink"]))
        self.quiet.setTextColor_(_colour(tokens["ink"], QUIET_ALPHA))
        self.note.setTextColor_(_colour(tokens["ink"], QUIET_ALPHA))
        self.mic.setImage_(_symbol(("mic",), 10.5, _colour(tokens["mic"])))
        if self.content is not None:
            self._apply_glyph(self.content)
            self._write_label(self.content)
            self._write_chip(self.content)

    def _write_chip(self, content: PillContent) -> None:
        """The first chip's word, and its shortcut after it, quieter."""

        word = content.control_text if content.control == "chip" else ""
        if not (word and content.control_key):
            self.chip_label.setStringValue_(word)
            return
        ink = self.tokens["ink"]
        both = NSMutableAttributedString.alloc().init()
        for text, font, alpha in (
            (word + " ", self.font, 1.0),
            (content.control_key, self.quiet_font, QUIET_ALPHA),
        ):
            look = {"NSFont": font, "NSColor": _colour(ink, alpha)}
            both.appendAttributedString_(
                NSAttributedString.alloc().initWithString_attributes_(text, look)
            )
        self.chip_label.setAttributedStringValue_(both)

    def _colour_bars(self) -> None:
        resting = self.content is not None and self.content.shape == "resting"
        self.bars.set_colour(_cg(self.tokens["rest" if resting else "bars"]))

    def _apply_glyph(self, content: PillContent) -> None:
        tokens = self.tokens
        live = "pencil" if content.glyph == "pencil" else "mic"
        self.mic.setImage_(_symbol((live,), 9.0 if content.ring else 10.5, _colour(tokens["mic"])))
        image = None
        if content.shape in {"pasted", "check"}:
            image = _symbol(("checkmark",), 10.0, _colour(tokens["ok"]))
        elif content.shape == "copied":
            image = _symbol(("clipboard", "doc.on.clipboard"), 10.5, _colour(tokens["ink"]))
        self.glyph.setImage_(image)

    # ---- state ------------------------------------------------------------------------------

    def show(self, state: dict[str, Any]) -> None:
        if self.hide_timer is not None:
            self.hide_timer.invalidate()
            self.hide_timer = None
        state = _normalise_state(state)
        started = float(state.get("started_at") or 0.0)
        new_recording = started > 0 and self.started is not None and started != self.started
        if state["kind"] not in LIVE_KINDS or new_recording:
            # The final text, or the next recording, replaces the words so far.
            self.partial = ""
            self.words_width = 0.0
        content = pill_content(state, labels=self.labels, partial=self.partial)
        if content is None:
            self.hide()
            return
        before = self.content.text if self.visible and self.content and self.content.cued else ""
        self.restyle()
        self.render(content, state)
        self.place(self.width)
        if content.cued and before and before != content.text and not self.reduce_motion:
            self._fade_words()
        self._announce(content.spoken)
        self._watch_undo(content.control == "hint")
        if content.live:
            self.start_frames()
        else:
            self.stop_frames()
        if content.auto_hide_ms > 0:
            self.hide_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                content.auto_hide_ms / 1000, False, lambda _timer: self.hide()
            )

    def _fade_words(self) -> None:
        """Another cue: its words come up where the last one's were."""

        for view in (self.label, self.quiet):
            view.setAlphaValue_(0.0)

        def appear(context):
            context.setDuration_(CUE_S)
            context.setTimingFunction_(_ease_out())
            for view in (self.label, self.quiet):
                view.animator().setAlphaValue_(1.0)

        NSAnimationContext.runAnimationGroup_completionHandler_(appear, None)

    def show_words(self, words: str) -> None:
        """The words so far, beside the bars of a listening pill; ignored once it isn't one."""

        if self.content is None or not self.content.live:
            return
        self.partial = words
        content = pill_content(self.state, labels=self.labels, partial=words)
        if content is None:
            return
        self.render(content, self.state)
        if self.visible:
            self.place(self.width)

    def render(self, content: PillContent, state: dict[str, Any] | None = None) -> float:
        """Apply content to the views (no window ordering); returns the capsule width."""

        state = state or {}
        if content.live:
            started = float(state.get("started_at") or 0.0)
            if started > 0:
                if started != self.started:
                    self.ring.full()
                self.started = started
            elif self.started is None or not (self.content and self.content.live):
                self.started = time.time()
        else:
            self.started = None
            self.ring.full()  # for the next one, and for this one after a pause
        level = state.get("level")
        try:
            if level is not None:
                self.level = max(0.0, min(float(level), 1.0))
            elif not content.live:
                self.level = None  # a live state keeps the last measured level
        except (TypeError, ValueError):
            self.level = None
        self.content = content
        self.state = dict(state)
        self._apply_glyph(content)
        # The words so far are cut at the left, so the newest stay in view.
        self.label.setLineBreakMode_(3 if content.partial else 4)  # TruncatingHead / Tail
        self._write_label(content)
        self.quiet.setStringValue_(self._quiet_text(content))
        dim = NEXT_ALPHA if content.cued else QUIET_ALPHA
        self.quiet.setTextColor_(_colour(self.tokens["ink"], dim))
        self._write_target(content)
        self._write_chip(content)
        self._colour_bars()
        if content.live:
            self.bars.still()
        elif content.shape == "resting":
            self.bars.flat()
        self.second_label.setStringValue_(content.second_text)
        self.second_target.pending = content.second
        self.second_button.setToolTip_(content.second_text or None)
        self.second_button.setAccessibilityLabel_(content.second_text or None)
        self.target.pending = content.action
        self.button.setToolTip_(content.control_name or None)
        self.button.setAccessibilityLabel_(content.control_name or None)
        self.side_target.pending = content.side
        self.side_button.setToolTip_(content.side_name or None)
        self.side_button.setAccessibilityLabel_(content.side_name or None)
        if content.side:
            _no_actions()
            self.side_mark.setPath_(_side_path(content.side))
            Quartz.CATransaction.commit()
        self.relayout()
        return self.width

    def _write_label(self, content: PillContent) -> None:
        """The label's words: quiet while a correction is said (they are what was dictated, not
        what is being said), and the old word struck through once it has been made."""

        ink = self.tokens["ink"]
        self.label.setTextColor_(_colour(ink, QUIET_ALPHA if content.glyph else 1.0))
        self.label.setFont_(self.quiet_font if content.glyph else self.font)
        self.label.setStringValue_(content.text)
        if not content.struck:
            return
        text = NSMutableAttributedString.alloc().initWithAttributedString_(
            self.label.attributedStringValue()
        )
        # Counted as Cocoa counts, in UTF-16.
        old = len(content.text[: content.struck].encode("utf-16-le")) // 2
        arrow = old + len(second_pill.ARROW)
        quiet = _colour(ink, QUIET_ALPHA)
        text.addAttribute_value_range_("NSColor", quiet, (0, arrow))
        text.addAttribute_value_range_("NSFont", self.quiet_font, (0, arrow))
        text.addAttribute_value_range_("NSStrikethrough", 1, (0, old))
        self.label.setAttributedStringValue_(text)

    def _write_target(self, content: PillContent) -> None:
        """The app the words will go to: its icon, faint beside a note on why they may not."""

        if content.target != self.target_file:
            self.target_file = content.target
            image = None
            if content.target:
                image = _edged_icon(content.target)
            self.target_icon.setImage_(image)
        self.target_icon.setAlphaValue_(TARGET_FAINT if content.target_note else 1.0)
        goes = f"Goes to {content.target_name}" if content.target_name else ""
        if goes and content.target_note:
            goes += f": {content.target_note}"
        self.target_icon.setToolTip_(goes or None)
        self.target_icon.setAccessibilityLabel_(goes or None)
        self.note.setStringValue_(content.target_note)

    def _quiet_text(self, content: PillContent) -> str:
        if content.clock:
            return format_elapsed(time.time() - (self.started or time.time()))
        if content.control == "hint":
            return content.control_text
        return content.detail

    def _row(self, content: PillContent, *, detail: bool) -> list[tuple[NSView, float]]:
        """The parts this content shows, left to right, with their widths."""

        parts: list[tuple[NSView, float]] = []
        if content.shape == "listening":
            microphone = (self.ring_view, RING) if content.ring else (self.mic, GLYPH)
            parts += [microphone, (self.bars_view, BARS_W)]
        elif content.shape == "resting":
            parts.append((self.bars_view, BARS_W))
        elif content.shape == "working":
            parts.append((self.dots_view, DOTS_W))
        elif content.shape in {"pasted", "copied", "check"}:
            parts.append((self.glyph, GLYPH))
        elif content.shape == "error":
            parts.append((self.error_dot, ERROR_DOT))
        if content.text:
            width = _text_width(self.label)
            if content.partial:
                # Never narrower than the words before it: the pill grows, it doesn't twitch.
                width = max(width, self.words_width)
            parts.append((self.label, width))
        quiet = self.quiet.stringValue()
        if quiet and (detail or content.clock or content.control == "hint"):
            parts.append((self.quiet, _text_width(self.quiet)))
        if self.target_icon.image() is not None and content.target:
            parts.append((self.target_icon, TARGET))
        if content.target_note:
            parts.append((self.note, _text_width(self.note)))
        if content.side:
            parts.append((self.side_view, STOP))
        if content.control == "stop":
            parts.append((self.stop_view, STOP))
        elif content.control == "chip":
            parts.append((self.chip, _text_width(self.chip_label) + 2 * CHIP_PAD))
        if content.second:
            parts.append((self.second, _text_width(self.second_label) + 2 * CHIP_PAD))
        return parts

    def relayout(self) -> None:
        content = self.content
        if content is None:
            return
        # What ends a pill in a button is concentric with the pill's own end.
        tight = {
            "tight_end": content.control == "stop" or bool(content.second),
            "tight_start": content.ring,
        }
        limit = content.max_width
        parts = self._row(content, detail=True)
        row = pill_row([w for _, w in parts], **tight)
        if row.width > limit and content.detail and not content.clock and not content.second:
            parts = self._row(content, detail=False)  # the detail goes first
            row = pill_row([w for _, w in parts], **tight)
        if row.width > limit and any(view is self.label for view, _ in parts):
            # Then the label is cut short, with an ellipsis.
            over = row.width - limit
            parts = [
                (view, max(24.0, width - over) if view is self.label else width)
                for view, width in parts
            ]
            row = pill_row([w for _, w in parts], **tight)
        self.width = float(row.width)
        if content.partial:
            self.words_width = next((w for view, w in parts if view is self.label), 0.0)

        shown = {id(view) for view, _ in parts}
        for view in self.parts:
            view.setHidden_(id(view) not in shown)
        if content.ring:
            self.mic.setHidden_(False)  # inside it, at its middle
            self.mic.setFrameOrigin_((row.xs[0] + (RING - GLYPH) / 2, self.mic.frame().origin.y))
        text_h = float(self.label.fittingSize().height)
        text_y = round((HEIGHT - text_h) / 2 * 2) / 2
        control_frame = side_frame = second_frame = None
        for (view, width), x in zip(parts, row.xs, strict=True):
            if view is self.label or view is self.quiet or view is self.note:
                view.setFrame_(NSMakeRect(x - TEXT_INSET, text_y, width + 2 * TEXT_INSET, text_h))
                if view is self.quiet and content.control == "hint":
                    control_frame = (x, width)
            elif view is self.stop_view:
                view.setFrame_(NSMakeRect(x, (HEIGHT - STOP) / 2, STOP, STOP))
                control_frame = (x, STOP)
            elif view is self.side_view:
                view.setFrame_(NSMakeRect(x, (HEIGHT - STOP) / 2, STOP, STOP))
                side_frame = (x, STOP)
            elif view is self.chip or view is self.second:
                view.setFrame_(NSMakeRect(x, (HEIGHT - CHIP_H) / 2, width, CHIP_H))
                chip_label = self.chip_label if view is self.chip else self.second_label
                chip_h = float(chip_label.fittingSize().height)
                chip_label.setFrame_(
                    NSMakeRect(
                        CHIP_PAD - TEXT_INSET,
                        round((CHIP_H - chip_h) / 2 * 2) / 2,
                        width - 2 * CHIP_PAD + 2 * TEXT_INSET,
                        chip_h,
                    )
                )
                if view is self.chip:
                    control_frame = (x, width)
                else:
                    second_frame = (x, width)
            else:
                frame = view.frame()
                left = x - TARGET_EDGE if view is self.target_icon else x
                view.setFrameOrigin_((left, frame.origin.y))
        # Two chips side by side: each only as wide as it is drawn, so they never overlap.
        two = second_frame is not None
        self._place_hit_area(self.button, control_frame, as_drawn=two)
        self._place_hit_area(self.second_button, second_frame, as_drawn=two)
        self._place_hit_area(self.side_button, side_frame)

        capsule = NSMakeRect(MARGIN, MARGIN, self.width, HEIGHT)
        self.root.setFrameSize_((self.width + 2 * MARGIN, HEIGHT + 2 * MARGIN))
        self.halo_view.setFrame_(self.root.bounds())
        self.glass.setFrame_(capsule)
        self.body.setFrame_(capsule)
        self._layout_layers(self.width)

    def _layout_layers(self, width: float) -> None:
        _no_actions()
        bounds = self.root.bounds()
        capsule = ((MARGIN, MARGIN), (width, HEIGHT))
        mask = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddRect(mask, None, bounds)
        Quartz.CGPathAddPath(mask, None, _capsule_path(capsule))
        self.halo_mask.setFrame_(bounds)
        self.halo_mask.setPath_(mask)
        self.shadow.setFrame_(capsule)
        # spread -6px: the shadow's shape is the capsule inset by 6
        self.shadow.setShadowPath_(_capsule_path(((6, 6), (width - 12, HEIGHT - 12))))
        grow = self.edge.borderWidth()
        self.edge.setFrame_(((MARGIN - grow, MARGIN - grow), (width + 2 * grow, HEIGHT + 2 * grow)))
        self.edge.setCornerRadius_(RADIUS + grow)
        local = ((0, 0), (width, HEIGHT))
        self.fill.setFrame_(local)
        crescent = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddPath(crescent, None, _capsule_path(local))
        Quartz.CGPathAddPath(crescent, None, _capsule_path(((0, -1), (width, HEIGHT))))
        self.highlight.setFrame_(local)
        self.highlight.setPath_(crescent)
        Quartz.CATransaction.commit()

    # ---- undo while it is safe --------------------------------------------------------------

    def _watch_undo(self, watch: bool) -> None:
        """⌘Z goes when the person types, clicks (moves the caret) or switches apps."""

        self._unwatch_undo()
        if not watch:
            return
        try:
            mask = (1 << 10) | (1 << 1)  # NSEventMaskKeyDown | NSEventMaskLeftMouseDown
            monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                mask, lambda _event: self._drop_undo()
            )
            if monitor is not None:
                self.undo_monitors.append(("event", monitor))
            workspace = NSWorkspace.sharedWorkspace()
            front = workspace.frontmostApplication()
            pasted_into = front.processIdentifier() if front is not None else None
            own = NSRunningApplication.currentApplication().processIdentifier()

            def activated(note) -> None:
                app = (note.userInfo() or {}).get("NSWorkspaceApplicationKey")
                pid = app.processIdentifier() if app is not None else None
                if pid not in {pasted_into, own}:  # another app came to the front
                    self._drop_undo()

            token = workspace.notificationCenter().addObserverForName_object_queue_usingBlock_(
                "NSWorkspaceDidActivateApplicationNotification", None, None, activated
            )
            self.undo_monitors.append(("workspace", token))
        except Exception:
            pass

    def _unwatch_undo(self) -> None:
        for kind, token in self.undo_monitors:
            try:
                if kind == "event":
                    NSEvent.removeMonitor_(token)
                else:
                    NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(token)
            except Exception:
                pass
        self.undo_monitors = []

    def _drop_undo(self) -> None:
        content = self.content
        self._unwatch_undo()
        if content is None or content.control != "hint":
            return
        from dataclasses import replace

        self.render(replace(content, action="", control="", control_text="", control_name=""))
        if self.visible:
            self.place(self.width)

    # ---- speech -----------------------------------------------------------------------------

    def _announce(self, text: str) -> None:
        """VoiceOver hears each change once."""

        if not text or text == self.spoken:
            return
        self.spoken = text
        try:
            from AppKit import (
                NSAccessibilityAnnouncementKey,
                NSAccessibilityAnnouncementRequestedNotification,
                NSAccessibilityPostNotificationWithUserInfo,
                NSAccessibilityPriorityKey,
            )

            NSAccessibilityPostNotificationWithUserInfo(
                NSApplication.sharedApplication(),
                NSAccessibilityAnnouncementRequestedNotification,
                {NSAccessibilityAnnouncementKey: text, NSAccessibilityPriorityKey: 90},
            )
        except Exception:
            pass

    # ---- window -----------------------------------------------------------------------------

    def place(self, width: float) -> None:
        size = (width, HEIGHT)
        if self.visible and self.anchor is not None:
            # Between states it stays where it is, centred on the same x.
            area, cx, y = self.anchor
            x, y = clamp_origin(area, (cx - width / 2, y), size)
        else:
            caret = _caret_rect()
            screen = _target_screen(caret)
            area = _visible_area(screen)
            name = _screen_name(screen)
            spot = load_pill_spots().get(name) if name else None
            if spot is not None:  # where it was dragged to on this screen
                x, y = spot_origin(area, spot, size)
            else:
                caret_on_screen = None
                if caret is not None and NSPointInRect((caret[0], caret[1]), screen.frame()):
                    caret_on_screen = caret
                x, y = pill_origin(area, width, caret_on_screen)
            self.anchor = (area, x + width / 2, y)
            self.screen_name = name
        final = self._panel_rect(x, y, width)
        self.generation += 1
        generation = self.generation
        self.final_rect = final
        appearing, self.visible = not self.visible, True
        self.moved()
        if appearing:
            start_y = y if self.reduce_motion else y - SLIDE
            self.panel.setFrame_display_(self._panel_rect(x, start_y, width), True)
            self.panel.orderFrontRegardless()

            def appear(context):
                context.setDuration_(APPEAR_S)
                context.setTimingFunction_(_ease_out())
                self.panel.animator().setAlphaValue_(1.0)
                self.panel.animator().setFrame_display_(final, True)

            def appeared():
                # A state that came while it slid in was placed at its own width, and the slide
                # may still have ended on this one's: the window then cut the capsule off.
                if self.visible and self.generation != generation:
                    self.panel.setFrame_display_(self.final_rect, True)

            NSAnimationContext.runAnimationGroup_completionHandler_(appear, appeared)
            return

        # Between states the capsule's width changes at once; it stays centred. Through the
        # animator, with no duration: that also ends a slide still running from the first state
        # (the hold key, then N a moment later, makes a voice note), which would otherwise put
        # that state's narrower window back and cut the new label off.
        def snap(context):
            context.setDuration_(0.0)
            self.panel.animator().setFrame_display_(final, True)

        NSAnimationContext.runAnimationGroup_completionHandler_(snap, None)
        if self.panel.alphaValue() < 1.0:

            def restore(context):
                context.setDuration_(APPEAR_S)
                self.panel.animator().setAlphaValue_(1.0)

            NSAnimationContext.runAnimationGroup_completionHandler_(restore, None)

    # ---- dragging -----------------------------------------------------------------------------

    def drag_begin(self, point: tuple[float, float]) -> None:
        origin = self.panel.frame().origin
        self.drag = {"start": point, "origin": (float(origin.x), float(origin.y)), "moved": False}
        if self.hide_timer is not None:
            # A result held in the hand doesn't vanish mid-drag; it hides again once let go.
            self.hide_timer.invalidate()
            self.hide_timer = None
            self.drag["rearm"] = True

    def drag_to(self, point: tuple[float, float]) -> None:
        """Follow the pointer once it has moved a few points, kept on the screen it is over."""

        drag = self.drag
        if drag is None or not self.visible:
            return
        if not drag["moved"] and not is_drag(drag["start"], point):
            return
        drag["moved"] = True
        name, area = _screen_area_at(point)
        start, origin = drag["start"], drag["origin"]
        wanted = (
            origin[0] + MARGIN + point[0] - start[0],
            origin[1] + MARGIN + point[1] - start[1],
        )
        x, y = clamp_origin(area, wanted, (self.width, HEIGHT))
        self.anchor = (area, x + self.width / 2, y)
        self.screen_name = name
        self.panel.setFrameOrigin_((x - MARGIN, y - MARGIN))
        self.moved()

    def drag_end(self) -> None:
        """Remember where a dragged pill was let go, on that screen."""

        drag, self.drag = self.drag, None
        if drag and drag.get("rearm") and self.content is not None:
            self.hide_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                max(self.content.auto_hide_ms, 1000) / 1000, False, lambda _timer: self.hide()
            )
        if not drag or not drag["moved"] or self.anchor is None or not self.screen_name:
            return
        area, cx, y = self.anchor
        spot = pill_spot(area, (cx - self.width / 2, y), (self.width, HEIGHT))
        save_pill_spot(self.screen_name, spot)

    def reset_position(self, *, forget: bool = True) -> None:
        """Double-click, or Settings' Reset: back to the pill's own place."""

        if forget:
            reset_pill_spots()
        self.anchor = None
        if self.visible:
            self.place(self.width)

    def hide(self) -> None:
        self.drag = None
        self.stop_frames()
        self._unwatch_undo()
        self.started = None
        self.content = None
        self.spoken = ""
        self.partial = ""
        self.words_width = 0.0
        if not self.visible:
            return
        self.visible = False
        self.anchor = None
        self.moved()
        generation = self.generation
        frame = self.panel.frame()

        def disappear(context):
            context.setDuration_(HIDE_S)
            context.setTimingFunction_(_ease_out())
            self.panel.animator().setAlphaValue_(0.0)
            if not self.reduce_motion:
                self.panel.animator().setFrame_display_(
                    NSMakeRect(
                        frame.origin.x,
                        frame.origin.y - SLIDE / 2,
                        frame.size.width,
                        frame.size.height,
                    ),
                    True,
                )

        def done():
            if generation == self.generation and not self.visible:
                self.panel.orderOut_(None)

        NSAnimationContext.runAnimationGroup_completionHandler_(disappear, done)

    # ---- animation frames -------------------------------------------------------------------

    def start_frames(self) -> None:
        """The listening bars are the only thing that moves on its own (not with Reduce Motion)."""

        self.stop_frames()
        interval = 0.25 if self.reduce_motion else FRAME_INTERVAL
        self.frame_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            interval, True, lambda _timer: self.frame()
        )

    def stop_frames(self) -> None:
        if self.frame_timer is not None:
            self.frame_timer.invalidate()
            self.frame_timer = None

    def frame(self) -> None:
        content = self.content
        if content is None or not content.live:
            return
        if not self.reduce_motion:
            self.bars.tick(self.level)
        if content.ring:
            self.ring.tick()
        if content.clock:
            self.update_clock()

    def update_clock(self) -> None:
        content = self.content
        if content is None or not content.clock:
            return
        text = self._quiet_text(content)
        if text == self.quiet.stringValue():
            return
        old_length = len(self.quiet.stringValue())
        self.quiet.setStringValue_(text)
        if len(text) != old_length:  # 9:59 -> 10:00 widens the pill
            self.relayout()
            if self.visible:
                self.place(self.width)


def _glass_class() -> Any:
    """NSGlassEffectView on macOS 26+, else None."""

    try:
        return objc.lookUpClass("NSGlassEffectView")
    except objc.nosuchclass_error:
        return None


def _caret_rect() -> tuple[float, float, float, float] | None:
    """The focused text caret in screen points (bottom-left origin), or None when unknown."""

    try:
        import ApplicationServices as ax

        if not ax.AXIsProcessTrusted():
            return None
        system = ax.AXUIElementCreateSystemWide()
        ax.AXUIElementSetMessagingTimeout(system, 0.15)
        error, focused = ax.AXUIElementCopyAttributeValue(system, "AXFocusedUIElement", None)
        if error or focused is None:
            return None
        error, selection = ax.AXUIElementCopyAttributeValue(focused, "AXSelectedTextRange", None)
        if error or selection is None:
            return None
        error, bounds = ax.AXUIElementCopyParameterizedAttributeValue(
            focused, "AXBoundsForRange", selection, None
        )
        if error or bounds is None:
            return None
        ok, rect = ax.AXValueGetValue(bounds, ax.kAXValueCGRectType, None)
        if not ok:
            return None
        (x, y), (w, h) = rect
        if w <= 0 and h <= 0:  # apps that cannot say where the caret is answer with nothing
            return None
        primary = NSScreen.screens()[0].frame()
        # Accessibility counts y down from the top of the primary screen.
        return (float(x), float(primary.size.height - y - h), float(w), float(h))
    except Exception:
        return None


def _visible_area(screen: Any) -> tuple[float, float, float, float]:
    visible = screen.visibleFrame()
    return (
        float(visible.origin.x),
        float(visible.origin.y),
        float(visible.size.width),
        float(visible.size.height),
    )


def _screen_name(screen: Any) -> str:
    """A name for a screen that outlives a change of resolution: its name, and its serial
    number where it has one, so two monitors of the same model are told apart."""

    name, display = "", None
    with suppress(Exception):
        name = str(screen.localizedName() or "")
    with suppress(Exception):
        display = int(screen.deviceDescription()["NSScreenNumber"])
    serial = 0
    if display is not None:
        try:
            serial = int(Quartz.CGDisplaySerialNumber(display))
        except Exception:
            serial = 0
    if name:
        return f"{name} #{serial}" if serial else name
    return f"display-{display}" if display is not None else ""


def _screen_area_at(point: tuple[float, float]) -> tuple[str, tuple[float, float, float, float]]:
    """The screen under a point in screen coordinates, by name, and its visible area."""

    screens = NSScreen.screens() or []
    screen = next(
        (s for s in screens if NSPointInRect(point, s.frame())),
        NSScreen.mainScreen() or screens[0],
    )
    return _screen_name(screen), _visible_area(screen)


def _target_screen(caret: tuple[float, float, float, float] | None = None) -> NSScreen:
    """The screen with the text field, else the one under the pointer."""

    point = (caret[0], caret[1]) if caret is not None else NSEvent.mouseLocation()
    for screen in NSScreen.screens() or []:
        if NSPointInRect(point, screen.frame()):
            return screen
    return NSScreen.mainScreen() or NSScreen.screens()[0]


def run_overlay(state_queue: Any, action_queue: Any) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    controller = OverlayController(action_queue)
    # In the pill's place, each made for the first one: a coding agent's question, an earlier
    # dictation stepped back to, and what is read aloud.
    cards: dict[str, Any] = {}
    chips: list[Any] = []  # what is copied while talking, above the pill: made for the first copy

    def show_copies(items: list[dict[str, Any]]) -> None:
        if not chips:
            if not items:
                return
            from .macos_copies import CopyChips

            chips.append(CopyChips(action_queue))
            controller.moved = lambda: chips[0].follow(controller)
        chips[0].show(items, controller)

    def show(state: dict[str, Any]) -> None:
        reads = state.get("kind") == reader_card.KIND and state.get("status") != "hidden"
        content = None if reads else card_content(state) or recall_content(state)
        wanted = state["kind"] if reads or content is not None else ""
        for kind, card in cards.items():
            if kind != wanted:
                card.hide()
        if not wanted:
            controller.show(state)
            return
        if wanted not in cards:
            if wanted == "question":
                from .macos_question import QuestionCard as Card
            elif reads:
                from .macos_reader import ReaderCard as Card
            else:
                from .macos_recall import RecallCard as Card
            cards[wanted] = Card(action_queue)
        controller.hide()
        if content is None:  # what is read aloud: it says itself
            cards[wanted].show(state)
            return
        cards[wanted].show(content)
        controller._announce(content.spoken)

    def poll(_timer) -> None:
        while True:
            try:
                item = state_queue.get_nowait()
            except queue.Empty:
                if service_gone():
                    app.terminate_(None)
                return
            except (EOFError, OSError):
                app.terminate_(None)
                return
            if item == _STOP:
                app.terminate_(None)
                return
            level = level_update(item)
            if level is not None:  # the microphone, measured: moves the bars, nothing else
                controller.level = level
                continue
            left = ring_update(item)
            if left is not None:  # moves the ring round the microphone, nothing else
                controller.ring.motion.take(left, time.monotonic())
                continue
            if pill_reset_update(item):  # Settings' Reset: the spots are already forgotten
                controller.reset_position(forget=False)
                continue
            word = reader_card.word_update(item)
            if word is not None:  # the word being read aloud
                if player := cards.get(reader_card.KIND):
                    player.follow(word)
                continue
            copies = copies_update(item)
            if copies is not None:
                show_copies(copies)
                continue
            words = partial_update(item)
            if words is not None:  # the words so far: the listening pill's label, nothing else
                controller.show_words(words)
                continue
            show(item if isinstance(item, dict) else _normalise_state(item))

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.05, True, poll)
    app.run()
