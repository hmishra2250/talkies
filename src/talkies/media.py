"""The speakers: quiet while the user dictates, a short cue when recording starts and stops.

What "quiet" means is the user's choice (``behavior.other_sound``): nothing, turned down, muted,
or paused. hush.py does each, and undoes exactly what it did.

The work runs on one background thread, in order, so starting a recording never waits for it,
and the start cue plays before the hush and the stop cue after it is undone. A small file records
what is in effect, so a crash or a forced quit is undone at the next start.

The cues are two soft tones, rising to start and falling to stop, written as WAV files on first
use (no sound theme needed on Linux). macOS plays them in-process with NSSound (afplay costs
0.85 s a call); Linux starts pw-play, paplay or aplay. Either way the worker waits only as long
as the cue lasts before the next step, so the hush follows the cue at once.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import struct
import subprocess
import time
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

from .hush import LinuxSound, MacSound
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

# Music that a crash left paused starts again only this soon after: hours later it would be a
# surprise, not a restoration. The volume and the mute are always put back.
RESUME_AFTER_CRASH_SECONDS = 300.0


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    # In English: pactl answers "Mute: no" in the user's language otherwise.
    env = {**os.environ, "LC_ALL": "C"}
    return subprocess.run(command, capture_output=True, text=True, timeout=5, check=False, env=env)


def _spawn(command: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _mac_sound(path: Path) -> object:
    from AppKit import NSSound

    return NSSound.alloc().initWithContentsOfFile_byReference_(str(path), True)


CUE_RATE = 44100
# (frequency in Hz, seconds) per note: a rising fifth to start, falling to stop.
CUES: dict[str, list[tuple[float, float]]] = {
    "start": [(587.33, 0.07), (880.0, 0.09)],
    "stop": [(880.0, 0.07), (587.33, 0.09)],
}
CUE_VERSION = 1  # bump when the tones change, so new files are written


def write_cue(path: Path, notes: list[tuple[float, float]], volume: float = 0.18) -> None:
    """A soft cue: sine notes with a short fade in and out, so nothing clicks."""

    frames = bytearray()
    for frequency, seconds in notes:
        count = int(CUE_RATE * seconds)
        fade = int(CUE_RATE * 0.012)
        for index in range(count):
            envelope = min(1.0, index / fade, (count - index) / fade)
            value = volume * envelope * math.sin(2 * math.pi * frequency * index / CUE_RATE)
            frames += struct.pack("<h", int(value * 32767))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with wave.open(str(temporary), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(CUE_RATE)
        out.writeframes(bytes(frames))
    temporary.replace(path)


def player() -> list[str] | None:
    """A command that plays a WAV file (Linux)."""

    for command in (["pw-play"], ["paplay"], ["aplay", "-q"]):
        if shutil.which(command[0]):
            return command
    return None


def can_play() -> bool:
    return IS_MACOS or player() is not None


class Speakers:
    def __init__(self, marker: Path, sounds: Path | None = None) -> None:
        self.marker = marker
        self.sounds = sounds or marker.parent / "sounds"
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="talkies-speakers")
        self._mac_sounds: dict[str, object] = {}
        self._players: list[subprocess.Popen[bytes]] = []
        self._hushed = False  # by this process, rather than one that crashed

    def prepare(self) -> Future[None]:
        """Write the cues and load them, so the first one plays without delay."""

        return self._worker.submit(self._guard, self._prepare)

    def _prepare(self) -> None:
        for cue in CUES:
            path = self._cue_path(cue)
            if IS_MACOS and cue not in self._mac_sounds:
                self._mac_sounds[cue] = _mac_sound(path)

    def _cue_path(self, cue: str) -> Path:
        path = self.sounds / f"{cue}-v{CUE_VERSION}.wav"
        if not path.exists():
            write_cue(path, CUES[cue])
        return path

    def play(self, cue: str) -> Future[None]:
        return self._worker.submit(self._guard, lambda: self._play(cue))

    def preview_tones(self) -> Future[None]:
        """An explicit sample on the sound worker. Playback failures reach the page."""

        def play_pair() -> None:
            self._play("start", preview=True)
            time.sleep(0.12)
            self._play("stop", preview=True)

        return self._worker.submit(play_pair)

    def meeting_prompt(self, word: Literal["starting", "stopped"]) -> None:
        """Play a fixed phrase with the capture lock held and all recording inputs closed.

        Do not queue speech on the tone worker: it could play during the meeting or the
        next dictation. A broken player must never prevent recording or saving.
        """

        path = Path(__file__).with_name("assets") / f"{word}.wav"
        try:
            if IS_MACOS:
                sound = _mac_sound(path)
                if sound.play():
                    # In the daemon there is no AppKit event loop to clear isPlaying
                    # at the end. Leave a little room for the output device to start.
                    try:
                        time.sleep(min(2.0, sound.duration() + 0.12))
                    finally:
                        sound.stop()
            elif command := player():
                # PulseAudio can take two seconds to drain even a one-second clip.
                subprocess.run([*command, str(path)], capture_output=True, timeout=2.5, check=True)
        except Exception:
            LOG.warning("Could not play the recording prompt", exc_info=True)

    def _play(self, cue: str, *, preview: bool = False) -> None:
        command = None if IS_MACOS else player()
        if not IS_MACOS and command is None:
            raise OSError("No audio player found. Install pw-play, paplay or aplay.")
        path = self._cue_path(cue)
        if IS_MACOS:
            sound = self._mac_sounds.get(cue) or _mac_sound(path)
            self._mac_sounds[cue] = sound  # kept: a released NSSound stops playing
            if sound is None:
                raise OSError("The recording tone could not be loaded.")
            sound.stop()
            if not sound.play():
                raise OSError("The audio output could not play the recording tone.")
        elif preview:
            # A successfully spawned player may still fail to open its output device.
            # Only a preview waits for it to exit. Normal cues must not delay the hush.
            try:
                subprocess.run([*command, str(path)], capture_output=True, timeout=2.5, check=True)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                raise OSError("The audio output could not play the recording tone.") from exc
            return
        else:
            self._players = [process for process in self._players if process.poll() is None]
            self._players.append(_spawn([*command, str(path)]))
        time.sleep(sum(seconds for _frequency, seconds in CUES[cue]) + 0.03)

    def hush(self, how: str) -> Future[None]:
        """Quiet other sound: ``how`` is one of config.OTHER_SOUND."""

        return self._worker.submit(self._guard, lambda: self._hush(how))

    def restore(self) -> Future[None]:
        """Undo what hush did, if anything; safe to call at any time."""

        return self._worker.submit(self._guard, self._restore)

    @staticmethod
    def _guard(action) -> None:
        try:
            action()
        except Exception:
            LOG.warning("Could not change what is playing", exc_info=True)

    @staticmethod
    def _sound() -> LinuxSound | MacSound:
        return MacSound(_run) if IS_MACOS else LinuxSound(_run)

    def _hush(self, how: str) -> None:
        if self.marker.exists():
            if self._hushed:
                return  # quiet already
            self._restore()  # what was away the last time (a headset) may be back
        self._sound().hush(how, self._remember)

    def _restore(self) -> None:
        mine, self._hushed = self._hushed, False
        try:
            done = json.loads(self.marker.read_text(encoding="utf-8"))
        except OSError:
            return
        except ValueError:
            done = None
        if isinstance(done, dict):
            crashed = time.time() - float(done.get("at") or 0)
            if not mine and not 0 <= crashed <= RESUME_AFTER_CRASH_SECONDS:
                done.pop("players", None)
            try:
                self._sound().restore(done)
            except (OSError, subprocess.SubprocessError) as exc:
                # The output is not connected: its volume is put back when it is. The players
                # have been told by now.
                LOG.info("Could not put the sound back yet: %s", exc)
                self._write({key: value for key, value in done.items() if key != "players"})
                return
        self.marker.unlink(missing_ok=True)

    def _remember(self, done: dict[str, Any]) -> None:
        self._hushed = True
        self._write({"at": time.time(), **done})

    def _write(self, state: dict[str, Any]) -> None:
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(json.dumps(state), encoding="utf-8")
