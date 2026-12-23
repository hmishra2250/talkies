"""The card on which a long dictation is looked over (macOS), above the pill and over any app.

It is the panel over any app (macos_panel.py) with another page of the dashboard, ?look=1
(web/js/look.js): it takes the keys while it is up, and the app underneath stays the active one.
Unlike that panel it stays when something else is clicked, as what was moved and left out would go
with it; Escape closes it, and so does pasting.

Its page is loaded when the pill offers a dictation to look over, so that the card is there at once
when it is asked for, and let go again when the offer is over: nothing is kept for it in between.
It is shown when the page says how tall its words are. A paste is asked of the daemon only once the
card has gone, or the card itself would get the keys. (look_over.py has the rest.)
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from .macos_app import is_local_url, window_url
from .macos_panel import GONE_SECONDS, Rect, panel_class, screen_under

LOG = logging.getLogger("talkies.app")

WIDTH = 600
LEAST, MOST = 200, 640  # how tall it is
ABOVE_PILL = 108  # from the free screen's lower edge: the pill, and a gap over it
MARGIN = 16  # the least there is above it, and at its sides
MESSAGES = "talkiesLook"  # the page's window.webkit.messageHandlers


def look_url(base: str, token: str | None) -> str:
    address, _, fragment = window_url(base, token=token).partition("#")
    return f"{address}&look=1" + (f"#{fragment}" if fragment else "")


def look_rect(visible: Rect, height: float) -> Rect:
    """Where the card stands on a screen whose free part is ``visible``: in the middle, its lower
    edge just over the pill, as tall as its words where there is room for that."""

    x, y, across, up = visible
    wide = min(WIDTH, max(across - 2 * MARGIN, 0))
    room = up - ABOVE_PILL - MARGIN
    high = round(min(max(height, LEAST), MOST, max(room, 0)))
    return (round(x + (across - wide) / 2), round(y + ABOVE_PILL), wide, high)


def asked(body: Any) -> tuple[str, dict[str, Any]] | None:
    """The page's message, checked: "size", "paste", "leave" or "close", and with what."""

    try:
        what = str(body["look"])
        if what in {"leave", "close"}:
            return what, {}
        if what == "size":
            return what, {"height": float(body["height"])}
        if what == "paste":
            return what, {
                "transcript_id": int(body["transcript_id"]),
                "stamp": str(body["stamp"]),
                "order": [[int(number) for number in group] for group in body["order"]],
            }
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


_LOOK_CLASS: Any = None


def look_class() -> Any:
    """The card's class, defined once, on first use."""

    global _LOOK_CLASS
    if _LOOK_CLASS is None:
        _LOOK_CLASS = _define()
    return _LOOK_CLASS


def _define() -> Any:
    import objc
    from AppKit import NSEvent, NSMakeRect, NSScreen
    from Foundation import NSURL, NSURLRequest

    def rect(frame: Any) -> Rect:
        return (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)

    def free_screen() -> Rect | None:
        screens: Sequence[Any] = list(NSScreen.screens())
        if not screens:
            return None
        pointer = NSEvent.mouseLocation()
        under = screen_under((pointer.x, pointer.y), [rect(one.frame()) for one in screens])
        return rect(screens[under].visibleFrame())

    class TalkiesLook(panel_class()):
        size = (WIDTH, MOST)
        title = "Look it over"
        messages = MESSAGES
        page_keys = frozenset({"z"})  # what was left out or moved comes back

        def init(self):
            self = objc.super(TalkiesLook, self).init()
            if self is None:
                return None
            self.wanted = None  # the recording to show, once its page is there
            self.there = False  # the page has loaded
            return self

        @objc.python_method
        def ready(self, offered: int | None, url: str | None, ok: bool, token: str | None) -> None:
            """Called twice a second by the menu bar app: its page is there while a dictation is
            offered or the card is up, and gone after."""

            if offered is None and self.wanted is None and not self.visible():
                if self.panel is not None:
                    self.drop()
                return
            if not (ok and url):
                return
            if self.panel is None:
                self.create()
            address = look_url(url, token)
            if address != self.loaded:
                self.loaded, self.there = address, False
                self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(address)))

        @objc.python_method
        def show(self, transcript_id: int, url: str | None, ok: bool, token: str | None) -> None:
            self.wanted = transcript_id
            self.ready(transcript_id, url, ok, token)
            if self.there:
                self.ask(f"openLook({transcript_id})")

        @objc.python_method
        def stand(self, height: float) -> None:
            """Its page has the words: up it comes, as tall as they are."""

            place = free_screen()
            if place is not None:
                self.panel.setFrame_display_(NSMakeRect(*look_rect(place, height)), True)
            self.panel.orderFrontRegardless()  # in front of every app without activating Talkies
            self.panel.makeKeyWindow()
            self.panel.makeFirstResponder_(self.web)

        @objc.python_method
        def hide(self) -> None:
            self.wanted = None
            if self.visible():
                self.panel.orderOut_(None)
            self.ask("closeLook()")

        @objc.python_method
        def make_way(self) -> None:
            """Another dictation has begun: with the keys here it would be pasted into the card."""

            if self.visible():
                self.hide()

        @objc.python_method
        def drop(self) -> None:
            self.web.configuration().userContentController().removeScriptMessageHandlerForName_(
                self.messages
            )
            self.web.setNavigationDelegate_(None)
            self.panel.setDelegate_(None)
            self.panel.close()
            self.panel = self.web = self.loaded = None
            self.there = False

        def windowDidResignKey_(self, _note):  # noqa: N802
            pass  # a look at something else: it stays, as it was left

        def userContentController_didReceiveScriptMessage_(  # noqa: N802
            self, _controller, message
        ):
            wanted = asked(message.body())
            if wanted is None or not is_local_url(self.loaded):
                return
            what, given = wanted
            if what == "size":
                if self.wanted is not None:
                    self.stand(given["height"])
                return
            self.hide()
            if what == "leave":
                self.owner.core.dispatch({"command": "look_leave"})
            elif what == "paste":
                self.performSelector_withObject_afterDelay_("sendPaste:", given, GONE_SECONDS)

        def sendPaste_(self, given):  # noqa: N802
            order = [[int(number) for number in group] for group in given["order"]]
            self.owner.core.dispatch({"command": "look_paste", **dict(given), "order": order})

        def webView_didFinishNavigation_(self, _webview, _navigation):  # noqa: N802
            self.there = True
            if self.wanted is not None:
                self.ask(f"openLook({self.wanted})")

    return TalkiesLook
