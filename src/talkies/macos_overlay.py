"""Native macOS status overlay.

Runs in its own spawned process (see overlay.py). It uses a non-activating NSPanel, so showing
it, or clicking Cancel, never takes keyboard focus from the app the user is dictating into, and
the accessory activation policy keeps it out of the Dock and the app switcher.
"""

from __future__ import annotations

import queue
from typing import Any

import objc
import Quartz  # noqa: F401 - registers CGColorRef so NSColor.CGColor() bridges to layers
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSFont,
    NSMakeRect,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSTextField,
    NSTimer,
    NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSObject

from .overlay import _STOP, _normalise_state, _status_colour

_PAD_X = 14
_PAD_Y = 10
_DOT = 10
_GAP = 10


def _colour(hex_value: str) -> NSColor:
    value = hex_value.lstrip("#")
    red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, 1.0)


class _CancelTarget(NSObject):
    def initWithQueue_(self, action_queue: Any):  # noqa: N802 - Objective-C selector
        self = objc.super(_CancelTarget, self).init()
        if self is None:
            return None
        self.action_queue = action_queue
        return self

    def cancel_(self, _sender) -> None:
        self.action_queue.put("cancel")


def _label(font: NSFont, colour: str) -> NSTextField:
    field = NSTextField.labelWithString_("")
    field.setFont_(font)
    field.setTextColor_(_colour(colour))
    return field


def run_overlay(state_queue: Any, action_queue: Any) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 240, 52),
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
    panel.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces
        | NSWindowCollectionBehaviorStationary
        | NSWindowCollectionBehaviorFullScreenAuxiliary
    )

    content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 240, 52))
    content.setWantsLayer_(True)
    content.layer().setBackgroundColor_(_colour("#171717").CGColor())
    content.layer().setCornerRadius_(12)
    panel.setContentView_(content)

    dot = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, _DOT, _DOT))
    dot.setWantsLayer_(True)
    dot.layer().setCornerRadius_(_DOT / 2)
    title = _label(NSFont.boldSystemFontOfSize_(13), "#f6f6f6")
    detail = _label(NSFont.systemFontOfSize_(11), "#b7b7b7")
    target = _CancelTarget.alloc().initWithQueue_(action_queue)
    cancel = NSButton.buttonWithTitle_target_action_("Cancel", target, "cancel:")
    for view in (dot, title, detail, cancel):
        content.addSubview_(view)

    timers: dict[str, Any] = {"hide": None}

    def hide(_timer=None) -> None:
        timers["hide"] = None
        panel.orderOut_(None)

    def show(state: dict[str, Any]) -> None:
        if timers["hide"] is not None:
            timers["hide"].invalidate()
            timers["hide"] = None
        if state["status"] == "hidden":
            panel.orderOut_(None)
            return
        title.setStringValue_(state["message"])
        detail.setStringValue_(state["detail"])
        dot.layer().setBackgroundColor_(_colour(_status_colour(state["status"])).CGColor())
        title.sizeToFit()
        detail.sizeToFit()
        text_width = max(title.frame().size.width, detail.frame().size.width)
        title_height = title.frame().size.height
        detail_height = detail.frame().size.height if state["detail"] else 0
        cancel.setHidden_(not state["show_cancel"])
        cancel_size = cancel.fittingSize()
        cancel_width = cancel_size.width + _GAP + 2 if state["show_cancel"] else 0
        height = max(title_height + detail_height, cancel_size.height) + 2 * _PAD_Y
        width = _PAD_X + _DOT + _GAP + text_width + cancel_width + _PAD_X

        text_top = height - _PAD_Y
        title.setFrameOrigin_((_PAD_X + _DOT + _GAP, text_top - title_height))
        detail.setFrameOrigin_((_PAD_X + _DOT + _GAP, text_top - title_height - detail_height))
        detail.setHidden_(not state["detail"])
        dot.setFrameOrigin_((_PAD_X, text_top - title_height / 2 - _DOT / 2))
        cancel.setFrameOrigin_(
            (width - _PAD_X - cancel_size.width, (height - cancel_size.height) / 2)
        )

        screen = NSScreen.mainScreen() or NSScreen.screens()[0]
        visible = screen.visibleFrame()
        x = visible.origin.x + (visible.size.width - width) / 2
        y = visible.origin.y + 72
        panel.setFrame_display_(NSMakeRect(x, y, width, height), True)
        panel.orderFrontRegardless()
        if state["auto_hide_ms"] > 0:
            timers["hide"] = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                state["auto_hide_ms"] / 1000, False, hide
            )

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
            show(_normalise_state(item))

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.08, True, poll)
    app.run()
