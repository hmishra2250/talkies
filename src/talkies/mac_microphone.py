"""The Mac's microphone, through Core Audio's Audio Queue, without gaps.

FFmpeg's avfoundation input keeps one buffer of sound, about 11 ms long, and throws it away if
the next one comes before it was read (libavdevice/avfoundation.m, up to FFmpeg 9.1). The ffmpeg
program looks every 10 ms or a little over, so it lost about one buffer in eight, all through
every recording. Reading in-process instead loses more whenever Python is busy.

Here Core Audio fills BUFFERS buffers one after another, over a second of sound, and each is
handed back as soon as it is copied: nothing is lost unless Talkies stands still for that long.
Core Audio also converts to the recording's sample rate.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import queue
import time
from collections.abc import Callable
from typing import Any, Protocol

from .audio import AudioError

LOG = logging.getLogger(__name__)

BUFFER_SECONDS = 0.02
BUFFERS = 64  # 1.28 s: how long Talkies may be too busy to take the sound
# With no sound for this long, a microphone that is no longer connected has ended; one that is
# may be changing over (a headset taking a call), and is given longer.
GONE_SECONDS = 1.0
STALLED_SECONDS = 10.0


# ---- Core Audio, by ctypes ---------------------------------------------------------------------


def _code(four: str) -> int:
    return int.from_bytes(four.encode("ascii"), "big")


class Format(ctypes.Structure):  # AudioStreamBasicDescription
    _fields_ = [
        ("sample_rate", ctypes.c_double),
        ("format_id", ctypes.c_uint32),
        ("format_flags", ctypes.c_uint32),
        ("bytes_per_packet", ctypes.c_uint32),
        ("frames_per_packet", ctypes.c_uint32),
        ("bytes_per_frame", ctypes.c_uint32),
        ("channels", ctypes.c_uint32),
        ("bits", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
    ]


class Buffer(ctypes.Structure):  # AudioQueueBuffer
    _fields_ = [
        ("capacity", ctypes.c_uint32),
        ("data", ctypes.c_void_p),
        ("size", ctypes.c_uint32),
        ("user_data", ctypes.c_void_p),
        ("packet_capacity", ctypes.c_uint32),
        ("packets", ctypes.c_void_p),
        ("packet_count", ctypes.c_uint32),
    ]


class Address(ctypes.Structure):  # AudioObjectPropertyAddress
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


# void (user data, queue, buffer, start time, packet count, packet descriptions)
FILLED = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(Buffer),
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_void_p,
)
_SYSTEM = 1  # kAudioObjectSystemObject
_UTF8 = 0x08000100


def pcm_format(sample_rate: int, channels: int) -> Format:
    """16-bit signed samples, interleaved."""

    frame = 2 * channels
    return Format(sample_rate, _code("lpcm"), 0x4 | 0x8, frame, 1, frame, channels, 16, 0)


@functools.cache
def _libraries() -> tuple[Any, Any, Any]:
    """AudioToolbox, CoreAudio and CoreFoundation, with the types of what is called."""

    base = "/System/Library/Frameworks/{0}.framework/{0}"
    toolbox, audio, foundation = (
        ctypes.CDLL(base.format(name)) for name in ("AudioToolbox", "CoreAudio", "CoreFoundation")
    )
    pointer, number, status = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32
    buffer = ctypes.POINTER(Buffer)
    for library, name, result, arguments in (
        (
            toolbox,
            "AudioQueueNewInput",
            status,
            [ctypes.POINTER(Format), FILLED, pointer, pointer, pointer, number, pointer],
        ),
        (toolbox, "AudioQueueAllocateBuffer", status, [pointer, number, ctypes.POINTER(buffer)]),
        (toolbox, "AudioQueueEnqueueBuffer", status, [pointer, buffer, number, pointer]),
        (toolbox, "AudioQueueSetProperty", status, [pointer, number, pointer, number]),
        (toolbox, "AudioQueueStart", status, [pointer, pointer]),
        (toolbox, "AudioQueueStop", status, [pointer, ctypes.c_ubyte]),
        (toolbox, "AudioQueueDispose", status, [pointer, ctypes.c_ubyte]),
        (
            audio,
            "AudioObjectGetPropertyDataSize",
            status,
            [number, ctypes.POINTER(Address), number, pointer, ctypes.POINTER(number)],
        ),
        (
            audio,
            "AudioObjectGetPropertyData",
            status,
            [number, ctypes.POINTER(Address), number, pointer, ctypes.POINTER(number), pointer],
        ),
        (
            foundation,
            "CFStringCreateWithCString",
            pointer,
            [pointer, ctypes.c_char_p, number],
        ),
        (
            foundation,
            "CFStringGetCString",
            ctypes.c_ubyte,
            [pointer, ctypes.c_char_p, ctypes.c_long, number],
        ),
        (foundation, "CFRelease", None, [pointer]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return toolbox, audio, foundation


def _property(device: int, selector: str, scope: str = "glob") -> bytes:
    """What Core Audio says of a device; b"" when it says nothing."""

    _toolbox, audio, _foundation = _libraries()
    address = Address(_code(selector), _code(scope), 0)
    size = ctypes.c_uint32(0)
    if audio.AudioObjectGetPropertyDataSize(device, address, 0, None, size) or not size.value:
        return b""
    data = ctypes.create_string_buffer(size.value)
    if audio.AudioObjectGetPropertyData(device, address, 0, None, size, data):
        return b""
    return data.raw[: size.value]


def _text(device: int, selector: str) -> str:
    _toolbox, _audio, foundation = _libraries()
    found = _property(device, selector)
    if len(found) != ctypes.sizeof(ctypes.c_void_p):
        return ""
    string = int.from_bytes(found, "little")
    if not string:
        return ""
    try:
        text = ctypes.create_string_buffer(1024)
        return (
            text.value.decode() if foundation.CFStringGetCString(string, text, 1024, _UTF8) else ""
        )
    finally:
        foundation.CFRelease(string)


def _channels(device: int) -> int:
    """How many channels a device records: its AudioBufferList's, added up."""

    listed = _property(device, "slay", "inpt")
    count = int.from_bytes(listed[:4], "little")
    # After the count, aligned to 8 bytes: {channels, bytes, data pointer} for each stream.
    return sum(int.from_bytes(listed[at : at + 4], "little") for at in range(8, 8 + 16 * count, 16))


def _numbers(data: bytes) -> list[int]:
    return [int.from_bytes(data[at : at + 4], "little") for at in range(0, len(data) - 3, 4)]


class Microphones(Protocol):
    """What QueueSource needs of Core Audio, so that tests can stand in for it."""

    def find(self, name: str) -> tuple[str, int] | None:
        """A microphone's lasting id ("" for the system's default) and its channels."""

    def connected(self, uid: str) -> bool: ...

    def open(
        self, uid: str, sample_rate: int, channels: int, filled: Callable[[bytes], None]
    ) -> Callable[[], None]:
        """Start recording; ``filled`` gets the sound, on a thread of Core Audio's. Returns what
        stops it, after which nothing more comes."""


class CoreAudio:
    def _inputs(self) -> dict[int, int]:
        """Each device that records, and its channels."""

        devices = _numbers(_property(_SYSTEM, "dev#"))
        return {device: count for device in devices if (count := _channels(device))}

    def find(self, name: str) -> tuple[str, int] | None:
        inputs = self._inputs()
        if name in {"default", "auto"}:
            default = (_numbers(_property(_SYSTEM, "dIn ")) or [0])[0]
            return ("", inputs[default]) if default in inputs else None
        named = {device: _text(device, "lnam") for device in inputs}
        # The whole name, else how it begins, as FFmpeg matches it.
        for matches in (name.__eq__, lambda other: other.startswith(name)):
            for device, called in named.items():
                if matches(called) and (uid := _text(device, "uid ")):
                    return uid, inputs[device]
        return None

    def connected(self, uid: str) -> bool:
        inputs = self._inputs()
        return any(_text(device, "uid ") == uid for device in inputs) if uid else bool(inputs)

    def open(
        self, uid: str, sample_rate: int, channels: int, filled: Callable[[bytes], None]
    ) -> Callable[[], None]:
        toolbox, _audio, foundation = _libraries()

        def fill(_user: Any, recording: int, buffer: Any, *_rest: Any) -> None:
            # An exception can't leave here, and a buffer not handed back is one fewer.
            try:
                size = buffer.contents.size
                if size:
                    filled(ctypes.string_at(buffer.contents.data, size))
            finally:
                toolbox.AudioQueueEnqueueBuffer(recording, buffer, 0, None)

        callback = FILLED(fill)
        recording = ctypes.c_void_p()

        def check(status: int, doing: str) -> None:
            if status:
                raise AudioError(f"Core Audio could not {doing} ({status})")

        check(
            toolbox.AudioQueueNewInput(
                pcm_format(sample_rate, channels), callback, None, None, None, 0, recording
            ),
            "record in this format",
        )

        def close() -> None:
            toolbox.AudioQueueStop(recording, 1)
            toolbox.AudioQueueDispose(recording, 1)
            callback  # noqa: B018 - kept until nothing can call it any more

        try:
            if uid:
                named = ctypes.c_void_p(
                    foundation.CFStringCreateWithCString(None, uid.encode(), _UTF8)
                )
                try:
                    check(
                        toolbox.AudioQueueSetProperty(
                            recording, _code("aqcd"), ctypes.byref(named), ctypes.sizeof(named)
                        ),
                        "use this microphone",
                    )
                finally:
                    foundation.CFRelease(named)
            size = 2 * channels * round(sample_rate * BUFFER_SECONDS)
            for _ in range(BUFFERS):
                buffer = ctypes.POINTER(Buffer)()
                check(toolbox.AudioQueueAllocateBuffer(recording, size, buffer), "make room")
                check(toolbox.AudioQueueEnqueueBuffer(recording, buffer, 0, None), "make room")
            check(toolbox.AudioQueueStart(recording, None), "start the microphone")
        except BaseException:
            close()
            raise
        return close


# ---- the recorder's source ---------------------------------------------------------------------


class QueueSource:
    """A microphone as capture.Source: 16-bit PCM at ``sample_rate``, mixed to ``channels``."""

    def __init__(
        self,
        device: str,
        *,
        sample_rate: int,
        channels: int,
        core: Microphones | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._core = core or CoreAudio()
        self._clock = clock
        found = self._core.find(device)
        if found is None:
            raise AudioError(f"Could not find the microphone {device!r}")
        self._uid, self._inputs = found
        self._channels = channels
        self._filled: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self._close: Callable[[], None] | None = self._core.open(
            self._uid, sample_rate, self._inputs, self._filled.put
        )
        self._heard = clock()  # when sound last came, or the microphone opened

    def _mix(self, pcm: bytes) -> bytes:
        """Every channel of the microphone counts: an audio interface may have the one that is
        spoken into on any of them."""

        if self._inputs == self._channels or not pcm:
            return pcm
        import numpy as np

        samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, self._inputs)
        if self._channels == 1:
            mixed = np.rint(samples.mean(axis=1)).astype("<i2")
        else:  # one channel on both sides, or the first ones of many
            mixed = samples[:, [min(at, self._inputs - 1) for at in range(self._channels)]]
        return mixed.tobytes()

    def _waiting(self) -> bytes:
        parts = []
        while True:
            try:
                parts.append(self._filled.get_nowait())
            except queue.Empty:
                return b"".join(parts)

    def read(self) -> bytes | None:
        pcm = self._waiting()
        now = self._clock()
        if pcm:
            self._heard = now
            return self._mix(pcm)
        silent = now - self._heard
        if silent > STALLED_SECONDS:
            raise AudioError("The microphone stopped sending sound")
        if silent > GONE_SECONDS and not self._core.connected(self._uid):
            return None
        return b""

    def flush(self) -> bytes:
        """Stop, and what had been recorded until then."""

        self.close()
        return self._mix(self._waiting())

    def close(self) -> None:
        close, self._close = self._close, None
        if close is not None:
            close()
