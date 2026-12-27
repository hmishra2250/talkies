from __future__ import annotations

import contextlib
import errno
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

IS_MACOS = sys.platform == "darwin"


def disk_full(exc: BaseException | None) -> bool:
    """Whether ``exc`` came of a full disk: from the system, or from SQLite or ffmpeg, which only
    say so."""

    if isinstance(exc, OSError) and exc.errno in {errno.ENOSPC, errno.EDQUOT}:
        return True
    said = str(exc).casefold()
    if "disk is full" in said or "no space left" in said:
        return True
    # With no room even for the journal beside the history, SQLite says that it can't open it.
    code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF
    return code in {sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR} and _no_room_for_history()


def _no_room_for_history() -> bool:
    """Tried, not looked up: a Mac's full disk still says that it has a megabyte free."""

    from .config import state_dir

    try:
        with tempfile.TemporaryFile(dir=state_dir()) as tried:
            tried.write(bytes(16384))
    except OSError as exc:
        return exc.errno in {errno.ENOSPC, errno.EDQUOT}
    return False


def in_words(exc: BaseException) -> str:
    """An error in a sentence. The system's own say "[Errno 13] Permission denied: '/...'", and
    SQLite's "unable to open database file"; the others are sentences already."""

    if disk_full(exc):
        return "The disk is full. Make room on it, then try again."
    if isinstance(exc, sqlite3.DatabaseError):
        code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF
        if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:  # history_rescue does it
            return "Talkies’ history is damaged. Restart Talkies: it keeps all it can still read."
        if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            return "Another program is using Talkies’ history. Close it, then try again."
        if code in {sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM}:
            return "Talkies isn’t allowed to change its history. Look at who may write to it."
    if not isinstance(exc, OSError) or exc.errno is None or not str(exc).startswith("[Errno"):
        return str(exc)
    where = tilde(Path(exc.filename).parent) if isinstance(exc.filename, str | os.PathLike) else ""
    if exc.errno in {errno.EACCES, errno.EPERM}:
        there = f"the files in {where}" if where else "a file it needs"
        return f"Talkies isn’t allowed to use {there}. Look at who may read and write there."
    if exc.errno == errno.EROFS:
        return f"{where or 'The disk'} can only be read, not written to."
    if exc.errno == errno.EEXIST and where and not Path(exc.filename).exists():  # a link to it
        return f"{tilde(exc.filename)} is on a disk that isn’t there. Connect it, then try again."
    if exc.errno == errno.ENOENT and where:
        return f"Something Talkies needs isn’t in {where} any more."
    return f"The computer said: {exc.strerror}."


def tilde(path: str | Path) -> str:
    """A path as people write it: "~/.config/talkies"."""

    name, home = str(path), str(Path.home())
    return "~" + name[len(home) :] if name.startswith(home + os.sep) else name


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
