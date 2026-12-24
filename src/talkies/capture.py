"""Recording in-process with PyAV, for a Mac without an ffmpeg binary (the packaged app).

The packaged Talkies.app can't carry Homebrew's ffmpeg: it is GPL and loads its libraries from
/opt/homebrew. PyAV, already installed for faster-whisper, ships LGPL FFmpeg libraries in its
wheel, avfoundation input included, so the same device names open the same microphone.

PyAVRecorder writes what the ffmpeg command writes (audio.recording_command): a 16-bit PCM
WAV at the configured rate, grown as audio arrives so the level meter, the silence check and
live transcription read it while it records, with placeholder sizes that are filled in at stop.
A meeting is stereo, the microphone left and the speaker side right (the tap helper's output,
or a loopback device); a frame is written once both sides have it, and once either side ends
the other carries on against silence (as the ffmpeg command's amix of two panned inputs).
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol

from . import systap
from .audio import SYSTEM_AUDIO_PIPE, AudioError, AudioRecorder, NoCallSound
from .platform import IS_MACOS, disk_full
from .wavparts import UNKNOWN_SIZE

LOG = logging.getLogger(__name__)

# How long a capture thread waits when the device has no new audio yet. avfoundation hands
# over 512-sample buffers (about 11 ms at 48 kHz), so this costs nothing in latency.
IDLE_SECONDS = 0.005
# How long stop waits for a capture thread; a device that hangs must not hang the service.
JOIN_SECONDS = 3.0
# How long start waits for the microphone to open, as it does for the ffmpeg program.
OPEN_SECONDS = 0.15
# The two sides of a call start within a moment of each other, or as long apart as the user takes
# to answer a permission prompt. Beyond this their clocks can't be the same one.
MOST_APART_SECONDS = 600
# How far one side of a call may fall behind the other before that is written without it. What a
# busy computer holds up comes within a second or two; a microphone that is stuck, never.
STUCK_SECONDS = 10.0
# avfoundation keeps one waiting buffer and replaces it, read or not, so a busy computer loses some
# (mic.swift). Once this much is missing it is written as silence, there and then: what follows
# keeps its place against the other side of a call.
MISSING_SECONDS = 0.1


def wav_header(sample_rate: int, channels: int, data_bytes: int | None = None) -> bytes:
    """A 44-byte 16-bit PCM WAV header; unknown sizes are written as 0xFFFFFFFF, as ffmpeg
    does, so a reader of an unfinished file (or one left by a crash) reads to its end."""

    data = UNKNOWN_SIZE if data_bytes is None else data_bytes
    riff = UNKNOWN_SIZE if data_bytes is None else 36 + data_bytes
    block = 2 * channels
    return (
        b"RIFF"
        + struct.pack("<I", riff)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate, sample_rate * block, block, 16)
        + b"data"
        + struct.pack("<I", data)
    )


class WavWriter:
    """A WAV file written as it grows: each write is flushed at once for readers of the file."""

    def __init__(
        self, path: Path, *, sample_rate: int, channels: int, append: bool = False
    ) -> None:
        """``append`` goes on at the end of a file recorded before a pause, whose header the
        recorder sees to (wavparts)."""

        self.path = path
        self.sample_rate = sample_rate
        self.channels = channels
        self.data_bytes = 0
        self._append = append
        self._file: BinaryIO | None = path.open("ab" if append else "wb")
        if not append:
            self._file.write(wav_header(sample_rate, channels))
        self._file.flush()

    def write(self, pcm: bytes) -> None:
        if self._file is None or not pcm:
            return
        self._file.write(pcm)
        self._file.flush()
        self.data_bytes += len(pcm)

    def close(self) -> None:
        """Write the real sizes into the header. Safe to call twice."""

        handle, self._file = self._file, None
        if handle is None:
            return
        if self._append:
            handle.close()
            return
        try:
            handle.seek(0)
            handle.write(wav_header(self.sample_rate, self.channels, self.data_bytes))
        finally:
            handle.close()


class Mixer:
    """Joins one or two inputs of 16-bit mono PCM into the WAV's frames.

    One input is written as it comes (it already has the file's channel count). Two are
    interleaved, the first (the microphone) left: a frame is written when both sides have it,
    and after either ends its side is silence while the other carries on (a microphone
    unplugged mid-call must not lose the rest of the call). So it is while one is stuck, open
    and delivering nothing: the other would be held in memory, and lost if Talkies ended. When it
    delivers again it goes on from there, and silence it brings for that time itself
    (DeviceSource) is not written twice. ``finish`` writes what either has left.
    """

    def __init__(self, writer: WavWriter, inputs: int) -> None:
        self.writer = writer
        self._parts = [bytearray() for _ in range(inputs)]
        self._ended = [False] * inputs
        self._stuck = [False] * inputs
        self._filled = [0] * inputs  # bytes of silence written for a side while it was stuck
        self._began: float | None = None  # when the file's first sample was captured
        self._frames = 0  # written so far
        self._lock = threading.Lock()

    def place(self, index: int, began: float | None) -> None:
        """Say when this input's first sample was captured (time.monotonic()), before pushing
        it: the inputs start at different moments, and the later one gets silence until then, so
        that both sides of the file show the same moment at the same place. None: not known,
        and it starts where it starts."""

        if began is None or len(self._parts) == 1:
            return
        with self._lock:
            if self._began is None:
                self._began = began
                return
            late = round((began - self._began) * self.writer.sample_rate)
            if abs(late) > MOST_APART_SECONDS * self.writer.sample_rate:
                LOG.warning("The two sides of the call can't have begun %d samples apart", late)
                return
            if late > 0:
                # Already written against the other side, if that one ended before this began.
                self._parts[index][:0] = bytes(2 * max(0, late - self._frames))
            elif late < 0 and not self._frames:
                self._began = began
                for other, part in enumerate(self._parts):
                    if other != index:
                        part[:0] = bytes(2 * -late)
            LOG.info(
                "The %s side began %.3f s %s the other",
                INPUT_NAMES[index],
                abs(late) / self.writer.sample_rate,
                "after" if late > 0 else "before",
            )

    def push(self, index: int, pcm: bytes) -> None:
        with self._lock:
            if pcm and self._filled[index] and not len(self._parts[index]) % 2:
                silent = len(pcm) - len(pcm.lstrip(b"\0"))
                known = min(silent - silent % 2, self._filled[index])
                # Its next silence is of the same time, until it brings sound.
                self._filled[index] = self._filled[index] - known if known == len(pcm) else 0
                pcm = pcm[known:]
            self._parts[index] += pcm
            if pcm and self._stuck[index]:
                self._stuck[index] = False
                LOG.info("The %s side delivers sound again", INPUT_NAMES[index])
            self._emit()

    def end(self, index: int) -> None:
        with self._lock:
            self._ended[index] = True
            self._emit()

    def finish(self) -> None:
        with self._lock:
            self._emit(final=True)

    def _emit(self, *, final: bool = False) -> None:
        if len(self._parts) == 1:
            part = self._parts[0]
            usable = len(part) - len(part) % (2 * self.writer.channels)
            if usable:
                self.writer.write(bytes(part[:usable]))
                del part[:usable]
            return
        import numpy as np

        # A side still recording paces the file; a side that ended or is stuck (or everything, at
        # stop) is padded with silence up to the other.
        behind = max(map(len, self._parts)) - 2 * STUCK_SECONDS * self.writer.sample_rate
        for index, part in enumerate(self._parts):
            if len(part) < behind and not (final or self._ended[index] or self._stuck[index]):
                self._stuck[index] = True
                LOG.warning("The %s side delivers no sound: going on without", INPUT_NAMES[index])
        pairs = zip(self._parts, self._ended, self._stuck, strict=True)
        live = [part for part, ended, stuck in pairs if not (final or ended or stuck)]
        size = min(len(part) for part in live) if live else max(map(len, self._parts))
        size -= size % 2
        if size <= 0:
            return
        sides = []
        for index, part in enumerate(self._parts):
            side = np.zeros(size // 2, dtype="<i2")
            have = min(size, len(part) - len(part) % 2)
            if self._stuck[index]:
                self._filled[index] += size - have
            side[: have // 2] = np.frombuffer(bytes(part[:have]), dtype="<i2")
            del part[:have]
            sides.append(side)
        self.writer.write(np.stack(sides, axis=1).tobytes())
        self._frames += size // 2


class Source(Protocol):
    """One input of a recording. ``began``, where a source has it, is the time.monotonic() its
    first sample was captured at, known once read() has returned any."""

    def read(self) -> bytes | None:
        """New PCM (b"" when there is none yet), or None once the source has ended."""

    def flush(self) -> bytes: ...

    def close(self) -> None: ...


def _layout(channels: int) -> str:
    return {1: "mono", 2: "stereo"}.get(channels, f"{channels}c")


class DeviceSource:
    """A capture device opened with libavdevice: avfoundation on macOS, pulse on Linux."""

    def __init__(
        self, device: str, *, sample_rate: int, channels: int, macos: bool | None = None
    ) -> None:
        import av

        macos = IS_MACOS if macos is None else macos
        kind = "avfoundation" if macos else "pulse"
        if kind not in av.formats_available:
            raise AudioError(f"This PyAV build cannot record from {kind}")
        # As on ffmpeg's command line: avfoundation names inputs "<video>:<audio>", and an
        # empty video part means audio only. "default" is the system's default input.
        if device == "auto":  # audio.AUTOMATIC_MICROPHONE, which the daemon resolves
            device = "default"
        name = (device if device.startswith(":") else f":{device}") if macos else device
        try:
            self._container = av.open(name, format=kind)
        except av.FFmpegError as exc:
            raise AudioError(f"Could not open the microphone {device!r}: {exc}") from exc
        if not self._container.streams.audio:
            self._container.close()
            raise AudioError(f"{device!r} has no audio input")
        self._stream = self._container.streams.audio[0]
        self._packets = None
        self.began: float | None = None
        # Only avfoundation loses sound; what PulseAudio holds back comes later, all of it.
        self._loses = macos
        self._heard = 0.0  # seconds given out since ``began``, silence for what was lost included
        self.lost_seconds = 0.0
        self._frame_bytes, self._rate = 2 * channels, sample_rate
        self._resampler = av.AudioResampler(
            format="s16", layout=_layout(channels), rate=sample_rate
        )

    def _convert(self, frames: list[Any]) -> bytes:
        return b"".join(frame.to_ndarray().tobytes() for frame in frames if frame.samples)

    def read(self) -> bytes | None:
        import av

        if self._packets is None:
            self._packets = self._container.demux(self._stream)
        try:
            packet = next(self._packets)
        except BlockingIOError:  # avfoundation reads without blocking: nothing new yet
            self._packets = None
            return b""
        except (StopIteration, av.EOFError):
            return None
        out = bytearray()
        for frame in packet.decode():
            seconds = frame.samples / frame.sample_rate
            now = time.monotonic()
            if self.began is None:  # it has just been captured
                self.began = now - seconds
            out += self._missing(now - seconds)
            out += self._convert(self._resampler.resample(frame))
            self._heard += seconds
        return bytes(out)

    def _missing(self, captured: float) -> bytes:
        """Silence for the sound lost before what was ``captured`` just now."""

        short = captured - (self.began or captured) - self._heard
        if not self._loses or short < MISSING_SECONDS:
            return b""
        self._heard += short
        self.lost_seconds += short
        return bytes(round(short * self._rate) * self._frame_bytes)

    def flush(self) -> bytes:
        """What the device has already captured and the resampler still holds."""

        out = bytearray()
        for _ in range(100):  # a few buffers at most; never wait for more
            try:
                pcm = self.read()
            except Exception:  # noqa: BLE001 - stopping must still finish the file
                break
            if not pcm:
                break
            out += pcm
        try:
            out += self._convert(self._resampler.resample(None))
        except Exception:  # noqa: BLE001
            LOG.debug("Could not flush the resampler", exc_info=True)
        return bytes(out)

    def close(self) -> None:
        self._container.close()
        if self.lost_seconds:  # kept: the recorder is asked once it has stopped
            LOG.warning("The microphone lost %.1f s of sound, silence now", self.lost_seconds)


class LateSource:
    """A source opened on a thread of its own: a headset's microphone can take seconds to open,
    and the recording can be stopped, or given another microphone, meanwhile."""

    def __init__(self, open_source: Callable[[], Source]) -> None:
        self._source: Source | None = None
        self._error: BaseException | None = None
        self._closed = False
        self._lock = threading.Lock()
        self._ready = threading.Event()
        threading.Thread(
            target=self._open, args=(open_source,), name="talkies-microphone", daemon=True
        ).start()

    def _open(self, open_source: Callable[[], Source]) -> None:
        source = None
        try:
            source = open_source()
        except BaseException as exc:  # noqa: BLE001 - raised where it is waited for, or read
            self._error = exc
        with self._lock:
            late, self._source = (source, None) if self._closed else (None, source)
        self._ready.set()
        if late is not None:
            late.close()  # nobody waited for it

    def opened(self, seconds: float | None) -> bool:
        """Wait up to ``seconds`` (None: as long as it takes); raises what the opening raised."""

        ready = self._ready.wait(seconds)
        if self._error is not None:
            raise self._error
        return ready

    @property
    def began(self) -> float | None:
        """When its first sample was captured, from a source that knows (time.monotonic())."""

        with self._lock:
            return getattr(self._source, "began", None)

    def read(self) -> bytes | None:
        if not self.opened(0.05):
            return b""
        with self._lock:
            source = self._source
        return source.read() if source is not None else None

    def flush(self) -> bytes:
        with self._lock:
            source = self._source
        return source.flush() if source is not None else b""

    def close(self) -> None:
        with self._lock:
            self._closed = True
            source, self._source = self._source, None
        if source is not None:
            source.close()


class PipeSource:
    """The tap helper's output: 16 kHz mono s16le on a pipe, resampled if the WAV isn't.

    Reading blocks until the helper writes; the pipe ends when the helper is stopped.
    """

    RATE = 16000

    def __init__(
        self,
        stream: BinaryIO,
        *,
        sample_rate: int,
        began: Callable[[], float | None] | None = None,
    ) -> None:
        """``began`` answers when the first sample was captured; asked once there is one."""

        self._ask_began = began
        self.began: float | None = None
        self._fd = stream.fileno()
        self._stream = stream
        self._odd = b""
        self._resampler = None
        if sample_rate != self.RATE:
            import av

            self._resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)

    def _resample(self, pcm: bytes | None) -> bytes:
        import av
        import numpy as np

        if pcm is None:
            frames = self._resampler.resample(None)
        else:
            samples = np.frombuffer(pcm, dtype="<i2").reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
            frame.sample_rate = self.RATE
            frames = self._resampler.resample(frame)
        return b"".join(frame.to_ndarray().tobytes() for frame in frames if frame.samples)

    def read(self) -> bytes | None:
        try:
            chunk = os.read(self._fd, 8192)
        except OSError:
            return None
        if not chunk:
            return None
        if self._ask_began is not None:
            ask, self._ask_began = self._ask_began, None
            self.began = ask()
        data = self._odd + chunk
        usable = len(data) - len(data) % 2
        self._odd = data[usable:]
        pcm = data[:usable]
        return self._resample(pcm) if self._resampler and pcm else pcm

    def flush(self) -> bytes:
        """The rest of the pipe, and of the resampler. The recording is being stopped, and so is
        the helper that writes the pipe (Capture.stop's before_join): it writes what it had
        captured until then, and the pipe ends."""

        rest = bytearray()
        while (pcm := self.read()) is not None:
            rest += pcm
        return bytes(rest) + (self._resample(None) if self._resampler else b"")

    def close(self) -> None:
        self._stream.close()


# What each input of a meeting is, in the order the recorder opens them.
INPUT_NAMES = ("microphone", "call")


class Capture:
    """Reads each source on a thread of its own into the mixer, until stopped."""

    def __init__(
        self,
        writer: WavWriter,
        sources: list[Source],
        endings: list[dict[str, Any]] | None = None,
    ) -> None:
        self.writer = writer
        self.sources = sources
        self.mixer = Mixer(writer, len(sources))
        self.error: str | None = None
        self.full: Exception | None = None  # the disk is, so nothing more is written
        # The inputs that ended before the recording was stopped (unplugged, failed), in the
        # order they ended: {"input": "microphone" | "call", "at": ISO time, "error": str | None}.
        # Added to those of the parts before a pause.
        self.endings: list[dict[str, Any]] = [] if endings is None else endings
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._run, args=(index, source), daemon=True)
            for index, source in enumerate(sources)
        ]

    def start(self) -> None:
        for index, thread in enumerate(self._threads):
            thread.name = f"talkies-capture-{index}"
            thread.start()

    def _run(self, index: int, source: Source) -> None:
        error = None
        by_itself = False  # ended before the recording was stopped
        placed = False

        def push(pcm: bytes) -> None:
            nonlocal placed
            if pcm and not placed:
                placed = True
                self.mixer.place(index, getattr(source, "began", None))
            self.mixer.push(index, pcm)

        try:
            while not self._stop.is_set():
                pcm = source.read()
                if pcm is None:
                    by_itself = not self._stop.is_set()
                    break
                if not pcm:
                    time.sleep(IDLE_SECONDS)
                    continue
                push(pcm)
            if self.full is None:  # else the call's would be read, and held, until the stop
                push(source.flush())
        except Exception as exc:  # noqa: BLE001 - a device that fails ends its side only
            if self._no_room(exc):
                return
            LOG.exception("Recording input %d failed", index)
            error = str(exc) or type(exc).__name__
            self.error = self.error or error
            by_itself = by_itself or not self._stop.is_set()
        finally:
            if by_itself:  # the recording goes on without it
                name = INPUT_NAMES[index]
                LOG.warning("The %s input ended mid-recording: %s", name, error or "end of stream")
                self.endings.append(
                    {
                        "input": name,
                        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "error": error,
                    }
                )
            try:
                source.close()
            except Exception:  # noqa: BLE001
                LOG.debug("Could not close recording input %d", index, exc_info=True)
            try:
                self.mixer.end(index)
            except OSError as exc:
                if not self._no_room(exc):
                    raise

    def _no_room(self, exc: Exception) -> bool:
        """Whether it was the disk, not the input: then nothing can be recorded any more."""

        if not disk_full(exc):
            return False
        if self.full is None:
            LOG.error("The disk is full: nothing more is recorded")
            self.full = exc
        self._stop.set()
        return True

    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    def stop(self, before_join: Any = None) -> None:
        """Stop reading, then finish the WAV. ``before_join`` runs after the devices are told
        to stop (it stops the tap helper, whose pipe then ends) and before waiting for them.
        Also after a ``start`` that failed: a source whose thread never ran is closed here."""

        self._stop.set()
        if before_join is not None:
            before_join()
        deadline = time.monotonic() + JOIN_SECONDS
        for thread, source in zip(self._threads, self.sources, strict=True):
            if thread.ident is None:
                source.close()
                continue
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                LOG.warning("%s did not stop; finishing the recording without it", thread.name)
        try:
            if self.full is None:
                self.mixer.finish()
        except OSError as exc:
            if not self._no_room(exc):
                raise
        finally:
            try:
                self.writer.close()
            except OSError as exc:  # the header keeps its unknown sizes, which readers take
                if not disk_full(exc):
                    raise


@dataclass(slots=True)
class PyAVRecorder(AudioRecorder):
    """AudioRecorder's interface and WAV, recorded in-process; ``process`` holds the Capture."""

    _devices: list[Any] = field(default_factory=list)  # microphones of this recording, or the last

    @property
    def lost_seconds(self) -> float:
        """Sound of this recording (or the last) that was lost and written as silence. The file is
        as long as it should be then, so only this tells the user of it (shortfall.py)."""

        return sum(getattr(device, "lost_seconds", 0.0) for device in self._devices)

    def _begin(self, destination: Path, sink: BinaryIO | None = None) -> None:
        if sink is None:
            self._devices = []
        destination.parent.mkdir(parents=True, exist_ok=True)
        monitor, tap = self._speaker_side(self._call_too)
        rate = self.config.sample_rate
        # As the ffmpeg command: a meeting is stereo, each side downmixed to mono first.
        channels = 2 if monitor else self.config.channels
        sources: list[Source] = []
        try:
            microphone = LateSource(self._microphone(rate, 1 if monitor else channels))
            sources.append(microphone)
            # A device that isn't there says so at once. A meeting waits for its microphone, so
            # that both sides of the call begin together.
            microphone.opened(None if monitor else OPEN_SECONDS)
            if monitor == SYSTEM_AUDIO_PIPE:
                if tap is None or tap.stdout is None:
                    raise NoCallSound("The system audio helper has no output")
                began = functools.partial(systap.began, tap)
                sources.append(PipeSource(tap.stdout, sample_rate=rate, began=began))
            elif monitor:
                sources.append(DeviceSource(monitor, sample_rate=rate, channels=1))
            writer = WavWriter(
                destination, sample_rate=rate, channels=channels, append=sink is not None
            )
        except BaseException:
            for source in sources:
                source.close()
            if tap is not None:
                systap.stop(tap)  # or it would go on capturing everything the Mac plays
            raise
        capture = Capture(writer, sources, self.endings)
        try:
            capture.start()
        except BaseException:  # no thread to be had: the microphone may be on by now
            capture.stop(before_join=functools.partial(systap.stop, tap) if tap else None)
            raise
        self.process = capture
        self.system_tap = tap
        self.destination = destination

    def _microphone(self, rate: int, channels: int) -> Callable[[], Source]:
        """What opens the microphone, as ``channels`` of 16-bit PCM at ``rate``. It is called on a
        thread of its own, by when this recorder may be on its next recording: what it needs of
        this one, it is given here."""

        device, devices = self.config.microphone, self._devices

        def open_it() -> Source:
            devices.append(source := DeviceSource(device, sample_rate=rate, channels=channels))
            return source

        return open_it

    @property
    def disk_full(self) -> bool:
        return self.full is not None or getattr(self.process, "full", None) is not None

    def _note_ending(self, name: str, error: str | None) -> None:
        """Nothing: Capture notes every input that ends, the tap helper's pipe included."""

    def abandon(self) -> None:
        if self.process is not None:
            self._end()
            self.destination = None

    def _end(self) -> str:
        capture, self.process = self.process, None
        try:
            capture.stop(before_join=self._stop_tap)
        finally:
            self.endings = list(capture.endings)
            self.full = self.full or capture.full
            self.monitor = None
        return capture.error or ""


def avfoundation_listing() -> str:
    """avfoundation's device list as ``ffmpeg -list_devices true`` prints it, through PyAV."""

    try:
        import av
        import av.logging
    except ImportError:
        return ""
    level = av.logging.get_level()
    av.logging.set_level(av.logging.INFO)
    try:
        # Opening always "fails": listing the devices is all it does.
        with av.logging.Capture() as logs, contextlib.suppress(av.FFmpegError, OSError):
            av.open("", format="avfoundation", options={"list_devices": "true"})
    finally:
        av.logging.set_level(level)
    return "".join(f"[AVFoundation indev] {message}" for _level, _name, message in logs)
