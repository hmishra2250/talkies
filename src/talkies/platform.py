from __future__ import annotations

import sys

IS_MACOS = sys.platform == "darwin"


def python_command(module: str, *args: str, python: str | None = None) -> list[str]:
    """How Talkies starts Python for one of its own modules: isolated (-I), so neither the
    working directory nor PYTHON* variables can put other code ahead of Talkies' own, and
    without writing bytecode when this Python doesn't (the signed app bundle is read-only;
    -I also drops PYTHONDONTWRITEBYTECODE, which says so there)."""

    flags = "-IB" if sys.flags.dont_write_bytecode else "-I"
    return [python or sys.executable, flags, "-m", module, *args]
