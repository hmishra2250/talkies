"""Native macOS status overlay: a compact dark pill at the bottom centre of the screen.

Runs in its own spawned process (see overlay.py). It uses a non-activating NSPanel, so showing
it, or clicking Cancel, never takes keyboard focus from the app the user is dictating into, and
the accessory activation policy keeps it out of the Dock and the app switcher.

Design (docs/design.md, "Recording pill"): HUD vibrancy under an ink tint, a live waveform in
Aqua Splash while listening, a travelling wave while transcribing, and an SF Symbol for the
result. The waveform is an activity indicator, not a level meter: the state contract has no
audio level.
"""

from __future__ import annotations

import math
import queue
import random
import time
from typing import Any

import objc
import Quartz  # noqa: F401 - registers CGColorRef so NSColor.CGColor() bridges to layers
from AppKit import (
    NSAnimationContext,
    NSAppearance,
    NSAppearanceNameDarkAqua,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSButton,
    NSColor,
    NSEvent,
    NSFont,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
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
from Foundation import NSObject

from .overlay import _STOP, _normalise_state

# Palette (docs/design.md). The pill is always dark, whatever the system appearance, so it reads
# on any window behind it.
AQUA_SPLASH = "#85CED1"  # PANTONE 14-4812, Color of the Year 2027
CLOUD_DANCER = "#F0EEE9"  # PANTONE 11-4201, Color of the Year 2026: the pill's soft white
ABYSS = "#0E1B1E"
CORAL = "#FF8A80"

HEIGHT = 40
RADIUS = HEIGHT / 2
PAD_LEFT = 14
PAD_RIGHT_PLAIN = 18
PAD_RIGHT_CANCEL = 9
INDICATOR_W = 26
GAP = 9
CANCEL = 22
MIN_WIDTH = 132
BOTTOM_OFFSET = 64
SLIDE = 10

WAVE_BARS = 5
WAVE_BAR_W = 3.0
WAVE_GAP = 2.5
WAVE_MAX_H = 18.0
WAVE_MIN_H = 3.0
WAVE_ENVELOPE = (0.55, 0.82, 1.0, 0.82, 0.55)
FRAME_INTERVAL = 1 / 30


def _colour(hex_value: str, alpha: float = 1.0) -> NSColor:
    value = hex_value.lstrip("#")
    red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, alpha)


def _reduce_motion() -> bool:
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        return False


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


def _result_style(state: dict[str, Any]) -> tuple[str, str, float]:
    """SF Symbol, colour and alpha for a finished state."""

    status = state["status"]
    message = state["message"].casefold()
    if status == "cancelled":
        return "xmark.circle.fill", CLOUD_DANCER, 0.55
    if "fail" in message or "error" in message or status in {"error", "failed"}:
        return "exclamationmark.triangle.fill", CORAL, 1.0
    if "no speech" in message or "no audio" in state["detail"].casefold() or "ended" in message:
        return "mic.slash.fill", CLOUD_DANCER, 0.55
    return "checkmark.circle.fill", AQUA_SPLASH, 1.0


class _WaveView(NSView):
    """Five rounded bars: speech-like while listening, a calm travelling wave while working."""

    def initWithFrame_(self, frame):  # noqa: N802 - Objective-C selector
        self = objc.super(_WaveView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.mode = "idle"
        self.levels = [0.2] * WAVE_BARS
        self.targets = [0.2] * WAVE_BARS
        self.next_target_at = 0.0
        self.started = time.monotonic()
        self.reduce_motion = False
        return self

    def isFlipped(self):  # noqa: N802
        return False

    def setMode_(self, mode):  # noqa: N802
        if mode != self.mode:
            self.started = time.monotonic()
        self.mode = mode
        self.setNeedsDisplay_(True)

    def tick(self) -> None:
        now = time.monotonic()
        if self.reduce_motion:
            pattern = (0.45, 0.75, 1.0, 0.75, 0.45) if self.mode == "listening" else (0.35,) * 5
            self.levels = list(pattern)
        elif self.mode == "listening":
            if now >= self.next_target_at:
                self.targets = [
                    WAVE_ENVELOPE[i] * random.uniform(0.25, 1.0) for i in range(WAVE_BARS)
                ]
                self.next_target_at = now + random.uniform(0.09, 0.16)
            self.levels = [
                level + (target - level) * 0.32
                for level, target in zip(self.levels, self.targets, strict=True)
            ]
        else:
            phase = (now - self.started) * 2 * math.pi * 0.9
            self.levels = [
                0.3 + 0.32 * (0.5 + 0.5 * math.sin(phase - i * 0.9)) for i in range(WAVE_BARS)
            ]
        self.setNeedsDisplay_(True)

    def drawRect_(self, _rect):  # noqa: N802
        bounds = self.bounds()
        total = WAVE_BARS * WAVE_BAR_W + (WAVE_BARS - 1) * WAVE_GAP
        x = (bounds.size.width - total) / 2
        alpha = 1.0 if self.mode == "listening" else 0.75
        _colour(AQUA_SPLASH, alpha).setFill()
        for level in self.levels:
            height = WAVE_MIN_H + (WAVE_MAX_H - WAVE_MIN_H) * max(0.0, min(level, 1.0))
            y = (bounds.size.height - height) / 2
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(x, y, WAVE_BAR_W, height), WAVE_BAR_W / 2, WAVE_BAR_W / 2
            ).fill()
            x += WAVE_BAR_W + WAVE_GAP


class _CancelButton(NSButton):
    def acceptsFirstMouse_(self, _event):  # noqa: N802 - click works without activating
        return True


class _CancelTarget(NSObject):
    def initWithQueue_(self, action_queue: Any):  # noqa: N802 - Objective-C selector
        self = objc.super(_CancelTarget, self).init()
        if self is None:
            return None
        self.action_queue = action_queue
        return self

    def cancel_(self, _sender) -> None:
        self.action_queue.put("cancel")


def _label(font: NSFont, colour: NSColor) -> NSTextField:
    field = NSTextField.labelWithString_("")
    field.setFont_(font)
    field.setTextColor_(colour)
    field.setLineBreakMode_(4)  # NSLineBreakByTruncatingTail
    return field


class OverlayController:
    """Builds the pill and applies normalised overlay states to it (main thread only)."""

    def __init__(self, action_queue: Any) -> None:
        self.reduce_motion = _reduce_motion()
        self.visible = False
        self.status = "hidden"
        self.recording_started: float | None = None
        self.hide_timer: Any = None
        self.frame_timer: Any = None
        self.generation = 0

        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 200, HEIGHT),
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

        blur = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, 200, HEIGHT))
        blur.setMaterial_(13)  # NSVisualEffectMaterialHUDWindow
        blur.setBlendingMode_(0)  # behind window
        blur.setState_(1)  # always active, even though the panel is never key
        blur.setWantsLayer_(True)
        blur.layer().setCornerRadius_(RADIUS)
        blur.layer().setMasksToBounds_(True)
        blur.setAutoresizesSubviews_(False)
        panel.setContentView_(blur)

        tint = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 200, HEIGHT))
        tint.setWantsLayer_(True)
        tint.layer().setBackgroundColor_(_colour(ABYSS, 0.7).CGColor())
        tint.layer().setCornerRadius_(RADIUS)
        tint.layer().setBorderWidth_(1.0)
        tint.layer().setBorderColor_(_colour(CLOUD_DANCER, 0.10).CGColor())
        self.tint = tint

        self.wave = _WaveView.alloc().initWithFrame_(NSMakeRect(0, 0, INDICATOR_W, HEIGHT))
        self.wave.reduce_motion = self.reduce_motion
        self.result = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, INDICATOR_W, HEIGHT))
        self.result.setWantsLayer_(True)
        self.title = _label(
            NSFont.systemFontOfSize_weight_(13, NSFontWeightSemibold), _colour(CLOUD_DANCER)
        )
        self.detail = _label(
            NSFont.systemFontOfSize_weight_(12, NSFontWeightRegular), _colour(CLOUD_DANCER, 0.6)
        )
        self.clock = _label(
            NSFont.monospacedDigitSystemFontOfSize_weight_(12, NSFontWeightMedium),
            _colour(CLOUD_DANCER, 0.6),
        )

        self.target = _CancelTarget.alloc().initWithQueue_(action_queue)
        cancel = _CancelButton.alloc().initWithFrame_(NSMakeRect(0, 0, CANCEL, CANCEL))
        cancel.setBordered_(False)
        cancel.setTitle_("")
        cancel.setTarget_(self.target)
        cancel.setAction_("cancel:")
        cancel.setToolTip_("Cancel (esc)")
        cancel.setWantsLayer_(True)
        cancel.layer().setCornerRadius_(CANCEL / 2)
        cancel.layer().setBackgroundColor_(_colour(CLOUD_DANCER, 0.14).CGColor())
        xmark = _symbol("xmark", 9, 0.4, _colour(CLOUD_DANCER, 0.9))
        if xmark is not None:
            cancel.setImage_(xmark)
            cancel.setImagePosition_(1)  # NSImageOnly
        else:
            cancel.setTitle_("×")
        cancel.setAccessibilityLabel_("Cancel recording")
        self.cancel = cancel

        for view in (tint, self.wave, self.result, self.title, self.detail, self.clock, cancel):
            blur.addSubview_(view)

    # ---- state ------------------------------------------------------------------------------

    def show(self, state: dict[str, Any]) -> None:
        if self.hide_timer is not None:
            self.hide_timer.invalidate()
            self.hide_timer = None
        status = state["status"]
        if status == "hidden":
            self.status = status
            self.hide()
            return
        if status == "recording" and self.status != "recording":
            self.recording_started = time.monotonic()
        elif status != "recording":
            self.recording_started = None
        self.status = status

        working = status in {"recording", "transcribing"}
        self.wave.setHidden_(not working)
        self.result.setHidden_(working)
        if working:
            self.wave.setMode_("listening" if status == "recording" else "working")
        else:
            name, colour, alpha = _result_style(state)
            inner = _colour(ABYSS) if name.endswith(("circle.fill", "triangle.fill")) else None
            image = _symbol(name, 16, 0.3, _colour(colour, alpha), inner)
            self.result.setImage_(image)

        detail = state["detail"]
        if status == "recording" and detail.casefold() == "dictation":
            detail = ""  # dictation is the default; the timer says enough
        self.title.setStringValue_(state["message"])
        self.detail.setStringValue_(detail)
        self.detail.setHidden_(not detail)
        self.clock.setHidden_(status != "recording")
        self.update_clock()
        self.cancel.setHidden_(not state["show_cancel"])

        width = self.layout(state["show_cancel"])
        self.place(width)
        if working:
            self.start_frames()
        else:
            self.stop_frames()
            self.pop_result()
        if state["auto_hide_ms"] > 0:
            self.hide_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                state["auto_hide_ms"] / 1000, False, lambda _timer: self.hide()
            )

    def layout(self, show_cancel: bool) -> float:
        for field in (self.title, self.detail, self.clock):
            field.sizeToFit()
        x = PAD_LEFT
        self.wave.setFrame_(NSMakeRect(x, 0, INDICATOR_W, HEIGHT))
        self.result.setFrame_(NSMakeRect(x, 0, INDICATOR_W, HEIGHT))
        x += INDICATOR_W + GAP - 2
        for field in (self.title, self.detail, self.clock):
            if field.isHidden():
                continue
            size = field.frame().size
            width = min(size.width, 260)
            field.setFrame_(NSMakeRect(x, (HEIGHT - size.height) / 2, width, size.height))
            x += width + 7
        x -= 7
        if show_cancel:
            x += GAP + 3
            self.cancel.setFrame_(NSMakeRect(x, (HEIGHT - CANCEL) / 2, CANCEL, CANCEL))
            x += CANCEL + PAD_RIGHT_CANCEL
        else:
            x += PAD_RIGHT_PLAIN
        width = max(MIN_WIDTH, round(x))
        if width > x and show_cancel:
            self.cancel.setFrame_(
                NSMakeRect(width - PAD_RIGHT_CANCEL - CANCEL, (HEIGHT - CANCEL) / 2, CANCEL, CANCEL)
            )
        self.tint.setFrame_(NSMakeRect(0, 0, width, HEIGHT))
        return width

    def place(self, width: float) -> None:
        visible = _target_screen().visibleFrame()
        x = round(visible.origin.x + (visible.size.width - width) / 2)
        y = round(visible.origin.y + BOTTOM_OFFSET)
        final = NSMakeRect(x, y, width, HEIGHT)
        self.generation += 1
        if not self.visible:
            self.visible = True
            start_y = y if self.reduce_motion else y - SLIDE
            self.panel.setFrame_display_(NSMakeRect(x, start_y, width, HEIGHT), True)
            self.panel.orderFrontRegardless()
            self.panel.invalidateShadow()

            def appear(context):
                context.setDuration_(0.22)
                context.setTimingFunction_(_ease_out())
                self.panel.animator().setAlphaValue_(1.0)
                self.panel.animator().setFrame_display_(final, True)

            NSAnimationContext.runAnimationGroup_completionHandler_(appear, None)
            return
        if self.reduce_motion:
            self.panel.setFrame_display_(final, True)
        else:

            def resize(context):
                context.setDuration_(0.2)
                context.setTimingFunction_(_ease_out())
                self.panel.animator().setFrame_display_(final, True)
                self.panel.animator().setAlphaValue_(1.0)

            NSAnimationContext.runAnimationGroup_completionHandler_(resize, None)
        self.panel.invalidateShadow()

    def hide(self) -> None:
        self.stop_frames()
        if not self.visible:
            return
        self.visible = False
        generation = self.generation
        frame = self.panel.frame()

        def disappear(context):
            context.setDuration_(0.2)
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

    def pop_result(self) -> None:
        if self.reduce_motion:
            return
        layer = self.result.layer()
        if layer is None:
            return
        from Quartz import CABasicAnimation

        bounds = self.result.bounds()
        layer.setAnchorPoint_((0.5, 0.5))
        layer.setPosition_(
            (self.result.frame().origin.x + bounds.size.width / 2, bounds.size.height / 2)
        )
        pop = CABasicAnimation.animationWithKeyPath_("transform.scale")
        pop.setFromValue_(0.6)
        pop.setToValue_(1.0)
        pop.setDuration_(0.28)
        pop.setTimingFunction_(_ease_out())
        layer.addAnimation_forKey_(pop, "pop")

    # ---- animation frames -------------------------------------------------------------------

    def start_frames(self) -> None:
        if self.frame_timer is not None:
            return
        self.frame_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            FRAME_INTERVAL, True, lambda _timer: self.frame()
        )

    def stop_frames(self) -> None:
        if self.frame_timer is not None:
            self.frame_timer.invalidate()
            self.frame_timer = None

    def frame(self) -> None:
        self.wave.tick()
        self.update_clock()

    def update_clock(self) -> None:
        if self.recording_started is None:
            self.clock.setStringValue_("0:00")
            return
        elapsed = int(time.monotonic() - self.recording_started)
        text = f"{elapsed // 60}:{elapsed % 60:02d}"
        if text != self.clock.stringValue():
            self.clock.setStringValue_(text)


def _ease_out():
    from Quartz import CAMediaTimingFunction

    return CAMediaTimingFunction.functionWithControlPoints____(0.2, 0.8, 0.2, 1.0)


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
            controller.show(_normalise_state(item))

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.05, True, poll)
    app.run()
