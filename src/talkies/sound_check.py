"""A deliberate, short check of the same two inputs a meeting would use.

Only level numbers survive a read. No recording or transcription is created. Session IDs keep
late browser requests from reopening inputs after Stop, a page change or a recording starting.
"""

from __future__ import annotations

import contextlib
import os
import select
import threading
import time
import uuid
from dataclasses import replace
from typing import Any

from . import systap
from .audio import SYSTEM_AUDIO_PIPE, AudioError, AudioRecorder, recorder_kind
from .mic_meter import UNASKED_SECONDS, MicMeter, Source, _FfmpegSource, open_microphone
from .platform import IS_MACOS

SECONDS = 20.0


def _open_input(device: str, config: Any) -> Source:
    # Pulse in PyAV can wait indefinitely inside a read. Use the finite pipe reader for the
    # same device when that recorder is selected on Linux, so Stop can release the input.
    if not IS_MACOS and recorder_kind(config) == "pyav":
        try:
            return _FfmpegSource(device)
        except AudioError as exc:
            raise AudioError("Install ffmpeg to check sound on Linux with this recorder.") from exc
    return open_microphone(device, config)


class _TapSource:
    def __init__(self, process: Any) -> None:
        self.process = process

    def read(self) -> bytes | None:
        stream = self.process.stdout
        if not select.select([stream], [], [], 0.1)[0]:
            return b""
        return os.read(stream.fileno(), 8192) or None

    def close(self) -> None:
        try:
            systap.stop(self.process)
        finally:
            if self.process.stdout is not None:
                self.process.stdout.close()


class SoundCheck:
    def __init__(self, service: Any, *, clock: Any = time.monotonic) -> None:
        self.service = service
        self.clock = clock
        self._lock = threading.RLock()
        self._id = ""
        self._state = "idle"
        self._meters: dict[str, MicMeter] = {}
        self._closing: list[MicMeter] = []
        self._sources: dict[str, str] = {}
        self._permissions: dict[str, str] = {}
        self._last: dict[str, Any] = {}
        self._asked = self._began = 0.0
        self._timer: threading.Timer | None = None

    def start(self) -> dict[str, Any]:
        with self.service._capture_lock, self._lock:
            if self.service.first_run.previewing:
                raise RuntimeError("Wait until the recording prompts have finished playing.")
            self.stop()
            self._closing = [
                meter for meter in [*self._closing, *self._meters.values()] if meter.in_use
            ]
            self.service.first_run.meter.stop()
            # Resolve the microphone just as a recording does. Keep both selections fixed for
            # this check, even if Settings changes while the inputs are opening.
            microphone = self.service._recording_microphone()
            config = replace(self.service.config.audio)
            self._sources = {
                "microphone": microphone,
                "call": config.system_audio_app or "Meeting output (finding the source)",
            }
            sources = self._sources
            self._permissions = {}
            permissions = self._permissions
            self._meters = {
                "microphone": MicMeter(
                    lambda _device: _open_input(microphone, config),
                    clock=self.clock,
                ),
                "call": MicMeter(
                    lambda _device: self._open_call(config, sources, permissions),
                    clock=self.clock,
                ),
            }
            self._id = uuid.uuid4().hex
            self._state = "checking"
            self._last = {}
            self._asked = self._began = self.clock()
            token = self._id
            self._timer = threading.Timer(SECONDS, lambda: self.stop(token, state="finished"))
            self._timer.daemon = True
            self._timer.start()
            return self.read(token)

    def _open_call(
        self, config: Any, sources: dict[str, str], permissions: dict[str, str]
    ) -> Source:
        # Use a separate recorder only to choose/open the exact speaker source. Its recording
        # entry points are never called and it never gets a file path.
        recorder = AudioRecorder(config)
        recorder._system_audio_app = systap.app_bundle(config.system_audio_app)
        device, tap = recorder._speaker_side(True)
        if device == SYSTEM_AUDIO_PIPE and tap is not None:
            sources["call"] = (
                f"Only {config.system_audio_app}" if config.system_audio_app else "All system audio"
            )
            source = _TapSource(tap)
            try:
                # One read-only preflight for this native tap, never per meter poll. A
                # loopback device or Linux monitor does not use this permission.
                if IS_MACOS:
                    permissions["call"] = systap.permission()
            except Exception:
                source.close()
                raise
            return source
        assert device is not None
        sources["call"] = device
        return _open_input(device, config)

    @property
    def running(self) -> bool:
        with self._lock:
            self._closing = [meter for meter in self._closing if meter.in_use]
            return (
                self._state == "checking"
                or bool(self._closing)
                or any(meter.in_use for meter in self._meters.values())
            )

    def read(self, token: str) -> dict[str, Any]:
        with self._lock:
            if token != self._id or not token:
                return {"ok": True, "state": "stopped"}
            now = self.clock()
            if self._state == "checking":
                if now - self._began >= SECONDS:
                    self.stop(token, state="finished")
                elif now - self._asked > UNASKED_SECONDS:
                    self.stop(token)
                else:
                    self._asked = now
                    self._last = {
                        name: {
                            **meter.read(name),
                            "source": self._sources[name],
                            **(
                                {"permission": self._permissions[name]}
                                if name in self._permissions
                                else {}
                            ),
                        }
                        for name, meter in self._meters.items()
                    }
            return {
                "ok": True,
                "id": token,
                "state": self._state,
                "remaining": max(0, round(SECONDS - (now - self._began))),
                **self._last,
            }

    def stop(self, token: str = "", *, state: str = "stopped") -> dict[str, Any]:
        with self._lock:
            if token and token != self._id:
                return {"ok": True, "state": "stopped"}
            self._state = state
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            for meter in self._meters.values():
                with contextlib.suppress(Exception):
                    meter.stop()
            return {"ok": True, "state": state}


def command(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    action = request.get("action")
    if action not in {"start", "read", "stop"}:
        raise ValueError("Choose start, read or stop for the sound check")
    token = str(request.get("id") or "")
    check = service.sound_check
    if action == "stop":
        # A delayed stop from an older page must not end a newer check.
        return check.stop(token) if token else {"ok": True, "state": "stopped"}
    if not service._capture_lock.acquire(blocking=False):
        return {"ok": False, "error": "Wait until Talkies has finished starting or stopping."}
    try:
        if service.active:
            check.stop()
            return {"ok": False, "error": "Finish the recording before checking sound."}
        return check.start() if action == "start" else check.read(token)
    finally:
        service._capture_lock.release()


READS: dict[str, str] = {}
WRITES = {"/api/meeting/sound-check": ("meeting_sound_check", ("action", "id"))}
COMMANDS = {"meeting_sound_check": command}
