"""The opt-in idle policy: keep speech warm, but free it sooner when memory is low.

Only an idle model asks for this. Reading pressure never launches another process, and a missing
or unreadable OS signal keeps the usual 30-minute timeout. This measures system RAM, including
Apple Silicon's shared GPU memory; it does not measure a separate GPU's VRAM.
"""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ADAPTIVE = -1
NORMAL_SECONDS = 1800
PRESSURE_SECONDS = 300
_CHECK_SECONDS = 5.0
_checked_at: float | None = None
_pressure = False


def idle_seconds(configured: int) -> int:
    """Resolve Adaptive; fixed timeouts and Never do not even read memory pressure."""

    if configured != ADAPTIVE:
        return configured
    global _checked_at, _pressure
    now = time.monotonic()
    if _checked_at is None or now - _checked_at >= _CHECK_SECONDS:
        _pressure = _under_pressure()
        _checked_at = now
    return PRESSURE_SECONDS if _pressure else NORMAL_SECONDS


def _under_pressure() -> bool:
    if sys.platform == "darwin":
        return _mac_pressure()
    if sys.platform == "linux":
        return _linux_pressure()
    return False


def _mac_pressure() -> bool:
    try:
        read = ctypes.CDLL(None).sysctlbyname
        read.argtypes = [
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        read.restype = ctypes.c_int
        level = ctypes.c_uint32()
        size = ctypes.c_size_t(ctypes.sizeof(level))
        result = read(
            b"kern.memorystatus_vm_pressure_level",
            ctypes.byref(level),
            ctypes.byref(size),
            None,
            0,
        )
        # This sysctl translates XNU's internal levels to dispatch flags: normal=1,
        # warning=2 and critical=4 (kern_memorystatus_notify.c).
        return result == 0 and size.value == ctypes.sizeof(level) and level.value in (2, 4)
    except (OSError, AttributeError):
        return False


def _linux_pressure() -> bool:
    try:
        fields = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                parts = value.split()
                if len(parts) != 2 or parts[1] != "kB":
                    return False
                fields[key] = int(parts[0])
        total, available = fields["MemTotal"], fields["MemAvailable"]
        # MemAvailable includes reclaimable cache; MemFree alone would release too eagerly.
        return total > 0 and 0 <= available <= total // 10
    except (OSError, UnicodeError, ValueError, KeyError):
        return False
