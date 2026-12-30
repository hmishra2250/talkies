"""Opt-in cached Parakeet live words. Drafts stay display-only.

Each PCM frame is fed once. Cached drafts never supply a final transcript. The normal
whole-file path retains recognition quality, vocabulary checks and paste protections.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .live import wav_data_offset

LOG = logging.getLogger(__name__)
RATE = 16000
CHUNK = 12800  # 0.8 seconds, in frames
WAIT = 10.0


class StablePrefix:
    """Display words after they recur unchanged for ``seconds``.

    This is a reversible preview, never committed text. A changed or shortened hypothesis
    retracts the affected suffix immediately. Casing and sentence punctuation follow the
    latest hypothesis without hiding a previously readable suffix. No timer, inference or
    final flush is needed. Words must recur in a later hypothesis.
    """

    def __init__(self, seconds: float = 0.4) -> None:
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("preview stability must be a finite nonnegative duration")
        self.seconds = seconds
        self._words: list[str] = []
        self._since: list[float] = []

    def update(self, text: str, *, now: float | None = None) -> str:
        now = time.monotonic() if now is None else now
        matches = list(re.finditer(r"\S+", text))
        words = [
            match.group().casefold().strip('"\u201c\u201d').rstrip(".,!?;:") for match in matches
        ]
        common = 0
        for old, new in zip(self._words, words, strict=False):
            if old != new:
                break
            common += 1
        self._since = self._since[:common] + [now] * (len(words) - common)
        self._words = words
        end = 0
        for match, since in zip(matches, self._since, strict=True):
            if now - since < self.seconds:
                break
            end = match.end()
        return text[:end].strip()

    def reset(self) -> None:
        self._words.clear()
        self._since.clear()


class StreamWords:
    def __init__(
        self,
        path: Path,
        engine: Any,
        show: Callable[[str], None] = lambda _: None,
        *,
        stability_seconds: float = 0.0,
    ):
        self.path, self.engine, self.show = path, engine, show
        self.error: str | None = None
        self._stop = threading.Event()
        self._cancelled = threading.Event()
        self._showing = threading.Lock()
        self._thread: threading.Thread | None = None
        self._session: Any = None
        self._frames = 0
        self._stable = StablePrefix(stability_seconds)
        self._shown = ""

    @property
    def healthy(self) -> bool:
        return self.error is None and not self._cancelled.is_set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="talkies-stream", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            while not self._stop.wait(0.1):
                self.step()
        except Exception:
            # No audio or transcript in diagnostics, including exception messages.
            self.error = "stream recognition failed"
            LOG.warning("Streaming dictation failed; using whole-file recognition")
        finally:
            if self._session is not None:
                try:
                    self._session.close()
                except Exception:
                    self.error = "stream cleanup failed"
                    LOG.warning("Streaming dictation cleanup failed")

    def step(self) -> None:
        """Read complete new frames, leaving an unfinished tail for the next poll."""
        import numpy as np

        if not self.healthy:
            return
        if not self.engine.loaded:
            return
        if not self.path.exists():
            return
        with self.path.open("rb") as audio:
            header = wav_data_offset(audio.read(4096))
            if header is None:
                return
            offset, channels, rate = header
            if rate != RATE or channels not in (1, 2):
                raise ValueError("unsupported PCM format")
            frame = channels * 2
            size = audio.seek(0, 2) - offset
            available = size // frame - self._frames
            if available < 0:
                raise ValueError("audio file was truncated")
            if available < CHUNK:
                return
            audio.seek(offset + self._frames * frame)
            while available > 0:
                if not self.healthy or self._stop.is_set():
                    return
                count = min(available, CHUNK)
                if count < CHUNK:
                    break
                data = audio.read(count * frame)
                if len(data) != count * frame:
                    raise ValueError("short audio read")
                samples = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
                samples = samples.astype(np.float32).mean(axis=1) / 32768.0
                if self._session is None:
                    self._session = self.engine.open_stream()
                text = self._session.add(samples)
                self._frames += count
                available -= count
                with self._showing:
                    if not self._stop.is_set():
                        if self._stable.seconds:
                            text = self._stable.update(text)
                            if text == self._shown:
                                continue
                            self._shown = text
                        self.show(text)

    def join(self, timeout: float = WAIT) -> None:
        self.stop()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                self.error = "stream preview timed out"
                self._cancelled.set()

    def stop(self) -> None:
        """Do not show or start another preview. In-flight inference ends on its worker."""
        with self._showing:
            self._stop.set()
            self._stable.reset()
            self._shown = ""
