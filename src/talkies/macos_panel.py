"""The panel over any app (macOS): what was said last, found, and pasted where the user is.

The daemon hears its key (Control+Command+K unless Settings says otherwise), reads where the
keyboard is, and asks the menu bar app, whose panel this is, to show it (panel.py). It is a
non-activating NSPanel, as the live panel is: it takes the keys while it is up, and the app
underneath stays the active one, so that its field has the keyboard again the moment the panel
goes. It goes with the same key, with Escape, and with a click anywhere else.

The page is the dashboard's own, with ?panel=1 (web/js/panel.js): the palette of the window. While
the panel has a key, the page is loaded as soon as Talkies answers and kept, hidden: opening the
panel is then showing a window that is there. Measured on an M-series Mac, making it takes up to
0.6 s, and keeping it about 40 MB (30 of WebKit's page, 10 of the menu bar app's). Hidden, the page
asks for nothing. Without a key it is made when the menu's item is first chosen.

What the page wants of this process comes as a message: to close, to paste, to open the window.
A paste is asked of the daemon only once the panel has gone, or its own field would get the keys.
AppKit and WebKit are imported only in panel_class(), so importing this module needs no PyObjC.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import Any

from .macos_app import (
    _PLACEHOLDER_HTML,
    USER_AGENT_APP_NAME,
    is_local_url,
    window_url,
)
from .macos_live_panel import EDIT_KEYS

LOG = logging.getLogger("talkies.app")

SIZE = (640, 484)
CORNER_RADIUS = 14  # the palette's in the window (app.css .pal-box)
DOWN = 0.18  # of the screen's height, from its top to the panel's
MARGIN = 16  # the least there is around it, on a small screen
GONE_SECONDS = 0.06  # from the panel's going to the paste: the app's field has the keys by then
MESSAGES = "talkiesPanel"  # the page's window.webkit.messageHandlers

Rect = tuple[float, float, float, float]  # x, y, width, height; AppKit's y is up


def panel_url(base: str, token: str | None) -> str:
    address = window_url(base, token=token)
    address, _, fragment = address.partition("#")
    return f"{address}&panel=1" + (f"#{fragment}" if fragment else "")


def page_to_load(loaded: str | None, url: str | None, ok: bool, token: str | None) -> str | None:
    """What it loads next: its page, "placeholder" while Talkies starts, or None to keep what it
    has. ``loaded``, ``url`` and ``ok`` are as for the live panel (live_panel_target)."""

    if not url or (loaded in (None, "placeholder") and not ok):
        return None if loaded == "placeholder" else "placeholder"
    target = panel_url(url, token)
    return None if target == loaded else target


def panel_rect(visible: Rect) -> Rect:
    """Where it stands on a screen whose free part is ``visible``: in the middle, its top edge
    less than a fifth of the way down, all of it on the screen."""

    x, y, width, height = visible
    wide = min(SIZE[0], max(width - 2 * MARGIN, 0))
    high = min(SIZE[1], max(height - 2 * MARGIN, 0))
    top = max(MARGIN, min(height * DOWN, height - high - MARGIN))
    return (round(x + (width - wide) / 2), round(y + height - top - high), wide, high)


def screen_under(point: tuple[float, float], screens: Sequence[Rect]) -> int:
    """Which of ``screens`` (their whole frames) has the pointer; the first when none does."""

    for index, (x, y, width, height) in enumerate(screens):
        if x <= point[0] < x + width and y <= point[1] <= y + height:
            return index
    return 0


def asked(body: Any) -> tuple[str, dict[str, Any]] | None:
    """The page's message, checked: what it wants ("close", "paste" or "open") and with what."""

    try:
        what = str(body["panel"])
        if what == "close":
            return what, {}
        if what == "paste":
            kind = str(body.get("what") or "text")
            if kind == "answer":
                return what, {"what": kind}
            if kind not in {"text", "heard"}:
                return None
            return what, {"what": kind, "transcript_id": int(body["id"])}
        if what == "open":
            item = body.get("id")
            return what, {"item": None if item is None else int(item)}
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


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
        NSEvent,
        NSEventModifierFlagCommand,
        NSEventModifierFlagDeviceIndependentFlagsMask,
        NSEventModifierFlagShift,
        NSFloatingWindowLevel,
        NSMakeRect,
        NSPanel,
        NSScreen,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowCollectionBehaviorIgnoresCycle,
        NSWindowStyleMaskBorderless,
        NSWindowStyleMaskNonactivatingPanel,
    )
    from Foundation import NSURL, NSObject, NSURLRequest
    from WebKit import WKWebView, WKWebViewConfiguration

    wk_allow, wk_cancel = 1, 0  # WKNavigationActionPolicyAllow / Cancel
    no_animation = 2  # NSWindowAnimationBehaviorNone: it is opened dozens of times a day

    def rect(frame: Any) -> Rect:
        return (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)

    class TalkiesFindPanel(NSPanel):
        def canBecomeKeyWindow(self):  # noqa: N802
            return True  # without a title bar AppKit would say no, and nobody could type

        def cancelOperation_(self, _sender):  # noqa: N802
            # Escape that the page didn't take: it is still loading, or it failed.
            self.delegate().hide()

        def performKeyEquivalent_(self, event):  # noqa: N802
            # Editing keys for the page's field: Talkies isn't the active app, so its menu
            # doesn't see them. The rest (⌘1, ⌘↩, ⌘O) go to the page as they are.
            flags = event.modifierFlags() & NSEventModifierFlagDeviceIndependentFlagsMask
            key = str(event.charactersIgnoringModifiers() or "").lower()
            action = None
            if flags == NSEventModifierFlagCommand and key not in self.delegate().page_keys:
                action = EDIT_KEYS.get(key)
                if key == "." and self.delegate().ask("panelStop()"):
                    return True  # AppKit would make an Escape of it
            elif flags == NSEventModifierFlagCommand | NSEventModifierFlagShift and key == "z":
                action = "redo:"
            if action == "performClose:":
                self.delegate().hide()
                return True
            if action and NSApplication.sharedApplication().sendAction_to_from_(action, None, self):
                return True
            return objc.super(TalkiesFindPanel, self).performKeyEquivalent_(event)

    # Its window, web view and message delegate. No protocols= declaration, as in macos_app.
    class TalkiesPanel(NSObject):
        # What another panel with a page of the dashboard has otherwise (macos_look.py).
        size = SIZE
        title = "Find what you said"  # what VoiceOver calls it
        messages = MESSAGES
        page_keys = frozenset()  # with Command: the page's own, and not its field's

        def init(self):
            self = objc.super(TalkiesPanel, self).init()
            if self is None:
                return None
            self.owner = None  # the menu bar app's controller: the window and the daemon
            self.panel = None
            self.web = None
            self.loaded = None  # the address shown, "placeholder", or None to load again
            self.going = False
            return self

        @objc.python_method
        def visible(self) -> bool:
            return self.panel is not None and bool(self.panel.isVisible())

        @objc.python_method
        def toggle(self, url: str | None, ok: bool, token: str | None) -> None:
            if self.visible():
                self.hide()
                return
            began = time.perf_counter()
            if self.panel is None:
                self.create()
            self.refresh(url, ok, token)
            screens = list(NSScreen.screens())
            pointer = NSEvent.mouseLocation()
            under = screen_under((pointer.x, pointer.y), [rect(one.frame()) for one in screens])
            if screens:
                place = panel_rect(rect(screens[under].visibleFrame()))
                self.panel.setFrame_display_(NSMakeRect(*place), True)
            self.ask("panelOpened()")
            # In front of every app without activating Talkies, and with the keys.
            self.panel.orderFrontRegardless()
            self.panel.makeKeyWindow()
            self.panel.makeFirstResponder_(self.web)
            LOG.info("Panel shown in %.0f ms", (time.perf_counter() - began) * 1000)

        @objc.python_method
        def hide(self) -> None:
            if self.going or not self.visible():
                return
            self.going = True  # going, it stops being the key window, which asks this again
            self.panel.orderOut_(None)
            self.going = False
            self.ask("panelClosed()")  # what was typed and shown goes with it

        @objc.python_method
        def ask(self, call: str) -> bool:
            """Call a function of the page (panel.js), if the page is there."""

            if self.web is None or self.loaded in (None, "placeholder"):
                return False
            name = call.partition("(")[0]
            script = f"typeof {name} === 'function' && void {call}"
            self.web.evaluateJavaScript_completionHandler_(script, None)
            return True

        @objc.python_method
        def refresh(self, url: str | None, ok: bool, token: str | None) -> None:
            """Load the page, or load it again once the daemon has restarted. Called twice a
            second by the menu bar app, which has it ready from the moment Talkies answers."""

            if self.panel is None:
                if not (ok and url):
                    return
                self.create()
            target = page_to_load(self.loaded, url, ok, token)
            if target is None:
                return
            self.loaded = target
            if target == "placeholder":
                html = _PLACEHOLDER_HTML.replace("{message}", "Talkies is starting…")
                self.web.loadHTMLString_baseURL_(html, None)
            else:
                self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(target)))

        @objc.python_method
        def create(self) -> None:
            panel = TalkiesFindPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, *self.size),
                NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
                NSBackingStoreBuffered,
                False,
            )
            panel.setTitle_(self.title)
            panel.setFloatingPanel_(True)
            panel.setLevel_(NSFloatingWindowLevel)
            panel.setCollectionBehavior_(
                NSWindowCollectionBehaviorCanJoinAllSpaces
                | NSWindowCollectionBehaviorFullScreenAuxiliary
                | NSWindowCollectionBehaviorIgnoresCycle
            )
            panel.setHidesOnDeactivate_(False)  # Talkies is hardly ever the active app
            panel.setReleasedWhenClosed_(False)
            panel.setAnimationBehavior_(no_animation)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(NSColor.clearColor())
            panel.setHasShadow_(True)
            panel.setDelegate_(self)

            config = WKWebViewConfiguration.alloc().init()
            config.setApplicationNameForUserAgent_(USER_AGENT_APP_NAME)
            config.userContentController().addScriptMessageHandler_name_(self, self.messages)
            web = WKWebView.alloc().initWithFrame_configuration_(
                NSMakeRect(0, 0, *self.size), config
            )
            web.setValue_forKey_(False, "drawsBackground")  # no white before the page paints
            web.setWantsLayer_(True)
            web.layer().setCornerRadius_(CORNER_RADIUS)
            web.layer().setMasksToBounds_(True)
            web.setNavigationDelegate_(self)
            panel.setContentView_(web)
            self.panel = panel
            self.web = web

        # NSWindowDelegate

        def windowDidResignKey_(self, _note):  # noqa: N802
            self.hide()  # a click elsewhere, or another window that wants the keys

        # WKScriptMessageHandler

        def userContentController_didReceiveScriptMessage_(  # noqa: N802
            self, _controller, message
        ):
            wanted = asked(message.body())
            if wanted is None or not is_local_url(self.loaded):
                return
            what, given = wanted
            self.hide()
            if what == "paste":
                self.performSelector_withObject_afterDelay_("sendPaste:", given, GONE_SECONDS)
            elif what == "open":
                self.owner.showWindow("history", given["item"])

        def sendPaste_(self, given):  # noqa: N802
            self.owner.core.dispatch({"command": "panel_paste", **dict(given)})

        # WKNavigationDelegate: the dashboard only.

        def webView_decidePolicyForNavigationAction_decisionHandler_(  # noqa: N802
            self, _webview, action, handler
        ):
            url = action.request().URL()
            local = is_local_url(url.absoluteString() if url is not None else None)
            handler(wk_allow if local else wk_cancel)

        def webView_didFinishNavigation_(self, _webview, _navigation):  # noqa: N802
            if self.visible():
                self.ask("panelOpened()")

        def webView_didFailProvisionalNavigation_withError_(  # noqa: N802
            self, _webview, _navigation, _error
        ):
            # Usually the daemon restarting: loaded again from the menu bar app's next tick.
            self.loaded = None

        def webViewWebContentProcessDidTerminate_(self, _webview):  # noqa: N802
            self.loaded = None

    return TalkiesPanel
