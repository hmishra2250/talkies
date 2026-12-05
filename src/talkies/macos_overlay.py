"""Native macOS status overlay: the recording pill at the bottom centre of the screen.

Runs in its own spawned process (see overlay.py). It uses a non-activating NSPanel, so showing
it, or clicking its action button, never takes keyboard focus from the app the user is dictating
into, and the accessory activation policy keeps it out of the Dock and the app switcher.

Design: docs/design-system/index.html (Foundations and the macOS tab). The pill has one fixed
anatomy, ``[indicator 24][label][meta][action 28]``, so every state's label starts at the same
x. Aqua Splash appears only while the microphone is live (the level bars, the hands-free lock and
the glow ring); everything else is Cloud Dancer and mist on dark glass.
"""

from __future__ import annotations

import math
import queue
import random
import time
from dataclasses import dataclass
from typing import Any

import objc
import Quartz
from AppKit import (
    NSAnimationContext,
    NSAppearance,
    NSAppearanceNameDarkAqua,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSEvent,
    NSFont,
    NSFontAttributeName,
    NSFontWeightBold,
    NSFontWeightMedium,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSImage,
    NSImageView,
    NSMakeRect,
    NSPanel,
    NSPointInRect,
    NSScreen,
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
from Foundation import NSObject, NSValue

from .overlay import _STOP, _normalise_state

# ---- tokens (docs/design-system/index.html) -------------------------------------------------

AQUA = "#85CED1"  # Aqua Splash: the microphone is live, and nothing else
CLOUD = "#F0EEE9"  # Cloud Dancer: label text and the done check
GLASS_TINT = "#10181B"  # rgba(16, 24, 27, .74) over the blur
GLASS_ALPHA = 0.74
META = "#AEBCBE"
WORK_GREY = "#C9D3D4"
SHIMMER_BASE = "#9AA9AB"
QUIET = "#8FA0A3"
ERROR = "#FF9B88"
INFO = "#AEBCBE"

HEIGHT = 40.0
RADIUS = HEIGHT / 2
MIN_WIDTH = 188.0
PAD_LEFT = 10.0
PAD_RIGHT_ACTION = 6.0
PAD_RIGHT_PLAIN = 16.0
GAP = 8.0
SLOT = 24.0
BUTTON_H = 28.0
BUTTON_MIN_W = 28.0
BUTTON_PAD = 8.0
LABEL_PT = 14.0
BUTTON_PT = 12.5
LABEL_MAX_W = 300.0
META_MAX_W = 200.0
TEXT_INSET = 2.0  # NSTextField labels draw their text 2 pt in from each side of the frame
MARGIN = 32.0  # transparent room around the capsule for its shadow and the live glow
BOTTOM_OFFSET = 64.0
SLIDE = 6.0

BARS = 5
BAR_W = 2.5
BAR_GAP = 2.0
BAR_MAX_H = 16.0
BAR_MIN = 0.3
LIVE_ENVELOPE = (0.55, 0.82, 1.0, 0.82, 0.55)
LIVE_STILL = (0.45, 0.75, 1.0, 0.75, 0.45)
WORK_HEIGHTS = (0.35, 0.65, 0.95, 0.65, 0.35)

FRAME_INTERVAL = 1 / 30
APPEAR_S = 0.09  # "Ack 90 ms": visible within 100 ms of the key
STATE_S = 0.16
HIDE_S = 0.24
SWEEP_S = 1.2
SWEEP_STAGGER = 0.1
SHIMMER_S = 1.6

KINDS = ("live", "handsfree", "work", "done", "quiet", "error", "info")
LIVE_KINDS = ("live", "handsfree")
_KIND_FROM_STATUS = {
    "recording": "live",
    "transcribing": "work",
    "ready": "info",
    "cancelled": "quiet",
}
_DEFAULT_LABELS = {
    "live": "Listening",
    "handsfree": "Hands-free",
    "work": "Transcribing",
    "done": "Done",
    "quiet": "Cancelled",
    "error": "Something went wrong",
    "info": "Ready",
}
# action -> (SF Symbol or None, text, tooltip)
ACTIONS: dict[str, tuple[str | None, str, str]] = {
    "cancel": ("xmark", "✕", "Cancel (esc)"),
    "stop": ("stop.fill", "■", "Stop"),
    "undo_paste": (None, "⌘Z", "Undo paste"),
    "open_permissions": (None, "Open", "Open System Settings"),
    "record_meeting": (None, "Record", "Record this meeting"),
}


# ---- model (pure, testable without a window) -----------------------------------------------


@dataclass(frozen=True, slots=True)
class PillModel:
    kind: str
    label: str
    meta: str
    action: str
    auto_hide_ms: int
    level: float | None = None

    @property
    def live(self) -> bool:
        return self.kind in LIVE_KINDS


def pill_model(state: dict[str, Any]) -> PillModel | None:
    """The pill's content for a normalised overlay state; None when it should be hidden.

    Reads every key defensively so it works with both the legacy state (status, message, detail,
    show_cancel, auto_hide_ms) and the design-system one (kind, action).
    """

    status = str(state.get("status") or "ready").casefold()
    if status == "hidden":
        return None
    detail = str(state.get("detail") or "")
    kind = str(state.get("kind") or "").casefold()
    if kind not in KINDS:
        kind = _KIND_FROM_STATUS.get(status, "info")
        if kind == "live" and detail.casefold().replace("-", "").replace(" ", "") == "handsfree":
            kind = "handsfree"
    raw_action = state.get("action")
    if raw_action is None:
        show_cancel = state.get("show_cancel", status == "recording")
        action = "cancel" if show_cancel else ""
    else:
        action = str(raw_action) if str(raw_action) in ACTIONS else ""
    level = state.get("level")
    try:
        level = None if level is None else max(0.0, min(float(level), 1.0))
    except (TypeError, ValueError):
        level = None
    try:
        auto_hide_ms = max(0, int(state.get("auto_hide_ms") or 0))
    except (TypeError, ValueError):
        auto_hide_ms = 0
    return PillModel(
        kind=kind,
        label=str(state.get("message") or _DEFAULT_LABELS[kind]),
        # Live states show the pill's own m:ss clock in the meta slot instead of the detail.
        meta="" if kind in LIVE_KINDS else detail,
        action=action,
        auto_hide_ms=auto_hide_ms,
        level=level,
    )


@dataclass(frozen=True, slots=True)
class PillLayout:
    width: float
    slot_x: float
    label_x: float
    label_w: float
    meta_x: float
    action_x: float


def pill_layout(label_w: float, meta_w: float = 0.0, action_w: float = 0.0) -> PillLayout:
    """Capsule geometry for text and button widths (0 means absent).

    The label flexes (CSS ``flex: 1 0 auto``): when the content is narrower than the minimum
    width, the label takes the slack, so meta and action sit at the right.
    """

    label_x = PAD_LEFT + SLOT + GAP
    content = label_x + label_w
    if meta_w:
        content += GAP + meta_w
    content += GAP + action_w + PAD_RIGHT_ACTION if action_w else PAD_RIGHT_PLAIN
    width = float(max(MIN_WIDTH, math.ceil(content)))
    label_w += width - content
    meta_x = label_x + label_w + GAP
    action_x = width - PAD_RIGHT_ACTION - action_w
    return PillLayout(width, PAD_LEFT, label_x, label_w, meta_x, action_x)


def format_elapsed(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


# ---- AppKit helpers -------------------------------------------------------------------------


def _colour(hex_value: str, alpha: float = 1.0) -> NSColor:
    value = hex_value.lstrip("#")
    red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, alpha)


def _cg(hex_value: str, alpha: float = 1.0) -> Any:
    return _colour(hex_value, alpha).CGColor()


def _reduce_motion() -> bool:
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        return False


def _backing_scale() -> float:
    try:
        return float(NSScreen.mainScreen().backingScaleFactor())
    except Exception:
        return 2.0


def _symbol(
    name: str, point_size: float, weight: float, colour: NSColor, inner: NSColor | None = None
) -> NSImage | None:
    """An SF Symbol; with ``inner``, two-layer symbols draw their glyph in it over ``colour``."""

    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    try:
        from AppKit import NSImageSymbolConfiguration

        config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(point_size, weight)
        colours = [inner, colour] if inner is not None else [colour]
        palette = NSImageSymbolConfiguration.configurationWithPaletteColors_(colours)
        combined = config.configurationByApplyingConfiguration_(palette)
        image = image.imageWithSymbolConfiguration_(combined) or image
    except Exception:
        pass  # macOS 11: plain symbol
    return image


def _capsule_path(rect: Any) -> Any:
    (x, y), (w, h) = rect
    radius = min(w, h) / 2
    return Quartz.CGPathCreateWithRoundedRect(((x, y), (w, h)), radius, radius, None)


def _hosting_view(frame: Any, layer: Any) -> NSView:
    """A layer-hosting view: its layer tree is ours to manage."""

    view = NSView.alloc().initWithFrame_(frame)
    view.setLayer_(layer)
    view.setWantsLayer_(True)
    return view


def _label(font: NSFont, colour: NSColor) -> NSTextField:
    field = NSTextField.labelWithString_("")
    field.setFont_(font)
    field.setTextColor_(colour)
    field.setLineBreakMode_(4)  # NSLineBreakByTruncatingTail
    field.setWantsLayer_(True)
    return field


def _text_width(field: NSTextField) -> float:
    return float(field.fittingSize().width) - 2 * TEXT_INSET


def _no_actions() -> None:
    Quartz.CATransaction.begin()
    Quartz.CATransaction.setDisableActions_(True)


def _ease_out() -> Any:
    return Quartz.CAMediaTimingFunction.functionWithControlPoints____(0.2, 0.8, 0.2, 1.0)


# ---- views ----------------------------------------------------------------------------------


class _ActionButton(NSButton):
    def acceptsFirstMouse_(self, _event):  # noqa: N802 - click works without activating
        return True


class _ActionTarget(NSObject):
    """Puts the pill's current action (cancel, stop, undo_paste, ...) on the action queue."""

    def initWithQueue_(self, action_queue: Any):  # noqa: N802 - Objective-C selector
        self = objc.super(_ActionTarget, self).init()
        if self is None:
            return None
        self.action_queue = action_queue
        self.pending = "cancel"
        return self

    def act_(self, _sender) -> None:
        if self.pending:
            self.action_queue.put(self.pending)

    def cancel_(self, _sender) -> None:  # legacy selector
        self.action_queue.put("cancel")


_CancelTarget = _ActionTarget  # the old name


class _Bars:
    """Five rounded bars in the indicator slot: live level bars, or the frozen work bars."""

    def __init__(self, scale: float) -> None:
        self.root = Quartz.CALayer.layer()
        self.root.setFrame_(((0, 0), (SLOT, SLOT)))
        self.root.setContentsScale_(scale)
        self.bars = []
        total = BARS * BAR_W + (BARS - 1) * BAR_GAP
        x = round((SLOT - total) / 2 * 2) / 2
        for _ in range(BARS):
            bar = Quartz.CALayer.layer()
            bar.setContentsScale_(scale)
            bar.setCornerRadius_(BAR_W / 2)
            bar.setFrame_(((x, 0), (BAR_W, BAR_MAX_H)))
            self.root.addSublayer_(bar)
            self.bars.append(bar)
            x += BAR_W + BAR_GAP
        self.levels = list(LIVE_STILL)
        self.targets = list(LIVE_STILL)
        self.next_target_at = 0.0

    def set_colour(self, hex_value: str) -> None:
        colour = _cg(hex_value)
        _no_actions()
        for bar in self.bars:
            bar.setBackgroundColor_(colour)
        Quartz.CATransaction.commit()

    def set_heights(self, fractions: Any) -> None:
        _no_actions()
        for bar, fraction in zip(self.bars, fractions, strict=True):
            height = max(BAR_W, BAR_MAX_H * max(0.0, min(float(fraction), 1.0)))
            height = round(height * 2) / 2
            (x, _), _ = bar.frame()
            bar.setFrame_(((x, (SLOT - height) / 2), (BAR_W, height)))
        Quartz.CATransaction.commit()

    def tick_live(self, level: float | None, reduce_motion: bool) -> None:
        if reduce_motion:
            self.set_heights(LIVE_STILL)
            return
        now = time.monotonic()
        if now >= self.next_target_at:
            if level is None:  # no level in the state: a speech-like activity animation
                spread = [random.uniform(0.25, 1.0) for _ in range(BARS)]
            else:
                spread = [(0.12 + 0.88 * level) * random.uniform(0.75, 1.0) for _ in range(BARS)]
            self.targets = [max(BAR_MIN, LIVE_ENVELOPE[i] * spread[i]) for i in range(BARS)]
            self.next_target_at = now + random.uniform(0.09, 0.16)
        self.levels = [
            level_ + (target - level_) * 0.32
            for level_, target in zip(self.levels, self.targets, strict=True)
        ]
        self.set_heights(self.levels)

    def start_sweep(self) -> None:
        """Work: opacity sweeps left to right (1.2 s loop, 0.1 s stagger)."""

        now = Quartz.CACurrentMediaTime()
        for index, bar in enumerate(self.bars):
            sweep = Quartz.CAKeyframeAnimation.animationWithKeyPath_("opacity")
            sweep.setValues_([0.35, 1.0, 0.35])
            sweep.setKeyTimes_([0.0, 0.5, 1.0])
            sweep.setDuration_(SWEEP_S)
            sweep.setRepeatCount_(float("inf"))
            sweep.setTimingFunction_(
                Quartz.CAMediaTimingFunction.functionWithName_(
                    Quartz.kCAMediaTimingFunctionEaseInEaseOut
                )
            )
            sweep.setBeginTime_(bar.convertTime_fromLayer_(now, None) + index * SWEEP_STAGGER)
            sweep.setFillMode_(Quartz.kCAFillModeBackwards)
            bar.addAnimation_forKey_(sweep, "sweep")

    def stop_sweep(self) -> None:
        for bar in self.bars:
            bar.removeAnimationForKey_("sweep")


class OverlayController:
    """Builds the pill and applies normalised overlay states to it (main thread only)."""

    def __init__(self, action_queue: Any) -> None:
        self.reduce_motion = _reduce_motion()
        self.scale = _backing_scale()
        self.visible = False
        self.model: PillModel | None = None
        self.kind = ""
        self.live_started: float | None = None
        self.hide_timer: Any = None
        self.frame_timer: Any = None
        self.generation = 0
        self.width = MIN_WIDTH
        self.layout_: PillLayout | None = None

        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            self._panel_rect(0, 0, MIN_WIDTH),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)  # the pill draws its own shadow and glow in the margin
        panel.setHidesOnDeactivate_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setMovable_(False)
        panel.setAlphaValue_(0.0)
        panel.setAppearance_(NSAppearance.appearanceNamed_(NSAppearanceNameDarkAqua))
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        panel.setTitle_("Talkies")
        self.panel = panel

        root = NSView.alloc().initWithFrame_(self._panel_rect(0, 0, MIN_WIDTH))
        root.setWantsLayer_(True)
        root.setAutoresizesSubviews_(False)
        panel.setContentView_(root)
        self.root = root

        # The glass goes first: it samples whatever is behind it, and the halo is masked out of
        # the capsule anyway, so the glow never shows (or refracts) through the glass.
        self._build_glass()
        self._build_halo()
        self._build_body(action_queue)

    # ---- construction -----------------------------------------------------------------------

    @staticmethod
    def _panel_rect(x: float, y: float, width: float) -> Any:
        return NSMakeRect(x - MARGIN, y - MARGIN, width + 2 * MARGIN, HEIGHT + 2 * MARGIN)

    def _build_halo(self) -> None:
        """Drop shadow and live glow, masked out of the capsule (CSS box-shadow never shows
        through a translucent element)."""

        halo = Quartz.CALayer.layer()
        self.shadow = Quartz.CALayer.layer()
        self.shadow.setShadowColor_(_cg("#000000"))
        self.shadow.setShadowOpacity_(0.55)
        self.shadow.setShadowRadius_(15)  # CSS 0 12px 30px -10px
        self.shadow.setShadowOffset_((0, -12))
        self.glow = Quartz.CALayer.layer()
        self.glow.setShadowColor_(_cg(AQUA))
        self.glow.setShadowOpacity_(0.38)
        self.glow.setShadowRadius_(11)  # CSS 0 0 22px
        self.glow.setShadowOffset_((0, 0))
        self.ring = Quartz.CALayer.layer()
        self.ring.setBorderColor_(_cg(AQUA, 0.55))
        self.ring.setBorderWidth_(1.0)
        self.ring.setContentsScale_(self.scale)
        self.halo_mask = Quartz.CAShapeLayer.layer()
        self.halo_mask.setFillRule_(Quartz.kCAFillRuleEvenOdd)
        self.halo_mask.setContentsScale_(self.scale)
        for layer in (self.shadow, self.glow, self.ring):
            halo.addSublayer_(layer)
        halo.setMask_(self.halo_mask)
        self.halo_view = _hosting_view(self._panel_rect(MARGIN, MARGIN, MIN_WIDTH), halo)
        self.root.addSubview_(self.halo_view)

    def _build_glass(self) -> None:
        frame = NSMakeRect(MARGIN, MARGIN, MIN_WIDTH, HEIGHT)
        glass = None
        glass_class = _glass_class()
        if glass_class is not None:
            try:  # macOS 26+: Liquid Glass supplies the blur; our tint sits above it
                glass = glass_class.alloc().initWithFrame_(frame)
                glass.setCornerRadius_(RADIUS)
            except Exception:
                glass = None
        if glass is None:
            glass = NSVisualEffectView.alloc().initWithFrame_(frame)
            glass.setMaterial_(13)  # NSVisualEffectMaterialHUDWindow
            glass.setBlendingMode_(0)  # behind window
            glass.setState_(1)  # always active, even though the panel is never key
            glass.setWantsLayer_(True)
            glass.layer().setCornerRadius_(RADIUS)
            glass.layer().setMasksToBounds_(True)
        self.glass = glass
        self.root.addSubview_(glass)

    def _build_body(self, action_queue: Any) -> None:
        body = NSView.alloc().initWithFrame_(NSMakeRect(MARGIN, MARGIN, MIN_WIDTH, HEIGHT))
        body.setWantsLayer_(True)
        body.setAutoresizesSubviews_(False)
        body.layer().setBackgroundColor_(_cg(GLASS_TINT, GLASS_ALPHA))
        body.layer().setCornerRadius_(RADIUS)
        body.layer().setBorderWidth_(0.5)  # hairline inner border
        body.layer().setBorderColor_(_cg("#FFFFFF", 0.2))
        self.body = body
        self.root.addSubview_(body)

        # inset 0 1px 0 rgba(255,255,255,.12): a one-point highlight along the top inner edge
        self.highlight_layer = Quartz.CAShapeLayer.layer()
        self.highlight_layer.setFillRule_(Quartz.kCAFillRuleEvenOdd)
        self.highlight_layer.setFillColor_(_cg("#FFFFFF", 0.12))
        self.highlight_layer.setContentsScale_(self.scale)
        self.highlight_mask = Quartz.CAShapeLayer.layer()
        self.highlight_mask.setContentsScale_(self.scale)
        self.highlight_layer.setMask_(self.highlight_mask)
        self.highlight = _hosting_view(NSMakeRect(0, 0, MIN_WIDTH, HEIGHT), self.highlight_layer)
        body.addSubview_(self.highlight)

        # indicator slot: fixed 24 x 24 so every label starts at the same x
        slot = NSView.alloc().initWithFrame_(NSMakeRect(PAD_LEFT, (HEIGHT - SLOT) / 2, SLOT, SLOT))
        slot.setWantsLayer_(True)
        self.slot = slot
        self.bars = _Bars(self.scale)
        self.bars_view = _hosting_view(NSMakeRect(0, 0, SLOT, SLOT), self.bars.root)
        self.symbol = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, SLOT, SLOT))
        self.symbol.setImageScaling_(2)  # NSImageScaleNone: the symbol's own point size
        self.check = NSView.alloc().initWithFrame_(NSMakeRect(2, 2, 20, 20))
        self.check.setWantsLayer_(True)
        self.check.layer().setBackgroundColor_(_cg(CLOUD, 0.16))
        self.check.layer().setCornerRadius_(10)
        check_mark = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 20, 20))
        check_mark.setImageScaling_(2)
        check_mark.setImage_(_symbol("checkmark", 9.5, NSFontWeightBold, _colour(CLOUD)))
        self.check.addSubview_(check_mark)
        for view in (self.bars_view, self.symbol, self.check):
            slot.addSubview_(view)
        body.addSubview_(slot)

        label_font = NSFont.systemFontOfSize_weight_(LABEL_PT, NSFontWeightSemibold)
        self.label = _label(label_font, _colour(CLOUD))
        # Transcribing shimmer: a white copy of the label, revealed by a moving gradient mask.
        self.shine = _label(label_font, NSColor.whiteColor())
        self.shine_mask = Quartz.CAGradientLayer.layer()
        self.shine_mask.setColors_([_cg("#FFFFFF", 0.0), _cg("#FFFFFF", 1.0), _cg("#FFFFFF", 0.0)])
        self.shine_mask.setLocations_([0.0, 0.5, 1.0])
        self.shine_mask.setStartPoint_((0.0, 0.5))
        self.shine_mask.setEndPoint_((1.0, 0.5))
        self.shine.layer().setMask_(self.shine_mask)
        self.meta = _label(
            NSFont.monospacedDigitSystemFontOfSize_weight_(LABEL_PT, NSFontWeightMedium),
            _colour(META),
        )
        for view in (self.label, self.shine, self.meta):
            body.addSubview_(view)

        self.target = _ActionTarget.alloc().initWithQueue_(action_queue)
        button = _ActionButton.alloc().initWithFrame_(
            NSMakeRect(0, (HEIGHT - BUTTON_H) / 2, BUTTON_MIN_W, BUTTON_H)
        )
        button.setBordered_(False)
        button.setTitle_("")
        button.setTarget_(self.target)
        button.setAction_("act:")
        button.setWantsLayer_(True)
        button.layer().setCornerRadius_(BUTTON_H / 2)
        button.layer().setBackgroundColor_(_cg("#FFFFFF", 0.13))
        self.button = button
        body.addSubview_(button)

    # ---- state ------------------------------------------------------------------------------

    def show(self, state: dict[str, Any]) -> None:
        if self.hide_timer is not None:
            self.hide_timer.invalidate()
            self.hide_timer = None
        model = pill_model(state)
        if model is None:
            self.model = None
            self.kind = ""
            self.hide()
            return
        self.render(model)
        self.place(self.width)
        if model.live and not self.reduce_motion:
            self.start_frames()
        elif model.live:
            self.start_clock_only()
        else:
            self.stop_frames()
        if model.auto_hide_ms > 0:
            self.hide_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                model.auto_hide_ms / 1000, False, lambda _timer: self.hide()
            )

    def render(self, model: PillModel) -> float:
        """Apply a model to the views (no window ordering); returns the capsule width."""

        previous = self.kind
        if model.live and self.live_started is None:
            self.live_started = time.monotonic()
        elif not model.live:
            self.live_started = None
        self.model = model
        self.kind = model.kind

        if model.kind != previous:
            self._apply_indicator(model.kind, animate=bool(previous) and not self.reduce_motion)

        work = model.kind == "work"
        self.label.setStringValue_(model.label)
        self.label.setTextColor_(
            _colour(SHIMMER_BASE) if work and not self.reduce_motion else _colour(CLOUD)
        )
        self.shine.setStringValue_(model.label)
        self.shine.setHidden_(not work or self.reduce_motion)

        self.meta.setStringValue_(self._meta_text(model))
        self.meta.setHidden_(not self.meta.stringValue())

        self._apply_action(model.action)
        self.relayout()
        if work and not self.reduce_motion:
            if model.kind != previous or self.shine_mask.animationForKey_("shine") is None:
                self._start_shimmer()
        else:
            self.shine_mask.removeAnimationForKey_("shine")
        return self.width

    def _meta_text(self, model: PillModel) -> str:
        if model.live:
            started = self.live_started or time.monotonic()
            return format_elapsed(time.monotonic() - started)
        return model.meta

    def _apply_indicator(self, kind: str, *, animate: bool) -> None:
        if animate:
            fade = Quartz.CATransition.animation()
            fade.setType_(Quartz.kCATransitionFade)
            fade.setDuration_(STATE_S)
            self.slot.layer().addAnimation_forKey_(fade, "state")
        self.bars.stop_sweep()
        self.bars_view.setHidden_(kind not in {"live", "work"})
        self.check.setHidden_(kind != "done")
        symbol = {
            "handsfree": ("lock.fill", 13.0, AQUA, None),
            "quiet": ("mic.slash", 13.0, QUIET, None),
            "error": ("exclamationmark.triangle.fill", 13.0, ERROR, "#202024"),
            "info": ("info.circle", 13.0, INFO, None),
        }.get(kind)
        self.symbol.setHidden_(symbol is None)
        if symbol is not None:
            name, size, colour, inner = symbol
            self.symbol.setImage_(
                _symbol(
                    name,
                    size,
                    NSFontWeightSemibold,
                    _colour(colour),
                    _colour(inner) if inner else None,
                )
            )
        if kind == "live":
            self.bars.set_colour(AQUA)
            self.bars.set_heights(LIVE_STILL)
        elif kind == "work":
            self.bars.set_colour(WORK_GREY)
            self.bars.set_heights(WORK_HEIGHTS)
            if not self.reduce_motion:
                self.bars.start_sweep()
        live = kind in LIVE_KINDS
        self.glow.setHidden_(not live)
        self.ring.setHidden_(not live)

    def _apply_action(self, action: str) -> None:
        self.target.pending = action
        self.button.setHidden_(not action)
        if not action:
            return
        symbol_name, text, tooltip = ACTIONS[action]
        image = None
        if symbol_name is not None:
            size = 11.0 if symbol_name == "xmark" else 10.0
            image = _symbol(symbol_name, size, NSFontWeightSemibold, NSColor.whiteColor())
        if image is not None:
            self.button.setImage_(image)
            self.button.setImagePosition_(1)  # NSImageOnly
            self.button.setImageScaling_(2)  # NSImageScaleNone
            self.button.setAttributedTitle_(NSAttributedString.alloc().initWithString_(""))
            width = BUTTON_MIN_W
        else:
            self.button.setImage_(None)
            self.button.setImagePosition_(0)  # NSNoImage
            title = NSAttributedString.alloc().initWithString_attributes_(
                text,
                {
                    NSFontAttributeName: NSFont.systemFontOfSize_weight_(
                        BUTTON_PT, NSFontWeightSemibold
                    ),
                    NSForegroundColorAttributeName: NSColor.whiteColor(),
                },
            )
            self.button.setAttributedTitle_(title)
            width = max(BUTTON_MIN_W, math.ceil(title.size().width + 2 * BUTTON_PAD))
        self.button.setToolTip_(tooltip)
        self.button.setAccessibilityLabel_(tooltip)
        self.button.setFrameSize_((width, BUTTON_H))

    def relayout(self) -> None:
        label_w = min(_text_width(self.label), LABEL_MAX_W)
        meta_w = 0.0 if self.meta.isHidden() else min(_text_width(self.meta), META_MAX_W)
        action_w = 0.0 if self.button.isHidden() else float(self.button.frame().size.width)
        layout = pill_layout(label_w, meta_w, action_w)
        self.layout_ = layout
        self.width = layout.width
        text_h = float(self.label.fittingSize().height)
        text_y = round((HEIGHT - text_h) / 2 * 2) / 2

        def text_frame(x: float, width: float) -> Any:
            return NSMakeRect(x - TEXT_INSET, text_y, width + 2 * TEXT_INSET, text_h)

        self.label.setFrame_(text_frame(layout.label_x, min(label_w, layout.label_w)))
        self.shine.setFrame_(self.label.frame())
        if meta_w:
            self.meta.setFrame_(text_frame(layout.meta_x, meta_w))
        if action_w:
            self.button.setFrameOrigin_((layout.action_x, (HEIGHT - BUTTON_H) / 2))

        capsule = NSMakeRect(MARGIN, MARGIN, layout.width, HEIGHT)
        self.root.setFrame_(self._panel_rect(MARGIN, MARGIN, layout.width))
        self.halo_view.setFrame_(self.root.bounds())
        self.glass.setFrame_(capsule)
        self.body.setFrame_(capsule)
        self.highlight.setFrame_(NSMakeRect(0, 0, layout.width, HEIGHT))
        self._layout_layers(layout.width)

    def _layout_layers(self, width: float) -> None:
        _no_actions()
        bounds = self.root.bounds()
        capsule = ((MARGIN, MARGIN), (width, HEIGHT))
        mask = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddRect(mask, None, bounds)
        Quartz.CGPathAddPath(mask, None, _capsule_path(capsule))
        self.halo_mask.setFrame_(bounds)
        self.halo_mask.setPath_(mask)
        for layer in (self.shadow, self.glow):
            layer.setFrame_(capsule)
        self.shadow.setShadowPath_(_capsule_path(((10, 10), (width - 20, HEIGHT - 20))))
        self.glow.setShadowPath_(_capsule_path(((0, 0), (width, HEIGHT))))
        self.ring.setFrame_(((MARGIN - 1, MARGIN - 1), (width + 2, HEIGHT + 2)))
        self.ring.setCornerRadius_(RADIUS + 1)

        local = ((0, 0), (width, HEIGHT))
        crescent = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddPath(crescent, None, _capsule_path(local))
        Quartz.CGPathAddPath(crescent, None, _capsule_path(((0, -1), (width, HEIGHT))))
        self.highlight_layer.setFrame_(local)
        self.highlight_layer.setPath_(crescent)
        self.highlight_mask.setFrame_(local)
        self.highlight_mask.setPath_(_capsule_path(local))

        label_w = float(self.label.frame().size.width)
        label_h = float(self.label.frame().size.height)
        self.shine_mask.setBounds_(((0, 0), (2 * label_w, label_h)))
        self.shine_mask.setPosition_((label_w / 2, label_h / 2))
        Quartz.CATransaction.commit()

    def _start_shimmer(self) -> None:
        """A highlight crossing the label left to right, 1.6 s loop."""

        label_w = float(self.label.frame().size.width)
        label_h = float(self.label.frame().size.height)
        shine = Quartz.CABasicAnimation.animationWithKeyPath_("position")
        shine.setFromValue_(NSValue.valueWithPoint_((-0.5 * label_w, label_h / 2)))
        shine.setToValue_(NSValue.valueWithPoint_((1.5 * label_w, label_h / 2)))
        shine.setDuration_(SHIMMER_S)
        shine.setRepeatCount_(float("inf"))
        shine.setTimingFunction_(
            Quartz.CAMediaTimingFunction.functionWithName_(Quartz.kCAMediaTimingFunctionLinear)
        )
        self.shine_mask.addAnimation_forKey_(shine, "shine")

    # ---- window -----------------------------------------------------------------------------

    def place(self, width: float) -> None:
        visible = _target_screen().visibleFrame()
        x = round(visible.origin.x + (visible.size.width - width) / 2)
        y = round(visible.origin.y + BOTTOM_OFFSET)
        final = self._panel_rect(x, y, width)
        self.generation += 1
        if not self.visible:
            self.visible = True
            start_y = y if self.reduce_motion else y - SLIDE
            self.panel.setFrame_display_(self._panel_rect(x, start_y, width), True)
            self.panel.orderFrontRegardless()

            def appear(context):
                context.setDuration_(APPEAR_S)
                context.setTimingFunction_(_ease_out())
                self.panel.animator().setAlphaValue_(1.0)
                self.panel.animator().setFrame_display_(final, True)

            NSAnimationContext.runAnimationGroup_completionHandler_(appear, None)
            return
        # Between states the capsule's geometry changes at once (it is centred, so it grows
        # symmetrically); the indicator cross-fades.
        self.panel.setFrame_display_(final, True)
        if self.panel.alphaValue() < 1.0:

            def restore(context):
                context.setDuration_(APPEAR_S)
                self.panel.animator().setAlphaValue_(1.0)

            NSAnimationContext.runAnimationGroup_completionHandler_(restore, None)

    def hide(self) -> None:
        self.stop_frames()
        self.bars.stop_sweep()
        self.shine_mask.removeAnimationForKey_("shine")
        self.live_started = None
        self.kind = ""
        if not self.visible:
            return
        self.visible = False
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
        self.stop_frames()
        self.frame_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            FRAME_INTERVAL, True, lambda _timer: self.frame()
        )

    def start_clock_only(self) -> None:
        self.stop_frames()
        self.bars.set_heights(LIVE_STILL)
        self.frame_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            0.25, True, lambda _timer: self.update_clock()
        )

    def stop_frames(self) -> None:
        if self.frame_timer is not None:
            self.frame_timer.invalidate()
            self.frame_timer = None

    def frame(self) -> None:
        model = self.model
        if model is not None and model.kind == "live":
            self.bars.tick_live(model.level, self.reduce_motion)
        self.update_clock()

    def update_clock(self) -> None:
        if self.model is None or not self.model.live:
            return
        text = self._meta_text(self.model)
        if text == self.meta.stringValue():
            return
        old_length = len(self.meta.stringValue())
        self.meta.setStringValue_(text)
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


def _target_screen() -> NSScreen:
    """The screen under the pointer: where the user is working."""

    mouse = NSEvent.mouseLocation()
    for screen in NSScreen.screens() or []:
        if NSPointInRect(mouse, screen.frame()):
            return screen
    return NSScreen.mainScreen() or NSScreen.screens()[0]


def run_overlay(state_queue: Any, action_queue: Any) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    controller = OverlayController(action_queue)

    def poll(_timer) -> None:
        while True:
            try:
                item = state_queue.get_nowait()
            except queue.Empty:
                return
            except (EOFError, OSError):
                app.terminate_(None)
                return
            if item == _STOP:
                app.terminate_(None)
                return
            state = item if isinstance(item, dict) else _normalise_state(item)
            controller.show(state)

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.05, True, poll)
    app.run()
