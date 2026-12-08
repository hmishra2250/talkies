"""Putting a clipboard with several formats back, on Linux under X11.

Talkies pastes through the clipboard, then puts back what was there. xclip holds one type per
process: the text, or an image. What a browser or an office app copies holds several (plain
text, HTML, RTF, a file list), and the next paste in a rich editor would lose the formatting.
So a clipboard with more than one type is put back by this helper: run by the system Python
with GTK 4 (python3-gi, as Ubuntu has by default), it owns the clipboard with every type, hands
each app that pastes the one it asks for, and exits once something else is copied, as xclip
does. Without GTK 4 the text alone goes back, as before.

    python3 -I linux_clipboard.py own    # stdin: {"types": {mime: base64}}; prints "ready"

This file imports only the standard library (and gi, in the helper).
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The names a clipboard's text goes by; one of them is enough to read it.
TEXT_TYPES = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT")
TEXT = TEXT_TYPES[0]
MAX_TYPES = 12  # besides the text: an office app can offer dozens, each made when asked
MAX_BYTES = 32 * 1024 * 1024
READY_TIMEOUT = 3.0  # the helper's start (Python and GTK) until it owns the clipboard
CHECK_TIMEOUT = 2.0  # each xclip read in the helper's last look before taking the clipboard
# Not data, but kept with it: a password manager's mark that keeps a copied password out of
# clipboard history (KeePassXC sets it, KDE's Klipper reads it).
HINT_TYPES = ("x-kde-passwordManagerHint",)

_owners: list[subprocess.Popen[str]] = []


def is_text(kind: str) -> bool:
    """A name the clipboard's text goes by (text/plain in any charset or case, or X11's)."""

    return kind in TEXT_TYPES or kind.casefold().startswith("text/plain")


def decode_text(kind: str, data: bytes) -> str:
    """Text read as ``kind``, in the charset it declares (text/plain;charset=iso-8859-1), else
    UTF-8."""

    charset = "utf-8"
    for part in kind.split(";")[1:]:
        name, _, value = part.strip().partition("=")
        if name.strip().casefold() == "charset" and value.strip():
            charset = value.strip().strip('"')
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def is_data(name: str) -> bool:
    """Whether a target names something held (text, a type, a hint), not the selection itself
    (TARGETS, TIMESTAMP, MULTIPLE and the like)."""

    return "/" in name or is_text(name) or name in HINT_TYPES


def keep_types(names: list[str]) -> list[str]:
    """The types worth putting back from a clipboard's list, besides its text: MIME types (not
    TARGETS, TIMESTAMP and the like), one image (PNG first: an app converts the rest from it),
    at most MAX_TYPES."""

    kept: list[str] = []
    image = False
    for name in sorted(names, key=lambda kind: kind != "image/png"):
        if name in HINT_TYPES:
            pass
        elif "/" not in name or is_text(name):
            continue
        if name.startswith("image/"):
            if image:
                continue
            image = True
        if name not in kept:
            kept.append(name)
        if len(kept) >= MAX_TYPES:
            break
    return kept


def read_types(names: list[str], read: Callable[[str], bytes | None]) -> dict[str, bytes]:
    """Each type of keep_types(names) as ``read`` gives it (None: it couldn't be read, and is
    left out), up to MAX_BYTES in all beyond the first (a large copied image alone is kept)."""

    found: dict[str, bytes] = {}
    total = 0
    for name in keep_types(names):
        data = read(name)
        if not data:
            continue
        total += len(data)
        if found and total > MAX_BYTES:
            break
        found[name] = data
    return found


# ---- the daemon's side ------------------------------------------------------------------------


def helper_python() -> str | None:
    from .linux_context import helper_python as find

    return find()


def own(
    types: dict[str, bytes],
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    timeout: float = READY_TIMEOUT,
    expect: dict[str, Any] | None = None,
) -> bool | str:
    """Put ``types`` (MIME type: bytes) on the clipboard at once, through the GTK helper; False
    when it couldn't (no system Python with GTK 4, or it didn't take the clipboard in time).

    With ``expect`` ({"text", "targets"}: what the clipboard must still hold, as Talkies placed
    it), the helper looks once more just before taking the clipboard, and doesn't when it holds
    something else: "changed" then (a copy made while it started is kept)."""

    python = helper_python()
    if python is None:
        return False
    _owners[:] = [process for process in _owners if process.poll() is None]
    try:
        process = popen(
            [python, "-I", str(Path(__file__).resolve()), "own"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,  # holds the clipboard after Talkies quits, as xclip does
            # Before GTK is imported: the X11 clipboard, also Xwayland's on a Wayland desktop.
            env={**os.environ, "GDK_BACKEND": "x11"},
        )
    except OSError:
        return False
    answer: list[str] = []
    encoded = {kind: base64.b64encode(data).decode("ascii") for kind, data in types.items()}

    def handshake() -> None:
        # Writing too can block (a helper that stops reading): all of it under one deadline.
        try:
            process.stdin.write(json.dumps({"types": encoded, "expect": expect}) + "\n")
            process.stdin.flush()
            process.stdin.close()
            answer.append(next(iter(process.stdout), ""))
        except (OSError, ValueError):
            pass

    talk = threading.Thread(target=handshake, name="talkies-clipboard-helper", daemon=True)
    talk.start()
    talk.join(timeout)
    if answer and answer[0].strip() == "ready":
        _owners.append(process)
        return True
    if answer and answer[0].strip() == "changed":
        return "changed"
    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1)
    return False


# ---- the helper's side (system Python, gi) ----------------------------------------------------


def still_expected(expect: dict[str, Any], run: Callable[..., Any] = subprocess.run) -> bool:
    """Whether the X11 clipboard still holds what Talkies placed: the same targets (another app
    copying the same words offers others) and the same text, read with xclip."""

    def read(*target: str) -> str | None:
        try:
            done = run(
                ["xclip", "-selection", "clipboard", *target, "-o"],
                capture_output=True,
                text=True,
                errors="replace",  # an image (PNG bytes) is no text: compare it, don't fail
                timeout=CHECK_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    targets = read("-t", "TARGETS")
    if targets is None or sorted(targets.split()) != sorted(expect.get("targets") or []):
        return False
    text = read()
    lines = str.maketrans({"\r": "\n"})
    return text is not None and text.replace("\r\n", "\n").translate(lines) == str(
        expect.get("text", "")
    ).replace("\r\n", "\n").translate(lines)


def serve(stdin: Any = None, stdout: Any = None) -> int:
    """In the helper: own the clipboard with every type asked for, until another app copies."""

    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    request = json.loads(stdin.readline())
    types = {str(kind): base64.b64decode(data) for kind, data in request["types"].items()}
    expect = request.get("expect")
    os.environ["GDK_BACKEND"] = "x11"  # before gi loads GTK, which may open a display

    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk

    # The X11 clipboard (also Xwayland's, when the portal's isn't shared): a windowless
    # Wayland client can't take the Wayland one.
    Gdk.set_allowed_backends("x11")
    if not Gtk.init_check():
        return 1
    display = Gdk.Display.get_default()
    if display is None:
        return 1
    clipboard = display.get_clipboard()
    offer = []
    for kind, data in types.items():
        # GTK offers text under the X11 names too (UTF8_STRING, STRING) when it has these.
        names = ("text/plain;charset=utf-8", "text/plain") if kind in TEXT_TYPES else (kind,)
        for name in names:
            offer.append(Gdk.ContentProvider.new_for_bytes(name, GLib.Bytes.new(data)))
    if expect is not None and not still_expected(expect):
        stdout.write("changed\n")  # copied while this started: that copy stays
        stdout.flush()
        return 0
    if not clipboard.set_content(Gdk.ContentProvider.new_union(offer)):
        return 1
    loop = GLib.MainLoop()

    def changed(board: Any) -> None:
        if not board.is_local():
            loop.quit()  # something else was copied: nothing left to hold

    clipboard.connect("changed", changed)
    stdout.write("ready\n")
    stdout.flush()
    loop.run()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["own"]:
        try:
            return serve()
        except Exception as exc:  # noqa: BLE001 - the service falls back to the text alone
            print(f"talkies: could not hold the clipboard: {exc}", file=sys.stderr)
            return 1
    print("usage: linux_clipboard.py own", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
