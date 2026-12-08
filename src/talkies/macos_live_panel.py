"""The live panel (macOS): the Meeting page's compact view, floating over the call.

The menu bar app (macos_app) opens it from "Show Live Panel", from Control+Command+L (which the
daemon's key listener hears and passes on), and when a meeting starts if Settings says so. It is
a non-activating NSPanel at the floating level that joins every Space, a call's full-screen one
included: it stays in front of Zoom without taking focus from it, until a click in it (to type a
question) makes it the key window. It can be moved and resized, and opens where it was left.

The page is the dashboard's own (app.js, page "live" with ?compact=1): the end of the live
transcript with the speakers' names, following the newest line, and the meeting's chat under it,
the same thread and the same rules as on the Meeting page. Under the page, glass as the pill has
it: Liquid Glass on macOS 26, else the popover material; the page lays a light wash over it so
the words read over a moving video.

It lives in the menu bar app's process rather than in the SwiftUI window (native/window.swift):
that app is an accessory (no Dock icon, no app switcher), which is what lets a panel show over
another app's full-screen Space, and the menu's check mark knows at once whether it is open.
AppKit and WebKit are imported only in panel_class(), so importing this module needs no PyObjC.
"""

from __future__ import annotations

import logging
from typing import Any

from .macos_app import (
    _PLACEHOLDER_HTML,
    LIVE_PANEL_METRICS,
    USER_AGENT_APP_NAME,
    is_local_url,
    live_panel_frame_path,
    live_panel_rect,
    live_panel_url,
    load_window_frame,
    opens_outside,
    save_window_frame,
)

LOG = logging.getLogger("talkies.app")

GLASS_CORNER_RADIUS = 16
# Command+key in the panel: the action sent to the page (the responder chain), as the Edit menu.
EDIT_KEYS = {
    "c": "copy:",
    "x": "cut:",
    "v": "paste:",
    "a": "selectAll:",
    "z": "undo:",
    "w": "performClose:",
}


def live_panel_target(
    loaded: str | None, url: str | None, ok: bool, token: str | None
) -> str | None:
    """What the live panel loads next: its page's address, "placeholder" while Talkies starts,
    or None to keep what it shows.

    ``loaded`` is what it shows now (None before the first load, or after one failed); ``url``
    the dashboard's address from the last good status, ``ok`` whether the latest status answered.
    A page already shown stays through a status that comes late (the daemon busy saving a long
    meeting), and is loaded again once its address or key changes (the daemon restarted).
    """

    if not url or (loaded in (None, "placeholder") and not ok):
        return None if loaded == "placeholder" else "placeholder"
    target = live_panel_url(url, token)
    return None if target == loaded else target


_PANEL_CLASS: Any = None


def panel_class() -> Any:
    """The panel's class (an NSObject subclass), defined once, on first use."""

    global _PANEL_CLASS
    if _PANEL_CLASS is None:
        _PANEL_CLASS = _define()
    return _PANEL_CLASS


def _define() -> Any:  # noqa: C901 - the AppKit glue in one place, as in macos_app
    import objc
    from AppKit import (
        NSApplication,
        NSBackingStoreBuffered,
        NSColor,
        NSEventModifierFlagCommand,
        NSEventModifierFlagDeviceIndependentFlagsMask,
        NSEventModifierFlagShift,
        NSFloatingWindowLevel,
        NSMakeRect,
        NSPanel,
        NSScreen,
        NSView,
        NSVisualEffectView,
        NSWindowAbove,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowStyleMaskClosable,
        NSWindowStyleMaskFullSizeContentView,
        NSWindowStyleMaskNonactivatingPanel,
        NSWindowStyleMaskResizable,
        NSWindowStyleMaskTitled,
        NSWindowTabbingModeDisallowed,
        NSWindowTitleHidden,
        NSWorkspace,
    )
    from Foundation import NSURL, NSObject, NSURLRequest
    from WebKit import WKWebView, WKWebViewConfiguration

    wk_allow, wk_cancel = 1, 0  # WKNavigationActionPolicyAllow / Cancel
    wk_link_activated = 0  # WKNavigationTypeLinkActivated: the user clicked a link
    sizable, min_y_margin = 18, 8  # NSAutoresizingMaskOptions
    miniaturize_button, zoom_button = 1, 2  # NSWindowButton: a panel only closes

    def open_url(url: str) -> None:
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))

    class TalkiesFloatingPanel(NSPanel):
        """The panel itself. Its editing keys go straight to the page (the text selected in the
        transcript or a chat answer, the question being typed), and ⌘W closes it, whether or not
        Talkies is the active app: the call stays in front while the panel has the keys."""

        def performKeyEquivalent_(self, event):  # noqa: N802
            flags = event.modifierFlags() & NSEventModifierFlagDeviceIndependentFlagsMask
            key = str(event.charactersIgnoringModifiers() or "").lower()
            action = None
            if flags == NSEventModifierFlagCommand:
                action = EDIT_KEYS.get(key)
            elif flags == NSEventModifierFlagCommand | NSEventModifierFlagShift and key == "z":
                action = "redo:"
            if action == "performClose:":
                self.performClose_(None)
                return True
            if action and NSApplication.sharedApplication().sendAction_to_from_(action, None, self):
                return True
            return objc.super(TalkiesFloatingPanel, self).performKeyEquivalent_(event)

    class TalkiesPanelStrip(NSView):
        """A transparent strip over the page's top 28 points that moves the panel."""

        def mouseDownCanMoveWindow(self):  # noqa: N802
            return True

        def mouseDown_(self, event):  # noqa: N802
            window = self.window()
            if window is not None:
                window.performWindowDragWithEvent_(event)

    # The panel's window and web view delegate. No protocols= declaration, as for the window's
    # (macos_app): the informal WebKit metadata carries the decision handler's block signature.
    class TalkiesLivePanel(NSObject):
        def init(self):
            self = objc.super(TalkiesLivePanel, self).init()
            if self is None:
                return None
            self.panel = None
            self.web = None
            self.loaded = None  # the address shown, "placeholder", or None to load again
            return self

        @objc.python_method
        def visible(self) -> bool:
            return self.panel is not None and bool(self.panel.isVisible())

        @objc.python_method
        def show(self, url: str | None, ok: bool, token: str | None) -> None:
            if self.panel is None:
                self.create()
            self.refresh(url, ok, token)
            # In front of every app without activating Talkies: the call keeps the focus.
            self.panel.orderFrontRegardless()

        @objc.python_method
        def hide(self) -> None:
            if self.panel is not None:
                self.panel.close()

        @objc.python_method
        def refresh(self, url: str | None, ok: bool, token: str | None) -> None:
            """Load the page, or load it again, when what it should show has changed."""

            target = live_panel_target(self.loaded, url, ok, token)
            if target is None or self.web is None:
                return
            self.loaded = target
            if target == "placeholder":
                html = _PLACEHOLDER_HTML.replace("{message}", "Talkies is starting…")
                self.web.loadHTMLString_baseURL_(html, None)
            else:
                self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(target)))

        @objc.python_method
        def save(self) -> None:
            if self.panel is not None:
                save_window_frame(self.panel.stringWithSavedFrame(), live_panel_frame_path())

        @objc.python_method
        def create(self) -> None:
            style = (
                NSWindowStyleMaskTitled
                | NSWindowStyleMaskClosable
                | NSWindowStyleMaskResizable
                | NSWindowStyleMaskFullSizeContentView
                | NSWindowStyleMaskNonactivatingPanel
            )
            screen = NSScreen.mainScreen()
            area = screen.visibleFrame() if screen is not None else NSMakeRect(0, 0, 1440, 900)
            rect = live_panel_rect(
                (area.origin.x, area.origin.y, area.size.width, area.size.height)
            )
            panel = TalkiesFloatingPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(*rect), style, NSBackingStoreBuffered, False
            )
            panel.setTitle_("Talkies Live")
            panel.setTitleVisibility_(NSWindowTitleHidden)
            panel.setTitlebarAppearsTransparent_(True)
            panel.setTabbingMode_(NSWindowTabbingModeDisallowed)
            panel.setContentMinSize_(LIVE_PANEL_METRICS["min_size"])
            panel.setFloatingPanel_(True)
            panel.setLevel_(NSFloatingWindowLevel)
            # Every Space, and beside a full-screen app (Zoom, Teams) where macOS allows it.
            panel.setCollectionBehavior_(
                NSWindowCollectionBehaviorCanJoinAllSpaces
                | NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            panel.setHidesOnDeactivate_(False)  # Talkies is hardly ever the active app
            panel.setReleasedWhenClosed_(False)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(NSColor.clearColor())
            for button in (miniaturize_button, zoom_button):
                control = panel.standardWindowButton_(button)
                if control is not None:
                    control.setHidden_(True)
            panel.setDelegate_(self)
            # Our own state file, as for the window (macos_app.save_window_frame).
            saved = load_window_frame(live_panel_frame_path())
            if saved:
                panel.setFrameFromString_(saved)

            container = NSView.alloc().initWithFrame_(panel.contentView().bounds())
            container.setAutoresizingMask_(sizable)
            panel.setContentView_(container)
            bounds = container.bounds()
            glass = None
            try:
                glass_class = objc.lookUpClass("NSGlassEffectView")
            except objc.nosuchclass_error:
                glass_class = None
            if glass_class is not None:
                try:  # macOS 26+: regular Liquid Glass, no tint
                    glass = glass_class.alloc().initWithFrame_(bounds)
                    glass.setStyle_(0)  # NSGlassEffectViewStyleRegular
                    glass.setCornerRadius_(GLASS_CORNER_RADIUS)
                except Exception:
                    LOG.exception("No Liquid Glass for the live panel: the material stands in")
                    glass = None
            if glass is None:
                glass = NSVisualEffectView.alloc().initWithFrame_(bounds)
                glass.setMaterial_(6)  # NSVisualEffectMaterialPopover: follows light and dark
                glass.setBlendingMode_(0)  # behind the window
                glass.setState_(1)  # always active: the panel is seldom the key window
                glass.setWantsLayer_(True)
                glass.layer().setCornerRadius_(GLASS_CORNER_RADIUS)
                glass.layer().setMasksToBounds_(True)
            glass.setAutoresizingMask_(sizable)
            container.addSubview_(glass)

            config = WKWebViewConfiguration.alloc().init()
            config.setApplicationNameForUserAgent_(USER_AGENT_APP_NAME)
            web = WKWebView.alloc().initWithFrame_configuration_(bounds, config)
            web.setAutoresizingMask_(sizable)
            # Transparent over the glass, before and after the page paints.
            web.setValue_forKey_(False, "drawsBackground")
            if web.respondsToSelector_(b"setUnderPageBackgroundColor:"):
                web.setUnderPageBackgroundColor_(NSColor.clearColor())
            web.setNavigationDelegate_(self)
            web.setUIDelegate_(self)
            container.addSubview_(web)

            strip = LIVE_PANEL_METRICS["drag_strip_height"]
            drag = TalkiesPanelStrip.alloc().initWithFrame_(
                NSMakeRect(0, bounds.size.height - strip, bounds.size.width, strip)
            )
            drag.setAutoresizingMask_(2 | min_y_margin)  # full width, pinned to the top
            container.addSubview_positioned_relativeTo_(drag, NSWindowAbove, web)
            self.panel = panel
            self.web = web
            LOG.info(
                "Live panel created: %s, %s",
                tuple(int(v) for v in panel.frame().size),
                "Liquid Glass" if glass_class is not None else "popover material",
            )

        # NSWindowDelegate: where it was put and how big, for next time.

        def windowWillClose_(self, _note):  # noqa: N802
            self.save()

        def windowDidMove_(self, _note):  # noqa: N802
            self.save()

        def windowDidEndLiveResize_(self, _note):  # noqa: N802
            self.save()

        # WKNavigationDelegate / WKUIDelegate: the dashboard only, as in the window.

        def webView_decidePolicyForNavigationAction_decisionHandler_(  # noqa: N802
            self, _webview, action, handler
        ):
            url = action.request().URL()
            target = url.absoluteString() if url is not None else None
            if is_local_url(target):
                handler(wk_allow)
                return
            try:
                if action.navigationType() == wk_link_activated and opens_outside(target):
                    open_url(target)
            finally:
                handler(wk_cancel)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(  # noqa: N802
            self, _webview, _config, action, _features
        ):
            url = action.request().URL()
            target = url.absoluteString() if url is not None else None
            if action.navigationType() == wk_link_activated and opens_outside(target):
                open_url(target)
            return None

        def webView_didFailProvisionalNavigation_withError_(  # noqa: N802
            self, _webview, _navigation, _error
        ):
            # Usually the daemon restarting: loaded again from the menu bar app's next tick.
            self.loaded = None

        def webViewWebContentProcessDidTerminate_(self, _webview):  # noqa: N802
            self.loaded = None

    return TalkiesLivePanel
