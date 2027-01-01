"""Import completed recordings from an explicitly chosen folder through FileJobs.

A folder is looked through when the command asks (``talkies inbox scan``), and once a minute if it
was chosen in Settings: a line of ``[recording_folders]`` in config.toml, which says whether its
recordings are conversations, kept private, or the user's own thoughts, kept as voice notes that
assistants may read. Both ways it is the same scan, with the same receipts."""

from __future__ import annotations

import argparse
import hashlib
import logging
import math
import os
import re
import secrets
import sqlite3
import stat
import sys
import threading
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from . import files, published
from .config import config_dir, data_dir, save_recording_folders, state_dir
from .store import meeting_title
from .text import for_terminal

LOG = logging.getLogger(__name__)

EXTENSIONS = {".m4a", ".mp3", ".wav", ".mp4", ".mov", ".aac", ".flac", ".ogg", ".webm", ".caf"}
MAX_FILES = 500  # new ones in a scan; those imported already don't count
MINE, PRIVATE = "mine", "private"
CHECK_SECONDS = 60.0  # between two looks at the folders chosen in Settings
LISTED = 5  # files named in Settings, of each folder and kind


class _Full(Exception):
    """This scan has had its MAX_FILES."""


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _made(info: os.stat_result) -> datetime | None:
    """When it was recorded: a recorder closes its file at the end, and copying keeps that time.
    None for a file that was given none on its way here."""

    made = datetime.fromtimestamp(info.st_mtime).astimezone()
    return made if made.year >= 2000 and made <= datetime.now().astimezone() else None


def _shown(path: Path) -> str:
    from .project_words import shown

    return shown(path)


def _path(folder: str) -> Path:
    """A folder as config.toml has it or somebody typed it, perhaps in quotes."""

    folder = folder.strip()
    if len(folder) > 1 and folder[0] == folder[-1] and folder[0] in "\"'":
        folder = folder[1:-1]
    return Path(os.path.normpath(os.path.expanduser(folder))) if folder else Path()


def checked(path: Path) -> Path:
    """``path``, if recordings can be looked for there."""

    if not path.is_absolute() or "\n" in str(path):
        raise ValueError("Give the folder’s whole path, such as ~/Phone-recordings")
    if path.is_symlink():
        raise ValueError(f"{path} is a link. Choose the folder itself")
    if not path.exists():
        raise ValueError(f"There is no folder at {path}")
    if not path.is_dir():
        raise ValueError(f"{path} is a file. Choose the folder it is in")
    if any(
        path.resolve().is_relative_to(root.resolve())
        for root in (data_dir(), state_dir(), config_dir())
    ):
        raise ValueError("Choose a folder outside Talkies own storage")
    return path


def holds_more(path: Path, home: Path | None = None) -> bool:
    """Whether far more than somebody's recordings arrives there: Downloads, a home folder."""

    home = home or Path.home()
    if path in (home, *home.parents) or path.parent == home.parent:
        return True
    if path.name.casefold() == "downloads" or path in (home / "Desktop", home / "Documents"):
        return True
    # On Linux its name is in the user's language.
    places = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
    try:
        named = re.search(
            r'^XDG_DOWNLOAD_DIR="\$HOME/([^"]+)"', places.read_text("utf-8"), re.MULTILINE
        )
    except (OSError, UnicodeDecodeError):
        return False
    return named is not None and path == home / named[1]


def _recordings(folder: Path, phone_only: bool = False) -> Iterator[Path]:
    with os.scandir(folder) as entries:
        for item in entries:
            if (
                not item.name.startswith(".")
                and item.is_file(follow_symlinks=False)
                and Path(item.name).suffix.lower() in EXTENSIONS
                and (not phone_only or files.from_phone(item.name))
            ):
                yield Path(item.path)


def _receipts(store: Any) -> None:
    with store._connect() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS recording_inbox (sha256 TEXT PRIMARY KEY)")


def remember(store: Any, digest: str) -> None:
    _receipts(store)
    with store._connect() as connection:
        connection.execute("INSERT OR IGNORE INTO recording_inbox VALUES (?)", (digest,))


def known(store: Any, digest: str) -> bool:
    _receipts(store)
    with store._connect() as connection:
        if connection.execute(
            "SELECT 1 FROM recording_inbox WHERE sha256 = ?", (digest,)
        ).fetchone():
            return True
        # Repair a crash between saving the transcript and writing the receipt.
        row = connection.execute(
            "SELECT 1 FROM transcripts WHERE json_valid(metadata_json) AND "
            "json_extract(metadata_json, '$.inbox_sha256') = ? LIMIT 1",
            (digest,),
        ).fetchone()
    if row:
        remember(store, digest)
    return bool(row)


class _CheckedSource:
    def __init__(self, source: Any, path: Path, before: tuple[int, ...], digest: str) -> None:
        self.source, self.path, self.before, self.digest = source, path, before, digest
        self.heard = hashlib.sha256()
        self.left = before[2]

    def read(self, size: int) -> bytes:
        value = self.source.read(size)
        self.heard.update(value)
        self.left -= len(value)
        if self.left == 0 and (
            _identity(os.fstat(self.source.fileno())) != self.before
            or _identity(self.path.lstat()) != self.before
            or self.heard.hexdigest() != self.digest
        ):
            raise ValueError("Recording changed while copying; it will be tried next time")
        return value


@dataclass(frozen=True, slots=True)
class _Seen:
    identity: tuple[int, ...]
    digest: str
    outcome: dict[str, Any] | None = None


class RecordingInbox:
    def __init__(self, service: Any) -> None:
        self.service = service
        self.lock = threading.Lock()
        self.running = False
        self.result: dict[str, Any] = {"ok": True, "running": False, "items": []}
        # The latest scans, by whose "scan" each command finds its own, whoever asked next.
        self.scans: deque[dict[str, Any]] = deque(maxlen=8)
        # Each file of the folders as it was last looked at, its content and what came of it.
        self.seen: dict[Path, _Seen] = {}
        # Of each folder chosen in Settings, by its path: what the last look at it came to.
        self.looked: dict[Path, dict[str, Any]] = {}
        self.again: set[Path] = set()  # those whose failed files somebody asked to try again
        self.wake = threading.Event()

    def command(self, request: dict[str, Any]) -> dict[str, Any]:
        action = request.get("action", "status")
        if action == "folders":
            return self.folders()
        if action == "look":
            return self._preview(_path(str(request.get("folder", ""))))
        if action == "choose":
            self.choose(str(request.get("folder", "")), request.get("rule"))
            return self.folders()
        if action == "check":
            self.again.add(_path(str(request.get("folder", ""))))
            self.wake.set()
            return self.folders()
        if action == "status":
            with self.lock:
                found, key = self.result, request.get("scan")
                if key is not None:
                    found = next((scan for scan in self.scans if scan["scan"] == key), None)
                if found is None:  # Talkies was started again meanwhile
                    raise ValueError("The check of this folder was cut short. Run it again")
                return {**found, "running": self.running and found is self.result}
        if action != "scan":
            raise ValueError("Choose scan or status")
        path = Path(str(request.get("folder", ""))).expanduser().absolute()
        settle = request.get("settle", 30)
        if not isinstance(settle, int | float) or not math.isfinite(settle) or settle < 5:
            raise ValueError("Wait at least 5 seconds for recordings to settle")
        checked(path)
        with self.lock:
            if self.running:
                # Never answered with that scan: it may be of another folder, or only a preview.
                other = self.result["folder"]
                said = f"Talkies is still checking {other}. Try again when that is done"
                return {"ok": False, "busy": True, "folder": other, "error": said}
            self.running = True
            apply, again = request.get("apply") is True, request.get("again") is not False
            phone_only, chosen = (request.get(k) is True for k in ("phone_only", "chosen"))
            key = secrets.token_hex(8)
            self.result = {"ok": True, "scan": key, "folder": str(path), "items": []}
            self.scans.append(self.result)
            threading.Thread(
                target=self._work,
                args=(path, settle, apply, again, phone_only, chosen),
                name="talkies-recording-inbox",
                daemon=True,
            ).start()
            return {**self.result, "running": True}

    def _came_of(self, path: Path, row: dict[str, Any]) -> None:
        """What the file came to, which stands until it changes or somebody asks again."""

        self.seen[path] = replace(self.seen[path], outcome=row)
        self._report(row)

    def _report(self, row: dict[str, Any]) -> None:
        with self.lock:
            self.result["items"].append(row)

    def _work(
        self,
        folder: Path,
        settle: float,
        apply: bool,
        again: bool,
        phone_only: bool = False,
        chosen: bool = False,
    ) -> None:
        """``chosen``: for Settings, so it ends when the folder is taken out there."""

        if again:  # somebody asked, rather than the watch: what failed is tried once more
            for path, seen in self.seen.items():
                if path.parent == folder:
                    self.seen[path] = replace(seen, outcome=None)
        try:
            count = 0
            for path in _recordings(folder, phone_only):
                if chosen and self.rule(folder) is None:
                    break
                try:
                    count += self._one(path, settle, apply, room=count < MAX_FILES)
                except _Full:
                    said = (
                        f"Only the first {MAX_FILES} new recordings were taken. Once they are "
                        "imported, run this again for the rest"
                        if apply
                        else f"Only the first {MAX_FILES} new recordings are listed. Import "
                        "them with --apply, then run this again for the rest"
                    )
                    self._report({"state": "limit", "message": said})
                    break
                except (OSError, ValueError, sqlite3.Error) as exc:
                    said = published.problem(exc) if isinstance(exc, OSError) else str(exc)
                    self._report({"name": path.name, "state": "failed", "error": said})
        except OSError as exc:
            with self.lock:
                self.result.update(ok=False, error=published.problem(exc))
        finally:
            with self.lock:
                self.running = False

    def _one(self, path: Path, settle: float, apply: bool, *, room: bool = True) -> bool:
        """Look at one file, and import it. True when it was new; _Full when there is no ``room``
        for a new one in this scan."""

        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                return False
            if not 0 < info.st_size <= files.MAX_BYTES:
                self._report(
                    {"name": path.name, "state": "skipped", "reason": "empty or too large"}
                )
                return False
            if time.time() - max(info.st_mtime, info.st_ctime) < settle:
                self._report({"name": path.name, "state": "waiting"})
                return False
            before = _identity(info)
            seen = self.seen.get(path)
            if seen is None or seen.identity != before:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
                if (
                    _identity(os.fstat(source.fileno())) != before
                    or _identity(path.lstat()) != before
                ):
                    raise ValueError("Recording changed while checking; it will be tried next time")
                seen = self.seen[path] = _Seen(before, digest)
            if seen.outcome is not None:
                self._report(seen.outcome)
                return False
            digest = seen.digest
            if known(self.service.store, digest):
                self._came_of(path, {"name": path.name, "state": "already imported"})
                return False
            if not room:
                raise _Full
            if not apply:
                self._report({"name": path.name, "state": "ready", "bytes": info.st_size})
                return True
            source.seek(0)
            added = self.service.files.add(
                path.name,
                info.st_size,
                inbox_sha256=digest,
                made=_made(info),
                own=self.rule(path.parent) == MINE,
            )
            key = added["file"]["id"]
            try:
                self.service.files.receive(
                    key, _CheckedSource(source, path, before, digest), info.st_size
                )
            except files.FileError as exc:  # cancelled in the window, while it was copied
                self._came_of(path, {"name": path.name, "state": "failed", "error": str(exc)})
                return True
        # Import one at a time. Existing FileJobs gives dictation priority and never sends notes.
        while True:
            job = next((j for j in self.service.files.listing()["files"] if j["id"] == key), None)
            if job is None:
                self._came_of(path, {"name": path.name, "state": "cancelled"})
                return True
            if job["state"] not in files.WORKING:
                self._came_of(
                    path,
                    {
                        "name": path.name,
                        "state": job["state"],
                        "transcript_id": job["transcript_id"],
                        "error": job["error"],
                    },
                )
                return True
            time.sleep(0.2)

    # ---- the folders chosen in Settings --------------------------------------------------------

    def rule(self, folder: Path) -> str | None:
        """What the user said this folder's recordings are; None: it isn't one of those chosen.
        Anything but "mine" is private."""

        for kept, rule in self.service.config.recording_folders.items():
            if _path(kept) == folder:
                return MINE if rule == MINE else PRIVATE
        return None

    def _preview(self, path: Path) -> dict[str, Any]:
        """What is in a folder somebody may choose. Its files are only named, none is opened."""

        names = sorted(one.name for one in _recordings(checked(path)))
        return {
            "ok": True,
            "folder": _shown(path),
            "count": len(names),
            "names": names[:LISTED],
            "holds_more": holds_more(path),
            "rule": self.rule(path),
        }

    def choose(self, folder: str, rule: object) -> None:
        """Bring in what is in ``folder`` and arrives there from now on (None: no longer). What
        has come in already stays as it is."""

        if rule not in (MINE, PRIVATE, None):
            raise ValueError("Say whether these are your own thoughts or conversations")
        path = _path(folder)
        if rule is not None and self.rule(path) is None:
            checked(path)
        had = self.service.config.recording_folders
        folders = {kept: value for kept, value in had.items() if _path(kept) != path}
        if rule is not None:
            folders[_shown(path)] = str(rule)
        save_recording_folders(folders, was=had)
        self.service.config.recording_folders = folders
        if rule is None:
            self.looked.pop(path, None)
        self.wake.set()

    def _waits(self) -> str:
        """Why no folder is looked through now: what the user is doing comes first."""

        service = self.service
        if service.active or service._ending or service._finishing:
            return "Waiting until what you are recording is done"
        if not service.model_ready():
            return "Waiting for the speech model, which isn’t downloaded yet"
        if time.monotonic() < service._held_until:
            return "Waiting for the update"
        return ""

    def check_folders(self) -> None:
        """One look at each folder chosen, as the command's own watch takes it. Whatever is wrong
        with one is said in Settings, and looked at again the next time."""

        for kept in list(self.service.config.recording_folders):
            path = _path(kept)
            now = self.looked.setdefault(path, {})
            now["waits"] = self._waits()
            if now["waits"]:
                continue
            again = path in self.again
            try:
                request = {"action": "scan", "folder": str(checked(path)), "apply": True}
                begun = self.command({**request, "again": again, "chosen": True})
                if begun.get("busy"):  # with what the command asked for
                    continue
                self.again.discard(path)
                now.setdefault("result", begun)
                while (result := self._scan(begun["scan"]))["running"]:
                    if not now.get("checked"):
                        now["result"] = result  # the first time takes longest: as it goes
                    time.sleep(0.2)
                now.update(result=result, problem=result.get("error", ""))
            except (OSError, ValueError) as exc:
                now["problem"] = published.problem(exc) if isinstance(exc, OSError) else str(exc)
            now["checked"] = datetime.now().astimezone().isoformat()

    def _scan(self, key: str) -> dict[str, Any]:
        found = self.command({"action": "status", "scan": key})
        return {**found, "items": list(found["items"])}

    def watch(self, running: Any) -> None:
        """Look at the folders now and every minute, while ``running()``."""

        while running():
            self.wake.clear()
            try:
                self.check_folders()
            except Exception:
                LOG.exception("Looking for new recordings failed")
            self.wake.wait(CHECK_SECONDS)

    def folders(self) -> dict[str, Any]:
        """What Settings shows of each folder: what came in, what didn't and why."""

        with self.lock:
            under_way = self.result.get("folder") if self.running else None
        listed = []
        for kept in self.service.config.recording_folders:
            path = _path(kept)
            look = self.looked.get(path, {})
            items = look.get("result", {}).get("items", [])
            states = [row["state"] for row in items]
            came = sorted({row["transcript_id"] for row in items if row.get("transcript_id")})
            rows = [self.service.store.get(number) for number in came[-LISTED:][::-1]]
            listed.append(
                {
                    "folder": kept,
                    "rule": self.rule(path),
                    "checked": look.get("checked"),
                    "running": under_way == str(path),
                    "waits": look.get("waits", ""),
                    "problem": look.get("problem", ""),
                    "holds_more": holds_more(path),
                    "here": states.count("done") + states.count("already imported"),
                    "arriving": states.count("waiting"),
                    "came": [{"id": row["id"], "title": meeting_title(row)} for row in rows if row],
                    "failed": [
                        {"name": row["name"], "error": row.get("error") or row.get("reason", "")}
                        for row in items
                        if row["state"] in ("failed", "skipped")
                    ],
                }
            )
        return {"ok": True, "folders": listed}


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("inbox", help="bring recordings from a chosen phone-sync folder")
    actions = parser.add_subparsers(dest="inbox_action")
    scan = actions.add_parser("scan", help="look for recordings to bring in")
    scan.add_argument("folder", type=Path, help="where your recordings arrive")
    scan.add_argument("--apply", action="store_true", help="import completed recordings (private)")
    scan.add_argument("--watch", action="store_true", help="keep checking until Ctrl-C")
    scan.add_argument(
        "--phone-only", action="store_true", help="only recordings Talkies on a phone exported"
    )
    scan.add_argument("--settle", type=int, default=30, help="seconds without changes (at least 5)")
    actions.add_parser("status", help="what came of the latest scan")


def run(args: argparse.Namespace, ask: Any, ask_again: Any = None) -> int:
    """``ask`` may start Talkies. ``ask_again``, for everything after the first request, doesn't:
    a watch never brings back a Talkies that was quit, or one being updated."""

    ask_again = ask_again or ask
    status = {"command": "recording_inbox", "action": "status"}
    if args.inbox_action != "scan":
        return published.said(_told(ask(status)))
    if args.watch and not args.apply:
        print("Choose --apply with --watch after previewing the folder", file=sys.stderr)
        return 2
    folder = str(args.folder.expanduser().absolute())
    request = {**status, "action": "scan", "folder": folder}
    request.update(apply=args.apply, settle=args.settle, phone_only=args.phone_only)
    told: dict[str, dict[str, Any]] = {}  # each file, as it was last printed
    first = True
    done = told_busy = False
    try:
        while True:
            done = False
            result = ask(request)
            while result.get("busy"):
                if not told_busy:
                    told_busy = True
                    other = for_terminal(result["folder"])
                    print(f"Talkies is still checking {other}. Waiting for that", file=sys.stderr)
                time.sleep(1 if args.watch else 0.2)
                result = ask_again(request)
            mine = {**status, "scan": result.get("scan")}
            while True:
                if not result.get("ok"):
                    return published.said(result)
                news = [row for row in result["items"] if told.get(row.get("name", "")) != row]
                done = not result.get("running")
                # A watch prints each file as it is done, and nothing when nothing has changed.
                if (news and args.watch) or (done and first):
                    told.update((row.get("name", ""), row) for row in news)
                    published.said({**_told(result), "items": news})
                    sys.stdout.flush()
                    first = False
                if done:
                    if all(row["state"] != "limit" for row in result["items"]):
                        told.pop("", None)  # a watch has come to the rest
                    break
                time.sleep(1 if args.watch else 0.2)
                result = ask_again(mine)
            if not args.watch:
                return _outcome(told, args)
            ask, request = ask_again, {**request, "again": False}
            time.sleep(max(args.settle, 5))
    except KeyboardInterrupt:
        print(
            "Stopped checking the inbox. An import already started can finish in Talkies.",
            file=sys.stderr,
        )
        return _outcome(told, args) or (0 if done else 1)  # cut short: not all was looked at


def _told(result: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in result.items() if name != "scan"}


def _outcome(told: dict[str, dict[str, Any]], args: argparse.Namespace) -> int:
    """Say what wasn't brought in, and why. 1 when the folder must not be cleared."""

    def named(*states: str) -> str:
        return ", ".join(name for name, row in told.items() if row["state"] in states)

    said = []
    if names := named("failed"):
        said.append(f"Couldn’t be imported: {names}")
    if args.apply and (names := named("waiting")):
        again = "" if args.watch else f" Run this again in {args.settle} seconds, or add --watch."
        new = f"changed less than {args.settle} seconds ago"
        said.append(f"Not imported yet, {new}: {names}.{again}")
    if args.apply and (names := named("skipped")):
        said.append(f"Not imported, empty or too large: {names}")
    if args.apply and (names := named("cancelled")):
        said.append(f"Not imported, cancelled: {names}")
    said += [row["message"] for row in told.values() if row["state"] == "limit"]
    for line in said:
        print(f"talkies: {line}", file=sys.stderr)
    return 1 if said else 0
