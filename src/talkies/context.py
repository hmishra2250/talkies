"""What the window being dictated into shows: text around the cursor, its title, its labels.

Wispr Flow, Superwhisper and Aqua read the screen so names come out spelled as they appear
there. Talkies reads it when a dictation starts, in a thread of its own while the microphone
records, and keeps only the names and terms in it (``text.context_terms``) for that one
dictation: nothing is stored, logged or sent anywhere. Password fields are never read.

macOS: through Accessibility (without the permission, no context); when an app exposes next
to nothing there and the user has turned on screen reading, the window's pixels are read with
Vision instead (ocr.py). Linux: through AT-SPI, in a helper (linux_context.py).
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future
from typing import Any

from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

AROUND_CURSOR = 512  # characters each side of the cursor
VALUE_LIMIT = 200_000  # a longer field (a whole document) is read around the cursor only
LABELS = 60  # visible text elements at most
LABEL_CHARACTERS = 4000
AREA_CHARACTERS = 1500  # of one text area: its end
TEXT_ROLES = ("AXStaticText", "AXTextArea", "AXTextField")
MAIN_ROLES = ("AXWebArea", "AXScrollArea", "AXTextArea", "AXGroup")
NODES = 400  # elements visited at most
DEADLINE = 0.25  # seconds: a slow app gives less context, never a slower dictation
AX_TIMEOUT = 0.05  # per Accessibility call


def capture(pid: str | None, *, ocr: bool = False) -> Future[list[str]]:
    """Start reading the app's context in the background; the future holds its text parts."""

    future: Future[list[str]] = Future()

    def work() -> None:
        try:
            future.set_result(read(pid, ocr=ocr))
        except Exception as exc:  # noqa: BLE001 - context is optional
            LOG.debug("No context: %s", exc)
            future.set_result([])

    threading.Thread(target=work, name="talkies-context", daemon=True).start()
    return future


def read(pid: str | None, *, deadline: float = DEADLINE, ocr: bool = False) -> list[str]:
    """Text near the cursor, the window's title, then text the window shows, nearest first.

    With ``ocr`` (macOS), an app whose Accessibility text is next to nothing has its window's
    text read from the screen instead (ocr.py), when Talkies may record the screen.
    """

    if not IS_MACOS:
        from . import linux_context

        return linux_context.read(pid)
    if not pid:
        return []
    window = front_window(pid) if ocr else None  # the window dictated into, before all else
    parts, title, capturable = _read_ax(pid, deadline)
    if ocr and capturable and window is not None:
        from . import ocr as screen

        if screen.too_little(parts, title):
            parts = [*parts, *screen.read(pid, window)]
    return parts


def front_window(pid: str) -> int | None:
    """The window number of the app's frontmost normal window (the one dictated into), from
    the window server's front-to-back list; None when it has none on screen."""

    try:
        import Quartz
    except ImportError:
        return None
    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    for window in windows or ():
        if window.get(Quartz.kCGWindowLayer, 1) == 0:
            if str(window.get(Quartz.kCGWindowOwnerPID)) == str(pid):
                return int(window.get(Quartz.kCGWindowNumber))
            return None  # another app's window is in front: not the one dictated into
    return None


def _read_ax(pid: str, deadline: float) -> tuple[list[str], str, bool]:
    """(the parts Accessibility gives, the window's title, whether its pixels may be read): never
    with a password field focused, nor when Accessibility can't say whether one is."""

    import ApplicationServices as AX

    if not AX.AXIsProcessTrusted():
        return [], "", False
    until = time.monotonic() + deadline
    app = AX.AXUIElementCreateApplication(int(pid))
    AX.AXUIElementSetMessagingTimeout(app, AX_TIMEOUT)
    parts: list[str] = []
    focused = _get(app, AX.kAXFocusedUIElementAttribute)
    secure = focused is not None and _secure(focused)
    if focused is not None and not secure:
        parts.append(_around_cursor(focused))
    # The control's own window first: for an app not in front macOS 26 can answer the
    # focused-window question with the application itself, which is no window at all.
    window = None
    for candidate in (
        _get(focused, AX.kAXWindowAttribute) if focused is not None else None,
        _get(app, AX.kAXFocusedWindowAttribute),
        _get(app, AX.kAXMainWindowAttribute),
    ):
        if candidate is not None and str(_get(candidate, AX.kAXRoleAttribute) or "") == "AXWindow":
            window = candidate
            break
    if window is None:
        return [p for p in parts if p], "", not secure
    title = str(_get(window, AX.kAXTitleAttribute) or "")
    parts.append(title)
    parts.extend(_labels(window, until))
    return [p for p in parts if p], title, not secure


def _get(element: Any, attribute: str) -> Any:
    import ApplicationServices as AX

    error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
    if error == AX.kAXErrorCannotComplete:  # busy for a moment: once more
        error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
    return value if error == AX.kAXErrorSuccess else None


def _secure(element: Any) -> bool:
    import ApplicationServices as AX

    roles = (_get(element, AX.kAXRoleAttribute), _get(element, AX.kAXSubroleAttribute))
    return any(str(role or "") == "AXSecureTextField" for role in roles)


def selected_range(element: Any) -> tuple[int, int] | None:
    """The control's selection as (location, length) in UTF-16 units; length 0 is the cursor."""

    import ApplicationServices as AX

    selected = _get(element, AX.kAXSelectedTextRangeAttribute)
    if selected is None:
        return None
    ok, span = AX.AXValueGetValue(selected, AX.kAXValueCFRangeType, None)
    if not ok or span is None:
        return None
    # PyObjC gives a CFRange, or (as on macOS 26) a plain (location, length) tuple.
    if hasattr(span, "location"):
        return int(span.location), int(span.length)
    return int(span[0]), int(span[1])


def _around_cursor(element: Any) -> str:
    import ApplicationServices as AX

    value = _get(element, AX.kAXValueAttribute)
    if not isinstance(value, str) or not value:
        return ""
    cursor = len(value)
    span = selected_range(element)
    if span is not None and len(value) > 2 * AROUND_CURSOR:
        # Accessibility counts UTF-16 units (an emoji is two); Python counts characters.
        before = value.encode("utf-16-le")[: 2 * span[0]]
        cursor = min(len(before.decode("utf-16-le", errors="ignore")), len(value))
    if len(value) > VALUE_LIMIT or len(value) > 2 * AROUND_CURSOR:
        return value[max(0, cursor - AROUND_CURSOR) : cursor + AROUND_CURSOR]
    return value


def _labels(window: Any, until: float) -> list[str]:
    """Visible text, breadth first, page and text areas before toolbars and sidebars."""

    import ApplicationServices as AX

    found: list[str] = []
    characters = visited = 0
    queue = [window]
    while queue and time.monotonic() < until and visited < NODES:
        element = queue.pop(0)
        visited += 1
        role = str(_get(element, AX.kAXRoleAttribute) or "")
        if role in TEXT_ROLES:
            # A password field is an AXTextField with the AXSecureTextField subrole.
            if role != "AXStaticText" and _secure(element):
                continue
            text = _get(element, AX.kAXValueAttribute)
            if isinstance(text, str) and text.strip():
                # A terminal's or editor's text: the end is what was written last.
                piece = text.strip()[-AREA_CHARACTERS:] if role != "AXStaticText" else text
                found.append(piece.strip()[:AREA_CHARACTERS])
                characters += len(found[-1])
                if len(found) >= LABELS or characters >= LABEL_CHARACTERS:
                    break
            continue
        # The application turns up among a window's children on macOS 26: never walk it.
        if role in ("AXSecureTextField", "AXMenuBar", "AXMenu", "AXApplication"):
            continue
        children = list(
            _get(element, AX.kAXVisibleChildrenAttribute)
            or _get(element, AX.kAXChildrenAttribute)
            or ()
        )
        first = [c for c in children if str(_get(c, AX.kAXRoleAttribute) or "") in MAIN_ROLES]
        queue[:0] = first  # the page itself before what's around it
        queue.extend(c for c in children if c not in first)
    return found


def python_offset(text: str, utf16: int) -> int:
    """Accessibility counts UTF-16 code units (an emoji is two); Python counts characters."""

    return len(text.encode("utf-16-le")[: 2 * max(0, utf16)].decode("utf-16-le", "ignore"))


def _piece(element: Any, start: int, length: int) -> str | None:
    """Part of a control's text, counted in UTF-16 units."""

    import ApplicationServices as AX

    span = AX.AXValueCreate(AX.kAXValueCFRangeType, (start, length))
    error, value = AX.AXUIElementCopyParameterizedAttributeValue(
        element, AX.kAXStringForRangeParameterizedAttribute, span, None
    )
    return str(value) if error == AX.kAXErrorSuccess and value is not None else None


class MacField:
    """The focused text field of the app ``pid`` (field_watch.Field), through Accessibility: the one
    a dictation was just pasted into. Its text is read only to find the dictation in it."""

    def __init__(self, pid: str) -> None:
        import ApplicationServices as AX

        self.pid = str(pid)
        self._app = AX.AXUIElementCreateApplication(int(pid))
        AX.AXUIElementSetMessagingTimeout(self._app, AX_TIMEOUT * 4)
        self._element = _get(self._app, AX.kAXFocusedUIElementAttribute)

    _left_out = 0  # UTF-16 units before what was read, of a longer text

    def read(self) -> str | None:
        """Its text, or the end of a very long one: a terminal gives all it has scrolled past."""

        import ApplicationServices as AX

        if self._element is None or _secure(self._element):
            return None
        self._left_out = 0
        length = _get(self._element, AX.kAXNumberOfCharactersAttribute)
        if isinstance(length, int) and length > VALUE_LIMIT:
            self._left_out = length - VALUE_LIMIT
            value = _piece(self._element, self._left_out, VALUE_LIMIT)
        else:
            value = _get(self._element, AX.kAXValueAttribute)
        return value if isinstance(value, str) and len(value) <= VALUE_LIMIT else None

    def cursor(self) -> int | None:
        if self._element is None:
            return None
        span = selected_range(self._element)  # a CFRange or, on macOS 26, a tuple
        if span is None:
            return None
        value = self.read() or ""
        return python_offset(value, span[0] - self._left_out)

    def focused(self) -> bool:
        import ApplicationServices as AX
        import CoreFoundation as CF

        from .macos import frontmost_app

        if self._element is None or frontmost_app()[0] != self.pid:
            return False
        now = _get(self._app, AX.kAXFocusedUIElementAttribute)
        return now is not None and bool(CF.CFEqual(now, self._element))


def field(target: str | None) -> Any:
    """The text field a dictation went into, to watch for fixes (field_watch.watch); None when it
    can't be read here (no Accessibility permission, or no app)."""

    if not target:
        return None
    if IS_MACOS:
        import ApplicationServices as AX

        if not AX.AXIsProcessTrusted():
            return None
        return MacField(target)
    return None  # Linux: linux_context.watch_edits runs the watch in its AT-SPI helper
