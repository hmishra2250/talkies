"""Send to other tools: a meeting's or voice note's notes and transcript, to a webhook, Slack or
Notion, when the user asks (a "Send to" button), or after a write-up if they turned that on for
the destination. Nothing is sent otherwise, and private meetings never are.

Destinations live in ``destinations.json`` in Talkies' config folder, written 0600: a Slack
webhook address and a Notion key are secrets (anyone holding them can post), and so may be a
webhook's address. They are never logged, never handed back to the window (it is told only
where they point), and are taken out of any error message before it is shown or logged.

Each send is built first as an ``Outgoing``: the exact requests, which the window shows before
the user sends (the secret parts masked). The requests go straight to the address: no redirect
is followed (the body would go somewhere the user didn't choose), answers are read only so far,
and a failure is said plainly ("Slack answered 404: no_service"), for the window to offer
Retry.

Formats:
- Webhook: one JSON POST (Zapier, Make and n8n catch hooks take any JSON).
- Slack incoming webhook: a JSON POST of ``{"text": ...}`` in Slack's mrkdwn, as in Slack's
  "Sending messages using incoming webhooks".
- Notion: ``POST /v1/pages`` with a page or database parent and the notes as blocks, then
  ``PATCH /v1/blocks/{id}/children`` for blocks past the first 100, as in Notion's API
  reference (``Notion-Version`` below). Built from those docs and unit-tested against a local
  server only: never tried against Notion itself.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import ipaddress
import json
import logging
import re
import secrets
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager as ContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import meeting_time, outbound
from .config import config_dir, locked_file, write_private_file
from .platform import settings_page

LOG = logging.getLogger(__name__)

KINDS = {"webhook": "Webhook", "slack": "Slack", "notion": "Notion"}
# Where a Notion destination adds pages: a page, a database (with one data source), or one
# data source of a database that has several (Notion-Version 2025-09-03 and later).
NOTION_PARENTS = {"page": "page", "database": "database", "data_source": "data source"}
PARTS = ("notes", "transcript")
MAX_NAME = 40
MAX_DESTINATIONS = 20
TIMEOUT_SECONDS = 20
MAX_ANSWER_BYTES = 256 * 1024
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2026-03-11"
NOTION_BLOCKS_PER_REQUEST = 100
NOTION_TEXT_CHARS = 2000
NOTION_RICH_TEXT_ITEMS = 100
# Notion takes at most 500 KB a request; batches are kept well under it.
NOTION_REQUEST_BYTES = 400_000
# Slack cuts a message's text at 40,000 characters; past this, it is cut here and says so.
SLACK_TEXT_CHARS = 39_000
SLACK_HOSTS = {"hooks.slack.com"}
SLACK_PATHS = ("/services/", "/workflows/", "/triggers/")
USER_AGENT = "Talkies"

_lock = threading.Lock()


class DestinationError(ValueError):
    """A destination that can't be saved as given; ``field`` names the input to fix."""

    def __init__(self, message: str, field: str = "") -> None:
        super().__init__(message)
        self.field = field


class SendError(RuntimeError):
    """A send that failed, said plainly and without the destination's secrets."""


@dataclass(frozen=True, slots=True)
class Destination:
    id: str
    kind: str
    name: str
    url: str = ""  # webhook, Slack
    token: str = ""  # Notion
    parent_kind: str = "page"  # Notion: "page" or "database"
    parent_id: str = ""  # Notion: the page's or database's id
    title_property: str = "Name"  # Notion, a database's title column
    auto_send: bool = False
    auto_parts: tuple[str, ...] = ("notes",)

    def secret_values(self) -> list[str]:
        """Everything that must never be logged or shown: the key, the address's path and
        query (a webhook's or Slack's secret is in them), and the address as a whole."""

        values = [self.token] if self.token else []
        if self.url:
            parts = urlsplit(self.url)
            values.append(self.url)
            if parts.path.strip("/"):
                values.append(parts.path)
                values.extend(piece for piece in parts.path.split("/") if len(piece) >= 6)
            if parts.query:
                values.append(parts.query)
                for pair in parts.query.split("&"):
                    values.extend(piece for piece in pair.split("=", 1) if len(piece) >= 4)
        return [value for value in values if value]

    def where(self) -> str:
        """Where it sends, without its secrets: for the window and the log."""

        if self.kind == "notion":
            kind = NOTION_PARENTS.get(self.parent_kind, "page")
            return f"Notion {kind} …{self.parent_id.replace('-', '')[-6:]}"
        host = urlsplit(self.url).hostname or "?"
        return host

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "kind_label": KINDS[self.kind],
            "name": self.name,
            "where": self.where(),
            "parent_kind": self.parent_kind if self.kind == "notion" else None,
            "title_property": self.title_property if self.kind == "notion" else None,
            "has_secret": bool(self.url or self.token),
            "auto_send": self.auto_send,
            "auto_parts": list(self.auto_parts),
        }

    def stored(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "auto_send": self.auto_send,
            "auto_parts": list(self.auto_parts),
        }
        if self.kind == "notion":
            body.update(
                token=self.token,
                parent_kind=self.parent_kind,
                parent_id=self.parent_id,
                title_property=self.title_property,
            )
        else:
            body["url"] = self.url
        return body


def destinations_path() -> Path:
    return config_dir() / "destinations.json"


def load(path: Path | None = None, *, strict: bool = False) -> list[Destination]:
    """The destinations. One that can't be read is left out (and an unreadable file gives
    none), but before a change (``strict``) that is refused instead: saving would otherwise
    write over the addresses and keys that couldn't be read."""

    path = path or destinations_path()
    unreadable = DestinationError(
        f"Talkies can't read {path.name}: fix it or move it away, then try again"
    )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        if strict:
            raise unreadable from None
        LOG.warning("Couldn't read the send-to destinations file; none are used")
        return []
    entries = raw.get("destinations") if isinstance(raw, dict) else None
    if strict and not isinstance(entries, list):
        raise unreadable
    found: list[Destination] = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            if not isinstance(entry, dict):
                raise DestinationError("not a destination")
            found.append(_checked(entry, taken=found))
        except DestinationError:
            if strict:
                raise unreadable from None
            continue
    return found


def get(destination_id: str, path: Path | None = None) -> Destination:
    for destination in load(path):
        if destination.id == destination_id:
            return destination
    raise DestinationError("That destination no longer exists")


def named(name: str, path: Path | None = None) -> Destination:
    """The one the user calls ``name``, as Settings lists it, or that has it as its id."""

    here = load(path)
    for destination in here:
        if name == destination.id or name.strip().casefold() == destination.name.casefold():
            return destination
    if not here:
        raise DestinationError(f"Add a destination in {settings_page()}, Connections first")
    there = ", ".join(destination.name for destination in here)
    raise DestinationError(f"There is no destination called {name}. There are: {there}")


def _write(path: Path, destinations: list[Destination]) -> None:
    body = {"version": 1, "destinations": [d.stored() for d in destinations]}
    write_private_file(path, json.dumps(body, indent=2, ensure_ascii=True) + "\n")


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _clean_url(value: Any, *, slack: bool) -> str:
    url = str(value or "").strip()
    if not url:
        raise DestinationError("Paste the address to send to", "url")
    if len(url) > 2000 or any(ch.isspace() for ch in url):
        raise DestinationError("That address isn't a web address", "url")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or parts.scheme not in {"https", "http"}:
        raise DestinationError("The address starts with https://", "url")
    if parts.username or parts.password:
        raise DestinationError("Put no user name or password in the address", "url")
    if slack:
        if parts.scheme != "https" or host not in SLACK_HOSTS:
            raise DestinationError(
                "A Slack incoming webhook starts with https://hooks.slack.com/", "url"
            )
        if not parts.path.startswith(SLACK_PATHS):
            raise DestinationError("That isn't a Slack incoming webhook address", "url")
    elif parts.scheme == "http" and not _is_loopback(host):
        # Plain http only on this computer (n8n running locally, say): anywhere else, the notes
        # would cross the network readable by anyone on the way.
        raise DestinationError("Use an https:// address (http:// only on this computer)", "url")
    return url


_NOTION_ID = re.compile(r"([0-9a-f]{32})(?:[?#].*)?$")


def notion_id(value: Any) -> str:
    """A Notion page or database id from an id (with or without dashes) or a link to it."""

    text = str(value or "").strip().lower()
    compact = text.replace("-", "")
    match = _NOTION_ID.search(compact.split("?")[0].split("#")[0].rstrip("/"))
    if not match:
        raise DestinationError("Paste the Notion page's or database's link, or its id", "parent")
    raw = match.group(1)
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


def _clean_parts(value: Any) -> tuple[str, ...]:
    chosen = [part for part in PARTS if isinstance(value, list | tuple) and part in value]
    return tuple(chosen) or ("notes",)


def _checked(entry: dict[str, Any], *, taken: list[Destination]) -> Destination:
    kind = str(entry.get("kind") or "")
    if kind not in KINDS:
        raise DestinationError("Choose Webhook, Slack or Notion", "kind")
    name = " ".join(str(entry.get("name") or "").split())
    if not name:
        raise DestinationError("Give it a name", "name")
    if len(name) > MAX_NAME:
        raise DestinationError(f"A name is at most {MAX_NAME} characters", "name")
    destination_id = str(entry.get("id") or "")
    if not re.fullmatch(r"[a-z0-9]{8,32}", destination_id):
        raise DestinationError("Not a destination id")
    for other in taken:
        if other.id != destination_id and other.name.casefold() == name.casefold():
            raise DestinationError(f"There is already a destination called {other.name}", "name")
    common = {
        "id": destination_id,
        "kind": kind,
        "name": name,
        "auto_send": entry.get("auto_send") is True,
        "auto_parts": _clean_parts(entry.get("auto_parts")),
    }
    if kind != "notion":
        return Destination(url=_clean_url(entry.get("url"), slack=kind == "slack"), **common)
    token = str(entry.get("token") or "").strip()
    if not token:
        raise DestinationError("Paste the Notion integration's key", "token")
    if len(token) > 300 or any(ch.isspace() or not ch.isprintable() for ch in token):
        raise DestinationError("That isn't a Notion key", "token")
    parent_kind = str(entry.get("parent_kind") or "page")
    parent_kind = parent_kind if parent_kind in NOTION_PARENTS else "page"
    title_property = " ".join(str(entry.get("title_property") or "Name").split())[:100] or "Name"
    return Destination(
        token=token,
        parent_kind=parent_kind,
        parent_id=notion_id(entry.get("parent_id")),
        title_property=title_property,
        **common,
    )


def save(fields: dict[str, Any], path: Path | None = None) -> Destination:
    """Add a destination (no id) or change one. A secret left blank when changing one keeps
    the one saved: the window never has it to send back."""

    path = path or destinations_path()
    with _lock, locked_file(path):
        current = load(path, strict=True)
        destination_id = str(fields.get("id") or "")
        entry = {key: fields.get(key) for key in fields}
        if destination_id:
            index = next((i for i, d in enumerate(current) if d.id == destination_id), None)
            if index is None:
                raise DestinationError("That destination no longer exists")
            before = current[index]
            entry["kind"] = before.kind  # a destination keeps its kind
            for secret in ("url", "token"):
                if not str(entry.get(secret) or "").strip():
                    entry[secret] = getattr(before, secret)
            for kept in ("auto_send", "auto_parts", "parent_kind", "parent_id", "title_property"):
                if kept not in entry:
                    entry[kept] = getattr(before, kept)
            made = _checked(entry, taken=current)
            current[index] = made
        else:
            if len(current) >= MAX_DESTINATIONS:
                raise DestinationError(f"You can keep up to {MAX_DESTINATIONS} destinations")
            entry["id"] = secrets.token_hex(6)
            entry.setdefault("auto_send", False)
            made = _checked(entry, taken=current)
            current.append(made)
        _write(path, current)
    return made


def set_auto(
    destination_id: str, on: bool, parts: Any = None, path: Path | None = None
) -> Destination:
    path = path or destinations_path()
    with _lock, locked_file(path):
        current = load(path, strict=True)
        for index, destination in enumerate(current):
            if destination.id == destination_id:
                changed = replace(
                    destination,
                    auto_send=bool(on),
                    auto_parts=_clean_parts(parts) if parts is not None else destination.auto_parts,
                )
                current[index] = changed
                _write(path, current)
                return changed
    raise DestinationError("That destination no longer exists")


def delete(destination_id: str, path: Path | None = None) -> None:
    path = path or destinations_path()
    with _lock, locked_file(path):
        current = load(path, strict=True)
        kept = [d for d in current if d.id != destination_id]
        if len(kept) == len(current):
            raise DestinationError("That destination no longer exists")
        _write(path, kept)


# What is sent ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Item:
    """A meeting or voice note as it is sent."""

    id: int
    kind: str  # "meeting" or "note"
    title: str
    created_at: str
    duration_seconds: float | None
    folder: str | None
    notes: str  # the write-up, Markdown
    my_notes: str  # what the user typed during it
    transcript: str  # one line per turn, with who spoke and when, for a meeting
    crm: dict[str, str] = field(default_factory=dict)
    sync_key: str = ""
    # When a meeting began, in the chosen time zone; ``created_at`` is when it was saved.
    started_at: datetime | None = None

    def has(self, part: str) -> bool:
        if part == "notes":
            return bool(self.notes.strip() or self.my_notes.strip())
        return bool(self.transcript.strip())


@dataclass(slots=True)
class Request:
    method: str
    url: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass(slots=True)
class Outgoing:
    destination: Destination
    requests: list[Request] = field(default_factory=list)
    # Notion: the body of each request after the first goes to the page the first one made.
    follow_on: list[list[dict[str, Any]]] = field(default_factory=list)
    # What it is made from, for the record of what left this computer (outbound.py).
    item: Item | None = None
    parts: tuple[str, ...] = ()

    def trip(self) -> outbound.Trip:
        """What the record says of it: a reference to the item, and how many of its words."""

        item, count = self.item, 0
        if item is not None:
            count = outbound.words(
                item.title,
                *((item.notes, item.my_notes) if "notes" in self.parts else ()),
                *((item.transcript,) if "transcript" in self.parts else ()),
            )
        kind = KINDS[self.destination.kind]
        named = self.destination.name
        return outbound.Trip(
            outbound.SENT,
            kind if self.destination.kind != "webhook" else self.destination.where(),
            "send_to",
            " and ".join(self.parts),
            count,
            via=named if named != kind else "",
            items=((item.id, item.created_at),) if item is not None else (),
        )

    def preview(self) -> dict[str, Any]:
        """Exactly what will be sent, its secrets masked: for the window, before sending."""

        first = self.requests[0]
        shown_headers = {
            key: ("Bearer ••••••" if key == "Authorization" else value)
            for key, value in first.headers.items()
        }
        more = ""
        if self.follow_on:
            count = len(self.follow_on)
            blocks = sum(len(chunk) for chunk in self.follow_on)
            more = (
                f"Then {count} more request{'s' if count != 1 else ''}, shown below, add the "
                f"other {blocks} block{'s' if blocks != 1 else ''} to the new page: Notion takes "
                f"at most {NOTION_BLOCKS_PER_REQUEST} at a time."
            )
        return {
            "destination": self.destination.public(),
            "method": first.method,
            "address": masked_address(self.destination, first.url),
            "headers": shown_headers,
            "body": json.dumps(first.body, indent=2, ensure_ascii=False),
            "more": more,
            "follow_on": [
                {
                    "method": "PATCH",
                    "address": f"{NOTION_API}/blocks/<the new page>/children",
                    "body": json.dumps({"children": chunk}, indent=2, ensure_ascii=False),
                }
                for chunk in self.follow_on
            ],
            "fingerprint": self.fingerprint(),
        }

    def fingerprint(self) -> str:
        """Names exactly what goes where: Send carries the one its preview showed, and is
        refused if the meeting or the destination changed since."""

        where = {
            key: value
            for key, value in self.destination.stored().items()
            if key not in {"auto_send", "auto_parts"}
        }
        whole = {
            "destination": where,
            "requests": [[r.method, r.url, r.body] for r in self.requests],
            "follow_on": self.follow_on,
        }
        encoded = json.dumps(whole, sort_keys=True, ensure_ascii=True).encode()
        return hashlib.sha256(encoded).hexdigest()[:32]


def masked_address(destination: Destination, url: str) -> str:
    if destination.kind == "notion":
        return url
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/•••••• (the rest of the address is kept secret)"


# Half an emoji, left where a text was cut in two. History keeps it, as JSON can; what is sent is
# UTF-8, which can't hold it.
_HALF_EMOJI = re.compile("[\ud800-\udfff]")


def _whole(item: Item) -> Item:
    """``item`` as it can be sent: without half an emoji anywhere in it."""

    texts = {
        name: getattr(item, name) for name in ("title", "folder", "notes", "my_notes", "transcript")
    }
    return replace(
        item, **{name: _HALF_EMOJI.sub("", text) for name, text in texts.items() if text}
    )


def build(destination: Destination, item: Item, parts: list[str] | tuple[str, ...]) -> Outgoing:
    # Here, so that the preview shows what is sent and Notion's limits are counted on it.
    item = _whole(item)
    chosen = [part for part in PARTS if part in parts]
    if not chosen:
        raise SendError("Choose the notes, the transcript, or both")
    missing = [part for part in chosen if not item.has(part)]
    if missing == chosen:
        what = (
            "notes written up"
            if chosen == ["notes"]
            else "transcript"
            if chosen == ["transcript"]
            else "notes or transcript"
        )
        raise SendError(f"This {'meeting' if item.kind == 'meeting' else 'note'} has no {what}")
    chosen = [part for part in chosen if part not in missing]
    if destination.kind == "webhook":
        outgoing = Outgoing(destination, [_json_post(destination.url, webhook_body(item, chosen))])
    elif destination.kind == "slack":
        outgoing = Outgoing(destination, [_json_post(destination.url, slack_body(item, chosen))])
    else:
        outgoing = notion_outgoing(destination, item, chosen)
    outgoing.item, outgoing.parts = item, tuple(chosen)
    return outgoing


def _json_post(url: str, body: dict[str, Any]) -> Request:
    return Request(
        "POST",
        url,
        {"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
        body,
    )


def webhook_body(item: Item, parts: list[str]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "source": "talkies",
        "type": "meeting" if item.kind == "meeting" else "voice_note",
        "id": item.id,
        "title": item.title,
        "created_at": item.created_at,
        **(
            {"started_at": item.started_at.isoformat(timespec="seconds")} if item.started_at else {}
        ),
        "duration_seconds": round(item.duration_seconds, 1) if item.duration_seconds else None,
        "folder": item.folder,
    }
    if "notes" in parts:
        body["notes"] = item.notes.strip() or None
        body["my_notes"] = item.my_notes.strip() or None
    if "transcript" in parts:
        body["transcript"] = item.transcript.strip()
    if item.kind == "meeting" and item.crm and item.sync_key:
        body["crm"] = item.crm
        encoded = json.dumps(body, sort_keys=True, ensure_ascii=True).encode()
        body["sync"] = {"key": item.sync_key, "revision": hashlib.sha256(encoded).hexdigest()}
    return body


def _when(item: Item) -> str:
    if item.started_at:
        text = meeting_time.told(item.started_at)
    else:
        try:
            stamp = datetime.fromisoformat(item.created_at)
        except ValueError:
            return item.created_at
        text = stamp.strftime("%a %d %b %Y, %H:%M")
    if item.duration_seconds:
        minutes = max(1, round(item.duration_seconds / 60))
        text += f", {minutes} min"
    return text


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_markdown(markdown: str) -> str:
    """Markdown as Slack's mrkdwn: **bold** is *bold*, headings bold, lists with marks."""

    lines = []
    for raw in markdown.strip().splitlines():
        line = _slack_escape(raw.rstrip())
        heading = re.match(r"^#{1,6}\s+(.*)$", line)
        if heading:
            line = f"*{heading.group(1).strip('* ')}*"
        line = re.sub(r"^(\s*)[-*] \[ \] ", r"\1☐ ", line)
        line = re.sub(r"^(\s*)[-*] \[[xX]\] ", r"\1☑ ", line)
        line = re.sub(r"^(\s*)[-*] ", r"\1• ", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"*\1*", line)
        lines.append(line)
    return "\n".join(lines)


def slack_body(item: Item, parts: list[str]) -> dict[str, Any]:
    head = f"*{_slack_escape(item.title)}*  ·  {_when(item)}"
    if item.folder:
        head += f"  ·  {_slack_escape(item.folder)}"
    sections = [head]
    if "notes" in parts:
        if item.notes.strip():
            sections.append(slack_markdown(item.notes))
        if item.my_notes.strip():
            sections.append("*My notes*\n" + slack_markdown(item.my_notes))
    if "transcript" in parts:
        sections.append("*Transcript*\n" + _slack_escape(item.transcript.strip()))
    text = "\n\n".join(sections)
    if len(text) > SLACK_TEXT_CHARS:
        text = (
            text[:SLACK_TEXT_CHARS].rstrip()
            + "\n\n_…cut here: Slack takes about 40,000 characters. The rest is in Talkies._"
        )
    return {"text": text}


def _rich(text: str) -> list[dict[str, Any]]:
    """Notion rich text: **bold** spans bold, each piece within Notion's 2,000 characters."""

    pieces: list[dict[str, Any]] = []
    for index, span in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        for start in range(0, len(span), NOTION_TEXT_CHARS):
            chunk = span[start : start + NOTION_TEXT_CHARS]
            if not chunk:
                continue
            piece: dict[str, Any] = {"type": "text", "text": {"content": chunk}}
            if index % 2:
                piece["annotations"] = {"bold": True}
            pieces.append(piece)
    return pieces or [{"type": "text", "text": {"content": ""}}]


def _block(kind: str, text: str, **extra: Any) -> list[dict[str, Any]]:
    """A block, and if its text has more pieces than one block takes (100), paragraphs after
    it with the rest: nothing is left out."""

    pieces = _rich(text)
    step = NOTION_RICH_TEXT_ITEMS
    blocks = [{"object": "block", "type": kind, kind: {"rich_text": pieces[:step], **extra}}]
    for start in range(step, len(pieces), step):
        chunk = pieces[start : start + step]
        blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": chunk}})
    return blocks


def notion_blocks(markdown: str) -> list[dict[str, Any]]:
    blocks = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            blocks.extend(_block("paragraph", " ".join(paragraph)))
            paragraph.clear()

    for raw in markdown.strip().splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if heading := re.match(r"^#{1,6}\s+(.*)$", line):
            flush()
            blocks.extend(_block("heading_3", heading.group(1).strip("* ")))
        elif todo := re.match(r"^[-*] \[( |x|X)\] (.*)$", line):
            flush()
            blocks.extend(_block("to_do", todo.group(2), checked=todo.group(1) != " "))
        elif bullet := re.match(r"^[-*] (.*)$", line):
            flush()
            blocks.extend(_block("bulleted_list_item", bullet.group(1)))
        else:
            paragraph.append(line)
    flush()
    return blocks


def _transcript_blocks(transcript: str) -> list[dict[str, Any]]:
    """The transcript in paragraphs of whole lines, each within Notion's 2,000 characters."""

    blocks, lines, size = [], [], 0
    for line in transcript.strip().splitlines():
        for start in range(0, max(1, len(line)), NOTION_TEXT_CHARS - 1):
            piece = line[start : start + NOTION_TEXT_CHARS - 1]
            if lines and size + len(piece) + 1 > NOTION_TEXT_CHARS:
                blocks.append(_plain_paragraph("\n".join(lines)))
                lines, size = [], 0
            lines.append(piece)
            size += len(piece) + 1
    if lines:
        blocks.append(_plain_paragraph("\n".join(lines)))
    return blocks


def _plain_paragraph(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": [{"type": "text", "text": {"content": text}}]},
    }


def _batched(blocks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Blocks in batches Notion takes: at most 100 blocks, and well under its 500 KB a
    request, measured as they are sent (UTF-8)."""

    batches: list[list[dict[str, Any]]] = [[]]
    size = 0
    for block in blocks:
        weight = len(json.dumps(block, ensure_ascii=False).encode("utf-8")) + 2
        current = batches[-1]
        if current and (
            len(current) >= NOTION_BLOCKS_PER_REQUEST or size + weight > NOTION_REQUEST_BYTES
        ):
            batches.append([])
            size = 0
        batches[-1].append(block)
        size += weight
    return batches


def notion_outgoing(destination: Destination, item: Item, parts: list[str]) -> Outgoing:
    summary = _when(item) + (f" · {item.folder}" if item.folder else "")
    blocks: list[dict[str, Any]] = [_plain_paragraph(f"From Talkies: {summary}")]
    if "notes" in parts:
        if item.notes.strip():
            blocks.extend(_block("heading_2", "Notes"))
            blocks.extend(notion_blocks(item.notes))
        if item.my_notes.strip():
            blocks.extend(_block("heading_2", "My notes"))
            blocks.extend(notion_blocks(item.my_notes))
    if "transcript" in parts:
        blocks.extend(_block("heading_2", "Transcript"))
        blocks.extend(_transcript_blocks(item.transcript))
    title = {"title": [{"type": "text", "text": {"content": item.title[:NOTION_TEXT_CHARS]}}]}
    if destination.parent_kind in {"database", "data_source"}:
        parent = {f"{destination.parent_kind}_id": destination.parent_id}
        properties: dict[str, Any] = {destination.title_property: title}
    else:
        # Under a page, "title" is the only property a new page can have.
        parent = {"page_id": destination.parent_id}
        properties = {"title": title}
    batches = _batched(blocks)
    first, follow_on = batches[0], batches[1:]
    headers = {
        "Authorization": f"Bearer {destination.token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
    }
    body = {"parent": parent, "properties": properties, "children": first}
    return Outgoing(destination, [Request("POST", f"{NOTION_API}/pages", headers, body)], follow_on)


# Sending ------------------------------------------------------------------------------------


def redact(text: str, destination: Destination) -> str:
    """``text`` with the destination's secrets taken out."""

    for secret in sorted(destination.secret_values(), key=len, reverse=True):
        text = text.replace(secret, "••••••")
    return text


# (method, url, headers, body, timeout, start) -> (status, reason, the start of the answer).
# ``start`` is entered around the moment the request begins to go out (see deliver): an opener
# connects first, then sends the request inside ``with start():``, then reads the answer.
Opener = Callable[
    [str, str, dict[str, str], bytes, float, Callable[[], ContextManager[None]]],
    tuple[int, str, bytes],
]


def _context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _open(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    start: Callable[[], ContextManager[None]] = contextlib.nullcontext,
) -> tuple[int, str, bytes]:
    """One request, straight to the address: (status, reason, the start of the answer).
    Connected first (nothing of the item goes yet), then sent inside ``start``."""

    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        parts.port  # noqa: B018 - a port that isn't a number raises here, said plainly below
    except ValueError:
        raise SendError("The destination's address has a port that isn't a number") from None
    if parts.scheme == "https":
        connection: http.client.HTTPConnection = outbound.https(
            host, parts.port, timeout=timeout, context=_context()
        )
    elif parts.scheme == "http" and _is_loopback(host):
        connection = http.client.HTTPConnection(host, parts.port, timeout=timeout)
    else:
        raise SendError("Talkies only sends to https:// addresses (http:// on this computer)")
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        connection.connect()
        with start():
            connection.request(
                method, target, body=body, headers={**headers, "Content-Length": str(len(body))}
            )
        response = connection.getresponse()
        answer = response.read(MAX_ANSWER_BYTES)
        return response.status, response.reason, answer
    finally:
        connection.close()


def _problem(destination: Destination, status: int, reason: str, answer: bytes) -> str:
    """What went wrong, in a sentence. Slack's and Notion's own explanation is added; a
    webhook's answer is not (any server can say anything, an address's secret included), nor
    is any server's own wording of the status: the standard one is used."""

    detail = ""
    if destination.kind != "webhook":
        with contextlib.suppress(ValueError, UnicodeDecodeError):
            text = answer.decode("utf-8").strip()
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    detail = str(parsed.get("message") or parsed.get("error") or "")
            except ValueError:
                detail = text if len(text) <= 200 and "<" not in text else ""
        detail = " ".join(detail.split())[:200]
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = ""
    name = KINDS[destination.kind] if destination.kind != "webhook" else destination.where()
    message = f"{name} answered {status} {phrase}".strip()
    if 300 <= status < 400:
        message += ": it sent Talkies elsewhere, which Talkies doesn't follow"
    elif status in {401, 403} and destination.kind == "notion":
        message += ": check the key, and that the page is shared with the integration"
    elif status == 404 and destination.kind == "notion":
        message += ": Notion can't find that page (is it shared with the integration?)"
    elif detail:
        message += f": {detail}"
    return redact(message, destination)


def deliver(
    outgoing: Outgoing,
    *,
    opener: Opener = _open,
    notion_api: str = "",
    proceed: Callable[[], str] | None = None,
    guard: Callable[[], ContextManager[Any]] | None = None,
) -> str:
    """Send it all; a sentence saying what was sent. A failure raises SendError, said plainly
    and with no secret in it (the caller logs and shows that, never the exception's cause).

    ``proceed`` is asked before every request, Notion's later batches included: anything
    but "" (the item was made private or deleted meanwhile, say) stops the send there. With
    ``guard`` (the lock Make Private takes), that last check and the start of the request are
    made inside it: Make Private either completes before a request starts, and that request
    isn't sent, or waits until it has started. What has been sent can't be called back.

    It is written down in the record of what left this computer before Talkies connects; with
    "Never send anything" on, or when it can't be written, SendError says so (outbound.py)."""

    try:
        with outbound.leave(outgoing.trip(), left=False) as going:
            return _deliver(outgoing, opener, notion_api, proceed, guard, going)
    except outbound.Blocked as exc:
        raise SendError(str(exc)) from None


def _deliver(
    outgoing: Outgoing,
    opener: Opener,
    notion_api: str,
    proceed: Callable[[], str] | None,
    guard: Callable[[], ContextManager[Any]] | None,
    going: outbound.Going,
) -> str:
    destination = outgoing.destination
    created = ""

    @contextlib.contextmanager
    def start() -> Iterator[None]:
        with guard() if guard else contextlib.nullcontext():
            refusal = proceed() if proceed else ""
            if refusal:
                raise SendError(refusal)
            going.left = True
            yield

    for index, request in enumerate(_requests(outgoing, notion_api or NOTION_API)):
        try:
            if index and destination.kind == "notion":
                if not created:
                    raise SendError("Notion didn't say which page it made")
                request.url = request.url.replace("{page}", created)
            answer = _send_one(destination, request, opener, start)
        except SendError as exc:
            if index:
                # A Retry starts again with a new page; say so rather than leave a doubt.
                raise SendError(
                    f"{exc}. Notion has a page with only the first part of it: delete it in "
                    "Notion before you retry"
                ) from None
            raise
        if destination.kind == "notion" and index == 0:
            with contextlib.suppress(ValueError, UnicodeDecodeError, AttributeError):
                created = str(json.loads(answer.decode("utf-8")).get("id") or "")
    return f"Sent to {destination.name}"


def _send_one(
    destination: Destination,
    request: Request,
    opener: Opener,
    start: Callable[[], ContextManager[None]],
) -> bytes:
    payload = json.dumps(request.body, ensure_ascii=False).encode("utf-8")
    try:
        status, reason, answer = opener(
            request.method, request.url, request.headers, payload, TIMEOUT_SECONDS, start
        )
    except SendError:
        raise
    except TimeoutError:
        raise SendError(
            f"{destination.name} didn't answer within {TIMEOUT_SECONDS} seconds"
        ) from None
    except ssl.SSLError as exc:
        raise SendError(
            redact(
                f"Couldn't make a secure connection to {destination.where()}: {exc.reason or exc}",
                destination,
            )
        ) from None
    except OSError as exc:
        why = exc.strerror or exc.__class__.__name__
        raise SendError(
            redact(f"Couldn't reach {destination.where()}: {why}", destination)
        ) from None
    except http.client.HTTPException as exc:
        raise SendError(
            redact(
                f"{destination.where()} gave an answer Talkies can't read "
                f"({exc.__class__.__name__})",
                destination,
            )
        ) from None
    if not 200 <= status < 300:
        raise SendError(_problem(destination, status, reason, answer))
    return answer


def _requests(outgoing: Outgoing, notion_api: str) -> list[Request]:
    requests = [replace(r) for r in outgoing.requests]
    if outgoing.destination.kind == "notion":
        requests[0].url = requests[0].url.replace(NOTION_API, notion_api, 1)
        headers = {k: v for k, v in requests[0].headers.items()}
        requests += [
            Request("PATCH", f"{notion_api}/blocks/{{page}}/children", headers, {"children": c})
            for c in outgoing.follow_on
        ]
    return requests
