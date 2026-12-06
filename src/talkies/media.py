"""Quiet the speakers while the user dictates, and bring them back afterwards.

Wispr Flow, Superwhisper and VoiceInk stop music and videos while you dictate, so they neither
talk over you nor leak into the microphone. Pausing players is not reliable here: on macOS the
now-playing controls are private (and restricted since macOS 15.4), and a play/pause key press
could just as well start music that was stopped. Muting the output device is reliable on both
platforms, so Talkies mutes it, and unmutes it only if it was Talkies that muted it.

The work runs on one background thread, in order, so starting a recording never waits for it.
A small file records a mute in effect, so a crash or a forced quit is undone at the next start.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

# Muted only if it was not muted already; prints the state it found.
_MAC_MUTE = """
set found to output muted of (get volume settings)
if found is false then set volume with output muted
return found as text
"""
_MAC_UNMUTE = "set volume without output muted"


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)


class OutputMuter:
    def __init__(self, marker: Path) -> None:
        self.marker = marker
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="talkies-mute")

    def mute(self) -> Future[None]:
        return self._worker.submit(self._guard, self._mute)

    def restore(self) -> Future[None]:
        return self._worker.submit(self._guard, self._restore)

    @staticmethod
    def _guard(action) -> None:
        try:
            action()
        except Exception:
            LOG.warning("Could not change the speaker mute", exc_info=True)

    def _mute(self) -> None:
        if self.marker.exists():
            return  # already muted by Talkies
        if IS_MACOS:
            result = _run(["osascript", "-e", _MAC_MUTE])
            # "missing value": a device without a mute control (some HDMI and USB outputs).
            if result.returncode == 0 and result.stdout.strip() == "false":
                self._remember({"device": "default"})
            return
        if not shutil.which("pactl"):
            return
        sink = _run(["pactl", "get-default-sink"]).stdout.strip()
        if not sink:
            return
        unmuted = _run(["pactl", "get-sink-mute", sink]).stdout.strip().endswith("no")
        if unmuted and _run(["pactl", "set-sink-mute", sink, "1"]).returncode == 0:
            self._remember({"device": sink})

    def _restore(self) -> None:
        try:
            muted = json.loads(self.marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if IS_MACOS:
            _run(["osascript", "-e", _MAC_UNMUTE])
        elif shutil.which("pactl"):
            _run(["pactl", "set-sink-mute", str(muted.get("device")), "0"])
        self.marker.unlink(missing_ok=True)

    def _remember(self, state: dict[str, str]) -> None:
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(json.dumps(state), encoding="utf-8")
