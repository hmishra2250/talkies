"""The microphone on macOS: the talkies-mic helper, and the recorder that records with it.

talkies-mic (native/mic.swift, which says how it keeps every sample and why FFmpeg's avfoundation
input can't) writes the microphone to a pipe as 16 kHz mono PCM. It is built, kept and found as
talkies-systap is (systap.py), and like it is attributed to Talkies, which launches it: the
microphone permission Talkies has is the one it uses.

NativeRecorder is the in-process recorder (capture.py) with its microphone side read from that
pipe. Where the helper can't be built or doesn't start, the microphone is read through PyAV
instead, as before. A recording is never held up by a build: until there is a helper, PyAV it is.
"""

from __future__ import annotations

import hashlib
import logging
import re
import select
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, BinaryIO

from . import systap
from .audio import AudioError
from .capture import PipeSource, PyAVRecorder, Source
from .config import data_dir

LOG = logging.getLogger(__name__)

HELPER_NAME = "talkies-mic"
# How long a start waits to hear that the device was found. The device itself may take longer to
# open (a Bluetooth headset, seconds), and the recording goes on meanwhile.
FOUND_SECONDS = 2.0
# How long the first audio waits for the line saying when it was captured, written just before it.
STARTED_SECONDS = 1.0
# How long one read waits for audio, and a stop for a helper that says nothing more.
WAIT_SECONDS = 0.05
HUNG_SECONDS = 1.5
# What the user is told when macOS says no. Another microphone, or another way to record, would be
# refused as well.
_WHERE = "System Settings › Privacy & Security › Microphone"
REFUSALS = {
    "denied": f"Talkies isn’t allowed to use the microphone. Turn it on in {_WHERE}.",
    "restricted": "This Mac doesn’t let Talkies use the microphone: a profile or Screen Time "
    f"decides it. See {_WHERE}.",
}
_BUILDING = threading.Lock()
_PREFIX = "talkies-mic: "
_FIELD = re.compile(r"(\w+)=(\S+)")


class MicrophoneRefused(AudioError):
    """macOS doesn't let Talkies use the microphone; the message says where to change that."""

    title = "Talkies can’t use the microphone"
    pill = "Allow microphone"


def helper_path() -> Path:
    from .macos_bundle import bundled_helper

    return bundled_helper(HELPER_NAME) or data_dir() / "bin" / HELPER_NAME


def _source() -> bytes:
    return resources.files("talkies").joinpath("native/mic.swift").read_bytes()


def available(*, retry: bool = False) -> Path | None:
    """The helper, built if needed and launched once, which opens no microphone; None where it
    can't be. A build takes several seconds, and a first launch can take three."""

    if not systap.supported():
        return None
    try:
        with _BUILDING:  # the service's start and a recording may both ask
            path = systap.build_tool(HELPER_NAME, _source(), helper_path(), force=retry)
            return path if path is not None and systap.launch_once(path, "--list") else None
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare %s", HELPER_NAME)
        return None


def ready() -> Path | None:
    """The helper if it is there and up to date; nothing is built or launched here.

    Also one this process hasn't launched yet, as after an update that builds it again while
    Talkies runs: a recording launches it then (NativeRecorder). PyAV in its place, which loses
    sound on a Mac, would last for that whole recording, to save a moment at its start.
    """

    from .macos_bundle import bundled_helper

    if (bundled := bundled_helper(HELPER_NAME)) is not None:
        return bundled
    path = data_dir() / "bin" / HELPER_NAME
    try:
        built_from = path.with_suffix(".sha256").read_text().strip()
        current = path.exists() and built_from == hashlib.sha256(_source()).hexdigest()
    except OSError:
        return None
    return path if current else None


@dataclass(slots=True)
class Heard:
    """What the helper has said of a recording (its lines are listed in mic.swift)."""

    found: bool = False  # the device was found: it is being opened, or the user is asked
    refused: str | None = None  # Talkies may not use the microphone: denied | restricted
    began: float | None = None  # time.monotonic() of the first sample
    sound: float | None = None  # and of the first that isn't zero
    lost_seconds: float = 0.0  # written as silence: the ring overflowed or the device skipped
    gap_seconds: float = 0.0  # written as silence: the device was being opened again
    ended: str | None = None  # it stopped by itself: unplugged | stalled | closed
    error: str | None = None  # it could not start
    changes: list[str] = field(default_factory=list)  # why the device was opened again

    def take(self, line: str) -> None:
        said, fields = line.removeprefix(_PREFIX), dict(_FIELD.findall(line))
        if said in {"opening", "asking"}:
            self.found = True
        elif said.startswith("refused "):
            self.refused = fields["reason"]
        elif said.startswith("started "):
            self.began = int(fields["host_ns"]) / 1e9
        elif said.startswith("sound "):
            self.sound = int(fields["host_ns"]) / 1e9
        elif said.startswith("lost "):
            self.lost_seconds = float(fields["seconds"])
        elif said.startswith("device changed "):
            self.changes.append(fields["reason"])
        elif said.startswith("done "):
            self.lost_seconds = float(fields["seconds_lost"])
            self.gap_seconds = float(fields["gaps"])
        elif said.startswith("ended "):
            self.ended = fields["reason"]
        elif said.startswith("error: "):
            self.error = said.removeprefix("error: ")

    @property
    def refusal(self) -> str | None:
        """What to tell the user when macOS said no."""

        return REFUSALS.get(self.refused, REFUSALS["denied"]) if self.refused else None


class MicSource(PipeSource):
    """talkies-mic's output, as one of a recording's sources."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        *,
        sample_rate: int,
        channels: int,
        instead: Callable[[], Source] | None = None,
        heard: Heard | None = None,
    ) -> None:
        """``instead`` opens the microphone another way, for a device the helper finds and then
        can't start. ``heard`` takes what the helper says."""

        assert process.stdout is not None and process.stderr is not None
        super().__init__(process.stdout, sample_rate=sample_rate, began=self._when)
        self.process = process
        self.heard = Heard() if heard is None else heard
        self._channels = channels
        self._stopping = False
        self._instead = instead
        self._other: Source | None = None  # what ``instead`` opened: all is read from it now
        self._found = threading.Event()  # the device was found, or it has failed
        self._started = threading.Event()  # the first sample's time is known, or never will be
        self._listener = threading.Thread(
            target=self._listen, args=(process.stderr,), name="talkies-mic-log", daemon=True
        )
        self._listener.start()

    def _when(self) -> float | None:
        self._started.wait(STARTED_SECONDS)
        return self.heard.began

    def _listen(self, stream: BinaryIO) -> None:
        with stream:
            for raw in iter(lambda: stream.readline(1024), b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith(_PREFIX):
                    continue
                try:
                    self.heard.take(line)
                except (KeyError, ValueError):
                    LOG.debug("Unreadable line from %s: %s", HELPER_NAME, line)
                loud = line.startswith(
                    tuple(_PREFIX + word for word in ("lost", "error", "refused", "device"))
                )
                LOG.log(logging.WARNING if loud else logging.INFO, "%s", line)
                self._found.set()
                if self.heard.began is not None:
                    self._started.set()
        self._found.set()
        self._started.set()

    def wait_found(self) -> None:
        """Wait until the device was found; raise AudioError if the helper gave up instead,
        MicrophoneRefused if it isn't allowed the microphone."""

        answered = self._found.wait(FOUND_SECONDS)
        if self.heard.refusal is not None:
            raise MicrophoneRefused(self.heard.refusal)
        if self.heard.found or not answered:
            return  # slow to answer, on a busy machine, isn't a failure
        raise AudioError(self.heard.error or f"{HELPER_NAME} stopped at once")

    def read(self) -> bytes | None:
        if self._other is not None:
            pcm = self._other.read()
            self.began = getattr(self._other, "began", None)
            return pcm
        # Never for long: a headset being switched on sends nothing, and the recording may be
        # stopped meanwhile.
        if not select.select([self._fd], [], [], WAIT_SECONDS)[0]:
            return b""
        pcm = super().read()
        if pcm is None and not self._stopping:
            self._listener.join(1.0)
            if self.heard.refusal is not None:  # the user was asked, and said no
                raise MicrophoneRefused(self.heard.refusal)
            silent = self.heard.began is None and self.heard.ended is None
            if silent and self._instead is not None:
                why = self.heard.error or f"{HELPER_NAME} stopped"
                LOG.warning("Recording the microphone through PyAV: %s", why)
                try:
                    self._other = self._instead()
                except AudioError as exc:
                    raise AudioError(why) from exc
                return b""
            if self.heard.error or self.heard.ended == "stalled":
                raise AudioError(self.heard.error or "the microphone stopped sending sound")
        return self._spread(pcm)

    def _spread(self, pcm: bytes | None) -> bytes | None:
        """The same on every channel: one microphone is one channel, whatever the file has."""

        if not pcm or self._channels == 1:
            return pcm
        import numpy as np

        return np.repeat(np.frombuffer(pcm, dtype="<i2"), self._channels).tobytes()

    def request_stop(self) -> None:
        """Let go of the device. What it captured until now is still written, then the pipe ends."""

        self._stopping = True
        if self.process.poll() is None:
            self.process.terminate()

    def flush(self) -> bytes:
        """What the helper still had when the recording was stopped, to its last sample."""

        if self._other is not None:
            return self._other.flush()
        self.request_stop()
        rest = bytearray()
        quiet_since = time.monotonic()
        while (pcm := self.read()) is not None:
            if pcm:
                rest += pcm
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > HUNG_SECONDS:
                LOG.warning("%s did not stop; ending it", HELPER_NAME)
                self.process.kill()
                break
        last = self._resample(None) if self._resampler else b""
        return bytes(rest) + (self._spread(last) or b"")

    def close(self) -> None:
        if self._other is not None:
            self._other.close()
        super().close()  # a helper still writing ends at once, its reader gone
        systap.stop(self.process)
        self._listener.join(1.0)  # its last line says what was lost


def start(
    path: Path,
    microphone: str,
    *,
    sample_rate: int,
    channels: int = 1,
    instead: Callable[[], Source] | None = None,
    heard: Heard | None = None,
) -> MicSource:
    """Start capturing ``microphone`` ([audio] microphone); AudioError when it can't be."""

    process = subprocess.Popen(
        [str(path), "--device", microphone or "default"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    source = MicSource(
        process, sample_rate=sample_rate, channels=channels, instead=instead, heard=heard
    )
    try:
        source.wait_found()
    except BaseException:
        source.close()
        raise
    return source


@dataclass(slots=True)
class NativeRecorder(PyAVRecorder):
    """Records the microphone with talkies-mic; through PyAV while there is no such helper."""

    _building: Any = None  # the thread building the helper, after a recording found none
    heard: list[Heard] = field(default_factory=list)  # of this recording, or the last

    def start(self, destination: Path, *, include_system_audio: bool = False) -> None:
        if self.process is None:
            self.heard = []
        PyAVRecorder.start(self, destination, include_system_audio=include_system_audio)

    @property
    def lost_seconds(self) -> float:
        """Sound of this recording (or the last) that was lost and written as silence."""

        through_pyav = PyAVRecorder.lost_seconds.fget(self)
        return sum(heard.lost_seconds for heard in self.heard) + through_pyav

    @property
    def refusal(self) -> str | None:
        """Why there is no sound, when the user was asked during this recording and said no."""

        return next((heard.refusal for heard in self.heard if heard.refusal), None)

    def _microphone(self, rate: int, channels: int) -> Callable[[], Source]:
        through_pyav = PyAVRecorder._microphone(self, rate, channels)
        device, heard = self.config.microphone, Heard()
        self.heard.append(heard)  # here, for once it opens the list may be another recording's

        def open_it() -> Source:
            helper = ready()
            # On a thread of its own (LateSource), which can wait for a first launch. One that
            # doesn't run here is found out by it, too.
            if helper is not None and not systap.launch_once(helper, "--list"):
                helper = None
            if helper is None:
                self._build()
            else:
                began = time.monotonic()
                try:
                    source = start(
                        helper,
                        device,
                        sample_rate=rate,
                        channels=channels,
                        instead=through_pyav,
                        heard=heard,
                    )
                except OSError as exc:  # it can't be run at all: PyAV can still record
                    LOG.warning("Could not run %s: %s", helper, exc)
                else:
                    LOG.info("Microphone helper answered in %.3f s", time.monotonic() - began)
                    return source
            LOG.warning("Recording the microphone through PyAV, which can lose sound when busy")
            return through_pyav()

        return open_it

    def _build(self) -> None:
        """Build the helper for the next recording, if that hasn't failed for this source."""

        if self._building is None or not self._building.is_alive():
            self._building = threading.Thread(
                target=available, name="talkies-mic-build", daemon=True
            )
            self._building.start()
