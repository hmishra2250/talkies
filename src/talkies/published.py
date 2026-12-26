"""Files Talkies writes for other people to read: a page of write-ups (collections.py), a list of
words (shared_words.py). A new one is for its owner alone. One that is written again keeps the
access its owner has given it since, or everybody it was opened to would be locked out."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .text import for_terminal, json_for_terminal


def create(path: Path, data: bytes) -> None:
    """A new file, and nothing in the place of another."""

    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def replace(path: Path, data: bytes, *, check: Callable[[], None] = lambda: None) -> None:
    """The whole file at once. ``check`` raises when it may not be replaced after all."""

    try:
        descriptor, name = tempfile.mkstemp(dir=path.parent)
    except OSError as exc:
        exc.filename = str(path)  # not the name it would have had meanwhile
        raise
    temporary = Path(name)
    with os.fdopen(descriptor, "wb") as handle:
        try:
            handle.write(data)
            handle.flush()
            with contextlib.suppress(FileNotFoundError):
                before = path.stat()
                with contextlib.suppress(OSError):  # a group this account isn't in
                    os.fchown(handle.fileno(), -1, before.st_gid)
                os.fchmod(handle.fileno(), stat.S_IMODE(before.st_mode))
            os.fsync(handle.fileno())
            check()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def problem(exc: OSError) -> str:
    """What went wrong with a file, for the person who named it."""

    name = exc.filename
    if not name or exc.errno is None:
        return str(exc)
    if exc.errno == errno.ENOENT and not Path(name).parent.is_dir():
        return f"There is no folder at {Path(name).parent}"
    said = {
        errno.EEXIST: f"There is already something at {name}. Choose a new name",
        errno.ENOENT: f"{name} isn’t there",
        errno.ENOTDIR: f"{name} isn’t in a folder",
        errno.EISDIR: f"{name} is a folder",
        errno.ELOOP: f"{name} is a link. Choose the file itself",
        errno.EACCES: f"Talkies isn’t allowed to use {name}",
        errno.EPERM: f"Talkies isn’t allowed to use {name}",
        errno.EROFS: f"{name} is on a disk that can’t be written to",
        errno.ENOSPC: f"The disk is full, so {name} couldn’t be written",
    }
    return said.get(exc.errno, f"{name}: {exc.strerror}")


def said(answer: dict[str, Any]) -> int:
    """A command's end: what the service answered, or why not, in words and on standard error."""

    if answer.get("ok"):
        print(json_for_terminal(answer))
        return 0
    error = answer.get("error") or "It didn’t work, and Talkies didn’t say why"
    error = for_terminal(error)
    print(error if answer.get("not_running") else f"talkies: {error}", file=sys.stderr)
    return 1
