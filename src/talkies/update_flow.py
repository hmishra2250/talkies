"""Updates as the user meets them: the service's side, for Settings and the menu (``Updates``),
and ``talkies update`` in a terminal (``command``). What is checked, and how, is updater.py's.

The service does one thing at a time, on a thread of its own, and only when asked: a check from
the window or the menu, a download, an install. The one thing it starts by itself is the daily
check, when behavior.check_for_updates is on; that never downloads anything.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import outbound, package, updater
from .config import state_dir
from .platform import python_command

LOG = logging.getLogger("talkies.updates")

DAY = 24 * 3600.0
COMMANDS = {
    "update_status",
    "update_check",
    "update_download",
    "update_cancel",
    "update_install",
    "update_copy",
    "update_page",
}
OFFERED = {"available", "ready"}  # found something: the menu shows it rather than asking again
BUSY = {"checking", "downloading", "installing"}


def _packaged() -> str:
    """The version of the installed package (the .deb); "" for any other install."""

    return (package.info() or {}).get("version", "")


class Updates:
    """Where checking for updates has got to, for the window, the menu and the daily check.

    ``state``: "idle" (not asked yet), "checking", "current", "unknown", "none", "available",
    "downloading", "ready" (downloaded and checked), "installing", or "failed" (a check that
    didn't get through). A download or install that failed goes back to where it can be tried
    again, with ``error`` saying why."""

    def __init__(
        self,
        automatic: Callable[[], bool],
        notify: Callable[[str, str], None],
        *,
        copy: Callable[[str], object] = lambda _text: None,
        install: Callable[[], updater.Install] = updater.this_install,
        now: Callable[[], float] = time.time,
        mark: Path | None = None,
        packaged: Callable[[], str] = _packaged,
    ) -> None:
        self._automatic = automatic
        self._notify = notify
        self._copy = copy
        self._this_install = install
        self._now = now
        self._mark_path = mark
        self._packaged = packaged
        self._running = packaged()  # made as the service starts, so this is what it runs
        self._mark: dict[str, Any] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._install: updater.Install | None = None
        self._team: str | None = None
        self._found: updater.Found | None = None
        self._file: Path | None = None
        self.state = "idle"
        self._error = ""
        self._percent = 0
        self._checked_at: float | None = None
        self._shown_at: float | None = None

    # --- what the window and the menu are told ----------------------------------------------------

    def waiting(self) -> str:
        """The version a package upgrade put in the place of the one that runs, while Talkies has
        yet to restart on it (cli._first_run); "" when there is none."""

        now = self._packaged()
        return now if self._running and now != self._running else ""

    def summary(self) -> dict[str, Any]:
        """For ``status``, which is asked for twice a second: no release notes."""

        found = self._found
        offered = self.state in {"available", "downloading", "ready", "installing"}
        return {
            "state": self.state,
            "percent": self._percent,
            "error": self._error,
            "name": found.release.name if offered and found and found.release else "",
            # When the menu asked: a window that just opened scrolls to the answer.
            "shown_at": self._shown_at,
            "waiting": self.waiting(),
        }

    def snapshot(self) -> dict[str, Any]:
        """Everything Settings shows, the notes with it."""

        install = self._installed()
        found, release = self._found, self._found.release if self._found else None
        held = release.asset_for(install.kind) if release else None
        return {
            **self.summary(),
            "build": self._running or install.build,
            "kind": install.kind,
            "checked_at": self._checked_at,
            "release": {
                "name": release.name,
                "tag": release.tag,
                "build": found.build,
                "notes": release.notes,
                "page": release.page,
                "preview": release.preview,
                "published": release.published,
                "size": held[0].size if held else None,
            }
            if found and release
            else None,
            "by_hand": found.by_hand if found else "",
            "command": updater.install_command(install.kind, self._file)
            if self._file
            else install.command,
            "releases_page": updater.RELEASES_PAGE,
        }

    def _installed(self) -> updater.Install:
        # After an upgrade, what a release is compared with is the version waiting to start.
        if self._install is None or self.waiting():
            self._install = self._this_install()
        return self._install

    # --- what they ask for ------------------------------------------------------------------------

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        if command == "update_check":
            menu = request.get("source") == "menu"
            if menu:
                self._shown_at = self._now()
            started = not (menu and self.state in OFFERED) and self._start("checking", self._check)
        elif command == "update_download":
            started = self._start("downloading", self._download, only_from="available")
        elif command == "update_install":
            started = self._start("installing", self._run_install, only_from="ready")
        else:
            started = False
            if command == "update_cancel" and self.state == "downloading":
                self._stop.set()
            elif command == "update_copy" and (text := self.snapshot()["command"]):
                self._copy(text)
            elif command == "update_page":
                try:
                    self._open_page()
                except (OSError, RuntimeError) as exc:
                    return {"ok": False, "error": str(exc), "update": self.snapshot()}
        return {"ok": True, "started": started, "update": self.snapshot()}

    def _open_page(self) -> None:
        """The release's page, in the browser: Talkies opens it, not the window, so that it is in
        the record of what left this computer."""

        release = self._found.release if self._found else None
        page = release.page if release else updater.RELEASES_PAGE
        outbound.open_target(page, outbound.Trip(outbound.OPENED, "GitHub", "update_page"))

    def _start(self, state: str, work: Callable[[], None], only_from: str = "") -> bool:
        with self._lock:
            if self.state in BUSY or (only_from and self.state != only_from):
                return False
            self.state, self._error, self._percent = state, "", 0
            self._stop.clear()

        def run() -> None:
            try:
                work()
            except updater.UpdateError as exc:
                LOG.info("Update, %s: %s", state, exc)
                self._error = "" if self._stop.is_set() else str(exc)
                self.state = only_from or "failed"
            except Exception:
                LOG.exception("Update failed while %s", state)
                self._error = "Something went wrong. Talkies’ log has the details"
                self.state = only_from or "failed"

        self._thread = threading.Thread(target=run, name="talkies-update", daemon=True)
        self._thread.start()
        return True

    def wait(self, timeout: float | None = 30) -> None:
        if self._thread:
            self._thread.join(timeout)

    # --- the work, on its thread ------------------------------------------------------------------

    def _check(self) -> None:
        install = self._installed()
        if install.kind == "app" and self._team is None and install.path:
            self._team = updater.team_of(install.path)
        # From here GitHub is asked, so a daily check isn't due for another day.
        self._remember(checked_at=self._now())
        self._file = None
        self._found = updater.check(install, updater.source(), team=self._team)
        self._checked_at = self._now()
        self.state = self._found.state

    def _download(self) -> None:
        found = self._found
        assert found is not None and found.release is not None

        def progress(done: int, total: int) -> None:
            self._percent = min(100, done * 100 // total)

        self._file = updater.download(
            found.release,
            self._installed(),
            updater.source(),
            team=self._team,
            progress=progress,
            stopped=self._stop.is_set,
        )
        self.state = "ready"

    def _run_install(self) -> None:
        """Hand over to a process of its own, which quits this one (updater.install_app). When
        that works, this never returns: Talkies is replaced and reopens."""

        if self._installed().kind != "app" or self._file is None:
            raise updater.UpdateError("Run the command shown to install it")
        log = state_dir() / "update.log"
        with log.open("wb") as handle:
            done = subprocess.run(
                python_command("talkies", "update", "--install", str(self._file)),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=handle,
                start_new_session=True,
                check=False,
            )
        if done.returncode != 0:
            lines = log.read_text("utf-8", errors="replace").strip().splitlines()
            raise updater.UpdateError(
                lines[-1].removeprefix("talkies: ") if lines else "The update didn’t finish"
            )

    # --- the daily check --------------------------------------------------------------------------

    def check_if_due(self) -> bool:
        """Called from the service's loop: once a day, if the user turned that on. Answers with a
        notification only when there is a newer Talkies, once for each."""

        if not self._automatic() or self.state in BUSY or self.state == "ready":
            return False
        if outbound.never():  # the user chose that: nothing to try, or to say it was stopped
            return False
        last = self._remembered().get("checked_at")
        now = self._now()
        # A clock set back leaves a time in the future: due again, rather than never.
        if isinstance(last, int | float) and 0 <= now - last < DAY:
            return False
        return self._start("checking", self._daily)

    def _daily(self) -> None:
        try:
            self._check()
        except updater.UpdateError as exc:
            LOG.info("The daily check for updates: %s", exc)
            self.state = "idle"  # nobody asked: nothing to show; tried again tomorrow
            return
        found = self._found
        if found is None or found.state != "available" or found.release is None:
            return
        if self._remembered().get("told") != found.build:
            self._remember(told=found.build)
            self._notify(
                f"{found.release.name} is out",
                "Check for Updates in Talkies’ menu shows what changed",
            )

    def _marks(self) -> Path:
        return self._mark_path or state_dir() / "update-check.json"

    def _remembered(self) -> dict[str, Any]:
        if self._mark is None:
            try:
                data = json.loads(self._marks().read_text("utf-8"))
            except (OSError, ValueError):
                data = {}
            self._mark = data if isinstance(data, dict) else {}
        return self._mark

    def _remember(self, **values: Any) -> None:
        self._mark = {**self._remembered(), **values}
        try:
            path = self._marks()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_text(json.dumps(self._mark) + "\n", encoding="utf-8")
        except OSError:
            LOG.warning("Couldn't note when updates were checked", exc_info=True)


# --- talkies update -------------------------------------------------------------------------------


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "update", help="ask GitHub whether there is a newer Talkies, and get it"
    )
    parser.add_argument("--check", action="store_true", help="only say whether there is one")
    parser.add_argument("--yes", action="store_true", help="download it without asking")
    parser.add_argument("--previews", action="store_true", help="count preview releases too")
    parser.add_argument("--install", type=Path, metavar="DMG", help=argparse.SUPPRESS)


def plain(text: str) -> str:
    """Release notes as a terminal may show them: no control characters, which could move the
    cursor or rewrite what is on screen."""

    return re.sub(r"[^\n\t\x20-\x7e\u00a0-\U0010ffff]", "", text)


def command(
    args: argparse.Namespace,
    *,
    install: updater.Install | None = None,
    ask: Callable[[str], bool] | None = None,
) -> int:
    install = install or updater.this_install()
    try:
        if args.install:
            return _install(args.install, install)
        return _update(args, install, ask or _ask)
    except updater.UpdateError as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        return 1


def _ask(question: str) -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in {"y", "yes"}
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _install(image: Path, install: updater.Install) -> int:
    if install.kind != "app" or install.path is None:
        raise updater.UpdateError("Only Talkies.app from the disk image installs itself this way")
    team = updater.team_of(install.path)
    if team is None:
        raise updater.Refused("This copy of Talkies has no Apple team to check a new one against")
    held = updater.install_app(image, install.path, team)
    print(f"Talkies {held} is installed and open.")
    return 0


def _update(args: argparse.Namespace, install: updater.Install, ask: Callable[[str], bool]) -> int:
    where = updater.source()
    print(f"This is Talkies {install.build}. Asking GitHub which releases there are…")
    team = updater.team_of(install.path) if install.kind == "app" and install.path else None
    found = updater.check(install, where, previews=args.previews, team=team)
    release = found.release
    if release is None:
        print("There is no release yet.")
        return 0
    if found.state == "current":
        print(f"It is up to date: the newest release is {plain(release.name)}.")
        return 0
    if found.state == "unknown":
        print(
            f"The newest release is {plain(release.name)}, the same version as this install, which "
            "doesn't say which commit it was built from."
        )
    else:
        print(f"\n{plain(release.name)} is out ({found.build}).\n")
        if release.notes:
            print(plain(release.notes) + "\n")
    print(release.page)
    if install.kind not in updater.ASSETS:
        if install.command:
            print(f"\nTo update this install, run:\n  {install.command}")
        else:
            print("\nTo update this install, follow the instructions on that page.")
        return 0
    if args.check:
        return 0
    if found.by_hand:
        raise updater.Refused(found.by_hand)
    held = release.asset_for(install.kind)
    assert held is not None  # by_hand says so otherwise
    if not (args.yes or ask(f"\nDownload it ({updater.size_label(held[0].size)})?")):
        print("Nothing was downloaded. `talkies update --yes` downloads it without asking.")
        return 0
    file = updater.download(release, install, where, team=team, progress=_progress())
    print("Downloaded, and checked against the release's checksum", end="")
    print(" and this app's signature." if install.kind == "app" else ".")
    if install.kind == "deb":
        print(f"\nTo install it, run:\n  {updater.install_command('deb', file)}")
        print("Then open Talkies: it restarts on the new version.")
        return 0
    if not ask("Install it now? Talkies quits and opens again."):
        print("It isn't installed. Run `talkies update` again when you're ready.")
        return 0
    return _install(file, install)


def _progress() -> Callable[[int, int], None]:
    shown = -1

    def show(done: int, total: int) -> None:
        nonlocal shown
        percent = done * 100 // total
        if sys.stdout.isatty() and percent != shown:
            shown = percent
            end = "\n" if percent == 100 else ""
            print(f"\r{percent}% of {updater.size_label(total)}", end=end, flush=True)

    return show
