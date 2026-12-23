"""Quieting what else is playing while the user dictates, and putting it back exactly.

Four ways (``behavior.other_sound``): leave it alone, turn it down, mute it, or pause it. Each
step says what it changed in a small dict, which ``media.Speakers`` keeps in a file, so that a
crash or a forced quit is undone at the next start.

- **Lower** sets the output's volume to a quarter of what it was. The volume put back is the
  one read, not a rounded one: AppleScript speaks in whole percents, and 15 steps of 16 (93.75)
  would come back as 94, so on a Mac Core Audio is asked instead. A volume the user moved in the
  meantime is theirs, and is left.
- **Mute** is what Talkies did before there was a choice.
- **Pause** mutes too, then pauses the players that can be told to pause and be asked whether
  they were playing: every MPRIS player on Linux (Spotify, VLC, browsers), and Music, TV and
  Spotify on a Mac. The mute is for the rest. A Mac browser's video can't be paused reliably:
  macOS keeps its now-playing controls private, and the play/pause key would just as well start
  music that was stopped.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from .config import OTHER_SOUND

LEAVE, LOWER, MUTE, PAUSE = OTHER_SOUND
LOWER_TO = 0.25  # of the volume it was
# Two readings of one volume: some outputs have only 16 steps, and land near what was asked.
SAME_VOLUME = 0.04

Run = Callable[[list[str]], subprocess.CompletedProcess[str]]
# What was changed, as far as it got: called after each step, before the next can fail.
Remember = Callable[[dict[str, Any]], None]


# ---- Linux: PulseAudio or PipeWire's pactl, and players over D-Bus (MPRIS) ----------------------

MPRIS = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
# A stand-in for whichever player was used last, and the players of a phone.
NOT_PLAYERS = ("playerctld", "kdeconnect")


class LinuxSound:
    def __init__(self, run: Run) -> None:
        self.run = run

    def hush(self, how: str, remember: Remember) -> None:
        done: dict[str, Any] = {}
        sink = self._default_sink()
        if sink and how == LOWER:
            volumes = self._volumes(sink)
            lowered = [round(volume * LOWER_TO) for volume in volumes]
            if any(volumes):
                done |= {"device": sink, "volume": volumes, "lowered": lowered}
                remember(done)
                self._set_volumes(sink, lowered)
        elif sink and how in {MUTE, PAUSE}:
            unmuted = self.run(["pactl", "get-sink-mute", sink]).stdout.strip().endswith("no")
            if unmuted and self.run(["pactl", "set-sink-mute", sink, "1"]).returncode == 0:
                done |= {"device": sink, "muted": True}
                remember(done)
        if how == PAUSE and (players := self._playing()):
            done |= {"players": players}
            remember(done)
            for player in players:
                self._tell(player, "Pause")

    def restore(self, done: dict[str, Any]) -> None:
        # First, as the volume of an output unplugged since can't be put back.
        for player in done.get("players") or []:
            if self._status(player) == "Paused":  # not one stopped, or started again, since
                self._tell(player, "Play")
        sink = str(done.get("device") or "")
        if not sink or not shutil.which("pactl"):
            return
        if "volume" not in done:
            if self.run(["pactl", "set-sink-mute", sink, "0"]).returncode:
                raise OSError(f"The output {sink} is not connected")
            return
        now = self._volumes(sink)
        if not now:
            raise OSError(f"The output {sink} is not connected")
        if now == done.get("lowered"):
            self._set_volumes(sink, done["volume"])

    def _default_sink(self) -> str:
        if not shutil.which("pactl"):
            return ""
        return self.run(["pactl", "get-default-sink"]).stdout.strip()

    def _volumes(self, sink: str) -> list[int]:
        """Each channel's volume as PulseAudio counts it (65536 is 100%): exact, and a balance
        between left and right survives."""

        said = self.run(["pactl", "get-sink-volume", sink]).stdout
        return [int(volume) for volume in re.findall(r"(\d+)\s*/\s*\d+%", said)]

    def _set_volumes(self, sink: str, volumes: list[int]) -> None:
        self.run(["pactl", "set-sink-volume", sink, *map(str, volumes)])

    def _bus(self, *arguments: str) -> str:
        done = self.run(["busctl", "--user", "--no-pager", "--timeout=2", *arguments])
        return done.stdout if done.returncode == 0 else ""

    def _playing(self) -> list[str]:
        if not shutil.which("busctl"):
            return []
        names = [line.split()[0] for line in self._bus("--no-legend", "list").splitlines() if line]
        players = [
            name
            for name in names
            if name.startswith(MPRIS) and not name.removeprefix(MPRIS).startswith(NOT_PLAYERS)
        ]
        return [player for player in players if self._status(player) == "Playing"]

    def _status(self, player: str) -> str:
        said = self._bus("get-property", player, MPRIS_PATH, MPRIS + "Player", "PlaybackStatus")
        return said.strip().removeprefix("s ").strip('"')

    def _tell(self, player: str, what: str) -> None:
        self._bus("call", player, MPRIS_PATH, MPRIS + "Player", what)


# ---- macOS: Core Audio for the volume, AppleScript for the mute and the players -----------------

# Muted only if it was not muted already; prints the state it found.
MAC_MUTE = """
set found to output muted of (get volume settings)
if found is false then set volume with output muted
return found as text
"""
MAC_UNMUTE = "set volume without output muted"
DEFAULT_OUTPUT = "default"  # whichever is in use when it is unmuted (all an older file says)
# Players with a "player state" to ask. Asking macOS about one that isn't open neither opens it
# nor prompts; the first pause of each asks the user to let Talkies control it.
MAC_PLAYERS = ("com.apple.Music", "com.apple.TV", "com.spotify.client")
MAC_TELL_PLAYERS = """
function run(argv) {
  const [from, what, ...ids] = argv;
  return JSON.stringify(ids.filter((id) => {
    try {
      const player = Application(id);
      if (!player.running() || player.playerState() !== from) return false;
      player[what]();
      return true;
    } catch (error) { return false; }  // not installed, or not allowed
  }));
}
"""


class MacOutputs:
    """The outputs' volume and mute, by each device's own id, so that a headset plugged in
    meanwhile doesn't get what was the speakers'. Raises OSError for an output that is not
    connected, or has no such control (some HDMI and USB ones)."""

    # What the volume keys move (kAudioHardwareServiceDeviceProperty_VirtualMainVolume).
    VOLUME, MUTED = "vmvc", "mute"

    def __init__(self) -> None:
        from .meetings import _CoreAudio, _fourcc

        self.core, self.fourcc = _CoreAudio(), _fourcc
        ctypes = self.ctypes = self.core.ctypes
        self.kinds = {self.VOLUME: ctypes.c_float, self.MUTED: ctypes.c_uint32}
        self.core.audio.AudioObjectSetPropertyData.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(self.core.Address), ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
        ]  # fmt: skip

    def current(self) -> str:
        """The id of the output in use."""

        return self._uid(self.core.get(self.core.SYSTEM_OBJECT, "dOut", self.ctypes.c_uint32))

    def _uid(self, device: int) -> str:
        ctypes, foundation = self.ctypes, self.core.foundation
        text = ctypes.c_void_p(self.core.get(device, "uid ", ctypes.c_void_p))
        buffer = ctypes.create_string_buffer(1024)
        foundation.CFStringGetCString(text, buffer, len(buffer), 0x08000100)  # UTF-8
        foundation.CFRelease(text)
        return buffer.value.decode()

    def _find(self, uid: str) -> int:
        for device in self.core.ids(self.core.SYSTEM_OBJECT, "dev#"):
            if self._uid(device) == uid:
                return device
        raise OSError(f"The output {uid} is not connected")

    def get(self, uid: str, what: str) -> float:
        value = self.kinds[what]()
        size = self.ctypes.c_uint32(self.ctypes.sizeof(value))
        self._ask(
            self.core.audio.AudioObjectGetPropertyData, uid, what, self.ctypes.byref(size), value
        )
        return value.value

    def set(self, uid: str, what: str, to: float) -> None:
        value = self.kinds[what](to)
        size = self.ctypes.sizeof(value)
        self._ask(self.core.audio.AudioObjectSetPropertyData, uid, what, size, value)

    def _ask(self, call: Any, uid: str, what: str, size: Any, value: Any) -> None:
        address = self.core.Address(self.fourcc(what), self.fourcc("outp"), 0)
        by = self.ctypes.byref
        status = call(self._find(uid), by(address), 0, None, size, by(value))
        if status:
            raise OSError(status, f"The output {uid} has no {what!r}")


class MacSound:
    def __init__(self, run: Run) -> None:
        self.run = run

    def outputs(self) -> MacOutputs:
        return MacOutputs()

    def hush(self, how: str, remember: Remember) -> None:
        done: dict[str, Any] = {}
        if how == LOWER:
            outputs = self.outputs()
            output = outputs.current()
            before = outputs.get(output, outputs.VOLUME)
            if before <= 0:
                return
            done = {"device": output, "volume": before, "lowered": before * LOWER_TO}
            remember(done)
            outputs.set(output, outputs.VOLUME, before * LOWER_TO)
            # As near as the output came to it.
            remember(done | {"lowered": outputs.get(output, outputs.VOLUME)})
        elif how in {MUTE, PAUSE}:
            output = self._current()  # asked first: nothing may fail once it is muted
            result = self.run(["osascript", "-e", MAC_MUTE])
            # "missing value": a device without a mute control (some HDMI and USB outputs).
            if result.returncode == 0 and result.stdout.strip() == "false":
                done = {"device": output, "muted": True}
                remember(done)
        if how == PAUSE and (players := self._tell("playing", "pause", MAC_PLAYERS)):
            remember(done | {"players": players})

    def restore(self, done: dict[str, Any]) -> None:
        # First, as the volume of an output unplugged since can't be put back.
        if players := done.get("players"):
            self._tell("paused", "play", players)
        output = str(done.get("device") or "")
        if "volume" in done:
            outputs = self.outputs()
            now = outputs.get(output, outputs.VOLUME)
            if abs(now - float(done["lowered"])) <= SAME_VOLUME:
                outputs.set(output, outputs.VOLUME, float(done["volume"]))
        elif output in {DEFAULT_OUTPUT, self._current()}:
            self.run(["osascript", "-e", MAC_UNMUTE])
        elif output:
            outputs = self.outputs()
            outputs.set(output, outputs.MUTED, 0)

    def _current(self) -> str:
        try:
            return self.outputs().current()
        except (OSError, ValueError):
            return DEFAULT_OUTPUT

    def _tell(self, state: str, what: str, players: Any) -> list[str]:
        """Pause or play the ``players`` found in ``state``; those it was done to."""

        command = ["osascript", "-l", "JavaScript", "-e", MAC_TELL_PLAYERS, state, what]
        result = self.run([*command, *map(str, players)])
        try:
            told = json.loads(result.stdout or "[]")
        except ValueError:
            return []
        return [str(player) for player in told]
