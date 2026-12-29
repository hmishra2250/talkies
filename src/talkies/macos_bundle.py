"""Build Talkies.app: a tiny native launcher around the shared Python core.

macOS grants Microphone, Accessibility and Input Monitoring to the *responsible* process: the app
that the system launched, which every process it spawns inherits. A bundle whose main executable
is a small compiled launcher that posix_spawn()s ``python -m talkies app`` (and does not exec it)
therefore makes the permission prompts and the Privacy & Security lists say "Talkies" instead of
naming the Python interpreter, and keeps working when that interpreter is upgraded in place.

Everything here except :func:`build_app` and the icon drawing is pure, so it is tested on any host.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from importlib import resources as package_resources
from pathlib import Path

from . import __version__

BUNDLE_ID = "dev.talkies.app"
APP_NAME = "Talkies"
EXECUTABLE_NAME = "Talkies"
ICON_NAME = "Talkies"
MIN_MACOS = "13.0"
MICROPHONE_USAGE = (
    "Talkies listens to your microphone while you hold the dictation key, and transcribes "
    "the audio on this Mac."
)
# Bumped whenever the generated launcher or icon changes in a way the fingerprint cannot see.
_BUILD_SCHEMA = 1
_FINGERPRINT_FILE = "talkies-build.json"
# The version in the Info.plist of an app built on the user's own Mac, whatever Talkies' own is.
# Such an app is signed ad hoc, over that file too, and macOS knows it by that signature alone:
# a new version there took the microphone, the talk key and pasting from it with each update.
BUILT_HERE_VERSION = "0.1.0"


def default_app_path() -> Path:
    configured = os.environ.get("TALKIES_APP_PATH")
    return Path(configured).expanduser() if configured else Path.home() / "Applications/Talkies.app"


# The relocatable app (scripts/package-macos.sh): its own Python and helper tools inside it.
BUNDLED_PYTHON_DIR = "Contents/Resources/python"
HELPERS_DIR = "Contents/Helpers"
APPLE_EVENTS_USAGE = (
    "Talkies picks the terminal tab of a coding agent that waits for you, when you ask to go "
    "there, and mutes and restores the Mac's sound output while you dictate."
)
AUDIO_CAPTURE_USAGE = (
    "Talkies records the other side of a meeting from what this Mac plays, when you start a "
    "meeting recording."
)
# Asked when the user turns on "Names meetings from your calendar" (calendars.py). The helper
# that reads the calendar runs as Talkies' child, so macOS shows Talkies' own description.
CALENDARS_USAGE = (
    "Talkies names your meetings after your calendar's events and lists who was invited. "
    "Events are read on this Mac and never sent anywhere."
)


def running_bundle(executable: str | None = None) -> Path | None:
    """The app bundle whose embedded Python this is, or None for a development install.

    Only the relocatable build has its interpreter inside the bundle, at BUNDLED_PYTHON_DIR/bin;
    a development install's Talkies.app runs the uv tool environment's Python from outside.
    """

    path = Path(executable or sys.executable)
    if not path.is_absolute() or path.parent.name != "bin":
        return None
    contents = path.parent.parent.parent.parent
    app = contents.parent
    if contents.name != "Contents" or app.suffix != ".app":
        return None
    if path.parent.parent != app / BUNDLED_PYTHON_DIR:
        return None
    return app


def bundled_helper(name: str, executable: str | None = None) -> Path | None:
    """``name`` in the running app's Contents/Helpers (a tool, or a whole .app), if it is there."""

    app = running_bundle(executable)
    if app is None:
        return None
    path = app / HELPERS_DIR / name
    return path if path.exists() else None


def launcher_python() -> str:
    """The interpreter the launcher runs.

    sys.executable rather than its realpath: inside a uv tool environment it is the venv's
    ``bin/python`` symlink, and only that path makes Python pick up the venv's site-packages.
    """

    return sys.executable


def info_plist(
    *,
    version: str = __version__,
    python: str | None = None,
    bundle_id: str = BUNDLE_ID,
    environment: dict[str, str] | None = None,
    icon: bool = True,
) -> dict[str, object]:
    plist: dict[str, object] = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": EXECUTABLE_NAME,
        "CFBundleIdentifier": bundle_id,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSApplicationCategoryType": "public.app-category.productivity",
        "LSMinimumSystemVersion": MIN_MACOS,
        # A menu bar app: no Dock icon until the Talkies window is opened.
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": MICROPHONE_USAGE,
        "NSAudioCaptureUsageDescription": AUDIO_CAPTURE_USAGE,
        "NSAppleEventsUsageDescription": APPLE_EVENTS_USAGE,
        # macOS 14+ asks for full access; the older key is for macOS 13.
        "NSCalendarsFullAccessUsageDescription": CALENDARS_USAGE,
        "NSCalendarsUsageDescription": CALENDARS_USAGE,
        "NSHumanReadableCopyright": "MIT License",
    }
    if icon:
        plist["CFBundleIconFile"] = ICON_NAME
    if python:
        # Informational only (doctor, bug reports); the launcher has the path compiled in.
        plist["TalkiesPython"] = python
    if environment:
        # LaunchServices applies these when it launches the bundle (used for isolated test builds).
        plist["LSEnvironment"] = dict(environment)
    return plist


def _c_string(value: str) -> str:
    """A C string literal for value, byte for byte (octal escapes for anything unusual)."""

    out = []
    for byte in value.encode("utf-8"):
        char = chr(byte)
        if 0x20 <= byte < 0x7F and char not in {'"', "\\", "?"}:
            out.append(char)
        else:
            out.append(f"\\{byte:03o}")
    return '"' + "".join(out) + '"'


_LAUNCHER_TEMPLATE = r"""/* Talkies.app launcher (generated by talkies build-app; do not edit).
 *
 * Spawns the Python menu bar app as a child rather than exec'ing it, so this bundle stays the
 * responsible process and macOS attributes privacy permissions to "Talkies".
 */
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

@PYTHON_DECL@
static volatile pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

static void export_bundle_path(void) {
    char raw[PATH_MAX];
    char resolved[PATH_MAX];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) != 0 || realpath(raw, resolved) == NULL) return;
    /* <bundle>/Contents/MacOS/<exe> -> <bundle> */
    for (int i = 0; i < 3; i++) {
        char *slash = strrchr(resolved, '/');
        if (slash == NULL) return;
        *slash = '\0';
    }
    setenv("TALKIES_APP_BUNDLE", resolved, 1);
}

int main(int argc, char *argv[]) {@BUNDLED_SETUP@
    char **args = calloc((size_t)argc + 5, sizeof(char *));
    if (args == NULL) return 70;
    int n = 0;
    args[n++] = (char *)PYTHON;@PYTHON_FLAGS@
    args[n++] = "-m";
    args[n++] = "talkies";
    args[n++] = "app";
    for (int i = 1; i < argc; i++) {
        /* Older LaunchServices passes a process serial number; it means nothing to Python. */
        if (strncmp(argv[i], "-psn_", 5) == 0) continue;
        args[n++] = argv[i];
    }
    args[n] = NULL;

    export_bundle_path();
    setenv("PYTHONUNBUFFERED", "1", 1);

    /* Block the forwarded signals until the child's pid is known, so none is lost. */
    sigset_t forwarded, previous;
    sigemptyset(&forwarded);
    sigaddset(&forwarded, SIGTERM);
    sigaddset(&forwarded, SIGINT);
    sigaddset(&forwarded, SIGHUP);
    sigprocmask(SIG_BLOCK, &forwarded, &previous);

    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = forward;
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGHUP, &action, NULL);

    posix_spawnattr_t attr;
    posix_spawnattr_init(&attr);
    sigset_t empty, defaults;
    sigemptyset(&empty);
    posix_spawnattr_setsigmask(&attr, &empty);
    sigemptyset(&defaults);
    sigaddset(&defaults, SIGTERM);
    sigaddset(&defaults, SIGINT);
    sigaddset(&defaults, SIGHUP);
    sigaddset(&defaults, SIGPIPE);
    posix_spawnattr_setsigdefault(&attr, &defaults);
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF);

    pid_t pid = 0;
    int rc = posix_spawn(&pid, PYTHON, NULL, &attr, args, environ);
    posix_spawnattr_destroy(&attr);
    if (rc != 0) {
        fprintf(stderr, "Talkies: cannot start %s: %s\n", PYTHON, strerror(rc));
        return 127;
    }
    child = pid;
    sigprocmask(SIG_SETMASK, &previous, NULL);

    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) return 70;
    }
    /* Take the rest of the app (the daemon and its helpers) down too, e.g. after a crash. */
    if (getpgrp() == getpid()) {
        signal(SIGTERM, SIG_IGN);
        kill(0, SIGTERM);
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 70;
}
"""


# The relocatable build (scripts/package-macos.sh) carries its own Python inside the bundle, so
# the launcher finds it next to itself wherever the app is copied. It also puts the bundle's
# helper tools (ffmpeg) first on PATH, and keeps the Python environment variables and user
# site-packages of the person's shell out of the embedded interpreter. The bundle is signed and
# can sit on a read-only disk image, so Python never writes bytecode into it.
_BUNDLED_DECL = r"""static const char *PYTHON_IN_BUNDLE = @PYTHON@;
static const char *PYTHON = NULL;

static int use_bundled_python(void) {
    char raw[PATH_MAX];
    char root[PATH_MAX];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) != 0 || realpath(raw, root) == NULL) return 0;
    /* <bundle>/Contents/MacOS/<exe> -> <bundle> */
    for (int i = 0; i < 3; i++) {
        char *slash = strrchr(root, '/');
        if (slash == NULL) return 0;
        *slash = '\0';
    }
    char *python = NULL;
    if (asprintf(&python, "%s/%s", root, PYTHON_IN_BUNDLE) < 0) return 0;
    PYTHON = python;
    const char *inherited = getenv("PATH");
    char *path = NULL;
    if (asprintf(&path, "%s/Contents/Helpers:%s", root,
                 inherited && *inherited ? inherited : "/usr/bin:/bin:/usr/sbin:/sbin") < 0) {
        return 0;
    }
    setenv("PATH", path, 1);
    free(path);
    unsetenv("PYTHONHOME");
    unsetenv("PYTHONPATH");
    unsetenv("PYTHONSTARTUP");
    unsetenv("PYTHONEXECUTABLE");
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    return 1;
}"""
# The bundled Python starts isolated (-I: the working directory, PYTHON* variables and the user's
# site-packages can't put other code ahead of Talkies' own under its permissions) and writes no
# bytecode into the signed bundle (-B; -I drops PYTHONDONTWRITEBYTECODE). One argument, so the
# launcher's argument array keeps its size. A development build's launcher is left as it was:
# changing it would re-sign the installed app, and macOS would ask for its permissions again.
_BUNDLED_FLAGS = """
    args[n++] = "-IB";"""
_BUNDLED_SETUP = r"""
    if (!use_bundled_python()) {
        fprintf(stderr, "Talkies: cannot find the Python inside the app\n");
        return 127;
    }"""


def launcher_source(python: str, *, in_bundle: bool = False) -> str:
    """The launcher's C source. ``python`` is an absolute path (a development install: the
    uv tool environment's interpreter), or with ``in_bundle`` a path relative to the app bundle.

    A development build's source must stay byte for byte what it was: the fingerprint covers
    it, and a changed fingerprint rebuilds and re-signs the installed app.
    """

    if in_bundle:
        if python.startswith("/"):
            raise ValueError(f"the bundled Python must be relative to the app: {python}")
        declaration = _BUNDLED_DECL.replace("@PYTHON@", _c_string(python))
        setup = _BUNDLED_SETUP
        flags = _BUNDLED_FLAGS
    else:
        declaration = f"static const char *PYTHON = {_c_string(python)};"
        setup = flags = ""
    return (
        _LAUNCHER_TEMPLATE.replace("@PYTHON_DECL@", declaration)
        .replace("@BUNDLED_SETUP@", setup)
        .replace("@PYTHON_FLAGS@", flags)
    )


def fingerprint(plist: dict[str, object], source: str, icon: str = "") -> str:
    """Identifies a build. ``icon`` is :func:`icon_digest` of the icon it was made from."""

    payload = json.dumps(
        {"schema": _BUILD_SCHEMA, "plist": plist, "launcher": source, "icon": icon},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _existing_fingerprint(app: Path) -> str | None:
    try:
        data = json.loads((app / "Contents/Resources" / _FINGERPRINT_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("fingerprint") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _signature_valid(app: Path) -> bool:
    result = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", str(app)],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def _compile_launcher(source: str, output: Path) -> None:
    clang = shutil.which("clang", path="/usr/bin") or "/usr/bin/clang"
    with tempfile.TemporaryDirectory(prefix="talkies-launcher-") as scratch:
        source_path = Path(scratch) / "launcher.c"
        source_path.write_text(source, encoding="utf-8")
        command = [
            clang,
            "-O2",
            "-Wall",
            f"-mmacosx-version-min={MIN_MACOS}",
            "-arch",
            platform.machine() or "arm64",
            "-o",
            str(output),
            str(source_path),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            "Could not compile the Talkies launcher. Install the Xcode Command Line Tools "
            f"(xcode-select --install), then retry.\n{result.stderr.strip()}"
        )


def assemble_bundled_app(
    destination: Path,
    python: str,
    *,
    version: str = __version__,
    min_macos: str = MIN_MACOS,
    build: str = "",
    build_number: str = "",
) -> Path:
    """Lay out a relocatable Talkies.app at destination: the launcher, finding ``python``
    relative to the bundle, the icon and Info.plist. Unsigned: the packaging script adds the
    Python and helpers, then signs everything from the inside out. ``build`` (scripts/build-id.sh)
    tells this build from others of the version, as TalkiesBuild; ``build_number``, the commit
    count, is CFBundleVersion, which macOS reads as a number that grows with each build."""

    if destination.exists():
        raise FileExistsError(destination)
    source = launcher_source(python, in_bundle=True)
    plist = info_plist(version=version, python=python)
    plist["LSMinimumSystemVersion"] = min_macos
    if build:
        plist["TalkiesBuild"] = build
    if build_number:
        plist["CFBundleVersion"] = build_number
    contents = destination / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    (contents / "Helpers").mkdir()
    _compile_launcher(source, contents / "MacOS" / EXECUTABLE_NAME)
    write_icns(contents / "Resources" / f"{ICON_NAME}.icns", icon_source())
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(plist, handle)
    (contents / "PkgInfo").write_text("APPL????", encoding="ascii")
    destination.chmod(0o755)
    return destination


def launched_app() -> Path | None:
    """The responsible bundle, including the local launcher with an external Python."""
    app = running_bundle()
    if app is None:
        origin = os.environ.get("TALKIES_APP_BUNDLE")
        if not origin:
            return None
        app = Path(origin)
    if app.is_absolute() and app.suffix == ".app" and (app / "Contents/MacOS/Talkies").is_file():
        return app
    return None


def register_app(app: Path) -> None:
    """Refresh only this copy. A Launch Services entry does not imply a Spotlight result."""
    register = (
        "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
        "/Support/lsregister"
    )
    for command in ([register, "-f", str(app)], ["/usr/bin/mdimport", "-i", str(app)]):
        try:
            subprocess.run(command, capture_output=True, check=False, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            # Disabled Spotlight, or no registration tool. Neither should break installation.
            continue


def refresh_discovery(app: Path) -> None:
    """Handle Finder installs and replacements. Never promote a DMG, build or backup copy."""
    if app.parent not in (Path("/Applications"), Path.home() / "Applications"):
        return
    try:
        lookup = subprocess.run(
            ["/usr/bin/mdls", "-raw", "-name", "kMDItemCFBundleIdentifier", str(app)],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if lookup.returncode or lookup.stdout.strip() != BUNDLE_ID:
        register_app(app)


def build_app(
    destination: Path | None = None,
    *,
    python: str | None = None,
    bundle_id: str = BUNDLE_ID,
    environment: dict[str, str] | None = None,
    force: bool = False,
    register: bool = True,
) -> Path:
    """Build (or refresh) Talkies.app at destination and return its path.

    An unchanged bundle is left alone: macOS ties ad-hoc signed apps' permissions to the exact
    code signature, so rebuilding identical bytes for nothing would only risk losing them.
    """

    app = (destination or default_app_path()).expanduser()
    python = python or launcher_python()
    source = launcher_source(python)
    plist = info_plist(
        version=BUILT_HERE_VERSION, python=python, bundle_id=bundle_id, environment=environment
    )
    icon = icon_source()
    stamp = fingerprint(plist, source, icon_digest(icon))
    if not force and app.exists() and _existing_fingerprint(app) == stamp and _signature_valid(app):
        if register:
            register_app(app)
        return app

    app.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".Talkies-", suffix=".app", dir=app.parent))
    # mkdtemp makes the folder private (0700), and it becomes the app itself: an app folder
    # other processes can't list is missed by app search (Spotlight, Launchpad).
    staging.chmod(0o755)
    try:
        contents = staging / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        resources = contents / "Resources"
        resources.mkdir()
        _compile_launcher(source, contents / "MacOS" / EXECUTABLE_NAME)
        try:
            write_icns(resources / f"{ICON_NAME}.icns", icon)
        except Exception as exc:  # the icon is cosmetic; never fail the build over it
            print(f"talkies: skipped the app icon: {exc}", file=sys.stderr)
            plist.pop("CFBundleIconFile", None)
        with (contents / "Info.plist").open("wb") as handle:
            plistlib.dump(plist, handle)
        (contents / "PkgInfo").write_text("APPL????", encoding="ascii")
        (resources / _FINGERPRINT_FILE).write_text(
            json.dumps({"fingerprint": stamp, "python": python}) + "\n", encoding="utf-8"
        )
        sign = subprocess.run(
            [
                "/usr/bin/codesign",
                "--force",
                "--sign",
                "-",
                "--identifier",
                bundle_id,
                str(staging),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if sign.returncode != 0:
            raise RuntimeError(f"codesign failed: {sign.stderr.strip()}")
        retired = None
        if app.exists():
            retired = app.with_name(f".{app.name}.old-{os.getpid()}")
            app.rename(retired)
        staging.rename(app)
        if retired:
            shutil.rmtree(retired, ignore_errors=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    if register:
        register_app(app)
    return app


# --- icon -------------------------------------------------------------------------------------

ICON_ASSET = "assets/icon-1024.png"  # in the talkies package; the designer's 1024px render


def icon_source() -> Path | None:
    """The packaged 1024px app icon, or None (then a simple icon is drawn instead)."""

    try:
        resource = package_resources.files("talkies").joinpath(ICON_ASSET)
    except (ModuleNotFoundError, FileNotFoundError):
        return None
    path = Path(str(resource))
    return path if path.is_file() else None


def icon_digest(source: Path | None) -> str:
    """What the bundle's icon was made from, for the build fingerprint."""

    if source is None:
        return f"drawn-{_BUILD_SCHEMA}"
    return hashlib.sha256(source.read_bytes()).hexdigest()


ICON_SIZES = (16, 32, 128, 256, 512)


def iconset_entries() -> list[tuple[str, int]]:
    """(file name, pixel size) pairs iconutil expects in a .iconset directory."""

    entries = []
    for size in ICON_SIZES:
        entries.append((f"icon_{size}x{size}.png", size))
        entries.append((f"icon_{size}x{size}@2x.png", size * 2))
    return entries


def _icon_png(pixels: int) -> bytes:
    from AppKit import (
        NSBezierPath,
        NSBitmapImageFileTypePNG,
        NSBitmapImageRep,
        NSCalibratedRGBColorSpace,
        NSColor,
        NSGradient,
        NSGraphicsContext,
        NSMakeRect,
    )

    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, pixels, pixels, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    context = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(context)
    try:
        unit = pixels / 1024
        # The macOS icon grid: an 824 pt rounded square centred in the 1024 pt canvas.
        inset = 100 * unit
        body = NSMakeRect(inset, inset, pixels - 2 * inset, pixels - 2 * inset)
        shape = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            body, 185 * unit, 185 * unit
        )
        gradient = NSGradient.alloc().initWithStartingColor_endingColor_(
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.13, 0.52, 0.43, 1.0),
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.05, 0.33, 0.27, 1.0),
        )
        gradient.drawInBezierPath_angle_(shape, -90.0)
        NSColor.whiteColor().setFill()
        bar = 64 * unit
        gap = 52 * unit
        heights = (200, 380, 560, 380, 200)
        total = len(heights) * bar + (len(heights) - 1) * gap
        x = (pixels - total) / 2
        for height in heights:
            h = height * unit
            rect = NSMakeRect(x, (pixels - h) / 2, bar, h)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, bar / 2, bar / 2).fill()
            x += bar + gap
    finally:
        NSGraphicsContext.restoreGraphicsState()
    data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    return bytes(data)


def write_icns(output: Path, source: Path | None = None) -> None:
    """Write output (.icns) from a 1024px PNG, scaled with sips, or from the drawn fallback."""

    with tempfile.TemporaryDirectory(prefix="talkies-icon-") as scratch:
        iconset = Path(scratch) / f"{ICON_NAME}.iconset"
        iconset.mkdir()
        rendered: dict[int, bytes] = {}
        for name, pixels in iconset_entries():
            if source is not None:
                resized = subprocess.run(
                    [
                        "/usr/bin/sips",
                        "-z",
                        str(pixels),
                        str(pixels),
                        str(source),
                        "--out",
                        str(iconset / name),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if resized.returncode != 0:
                    raise RuntimeError(resized.stderr.strip() or "sips failed")
                continue
            if pixels not in rendered:
                rendered[pixels] = _icon_png(pixels)
            (iconset / name).write_bytes(rendered[pixels])
        result = subprocess.run(
            ["/usr/bin/iconutil", "-c", "icns", "-o", str(output), str(iconset)],
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "iconutil failed")
