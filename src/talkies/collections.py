"""Explicitly approved local reading pages, with fixed membership and checked refreshes."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import sqlite3
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import notefile, share
from .config import state_dir
from .store import is_private

_LOCK = threading.Lock()

MAX_ITEMS = 50
MAX_PAGE_BYTES = 2_000_000
STYLE = """body{max-width:820px;margin:40px auto;padding:0 24px;color:#193731;
background:#faf9f5;font:17px/1.6 system-ui,sans-serif}h1{line-height:1.15}
article{border-top:1px solid #b3c5bc;margin-top:32px;padding-top:24px}
pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}footer{font-size:13px;
color:#4b645b;border-top:1px solid #b3c5bc;margin-top:32px;padding-top:16px}"""


def _receipt(path: Path) -> Path:
    return state_dir() / "collections" / (hashlib.sha256(str(path).encode()).hexdigest() + ".json")


def _read(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("Choose a regular collection file")
        value = handle.read(MAX_PAGE_BYTES + 1)
    if len(value) > MAX_PAGE_BYTES:
        raise ValueError("Collection file is too large")
    return value


def _write(path: Path, data: bytes, *, new: bool = False) -> None:
    if new:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)


def _page(connection: Any, ids: Any, title: Any, me: str) -> tuple[bytes, list[dict[str, Any]]]:
    if not isinstance(ids, list) or not ids or len(ids) > MAX_ITEMS:
        raise ValueError("Choose between 1 and 50 meeting IDs")
    if any(not isinstance(i, int) or isinstance(i, bool) or i < 1 for i in ids) or len(
        set(ids)
    ) != len(ids):
        raise ValueError("Choose unique positive meeting IDs")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError("Choose a title of 1–200 characters")
    pages, preview = [], []
    connection.row_factory = sqlite3.Row
    for item in ids:
        found = connection.execute("SELECT * FROM transcripts WHERE id = ?", (item,)).fetchone()
        row = dict(found) if found else None
        if (
            not row
            or row["mode"] not in {"meeting", "note"}
            or row["status"] not in {"saved", "pasted"}
        ):
            raise ValueError(f"Item {item} is unavailable for sharing")
        try:
            metadata = json.loads(row["metadata_json"])
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Item {item} cannot be read") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Item {item} cannot be read")
        if is_private(row):
            raise ValueError(f"Item {item} is unavailable for sharing")
        if not isinstance(metadata.get("summary"), str) or not metadata["summary"].strip():
            raise ValueError(f"Item {item} needs a write-up before sharing")
        if notefile.summary_is_stale(row):
            raise ValueError(f"Item {item} needs an updated write-up")
        made = share.paper(row, parts=("notes",), me=me)
        text = share.as_text(made)
        marks = sorted(
            {mark for block in made.blocks for part in block.parts for mark in part.marks}
        )
        preview.append({"id": item, "text": text, "review": marks})
        pages.append("<article><pre>" + html.escape(text) + "</pre></article>")
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        "<title>" + html.escape(title) + "</title><style>" + STYLE + "</style></head>"
        "<body><h1>"
        + html.escape(title)
        + "</h1>"
        + "".join(pages)
        + "<footer>A collection of selected write-ups. Published with Talkies.</footer>"
        + "</body></html>"
    ).encode()
    if len(page) > MAX_PAGE_BYTES:
        raise ValueError("Collection is too large; choose fewer meetings")
    return page, preview


def command(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    # Serialize only collection publishers, without taking the recording operation lock.
    with _LOCK:
        return _command(service, request)


def _command(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    action = request.get("action", "preview")
    if action not in {"preview", "create", "refresh"}:
        raise ValueError("Choose preview, create or refresh")
    path = (
        Path(str(request.get("path", ""))).expanduser().absolute() if request.get("path") else None
    )
    receipt = None
    if path:
        if path.suffix.lower() != ".html" or not path.parent.is_dir():
            raise ValueError("Choose an HTML file in an existing folder")
        if _receipt(path).exists():
            receipt = json.loads(_read(_receipt(path)))
            if not isinstance(receipt, dict) or set(receipt) != {"ids", "title", "revision"}:
                raise ValueError("Collection receipt cannot be read")
    if action == "refresh" and receipt is None:
        raise ValueError("This file was not published as a Talkies collection")
    if action == "create" and (path is None or receipt is not None):
        raise ValueError("Choose a new collection file")
    ids = receipt["ids"] if receipt else request.get("ids")
    title = receipt["title"] if receipt else request.get("title", "Meeting updates")
    if action == "refresh" and hashlib.sha256(_read(path)).hexdigest() != receipt["revision"]:
        raise ValueError("The published file changed elsewhere; it was left untouched")
    # Snapshot immediately before publication. DELETE journaling means a reader can block
    # History writers, so never keep the connection's transaction across shared-folder I/O.
    with service.store._connect() as connection:
        connection.execute("BEGIN")
        page, preview = _page(connection, ids, title, service.config.behavior.your_name)
        revision = hashlib.sha256(page).hexdigest()
        if action == "preview":
            return {"ok": True, "revision": revision, "items": preview}
        if request.get("revision") != revision:
            raise ValueError("Review the current preview and approve its exact revision")
        assert path is not None
    _write(path, page, new=action == "create")
    manifest = {"ids": ids, "title": title, "revision": revision}
    destination = _receipt(path)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write(destination, json.dumps(manifest).encode())
    return {"ok": True, "path": str(path), "revision": revision, "items": len(ids)}


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "collection", help="publish selected write-ups to a local reading page"
    )
    actions = parser.add_subparsers(dest="collection_action", required=True)
    preview = actions.add_parser("preview")
    preview.add_argument("--path", type=Path, help="preview a previously published collection")
    preview.add_argument("--ids", nargs="+", type=int)
    preview.add_argument("--title", default="Meeting updates")
    create = actions.add_parser("create")
    create.add_argument("path", type=Path)
    create.add_argument("--ids", nargs="+", type=int, required=True)
    create.add_argument("--title", default="Meeting updates")
    create.add_argument("--revision", required=True)
    refresh = actions.add_parser("refresh")
    refresh.add_argument("path", type=Path)
    refresh.add_argument("--revision", required=True)


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "collection", "action": args.collection_action}
    for key in ("path", "ids", "title", "revision"):
        value = getattr(args, key, None)
        if value is not None:
            request[key] = str(value.expanduser().absolute()) if isinstance(value, Path) else value
    result = ask(request)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1
