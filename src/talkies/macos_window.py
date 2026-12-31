"""The SwiftUI Talkies window (native/window.swift), built on this Mac and opened from the menu.

The menu bar app is Python, and the Python that hosts it is linked against an older macOS SDK,
so AppKit gives its windows none of macOS 26's Liquid Glass. The window is therefore a small
SwiftUI app of its own, compiled here with swiftc (Xcode Command Line Tools) against the
installed SDK, like the system audio helper (systap.py). It lives in Talkies' data folder,
outside Talkies.app: the app's code signature, and with it the user's Accessibility, Input
Monitoring and Microphone permissions, never change because of it. It needs no permissions:
it shows the dashboard the daemon serves on localhost, with a native glass sidebar and toolbar.
The relocatable Talkies.app (scripts/package-macos.sh) is built on the packager's Mac and carries
a signed copy in its Contents/Helpers, which is used first.

Without the developer tools (or with TALKIES_WEB_WINDOW=1) the menu bar app keeps its own
web-view window.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import platform
import plistlib
import shutil
import subprocess
import time
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .config import data_dir
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)


class EngineWindowLifetime:
    """Close a stopped window after a short restart grace; unknown probes prove nothing."""

    def __init__(self) -> None:
        self.stopped_at: float | None = None
        self.close_requested = False

    def observe(self, held: bool | None, now: float) -> str | None:
        if held is None:
            return None
        if held:
            if self.stopped_at is None:
                return None
            self.stopped_at = None
            self.close_requested = False
            return "recovered"
        if self.stopped_at is None:
            self.stopped_at = now
            return "stopped"
        if now - self.stopped_at >= 4 and not self.close_requested:
            self.close_requested = True
            return "close"
        return None


APP_NAME = "Talkies Window.app"
EXECUTABLE = "TalkiesWindow"
BUNDLE_ID = "dev.talkies.window"
SCHEME = "talkies-window"
MIN_MACOS = "14.0"
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
    "/Support/lsregister"
)


def app_path() -> Path:
    """The relocatable Talkies.app carries the window in its Contents/Helpers, built and signed
    with it; a development install builds it into the data folder."""

    from .macos_bundle import bundled_helper

    return bundled_helper(APP_NAME) or data_dir() / "bin" / APP_NAME


def _bundled() -> Path | None:
    from .macos_bundle import bundled_helper

    return bundled_helper(APP_NAME)


def _source() -> bytes:
    return resources.files("talkies").joinpath("native/window.swift").read_bytes()


def _fonts() -> dict[str, bytes]:
    """The window's typefaces and their licences, the files the dashboard serves to the page:
    copied into the app's Resources/Fonts, where window.swift registers them with CoreText."""

    folder = resources.files("talkies").joinpath("web/fonts")
    if not folder.is_dir():
        return {}
    return {
        item.name: item.read_bytes()
        for item in sorted(folder.iterdir(), key=lambda entry: entry.name)
        if item.is_file() and item.name.endswith((".ttf", ".otf", ".txt"))
    }


def info_plist(version: str) -> dict[str, object]:
    return {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Talkies",
        "CFBundleExecutable": EXECUTABLE,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Talkies",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundleIconFile": "Talkies",
        "CFBundleURLTypes": [{"CFBundleURLName": BUNDLE_ID, "CFBundleURLSchemes": [SCHEME]}],
        "LSApplicationCategoryType": "public.app-category.productivity",
        "LSMinimumSystemVersion": MIN_MACOS,
        "NSHighResolutionCapable": True,
    }


def _developer_tools() -> bool:
    from .systap import _developer_tools

    return _developer_tools()


def wanted() -> bool:
    return IS_MACOS and os.environ.get("TALKIES_WEB_WINDOW") != "1"


def build(*, force: bool = False) -> Path | None:
    """Compile and bundle the window if missing or changed; None when it can't be built."""

    from . import __version__

    if not wanted():
        return None
    bundled = _bundled()
    if bundled is not None:
        return bundled  # signed with Talkies.app: never rebuilt in place
    app = app_path()
    source = _source()
    plist = info_plist(__version__)
    fonts = _fonts()
    digest = hashlib.sha256(source + json.dumps(plist, sort_keys=True).encode())
    for name, data in fonts.items():
        digest.update(name.encode() + hashlib.sha256(data).digest())
    digest = digest.hexdigest()
    stamp = app.with_suffix(".sha256")
    failed = app.with_suffix(".failed")
    executable = app / "Contents" / "MacOS" / EXECUTABLE
    if not force and executable.exists() and stamp.exists() and stamp.read_text().strip() == digest:
        return app
    if not force and failed.exists() and failed.read_text().strip() == digest:
        return None
    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        LOG.info("No developer tools (xcode-select --install): the web-view window is used")
        return None
    # Each build stages in its own folder: the installer and the daemon it starts may both
    # build at once, and must not delete each other's work.
    staging = app.with_name(f"{app.name}.building-{os.getpid()}")
    shutil.rmtree(staging, ignore_errors=True)
    error = _assemble(staging, swiftc, source, plist, fonts, app.parent)
    if error is not None:
        LOG.warning("Could not build the Talkies window: %s", error[-2000:])
        shutil.rmtree(staging, ignore_errors=True)
        failed.write_text(digest + "\n")
        return None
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
    staging: Path,
    swiftc: str,
    source: bytes,
    plist: dict[str, object],
    fonts: dict[str, bytes],
    scratch: Path,
) -> str | None:
    """Compile the window into the bundle at ``staging``, unsigned; the compiler's error if it
    fails."""

    from .macos_bundle import icon_source, write_icns

    (staging / "Contents" / "MacOS").mkdir(parents=True)
    resources_dir = staging / "Contents" / "Resources"
    resources_dir.mkdir()
    source_path = scratch / f"window-{os.getpid()}.swift"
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
            str(staging / "Contents" / "MacOS" / EXECUTABLE),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    source_path.unlink(missing_ok=True)
    if result.returncode != 0:
        return result.stderr.strip() or "swiftc failed"
    if fonts:
        (resources_dir / "Fonts").mkdir()
        for name, data in fonts.items():
            (resources_dir / "Fonts" / name).write_bytes(data)
    try:
        write_icns(resources_dir / "Talkies.icns", icon_source())
    except Exception as exc:  # noqa: BLE001 - the icon is cosmetic
        LOG.info("Talkies window without its icon: %s", exc)
    with (staging / "Contents" / "Info.plist").open("wb") as handle:
        plistlib.dump(plist, handle)
    return None


def build_into(destination: Path) -> Path:
    """Build the window, unsigned, at ``destination`` (inside the relocatable Talkies.app,
    which the packaging script signs as a whole)."""

    from . import __version__

    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        raise RuntimeError("Building the Talkies window needs the Xcode Command Line Tools")
    if destination.exists():
        raise FileExistsError(destination)
    error = _assemble(
        destination, swiftc, _source(), info_plist(__version__), _fonts(), destination.parent
    )
    if error is not None:
        shutil.rmtree(destination, ignore_errors=True)
        raise RuntimeError(f"Could not build the Talkies window: {error}")
    return destination


def _publish(staging: Path, app: Path) -> None:
    """Put the new build in place of ``app``. A build that finished at the same moment wins as
    well: either is a whole app, and ``app`` is never left missing because of the other."""

    old = app.with_name(f"{app.name}.old-{os.getpid()}")
    shutil.rmtree(old, ignore_errors=True)
    # Missing on the first build, or when another build has just moved it aside.
    with contextlib.suppress(FileNotFoundError):
        app.rename(old)
    try:
        staging.rename(app)
    except OSError:
        # Another build published in between: keep its app and drop this one (or, if this
        # failed for another reason, put the previous app back).
        shutil.rmtree(staging, ignore_errors=True)
        if not app.exists() and old.exists():
            old.rename(app)
    shutil.rmtree(old, ignore_errors=True)


def quit_running(*, timeout: float = 5.0) -> str:
    """Ask an open window to quit, so the next open runs the build just made.

    A running window keeps its old executable, and ``open -a`` only brings it forward. Returns
    "none" (not running), "quit", or "busy": the page holds typing it hasn't saved, and the
    window declined (window.swift's applicationShouldTerminate).
    """

    running = _running()
    pids = [int(app.processIdentifier()) for app in running]
    if not pids:
        return "none"
    for app in running:
        app.terminate()
    deadline = time.monotonic() + timeout
    while any(_alive(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.2)
    return "busy" if any(_alive(pid) for pid in pids) else "quit"


def end_running() -> None:
    """End an open window that didn't quit when asked, whatever it holds: the user said so."""

    for app in _running():
        app.forceTerminate()


def _running() -> list[Any]:
    if not IS_MACOS:
        return []
    try:
        from AppKit import NSRunningApplication
    except ImportError:
        return []
    return list(NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID) or [])


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def available(*, retry: bool = False) -> Path | None:
    try:
        return build(force=retry)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare the Talkies window")
        return None


def open_url(base: str, view: str | None = None, item: int | None = None) -> str:
    """The link that opens the window on ``view``, or at ``item`` of History. It names no address:
    the window takes the dashboard's port from the daemon's owner-only file
    (config.dashboard_port_path), because any web page can open a talkies-window:// link.
    ``base`` is kept for the callers' sake."""

    del base
    query = {"page": view} if view else {}
    if item is not None:
        query["item"] = str(int(item))
    return f"{SCHEME}://open" + (f"?{urlencode(query)}" if query else "")


def show(base: str, view: str | None = None, item: int | None = None) -> bool:
    """Open (or bring forward) the SwiftUI window on ``view``, or at ``item``; False when it isn't
    built."""

    app = app_path()
    if not wanted() or not (app / "Contents" / "MacOS" / EXECUTABLE).exists():
        return False
    # LaunchServices starts the window without this process's environment: a Talkies kept in
    # other folders tells it where to find the dashboard key and send a quit request.
    env = []
    for name in ("XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        if value := os.environ.get(name):
            env.extend(["--env", f"{name}={value}"])
    done = subprocess.run(
        ["/usr/bin/open", *env, "-a", str(app), open_url(base, view, item)],
        capture_output=True,
        check=False,
    )
    return done.returncode == 0
