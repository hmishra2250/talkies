"""Opt-in cached Parakeet live words. Drafts stay display-only.

Each PCM frame is fed once. Cached drafts never supply a final transcript. The normal
whole-file path retains recognition quality, vocabulary checks and paste protections.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .live import wav_data_offset

LOG = logging.getLogger(__name__)
RATE = 16000
CHUNK = 12800  # 0.8 seconds, in frames
WAIT = 10.0


class StreamWords:
    def __init__(self, path: Path, engine: Any, show: Callable[[str], None] = lambda _: None):
        self.path, self.engine, self.show = path, engine, show
        self.error: str | None = None
        self._stop = threading.Event()
        self._cancelled = threading.Event()
        self._showing = threading.Lock()
        self._thread: threading.Thread | None = None
        self._session: Any = None
        self._frames = 0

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
