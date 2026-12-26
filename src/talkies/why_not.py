"""Why Talkies didn't start, left for whoever asks: the menu says "Talkies isn't running" and
``talkies status`` answers for a service that isn't there, so neither could say why.

The service writes it as it gives up (cli.py, ``daemon``) and removes it once it is up. The Linux
tray reads it too, under the system's Python: the standard library alone.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from pathlib import Path

from .config import state_dir, write_private_file
from .platform import in_words


def path() -> Path:
    return state_dir() / "why-not.json"


def note(error: BaseException) -> None:
    kind = type(error).__name__
    about = {
        "why": in_words(error),
        "kind": kind,
        "at": f"{datetime.now().astimezone():%Y-%m-%d %H:%M}",
    }
    with contextlib.suppress(OSError):  # a full or read-only disk: the log has it
        write_private_file(path(), json.dumps(about))


def clear() -> None:
    with contextlib.suppress(OSError):
        path().unlink(missing_ok=True)


def read() -> str:
    """The reason, in a sentence or two; "" when the last start went well."""

    return _kept("why")


def kind() -> str:
    """The kind of error it was, for the report for support: the reason may name a file."""

    return _kept("kind")


def _kept(what: str) -> str:
    try:
        return str(json.loads(path().read_text(encoding="utf-8"))[what])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
