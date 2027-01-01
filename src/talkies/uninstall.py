"""``talkies uninstall``: take Talkies out of this user's account, and say what is left.

It undoes what setup did: the background service or login item, the keyboard shortcuts, the app
grid entry, the app a source install built, and the helpers and runtimes Talkies made for itself.
Then it names the one step it can't do from inside the program (dragging the app to the Bin, or
``apt remove``).

The assistants that were connected to Talkies are named, and it offers to take Talkies out of their
files too: left there, each of their sessions tries to start a Talkies that is gone.

Recordings, history, notes and settings are never part of that. They stay where they are, and are
listed with their sizes. ``--delete-data`` deletes them, and the speech models, only after a phrase
is typed at a terminal: there is no flag that skips the question, so a script can't. What a link
leads to (recordings moved to a larger disk, settings kept among somebody's dotfiles) is deleted
only when it is plainly Talkies' own; else it is left, and named.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import install, macos_bundle, macos_window, mcp_install, package, shell_command
from .config import config_dir, data_dir, runtime_dir, state_dir
from .install import NotNow
from .platform import IS_MACOS

PHRASE = "delete my recordings"
MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
# What Talkies' data folder holds, and how it names a recording: to know its own by.
KEPT = {"recordings", "meetings", "notes", "sounds", "added-files", "bin", "runtimes"}
RECORDING = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-\d+-[a-z]+\.\w+")
# The names in Talkies' folders as far as their first dot, for one that turns out to be a link: what
# else is where it leads is somebody's own. A name that is missing here is left and named.
DATA, STATE, SETTINGS, LOGS = "data", "state", "settings", "logs"
NAMES = {
    DATA: KEPT | {"benchmark"},
    STATE: {
        "app-icons",
        "calendar",
        "calls",
        "chat-sessions",
        "chats",
        "coding-agents",
        "collections",
        "config",
        "dashboard-port",
        "dashboard-token",
        "dictionary-offers",
        "history",
        "importing",
        "imports",
        "last-seen",
        "left",
        "live-panel-frame",
        "muted",
        "package-setup",
        "pill-position",
        "project-folders",
        "projects",
        "return-key",
        "run",
        "service",
        "setup",
        "shadow",
        "shared-words",
        "terminals-asked",
        "text-size",
        "update",
        "update-check",
        "updates",
        "wayland-portal-token",
        "why-not",
        "window-frame",
        "word-origins",
    },
    SETTINGS: {"config", "destinations", "templates"},
}
# Recordings, notes and added files are called by when they were made.
STAMPED = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d.*")
MOST_SAID = 10


@dataclass(slots=True)
class Plan:
    """What goes, what stays, and what the user does last."""

    program: list[Path] = field(default_factory=list)
    data: list[tuple[str, Path]] = field(default_factory=list)
    models: list[Path] = field(default_factory=list)
    assistants: list[tuple[mcp_install.Client, Path]] = field(default_factory=list)
    last_step: str = ""
    kinds: dict[Path, str] = field(default_factory=dict)  # which of Talkies' folders each is


def model_folders() -> list[Path]:
    """The speech and speaker models in the Hugging Face cache that Talkies downloads. Other
    programs may use the same ones, which is why they are listed by name."""

    from . import diarize, meaning, nemotron, speech_model, transcriber

    repos = {*speech_model.SIZES, *transcriber.WHISPER_REVISIONS, nemotron.MODEL[0], meaning.REPO}
    # Whisper small stands in for Parakeet in every language but English.
    repos |= {diarize.SEGMENTATION[0], diarize.EMBEDDING[0], "Systran/faster-whisper-small"}
    try:
        from huggingface_hub import constants

        cache = Path(constants.HF_HUB_CACHE)
    except ImportError:
        cache = Path.home() / ".cache/huggingface/hub"
    folders = [cache / f"models--{repo.replace('/', '--')}" for repo in sorted(repos)]
    return [folder for folder in folders if folder.is_dir()]


def _ours(app: Path) -> bool:
    """Whether ``app`` is a Talkies.app that a source install built (macos_bundle.build_app), and
    not something else at that path."""

    return (app / "Contents/Resources" / macos_bundle._FINGERPRINT_FILE).is_file()


def plan(home: Path | None = None) -> Plan:
    account = home
    home = home or Path.home()
    made = Plan()
    if IS_MACOS:
        app = macos_bundle.running_bundle()
        built = macos_bundle.default_app_path()
        made.program = [install.login_agent_path(), install.launch_agent_path()]
        if _ours(built):
            made.program.append(built)
        made.last_step = f"Drag {app} to the Bin" if app else "Run: uv tool uninstall talkies-local"
        logs = home / "Library/Logs/talkies"
    else:
        units = install._linux_user_dir("XDG_CONFIG_HOME", ".config", account) / "systemd/user"
        made.program = [
            units / "talkies.service",
            units / "talkies.service.before-package",
            units / install.TRAY_SERVICE,
            *install._user_entry_paths(account),
        ]
        # Earlier installs ignored XDG locations. Include their own launchers and units too.
        legacy = home / ".config/systemd/user"
        for path in (
            legacy / "talkies.service",
            legacy / "talkies.service.before-package",
            legacy / install.TRAY_SERVICE,
            *install._user_entry_paths(home),
        ):
            if path not in made.program:
                made.program.append(path)
        made.last_step = (
            "Run: sudo apt purge talkies"
            if package.info()
            else "Run: uv tool uninstall talkies-local"
        )
        logs = None
        # Without it, the package installed again would think this account is set up.
        made.program.append(install.setup_mark())
    # What Talkies built or downloaded to run, which sits beside the recordings.
    made.program += [data_dir() / "bin", data_dir() / "runtimes", state_dir() / "updates"]
    if command := shell_command.placed():
        made.program.append(command)
    made.program = [path for path in made.program if path.exists() or path.is_symlink()]
    made.data = [
        (label, path)
        for label, path in (
            ("Recordings, meetings and voice notes", data_dir()),
            ("History, voiceprints and chats", state_dir()),
            ("Settings, dictionary and templates", config_dir()),
            ("Logs", logs),
        )
        if path is not None and path.is_dir()
    ]
    made.kinds = {data_dir(): DATA, state_dir(): STATE, config_dir(): SETTINGS}
    if logs is not None:
        made.kinds[logs] = LOGS
    made.models = model_folders()
    made.assistants = mcp_install.connected()
    return made


def size_of(path: Path) -> int:
    total = 0
    for folder, _folders, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
    return total


def _label(size: int) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def _delete(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _in(folder: Path) -> list[Path]:
    """What a folder holds; nothing where that can't be seen."""

    try:
        return sorted(folder.iterdir())
    except OSError:
        return []


def _is_ours(folder: Path) -> bool:
    """Whether a folder that a link leads to is plainly Talkies' own: called talkies, or in one
    that is, or holding only what Talkies makes. Never one kept in git, by itself or among
    somebody's dotfiles, or one that can't be looked into."""

    try:
        if not folder.is_dir() or any((one / ".git").exists() for one in (folder, *folder.parents)):
            return False
        os.listdir(folder)
    except OSError:
        return False
    if folder.name.casefold() == "talkies":
        return True
    if folder.name in KEPT and folder.parent.name.casefold() == "talkies":
        return True
    held = {item.name for item in _in(folder)} - {".DS_Store"}
    return bool(held) and (
        ("recordings" in held and held <= KEPT) or all(map(RECORDING.fullmatch, held))
    )


def _own(item: Path, kind: str) -> bool:
    """Whether something in a folder that a link leads to has a name Talkies gives there."""

    if kind in NAMES:
        return item.name.lstrip(".").partition(".")[0] in NAMES[kind]
    if kind == LOGS:
        return ".log" in item.suffixes
    return kind in KEPT and STAMPED.fullmatch(item.name.lstrip(".")) is not None


def _others(folder: Path, kind: str, known: tuple[Path, ...]) -> list[Path]:
    """What isn't Talkies' own in a folder that a link leads to, but for the Finder's notes and a
    link back to one of the ``known`` folders, which goes with it."""

    return [
        one
        for one in _in(folder)
        if not _own(one, kind)
        and one.name != ".DS_Store"
        and not (one.is_symlink() and one.resolve() in known)
    ]


@dataclass(slots=True)
class Link:
    """A link that is one of Talkies' folders, or in one. ``kind``: what Talkies has there.
    ``others``: what would stay, as it isn't Talkies' own; all of it, or some things in it."""

    path: Path
    to: Path
    kind: str
    others: list[Path]


def _links(path: Path, kind: str, *, led: bool = False) -> list[Link]:
    """The links that a folder of Talkies' is or holds, however deep. Not those that lead nowhere,
    into the folder or back out to one around it; nor, where a link ``led`` to it, those in what
    isn't Talkies' own."""

    here = path.resolve()
    if path.is_symlink():
        found = [path]
    else:
        found = []
        for folder, folders, files in os.walk(path):
            if led and Path(folder) == path:
                folders[:] = [name for name in folders if _own(Path(name), kind)]
                files = [name for name in files if _own(Path(name), kind)]
            if kind == DATA and Path(folder) == path:  # programs of Talkies', not anybody's files
                folders[:] = [name for name in folders if name not in {"bin", "runtimes"}]
            found += [
                one for name in (*folders, *files) if (one := Path(folder, name)).is_symlink()
            ]
    links = []
    for link in sorted(found):
        there = link.resolve()
        inside = link != path and (there.is_relative_to(here) or here.is_relative_to(there))
        if not link.exists() or inside:
            continue
        part = link.relative_to(path).parts[0] if link != path and kind == DATA else kind
        others = _others(there, part, (here,)) if _is_ours(there) else [there]
        links.append(Link(link, there, part, others))
    return links


def _erase(path: Path, kind: str, seen: tuple[Path, ...] = ()) -> list[Path]:
    """Delete one of the user's folders of Talkies', and of what its links lead to what is
    Talkies' own; returns what was left. ``seen``: the folders whose links led here."""

    left = []
    known = (*seen, path.resolve())
    for link in _links(path, kind, led=bool(seen)):
        if link.others == [link.to]:
            left.append(link.to)
        elif link.to not in known or link.path == path:
            left += _erase(link.to, link.kind, known if link.path != path else (path,))
    if path.is_symlink() or not path.is_dir():
        _delete(path)
        return left
    others = _others(path, kind, known) if seen else []
    for item in list(path.iterdir()):
        if item not in others and not (others and item.name == ".DS_Store"):
            _delete(item)
    with contextlib.suppress(OSError):  # the top of a disk stays, empty
        path.rmdir()
    return left + others


def _some(paths: list[Path], name: Callable[[Path], str] = str) -> list[str]:
    more = len(paths) - MOST_SAID
    return [name(one) for one in paths[:MOST_SAID]] + ([f"and {more} more"] if more > 0 else [])


def _run(command: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=False, capture_output=True, text=True)
    except OSError as exc:  # no systemd or gsettings here
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def remove_shortcuts(run: Callable[..., Any] = _run) -> int:
    """Take Talkies' shortcuts out of GNOME's custom ones, leaving the user's others in order."""

    ours = {
        install.KEYBINDING_PATH,
        install.CONTEXT_KEYBINDING_PATH,
        install.NOTE_KEYBINDING_PATH,
    }
    listed = run(["gsettings", "get", MEDIA_KEYS, "custom-keybindings"])
    if listed.returncode != 0:
        return 0
    try:
        paths = [str(item) for item in ast.literal_eval(listed.stdout.strip().removeprefix("@as "))]
    except (ValueError, SyntaxError):
        return 0
    kept = [path for path in paths if path not in ours]
    if len(kept) == len(paths):
        return 0
    value = repr(kept) if kept else "@as []"
    if run(["gsettings", "set", MEDIA_KEYS, "custom-keybindings", value]).returncode != 0:
        return 0
    for path in ours & set(paths):
        run(["gsettings", "reset-recursively", f"{MEDIA_KEYS}.custom-keybinding:{path}"])
    return len(paths) - len(kept)


def stop(run: Callable[..., Any] = _run, quit_app: Callable[[], str] | None = None) -> None:
    """Stop Talkies for good, or NotNow while it is recording or saving."""

    outcome = (quit_app or _quit)()
    if outcome == "busy":
        if install.busy_with() == install.NO_ANSWER:  # it may never: say how to end it
            raise NotNow(install.when_it_hangs("run `talkies uninstall` again"))
        raise NotNow("Talkies is recording, or saving something. Stop it first, then try again")
    if outcome == "unsaved":
        raise NotNow("The Talkies window has something that isn't saved. Save it, then try again")
    if outcome == "stuck":
        raise NotNow("Talkies didn't quit. Quit it from its menu first, then try again")
    if IS_MACOS:
        install.retire_daemon_launch_agent(run)
        return
    run(["systemctl", "--user", "disable", "--now", "talkies.service", install.TRAY_SERVICE])


def _quit() -> str:
    if not IS_MACOS:  # systemctl stops the rest (stop); the window is a program of its own
        if install.busy():
            return "busy"
        from . import linux_tray

        return "unsaved" if linux_tray.close_windows(_window_process) == "busy" else "quit"
    outcome = install.quit_running_app()
    if outcome in {"none", "quit"}:
        macos_window.quit_running()  # a program of its own, inside the app
    return outcome


def _window_process(name: str) -> int | None:
    """The process that has this name on the session bus, asked with what systemd brings."""

    bus = "org.freedesktop.DBus"
    ask = ["busctl", "--user", "call", bus, "/org/freedesktop/DBus", bus]
    try:
        reply = subprocess.run(
            [*ask, "GetConnectionUnixProcessID", "s", name],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    kind, _, number = reply.stdout.strip().partition(" ")  # "u 4312"
    return int(number) if reply.returncode == 0 and kind == "u" and number.isdigit() else None


def remove(made: Plan, run: Callable[..., Any] = _run) -> list[str]:
    """Delete the program's own files; returns what couldn't be."""

    failed = []
    for path in made.program:
        try:
            _delete(path)
        except OSError as exc:
            failed.append(f"{path}: {exc.strerror or exc}")
    if not IS_MACOS:
        run(["systemctl", "--user", "daemon-reload"])
        remove_shortcuts(run)
    return failed


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "uninstall", help="take Talkies out of this account; your recordings stay"
    )
    parser.add_argument("--dry-run", action="store_true", help="only list what would go and stay")
    parser.add_argument(
        "--delete-data",
        action="store_true",
        help="also delete recordings, history, settings and models, after asking you to type it",
    )


def _confirmed(answer: Callable[[str], str]) -> bool:
    try:
        return answer(f'Type "{PHRASE}" to delete them, or press Return to keep them: ') == PHRASE
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _disconnected(made: Plan, answer: Callable[[str], str] | None) -> bool:
    """Whether to take Talkies out of the assistants' files, asked where somebody can answer."""

    if not made.assistants or (answer is None and not sys.stdin.isatty()):
        return False
    try:
        said = (answer or input)("Take Talkies out of these assistants' files too? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return said.strip().lower() in {"y", "yes"}


def _disconnect(made: Plan) -> list[str]:
    """Take it out of each; returns what couldn't be."""

    failed = []
    for client, _path in made.assistants:
        try:
            print(mcp_install.disconnect(client.key))
        except (mcp_install.InstallError, OSError) as exc:
            failed.append(f"{client.name}'s entry: {str(exc).rstrip(':')}")
    return failed


def command(
    args: argparse.Namespace,
    *,
    run: Callable[..., Any] = _run,
    quit_app: Callable[[], str] | None = None,
    answer: Callable[[str], str] | None = None,
) -> int:
    made = plan()
    print("This takes out of your account:" if not args.dry_run else "This would go:")
    print("  the background service, login item and keyboard shortcuts")
    for path in made.program:
        print(f"  {path}")
    kept = [*made.data, *(("Speech model", path) for path in made.models)]
    if kept:
        print("\nAnd leaves, unless you delete it yourself:")
        for label, path in kept:
            print(f"  {label}: {path} ({_label(size_of(path))})")
            links = _links(path, made.kinds.get(path, ""))
            for link in links[:MOST_SAID]:
                what = "It" if link.path == path else f"{link.path.relative_to(path)} in it"
                stays = ", which would stay" if link.others == [link.to] else ""
                print(f"    {what} is a link to {link.to}{stays}")
                if link.others and not stays:
                    named = ", ".join(_some(link.others, lambda one: one.name))
                    print(f"    Not Talkies' own there, so it would stay: {named}")
            if len(links) > MOST_SAID:
                print(f"    and {len(links) - MOST_SAID} more links")
    if made.assistants:
        print("\nThese assistants are connected to Talkies, in files of their own:")
        for client, path in made.assistants:
            print(f"  {client.name}: {path}")
    if args.dry_run:
        print(f"\nLast, by you: {made.last_step}")
        return 0
    delete = False
    if args.delete_data and kept:
        if answer is None and not sys.stdin.isatty():
            print("talkies: --delete-data asks first, so it needs a terminal", file=sys.stderr)
            return 2
        print("\nEverything listed above would be deleted. It can't be undone.")
        delete = _confirmed(answer or input)
        if not delete:
            print("Your files stay.")
    disconnect = _disconnected(made, answer)
    print()
    try:
        stop(run, quit_app)
    except NotNow as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        return 1
    failed = remove(made, run)
    if disconnect:
        failed += _disconnect(made)
    elif made.assistants:
        print("The assistants stay connected, to a Talkies that is gone. Before the last step,")
        print("this disconnects one:")
        # In full: a `talkies` that Settings put in place has just gone.
        talkies = shlex.join(install.talkies_command())
        for client, _path in made.assistants:
            print(f"  {talkies} mcp install {client.key} --remove")
    left: list[Path] = []
    if delete:
        before = len(failed)
        for path in [*(path for _label_, path in made.data), *made.models, runtime_dir()]:
            try:
                if path.exists():
                    left += _erase(path, made.kinds.get(path, ""))
            except OSError as exc:
                failed.append(f"{path}: {exc.strerror or exc}")
        if left:
            print("Not everything is deleted. This isn't Talkies' own, so it was left:")
            for line in _some(left):
                print(f"  was left: {line}")
        elif len(failed) == before:
            print("Your recordings, history, settings and Talkies' models are deleted.")
    for line in failed:
        print(f"talkies: couldn't delete {line}", file=sys.stderr)
    print(f"Talkies is out of your account. Last step: {made.last_step}")
    return 1 if failed or left else 0
