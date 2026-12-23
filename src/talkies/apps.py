"""The apps a dictation could be sent to, and bringing one of them to the front.

Bringing an app forward is a request the system may turn down, so nothing here is taken for
done until the app is seen in front (``injector.capture_target``). On Wayland an app can't bring
another forward: there are no apps to send to there, and going back to a field isn't offered.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from collections.abc import Callable

from . import wayland
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

FORWARD_SECONDS = 1.0  # how long an app may take to come to the front
_POLL_SECONDS = 0.03


def available() -> bool:
    """Whether Talkies can bring another app forward on this desktop."""

    return IS_MACOS or (not wayland.is_wayland() and shutil.which("xdotool") is not None)


def running() -> dict[str, str]:
    """The apps with a window, by name, each with what brings it forward (injector targets: a
    process id on macOS, the most recent window on X11). Talkies itself is left out."""

    if not available():
        return {}
    try:
        found = _mac_running() if IS_MACOS else _x11_running()
    except Exception:  # noqa: BLE001 - no apps known: the words are typed as spoken
        LOG.debug("Could not list the running apps", exc_info=True)
        return {}
    return {name: target for name, target in found.items() if name.casefold() != "talkies"}


def _mac_running() -> dict[str, str]:
    # The window server's list, as macos.frontmost_app: NSWorkspace's goes stale in a process
    # without a main run loop. Front to back, so the first of a name is the one used last.
    import Quartz

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID
    )
    found: dict[str, str] = {}
    for window in windows or ():
        name, pid = window.get(Quartz.kCGWindowOwnerName), window.get(Quartz.kCGWindowOwnerPID)
        if window.get(Quartz.kCGWindowLayer, 1) == 0 and name and pid is not None:
            found.setdefault(str(name), str(pid))
    # Only apps with a Dock icon: background helpers own windows too.
    return {name: pid for name, pid in found.items() if _mac_regular(pid)}


def _mac_regular(pid: str) -> bool:
    from AppKit import NSApplicationActivationPolicyRegular, NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
    return app is not None and app.activationPolicy() == NSApplicationActivationPolicyRegular


def _run(command: list[str]) -> str:
    done = subprocess.run(
        command, capture_output=True, text=True, errors="replace", check=False, timeout=2
    )
    return done.stdout if done.returncode == 0 else ""


def _x11_running() -> dict[str, str]:
    from .injector import window_app_name

    listed = _run(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"])
    found: dict[str, str] = {}
    for window in reversed(re.findall(r"0x[0-9a-f]+", listed)):  # the front one last
        target = str(int(window, 16))
        if name := window_app_name(target):
            found.setdefault(name, target)
    return found


def bring_forward(
    target: str,
    front: Callable[[], str | None],
    *,
    seconds: float | None = None,
) -> bool:
    """Ask for ``target`` (from running(), or injector.capture_target) in front, and wait until
    ``front()`` says it is there; False when it doesn't come."""

    if not available():
        return False
    if front() == target:
        return True
    try:
        if IS_MACOS:
            _mac_forward(target)
        else:
            _run(["xdotool", "windowactivate", target])
    except Exception:  # noqa: BLE001 - it isn't in front, which is all the caller needs
        LOG.debug("Could not bring the app forward", exc_info=True)
        return False
    until = time.monotonic() + (FORWARD_SECONDS if seconds is None else seconds)
    while time.monotonic() < until:
        if front() == target:
            return True
        time.sleep(_POLL_SECONDS)
    return False


def _mac_forward(pid: str) -> None:
    import ApplicationServices as AX
    from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
    if app is not None:
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
    # macOS 14 and later may ignore a request from an app that isn't in front itself; with
    # the Accessibility permission the app can be told to come forward.
    element = AX.AXUIElementCreateApplication(int(pid))
    AX.AXUIElementSetAttributeValue(element, "AXFrontmost", True)
