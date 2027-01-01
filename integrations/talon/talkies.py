"""Copy beside talkies.talon in Talon's user folder to control Talkies by voice."""

import os
import subprocess
import threading
from pathlib import Path

from talon import Module, app, settings

mod = Module()
mod.setting(
    "talkies_executable",
    type=str,
    default="",
    desc="Absolute path to your installed Talkies executable",
)
COMMANDS = {
    "start": ("start", "--mode", "dictation"),
    "stop": ("stop",),
    "pause": ("pause",),
    "resume": ("resume",),
    "cancel": ("cancel",),
    "undo": ("undo-paste",),
    "exact": ("mode", "Exact"),
    "everyday": ("mode", "Everyday"),
    "clear": ("mode", "--clear"),
    "next": ("cue", "next"),
    "back": ("cue", "back"),
}
_busy = threading.Lock()


def _run(executable, arguments):
    try:
        result = subprocess.run(
            [executable, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        if result.returncode:
            app.notify("Talkies could not complete that command. Check the Talkies window.")
    except (OSError, subprocess.TimeoutExpired):
        app.notify("Talkies did not complete that command. Check its state before trying again.")
    finally:
        _busy.release()


@mod.action_class
class Actions:
    def talkies_control(command: str):
        """Run one of the fixed Talkies controls using the explicitly configured executable."""
        if command not in COMMANDS:
            raise ValueError("Unknown Talkies control")
        executable = settings.get("user.talkies_executable")
        if (
            not executable
            or not Path(executable).is_absolute()
            or not Path(executable).is_file()
            or not os.access(executable, os.X_OK)
        ):
            app.notify(
                "Set user.talkies_executable to the absolute path reported by command -v talkies."
            )
            return
        if not _busy.acquire(blocking=False):
            app.notify("The previous Talkies command is still finishing.")
            return
        try:
            threading.Thread(target=_run, args=(executable, COMMANDS[command]), daemon=True).start()
        except RuntimeError:
            _busy.release()
            app.notify("Talkies could not start that control. Try again.")
