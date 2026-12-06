"""A packaged install of Talkies (the Linux .deb built by scripts/package-linux.sh).

The package puts Talkies in its own Python under /opt/talkies and writes
``talkies-package.json`` into that Python's prefix: the paths the package owns, so per-user
setup points the service, shortcuts and window at them rather than at the Python inside.
Anywhere else (a checkout, ``uv tool install``) there is no such file and ``info()`` is None.
gnome_window.py, which runs without the package, reads the same file itself.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PACKAGE_FILE = "talkies-package.json"


def info(prefix: str | Path | None = None) -> dict[str, str] | None:
    """What the package installed, or None outside a packaged install.

    Keys: ``version``, ``command`` (/usr/bin/talkies), ``window`` (the window's launcher),
    ``unit`` (the systemd user unit) and ``desktop`` (the app grid entry).
    """

    try:
        data = json.loads((Path(prefix or sys.prefix) / PACKAGE_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {str(key): value for key, value in data.items() if isinstance(value, str)}


def installed(path: str | None) -> Path | None:
    """``path`` from info() when the package's file is there."""

    return Path(path) if path and Path(path).exists() else None
