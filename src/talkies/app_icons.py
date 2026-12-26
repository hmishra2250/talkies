"""The icon of an app the words went into, by the name History has for it.

On a Mac it is the one the Finder shows, drawn once and kept as a PNG in Talkies' state folder, so
that the rows of an app removed since keep theirs. On Linux it is the picture its desktop entry
names, read where it is. None where there is neither: the window draws a letter.
"""

from __future__ import annotations

import configparser
import hashlib
import logging
import os
import plistlib
import threading
import time
from pathlib import Path

from .config import state_dir
from .meetings import BROWSERS, CALL_APPS
from .platform import IS_MACOS
from .systap import app_bundle

LOG = logging.getLogger(__name__)

PIXELS = 80  # drawn 20 points high, and at twice the size on every Mac's own screen
KEPT_SECONDS = 30 * 24 * 3600  # then drawn again: apps change their icons
MISSED_SECONDS = 10 * 60  # an app not found is looked for again: it may be installed by then
LONGEST_NAME = 100

_MAC_FOLDERS = (
    "/Applications",
    "/Applications/Utilities",
    "/System/Applications",
    "/System/Applications/Utilities",
    "/System/Library/CoreServices",
)
_APP_FOLDERS = ("/Applications",)  # where apps are put that macOS doesn't come with
# One at a time: the window asks for all of a page's icons at once, and looking is slow.
_looking = threading.Lock()
_missed: dict[str, float] = {}


def icon(name: str) -> Path | None:
    """The picture of the app called ``name``: a PNG, or on Linux perhaps an SVG."""

    name = name.strip()
    # A name, never a place: it comes from a request.
    if not name or len(name) > LONGEST_NAME or "/" in name or "\0" in name or name[0] == ".":
        return None
    with _looking:
        if time.monotonic() - _missed.get(name, -MISSED_SECONDS) < MISSED_SECONDS:
            return None
        try:
            found = _mac_icon(name) if IS_MACOS else _linux_icon(name)
        except Exception:  # noqa: BLE001 - a row without its icon is still a row
            LOG.debug("No icon for an app", exc_info=True)
            found = None
        if found is None:
            _missed[name] = time.monotonic()
        return found


# ---------- macOS ----------


def _mac_icon(name: str) -> Path | None:
    kept = state_dir() / "app-icons" / f"{hashlib.sha256(name.encode()).hexdigest()[:24]}.png"
    if kept.exists() and time.time() - kept.stat().st_mtime < KEPT_SECONDS:
        return kept
    app = _mac_app(name)
    picture = _mac_picture(app) if app else None
    if picture:
        kept.parent.mkdir(parents=True, exist_ok=True)
        making = kept.with_suffix(".part")
        making.write_bytes(picture)
        making.replace(kept)
    return kept if kept.exists() else None


def _mac_app(name: str) -> Path | None:
    """Where the app is. History has the name its windows carry, which is the bundle's own name
    more often than its file's: "Code" is Visual Studio Code.app."""

    folders = [Path(folder) for folder in (*_MAC_FOLDERS, Path.home() / "Applications")]
    for folder in folders:
        if (app := folder / f"{name}.app").is_dir():
            return app
    for folder in folders:
        for app in sorted(folder.glob("*.app")):
            if name in _mac_names(app):
                return app
    return _mac_running(name)


def _mac_names(app: Path) -> set[str]:
    info = _mac_info(app)
    return {str(info.get(key) or "") for key in ("CFBundleName", "CFBundleDisplayName")}


def _mac_info(app: Path) -> dict[str, object]:
    try:
        info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return {}
    return info if isinstance(info, dict) else {}


def with_sound() -> list[dict[str, object]]:
    """The installed apps a meeting's sound can be taken from alone, by name, with the ID that
    systap.py asks Core Audio for. Not the browsers: their sound comes from a helper with an ID of
    its own, so choosing one here could record nothing. FaceTime, whose calls sound in a system
    process, is a part of macOS and isn't in these folders."""

    if not IS_MACOS:
        return []
    found: dict[str, dict[str, object]] = {}
    for folder in (*map(Path, _APP_FOLDERS), Path.home() / "Applications"):
        for app in sorted((*folder.glob("*.app"), *folder.glob("*/*.app"))):
            info = _mac_info(app)
            try:
                bundle = app_bundle(info.get("CFBundleIdentifier"))
            except ValueError:
                continue
            if bundle and bundle not in BROWSERS:
                name = app.name.removesuffix(".app")
                found.setdefault(bundle, {"id": bundle, "name": name, "calls": bundle in CALL_APPS})
    return sorted(found.values(), key=lambda one: str(one["name"]).casefold())


def _mac_running(name: str) -> Path | None:
    """An app kept elsewhere (a build of one's own, a browser's web app), while it runs."""

    from AppKit import NSWorkspace

    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if str(app.localizedName() or "") == name and app.bundleURL():
            return Path(str(app.bundleURL().path()))
    return None


def _mac_picture(app: Path) -> bytes | None:
    """The Finder's picture of ``app`` without the empty margin around it, as a PNG."""

    import objc
    from AppKit import NSWorkspace

    with objc.autorelease_pool():
        image = NSWorkspace.sharedWorkspace().iconForFile_(str(app))
        if image is None:
            return None
        whole = _drawn(image, PIXELS, (0.0, 0.0, 1.0, 1.0))
        edges = _solid(whole)
        if edges is None:
            return None
        drawn = _drawn(image, PIXELS, edges)
        return bytes(drawn.representationUsingType_properties_(4, {}))  # NSBitmapImageFileTypePNG


def _drawn(image, size: int, part: tuple[float, float, float, float]):  # type: ignore[no-untyped-def]
    """``part`` of the image (left, bottom, width, height: shares of it), ``size`` pixels wide."""

    from AppKit import (
        NSBitmapImageRep,
        NSCompositingOperationSourceOver,
        NSDeviceRGBColorSpace,
        NSGraphicsContext,
        NSImageInterpolationHigh,
        NSMakeRect,
    )

    bitmap = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, size, size, 8, 4, True, False, NSDeviceRGBColorSpace, size * 4, 32
    )
    context = NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap)
    NSGraphicsContext.saveGraphicsState()
    try:
        NSGraphicsContext.setCurrentContext_(context)
        context.setImageInterpolation_(NSImageInterpolationHigh)
        left, bottom, width, height = part
        whole = image.size()
        image.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(0, 0, size, size),
            NSMakeRect(
                left * whole.width,
                bottom * whole.height,
                width * whole.width,
                height * whole.height,
            ),
            NSCompositingOperationSourceOver,
            1.0,
        )
        context.flushGraphics()
    finally:
        NSGraphicsContext.restoreGraphicsState()
    return bitmap


def _solid(bitmap) -> tuple[float, float, float, float] | None:  # type: ignore[no-untyped-def]
    """The square around what isn't see-through (nor only a shadow), as shares of the picture."""

    size = int(bitmap.pixelsWide())
    data = bytes(bitmap.bitmapData()[: size * size * 4])
    alpha = data[3::4]
    rows = [y for y in range(size) if max(alpha[y * size : (y + 1) * size]) > 200]
    columns = [x for x in range(size) if max(alpha[x::size]) > 200]
    if not rows or not columns:
        return None
    side = max(rows[-1] - rows[0], columns[-1] - columns[0]) + 1
    left = min(max(0, (columns[0] + columns[-1] + 1 - side) / 2), size - side)
    top = min(max(0, (rows[0] + rows[-1] + 1 - side) / 2), size - side)
    return left / size, (size - side - top) / size, side / size, side / size


# ---------- Linux ----------


def _data_folders() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    # Snap and Flatpak put theirs on XDG_DATA_DIRS only for the desktop's own session.
    more = ("/var/lib/snapd/desktop", "/var/lib/flatpak/exports/share")
    folders = [home, *system.split(":"), *more]
    return [Path(folder) for folder in dict.fromkeys(folders) if folder]


def _linux_icon(name: str) -> Path | None:
    named = _desktop_entry(name)
    if not named:
        return None
    if named.startswith("/"):
        return _picture(Path(named))
    for folder in _data_folders():
        for size in ("64x64", "48x48", "96x96", "128x128", "256x256", "scalable", "512x512"):
            for kind in ("png", "svg"):
                found = _picture(folder / "icons/hicolor" / size / "apps" / f"{named}.{kind}")
                if found:
                    return found
        for kind in ("png", "svg"):
            if found := _picture(folder / "pixmaps" / f"{named}.{kind}"):
                return found
    return None


def _picture(path: Path) -> Path | None:
    return path if path.suffix in {".png", ".svg"} and path.is_file() else None


def _desktop_entry(name: str) -> str | None:
    """The Icon of the app whose window class, file or name is ``name``, in that order."""

    wanted, best = name.casefold(), (3, "")
    for folder in _data_folders():
        for path in sorted((folder / "applications").glob("*.desktop")):
            parser = configparser.RawConfigParser(strict=False)
            try:
                parser.read(path, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (KeyError, OSError, UnicodeError, configparser.Error):
                continue
            stem = path.stem.casefold()
            given = (
                {entry.get("StartupWMClass", "").casefold()},
                {stem, stem.rpartition(".")[2]},
                {entry.get("Name", "").casefold()},
            )
            rank = next((at for at, names in enumerate(given) if wanted in names), 3)
            if rank < best[0] and entry.get("Icon"):
                best = (rank, entry["Icon"])
    return best[1] or None
