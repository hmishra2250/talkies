"""One Talkies service at a time.

A second one would take the recording the first is still writing for one that a crash cut off, and
put it in History; then take the first one's socket, so that no command reaches it. So the service
holds a lock from before it opens anything until its process has ended, however it ends.

The lock is on an open file, not in it: a service that is killed leaves nothing to clean up. The
file is closed in every program the service starts (Python opens files so), or a helper that
outlives a crash would keep the next service from starting.
"""

from __future__ import annotations

import fcntl
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from .config import state_dir

LOG = logging.getLogger(__name__)
WAIT_SECONDS = 10.0  # after a restart, for the one before to finish shutting down
_held: int | None = None  # kept until the process ends: threads may still write after serve()


def lock_path() -> Path:
    # Not beside the socket: a shell without XDG_RUNTIME_DIR (ssh) looks for that elsewhere, and
    # would find no service, but writes to the same History.
    return state_dir() / "service.lock"


def claim(answers: Callable[[], bool | None], wait: float = WAIT_SECONDS) -> bool:
    """Become the one service; False when another still is after ``wait`` seconds. ``answers``:
    whether one listens on the socket, as a Talkies from before this lock holds none."""

    global _held
    path = lock_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + wait
    while not (_lock(lock) and not answers()):
        if time.monotonic() >= deadline:
            os.close(lock)
            return False
        time.sleep(0.1)
    _held = lock
    return True


def _lock(lock: int) -> bool:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as exc:  # a home folder on a disk without locks: better unguarded than never
        LOG.warning("Can't make sure that only one Talkies runs: %s", exc)
    return True
