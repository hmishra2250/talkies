from __future__ import annotations

import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import systap
from .config import AudioConfig
from .platform import IS_MACOS

# Virtual loopback drivers that can carry speaker audio into a recording on macOS.
MAC_LOOPBACK_DEVICES = ("BlackHole", "Loopback Audio", "Soundflower")
_AVFOUNDATION_AUDIO_RE = re.compile(r"\[AVFoundation[^\]]*\] \[(\d+)\] (.+)$")


class AudioError(RuntimeError):
    pass


def avfoundation_audio_devices(run: callable = subprocess.run) -> list[str]:
    result = run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        check=False,
        capture_output=True,
        text=True,
    )
    devices: list[str] = []
    in_audio = False
    for line in (result.stderr or "").splitlines():
        if "AVFoundation audio devices" in line:
            in_audio = True
            continue
        if "AVFoundation video devices" in line:
            in_audio = False
            continue
        match = _AVFOUNDATION_AUDIO_RE.search(line)
        if in_audio and match:
            devices.append(match.group(2).strip())
    return devices


def default_monitor_source(run: callable = subprocess.run) -> str | None:
    if IS_MACOS:
        for device in avfoundation_audio_devices(run):
            if any(device.startswith(name) for name in MAC_LOOPBACK_DEVICES):
                return device
        return None
    result = run(
        ["pactl", "get-default-sink"],
        check=False,
        capture_output=True,
        text=True,
    )
    sink = result.stdout.strip()
    return f"{sink}.monitor" if result.returncode == 0 and sink else None


# The speaker side of a meeting arriving on ffmpeg's stdin from talkies-systap (macOS).
SYSTEM_AUDIO_PIPE = "pipe:0"


def _input_args(device: str, macos: bool) -> list[str]:
    if device == SYSTEM_AUDIO_PIPE:  # talkies-systap: 16 kHz mono s16le
        return ["-f", "s16le", "-ar", "16000", "-ac", "1", "-i", SYSTEM_AUDIO_PIPE]
    if not macos:
        return ["-f", "pulse", "-i", device]
    # avfoundation names inputs "<video>:<audio>"; an empty video part means audio only.
    return ["-f", "avfoundation", "-i", device if device.startswith(":") else f":{device}"]


def recording_command(
    destination: Path,
    config: AudioConfig,
    include_system_audio: bool = False,
    monitor_source: str | None = None,
    *,
    macos: bool | None = None,
) -> list[str]:
    macos = IS_MACOS if macos is None else macos
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *_input_args(config.microphone, macos),
    ]
    channels = config.channels
    if include_system_audio and monitor_source:
        # Stereo, microphone left and speaker output right: live transcription labels each
        # line "You" or "Them" by the louder side, without a diarization model.
        mono = f"aformat=channel_layouts=mono:sample_rates={config.sample_rate}"
        command += [
            *_input_args(monitor_source, macos),
            "-filter_complex",
            # apad: amerge ends with its shorter input, and the speaker side can end early
            # (the tap helper crashes, BlackHole disappears); the microphone must carry on.
            f"[0:a]{mono}[mic];[1:a]{mono},apad[out];[mic][out]amerge=inputs=2[a]",
            "-map",
            "[a]",
        ]
        channels = 2
    command += [
        "-ac",
        str(channels),
        "-ar",
        str(config.sample_rate),
        "-c:a",
        "pcm_s16le",
        # Write each packet as it comes. Without this ffmpeg held the whole WAV back (0 bytes
        # after 3 s, from a PulseAudio source and on macOS alike), so live transcription and the
        # silent-microphone check had nothing to read until the recording stopped.
        "-flush_packets",
        "1",
        str(destination),
    ]
    return command


@dataclass(slots=True)
class AudioRecorder:
    config: AudioConfig
    process: subprocess.Popen[bytes] | None = None
    destination: Path | None = None
    system_tap: subprocess.Popen[bytes] | None = None  # talkies-systap, for macOS meetings
    system_source: str | None = None  # where the speaker side comes from: tap | loopback | monitor

    def start(self, destination: Path, *, include_system_audio: bool = False) -> None:
        if self.process is not None:
            raise AudioError("A recording is already in progress")
        if not shutil.which("ffmpeg"):
            raise AudioError("ffmpeg is required but was not found")
        destination.parent.mkdir(parents=True, exist_ok=True)
        monitor = None
        tap = None
        self.system_source = None
        if include_system_audio:
            helper = systap.available() if IS_MACOS else None
            if helper is not None:
                # The speaker side from a Core Audio process tap: no BlackHole, no routing.
                tap = systap.start(helper)
                monitor, self.system_source = SYSTEM_AUDIO_PIPE, "tap"
            else:
                monitor = default_monitor_source()
                self.system_source = "loopback" if IS_MACOS else "monitor"
            if not monitor:
                raise AudioError(
                    "Meeting recording needs the speaker audio: install the Xcode Command Line "
                    "Tools (xcode-select --install) on macOS 14.2 or later, or install BlackHole "
                    "and route your output through it."
                    if IS_MACOS
                    else "No speaker monitor source was found; meeting recording was not started"
                )
        command = recording_command(destination, self.config, include_system_audio, monitor)
        try:
            self.process = subprocess.Popen(
                command,
                stdin=tap.stdout if tap and tap.stdout else subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except BaseException:
            if tap is not None:
                systap.stop(tap)  # or it would go on capturing everything the Mac plays
            raise
        if tap is not None and tap.stdout is not None:
            tap.stdout.close()  # ffmpeg owns the read end now
        self.system_tap = tap
        self.destination = destination
        try:
            self.process.wait(timeout=0.15)
        except subprocess.TimeoutExpired:
            return
        error_bytes = self.process.stderr.read() if self.process.stderr else b""
        error = error_bytes.decode(errors="replace")
        self._stop_tap()
        self.process = None
        self.destination = None
        raise AudioError(error.strip() or "ffmpeg could not start recording")

    def _stop_tap(self) -> None:
        tap, self.system_tap = self.system_tap, None
        if tap is not None:
            systap.stop(tap)

    def stop(self) -> Path:
        if self.process is None or self.destination is None:
            raise AudioError("No recording is in progress")
        process, destination = self.process, self.destination
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self._stop_tap()
        self.process = None
        self.destination = None
        if not destination.exists() or destination.stat().st_size <= 44:
            error = (process.stderr.read() if process.stderr else b"").decode(errors="replace")
            raise AudioError(error.strip() or "The recording was empty")
        return destination


def tail_level(
    path: Path, seconds: float, *, sample_rate: int, channels: int
) -> tuple[float, float]:
    """(peak of the microphone over the last ``seconds``, seconds of audio written so far).

    Reads only the end of the WAV ffmpeg is writing. The microphone is the first channel. The
    peak is 0..1; (0.0, 0.0) when the file has no audio yet.
    """

    import array

    frame = 2 * channels
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
            start = head.find(b"data")
            offset = start + 8 if start >= 0 else 44
            size = handle.seek(0, 2) - offset
            if size < frame:
                return 0.0, 0.0
            want = min(size - size % frame, int(seconds * sample_rate) * frame)
            handle.seek(offset + size - size % frame - want)
            data = handle.read(want)
    except OSError:
        return 0.0, 0.0
    samples = array.array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    if sys.byteorder == "big":
        samples.byteswap()
    microphone = samples[::channels]
    peak = max((abs(sample) for sample in microphone), default=0) / 32768
    return peak, size / frame / sample_rate
