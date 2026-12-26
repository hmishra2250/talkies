"""Reading a window's text from its pixels on a Mac, when Accessibility gives none: the
talkies-ocr helper.

context.py spells names as the window being dictated into shows them, read through
Accessibility. Electron and other custom-drawn apps, remote desktops, PDFs and images expose
little or nothing there. With ``behavior.screen_ocr`` on (off by default; Settings, "Reads the
screen when an app shows no text"), a dictation into such an app has talkies-ocr
(native/ocr.swift) capture the app's front window with ScreenCaptureKit and recognise its text
with Apple's Vision framework, on this Mac. The image is never saved; the text reaches the
daemon on a pipe, which keeps only the names and terms in it for that one dictation.

It needs the Screen Recording permission, which macOS asks Talkies for once, when the switch is
turned on; without it there is simply no OCR. Built with swiftc like talkies-systap (into the
data folder, or signed in Talkies.app's Contents/Helpers). Linux has no OCR: its context comes
from AT-SPI (linux_context.py), and taking a picture of the screen on Wayland asks the user each
time.
"""

from __future__ import annotations

import json
import logging
import subprocess
from importlib import resources
from pathlib import Path

from . import systap
from .config import data_dir
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

HELPER_NAME = "talkies-ocr"
TIMEOUT = 2.5  # seconds for a capture and its recognition (about 0.2-0.8 s on Apple silicon)
# System Settings > Privacy & Security > Screen & System Audio Recording
PERMISSION_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
# Accessibility text this short, besides the window's title, counts as none.
TOO_LITTLE = 40


def helper_path() -> Path:
    from .macos_bundle import bundled_helper

    return bundled_helper(HELPER_NAME) or data_dir() / "bin" / HELPER_NAME


def _source() -> bytes:
    return resources.files("talkies").joinpath("native/ocr.swift").read_bytes()


def build(*, force: bool = False) -> Path | None:
    """The helper, compiled if missing or changed (macOS 14.2+, as talkies-systap)."""

    if not systap.supported():
        return None
    return systap.build_tool(HELPER_NAME, _source(), helper_path(), force=force)


def available(*, retry: bool = False) -> Path | None:
    try:
        return build(force=retry)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare %s", HELPER_NAME)
        return None


def permission(path: Path | None = None) -> str:
    """authorized | denied | unknown (no helper), without asking."""

    path = path or helper_path()
    if not IS_MACOS or not path.exists():
        return "unknown"
    try:
        done = subprocess.run(
            [str(path), "--preflight"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    answer = done.stdout.strip()
    return answer if answer in {"authorized", "denied"} else "unknown"


def request_permission() -> str:
    """Ask macOS for Screen Recording (its prompt, once; System Settings after that)."""

    path = available()
    if path is None:
        return "unknown"
    try:
        done = subprocess.run(
            [str(path), "--request"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    answer = done.stdout.strip()
    return answer if answer in {"authorized", "denied"} else "unknown"


def read(pid: str | None, window: int | None, *, timeout: float = TIMEOUT) -> list[str]:
    """The lines of text in the window dictated into (``window``, the app ``pid``'s), top to
    bottom; [] without the helper, the permission, or that window still on screen."""

    if not IS_MACOS or not pid or window is None:
        return []
    path = helper_path()
    if not path.exists():
        return []
    try:
        done = subprocess.run(
            [str(path), "--pid", str(int(pid)), "--window", str(int(window))],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        lines = json.loads(done.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [str(line) for line in lines if line] if isinstance(lines, list) else []


def too_little(parts: list[str], title: str = "") -> bool:
    """Whether Accessibility gave next to nothing: the window's title and a few words at most."""

    return sum(len(part) for part in parts if part != title) < TOO_LITTLE


def read_file(image: Path) -> list[str]:
    """Read an explicitly chosen image locally, without a screen capture."""
    if not IS_MACOS:
        return []
    helper = available()
    if helper is None:
        return []
    try:
        done = subprocess.run(
            [str(helper), "--file", str(image.resolve())],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        lines = json.loads(done.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if done.returncode != 0 or not isinstance(lines, list):
        return []
    bounded = "\n".join(line for line in lines[:300] if isinstance(line, str))[:8000]
    return bounded.splitlines()
