"""Whose turn it is: recordings are finished one at a time, in the order they were spoken.

A key can be pressed while the words before are still being transcribed. The new recording starts
at once; what follows a recording (transcribe, clean, save, paste) waits here for its turn, so the
texts are pasted in order and the speech model has one recording to transcribe at a time.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractContextManager
from typing import Any

LOG = logging.getLogger(__name__)


class Turn(Future):
    """What is left to do for one recording. Its result() is what a client is answered with."""

    def __init__(self, work: Callable[[], dict[str, Any]]) -> None:
        super().__init__()
        self._work = work

    def take(self) -> None:
        try:
            answer = self._work()
        except BaseException as exc:  # noqa: BLE001 - told to whoever waits for it
            self.set_exception(exc)
        else:
            self.set_result(answer)


class Turns:
    """``gate`` is held while one recording is finished (the service's operation lock)."""

    def __init__(self, gate: Callable[[], AbstractContextManager[Any]]) -> None:
        self._gate = gate
        self._waiting: deque[Turn] = deque()
        self._lock = threading.Lock()
        self._working = False

    def add(self, work: Callable[[], dict[str, Any]]) -> Turn:
        turn = Turn(work)
        with self._lock:
            if not self._working:  # started first: there may be no thread to be had
                threading.Thread(target=self._run, name="talkies-finish", daemon=True).start()
                self._working = True
            self._waiting.append(turn)
        return turn

    def _run(self) -> None:
        """The thread lives while there is something to finish."""

        while True:
            with self._lock:
                if not self._waiting:
                    self._working = False
                    return
                turn = self._waiting.popleft()
            with self._gate():
                turn.take()
            del turn  # or its recording is kept until the next one ends
