from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from . import meetings, systap, wavparts
from .config import AudioConfig
from .platform import IS_MACOS, disk_full, settings_page

LOG = logging.getLogger(__name__)

# How long a stop waits for ffmpeg when it hasn't got its microphone open yet.
UNOPENED_SECONDS = 0.5
STOP_SECONDS = 10.0  # and when it has: it writes what is left and closes the file
# Virtual loopback drivers that can carry speaker audio into a recording on macOS.
MAC_LOOPBACK_DEVICES = ("BlackHole", "Loopback Audio", "Soundflower")
_AVFOUNDATION_AUDIO_RE = re.compile(r"\[AVFoundation[^\]]*\] \[(\d+)\] (.+)$")
# How long ffmpeg gets to say that it can't open a microphone before the recording counts as
# started. One that takes longer to refuse is noticed as an input that ended (_ErrorWatch).
REFUSAL_SECONDS = 0.15


class AudioError(RuntimeError):
    pill = "Check microphone"  # beside "Can’t record", in the little room the pill has


class NothingRecorded(AudioError):
    """The recording ended before any sound came, and nothing is known to be wrong: a key tapped,
    or let go while a headset was still being switched on. The pill says so, and nothing else."""


ONE_APP_ON_A_MAC = "Recording the sound of one app works only on a Mac."


class NoCallSound(AudioError):
    """There is nothing to record the other side of a call from."""

    pill = "No speaker sound"


class FfmpegMissing(AudioError):
    """The ffmpeg program is to record and isn't here: how to get it, within the 80 characters
    the menu shows. On a Mac only somebody who chose it needs it, so the way back is said first."""

    title = "The ffmpeg program isn’t installed"  # a notification's, instead of "went wrong"
    pill = "Install ffmpeg"

    def __init__(self) -> None:
        super().__init__(
            "Set Records with to Automatic (Settings › Advanced) or run: brew install ffmpeg. "
            "Talkies is set to record with the ffmpeg program, which isn’t on this Mac."
            if IS_MACOS
            else "Run: sudo apt install ffmpeg. Talkies records with the ffmpeg program, which "
            "isn’t installed."
        )


def avfoundation_audio_devices(run: callable = subprocess.run) -> list[str]:
    try:
        result = run(
            ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
            check=False,
            capture_output=True,
            text=True,
        )
        listing = result.stderr or ""
    except OSError:
        # No ffmpeg binary (the packaged app): PyAV's libavdevice prints the same list.
        from .capture import avfoundation_listing

        listing = avfoundation_listing()
    devices: list[str] = []
    in_audio = False
    for line in listing.splitlines():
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
    # The call can play through a headset while the speakers stay the default output: then the
    # default's monitor would hold everything but the call.
    call = call_monitor_source(run)
    if call:
        return call
    result = run(
        ["pactl", "get-default-sink"],
        check=False,
        capture_output=True,
        text=True,
    )
    sink = result.stdout.strip()
    return f"{sink}.monitor" if result.returncode == 0 and sink else None


def _pactl_list(kind: str, run: callable) -> list[dict]:
    try:
        result = run(
            ["pactl", "-f", "json", "list", kind],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
        listing = json.loads(result.stdout or "[]") if result.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []  # no pactl, or one too old for JSON
    return [item for item in listing if isinstance(item, dict)] if isinstance(listing, list) else []


# audio.microphone for the input the system has chosen (System Settings, GNOME's Sound).
DEFAULT_MICROPHONE = "default"
# audio.microphone for Talkies' own choice among those connected (rank_microphones).
AUTOMATIC_MICROPHONE = "auto"

# What a microphone is, best for dictation first. A headset's microphone is nearest the mouth;
# a USB or other external microphone is set up to be spoken into; a camera's or a display's
# hears the room from further away; then the computer's own. A Bluetooth headset comes after
# the built-in microphone: while its microphone is open it drops to the hands-free profile, and
# whatever plays through it (music, the call) sounds like a phone line. Virtual devices
# (BlackHole, aggregates, a call app's own device) carry other audio, not a voice, and an
# iPhone's microphone (Continuity) or one not plugged in is only used when chosen by name.
MICROPHONE_KINDS = (
    "headset",
    "external",
    "camera",
    "builtin",
    "bluetooth",
    "virtual",
    "phone",
    "unplugged",
)
# Never chosen by Automatic, only by name.
_ONLY_IF_CHOSEN = frozenset({"virtual", "phone", "unplugged"})
_KIND_REASONS = {
    "headset": "a headset: its microphone is nearest your mouth",
    "external": "an external microphone",
    "camera": "a camera or display microphone, the nearest one connected",
    "builtin": "the built-in microphone; no headset or external microphone is connected",
    "bluetooth": "a Bluetooth headset, the only microphone connected",
}

_VIRTUAL_NAMES = re.compile(
    r"blackhole|loopback|soundflower|aggregate|multi-output|zoomaudio|teams audio|"
    r"webexmedia|krisp|background music|vb-cable|cable output|descript|audio hijack|"
    r"ishowu|camtasia|\bobs\b|virtual|null|echo-cancel|easyeffects|\.monitor$",
    re.IGNORECASE,
)
_PHONE_NAMES = re.compile(r"iphone|ipad|continuity", re.IGNORECASE)
_BLUETOOTH_NAMES = re.compile(r"airpods|beats|bluetooth|\bbuds\b|bluez", re.IGNORECASE)
_BUILTIN_NAMES = re.compile(
    r"macbook|imac|mac mini|mac studio|mac pro|built-in|internal|digital microphone",
    re.IGNORECASE,
)
_HEADSET_NAMES = re.compile(r"headset|headphone|earpods|earphone", re.IGNORECASE)
_CAMERA_NAMES = re.compile(
    r"camera|webcam|display|c9[0-9]{2}|brio|streamcam|facetime", re.IGNORECASE
)
# system_profiler's coreaudio_device_transport, without its "coreaudio_device_type_" prefix.
_MAC_TRANSPORT_KINDS = {
    "builtin": "builtin",
    "bluetooth": "bluetooth",
    "bluetoothle": "bluetooth",
    "virtual": "virtual",
    "aggregate": "virtual",
    "autoaggregate": "virtual",
    "continuitycapturewired": "phone",
    "continuitycapturewireless": "phone",
    "continuity": "phone",
    "airplay": "virtual",
}


def classify_microphone(device: dict) -> str:
    """One of MICROPHONE_KINDS for a device input_devices found, from what the system says of it
    (Linux: its bus, form factor, class and port; macOS: its transport) and else its name."""

    name = f"{device.get('value', '')} {device.get('label', '')}"
    if device.get("available") is False:
        return "unplugged"
    transport = str(device.get("transport") or "").lower()
    bus = str(device.get("bus") or "").lower()
    if not bus:  # an older pactl, without JSON: the source's name says where it is
        found = re.match(r"(?:alsa_input\.(pci|usb|platform)|(bluez)_)", str(device.get("value")))
        bus = (found.group(1) or "bluetooth") if found else ""
    form = str(device.get("form_factor") or "").lower()
    if device.get("virtual") or _VIRTUAL_NAMES.search(name):
        return "virtual"
    if transport in _MAC_TRANSPORT_KINDS:
        return _MAC_TRANSPORT_KINDS[transport]
    if _PHONE_NAMES.search(name):
        return "phone"
    if bus == "bluetooth" or (not bus and not transport and _BLUETOOTH_NAMES.search(name)):
        return "bluetooth"
    if form in {"headset", "headphone", "handset"} or _HEADSET_NAMES.search(name):
        return "headset"
    if form == "webcam" or _CAMERA_NAMES.search(name):
        return "camera"
    if form == "internal" or (bus in {"", "pci", "platform"} and _BUILTIN_NAMES.search(name)):
        return "builtin"
    if bus in {"pci", "platform"}:
        return "builtin"  # a sound card's own input that says nothing more of itself
    return "external"


def rank_microphones(devices: list[dict]) -> list[dict]:
    """``devices``, each with its "kind", best for dictation first (MICROPHONE_KINDS); the
    system's order is kept among those of one kind."""

    kinds = [
        {**device, "kind": device.get("kind") or classify_microphone(device)} for device in devices
    ]
    return sorted(kinds, key=lambda device: MICROPHONE_KINDS.index(device["kind"]))


def automatic_microphone(devices: list[dict]) -> tuple[dict | None, str]:
    """(the microphone Automatic records with, why), from rank_microphones' list; (None, why)
    when none qualifies: with none listed the system default is used, with only virtual,
    iPhone or unplugged ones listed nothing is (the default may well be one of them)."""

    for device in rank_microphones(devices):
        if device["kind"] not in _ONLY_IF_CHOSEN:
            return device, _KIND_REASONS[device["kind"]]
    if devices:
        return (
            None,
            "only virtual or iPhone microphones are connected: choose one to record with it",
        )
    return None, "no microphone was found, so the system default is used"


def builtin_microphone(devices: list[dict]) -> dict | None:
    """The computer's own microphone among ``devices``: the one that is always there, and opens
    at once, when a headset's is slow to."""

    ranked = rank_microphones(devices)
    return next((device for device in ranked if device["kind"] == "builtin"), None)


def mac_audio_transports(run: callable = subprocess.run) -> dict[str, str]:
    """macOS: each audio input's transport ("builtin", "usb", "bluetooth", "virtual", ...) by
    name, from system_profiler; {} when it can't say (about 0.1 s)."""

    try:
        result = run(
            ["system_profiler", "SPAudioDataType", "-json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        listing = json.loads(result.stdout or "{}") if result.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    transports: dict[str, str] = {}
    for group in listing.get("SPAudioDataType", []) if isinstance(listing, dict) else []:
        for item in group.get("_items", []) if isinstance(group, dict) else []:
            if not isinstance(item, dict) or not item.get("coreaudio_device_input"):
                continue
            transport = str(item.get("coreaudio_device_transport") or "")
            transports[str(item.get("_name"))] = transport.removeprefix("coreaudio_device_type_")
    return transports


def _port_available(source: dict) -> bool:
    """Linux: False when the source's active port says nothing is plugged into it (a headset
    jack with no headset in it)."""

    active = source.get("active_port")
    for port in source.get("ports") or []:
        if isinstance(port, dict) and port.get("name") == active:
            return port.get("availability") != "not available"
    return True


def input_devices(run: callable = subprocess.run, *, macos: bool | None = None) -> list[dict]:
    """The microphones Settings offers, best for dictation first (rank_microphones), each
    {"value": audio.microphone, "label": its name, "kind": what it is, ...}.

    macOS: avfoundation's audio inputs, as ffmpeg (or PyAV in the packaged app) lists them; the
    name is what opens the device; system_profiler says how each is connected. Linux:
    PulseAudio's or PipeWire's sources, without the monitors of outputs (those are what a
    meeting records as the other side); the source name opens it, its description is shown.
    """

    macos = IS_MACOS if macos is None else macos
    described: dict[str, dict] = {}
    if macos:
        names = avfoundation_audio_devices(run)
        transports = mac_audio_transports(run) if names else {}
        described = {name: {"transport": transport} for name, transport in transports.items()}
    else:
        try:
            result = run(
                ["pactl", "list", "short", "sources"],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            return []  # no pactl: only the system default is offered
        if result.returncode != 0:
            return []
        names = []
        for line in (result.stdout or "").splitlines():
            parts = line.split("\t")
            name = parts[1].strip() if len(parts) > 1 else ""
            if name and not name.endswith(".monitor"):
                names.append(name)
        for item in _pactl_list("sources", run):
            properties = item.get("properties") or {}
            if not isinstance(properties, dict):
                properties = {}
            media = str(properties.get("media.class") or "")
            described[str(item.get("name"))] = {
                "label": str(item.get("description") or ""),
                "bus": properties.get("device.bus") or "",
                "form_factor": properties.get("device.form_factor") or "",
                "virtual": properties.get("device.class") in {"monitor", "filter"}
                or "Virtual" in media
                or str(properties.get("node.virtual") or "").lower() == "true",
                "available": _port_available(item),
            }
    devices: list[dict] = []
    for name in dict.fromkeys(names):  # once each
        about = described.get(name, {})
        device = {"value": name, "label": about.get("label") or name}
        device.update({k: v for k, v in about.items() if k != "label" and v not in ("", None)})
        devices.append(device)
    return [
        {"value": d["value"], "label": d["label"], "kind": d["kind"]}
        for d in rank_microphones(devices)
    ]


def call_monitor_source(run: callable = subprocess.run) -> str | None:
    """Linux: the monitor of the output the call plays through, or None when none is found.

    The call is the app recording from the microphone (a call app before anything else); its
    playback stream names the sink it plays to, by process id, else by binary.
    """

    users = meetings._linux_microphone_users(json.dumps(_pactl_list("source-outputs", run)))
    calls = [user for user in users if meetings.classify(user) is not None] or users
    if not calls:
        return None
    pids = {user.pid for user in calls if user.pid > 0}
    binaries = {user.app_id for user in calls if user.app_id}
    sinks = {sink.get("index"): sink.get("name") for sink in _pactl_list("sinks", run)}
    by_binary = None
    for stream in _pactl_list("sink-inputs", run):
        properties = stream.get("properties") or {}
        name = sinks.get(stream.get("sink"))
        if not name or stream.get("corked"):
            continue
        try:
            pid = int(properties.get("application.process.id") or 0)
        except ValueError:
            pid = 0
        if pid in pids:
            return f"{name}.monitor"
        if by_binary is None and properties.get("application.process.binary") in binaries:
            by_binary = f"{name}.monitor"
    return by_binary


def _sources_read_by(pid: int, run: callable = subprocess.run) -> set[str]:
    """Linux: the names of the sources a process records from now."""

    names = {source.get("index"): source.get("name") for source in _pactl_list("sources", run)}
    found = set()
    for stream in _pactl_list("source-outputs", run):
        properties = stream.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        if str(properties.get("application.process.id") or "") == str(pid):
            found.add(names.get(stream.get("source")))
    return {str(name) for name in found if name}


# The speaker side of a meeting arriving on ffmpeg's stdin from talkies-systap (macOS).
SYSTEM_AUDIO_PIPE = "pipe:0"
# ffmpeg (6.1 and later) on an input that fails while it records, which it then records without.
_FAILED_INPUT_RE = re.compile(r"\[in#(\d+)/[^\]]*\] Error during demuxing: (.*)$")


# How much sound PulseAudio hands ffmpeg at a time for a dictation: 20 ms of its 48 kHz stereo.
# With PulseAudio's own choice the text arrived 58 ms later (the median, measured on Linux).
_FRAGMENT_BYTES = 3840


def _input_args(device: str, macos: bool, *, small: bool = False) -> list[str]:
    """ffmpeg's options for one input; ``small``: PulseAudio's sound in small pieces."""

    if device == AUTOMATIC_MICROPHONE:
        device = DEFAULT_MICROPHONE  # the daemon resolves Automatic; anything else gets this
    if device == SYSTEM_AUDIO_PIPE:  # talkies-systap: 16 kHz mono s16le
        return ["-f", "s16le", "-ar", "16000", "-ac", "1", "-i", SYSTEM_AUDIO_PIPE]
    if not macos:
        pieces = ["-fragment_size", str(_FRAGMENT_BYTES)] if small else []  # pulse's own option
        return [*pieces, "-f", "pulse", "-i", device]
    # avfoundation names inputs "<video>:<audio>"; an empty video part means audio only.
    return ["-f", "avfoundation", "-i", device if device.startswith(":") else f":{device}"]


def recording_command(
    destination: Path,
    config: AudioConfig,
    include_system_audio: bool = False,
    monitor_source: str | None = None,
    *,
    macos: bool | None = None,
    append: bool = False,
) -> list[str]:
    """ffmpeg's command line to record into ``destination``; with ``append``, to write bare
    PCM to its standard output, which is then the recording going on after a pause."""

    macos = IS_MACOS if macos is None else macos
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        # A meeting's two inputs stay as they were: small pieces are only measured with one.
        *_input_args(config.microphone, macos, small=not include_system_audio),
    ]
    channels = config.channels
    if include_system_audio and monitor_source:
        # Stereo, microphone left and speaker output right: live transcription labels each
        # line "You" or "Them" by the louder side, without a diarization model.
        mono = f"aformat=channel_layouts=mono:sample_rates={config.sample_rate}"
        command += [
            *_input_args(monitor_source, macos),
            "-filter_complex",
            # Each side panned to its channel and summed: bit for bit what amerge writes, but
            # amix (duration=longest) goes on while either side does. Either can end early
            # (a microphone unplugged, the tap helper crashing, BlackHole disappearing), and
            # the other must carry on; amerge ends with its shorter input, and apad on both
            # would pad forever once both had ended.
            f"[0:a]{mono},pan=stereo|c0=c0[mic];[1:a]{mono},pan=stereo|c1=c0[out];"
            "[mic][out]amix=inputs=2:duration=longest:normalize=0[a]",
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
        *(["-f", "s16le", "pipe:1"] if append else [str(destination)]),
    ]
    return command


def _in_turn(method: Any) -> Any:
    """A pause and a stop asked for at the same moment, one after the other: whichever comes
    second finds the recording as the first left it."""

    @functools.wraps(method)
    def run(self: AudioRecorder, *args: Any, **kwargs: Any) -> Any:
        with self._turn:
            return method(self, *args, **kwargs)

    return run


@dataclass(slots=True)
class AudioRecorder:
    config: AudioConfig
    process: subprocess.Popen[bytes] | None = None
    destination: Path | None = None
    system_tap: subprocess.Popen[bytes] | None = None  # talkies-systap, for macOS meetings
    system_source: str | None = None  # where the speaker side comes from: tap | loopback | monitor
    monitor: str | None = None  # the Linux sink monitor recorded as the speaker side
    _checked_at: float = 0.0  # when the call's output was last compared with the monitor
    _call_moved: bool = False  # and whether it played elsewhere then
    # The inputs of this recording (or the last) that ended before it was stopped, in order:
    # {"input": "microphone" | "call", "at": ISO time, "error": str | None}.
    endings: list[dict] = field(default_factory=list)
    full: Exception | None = None  # the disk filled up as it recorded: the rest isn't in the file
    was_full: bool = False  # it did before a pause, and there was room again at the resume
    _watch: _ErrorWatch | None = None  # reads ffmpeg's error output while it records
    paused: bool = False  # nothing is captured: resume() goes on in the same file, stop() ends it
    _system_audio_app: str = ""  # fixed for the recording, including after a pause
    _call_too: bool = False  # the recording has the call's side, so the parts after a pause do
    _appended: bool = False  # it went on after a pause, so its header lacks the real sizes
    _turn: Any = field(default_factory=threading.RLock, repr=False, compare=False)
    _ended_before: int = 0  # how many of ``endings`` belong to the parts before the last pause

    @_in_turn
    def start(self, destination: Path, *, include_system_audio: bool = False) -> None:
        if self.process is not None or self.paused:
            raise AudioError("A recording is already in progress")
        self._ended_before, self._appended = 0, False
        self.endings, self.full, self.was_full = [], None, False
        self._call_too = include_system_audio
        self._system_audio_app = (
            systap.app_bundle(self.config.system_audio_app) if include_system_audio else ""
        )
        self._begin(destination)

    @_in_turn
    def pause(self) -> float:
        """Stop capturing, keeping the recording open: the seconds of audio it has so far.

        Everything that listens is ended, not muted: the microphone is let go (its light goes
        out) and the call's capture stops, exactly as when the recording ends.
        """

        if self.process is None or self.destination is None:
            raise AudioError("No recording is in progress")
        destination = self.destination
        try:
            self._end()
        finally:
            self.paused, self.destination = True, destination
            self._ended_before = len(self.endings)
        return wavparts.end_part(destination, silence=wavparts.JOIN_SECONDS)

    @_in_turn
    def resume(self) -> None:
        """Go on recording at the end of the same file. Still paused if that fails."""

        if not self.paused or self.destination is None:
            raise AudioError("The recording isn't paused")
        destination = self.destination
        channels = 2 if self._call_too else self.config.channels
        sink = wavparts.next_part(destination, channels=channels, rate=self.config.sample_rate)
        try:
            self._begin(destination, sink)
        except BaseException:
            self.destination = destination
            wavparts.end_part(destination)  # the header's real sizes again
            raise
        finally:
            if sink is not None:
                sink.close()  # the recorder has its own handle on it
        self.paused, self._appended = False, self._appended or sink is not None
        self.was_full, self.full = self.was_full or self.full is not None, None

    def _begin(self, destination: Path, sink: BinaryIO | None = None) -> None:
        """Start capturing into ``destination``, or onto the end of it when ``sink`` is it."""

        if not shutil.which("ffmpeg"):
            raise FfmpegMissing
        destination.parent.mkdir(parents=True, exist_ok=True)
        monitor, tap = self._speaker_side(self._call_too)
        command = recording_command(
            destination, self.config, self._call_too, monitor, append=sink is not None
        )
        try:
            self.process = subprocess.Popen(
                command,
                stdin=tap.stdout if tap and tap.stdout else subprocess.DEVNULL,
                stdout=sink if sink is not None else subprocess.DEVNULL,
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
            self.process.wait(timeout=REFUSAL_SECONDS)
        except subprocess.TimeoutExpired:
            self._watch_errors(self.process)
            return
        error_bytes = self.process.stderr.read() if self.process.stderr else b""
        error = error_bytes.decode(errors="replace")
        self._stop_tap()
        self.process = None
        self.destination = None
        raise AudioError(error.strip() or "ffmpeg could not start recording")

    def _watch_errors(self, process: subprocess.Popen[bytes]) -> None:
        self._watch = _ErrorWatch(process, self.endings)

    def _note_ending(self, name: str, error: str | None) -> None:
        """Note an input that ended by itself (as _ErrorWatch does), once."""

        if self._watch is not None:
            self._watch.note(name, error)

    def _speaker_side(
        self, include_system_audio: bool
    ) -> tuple[str | None, subprocess.Popen[bytes] | None]:
        """A meeting's speaker side: (its source, the tap helper started for it, if any).

        The source is SYSTEM_AUDIO_PIPE for the tap helper's output, else a loopback device
        (macOS) or a sink monitor (Linux); (None, None) when the system audio isn't wanted.
        """

        monitor = None
        tap = None
        self.system_source = None
        if include_system_audio:
            helper = systap.available() if IS_MACOS else None
            if helper is not None:
                # The speaker side from a Core Audio process tap: no BlackHole, no routing.
                try:
                    tap = (
                        systap.start(helper, app=self._system_audio_app)
                        if self._system_audio_app
                        else systap.start(helper)
                    )
                except RuntimeError as exc:
                    raise NoCallSound(str(exc)) from exc
                monitor, self.system_source = SYSTEM_AUDIO_PIPE, "tap"
            else:
                if self._system_audio_app:
                    # Never every app's sound instead: the user chose one.
                    raise NoCallSound(
                        f"Empty “Record audio from one app” in {settings_page()}, Meetings, or use "
                        "macOS 14.2 or later with Talkies’ helper for the call’s sound."
                        if IS_MACOS
                        else f"Take system_audio_app out of config.toml. {ONE_APP_ON_A_MAC}"
                    )
                monitor = default_monitor_source()
                self.system_source = "loopback" if IS_MACOS else "monitor"
                self.monitor = None if IS_MACOS else monitor
                self._checked_at, self._call_moved = time.monotonic(), False
            if not monitor:
                raise NoCallSound(
                    "Meeting recording needs the speaker audio: install the Xcode Command Line "
                    "Tools (xcode-select --install) on macOS 14.2 or later, or install BlackHole "
                    "and route your output through it."
                    if IS_MACOS
                    else "No speaker monitor source was found; meeting recording was not started"
                )
        return monitor, tap

    @property
    def disk_full(self) -> bool:
        """Whether nothing more is written, as the disk is full."""

        errors = self._watch.errors if self._watch is not None else []
        return self.full is not None or any(disk_full(AudioError(line)) for line in errors)

    def speaker_problem(self, *, every: float = 10.0) -> str | None:
        """Why the speaker side of a meeting is no longer recorded, or None while it is.

        The tap helper can exit mid-call (ffmpeg then pads its side with silence, and the WAV
        looks fine). On Linux the call can move to another output (a headset plugged in), and
        the monitor recorded since the start no longer carries it; checked every ``every`` s.
        Where that output is gone (a headset unplugged), PipeWire moves this recording along with
        the call: so what counts is what is read now, not what was at the start.
        """

        tap = self.system_tap
        if self.process is None:
            return None
        if tap is not None and tap.poll() is not None:
            # Its pipe just ends: ffmpeg says nothing of it.
            self._note_ending("call", "The system audio helper stopped")
            return "The capture of the other side of the call stopped."
        if any(ending.get("input") == "call" for ending in self.endings[self._ended_before :]):
            return "The capture of the other side of the call stopped."  # its device failed
        if self.system_source != "monitor" or not self.monitor:
            return None
        now = time.monotonic()
        if now - self._checked_at >= every:
            self._checked_at = now
            call = call_monitor_source()
            self._call_moved = bool(
                call and call != self.monitor and call not in _sources_read_by(self.process.pid)
            )
        if self._call_moved:
            return "The call plays through another output than the one Talkies records."
        return None

    def _stop_tap(self) -> None:
        tap, self.system_tap = self.system_tap, None
        if tap is not None:
            systap.stop(tap)

    @_in_turn
    def abandon(self) -> None:
        """Drop the recording under way at once: its microphone is still being opened, and
        another is wanted. Its file is left, with nothing in it worth keeping."""

        process, watch = self.process, self._watch
        if process is None:
            return
        if watch is not None:
            watch.stopping.set()
        process.kill()
        process.wait()
        self._stop_tap()
        self.process = None
        self.destination = None
        self.monitor = None
        self._watch = None
        if watch is not None:
            watch.finish()

    @staticmethod
    def _wait_for_end(process: subprocess.Popen[bytes], destination: Path) -> None:
        """Until the interrupted ffmpeg has ended, which it is made to if it takes too long. The
        wait itself has no time limit: with one, Popen only looks every so often, and somebody
        waits for this at the end of every dictation."""

        ended = threading.Event()

        def insist() -> None:
            # ffmpeg heeds nothing while it waits for a device to open, and then there is no
            # recording to finish either.
            if ended.wait(STOP_SECONDS if _has_audio(destination) else UNOPENED_SECONDS):
                return
            if _has_audio(destination):
                process.terminate()
                if ended.wait(2):
                    return
            process.kill()

        threading.Thread(target=insist, name="talkies-ffmpeg-stop", daemon=True).start()
        try:
            process.wait()
        finally:
            ended.set()

    @_in_turn
    def stop(self) -> Path:
        if self.destination is None or (self.process is None and not self.paused):
            raise AudioError("No recording is in progress")
        destination = self.destination
        error = "" if self.paused else self._end()
        self.paused, self.destination = False, None
        if self.full is not None:
            if self._appended:
                with contextlib.suppress(OSError):
                    wavparts.end_part(destination)
            raise self.full
        if self._appended:
            wavparts.end_part(destination)
        if not destination.exists() or destination.stat().st_size <= 44:
            raise AudioError(error) if error else NothingRecorded("The recording was empty")
        return destination

    def _end(self) -> str:
        """End the capture under way, and what listens for it. What went wrong, if anything."""

        process, destination = self.process, self.destination
        tap, watch = self.system_tap, self._watch
        if tap is not None and tap.poll() is not None:  # it ended before the stop
            self._note_ending("call", "The system audio helper stopped")
        if watch is not None:
            watch.stopping.set()  # what ffmpeg says from here is about stopping
        process.send_signal(signal.SIGINT)
        self._wait_for_end(process, destination)
        self._stop_tap()
        self.process = None
        self.monitor = None
        self._watch = None
        error = "\n".join(watch.finish()).strip() if watch is not None else ""
        if disk_full(AudioError(error)):
            self.full = self.full or AudioError(error)
        return error


def _has_audio(path: Path) -> bool:
    try:
        return path.stat().st_size > 4096  # any WAV header, with room to spare
    except OSError:
        return False


class _ErrorWatch:
    """Reads one ffmpeg recording's error output while it records (a full pipe would stall
    it), and notes an input that fails mid-recording: ffmpeg says "[in#1/pulse @ ...] Error
    during demuxing: ..." and records on with the other (see recording_command)."""

    def __init__(self, process: subprocess.Popen[bytes], endings: list[dict] | None = None) -> None:
        # {"input": "microphone" | "call", "at": ISO time, "error": str | None}, in order: added
        # to those of the parts before a pause, whose inputs were opened anew since.
        self.endings: list[dict] = [] if endings is None else endings
        self._before = len(self.endings)
        self.errors: list[str] = []  # the last lines
        self.stopping = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        if process.stderr is not None:
            self._thread = threading.Thread(
                target=self._read, args=(process.stderr,), name="talkies-ffmpeg-errors", daemon=True
            )
            self._thread.start()

    def note(self, name: str, error: str | None) -> None:
        with self._lock:
            seen = self.endings[self._before :]
            if self.stopping.is_set() or any(ending["input"] == name for ending in seen):
                return
            LOG.warning("The %s input ended mid-recording: %s", name, error or "end of stream")
            self.endings.append(
                {
                    "input": name,
                    "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "error": error,
                }
            )

    def _read(self, stream: Any) -> None:
        for raw in iter(stream.readline, b""):
            line = raw.decode(errors="replace").strip()
            if not line:
                continue
            self.errors = [*self.errors[-19:], line]
            if found := _FAILED_INPUT_RE.match(line):
                index = int(found.group(1))
                self.note(
                    ("microphone", "call")[index] if index < 2 else f"input {index}", found.group(2)
                )

    def finish(self) -> list[str]:
        """ffmpeg's last error lines, once it has exited and they are all read."""

        if self._thread is not None:
            self._thread.join(2.0)
        return list(self.errors)


RECORDERS = ("ffmpeg", "pyav")  # those that can be chosen; "native" is automatic on a Mac
RECORDER_NAMES = {
    "native": "Talkies' microphone helper",
    "pyav": "PyAV (in-process)",
    "ffmpeg": "the ffmpeg program",
}


def recorder_kind(
    config: AudioConfig,
    *,
    environ: dict[str, str] | None = None,
    macos: bool | None = None,
) -> str:
    """native | ffmpeg | pyav: which recorder records, chosen once when the service starts.

    TALKIES_RECORDER, else [audio] recorder, picks ffmpeg or PyAV outright. "auto" is the
    ffmpeg program on Linux. On a Mac it is Talkies' own microphone helper (mic.py), with PyAV
    where that can't be built: ffmpeg's avfoundation input loses 11 to 13% of all sound there
    (native/mic.swift says how), so the program records only when it is chosen.
    """

    environ = os.environ if environ is None else environ
    macos = IS_MACOS if macos is None else macos
    choice = (environ.get("TALKIES_RECORDER") or config.recorder or "auto").strip().lower()
    if choice in RECORDERS:
        return choice
    if choice != "auto":
        LOG.warning("Unknown recorder %r; choosing one automatically", choice)
    return "native" if macos else "ffmpeg"


def recorder_choices(
    *,
    environ: dict[str, str] | None = None,
    which: callable = shutil.which,
    macos: bool | None = None,
) -> list[str]:
    """The recorders Settings offers here: "auto", ffmpeg where its binary is, and PyAV where
    its FFmpeg libraries open this system's microphones (avfoundation, pulse). With
    TALKIES_RECORDER set, only that one: it overrides the setting."""

    environ = os.environ if environ is None else environ
    forced = (environ.get("TALKIES_RECORDER") or "").strip().lower()
    if forced:
        return [forced if forced in RECORDERS else "auto"]  # as recorder_kind reads it
    macos = IS_MACOS if macos is None else macos
    return [
        "auto",
        *(["ffmpeg"] if which("ffmpeg") else []),
        *(["pyav"] if _pyav_records("avfoundation" if macos else "pulse") else []),
    ]


@functools.cache
def _pyav_records(kind: str) -> bool:
    """PyAV is installed with the input format ``kind`` (asked once: importing it takes a
    moment)."""

    try:
        import av
    except ImportError:
        return False
    return kind in av.formats_available


def make_recorder(config: AudioConfig) -> AudioRecorder:
    kind = recorder_kind(config)
    LOG.info("Recording with %s", RECORDER_NAMES[kind])
    if kind == "ffmpeg" and IS_MACOS:
        LOG.warning("The ffmpeg program loses about a tenth of the microphone's sound on a Mac")
    if kind == "native":
        from .mic import NativeRecorder

        return NativeRecorder(config)
    if kind == "pyav":
        from .capture import PyAVRecorder

        return PyAVRecorder(config)
    return AudioRecorder(config)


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
