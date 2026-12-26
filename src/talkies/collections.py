"""Explicitly approved local reading pages, with fixed membership and checked refreshes."""

from __future__ import annotations

import argparse
import errno
import hashlib
import html
import json
import os
import sqlite3
import stat
import threading
from pathlib import Path
from typing import Any

from . import ledger, notefile, outbound, published, share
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
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError("Choose a regular collection file")
    with os.fdopen(descriptor, "rb") as handle:
        value = handle.read(MAX_PAGE_BYTES + 1)
    if len(value) > MAX_PAGE_BYTES:
        raise ValueError("Collection file is too large")
    return value


def _page(
    connection: Any, ids: Any, title: Any, me: str
) -> tuple[bytes, list[dict[str, Any]], tuple[ledger.Item, ...]]:
    if not isinstance(ids, list) or not ids or len(ids) > MAX_ITEMS:
        raise ValueError("Choose between 1 and 50 meeting IDs")
    if any(not isinstance(i, int) or isinstance(i, bool) or i < 1 for i in ids) or len(
        set(ids)
    ) != len(ids):
        raise ValueError("Choose unique positive meeting IDs")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError("Choose a title of 1–200 characters")
    pages, preview, meetings = [], [], []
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
        meetings.append(outbound.item(row))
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
    return page, preview, tuple(meetings)


def command(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    # Serialize only collection publishers, without taking the recording operation lock.
    with _LOCK:
        try:
            return _command(service, request)
        except OSError as exc:
            raise ValueError(published.problem(exc)) from exc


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
            if not isinstance(receipt, dict) or set(receipt) - {"writing"} != {
                "ids",
                "title",
                "revision",
            }:
                raise ValueError("Collection receipt cannot be read")
    there = path is not None and os.path.lexists(path)
    if action == "refresh":
        if receipt is None:
            raise ValueError("This file was not published as a Talkies collection")
        if not there:
            raise ValueError("This page was removed. Make it again with talkies collection create")
        # Cut off between the page and its receipt, the page is the one that was being written.
        if hashlib.sha256(_read(path)).hexdigest() not in {
            receipt["revision"],
            receipt.get("writing"),
        }:
            raise ValueError("The published file changed elsewhere; it was left untouched")
    if action == "create":
        if path is None:
            raise ValueError("Choose a new collection file")
        if there and receipt:
            raise ValueError("This file is a collection already. Refresh it, or choose a new file")
        if there:
            raise FileExistsError(errno.EEXIST, "", str(path))
        receipt = None  # of a page that was removed: this one says what is on it
    ids = receipt["ids"] if receipt else request.get("ids")
    title = receipt["title"] if receipt else request.get("title", "Meeting updates")
    # Snapshot immediately before publication. DELETE journaling means a reader can block
    # History writers, so never keep the connection's transaction across shared-folder I/O.
    with service.store._connect() as connection:
        connection.execute("BEGIN")
        page, preview, meetings = _page(connection, ids, title, service.config.behavior.your_name)
        revision = hashlib.sha256(page).hexdigest()
        if action == "preview":
            return {"ok": True, "revision": revision, "items": preview}
        if request.get("revision") != revision:
            raise ValueError("Review the current preview and approve its exact revision")
        assert path is not None
    manifest = {"ids": ids, "title": title, "revision": revision}
    destination = _receipt(path)
    count = outbound.words(*(item["text"] for item in preview))
    trip = outbound.Trip(outbound.SENT, path.name, "collection", "write-ups", count, items=meetings)
    with outbound.leave(trip, left=False) as going:
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        before = receipt["revision"] if receipt else ""
        _keep(destination, {**manifest, "revision": before, "writing": revision})
        try:
            (published.create if action == "create" else published.replace)(path, page)
        except OSError:
            if action == "create":
                destination.unlink(missing_ok=True)
            raise
        going.left = True
        _keep(destination, manifest)
    return {"ok": True, "path": str(path), "revision": revision, "items": len(ids)}


def _keep(destination: Path, manifest: dict[str, Any]) -> None:
    published.replace(destination, json.dumps(manifest).encode())


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "collection", help="publish selected write-ups to a local reading page"
    )
    actions = parser.add_subparsers(dest="collection_action", required=True)
    preview = actions.add_parser("preview", help="read what would be on the page")
    preview.add_argument("--path", type=Path, help="preview a previously published collection")
    preview.add_argument("--ids", nargs="+", type=int, help="meeting IDs from talkies history")
    preview.add_argument("--title", default="Meeting updates")
    create = actions.add_parser("create", help="write a new page")
    create.add_argument("path", type=Path, help="a new .html file")
    create.add_argument("--ids", nargs="+", type=int, required=True)
    create.add_argument("--title", default="Meeting updates")
    create.add_argument("--revision", required=True, help="the revision preview gave you")
    refresh = actions.add_parser("refresh", help="write a page again, with the same meetings")
    refresh.add_argument("path", type=Path)
    refresh.add_argument("--revision", required=True, help="the revision preview gave you")


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "collection", "action": args.collection_action}
    for key in ("path", "ids", "title", "revision"):
        value = getattr(args, key, None)
        if value is not None:
            request[key] = str(value.expanduser().absolute()) if isinstance(value, Path) else value
    return published.said(ask(request))
