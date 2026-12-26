"""Files Talkies writes for other people to read: a page of write-ups (collections.py), a list of
words (shared_words.py). A new one is for its owner alone. One that is written again keeps the
access its owner has given it since, or everybody it was opened to would be locked out."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path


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

    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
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


def problem(exc: OSError, path: Path | str | None = None) -> str:
    """What went wrong with a file, for the person who named it."""

    name = path or exc.filename
    if not name or exc.errno is None:
        return str(exc)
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
