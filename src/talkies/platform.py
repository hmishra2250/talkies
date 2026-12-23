from __future__ import annotations

import contextlib
import os
import sys

IS_MACOS = sys.platform == "darwin"


def settings_page() -> str:
    """The settings page by the name the window gives it (pageLabel in web/js/core.js), for what a
    person reads there, on the pill or in a notification. An assistant and the terminal are told
    of Settings on both systems."""

    return "Settings" if IS_MACOS else "Preferences"


def python_command(module: str, *args: str, python: str | None = None) -> list[str]:
    """How Talkies starts Python for one of its own modules: isolated (-I), so neither the
    working directory nor PYTHON* variables can put other code ahead of Talkies' own, and
    without writing bytecode when this Python doesn't (the signed app bundle is read-only;
    -I also drops PYTHONDONTWRITEBYTECODE, which says so there)."""

    flags = "-IB" if sys.flags.dont_write_bytecode else "-I"
    return [python or sys.executable, flags, "-m", module, *args]


def give_way(niceness: int) -> None:
    """Run this process below the others. Work that couldn't be put lower is done all the same:
    macOS refuses it to a process that is already at the very lowest."""

    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):
            os.nice(niceness)
