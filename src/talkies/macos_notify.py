"""Talkies' macOS notifications, posted by a small bundle of their own (native/notify.swift).

``osascript -e 'display notification'`` posts as Script Editor: its name and icon head the
banner and the Notification Centre entry, and macOS lists the setting under Script Editor. The
Python that runs Talkies is not a bundle's main executable, so it can't use UserNotifications
itself. "Talkies Notifications.app" is: compiled here with swiftc like the window (macos_window.py)
and kept beside it in Talkies' data folder, named "Talkies" in its Info.plist and carrying
Talkies.icns, so a notification reads "Talkies" with Talkies' icon. It has no window and no Dock
icon, and it needs no permissions besides the notification one, asked for once. (macOS won't
post for a bundle under /private/tmp: "Failed to find or validate client".)

Without the developer tools (or while the bundle is being built) the osascript notification is
the fallback, as it is when the bundle fails to post for any reason other than the user having
turned Talkies' notifications off.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import plistlib
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from importlib import resources
from pathlib import Path

from .config import data_dir
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

APP_NAME = "Talkies Notifications.app"
EXECUTABLE = "TalkiesNotify"
BUNDLE_ID = "dev.talkies.notifications"
MIN_MACOS = "14.0"
# notify.swift's exit status when Talkies' notifications are off (or the prompt is unanswered).
NOT_ALLOWED = 3
# Posting takes milliseconds. Longer, and the one-time permission prompt is waiting for the user:
# the helper is left to wait for the answer (quitting would withdraw the prompt and leave
# notifications off), and this notification goes unshown, as the overlay has shown it already.
POST_WAIT = 30


def app_path() -> Path:
    """The relocatable Talkies.app carries the helper signed in its Contents/Helpers, and that
    copy is the one used: the data folder's copy is the user's to write, so any process of
    theirs could replace what Talkies runs. A development install builds it there."""

    from .macos_bundle import bundled_helper

    return bundled_helper(APP_NAME) or data_dir() / "bin" / APP_NAME


def executable_path(app: Path | None = None) -> Path:
    return (app or app_path()) / "Contents" / "MacOS" / EXECUTABLE


def _source() -> bytes:
    return resources.files("talkies").joinpath("native/notify.swift").read_bytes()


def info_plist(version: str) -> dict[str, object]:
    return {
        "CFBundleDevelopmentRegion": "en",
        # The name macOS shows on each notification and in System Settings → Notifications.
        "CFBundleDisplayName": "Talkies",
        "CFBundleExecutable": EXECUTABLE,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Talkies",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundleIconFile": "Talkies",
        "LSMinimumSystemVersion": MIN_MACOS,
        # No Dock icon and no menu: it posts and quits.
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }


def build(*, force: bool = False) -> Path | None:
    """Compile and bundle the helper if missing or changed; None when it can't be built."""

    from . import __version__
    from .macos_window import LSREGISTER, _publish
    from .systap import _developer_tools

    if not IS_MACOS:
        return None
    from .macos_bundle import bundled_helper

    if (bundled := bundled_helper(APP_NAME)) is not None:
        return bundled  # signed with Talkies.app: never rebuilt in place
    app = app_path()
    source = _source()
    plist = info_plist(__version__)
    digest = hashlib.sha256(source + json.dumps(plist, sort_keys=True).encode()).hexdigest()
    stamp = app.with_suffix(".sha256")
    failed = app.with_suffix(".failed")
    current = executable_path(app).exists() and stamp.exists()
    if not force and current and stamp.read_text().strip() == digest:
        return app
    if not force and failed.exists() and failed.read_text().strip() == digest:
        return None
    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        LOG.info("No developer tools (xcode-select --install): notifications use osascript")
        return None
    # Staged per process, like the window: the installer and the daemon may build at once.
    staging = app.with_name(f"{app.name}.building-{os.getpid()}")
    shutil.rmtree(staging, ignore_errors=True)
    error = _assemble(staging, swiftc, source, plist, app.parent)
    if error is not None:
        LOG.warning("Could not build Talkies notifications: %s", error[-2000:])
        shutil.rmtree(staging, ignore_errors=True)
        failed.write_text(digest + "\n")
        return None
    # Signed (ad hoc) as a whole bundle under its own identifier, so macOS ties the user's
    # notification setting to this bundle and keeps it across rebuilds.
    subprocess.run(
        ["/usr/bin/codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(staging)],
        capture_output=True,
        check=False,
    )
    _publish(staging, app)
    if Path(LSREGISTER).exists():
        subprocess.run([LSREGISTER, "-f", str(app)], capture_output=True, check=False)
    stamp.write_text(digest + "\n")
    failed.unlink(missing_ok=True)
    LOG.info("Built %s", app)
    return app


def _assemble(
    staging: Path, swiftc: str, source: bytes, plist: dict[str, object], scratch: Path
) -> str | None:
    """Compile the helper into the bundle at ``staging``, unsigned; the compiler's error if it
    fails."""

    from .macos_bundle import icon_source, write_icns

    (staging / "Contents" / "MacOS").mkdir(parents=True)
    resources_dir = staging / "Contents" / "Resources"
    resources_dir.mkdir()
    source_path = scratch / f"notify-{os.getpid()}.swift"
    source_path.write_bytes(source)
    arch = platform.machine() or "arm64"
    result = subprocess.run(
        [
            swiftc,
            "-O",
            "-parse-as-library",
            "-swift-version",
            "5",
            "-target",
            f"{arch}-apple-macos{MIN_MACOS}",
            str(source_path),
            "-o",
            str(executable_path(staging)),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    source_path.unlink(missing_ok=True)
    if result.returncode != 0:
        return result.stderr.strip() or "swiftc failed"
    try:
        write_icns(resources_dir / "Talkies.icns", icon_source())
    except Exception as exc:  # noqa: BLE001 - the icon is cosmetic
        LOG.info("Talkies notifications without the icon: %s", exc)
    with (staging / "Contents" / "Info.plist").open("wb") as handle:
        plistlib.dump(plist, handle)
    return None


def build_into(destination: Path) -> Path:
    """Build the helper, unsigned, at ``destination`` (inside the relocatable Talkies.app,
    which the packaging script signs as a whole)."""

    from . import __version__
    from .systap import _developer_tools

    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        raise RuntimeError("Building Talkies notifications needs the Xcode Command Line Tools")
    if destination.exists():
        raise FileExistsError(destination)
    error = _assemble(destination, swiftc, _source(), info_plist(__version__), destination.parent)
    if error is not None:
        shutil.rmtree(destination, ignore_errors=True)
        raise RuntimeError(f"Could not build Talkies notifications: {error}")
    return destination


def available(*, retry: bool = False) -> Path | None:
    try:
        return build(force=retry)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare Talkies notifications")
        return None


def _fallback(summary: str, body: str) -> None:
    from .macos import notify

    notify(summary, body)


def post(summary: str, body: str = "", *, spawn=subprocess.Popen, fallback=_fallback) -> str:
    """Post one notification: "posted", "off" (Talkies' notifications are turned off, so
    nothing is shown), "asking" (the permission prompt is waiting for the user), or "fallback"
    (shown by osascript instead)."""

    helper = executable_path()
    if helper.exists():
        command = [str(helper), "--title", summary]
        if body:
            command += ["--body", body]
        try:
            process = spawn(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            _out, error = process.communicate(timeout=POST_WAIT)
        except subprocess.TimeoutExpired:
            return "asking"
        except OSError as exc:
            LOG.info("Talkies notifications didn't run: %s", exc)
        else:
            if process.returncode == 0:
                return "posted"
            if process.returncode == NOT_ALLOWED:
                return "off"
            LOG.info("Talkies notifications failed (%s): %s", process.returncode, error)
    fallback(summary, body)
    return "fallback"


# One worker: notifications appear in the order they were sent, and the caller (often the
# request that just failed) never waits for one, nor for the first-time permission prompt.
_POSTER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="talkies-mac-notify")


def notify(summary: str, body: str = "") -> None:
    _POSTER.submit(post, summary, body)
