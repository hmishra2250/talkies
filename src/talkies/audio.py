from __future__ import annotations

import re
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path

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


def _input_args(device: str, macos: bool) -> list[str]:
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
            f"[0:a]{mono}[mic];[1:a]{mono}[out];[mic][out]amerge=inputs=2[a]",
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
        str(destination),
    ]
    return command


@dataclass(slots=True)
class AudioRecorder:
    config: AudioConfig
    process: subprocess.Popen[bytes] | None = None
    destination: Path | None = None

    def start(self, destination: Path, *, include_system_audio: bool = False) -> None:
        if self.process is not None:
            raise AudioError("A recording is already in progress")
        if not shutil.which("ffmpeg"):
            raise AudioError("ffmpeg is required but was not found")
        destination.parent.mkdir(parents=True, exist_ok=True)
        monitor = default_monitor_source() if include_system_audio else None
        if include_system_audio and not monitor:
            raise AudioError(
                "No speaker loopback device (BlackHole) was found; meeting recording was not "
                "started. Install BlackHole and route your output through it."
                if IS_MACOS
                else "No speaker monitor source was found; meeting recording was not started"
            )
        command = recording_command(destination, self.config, include_system_audio, monitor)
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.destination = destination
        try:
            self.process.wait(timeout=0.15)
        except subprocess.TimeoutExpired:
            return
        error_bytes = self.process.stderr.read() if self.process.stderr else b""
        error = error_bytes.decode(errors="replace")
        self.process = None
        self.destination = None
        raise AudioError(error.strip() or "ffmpeg could not start recording")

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
        self.process = None
        self.destination = None
        if not destination.exists() or destination.stat().st_size <= 44:
            error = (process.stderr.read() if process.stderr else b"").decode(errors="replace")
            raise AudioError(error.strip() or "The recording was empty")
        return destination
