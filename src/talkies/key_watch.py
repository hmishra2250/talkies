"""Leaves a line in the log for any stretch in which the talk key could not be heard.

A key pressed while nothing listens leaves no trace of its own, so "sometimes it doesn't catch the
button" could not be looked into afterwards. Two things are noticed: the listener not running while
it should be, and this whole process standing still (a computer out of memory, or a library that
holds Python's lock), in which the listener doesn't run either, whatever it says of itself.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

LOG = logging.getLogger(__name__)

EVERY = 1.0  # seconds between looks
WORTH_SAYING = 1.0  # seconds of standing still, beyond the wait between looks
QUIET = 60.0  # at most one line in this long about standing still; the rest are added up


class KeyWatch:
    """``listening`` says whether the listener runs, or None when it isn't meant to."""

    def __init__(self, listening: Callable[[], bool | None]) -> None:
        self._listening = listening
        self._looked: float | None = None
        self._deaf_from: float | None = None  # the last look before it was found not running
        self._told = False
        self._still: list[float] = []  # stretches not in the log yet
        self._still_told = float("-inf")
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="talkies-key-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # Monotonic time: it stands still while the computer sleeps, on Linux and macOS alike.
        self.look(time.monotonic())
        while not self._stop.wait(EVERY):
            self.look(time.monotonic())

    def look(self, now: float) -> None:
        listening = self._listening()
        looked, self._looked = self._looked, now
        if listening is None:
            self._deaf_from, self._told, self._still = None, False, []
            return
        if looked is not None and now - looked - EVERY > WORTH_SAYING:
            self._still.append(now - looked - EVERY)
        if self._still and now - self._still_told >= QUIET:
            LOG.warning(
                "Talkies stood still for %s s: a key pressed or let go then was heard late",
                " + ".join(f"{seconds:.1f}" for seconds in self._still),
            )
            self._still, self._still_told = [], now
        if listening:
            if self._deaf_from is not None:
                LOG.warning(
                    "Nothing listened for the talk key for up to %.0f s", now - self._deaf_from
                )
            self._deaf_from, self._told = None, False
        elif self._deaf_from is None:
            self._deaf_from = now if looked is None else looked
        elif not self._told:
            LOG.warning("Nothing is listening for the talk key")  # it may never come back
            self._told = True
