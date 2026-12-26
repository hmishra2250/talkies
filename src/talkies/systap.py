"""The speaker side of meetings on macOS, without BlackHole: the talkies-systap helper.

talkies-systap (native/systap.swift) captures what the Mac plays through a Core Audio process
tap (macOS 14.2+) and streams it as 16 kHz mono PCM on stdout. It is compiled on this machine
with swiftc (Xcode Command Line Tools) into Talkies' data folder, outside Talkies.app: the app
bundle's code signature never changes because of it, so the user's Accessibility and Input
Monitoring permissions are kept. Launched by the daemon, it is attributed to Talkies, so the
"System Audio Recording" permission prompt names Talkies. The relocatable Talkies.app
(scripts/package-macos.sh) carries a signed copy in its Contents/Helpers, which is used first.
"""

from __future__ import annotations

import hashlib
import logging
import platform
import re
import shutil
import subprocess
import threading
import time
import weakref
from importlib import resources
from pathlib import Path
from typing import Any, BinaryIO

from .config import data_dir, locked_file
from .platform import IS_MACOS, settings_page

LOG = logging.getLogger(__name__)

HELPER_NAME = "talkies-systap"
_STARTED = re.compile(r"talkies-systap: started host_ns=(\d+)\b")
MIN_MACOS = (14, 2)
# System Settings > Privacy & Security > Screen & System Audio Recording
PERMISSION_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_AudioCapture"


def helper_path() -> Path:
    from .macos_bundle import bundled_helper

    return bundled_helper(HELPER_NAME) or data_dir() / "bin" / HELPER_NAME


def _source() -> bytes:
    return resources.files("talkies").joinpath("native/systap.swift").read_bytes()


def supported(version: str | None = None) -> bool:
    if not IS_MACOS and version is None:
        return False
    release = version if version is not None else platform.mac_ver()[0]
    try:
        parts = tuple(int(part) for part in release.split(".")[:2])
    except ValueError:
        return False
    return parts + (0,) * (2 - len(parts)) >= MIN_MACOS


def _developer_tools() -> bool:
    """Whether Xcode or its Command Line Tools are installed, without asking to install them.

    /usr/bin/swiftc always exists, as a shim; run without the tools it opens Apple's "install
    the command line developer tools" dialog, which Talkies must never do on its own.
    """

    try:
        found = subprocess.run(
            ["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.returncode == 0 and Path(found.stdout.strip()).is_dir()


def compile_command(
    swiftc: str, source: Path, output: Path, *, target: str | None = None
) -> list[str]:
    """swiftc's arguments. ``target`` (e.g. arm64-apple-macos14.2) is for the relocatable app,
    which must run on older Macs than the one it is built on."""

    return [swiftc, "-O", *(["-target", target] if target else []), str(source), "-o", str(output)]


def build(*, force: bool = False) -> Path | None:
    """Compile the helper if it is missing or its source changed; None when it can't be.

    A build that failed is not tried again for the same source unless forced (install does).
    """

    if not supported():
        return None
    return build_tool(HELPER_NAME, _source(), helper_path(), force=force)


def build_tool(name: str, source: bytes, path: Path, *, force: bool = False) -> Path | None:
    """Compile a Swift command-line helper (talkies-systap, talkies-ocr) to ``path`` in the
    data folder, or use the signed copy in Talkies.app; None when there are no developer tools
    or it doesn't compile (not tried again for the same source unless forced)."""

    from .macos_bundle import bundled_helper

    bundled = bundled_helper(name)
    if bundled is not None:
        return bundled  # signed with Talkies.app: never rebuilt in place
    digest = hashlib.sha256(source).hexdigest()
    if not force and built_from(path) == digest:
        return path  # not waiting for the installer, which may be building it again
    # The installer starts Talkies and then builds what Talkies may be building too.
    with locked_file(path):
        return _build_tool(name, source, path, digest, force=force)


def built_from(path: Path) -> str:
    """The digest of the source the helper at ``path`` was built from; "" without a helper."""

    stamp = path.with_suffix(".sha256")
    return stamp.read_text().strip() if path.exists() and stamp.exists() else ""


def _build_tool(name: str, source: bytes, path: Path, digest: str, *, force: bool) -> Path | None:
    stamp = path.with_suffix(".sha256")
    failed = path.with_suffix(".failed")
    if not force and built_from(path) == digest:
        return path  # by whoever had the lock before
    if not force and failed.exists() and failed.read_text().strip() == digest:
        return None
    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        LOG.info("No developer tools (xcode-select --install) to build %s", name)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    source_path = path.with_suffix(".swift")
    source_path.write_bytes(source)
    building = path.with_name(path.name + ".building")
    result = subprocess.run(
        compile_command(swiftc, source_path, building),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if result.returncode != 0:
        LOG.warning("Could not build %s: %s", name, result.stderr.strip()[-2000:])
        building.unlink(missing_ok=True)
        failed.write_text(digest + "\n")
        return None
    building.replace(path)
    stamp.write_text(digest + "\n")
    failed.unlink(missing_ok=True)
    LOG.info("Built %s", path)
    return path


def available(*, retry: bool = False) -> Path | None:
    """The helper, built if needed, on a Mac that supports process taps."""

    try:
        return build(force=retry)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare %s", HELPER_NAME)
        return None


# The helpers that have been launched since this process started: (path, inode, time changed).
_LAUNCHED: set[tuple[str, int, int]] = set()


def _identity(path: Path) -> tuple[str, int, int]:
    about = path.stat()
    return str(path), about.st_ino, about.st_mtime_ns


def launched(path: Path) -> bool:
    """Whether this very file has been launched before (see launch_once)."""

    try:
        return _identity(path) in _LAUNCHED
    except OSError:
        return False


def launch_once(path: Path, argument: str) -> bool:
    """Launch a helper with an ``argument`` that opens nothing, so that a recording isn't its
    first launch: macOS checks a program it hasn't run before, which took 0.5 to 3 s against
    0.01 s afterwards. Done once for each file; whether it ran."""

    if launched(path):
        return True
    began = time.monotonic()
    try:
        identity = _identity(path)
        ran = subprocess.run(
            [str(path), argument],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.warning("%s did not run: %s", path.name, exc)
        return False
    LOG.info("First launch of %s took %.2f s", path.name, time.monotonic() - began)
    if ran.returncode != 0:
        LOG.warning("%s ended with status %d", path.name, ran.returncode)
        return False
    _LAUNCHED.add(identity)
    return True


def prepare(*, retry: bool = False) -> Path | None:
    """available(), and launched once: for the start of the service, and after an install."""

    path = available(retry=retry)
    if path is not None:
        launch_once(path, "--preflight")  # reads the permission; no tap, no question
    return path


def permission(path: Path | None = None) -> str:
    """authorized | denied | undetermined | unknown, without prompting."""

    path = path or helper_path()
    if not path.exists():
        return "unknown"
    try:
        result = subprocess.run(
            [str(path), "--preflight"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    answer = result.stdout.strip()
    return answer if answer in {"authorized", "denied", "undetermined"} else "unknown"


class _Began:
    """When a running helper's first sample was captured, once it has said so."""

    def __init__(self) -> None:
        self.at: float | None = None
        self.known = threading.Event()


_BEGAN: weakref.WeakKeyDictionary[Any, _Began] = weakref.WeakKeyDictionary()


def began(process: subprocess.Popen[bytes], wait: float = 1.0) -> float | None:
    """time.monotonic() of the first sample of the helper's output, to line it up with the
    microphone. It is said just before that sample is written, so ask once there is audio."""

    said = _BEGAN.get(process)
    if said is None:
        return None
    said.known.wait(wait)
    return said.at


def _read_diagnostics(stream: BinaryIO, said: _Began | None = None) -> None:
    """Drain the helper pipe even during long recordings, retaining only capture diagnostics."""
    with stream:
        for raw in iter(lambda: stream.readline(1024), b""):
            if not raw.startswith(b"talkies-systap: "):
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if said is not None and (found := _STARTED.match(line)):
                said.at = int(found.group(1)) / 1e9
                said.known.set()
            elif line.startswith("talkies-systap: health "):
                LOG.info("%s", line)
            elif line.startswith("talkies-systap: capture "):
                LOG.warning("%s", line)
            elif line.startswith("talkies-systap: output format changed"):
                LOG.info("System audio output format changed")
            elif line.startswith("talkies-systap: error:"):
                LOG.warning("System audio capture reported an error")


def app_bundle(value: object) -> str:
    """An exact Core Audio bundle ID, empty for the full system output."""

    if not isinstance(value, str) or len(value) > 200:
        raise ValueError("Use an app bundle ID, such as us.zoom.xos")
    value = value.strip()
    if value and re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value) is None:
        raise ValueError("Use an app bundle ID, such as us.zoom.xos")
    return value


def start(path: Path, *, app: str = "") -> subprocess.Popen[bytes]:
    app = app_bundle(app)
    if app:
        try:
            # --preflight is understood by older helpers and never captures audio.
            # Unknown flags alone would make those helpers start a global tap.
            capability = subprocess.run(
                [str(path), "--preflight", "--app-scope-version"],
                capture_output=True,
                timeout=5,
                check=False,
            )
            if capability.returncode != 0 or capability.stdout.strip() != b"app-scope-v1":
                raise RuntimeError(
                    "Update the system audio helper to record one app; nothing was captured"
                )
            ready = subprocess.run(
                [str(path), "--check-app", app], capture_output=True, timeout=5, check=False
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(
                "Could not check the chosen audio app; nothing was captured"
            ) from exc
        if ready.returncode != 0 or ready.stdout.strip() != b"ready":
            # What to do comes first: the menu shows 80 characters.
            raise RuntimeError(
                f"Open {app}, or change “Record audio from one app” in {settings_page()}, Meetings."
                " Only that app’s sound is to be recorded, and it isn’t open"
            )
    process = subprocess.Popen(
        [str(path), *(["--app", app] if app else [])],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if process.stderr is not None:
        said = _BEGAN[process] = _Began()
        try:
            threading.Thread(
                target=_read_diagnostics,
                args=(process.stderr, said),
                name="talkies-tap-log",
                daemon=True,
            ).start()
        except RuntimeError:
            stop(process)
            raise
    return process


def stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the helper without ever waiting long: it can block while a prompt is open."""

    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)
