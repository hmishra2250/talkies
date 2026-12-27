"""The ``talkies`` command in a terminal, for an install that comes without one.

A source install has one from uv, and the Linux package its own. The Mac app from the disk image
has none, while a good part of Talkies is only reached by typing. So Settings › Connections (and
the end of setup) puts a small script in ``~/.local/bin``, which runs the app's own Python, and
takes it away again. A file there that isn't Talkies' is never touched, and neither are the
shell's own files: when the shell doesn't look in that folder, the line to add is shown.

The script finds the app where it was, or in the two places apps are kept, so an update changes
nothing. An app that is kept elsewhere writes its new place in as it starts (``refresh``).
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from .install import talkies_command
from .macos_bundle import BUNDLED_PYTHON_DIR, running_bundle
from .platform import IS_MACOS

NAME = "talkies"
MARK = "# Put here by Talkies (Settings, Connections), which takes it away again too."
APPS = ("/Applications/Talkies.app", '"$HOME"/Applications/Talkies.app')
# Where else a command may be that the service's own PATH leaves out: an app opened from the Dock
# doesn't have the shell's.
USUAL = ("/usr/local/bin", "/opt/homebrew/bin")
SYSTEM_PATHS = Path("/etc/paths.d")
# The files each shell reads, the one to add a line to first.
SHELL_FILES = {
    "zsh": (".zshrc", ".zprofile", ".zshenv", ".zlogin"),
    "bash": (".bashrc", ".bash_profile", ".bash_login", ".profile"),
    "fish": (".config/fish/config.fish", ".config/fish/conf.d", ".config/fish/fish_variables"),
}
KEPT_SECONDS = 30.0
_here: tuple[float, bool] | None = None  # when it was last looked up, and what was found
MOVE_FIRST = "Move Talkies to Applications and open it from there first"
TAKEN = "{} is another program’s, so it was left as it is"


def folder() -> Path:
    return Path.home() / ".local/bin"


def short(path: Path | str) -> str:
    """``path`` as a terminal writes it."""

    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home) :] if text.startswith(home + os.sep) else text


# What is there --------------------------------------------------------------------------------


def _start_of(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            return handle.read(4000).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _put_here(path: Path) -> bool:
    return not path.is_symlink() and MARK in _start_of(path)


def _is_talkies(path: Path) -> bool:
    """A command of Talkies': this one, uv's or pip's, or the Linux package's."""

    if "talkies-local" in Path(os.path.realpath(path)).parts:
        return True
    start = _start_of(path)
    return any(said in start for said in (MARK, "talkies.cli", "-m talkies"))


def _nothing_there(path: Path) -> bool:
    """No command, or only the link of a Talkies that is gone."""

    return not os.path.lexists(path) or (not path.exists() and _is_talkies(path))


def _shell() -> str:
    return Path(os.environ.get("SHELL") or ("/bin/zsh" if IS_MACOS else "/bin/bash")).name


def _names_folder(path: Path) -> bool:
    if path.is_dir():
        return any(_names_folder(item) for item in path.iterdir() if item.is_file())
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any(".local/bin" in line and not line.lstrip().startswith("#") for line in lines)


def _shell_looks_there() -> bool:
    """Whether ``~/.local/bin`` is on the shell's PATH, as far as its files say. Nothing is run to
    find out: starting somebody's shell runs whatever they have it do."""

    if str(folder()) in os.environ.get("PATH", "").split(os.pathsep):
        return True
    files = SHELL_FILES.get(_shell(), (".profile",))
    return _names_folder(SYSTEM_PATHS) or any(_names_folder(Path.home() / name) for name in files)


def _line_to_add() -> dict[str, str]:
    shell = _shell()
    if shell == "fish":  # typed once, it is remembered
        return {"line": "fish_add_path ~/.local/bin", "file": ""}
    # Terminal on a Mac opens login shells, for which bash reads another file.
    first = ".bash_profile" if shell == "bash" and IS_MACOS else SHELL_FILES.get(shell, ("",))[0]
    return {"line": 'export PATH="$HOME/.local/bin:$PATH"', "file": f"~/{first or '.profile'}"}


def status() -> dict[str, Any]:
    """Whether ``talkies`` can be typed: {"state", "path", "ours"}, where state is

    "ready"   it can
    "unseen"  it is in ~/.local/bin, where the shell doesn't look: {"line", "file"} mend that
    "off"     there is none
    "taken"   another program has the name

    and ``ours`` says that Talkies put it there itself, so it can take it away.
    """

    mine = folder() / NAME
    places = [*os.environ.get("PATH", "").split(os.pathsep), *USUAL]
    if _shell_looks_there():
        places.append(str(folder()))
    found = shutil.which(NAME, path=os.pathsep.join(filter(None, places)))
    path = Path(found) if found else mine
    if _nothing_there(path):
        return {"state": "off", "path": short(mine), "ours": False}
    if not _is_talkies(path):
        return {"state": "taken", "path": short(path), "ours": False}
    said = {"path": short(path), "ours": _put_here(path)}
    return {"state": "ready", **said} if found else {"state": "unseen", **said, **_line_to_add()}


def here() -> bool:
    """Whether ``talkies`` can be typed, looked up at most every KEPT_SECONDS."""

    global _here
    now = time.monotonic()
    if _here is None or now - _here[0] > KEPT_SECONDS:
        _here = (now, status()["state"] == "ready")
    return _here[1]


# Putting it there and taking it away ----------------------------------------------------------


def _script() -> str:
    app = running_bundle()
    command = talkies_command()
    if app is None:
        tried = f"command={shlex.quote(command[0])}\n"
        tried += f'[ -x "$command" ] && exec "$command" {shlex.join(command[1:])} "$@"\n'
    else:
        python, *rest = command
        places = " ".join(dict.fromkeys((shlex.quote(str(app)), *APPS)))
        # An update may bring a newer Python, which python3 always names.
        tried = (
            f"for app in {places}; do\n"
            f"  for python in {shlex.quote(Path(python).name)} python3; do\n"
            f'    python="$app/{BUNDLED_PYTHON_DIR}/bin/$python"\n'
            f'    [ -x "$python" ] && exec "$python" {shlex.join(rest)} "$@"\n'
            "  done\ndone\n"
        )
    return (
        f"#!/bin/sh\n{MARK}\n{tried}"
        'echo "talkies: Talkies isn\'t where it was. Open Talkies once, then try again." >&2\n'
        "exit 127\n"
    )


def passing() -> bool:
    """Whether this app is somewhere it won't stay: opened in its disk image, or where it was
    downloaded, which macOS runs from a folder that is gone afterwards."""

    app = running_bundle()
    return app is not None and ("AppTranslocation" in app.parts or app.is_relative_to("/Volumes"))


def _write(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".talkies.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(_script())
        os.chmod(temporary, 0o755)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def place() -> dict[str, Any]:
    """Put the command in place, unless there is one; what ``status`` says then."""

    now = status()
    path = folder() / NAME
    if now["state"] == "ready" and not now["ours"]:
        return now
    if now["state"] == "taken":
        raise ValueError(TAKEN.format(now["path"]))
    if not _nothing_there(path) and not _put_here(path):
        if _is_talkies(path):
            return now
        raise ValueError(TAKEN.format(short(path)))
    if passing():
        raise ValueError(MOVE_FIRST)
    _write(path)
    return _changed()


def remove() -> dict[str, Any]:
    path = folder() / NAME
    if not _put_here(path):
        raise ValueError(f"Talkies didn’t put {short(path)} there, so it was left as it is")
    path.unlink()
    return _changed()


def _changed() -> dict[str, Any]:
    global _here
    _here = None
    return status()


def placed() -> Path | None:
    """The script, if Talkies put it there: for ``talkies uninstall``."""

    path = folder() / NAME
    return path if _put_here(path) else None


def refresh() -> None:
    """As Talkies starts: a script put there before leads to this Talkies, wherever it is now."""

    path = placed()
    if path is None or passing():
        return
    with contextlib.suppress(OSError):
        if path.read_text(encoding="utf-8") != _script():
            _write(path)
