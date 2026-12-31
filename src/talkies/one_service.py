"""One Talkies service at a time.

A second one would take the recording the first is still writing for one that a crash cut off, and
put it in History; then take the first one's socket, so that no command reaches it. So the service
holds a lock from before it opens anything until its process has ended, however it ends.

The lock is on an open file, not in it: a service that is killed leaves nothing to clean up. The
file is closed in every program the service starts (Python opens files so), or a helper that
outlives a crash would keep the next service from starting.
"""

from __future__ import annotations

import enum
import fcntl
import logging
import os
import stat
import time
from collections.abc import Callable
from pathlib import Path

from .config import state_dir

LOG = logging.getLogger(__name__)
# After a restart, for the one before to finish shutting down: one that still answers after this
# long isn't shutting down ...
RUNNING_SECONDS = 10.0
SILENT_SECONDS = 60.0  # ... and one that doesn't may be: it has a recording to finish first
_held: int | None = None  # kept until the process ends: threads may still write after serve()


class Other(enum.Enum):
    """The service that is there already."""

    NONE = "none"
    RUNNING = "running"  # it answers
    SILENT = "silent"  # shutting down for a long time, busy or stuck: it may be gone in a minute


def lock_path() -> Path:
    # Not beside the socket: a shell without XDG_RUNTIME_DIR (ssh) looks for that elsewhere, and
    # would find no service, but writes to the same History.
    return state_dir() / "service.lock"


def held() -> bool | None:
    """Observe the daemon's lifetime without connecting to it or creating a lock file.

    A shared probe conflicts only with the service's exclusive lock, never with another
    window checking it. Missing files and unsupported filesystems give no evidence of exit.
    """

    try:
        fd = os.open(lock_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return None
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
        finally:
            os.close(fd)
    except OSError:
        return None


def claim(listens: Callable[[], bool | None], answers: Callable[[], bool]) -> Other:
    """Become the one service (NONE), or say what the other one was doing when the wait was over.

    ``listens``: whether one listens on the socket, as a Talkies from before this lock holds none.
    ``answers``: whether it says anything when asked. One that is shutting down doesn't, though its
    socket still takes connections."""

    global _held
    path = lock_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    began = time.monotonic()
    while not (free := _lock(lock)) or listens():
        waited = time.monotonic() - began
        if waited >= RUNNING_SECONDS and answers():
            other = Other.RUNNING
        elif waited >= SILENT_SECONDS:
            other = Other.SILENT
        else:
            # A socket nobody reads from takes 64 connections, then macOS refuses them as if the
            # service were gone: over SILENT_SECONDS, once a second stays below that.
            time.sleep(1.0 if free else 0.1)
            continue
        os.close(lock)
        return other
    _held = lock
    return Other.NONE


def _lock(lock: int) -> bool:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as exc:  # a home folder on a disk without locks: better unguarded than never
        LOG.warning("Can't make sure that only one Talkies runs: %s", exc)
    return True
