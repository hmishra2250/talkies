"""Optional website mode lookup. Read only the browser window's document address.

A hostname stays in memory for the choosing call alone. No address, page text or browsing
history is retained. Unsupported browsers and unavailable Accessibility fall back to app rules.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .platform import IS_MACOS

BROWSERS = frozenset(
    {
        "com.apple.Safari",
        "com.apple.SafariTechnologyPreview",
        "com.google.Chrome",
        "com.google.Chrome.beta",
        "com.brave.Browser",
        "com.microsoft.edgemac",
        "company.thebrowser.Browser",
        "com.operasoftware.Opera",
        "com.vivaldi.Vivaldi",
        "org.mozilla.firefox",
    }
)
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def hostname(value: str) -> str:
    """Normalize a hostname entered as a rule; reject URLs and ambiguous matching syntax."""
    if not isinstance(value, str):
        return ""
    value = value.strip().rstrip(".")
    try:
        value = value.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    if not value or len(value) > 253 or not all(LABEL.fullmatch(x) for x in value.split(".")):
        return ""
    return value


def from_url(value: object) -> str:
    """Only web document locations count; paths, queries and fragments are never returned."""
    try:
        parsed = urlsplit(str(value or ""))
        if parsed.scheme.lower() not in {"https", "http"} or parsed.username or parsed.password:
            return ""
        return hostname(parsed.hostname or "")
    except (ValueError, UnicodeError):
        return ""


def front_host(target: str | None) -> str:
    """Best-effort hostname for the captured Mac target PID, with no UI or permission prompt."""
    if not IS_MACOS or not target or not str(target).isdigit():
        return ""
    try:
        return _mac_host(str(target))
    except Exception:
        # Optional context must neither stop a recording nor log an address in an exception.
        return ""


def _mac_host(target: str) -> str:
    import ApplicationServices as AX
    from AppKit import NSRunningApplication

    from . import macos

    def in_front() -> bool:
        # From the window server: NSWorkspace's answer goes stale in the service, which has no
        # main run loop (macos.frontmost_app).
        return macos.frontmost_app()[0] == target

    running = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(target))
    if (
        running is None
        or running.bundleIdentifier() not in BROWSERS
        or not in_front()
        or not AX.AXIsProcessTrusted()
    ):
        return ""
    app = AX.AXUIElementCreateApplication(int(target))
    AX.AXUIElementSetMessagingTimeout(app, 0.025)

    def get(element, attr):
        error, value = AX.AXUIElementCopyAttributeValue(element, attr, None)
        return value if error == 0 else None

    window = get(app, AX.kAXFocusedWindowAttribute)
    if window is None or get(window, AX.kAXRoleAttribute) != "AXWindow":
        return ""
    value = get(window, AX.kAXDocumentAttribute)
    # A window or application switched while reading: discard the result.
    if not in_front() or get(app, AX.kAXFocusedWindowAttribute) != window:
        return ""
    return from_url(value)
