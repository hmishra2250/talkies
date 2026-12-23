"""What was deleted from History before Talkies wrote over what it deletes (store._connect).

SQLite had only let go of it: the words are still in the history's file, until something else
needs the room. They are cleared once, by writing the file anew without them. SQLite does that as
one change (VACUUM): broken off by a recording, a crash or a power cut, the history is as it was.

Nobody else can use the history meanwhile, so it waits until Talkies has had nothing to do for a
while and gives up as soon as it has, to try again another day.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from .store import TranscriptStore

LOG = logging.getLogger(__name__)

QUIET_SECONDS = 300.0  # nothing recorded, transcribed or written up for this long
AGAIN_SECONDS = 3600.0  # between looks at whether it is another day


class Remains:
    def __init__(self, store: TranscriptStore, *, idle: Callable[[], bool]) -> None:
        self.store = store
        self.idle = idle
        self._quiet_since = time.monotonic()
        self._next = float("-inf")
        self._ended = False
        self._thread: threading.Thread | None = None

    def tick(self) -> None:
        """Now and then, from the service's loop: it only looks at the clock here, and a thread
        of its own does the work."""

        if self._ended or not self.store.has_remains:
            return
        now = time.monotonic()
        if not self.idle():
            self._quiet_since = now
            return
        if now - self._quiet_since < QUIET_SECONDS or now < self._next or not self.wait(0):
            return
        self._next = now + AGAIN_SECONDS
        self._thread = threading.Thread(target=self._clear, name="talkies-remains", daemon=True)
        self._thread.start()

    def _clear(self) -> None:
        began = time.monotonic()
        try:
            given_up = self.store.clear_remains(lambda: self._ended or not self.idle())
        except Exception as exc:  # noqa: BLE001 - the history is as it was
            given_up = str(exc)
        if given_up:
            LOG.info("What was deleted before stays in the history's file for now: %s", given_up)
        else:
            took = time.monotonic() - began
            LOG.info("Cleared what was deleted before from the history's file in %.1f s", took)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the work under way, if any; whether it is over."""

        if self._thread is not None:
            self._thread.join(timeout)
        return self._thread is None or not self._thread.is_alive()

    def close(self) -> None:
        self._ended = True
