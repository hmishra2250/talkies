"""Import completed recordings from an explicitly chosen folder through FileJobs."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import files
from .config import config_dir, data_dir, state_dir

EXTENSIONS = {".m4a", ".mp3", ".wav", ".mp4", ".mov", ".aac", ".flac", ".ogg", ".webm", ".caf"}
MAX_FILES = 500


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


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


class RecordingInbox:
    def __init__(self, service: Any) -> None:
        self.service = service
        self.lock = threading.Lock()
        self.running = False
        self.result: dict[str, Any] = {"ok": True, "running": False, "items": []}

    def command(self, request: dict[str, Any]) -> dict[str, Any]:
        if request.get("action", "status") == "status":
            with self.lock:
                return {**self.result, "running": self.running}
        if request.get("action") != "scan":
            raise ValueError("Choose scan or status")
        path = Path(str(request.get("folder", ""))).expanduser().absolute()
        settle = request.get("settle", 30)
        if not isinstance(settle, int | float) or not math.isfinite(settle) or settle < 5:
            raise ValueError("Wait at least 5 seconds for recordings to settle")
        if path.is_symlink() or not path.is_dir():
            raise ValueError("Choose a recording folder, without a symlink")
        if any(
            path.resolve().is_relative_to(root.resolve())
            for root in (data_dir(), state_dir(), config_dir())
        ):
            raise ValueError("Choose a folder outside Talkies own storage")
        with self.lock:
            if self.running:
                return {**self.result, "running": True}
            self.running = True
            self.result = {"ok": True, "folder": str(path), "items": []}
            threading.Thread(
                target=self._work,
                args=(path, settle, request.get("apply") is True),
                name="talkies-recording-inbox",
                daemon=True,
            ).start()
            return {**self.result, "running": True}

    def _report(self, row: dict[str, Any]) -> None:
        with self.lock:
            self.result["items"].append(row)

    def _work(self, folder: Path, settle: float, apply: bool) -> None:
        try:
            count = 0
            with os.scandir(folder) as entries:
                for item in entries:
                    if (
                        item.name.startswith(".")
                        or not item.is_file(follow_symlinks=False)
                        or Path(item.name).suffix.lower() not in EXTENSIONS
                    ):
                        continue
                    count += 1
                    if count > MAX_FILES:
                        self._report(
                            {
                                "state": "limit",
                                "message": "Only the first 500 recordings were checked",
                            }
                        )
                        break
                    path = Path(item.path)
                    try:
                        self._one(path, settle, apply)
                    except (OSError, ValueError, sqlite3.Error) as exc:
                        self._report({"name": path.name, "state": "failed", "error": str(exc)})
        except OSError as exc:
            with self.lock:
                self.result.update(ok=False, error=str(exc))
        finally:
            with self.lock:
                self.running = False

    def _one(self, path: Path, settle: float, apply: bool) -> None:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                return
            if not 0 < info.st_size <= files.MAX_BYTES:
                self._report(
                    {"name": path.name, "state": "skipped", "reason": "empty or too large"}
                )
                return
            if time.time() - max(info.st_mtime, info.st_ctime) < settle:
                self._report({"name": path.name, "state": "waiting"})
                return
            before = _identity(info)
            digest = hashlib.file_digest(source, "sha256").hexdigest()
            if _identity(os.fstat(source.fileno())) != before or _identity(path.lstat()) != before:
                raise ValueError("Recording changed while checking; it will be tried next time")
            if known(self.service.store, digest):
                self._report({"name": path.name, "state": "already imported"})
                return
            if not apply:
                self._report({"name": path.name, "state": "ready", "bytes": info.st_size})
                return
            source.seek(0)
            added = self.service.files.add(path.name, info.st_size, inbox_sha256=digest)
            key = added["file"]["id"]
            self.service.files.receive(
                key, _CheckedSource(source, path, before, digest), info.st_size
            )
        # Import one at a time. Existing FileJobs gives dictation priority and never sends notes.
        while True:
            job = next((j for j in self.service.files.listing()["files"] if j["id"] == key), None)
            if job is None:
                self._report({"name": path.name, "state": "cancelled"})
                return
            if job["state"] not in files.WORKING:
                self._report(
                    {
                        "name": path.name,
                        "state": job["state"],
                        "transcript_id": job["transcript_id"],
                        "error": job["error"],
                    }
                )
                return
            time.sleep(0.2)


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("inbox", help="bring recordings from a chosen phone-sync folder")
    actions = parser.add_subparsers(dest="inbox_action")
    scan = actions.add_parser("scan")
    scan.add_argument("folder", type=Path)
    scan.add_argument("--apply", action="store_true", help="import completed recordings privately")
    scan.add_argument("--watch", action="store_true", help="keep checking until Ctrl-C")
    scan.add_argument("--settle", type=int, default=30, help="seconds without changes (at least 5)")
    actions.add_parser("status")


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "recording_inbox", "action": args.inbox_action or "status"}
    watching = getattr(args, "watch", False)
    if watching and not args.apply:
        print("Choose --apply with --watch after previewing the folder")
        return 2
    if args.inbox_action == "scan":
        request.update(
            folder=str(args.folder.expanduser().absolute()), apply=args.apply, settle=args.settle
        )
    try:
        while True:
            result = ask(request)
            if result.get("not_running"):
                print(result["error"], file=sys.stderr)
                return 1
            if not watching:
                while result.get("ok") and result.get("running"):
                    time.sleep(0.2)
                    result = ask({"command": "recording_inbox", "action": "status"})
            if watching and not result.get("running") and request["action"] == "status":
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                request["action"] = "scan"
                continue
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            if not result.get("ok") or not watching:
                return 0 if result.get("ok") else 1
            request["action"] = "status"
            time.sleep(max(args.settle, 5))
    except KeyboardInterrupt:
        print("Stopped checking the inbox. An import already started can finish in Talkies.")
        return 0
