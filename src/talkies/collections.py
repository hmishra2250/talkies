"""Explicitly approved local reading pages, with fixed membership and checked refreshes."""

from __future__ import annotations

import argparse
import contextlib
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

from . import ledger, meeting_time, notefile, outbound, published, share
from .config import state_dir
from .platform import tilde
from .store import is_private

_LOCK = threading.Lock()

MAX_ITEMS = 50
MAX_PAGE_BYTES = 2_000_000
LOOK_SECONDS = 1.0  # for the pages' own folders, which may be on a drive that doesn't answer
STYLE = """body{max-width:820px;margin:40px auto;padding:0 24px;color:#193731;
background:#faf9f5;font:17px/1.6 system-ui,sans-serif}h1{line-height:1.15}
article{border-top:1px solid #b3c5bc;margin-top:32px;padding-top:24px}
pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}footer{font-size:13px;
color:#4b645b;border-top:1px solid #b3c5bc;margin-top:32px;padding-top:16px}"""


def _receipt(path: Path) -> Path:
    return state_dir() / "collections" / (hashlib.sha256(str(path).encode()).hexdigest() + ".json")


class _LeftOut(ValueError):
    """An item that may not be on a page, and why."""

    def __init__(self, item: int, why: str) -> None:
        super().__init__(f"Item {item} {why}, so it can’t be shared")
        self.item, self.why = item, why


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


def _known(receipt: Path) -> dict[str, Any]:
    """What a receipt says of its page: "ids", "title" and the "revision" written; the "path"
    (not in one from before it was kept); and while the page is written again, or cut off in
    that, the revision being "writing" and the ids it goes "to"."""

    kept = json.loads(_read(receipt))
    needed = {"ids", "title", "revision"}
    if not isinstance(kept, dict) or not needed <= set(kept) <= needed | {"writing", "to", "path"}:
        raise ValueError("Collection receipt cannot be read")
    return kept


def _settled(kept: dict[str, Any], page: bytes) -> dict[str, Any] | None:
    """The receipt as the page is now, None for one that was changed elsewhere."""

    digest = hashlib.sha256(page).hexdigest()
    if digest == kept.get("writing"):
        kept = {**kept, "ids": kept.get("to", kept["ids"]), "revision": digest}
    if digest != kept["revision"]:
        return None
    return {key: value for key, value in kept.items() if key not in {"writing", "to"}}


def showing(transcript_id: int) -> dict[str, str]:
    """Which published pages show this item: "said" in words, and what to "do" about them. Empty
    if none does. Nothing is written: a page is its owner's to withdraw."""

    on: list[dict[str, Any]] = []
    for receipt in sorted((state_dir() / "collections").glob("*.json")):
        with contextlib.suppress(OSError, ValueError):
            kept = _known(receipt)
            if transcript_id in {*kept["ids"], *kept.get("to", [])}:
                on.append(kept)
    if not on:
        return {}
    # As each page is: True or False for whether it is on it, else what became of the file.
    found: dict[int, bool | str] = {}

    def look() -> None:
        for at, kept in enumerate(on):
            if "path" not in kept:
                continue
            try:
                now = _settled(kept, _read(Path(kept["path"])))
                found[at] = "changed" if now is None else transcript_id in now["ids"]
            except FileNotFoundError:
                found[at] = "gone"
            except (OSError, ValueError):
                found[at] = "changed"

    looking = threading.Thread(target=look, name="talkies-pages", daemon=True)
    looking.start()
    looking.join(LOOK_SECONDS)
    said, there = [], False
    for at, kept in enumerate(on):
        state = found.get(at, "")
        if state is False:
            continue
        name = tilde(kept["path"]) if "path" in kept else f"The page called “{kept['title']}”"
        there = there or state != "gone"
        said.append(
            {
                True: f"{name} still shows it.",
                "gone": f"{name} isn’t there any more, but a copy may still show it.",
                "changed": f"{name} was changed since, and may still show it.",
            }.get(state, f"{name} may still show it.")
        )
    if not said:
        return {}
    take_off = "Talkies can’t take it back: write the page again without it, or delete the file."
    return {"said": " ".join(said), "do": take_off if there else ""}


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
        if row is None:
            raise _LeftOut(item, "isn’t in History")
        if row["mode"] not in {"meeting", "note"}:
            raise _LeftOut(item, "is a dictation")
        if row["status"] not in {"saved", "pasted"}:
            why = "was discarded" if row["status"] == "cancelled" else "wasn’t transcribed"
            raise _LeftOut(item, why)
        try:
            metadata = json.loads(row["metadata_json"])
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Item {item} cannot be read") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Item {item} cannot be read")
        if is_private(row):
            raise _LeftOut(item, "is private")
        if not isinstance(metadata.get("summary"), str) or not metadata["summary"].strip():
            raise ValueError(f"Item {item} needs a write-up before sharing")
        if notefile.summary_is_stale(row):
            raise ValueError(
                f"Item {item}: {notefile.STALE_SUMMARY.lower()}. Write it up again first"
            )
        made = share.paper(row, parts=("notes",), me=me, zone=meeting_time.chosen_zone())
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
            receipt = _known(_receipt(path))
    there = path is not None and os.path.lexists(path)
    if action == "refresh":
        if receipt is None:
            raise ValueError("This file was not published as a Talkies collection")
        if not there:
            raise ValueError("This page was removed. Make it again with talkies collection create")
        # Cut off between the page and its receipt, the page is the one that was being written.
        receipt = _settled(receipt, _read(path))
        if receipt is None:
            raise ValueError("The published file changed elsewhere; it was left untouched")
    elif action == "preview" and receipt and there and "writing" in receipt:
        receipt = _settled(receipt, _read(path)) or receipt
    if action == "create":
        if path is None:
            raise ValueError("Choose a new collection file")
        if there and receipt:
            raise ValueError(
                "This file is a collection already. Refresh it, with --ids for other meetings, or "
                "choose a new file"
            )
        if there:
            raise FileExistsError(errno.EEXIST, "", str(path))
        receipt = None  # of a page that was removed: this one says what is on it
    # The same meetings again, unless others are named: how one is added or left out.
    again = receipt is not None and request.get("ids") is None
    ids = receipt["ids"] if again else request.get("ids")
    title = receipt["title"] if receipt else request.get("title", "Meeting updates")
    # Snapshot immediately before publication. DELETE journaling means a reader can block
    # History writers, so never keep the connection's transaction across shared-folder I/O.
    with service.store._connect() as connection:
        connection.execute("BEGIN")
        try:
            page, preview, meetings = _page(
                connection, ids, title, service.config.behavior.your_name
            )
        except _LeftOut as exc:
            raise (ValueError(_without(exc, ids)) if again else exc) from None
        revision = hashlib.sha256(page).hexdigest()
        if action == "preview":
            return {"ok": True, "revision": revision, "items": preview}
        if request.get("revision") != revision:
            raise ValueError("Review the current preview and approve its exact revision")
        assert path is not None
    manifest = {"ids": ids, "title": title, "revision": revision, "path": str(path)}
    destination = _receipt(path)
    count = outbound.words(*(item["text"] for item in preview))
    trip = outbound.Trip(outbound.SENT, path.name, "collection", "write-ups", count, items=meetings)
    with outbound.leave(trip, left=False) as going:
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        before = {**manifest, **(receipt or {"revision": ""}), "path": str(path)}
        _keep(destination, {**before, "writing": revision, "to": ids})
        try:
            (published.create if action == "create" else published.replace)(path, page)
        except OSError:
            if action == "create":
                destination.unlink(missing_ok=True)
            raise
        going.left = True
        _keep(destination, manifest)
    return {"ok": True, "path": str(path), "revision": revision, "items": len(ids)}


def _without(problem: _LeftOut, ids: list[int]) -> str:
    """Why a page can't be written again as it was, and how it can be."""

    others = " ".join(str(one) for one in ids if one != problem.item)
    why = problem.why if problem.why != "isn’t in History" else "was deleted"  # it was there
    return f"Item {problem.item} {why}, so the page can’t be written again with it. " + (
        f"To leave it out, preview and refresh the page with --ids {others}"
        if others
        else "Nothing else is on the page: delete the file"
    )


def _keep(destination: Path, manifest: dict[str, Any]) -> None:
    published.replace(destination, json.dumps(manifest).encode())


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "collection", help="publish selected write-ups to a local reading page"
    )
    actions = parser.add_subparsers(dest="collection_action", required=True)
    preview = actions.add_parser("preview", help="read what would be on the page")
    preview.add_argument("--path", type=Path, help="preview a previously published collection")
    preview.add_argument(
        "--ids",
        nargs="+",
        type=int,
        help="meeting IDs from talkies history (with --path: what is to be on it now)",
    )
    preview.add_argument("--title", default="Meeting updates")
    create = actions.add_parser("create", help="write a new page")
    create.add_argument("path", type=Path, help="a new .html file")
    create.add_argument("--ids", nargs="+", type=int, required=True)
    create.add_argument("--title", default="Meeting updates")
    create.add_argument("--revision", required=True, help="the revision preview gave you")
    refresh = actions.add_parser(
        "refresh", help="write a page again, with the same meetings or others"
    )
    refresh.add_argument("path", type=Path)
    refresh.add_argument(
        "--ids", nargs="+", type=int, help="what is to be on it now, instead of the same meetings"
    )
    refresh.add_argument("--revision", required=True, help="the revision preview gave you")


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "collection", "action": args.collection_action}
    for key in ("path", "ids", "title", "revision"):
        value = getattr(args, key, None)
        if value is not None:
            request[key] = str(value.expanduser().absolute()) if isinstance(value, Path) else value
    return published.said(ask(request))
