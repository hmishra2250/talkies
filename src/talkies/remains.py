"""What was deleted from History before Talkies wrote over what it deletes (store._connect).

SQLite had only let go of it: the words are still in the history's file, until something else
needs the room. They are cleared once, by writing the file anew without them. SQLite does that as
one change (VACUUM): broken off by a recording, a crash or a power cut, the history is as it was.

Nobody else can use the history meanwhile, so it waits until Talkies has had nothing to do for a
while, on mains power, and gives up as soon as it has, to try again another day; or in an hour, if
another program had the history open. It says nothing to the user either way: a line in the log.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from .power import on_mains
from .store import TranscriptStore

LOG = logging.getLogger(__name__)

# Nothing recorded, transcribed or written up and no call for this long, also after the start.
QUIET_SECONDS = 600.0
AGAIN_SECONDS = 600.0  # between looks at whether it is plugged in, or another day
# ... and after someone else had the history open, a window left there say, which needn't be a day.
LOCKED_SECONDS = 3600.0
ENDING_SECONDS = 3.0  # what the copying has left as Talkies ends (its Mac app gives it five)


class Remains:
    def __init__(
        self,
        store: TranscriptStore,
        *,
        idle: Callable[[], bool],
        mains: Callable[[], bool] = on_mains,
    ) -> None:
        self.store = store
        self.idle = idle  # asked on the service's loop and often: it reads no file
        self.mains = mains
        self._quiet_since = time.monotonic()
        self._next = float("-inf")
        self._ended = False
        self._said = ""  # why it wasn't done, in the log: once, not at every look
        self._thread: threading.Thread | None = None

    def tick(self) -> None:
        """Now and then, from the service's loop, which also takes the shortcuts' requests: it
        only looks at the clock and at what the service is doing, and starts a thread. No file
        and no database is opened here."""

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
        if not self.mains():
            return  # looked at again in a while, not another day
        began = time.monotonic()
        try:
            given_up = self.store.clear_remains(lambda: self._ended or not self.idle())
        except Exception as exc:  # noqa: BLE001 - the history is as it was
            given_up = str(exc) or type(exc).__name__  # a MemoryError says nothing
            self._next = time.monotonic() + LOCKED_SECONDS
        if given_up:
            if given_up != self._said:
                LOG.info("What was deleted before stays in the history's file: %s", given_up)
            self._said = given_up
        else:
            took = time.monotonic() - began
            LOG.info("Cleared what was deleted before from the history's file in %.1f s", took)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the work under way, if any; whether it is over."""

        if self._thread is not None:
            self._thread.join(timeout)
        return self._thread is None or not self._thread.is_alive()

    def close(self) -> None:
        """Talkies ends. The making of the new file is broken off at once. The copying gets a
        moment to be done: cut off it harms nothing, but SQLite's journal, which puts the history
        right when it is next opened, would lie beside it until then."""

        self._ended = True
        self.wait(ENDING_SECONDS)
