"""Whether this computer runs on mains power, for work that can wait until it does (meaning.py).

No program is started to find out: macOS says it in one call, Linux in a few small files."""

from __future__ import annotations

import ctypes
import logging
from pathlib import Path

from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

IOKIT = "/System/Library/Frameworks/IOKit.framework/IOKit"
# IOPSGetTimeRemainingEstimate: seconds left on the battery, -1 while macOS works that out, and
# -2 (kIOPSTimeRemainingUnlimited) on mains power, as a Mac without a battery always is.
UNLIMITED = -2.0
SUPPLIES = Path("/sys/class/power_supply")


def on_mains() -> bool:
    """False on a battery, and where it can't be told: what asks can wait."""

    try:
        return _macos() if IS_MACOS else _linux(SUPPLIES)
    except (OSError, AttributeError) as exc:
        LOG.debug("Can't tell whether this computer is on mains power: %s", exc)
        return False


def _macos() -> bool:
    estimate = ctypes.CDLL(IOKIT).IOPSGetTimeRemainingEstimate
    estimate.argtypes, estimate.restype = [], ctypes.c_double
    return estimate() == UNLIMITED


def _linux(supplies: Path) -> bool:
    """A computer with no battery is on mains power. One with a battery is, unless it is being
    used up: that counts even with a charger in, one too weak for the work."""

    batteries, plugged_in = [], False
    for supply in supplies.iterdir() if supplies.is_dir() else ():
        if _read(supply / "scope") == "Device":
            continue  # a mouse's or a headset's own battery
        if _read(supply / "type") in {"Battery", "UPS"}:
            batteries.append(_read(supply / "status"))
        elif _read(supply / "online") not in {"", "0"}:
            plugged_in = True
    if "Discharging" in batteries:
        return False
    # Some laptops list no charger: there the battery says it.
    return plugged_in or not batteries or bool({"Charging", "Full"} & set(batteries))


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:  # not every supply has every file
        return ""
