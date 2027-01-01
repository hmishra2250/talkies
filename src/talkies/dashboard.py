from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import webbrowser
from dataclasses import dataclass, replace
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import (
    app_icons,
    chapters,
    cleanup,
    collections,
    earlier_text,
    exports,
    files,
    finding,
    fixed_lines,
    found,
    gnome_window,
    meeting_time,
    notefile,
    outbound,
    pauses,
    retention,
    shadow,
    shapes,
    typed,
    while_talking,
    window_home,
    word_times,
    words,
    written,
)
from .calendars import masked
from .config import option_values, switch_values
from .llm import notes_providers
from .looking import Looking, looking
from .platform import in_words
from .store import has_recording, is_private, meeting_title
from .transforms import edit_provider_choices

LOG = logging.getLogger(__name__)

WEB_ROOT = resources.files("talkies") / "web"


def _web_build() -> str:
    """A fingerprint of the window's files: an open window reloads when it changes, so it never
    runs an old page against a newer Talkies (a window open across an update did)."""

    import hashlib

    digest = hashlib.sha256()
    for folder in (WEB_ROOT, WEB_ROOT / "js"):
        for item in sorted(folder.iterdir(), key=lambda entry: entry.name):
            if item.is_file():
                digest.update(item.name.encode())
                digest.update(item.read_bytes())
    return digest.hexdigest()[:12]


def web_script() -> str:
    """The window's whole script: every file index.html loads, in its order."""

    page = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
    names = re.findall(r'<script src="(js/[\w-]+\.js)"></script>', page)
    return "\n".join((WEB_ROOT / name).read_text(encoding="utf-8") for name in names)


WEB_BUILD = _web_build()
MAX_BODY_BYTES = 64_000
MAX_IMPORT_BODY_BYTES = 12_000_000  # an 8 MiB file encoded as base64
MAX_FOLDER_BYTES = 2_000_000  # the numbers of a folder's items
# A meeting's notes may be long (the daemon takes up to 100,000 characters, refusing more):
# room for that many, even written as JSON escapes.
MAX_NOTES_BODY_BYTES = 700_000
VALID_STATUSES = {"pasted", "saved", "cancelled", "failed"}
VALID_MODES = {"dictation", "note", "meeting"}
# What ends a transcript's path, POSTed: transcribed again, or the text before that put back.
RETRY_COMMANDS = {"/retry": "retry_transcript", "/put-back": "put_back_transcript"}
# A voice note's shape: taken though it was held back, or no longer waited for (shapes.py).
SHAPE_STEPS = {"use": "shape_use", "stop": "shape_stop"}
# The Meeting page's actions: POST path -> daemon command.
MEETING_COMMANDS = {
    "/api/meeting/start": "record_meeting",
    "/api/meeting/stop": "stop",
    # The meeting or voice note being recorded: capture nothing, and go on again.
    "/api/meeting/pause": "pause",
    "/api/meeting/resume": "resume",
    # A call that dropped and came back: join this meeting onto the one just before it.
    "/api/meeting/join": "join_parts",
    "/api/meeting/notes": "meeting_notes",
    # Name a voice on the call while the meeting records ({"voice": "them-2", "name": "Priya"}).
    "/api/meeting/voices": "name_live_voice",
    "/api/meeting/copy": "copy_context",
    # The live panel's Copy: the meeting being recorded as plain text, all of it, its last
    # {"minutes"}, or the line shown from {"start"} to {"end"} (seconds into the meeting).
    "/api/meeting/transcript/copy": "copy_live",
    "/api/meeting/ask": "ask",
    "/api/meeting/write-up": "write_up",
    "/api/meetings/analyze": "analyze_meetings",
    "/api/meeting/private": "set_private",
    # Ask about your meetings: a question answered from past meetings (preview: which), all of
    # them or a folder's.
    "/api/meetings/ask": "ask_meetings",
    # A meeting's chat (a saved one by transcript_id, the one recording by started_at; read
    # with GET /api/meeting/chat): ask it a question ({"question"} or {"preset"}, {"consent":
    # true} once), stop the answer, delete the chat, or copy an answer ({"index"}).
    "/api/meeting/chat/ask": "chat_turn",
    "/api/meeting/chat/cancel": "chat_cancel",
    "/api/meeting/chat/clear": "chat_clear",
    "/api/meeting/redact/retry-chat": "redact_retry_chat",
    "/api/meeting/chat/copy": "chat_copy",
    # The Voice notes page's Record a voice note and Stop and save.
    "/api/note/start": "record_note",
    "/api/note/stop": "stop_note",
}
# What the window's commands (⌘K) do that no button of its pages does.
WINDOW_COMMANDS: dict[str, dict[str, object]] = {
    # From the window nobody holds a key: it listens until the talk key is pressed, or Stop.
    "/api/dictation/start": {"command": "start", "mode": "dictation", "hands_free": True},
    "/api/dictation/stop": {"command": "stop"},
    "/api/dictation/cancel": {"command": "cancel"},
    "/api/last/copy": {"command": "copy_last"},
    "/api/live-panel": {"command": "live_panel"},
}
# Read aloud (readback.py): {"transcript_id"} and, for a part of it, {"text"}; or {"sample": voice}.
# Settings lists the voices.
READ_COMMANDS = {
    "/api/read": "read_aloud",
    "/api/read/stop": "read_stop",
    "/api/read/pause": "read_pause",
    "/api/read/back": "read_back",
    "/api/read/speed": "read_speed",
    "/api/read/voices": "read_voices",
}
UPDATE_STEPS = ("check", "download", "cancel", "install", "copy", "page")  # update_flow.COMMANDS
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# Every /api/ request carries the dashboard's key for this launch of the daemon in this header
# (the health check's public answer aside). Loopback TCP has no per-user boundary: without it,
# any process or any other account on the computer could read the history, start the
# microphone or change what Talkies types. The daemon writes the key to a file only its owner
# can read (config.write_dashboard_token); the Talkies windows read it and hand it to the page
# in the address's fragment, which never reaches a server.
TOKEN_HEADER = "X-Talkies-Token"
# On every answer: never framed by another site (clickjacking the Record button), never
# sniffed as another type, never embedded by another origin (an <audio> on another site would
# learn whether a recording exists and how long it is).
# And the page itself reaches nothing but this service: no script, picture, font or request from
# anywhere else, so nothing that found its way into a transcript could send it on.
CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; media-src 'self' blob:; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", CONTENT_POLICY),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
)


@dataclass(frozen=True, slots=True)
class DashboardHandle:
    server: ThreadingHTTPServer
    thread: threading.Thread | None = None

    @property
    def token(self) -> str:
        return self.server.token  # type: ignore[attr-defined]

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/"

    def shutdown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        if self.thread:
            self.thread.join(timeout=2)


def _cleanup_level(behavior: object) -> str | None:
    """The cleanup level Settings shows; None for a service without the switches."""

    if not all(hasattr(behavior, key) for key in cleanup.CLEANUP_SWITCHES):
        return None
    return cleanup.level_of(behavior)


class DashboardError(Exception):
    def __init__(
        self, status: HTTPStatus, message: str, body: dict[str, object] | None = None
    ) -> None:
        self.status = status
        self.message = message
        self.body = body  # more for the page than the message (which fields were wrong)
        super().__init__(message)


class _TokenRefused(DashboardError):
    """A request without this launch's key. The page tells a stale key (the daemon restarted
    since it loaded) by ``auth`` in the answer, and asks its window to load it again."""

    def __init__(self, state: str) -> None:
        message = (
            "This request needs the Talkies dashboard key (X-Talkies-Token): open Talkies "
            "from its window or with `talkies dashboard`"
            if state == "missing"
            else "The Talkies dashboard key is wrong or out of date (Talkies restarted)"
        )
        super().__init__(HTTPStatus.FORBIDDEN, message)
        self.state = state


def health_proof(token: str, nonce: str, port: int) -> str:
    """HMAC-SHA256 of the window's nonce and the port this server is bound to, under the
    dashboard key, in hex. The port binds the proof to where it was made: a listener on another
    port that relays a window's check to the real dashboard gets a proof for the real port,
    which the window (asking the relay's port) refuses, and the key never reaches the relay."""

    message = f"{nonce}:{int(port)}".encode()
    return hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()


LAUNCH_PAGE_PREFIX = "dashboard-open-"


def write_launch_page(url: str, token: str, folder: Path | None = None) -> Path:
    """A page, readable by its owner alone, that sends a browser on to ``url`` with the key in
    the fragment (``#t=``). A browser started with the key in its address has it on its command
    line, which another account can read (``ps``, /proc/<pid>/cmdline); this page's path is all
    the command line carries. The pages of earlier launches are removed first. ``folder``: where
    the browser can read it, when that isn't Talkies' own."""

    from .config import ensure_user_dirs, runtime_dir

    ensure_user_dirs()
    folder = folder or runtime_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in folder.glob(f"{LAUNCH_PAGE_PREFIX}*.html"):
        old.unlink(missing_ok=True)
    target = json.dumps(f"{url.split('#', 1)[0]}#t={token}").replace("<", "\\u003c")
    html = (
        '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
        f"<title>Talkies</title><script>location.replace({target})</script>\n"
    )
    path = folder / f"{LAUNCH_PAGE_PREFIX}{secrets.token_hex(8)}.html"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as handle:
        handle.write(html)
    return path


DEFAULT_PORT = 8765


def dashboard_port(env: dict[str, str] | None = None) -> int:
    """8765, or ``TALKIES_DASHBOARD_PORT`` (e.g. for an isolated test daemon)."""

    value = (os.environ if env is None else env).get("TALKIES_DASHBOARD_PORT", "").strip()
    if not value:
        return DEFAULT_PORT
    try:
        port = int(value)
    except ValueError:
        return DEFAULT_PORT
    return port if 0 <= port <= 65535 else DEFAULT_PORT


def start_dashboard(
    target: Any,
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    open_browser: bool = False,
    background: bool = True,
    token: str | None = None,
) -> DashboardHandle:
    """Start the local dashboard for a service or TranscriptStore.

    The integration contract is intentionally small: pass either a TalkiesService-like
    object with ``.store`` and optional ``.status()``/``.config``, or pass a
    TranscriptStore-like object directly. The server binds to loopback by default.
    ``token`` is the key every API request must carry (a new random one when None).
    """

    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Talkies dashboard only binds to localhost")
    context = _DashboardContext.from_target(target)
    port = dashboard_port() if port is None else port
    server = _DashboardServer(
        (host, port), _DashboardRequestHandler, context, token or secrets.token_urlsafe(32)
    )
    thread = None
    if background:
        thread = threading.Thread(
            target=server.serve_forever,
            name="talkies-dashboard",
            daemon=True,
        )
        thread.start()
    if open_browser:
        url = f"http://{server.server_address[0]}:{server.server_address[1]}/"
        # On Linux the Talkies window when it can be shown (gnome_window.py), else a browser,
        # given the key in the fragment (web/js keeps it and takes it out of the address)
        # through an owner-only page, never on its command line (write_launch_page).
        if not gnome_window.show(url):
            webbrowser.open(write_launch_page(url, server.token).as_uri())
    return DashboardHandle(server=server, thread=thread)


class _DashboardContext:
    def __init__(self, target: Any, store: Any) -> None:
        self.target = target
        self.store = store

    @classmethod
    def from_target(cls, target: Any) -> _DashboardContext:
        store = getattr(target, "store", target)
        return cls(target=target, store=store)

    @property
    def meeting_timezone(self) -> str:
        config = getattr(self.target, "config", None)
        return getattr(getattr(config, "behavior", None), "meeting_timezone", "")

    def history(
        self,
        *,
        limit: int,
        query: str = "",
        status: str = "",
        recovery: str = "",
        before_id: int | None = None,
        before_at: str = "",
        mode: str = "",
        folder: str = "",
        discarded: bool = True,
    ) -> dict[str, object]:
        """``discarded``: list what the user discarded among the rest. If not, it is counted."""

        if not hasattr(self.store, "search"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store search is unavailable")
        if mode and mode not in VALID_MODES:
            raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unsupported mode: {mode}")
        filters: dict[str, object] = {"mode": mode} if mode else {}
        if recovery:
            if recovery not in {"all", "signal", "quiet", "error", "empty"}:
                raise DashboardError(HTTPStatus.BAD_REQUEST, "Unsupported recording filter")
            filters["recovery"] = recovery
        if folder:
            if folder != "none" and not folder.isdigit():
                raise DashboardError(HTTPStatus.BAD_REQUEST, f"Not a folder: {folder}")
            filters["folder"] = folder
        if not discarded:
            filters["include_discarded"] = False
        if before_id and before_at:
            try:
                datetime.fromisoformat(before_at)
            except ValueError:
                raise DashboardError(HTTPStatus.BAD_REQUEST, "Not a date: before_at") from None
            filters["before_at"] = before_at
        looked = looking(query) if query.strip() else None
        if looked is not None and not looked:
            return {"items": [], "count": 0, "has_more": False, "total": 0}
        among = {key: value for key, value in filters.items() if key != "before_at"}
        looked, day = finding.read_as_day(self.store, query, looked, status=status, **among)
        forms = False
        if looked:
            looked, forms = finding.in_any_form(self.store, looked, status=status, **among)
        rows = self.store.search(
            limit=limit + 1,
            looked=looked,
            status=status,
            before_id=before_id,
            about=True,
            **filters,
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        zone = self.meeting_timezone
        items = [_normalise_transcript(row, zone) for row in rows]
        if looked is not None and looked.words:
            # Only the rows sent are read for this, not all the search looked through.
            for item in items:
                where = found.found_all(item, looked.words)
                item["found"] = found.to_word_ends(where) if forms else where
        kept = {key: value for key, value in filters.items() if key != "before_at"}
        kept["status"] = status
        gone: dict[str, object] = {}
        if not discarded and not before_id:
            aside = {**kept, "status": "cancelled", "include_discarded": True}
            gone["discarded"] = len(
                self.store.search(looked=looked, about=True, brief=True, **aside)
            )
        return {
            **gone,
            **(self._how_many(looked, rows, has_more, before_id, kept) if looked else {}),
            **({"day": day} if day else {}),
            **({"forms": True} if forms else {}),
            "items": items,
            "count": len(items),
            **(
                {"recovery_counts": self.store.recovery_counts()}
                if hasattr(self.store, "recovery_counts")
                else {}
            ),
            "has_more": has_more,
            "next_before_id": items[-1]["id"] if has_more and items else None,
            # Its date, sent back with the id: the next page starts there even if it is deleted.
            "next_before_at": str(rows[-1].get("created_at") or "") if has_more and rows else None,
        }

    def _how_many(
        self,
        looked: Looking,
        rows: list[dict[str, Any]],
        has_more: bool,
        before_id: int | None,
        filters: dict[str, Any],
    ) -> dict[str, object]:
        """How many a search found in all, said with its first page. Finding nothing for several
        words, it says how many hold each of them, so the reader sees which one to leave out."""

        if before_id:
            return {}
        if rows:
            total = len(rows)
            if has_more:
                total = len(self.store.search(looked=looked, about=True, brief=True, **filters))
            return {"total": total}
        parts = [replace(looked, words=(word,), without=()) for word in looked.words]
        if looked.filtered and looked.words:
            parts.append(Looking(words=looked.words))  # the same words, wherever and whenever
        if len(parts) < 2:
            return {"total": 0}
        held = [
            {
                "words": list(part.words),
                "anywhere": looked.filtered and not part.filtered,
                "count": len(self.store.search(looked=part, about=True, brief=True, **filters)),
            }
            for part in parts
        ]
        return {"total": 0, "held": held}

    def get(self, transcript_id: int) -> dict[str, object]:
        if not hasattr(self.store, "get"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store get is unavailable")
        row = self.store.get(transcript_id)
        if row is None:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
        # Kept from everybody, or thrown away: the published pages that show it all the same.
        out = row.get("status") == "cancelled" or is_private(row)
        pages = collections.showing(transcript_id) if out else {}
        return {
            **_normalise_transcript(row, self.meeting_timezone),
            "chapters": chapters.for_meeting(row),
            **({"pages": pages} if pages else {}),
        }

    def history_state(self, transcript_id: int) -> dict[str, object]:
        """Reconcile an interrupted write without loading its text or speaker data."""

        if not hasattr(self.store, "get"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store get is unavailable")
        row = self.store.get(transcript_id)
        pages = collections.showing(transcript_id)
        return {
            "ok": True,
            "exists": row is not None,
            **({"status": row["status"]} if row is not None else {}),
            **({"pages": pages} if pages else {}),
        }

    def word_times(self, transcript_id: int) -> list[str | None]:
        """When each word of one recording was said (word_times.py): asked for when it is opened
        to be listened to."""

        row = self.store.get(transcript_id) if hasattr(self.store, "get") else None
        if row is None:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
        return word_times.for_window(_parse_metadata(row))

    def update_text(self, transcript_id: int, text: str, *, shown: str = "") -> dict[str, object]:
        if not text.strip():
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Transcript text cannot be empty")
        if not hasattr(self.store, "update_text"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store text updates are unavailable")
        before = self._before(transcript_id)
        # The service keeps a meeting's or voice note's Markdown file in step (correct_text).
        correct = getattr(self.target, "correct_text", None)
        if callable(correct):
            try:
                result = correct(transcript_id, text, shown=shown)
            except ValueError as exc:
                raise DashboardError(HTTPStatus.CONFLICT, str(exc)) from exc
            if not result:
                raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
            item = self._with_way_back(before, self.get(transcript_id))
            if result.get("note_error"):
                item["note_error"] = str(result["note_error"])
            return item
        updated = self.store.update_text(transcript_id, text)
        if not updated:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
        return self.get(transcript_id)

    def meeting_review(self, transcript_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Review a saved line inside the authenticated window only."""
        from . import meeting_review

        if not hasattr(self.target, "_engine_for"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        try:
            result = meeting_review.review(self.target, transcript_id, payload)
        except ValueError as exc:
            raise DashboardError(HTTPStatus.CONFLICT, str(exc)) from exc
        if payload.get("do") != "apply":
            return result
        item = self.get(transcript_id)
        for key in ("undo", "note_error"):
            if result.get(key):
                item[key] = result[key]
        return {"ok": True, "item": item}

    def _before(self, transcript_id: int) -> dict[str, Any] | None:
        """An item's row before the window changes its text, for ⌘Z there (taking_back.py)."""

        return self.store.get(transcript_id) if hasattr(self.target, "replaced") else None

    def _with_way_back(
        self, before: dict[str, Any] | None, item: dict[str, object]
    ) -> dict[str, object]:
        """``item`` with the key to the text it had, if it has another now."""

        if before is not None:
            key = self.target.replaced.keep(before, self.store.get(int(before["id"])))
            if key:
                item["undo"] = key
        return item

    def take_back(self, key: str) -> dict[str, object]:
        """Put back a text replaced in the window; the item, with the key to do it again."""

        if not hasattr(self.target, "replaced"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        mine = self.target.replaced.own_notes(key)
        try:
            transcript_id, again = self.target.replaced.put_back(self.store, key)
        except ValueError as exc:
            raise DashboardError(HTTPStatus.CONFLICT, str(exc)) from exc
        # Its Markdown file goes back with it.
        if mine is None:
            note_error = self.target.sync_note(transcript_id)
        else:
            note_error = self.target.sync_my_notes(transcript_id, mine)
        return {
            **self.get(transcript_id),
            "undo": again,
            **({"note_error": note_error} if note_error else {}),
        }

    def service_call(self, request: dict[str, object]) -> dict[str, object]:
        """A command for the service, its error as a 400."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        response = self.target.handle(request)
        if not isinstance(response, dict) or not response.get("ok"):
            error = response.get("error") if isinstance(response, dict) else None
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(error or "The service refused"))
        return response

    def import_from(self, payload: dict[str, object]) -> dict[str, object]:
        """Move from another app: preview, apply or undo. Where the app keeps its data is
        Talkies' to know: a page never names a folder to read."""

        request = {
            key: payload[key] for key in ("action", "app", "kinds", "worked_on") if key in payload
        }
        if "upload" in payload:
            upload = payload["upload"]
            if request.get("app") != "file" or request.get("action") not in {"preview", "apply"}:
                raise DashboardError(HTTPStatus.BAD_REQUEST, "Choose a dictionary file to preview")
            if not isinstance(upload, dict):
                raise DashboardError(HTTPStatus.BAD_REQUEST, "Choose a dictionary file")
            name, encoded = upload.get("name"), upload.get("data")
            suffix = Path(name).suffix.casefold() if isinstance(name, str) else ""
            limit = 8 * 1024 * 1024 if suffix == ".hexwords" else 5_000_000
            if suffix not in {".csv", ".json", ".hexwords", ".txt"}:
                raise DashboardError(
                    HTTPStatus.BAD_REQUEST, "Choose a CSV, JSON, Hex words or text file"
                )
            if not isinstance(encoded, str) or len(encoded) > 4 * ((limit + 2) // 3):
                raise DashboardError(HTTPStatus.BAD_REQUEST, "That dictionary file is too large")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise DashboardError(
                    HTTPStatus.BAD_REQUEST, "That dictionary file could not be read"
                ) from exc
            if len(data) > limit:
                raise DashboardError(HTTPStatus.BAD_REQUEST, "That dictionary file is too large")
            # Only the bytes selected in the window are read. The original name is never a path.
            # Its private, short-lived copy lets the existing CLI parser and ledger do the work.
            with tempfile.TemporaryDirectory(prefix="talkies-dictionary-") as temporary:
                path = Path(temporary) / ("dictionary" + suffix)
                with path.open("xb") as handle:
                    path.chmod(0o600)
                    handle.write(data)
                response = self.service_call({"command": "import", **request, "folder": str(path)})
        else:
            response = self.service_call({"command": "import", **request})
        if request.get("action") in {"apply", "undo"}:
            response = {**response, "settings": self.settings()}
        return response

    def project_names(self, request: dict[str, Any]) -> dict[str, Any]:
        """The service's answer about project names, with how often they were of use."""

        answer = self.service_call({**request, "command": "project_names"})
        if answer.get("ok") and hasattr(self.store, "project_word_counts"):
            answer = {**answer, "used": self.store.project_word_counts()}
        return answer

    def files(self) -> files.FileJobs:
        """The audio and video files added in the window."""

        jobs = getattr(self.target, "files", None)
        if jobs is None:
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        return jobs

    def export(self, transcript_id: int, fmt: str, shape: str = "") -> dict[str, object]:
        if not hasattr(self.target, "_shown_segments"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        row = self.store.get(transcript_id)
        if row is None:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
        try:
            if shape:  # a voice note as the window shows it
                row = shapes.as_row(row, shape)
            text = exports.for_window(self.target, row, fmt)
        except (exports.ExportError, ValueError) as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        return {"ok": True, "name": exports.file_name(row, fmt), "text": text}

    def learned(self, transcript_id: int, before: str, after: str) -> list[dict[str, Any]]:
        """Dictionary entries an edit suggests (see text.learn_corrections), and for which of the
        mode's dictionaries (modes.learns)."""

        from . import modes
        from .text import learn_corrections, vocabulary_terms

        config = getattr(self.target, "config", None)
        if config is None or not before:
            return []
        if hasattr(self.target, "learns"):
            replacements, lists = self.target.learns(transcript_id)
        else:
            replacements, lists = dict(getattr(config, "replacements", {}) or {}), ("",)
        prompt = getattr(getattr(config, "transcription", None), "initial_prompt", "") or ""
        pairs = learn_corrections(
            before, after, replacements, vocabulary_terms(prompt, replacements)
        )
        unwanted = getattr(self.target, "unwanted", lambda _pair: False)
        return [pair for pair in modes.offered(pairs, lists) if not unwanted(pair)]

    def set_status(self, transcript_id: int, status: str) -> dict[str, object]:
        if status not in VALID_STATUSES:
            raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unsupported status: {status}")
        if not hasattr(self.store, "set_status"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store status updates are unavailable")
        try:
            updated = self.store.set_status(transcript_id, status)
        except ValueError as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        if not updated:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
        if status == "cancelled" and hasattr(self.target, "drop_held"):
            self.target.drop_held(transcript_id)
        return self.get(transcript_id)

    def stats(self) -> dict[str, object]:
        if not hasattr(self.store, "stats"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store stats are unavailable")
        stats = self.store.stats()
        if not isinstance(stats, dict):
            raise DashboardError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Store stats returned invalid data",
            )
        if "by_mode" not in stats:
            stats = {**stats, "by_mode": self._counts_by_mode()}
        return stats

    def _counts_by_mode(self) -> dict[str, int]:
        """How many dictations, voice notes and meetings, for the sidebar's counts: counted as
        stats() counts them (an empty dictation is not one). Empty for a store without SQLite."""

        connect = getattr(self.store, "_connect", None)
        not_empty = getattr(self.store, "_NOT_EMPTY", None)
        if connect is None or not isinstance(not_empty, str):
            return {}
        with connect() as connection:
            rows = connection.execute(
                "SELECT mode, COUNT(*) FROM transcripts WHERE " + not_empty + " GROUP BY mode"
            ).fetchall()
        return {str(mode): int(count) for mode, count in rows}

    def insights(self, days: int) -> dict[str, object]:
        if not hasattr(self.store, "insights"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store insights are unavailable")
        # Time saved is against the user's own typing speed (Settings), where there is one.
        behavior = getattr(getattr(self.target, "config", None), "behavior", None)
        typing = getattr(behavior, "typing_wpm", None)
        if isinstance(typing, int) and not isinstance(typing, bool) and typing > 0:
            return dict(self.store.insights(days=days, typing_wpm=typing))
        return dict(self.store.insights(days=days))

    def service_status(self) -> dict[str, object]:
        if hasattr(self.target, "status"):
            try:
                return dict(self.target.status())
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": True, "state": "dashboard"}

    def settings(self) -> dict[str, object]:
        config = getattr(self.target, "config", None)
        if config is None:
            return {
                "model": None,
                "paste": None,
                "keep_dictation_audio": None,
                "replacements": [],
                "snippets": [],
                "transforms": [],
                "named_transforms": [],
                "apps": [],
                "background": "rich",
            }
        transcription = getattr(config, "transcription", None)
        behavior = getattr(config, "behavior", None)
        replacements = getattr(config, "replacements", {}) or {}
        notes_provider = str(getattr(behavior, "notes_provider", "local") or "local")
        edit_provider = str(getattr(behavior, "edit_provider", "local") or "local")
        shadow_provider = str(getattr(behavior, "shadow_provider", "") or "")
        offered = getattr(self.target, "option_choices", None)
        calls = getattr(self.target, "calls", None)
        used = (
            self.store.term_counts(sorted(set(replacements.values())))
            if hasattr(self.store, "term_counts")
            else {}
        )
        came = words.origins(replacements) if replacements else {}
        return {
            "model": getattr(transcription, "model", None),
            "paste": getattr(behavior, "paste", None),
            "keep_dictation_audio": getattr(behavior, "keep_dictation_audio", None),
            "hold_key": getattr(behavior, "hold_key", None),
            "styles": dict(getattr(config, "styles", {}) or {}),
            "background": getattr(getattr(config, "window", None), "background", "rich"),
            # Who writes up meetings, and the choices: this computer, and the CLIs installed.
            "notes_provider": notes_provider,
            "notes_providers": notes_providers(notes_provider),
            # Who edits text (Command Mode, transforms, Rewrite by app, Polished), and the
            # choices, each saying what it sends and to whom.
            "edit_provider": edit_provider,
            "edit_providers": edit_provider_choices(edit_provider),
            # One level for the cleanup switches, or "custom" (cleanup.py).
            "cleanup_level": _cleanup_level(behavior),
            "cleanup_switches": list(cleanup.CLEANUP_SWITCHES),
            "cloud_edit_timeout": getattr(behavior, "cloud_edit_timeout_seconds", None),
            # Shadow cleanup: who writes it ("" for off), the choices, and this week's counts.
            "shadow_provider": shadow_provider,
            "shadow_providers": shadow.provider_choices(
                shadow_provider,
                llama_server=str(getattr(behavior, "shadow_llama_server", "") or ""),
            ),
            "shadow": self._shadow_stats(),
            # Transforms by name, each with its shortcut ("" for none).
            "named_transforms": [
                {"name": name, "instruction": instruction, "key": keys.get(name, "")}
                for name, instruction in (getattr(config, "named_transforms", {}) or {}).items()
                for keys in [getattr(config, "transform_keys", {}) or {}]
            ],
            # The calendar (off by default): the address is shown without its secret part.
            "calendar": {
                "names": bool(getattr(behavior, "calendar_names", False)),
                "source": str(getattr(behavior, "calendar_source", "system") or "system"),
                "address": masked(str(getattr(behavior, "calendar_ics", "") or "")),
                "brief": bool(getattr(behavior, "meeting_brief", False)),
                "reminder": bool(getattr(behavior, "meeting_reminder", True)),
            },
            "switches": switch_values(config),
            "replacements": [
                {
                    "phrase": phrase,
                    "replacement": replacement,
                    "used": used.get(replacement, 0),
                    # Brought over from another app, or offered by Talkies (words.py).
                    **({"from": came[phrase]} if phrase in came else {}),
                }
                for phrase, replacement in sorted(replacements.items())
            ],
            "snippets": [
                {"trigger": trigger, "expansion": expansion}
                for trigger, expansion in sorted(
                    (getattr(config, "snippets", {}) or {}).items(),
                    key=lambda pair: pair[0].casefold(),
                )
            ],
            # Rewrite by app: each app's instruction, the apps dictated into (to add one for),
            # and how long the local model is given.
            "transforms": [
                {"app": app, "instruction": instruction}
                for app, instruction in sorted(
                    (getattr(config, "transforms", {}) or {}).items(),
                    key=lambda pair: pair[0].casefold(),
                )
            ],
            "apps": self.store.dictated_apps() if hasattr(self.store, "dictated_apps") else [],
            "transform_timeout": getattr(behavior, "transform_timeout_seconds", None),
            # What to keep, as the preset those switches and numbers of days amount to.
            "retention": retention.current(behavior),
            # Settings with a value (meeting detection, retention, the notes model, ...).
            "options": option_values(config),
            # What became of the last calls, in plain words ({"at", "text"}), newest first.
            "calls": calls.log.recent() if calls is not None else [],
            # The recorders, devices and compute types this computer has (the rest of CHOICES
            # is the same everywhere); Settings leaves out a setting with only one.
            "choices": offered() if callable(offered) else {},
        }

    def left(self, *, who: str = "", before: int = 0, summary: bool = False) -> dict[str, object]:
        """What left this computer. When the record can't be opened it says so, in words that
        fit on the page: until it can, nothing is sent (outbound.py)."""

        try:
            found = (
                outbound.summary()
                if summary
                else outbound.page(self.store.get, _left_title, who=who, before=before)
            )
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("The record of what left this computer can't be read: %s", exc)
            found = {"unreadable": str(exc), "never": outbound.never()}
        return {"ok": True, **found}

    def change_left(self, payload: dict[str, object]) -> dict[str, object]:
        """Empty the record of what left this computer; what it says then."""

        action = str(payload.get("action") or "")
        if action != "clear":
            raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unknown action: {action}")
        try:
            outbound.clear()
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("The record of what left this computer can't be cleared: %s", exc)
            raise DashboardError(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"The record couldn’t be cleared: {exc}"
            ) from exc
        return self.left()

    def folders(self) -> dict[str, object]:
        if not hasattr(self.store, "folders"):
            return {"ok": True, "folders": []}
        return {"ok": True, "folders": self.store.folders()}

    def change_folder(self, payload: dict[str, object]) -> dict[str, object]:
        """Make, rename, give a rule to or delete a folder; the folders as they now are."""

        action = str(payload.get("action") or "")
        folder_id = _optional_id(payload.get("id"))
        try:
            made = None
            moved = 0
            held: list[int] = []
            if action == "create":
                ids = payload.get("move") or []
                ids = [int(i) for i in ids] if isinstance(ids, list) else []
                # "New folder…" from an item: file it there. Checked first, so a folder isn't
                # made for items that are gone.
                if missing := [i for i in dict.fromkeys(ids) if self.store.get(i) is None]:
                    raise ValueError(f"No item {', '.join(map(str, missing))} in History")
                made = self.store.create_folder(payload.get("name"), payload.get("rule") or "")
                if ids:
                    moved = self.store.move_to_folder(ids, int(made["id"]))
            elif action == "update" and folder_id is not None:
                made = self.store.update_folder(
                    folder_id, name=payload.get("name"), rule=payload.get("rule")
                )
            elif action == "delete" and folder_id is not None:
                # What was in it, for the window to put back with it (⌘Z): "restore" then.
                held = self.store.in_folder(folder_id)
                moved = self.store.delete_folder(folder_id)
            elif action == "restore" and folder_id is not None:
                ids = payload.get("move") or []
                made = self.store.restore_folder(
                    folder_id, payload.get("name"), payload.get("rule") or "", ids
                )
            else:
                raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unknown action: {action}")
        except (ValueError, TypeError) as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        return {**self.folders(), "folder": made, "moved": moved, "held": held}

    def move_to_folder(self, payload: dict[str, object]) -> dict[str, object]:
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 500:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Choose what to move")
        try:
            moved = self.store.move_to_folder(
                [int(i) for i in ids], _optional_id(payload.get("folder_id"))
            )
        except (ValueError, TypeError) as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        return {**self.folders(), "moved": moved}

    def set_title(self, transcript_id: int, title: str) -> dict[str, object]:
        """Name a meeting or voice note; a meeting not in a folder yet is filed by the rules."""

        item = self.get(transcript_id)
        if item["mode"] not in {"meeting", "note"}:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Only meetings and notes have titles")
        clean = " ".join(title.split())
        if len(clean) > 120:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "A title is at most 120 characters")
        self.store.update_metadata(
            transcript_id, {"title": clean} if clean else {}, drop=() if clean else ("title",)
        )
        if hasattr(self.store, "apply_folder_rules"):
            self.store.apply_folder_rules(transcript_id)
        return self.get(transcript_id)

    def destinations(self) -> dict[str, object]:
        """The send-to destinations, without their secrets: where each sends, and whether
        it sends by itself after a write-up."""

        from . import destinations

        return {"ok": True, "destinations": [d.public() for d in destinations.load()]}

    def change_destination(self, payload: dict[str, object]) -> dict[str, object]:
        from . import destinations

        action = str(payload.get("action") or "save")
        destination_id = str(payload.get("id") or "")
        try:
            made = None
            if action == "save":
                fields = {
                    key: payload[key]
                    for key in (
                        "id",
                        "kind",
                        "name",
                        "url",
                        "token",
                        "parent_kind",
                        "parent_id",
                        "title_property",
                    )
                    if key in payload
                }
                made = destinations.save(fields)
            elif action == "auto":
                made = destinations.set_auto(
                    destination_id, payload.get("on") is True, payload.get("parts")
                )
            elif action == "delete":
                destinations.delete(destination_id)
            else:
                raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unknown action: {action}")
        except destinations.DestinationError as exc:
            body = {"fields": {exc.field: str(exc)} if exc.field else {}}
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc), body) from exc
        return {**self.destinations(), "destination": made.public() if made else None}

    def send(self, transcript_id: int, payload: dict[str, object]) -> dict[str, object]:
        """Show what would be sent (preview), or send it. A failed send is a 502 that says why,
        for the page to offer Retry."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This needs the Talkies service")
        parts = payload.get("parts")
        request = {
            "command": "send_preview" if payload.get("preview") else "send_to",
            "transcript_id": transcript_id,
            "destination": str(payload.get("destination") or ""),
            "parts": [str(part) for part in parts] if isinstance(parts, list) else [],
            "fingerprint": str(payload.get("fingerprint") or ""),
            **({"paper": payload["paper"]} if isinstance(payload.get("paper"), dict) else {}),
        }
        response = self.target.handle(request)
        if not isinstance(response, dict) or not response.get("ok"):
            error = str(response.get("error") if isinstance(response, dict) else "") or "Not sent"
            if isinstance(response, dict) and response.get("retry"):
                raise DashboardError(HTTPStatus.BAD_GATEWAY, error, {"retry": True})
            if isinstance(response, dict) and response.get("changed"):
                raise DashboardError(HTTPStatus.CONFLICT, error, {"changed": True})
            raise DashboardError(HTTPStatus.BAD_REQUEST, error)
        if not payload.get("preview"):
            response = {**response, "item": self.get(transcript_id)}
        return response

    def crm_link(self, transcript_id: int, payload: dict[str, object]) -> dict[str, object]:
        """The IDs a meeting has in the user's CRM, all of them at once; the item with them."""

        crm = payload.get("crm")
        self.command({"command": "crm_link", "transcript_id": transcript_id, "crm": crm})
        return {"ok": True, "item": self.get(transcript_id)}

    def templates(self) -> dict[str, object]:
        from .templates import all_templates

        return {"ok": True, "templates": [t.as_dict() for t in all_templates()]}

    def change_template(self, payload: dict[str, object]) -> dict[str, object]:
        """Settings' write-up templates: add or save, duplicate, delete. The answer is the
        list as it now is, with the template made or changed."""

        from . import templates

        action = str(payload.get("action") or "save")
        template_id = str(payload.get("id") or "")
        try:
            made = None
            if action in {"save", "restore"}:
                made = templates.save(
                    template_id=template_id or None,
                    restore=action == "restore",
                    name=payload.get("name"),
                    instructions=payload.get("instructions"),
                    sections=payload.get("sections"),
                )
            elif action == "duplicate":
                made = templates.duplicate(template_id)
            elif action == "delete":
                templates.delete(template_id)
            else:
                raise DashboardError(HTTPStatus.BAD_REQUEST, f"Unknown action: {action}")
        except templates.TemplateError as exc:
            body = {"ok": False, "error": exc.message, "fields": exc.fields}
            raise DashboardError(HTTPStatus.BAD_REQUEST, exc.message, body) from exc
        return {**self.templates(), "template": made.as_dict() if made else None}

    def hotkey(self) -> dict[str, object]:
        if not hasattr(self.target, "hotkey_info"):
            return {
                "binding": None,
                "available": False,
                "recommendation": "Capture your Copilot key",
                "recommendation_reason": ("Start the Talkies daemon to detect a physical key."),
            }
        return dict(self.target.hotkey_info())

    def capture_hotkey(self) -> dict[str, object]:
        if not hasattr(self.target, "start_hotkey_capture"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Hotkey capture is unavailable")
        try:
            return dict(self.target.start_hotkey_capture())
        except RuntimeError as exc:
            raise DashboardError(HTTPStatus.CONFLICT, str(exc)) from exc

    def hotkey_capture_status(self) -> dict[str, object]:
        if not hasattr(self.target, "hotkey_capture_status"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Hotkey capture is unavailable")
        return dict(self.target.hotkey_capture_status())

    def update_hotkey(self, binding: str) -> dict[str, object]:
        if not hasattr(self.target, "set_hotkey"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Hotkey editing is unavailable")
        try:
            self.target.set_hotkey(binding)
        except (ValueError, RuntimeError) as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        return self.hotkey()

    def command(self, request: dict[str, object]) -> dict[str, object]:
        """Run a daemon request for the Meeting page; its error becomes a 400."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This requires the Talkies service")
        response = self.target.handle(request)
        if not isinstance(response, dict):
            raise DashboardError(HTTPStatus.INTERNAL_SERVER_ERROR, "Invalid response")
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error") or "Failed"))
        return response

    def window_command(self, path: str) -> dict[str, object]:
        """One of WINDOW_COMMANDS. The dictation's Stop and Cancel end only a dictation: the
        window may not have heard yet that a meeting is being recorded since."""

        if path in {"/api/dictation/stop", "/api/dictation/cancel"}:
            status = self.service_status()
            if status.get("state") != "recording" or status.get("mode") != "dictation":
                raise DashboardError(HTTPStatus.BAD_REQUEST, "No dictation is being recorded")
        return self.command({**WINDOW_COMMANDS[path], "source": "dashboard"})

    def meeting_stop(self) -> dict[str, object]:
        """The Meeting page's Stop: the recording under way by its name, but no dictation or note,
        which have a Stop of their own. The page may not have heard yet that its meeting has
        ended, and that one of those is being recorded since."""

        status = self.service_status()
        if status.get("state") != "recording" or status.get("mode") in {"dictation", "note"}:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "No meeting is being recorded")
        name = status.get("recording_id")
        return {"command": "stop", **({"recording": name} if name else {})}

    def find(self, typed: str, ids: list[int]) -> dict[str, object]:
        """What the palette finds among the recordings (finding.py)."""

        if not hasattr(self.store, "search"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Store search is unavailable")
        return finding.by_id(self.store, ids) if ids else finding.find(self.store, typed)

    def repaste(self, transcript_id: int, what: str = "text") -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Paste requires the Talkies service")
        response = self.target.handle(
            {"command": "paste_transcript", "transcript_id": transcript_id, "what": what}
        )
        if not isinstance(response, dict):
            raise DashboardError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Paste command returned invalid data",
            )
        if not response.get("ok"):
            raise DashboardError(
                HTTPStatus.BAD_REQUEST,
                str(response.get("error", "Paste command failed")),
            )
        return response

    def retry(
        self, command: str, transcript_id: int, payload: dict[str, object]
    ) -> dict[str, object]:
        """Transcribe a recording again (``command`` retry_transcript), or put back the text from
        before that (put_back_transcript); the item as it is then."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Retry requires the Talkies service")
        request: dict[str, object] = {"command": command, "transcript_id": transcript_id}
        if command == "retry_transcript":
            for key in ("model", "mode", "sends_to"):
                if payload.get(key):
                    request[key] = str(payload[key])
        if payload.get("shown"):
            request["shown"] = str(payload["shown"])
        for key in ("replace_corrected", "as_spoken"):
            if payload.get(key) is True:
                request[key] = True
        if command == "put_back_transcript" and payload.get("version"):
            request["version"] = str(payload["version"])
        before = self._before(transcript_id)
        response = self.target.handle(request)
        if not isinstance(response, dict):
            raise DashboardError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Retry command returned invalid data",
            )
        if not response.get("ok"):
            raise DashboardError(
                HTTPStatus.CONFLICT,
                str(response.get("error", "Retry failed")),
            )
        item = self.get(transcript_id)
        if (
            before is not None
            and before["mode"] != "meeting"
            and (before["status"] != "failed" or earlier_text.delivery_failed(before))
        ):
            # A meeting's lines, voices and names hang together (earlier_text.py): none is kept.
            item = self._with_way_back(before, item)
        if response.get("note_error"):
            item["note_error"] = str(response["note_error"])
        for key in ("unchanged", "as_spoken"):  # why nothing changed, and what else there is
            if response.get(key):
                item[key] = response[key]
        return item

    def update_replacement(self, phrase: str, replacement: str | None) -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(
                HTTPStatus.NOT_IMPLEMENTED, "Dictionary editing requires the service"
            )
        response = self.target.handle(
            {
                "command": "remove_replacement" if replacement is None else "set_replacement",
                "phrase": phrase,
                "replacement": replacement,
            }
        )
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def set_style(self, category: str, style: str) -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        response = self.target.handle(
            {"command": "set_style", "category": category, "style": style}
        )
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def set_app_style(self, app: str, style: str | None) -> dict[str, object]:
        """One app's own style, or None: like the other apps of its kind."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        response = self.target.handle({"command": "set_app_style", "app": app, "style": style})
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def _shadow_stats(self) -> dict[str, object] | None:
        """This week's shadow counts, for the line under Settings' switch; None without a store
        that keeps them."""

        if not hasattr(self.store, "shadow_counts"):
            return None
        return {"days": shadow.STATS_DAYS, **shadow.stats(self.store)}

    def set_option(self, key: str, value: object) -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        response = self.target.handle({"command": "set_option", "key": key, "value": value})
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        # Saved now, used once the recording under way ends: the window says so.
        return {**self.settings(), "pending": bool(response.get("pending"))}

    def set_background(self, background: str) -> dict[str, object]:
        """The window's background (Settings, General): saved to config.toml, and to the running
        service's config so the next page load shows it."""

        from .config import BACKGROUNDS, WindowConfig, save_background

        config = getattr(self.target, "config", None)
        if config is None:
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        if background not in BACKGROUNDS:
            raise DashboardError(HTTPStatus.BAD_REQUEST, f"Not a background: {background}")
        save_background(background)
        window = getattr(config, "window", None)
        if window is None:
            window = WindowConfig()
            try:
                config.window = window
            except AttributeError:
                return self.settings()
        window.background = background
        return self.settings()

    def update_transform(self, app: str, instruction: str | None) -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        response = self.target.handle(
            {
                "command": "remove_transform" if instruction is None else "set_transform",
                "app": app,
                "instruction": instruction,
            }
        )
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def update_named_transform(self, payload: dict[str, object]) -> dict[str, object]:
        """Add, change, rename or (no instruction) remove a transform; the settings after."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Settings require the service")
        instruction = payload.get("instruction")
        request: dict[str, object] = {
            "command": "remove_named_transform" if instruction is None else "set_named_transform",
            "name": str(payload.get("name") or ""),
        }
        if instruction is not None:
            request.update(
                instruction=str(instruction),
                key=str(payload.get("key") or ""),
                previous=str(payload.get("previous") or ""),
                adding=bool(payload.get("adding")),
            )
        response = self.target.handle(request)
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def change_mode(self, payload: dict[str, object]) -> dict[str, object]:
        """Add, change, rename or (no fields) remove a mode, or a dictionary (no entries); the
        modes as they then are."""

        if "dictionary" in payload:
            removing = "entries" in payload and payload["entries"] is None
            changed = self.service_call(
                {
                    "command": "remove_dictionary" if removing else "set_dictionary",
                    "name": payload.get("dictionary"),
                    "entries": payload.get("entries"),
                    "previous": str(payload.get("previous") or ""),
                    "adding": bool(payload.get("adding")),
                    "was": payload.get("was"),
                }
            )
            # With the shared file it was the list for, if that ended (shared_words.py).
            ended = {"unshared": changed["unshared"]} if "unshared" in changed else {}
            return {**self.command({"command": "modes"}), **ended}
        fields = payload.get("fields")
        kind_change = "add_kind" in payload or "remove_kind" in payload
        request: dict[str, object] = {
            "command": "remove_mode" if fields is None and not kind_change else "set_mode",
            "name": str(payload.get("name") or ""),
        }
        if fields is not None or kind_change:
            request.update(
                fields=fields if fields is not None else {},
                previous=str(payload.get("previous") or ""),
                adding=bool(payload.get("adding")),
            )
        if kind_change:
            request.update(add_kind=payload.get("add_kind"), remove_kind=payload.get("remove_kind"))
        self.service_call(request)
        return self.command({"command": "modes"})

    def transform(self, transcript_id: int, action: str) -> dict[str, object]:
        """Put a rewritten dictation back as said, or rewrite it again; the row as it is now."""

        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "This requires the Talkies service")
        before = self._before(transcript_id)
        response = self.target.handle(
            {"command": "transform_transcript", "transcript_id": transcript_id, "action": action}
        )
        if not isinstance(response, dict):
            raise DashboardError(HTTPStatus.INTERNAL_SERVER_ERROR, "Invalid response")
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.CONFLICT, str(response.get("error") or "Failed"))
        return self._with_way_back(before, self.get(transcript_id))

    def update_snippet(
        self, trigger: str, expansion: str | None, *, only_new: bool = False
    ) -> dict[str, object]:
        if not hasattr(self.target, "handle"):
            raise DashboardError(HTTPStatus.NOT_IMPLEMENTED, "Snippets require the service")
        response = self.target.handle(
            {
                "command": "remove_snippet" if expansion is None else "set_snippet",
                "trigger": trigger,
                "expansion": expansion,
                **({"only_new": True} if only_new else {}),
            }
        )
        if not response.get("ok"):
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(response.get("error")))
        return self.settings()

    def audio_path(self, transcript_id: int) -> Path:
        item = self.get(transcript_id)
        value = item.get("audio_path")
        if not value:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript has no retained audio")
        path = Path(str(value)).expanduser()
        if not path.is_file():
            raise DashboardError(HTTPStatus.NOT_FOUND, "Audio file is unavailable")
        return path


class _DashboardServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        context: _DashboardContext,
        token: str,
    ):
        super().__init__(server_address, handler)
        self.context = context
        self.token = token

    def handle_error(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        # A window that closed or reloaded mid-request (as on every restart) isn't an error:
        # don't print a traceback for each request it had in flight.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


class _DashboardRequestHandler(BaseHTTPRequestHandler):
    server: _DashboardServer

    def do_GET(self) -> None:
        try:
            self._require_local_host()
            parsed = urlparse(self.path)
            if parsed.path == "/api/health":
                self._health(parse_qs(parsed.query))
                return
            if parsed.path.startswith("/api/"):
                self._require_token()
                self._handle_api_get(parsed.path, parse_qs(parsed.query))
                return
            self._serve_static(parsed.path)
        except DashboardError as exc:
            self._send_error(exc)
        except Exception as exc:
            self._send_json(
                {"ok": False, "error": in_words(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR
            )

    def do_PATCH(self) -> None:
        try:
            self._require_local_write()
            transcript_id = self._transcript_id(self.path)
            payload = self._read_json()
            text = str(payload.get("text", ""))
            before = str(self.server.context.get(transcript_id).get("text") or "")
            item = self.server.context.update_text(
                transcript_id, text, shown=str(payload.get("shown") or "")
            )
            learned = self.server.context.learned(transcript_id, before, text)
            self._send_json({"ok": True, "item": item, "learned": learned})
        except DashboardError as exc:
            self._send_error(exc)
        except Exception as exc:
            self._send_json(
                {"ok": False, "error": in_words(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR
            )

    def do_POST(self) -> None:
        try:
            self._require_local_write()
            parsed = urlparse(self.path)
            if parsed.path in {"/api/meeting/redact/preview", "/api/meeting/redact"}:
                payload = self._read_json()
                response = self.server.context.service_call(
                    {
                        **payload,
                        "command": "redact_preview"
                        if parsed.path.endswith("/preview")
                        else "redact_transcript",
                    }
                )
                if response.get("ok") and response.get("redacted"):
                    response["item"] = self.server.context.get(int(payload.get("id") or 0))
                self._send_json(response)
                return
            if parsed.path == "/api/shutdown":
                self._send_json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if parsed.path == "/api/hotkey/capture":
                self._send_json({"ok": True, "capture": self.server.context.capture_hotkey()})
                return
            if parsed.path == "/api/pill/reset":
                # Settings, Where the pill sits: back to the default place.
                self._send_json(self.server.context.service_call({"command": "reset_pill"}))
                return
            if parsed.path in {f"/api/update/{step}" for step in UPDATE_STEPS}:
                # Settings, General. "check" and "download" are the clicks that reach GitHub.
                step = parsed.path.rsplit("/", 1)[1]
                self._send_json(self.server.context.service_call({"command": f"update_{step}"}))
                return
            if parsed.path == "/api/model/download":
                # Home's Download button: the one time Talkies fetches anything for speech.
                # Settings, Meetings asks for the model chosen for meetings ("for": "meetings")
                # and the one that finds lines by meaning ("for": "meaning").
                payload = self._read_json() if self._has_body() else {}
                request = {"command": "download_model"}
                if payload.get("for") in {"meetings", "meaning"}:
                    request["for"] = payload["for"]
                self._send_json(self.server.context.service_call(request))
                return
            if parsed.path in {"/api/files", "/api/files/cancel"}:
                # History's "Transcribe a file": {"name", "bytes"} announces one, which PUT
                # /api/files/<id> then sends; {"id"} stops one, or takes it off the list.
                payload = self._read_json()
                jobs = self.server.context.files()
                try:
                    if parsed.path == "/api/files":
                        self._send_json(jobs.add(payload.get("name"), payload.get("bytes")))
                    else:
                        self._send_json(jobs.cancel(str(payload.get("id", ""))))
                except files.FileError as exc:
                    raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
                return
            if parsed.path == "/api/replacements":
                payload = self._read_json()
                phrase = str(payload.get("phrase", ""))
                replacement = payload.get("replacement")
                if replacement is not None:
                    replacement = str(replacement)
                settings = self.server.context.update_replacement(phrase, replacement)
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/styles":
                payload = self._read_json()
                style = payload.get("style")
                if "app" in payload:
                    settings = self.server.context.set_app_style(
                        str(payload["app"]), None if style is None else str(style)
                    )
                else:
                    settings = self.server.context.set_style(
                        str(payload.get("category", "")), str(style or "")
                    )
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/options":
                payload = self._read_json()
                settings = self.server.context.set_option(
                    str(payload.get("key", "")), payload.get("value")
                )
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/calendar/allow":
                self._read_json()
                self._send_json(self.server.context.service_call({"command": "calendar_allow"}))
                return
            if parsed.path == "/api/appearance":
                payload = self._read_json()
                settings = self.server.context.set_background(str(payload.get("background", "")))
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/snippets":
                payload = self._read_json()
                expansion = payload.get("expansion")
                settings = self.server.context.update_snippet(
                    str(payload.get("trigger", "")),
                    None if expansion is None else str(expansion),
                    only_new=payload.get("only_new") is True,
                )
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/templates":
                self._send_json(self.server.context.change_template(self._read_json()))
                return
            if parsed.path == "/api/left":
                # The page's Clear the record, the only way to (outbound.clear).
                self._send_json(self.server.context.change_left(self._read_json()))
                return
            if parsed.path == "/api/undo":
                item = self.server.context.take_back(str(self._read_json().get("key") or ""))
                self._send_json({"ok": True, "item": item})
                return
            if parsed.path == "/api/folders":
                # A deleted folder comes back with all that was in it, however much that was.
                self._send_json(
                    self.server.context.change_folder(self._read_json(MAX_FOLDER_BYTES))
                )
                return
            if parsed.path == "/api/import":
                self._send_json(
                    self.server.context.import_from(self._read_json(MAX_IMPORT_BODY_BYTES))
                )
                return
            if parsed.path == "/api/destinations":
                self._send_json(self.server.context.change_destination(self._read_json()))
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith("/send"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/send"))
                self._send_json(self.server.context.send(transcript_id, self._read_json()))
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith("/crm"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/crm"))
                self._send_json(self.server.context.crm_link(transcript_id, self._read_json()))
                return
            if parsed.path == "/api/folders/move":
                self._send_json(self.server.context.move_to_folder(self._read_json()))
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith("/title"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/title"))
                title = str(self._read_json().get("title") or "")
                item = self.server.context.set_title(transcript_id, title)
                self._send_json({"ok": True, "item": item})
                return
            if parsed.path == "/api/transforms":
                payload = self._read_json()
                instruction = payload.get("instruction")
                settings = self.server.context.update_transform(
                    str(payload.get("app", "")),
                    None if instruction is None else str(instruction),
                )
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path == "/api/named-transforms":
                settings = self.server.context.update_named_transform(self._read_json())
                self._send_json({"ok": True, "settings": settings})
                return
            if parsed.path in window_home.WRITES:
                command, fields = window_home.WRITES[parsed.path]
                most = window_home.LIMITS.get(parsed.path, MAX_BODY_BYTES)
                payload = self._read_json(most) if self._has_body() else {}
                request = {"command": command, **{k: payload[k] for k in fields if k in payload}}
                self._send_json(self.server.context.command(request))
                return
            if parsed.path == "/api/modes/preview":
                payload = self._read_json(8000)
                self._send_json(
                    self.server.context.command(
                        {"command": "preview_modes", "example": payload.get("example")}
                    )
                )
                return
            if parsed.path == "/api/modes":
                self._send_json(self.server.context.change_mode(self._read_json()))
                return
            if parsed.path == "/api/modes/next":
                name = str(self._read_json().get("name") or "")
                self.server.context.service_call({"command": "pick_mode", "name": name})
                self._send_json(self.server.context.command({"command": "modes"}))
                return
            if parsed.path in WINDOW_COMMANDS:
                self._send_json(self.server.context.window_command(parsed.path))
                return
            if parsed.path in READ_COMMANDS:
                payload = self._read_json()
                request = {"command": READ_COMMANDS[parsed.path], "source": "window"}
                for key in ("transcript_id", "text", "sample"):
                    if payload.get(key) is not None:
                        request[key] = payload[key]
                self._send_json(self.server.context.command(request))
                return
            if parsed.path in MEETING_COMMANDS:
                payload = self._read_json(
                    MAX_NOTES_BODY_BYTES if parsed.path == "/api/meeting/notes" else MAX_BODY_BYTES
                )
                request = {"command": MEETING_COMMANDS[parsed.path]}
                for key in (
                    "action",
                    "token",
                    "text",
                    "assistant",
                    "preset",
                    "minutes",
                    "template",
                    "transcript_id",
                    "private",
                    "started_at",
                    "question",
                    "preview",
                    "voice",
                    "name",
                    "consent",
                    "index",
                    "start",
                    "end",
                    "ago",
                    "replace",
                    "folder",
                ):
                    if payload.get(key) is not None:
                        request[key] = payload[key]
                if parsed.path == "/api/meeting/stop":
                    request = self.server.context.meeting_stop()
                self._send_json(self.server.context.command(request))
                return
            for end, command in RETRY_COMMANDS.items():
                if parsed.path.endswith(end):
                    transcript_id = self._transcript_id(parsed.path.removesuffix(end))
                    payload = self._read_json() if self._has_body() else {}
                    item = self.server.context.retry(command, transcript_id, payload)
                    self._send_json({"ok": True, "item": item})
                    return
            if parsed.path.endswith("/transform"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/transform"))
                action = str(self._read_json().get("action") or "")
                item = self.server.context.transform(transcript_id, action)
                self._send_json({"ok": True, "item": item})
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith("/shape"):
                # A voice note another way (shapes.py): written or, where it is kept, given.
                transcript_id = self._transcript_id(parsed.path.removesuffix("/shape"))
                payload = self._read_json()
                request = {
                    "command": SHAPE_STEPS.get(str(payload.get("do") or ""), "shape_note"),
                    "transcript_id": transcript_id,
                    **{
                        k: payload[k]
                        for k in ("shape", "sends_to", "shown", "again")
                        if k in payload
                    },
                }
                response = self.server.context.service_call(request)
                self._send_json({**response, "item": self.server.context.get(transcript_id)})
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith(
                "/meeting-review"
            ):
                number = self._transcript_id(parsed.path.removesuffix("/meeting-review"))
                self._send_json(self.server.context.meeting_review(number, self._read_json()))
                return
            if parsed.path.endswith("/compare"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/compare"))
                model = str(self._read_json().get("model") or "")
                self._send_json(
                    self.server.context.service_call(
                        {
                            "command": "compare_transcript",
                            "transcript_id": transcript_id,
                            "model": model,
                        }
                    )
                )
                return
            if parsed.path == "/api/project-names":
                # An answer about a folder, a word left as said, or the names read so far deleted.
                payload = self._read_json()
                request = {
                    key: payload[key]
                    for key in ("do", "folder", "rule", "heard", "written")
                    if payload.get(key) is not None
                }
                self._send_json(self.server.context.project_names(request))
                return
            if parsed.path == "/api/recording-folders":
                # A folder to bring recordings in from: looked at, chosen, left or tried again.
                payload = self._read_json()
                if payload.get("action") not in {"look", "choose", "check"}:
                    raise DashboardError(HTTPStatus.BAD_REQUEST, "Choose look, choose or check")
                request = {key: payload.get(key) for key in ("action", "folder", "rule", "back")}
                self._send_json(
                    self.server.context.service_call({**request, "command": "recording_inbox"})
                )
                return
            if parsed.path == "/api/misspelled":
                # A name of the list answered: added with the forms ticked, or turned down.
                payload = self._read_json()
                request = {
                    key: payload[key]
                    for key in ("do", "offered", "name", "forms")
                    if key in payload
                }
                context = self.server.context
                answer = context.service_call({**request, "command": "misspelled"})
                self._send_json({**answer, "settings": context.settings()})
                return
            if parsed.path == "/api/learned/dismiss":
                # A suggestion from a fix made in another app, answered: added, not now, or never
                # ("again" takes every never back).
                payload = self._read_json()
                self._send_json(
                    self.server.context.service_call(
                        {
                            "command": "dismiss_learned",
                            "heard": str(payload.get("heard") or ""),
                            "written": str(payload.get("written") or ""),
                            "lists": payload.get("lists"),
                            "never": payload.get("never") is True,
                            "again": payload.get("again") is True,
                        }
                    )
                )
                return
            if parsed.path == "/api/people/forget-own":
                self._read_json()
                self._send_json(self.server.context.service_call({"command": "forget_own_voice"}))
                return
            if parsed.path == "/api/people/forget":
                name = str(self._read_json().get("name") or "")
                self._send_json(
                    self.server.context.service_call({"command": "forget_person", "name": name})
                )
                return
            if parsed.path.endswith("/voices"):
                # Name a voice in a meeting ({"voice": "them-2", "name": "Priya"}), or tell the
                # voices apart again ({"again": true}).
                transcript_id = self._transcript_id(parsed.path.removesuffix("/voices"))
                payload = self._read_json()
                request: dict[str, object] = (
                    {"command": "separate_voices", "transcript_id": transcript_id}
                    if payload.get("again")
                    else {
                        "command": "name_voice",
                        "transcript_id": transcript_id,
                        "voice": str(payload.get("voice") or ""),
                        "name": str(payload.get("name") or ""),
                    }
                )
                response = self.server.context.service_call(request)
                if response.get("ok"):
                    response["item"] = self.server.context.get(transcript_id)
                self._send_json(response)
                return
            if parsed.path.endswith("/paste"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/paste"))
                what = self._read_json().get("what") if self._has_body() else None
                result = self.server.context.repaste(
                    transcript_id,
                    str(what)
                    if what in {"notes", "mine", "shadow", "looked"}
                    or str(what).startswith("shape:")
                    else "text",
                )
                self._send_json({"ok": True, "result": result})
                return
            if parsed.path.startswith("/api/transcripts/") and parsed.path.endswith("/delete"):
                # Delete permanently: only a discarded item, after the window's confirm step.
                transcript_id = self._transcript_id(parsed.path.removesuffix("/delete"))
                self._send_json(
                    self.server.context.service_call(
                        {"command": "delete_permanently", "transcript_id": transcript_id}
                    )
                )
                return
            if parsed.path.endswith("/status"):
                transcript_id = self._transcript_id(parsed.path.removesuffix("/status"))
                payload = self._read_json()
                item = self.server.context.set_status(transcript_id, str(payload.get("status", "")))
                self._send_json({"ok": True, "item": item})
                return
            raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")
        except DashboardError as exc:
            self._send_error(exc)
        except Exception as exc:
            self._send_json(
                {"ok": False, "error": in_words(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR
            )

    def do_PUT(self) -> None:
        try:
            path = urlparse(self.path).path
            if path.startswith("/api/files/"):
                self._require_local_write("application/octet-stream")
                self._receive_file(path.removeprefix("/api/files/"))
                return
            self._require_local_write()
            if path != "/api/hotkey":
                raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")
            binding = self._read_json().get("binding")
            if not isinstance(binding, str):
                raise DashboardError(HTTPStatus.BAD_REQUEST, "Binding must be a string")
            self._send_json({"ok": True, "hotkey": self.server.context.update_hotkey(binding)})
        except DashboardError as exc:
            self._send_error(exc)
        except Exception as exc:
            self._send_json(
                {"ok": False, "error": in_words(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR
            )

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def end_headers(self) -> None:
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    def _receive_file(self, key: str) -> None:
        """An audio or video file, announced with POST /api/files, as the request's body: the
        one request that may be larger than MAX_BODY_BYTES. It must be as long as was announced
        (files.MAX_BYTES at most), and goes to the disk a block at a time."""

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError as exc:
            raise DashboardError(HTTPStatus.LENGTH_REQUIRED, "How long is the file?") from exc
        # A window that is closed half way, or stops sending, doesn't keep this open for good.
        self.connection.settimeout(files.STALL_SECONDS)
        try:
            self._send_json(self.server.context.files().receive(key, self.rfile, length))
        except files.FileError as exc:
            self.close_connection = True  # the rest of the body is still to come
            raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc

    def _require_local_write(self, content_type: str = "application/json") -> None:
        """A write comes from the dashboard's own page: the key, the page's own origin (a
        browser always sends it on a write), and a JSON body (or a file's bytes), which no plain
        HTML form can send. The last two refuse even a process that has the key but forgot the
        header."""

        host = self._require_local_host()
        self._require_token()
        origin = self.headers.get("Origin")
        if not origin or not _origin_matches_host(origin, host):
            raise DashboardError(HTTPStatus.FORBIDDEN, "Writes require a same-origin request")
        sent = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if sent != content_type:
            raise DashboardError(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"Writes must be sent as {content_type}"
            )

    def _require_local_host(self) -> str:
        host = self.headers.get("Host", "")
        if not _is_local_host(host, self.server.server_address[1]):
            raise DashboardError(HTTPStatus.FORBIDDEN, "Requests require a localhost host")
        return host

    def _token_state(self) -> str:
        """ "valid", "missing" or "wrong": the request's key against this launch's."""

        given = self.headers.get(TOKEN_HEADER)
        if not given:
            return "missing"
        # Constant time: the answer's timing must not tell how much of a guess was right.
        if hmac.compare_digest(given.encode("utf-8"), self.server.token.encode("utf-8")):
            return "valid"
        return "wrong"

    def _require_token(self) -> None:
        state = self._token_state()
        if state != "valid":
            raise _TokenRefused(state)

    def _health(self, query: dict[str, list[str]]) -> None:
        """Whether Talkies answers here, for the windows' check before they load the page.
        Without the key it says nothing private: only that it is up, its build, and, for the
        nonce a window sends, an HMAC of it under the key. A program that took Talkies' port
        can't make that proof, so a window that reads the key shows only Talkies' own page.
        With the key (the page's own poll) it adds the service's state."""

        body: dict[str, object] = {"ok": True, "build": WEB_BUILD}
        nonce = _first(query, "nonce") or ""
        if nonce:
            if len(nonce) > 256:
                raise DashboardError(HTTPStatus.BAD_REQUEST, "The nonce is too long")
            port = self.server.server_address[1]
            body["proof"] = health_proof(self.server.token, nonce, port)
        state = self._token_state()
        if state == "wrong":
            raise _TokenRefused(state)
        if state == "valid":
            body["service"] = self.server.context.service_status()
        self._send_json(body)

    def _handle_api_get(self, path: str, query: dict[str, list[str]]) -> None:
        context = self.server.context
        if path in window_home.READS:
            asked = {
                key: _first(query, key)
                for key in ("first", "days", "year", "query", "id")
                if key in query
            }
            self._send_json(context.command({"command": window_home.READS[path], **asked}))
            return
        if path == "/api/proofs":
            # Where the lines of these meetings' write-ups were said: ?ids=12,15 (proof.js).
            ids = [int(one) for one in (_first(query, "ids") or "").split(",") if one.isdigit()]
            self._send_json(context.command({"command": "proofs", "ids": ids}))
            return
        if path == "/api/notes-model":
            self._send_json(self.server.context.command({"command": "notes_model"}))
            return
        if path == "/api/modes":
            self._send_json(context.command({"command": "modes"}))
            return
        if path == "/api/templates":
            self._send_json(context.templates())
            return
        if path == "/api/folders":
            self._send_json(context.folders())
            return
        if path == "/api/import":
            # Which apps' folders are here, by name: asked for when Move from another app is
            # opened, never as Settings loads.
            self._send_json(context.service_call({"command": "import"}))
            return
        if path == "/api/destinations":
            self._send_json(context.destinations())
            return
        if path == "/api/left":
            # What left this computer (outbound.py): ?summary=1 for Home's and Settings' line,
            # ?who=Slack for one place, ?before=<row> for the next page.
            before = _bounded_int(
                _first(query, "before") or "0", default=0, lower=0, upper=2**63 - 1
            )
            who = (_first(query, "who") or "")[:200]
            self._send_json(
                context.left(who=who, before=before, summary=bool(_first(query, "summary")))
            )
            return
        if path == "/api/live":
            live = context.command({"command": "live_transcript", "include_partial": True})
            if live.get("mode") == "meeting":
                live = {
                    **live,
                    **meeting_time.for_window(live.get("started_at"), context.meeting_timezone),
                }
            self._send_json(live)
            return
        if path == "/api/meeting/chat":
            # A meeting's chat, and who would answer: ?transcript_id=12, or ?started_at=<the
            # recording's start> for the meeting being recorded.
            request: dict[str, object] = {"command": "chat_thread"}
            meeting = _first(query, "transcript_id") or ""
            if meeting:
                if not meeting.isdigit():
                    raise DashboardError(HTTPStatus.BAD_REQUEST, "Not a meeting")
                request["transcript_id"] = int(meeting)
            if _first(query, "started_at"):
                request["started_at"] = _first(query, "started_at")
            self._send_json(self.server.context.command(request))
            return
        if path == "/api/people":
            self._send_json(self.server.context.service_call({"command": "people"}))
            return
        if path == "/api/calendar":
            # Settings' Calendar group: the source, and whether it can be read now.
            self._send_json(context.service_call({"command": "calendar_status"}))
            return
        if path == "/api/project-names":
            # The folders whose projects' names may be read, and the one to ask about.
            self._send_json(context.project_names({}))
            return
        if path == "/api/recording-folders":
            # Settings: the folders recordings are brought in from, and what came of each.
            self._send_json(
                context.service_call({"command": "recording_inbox", "action": "folders"})
            )
            return
        if path == "/api/misspelled":
            # The names History shows in several spellings; asking is what starts a look for them.
            self._send_json(context.service_call({"command": "misspelled"}))
            return
        if path == "/api/update":
            # What the last check found: this asks the service, never GitHub.
            self._send_json(context.service_call({"command": "update_status"}))
            return
        if path == "/api/learned":
            # Dictionary entries suggested by fixes made where dictations were pasted.
            self._send_json(context.service_call({"command": "learned"}))
            return
        if path == "/api/models":
            self._send_json(context.service_call({"command": "models"}))
            return
        if path == "/api/speech":
            # Settings' Language, Speech model and Microphone pickers, listed afresh.
            self._send_json(context.service_call({"command": "speech_settings"}))
            return
        if path == "/api/history":
            limit = _bounded_int(_first(query, "limit") or "50", default=50, lower=1, upper=200)
            before_id = _bounded_int(
                _first(query, "before_id") or "0", default=0, lower=0, upper=2**63 - 1
            )
            body = context.history(
                limit=limit,
                query=_first(query, "query") or "",
                status=_first(query, "status") or "",
                recovery=_first(query, "recovery") or "",
                before_id=before_id or None,
                before_at=(_first(query, "before_at") or "")[:64],
                mode=_first(query, "mode") or "",
                folder=_first(query, "folder") or "",
                discarded=_first(query, "discarded") != "no",
            )
            self._send_json({"ok": True, **body})
            return
        if path == "/api/find":
            ids = [int(one) for one in (_first(query, "ids") or "").split(",") if one.isdecimal()]
            self._send_json({"ok": True, **context.find(_first(query, "query") or "", ids[:20])})
            return
        if path == "/api/stats":
            self._send_json({"ok": True, "stats": context.stats()})
            return
        if path == "/api/insights":
            days = _bounded_int(_first(query, "days") or "7", default=7, lower=0, upper=3660)
            self._send_json({"ok": True, "insights": context.insights(days)})
            return
        if path == "/api/settings":
            self._send_json({"ok": True, "settings": context.settings()})
            return
        if path == "/api/hotkey":
            self._send_json({"ok": True, "hotkey": context.hotkey()})
            return
        if path == "/api/hotkey/capture":
            self._send_json({"ok": True, "capture": context.hotkey_capture_status()})
            return
        if path == "/api/files":
            self._send_json(context.files().listing())
            return
        if path == "/api/shapes":
            self._send_json(context.service_call({"command": "note_shapes"}))
            return
        if path == "/api/sound-apps":
            self._send_json({"ok": True, "apps": app_icons.with_sound()})
            return
        if path == "/api/app-icon":
            picture = app_icons.icon(_first(query, "name") or "")
            if picture is None:  # nothing went wrong: the window draws a letter
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
            else:
                self._serve_audio(picture)  # a file as it is, of the type its name says
            return
        if path.startswith("/api/transcripts/") and path.endswith("/state"):
            key = self._transcript_id(path.removesuffix("/state"))
            self._send_json(context.history_state(key))
            return
        if path.startswith("/api/transcripts/") and path.endswith("/export"):
            # As a file to save: {"name", "text"}, not the file itself, as a link the browser
            # follows by itself couldn't carry the key.
            key = self._transcript_id(path.removesuffix("/export"))
            shape = _first(query, "shape") or ""
            self._send_json(context.export(key, _first(query, "format") or "txt", shape))
            return
        if path.startswith("/api/transcripts/") and path.endswith("/again"):
            key = self._transcript_id(path.removesuffix("/again"))
            self._send_json(
                context.service_call({"command": "again_choices", "transcript_id": key})
            )
            return
        if path.startswith("/api/transcripts/") and path.endswith("/written"):
            key = self._transcript_id(path.removesuffix("/written"))
            row = context.store.get(key)
            if row is None:
                raise DashboardError(HTTPStatus.NOT_FOUND, "Transcript not found")
            try:
                preview = written.preview(row)
            except ValueError as exc:
                raise DashboardError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
            self._send_json({"ok": True, "text": preview, "shown": earlier_text.shown(row)})
            return
        if path.startswith("/api/transcripts/") and path.endswith("/words"):
            key = self._transcript_id(path.removesuffix("/words"))
            self._send_json({"ok": True, "words": context.word_times(key)})
            return
        if path.startswith("/api/transcripts/") and path.endswith("/audio"):
            self._serve_audio(context.audio_path(self._transcript_id(path.removesuffix("/audio"))))
            return
        if path.startswith("/api/transcripts/"):
            self._send_json({"ok": True, "item": context.get(self._transcript_id(path))})
            return
        raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")

    def _serve_static(self, path: str) -> None:
        if path in {"", "/"}:
            path = "/index.html"
        clean_path = PurePosixPath(path.lstrip("/"))
        if ".." in clean_path.parts:
            raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")
        resource = WEB_ROOT.joinpath(*clean_path.parts)
        if not resource.is_file():
            raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")
        data = resource.read_bytes()
        mime_type = mimetypes.guess_type(clean_path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _serve_audio(self, path: Path) -> None:
        file_size = path.stat().st_size
        mime_type = mimetypes.guess_type(path.name)[0] or "audio/wav"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(file_size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with path.open("rb") as audio:
            while chunk := audio.read(64 * 1024):
                self.wfile.write(chunk)

    def _send_error(self, exc: DashboardError) -> None:
        payload: dict[str, object] = {**(exc.body or {}), "ok": False, "error": exc.message}
        if isinstance(exc, _TokenRefused):
            payload["auth"] = exc.state
        self._send_json(payload, status=exc.status)

    def _send_json(self, payload: dict[str, object], *, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _has_body(self) -> bool:
        try:
            return int(self.headers.get("Content-Length", "0")) > 0
        except ValueError:
            return False

    def _read_json(self, limit: int = MAX_BODY_BYTES) -> dict[str, object]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Invalid content length") from exc
        if length <= 0 or length > limit:
            # Read what was sent (up to the largest body any request may have) before
            # refusing: closing with it unread resets the connection, so the page saw a
            # network error, not this answer. A larger one is left unread and the
            # connection closed.
            if 0 < length <= MAX_NOTES_BODY_BYTES:
                self.rfile.read(length)
            else:
                self.close_connection = True
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Invalid request body")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Invalid JSON") from exc
        if not isinstance(payload, dict):
            raise DashboardError(HTTPStatus.BAD_REQUEST, "JSON body must be an object")
        return payload

    @staticmethod
    def _transcript_id(path: str) -> int:
        parts = [part for part in PurePosixPath(urlparse(path).path).parts if part != "/"]
        if len(parts) < 3 or parts[0] != "api" or parts[1] != "transcripts":
            raise DashboardError(HTTPStatus.NOT_FOUND, "Not found")
        try:
            return int(parts[2])
        except ValueError as exc:
            raise DashboardError(HTTPStatus.BAD_REQUEST, "Invalid transcript id") from exc


def _optional_id(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise DashboardError(HTTPStatus.BAD_REQUEST, "Not an id")
    try:
        return int(str(value))
    except ValueError as exc:
        raise DashboardError(HTTPStatus.BAD_REQUEST, "Not an id") from exc


def _first(query: dict[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values else None


def _left_title(row: dict[str, object]) -> str:
    """An item's name on the page of what left: a meeting's or note's title, else where it was
    dictated."""

    if row.get("mode") in {"meeting", "note"}:
        return meeting_title(row)
    kind = "Edit" if row.get("mode") == "command" else "Dictation"
    app = str(row.get("app_name") or "").strip()
    return f"{kind} in {app}" if app else kind


def _bounded_int(value: str, *, default: int, lower: int, upper: int) -> int:
    try:
        number = int(value)
    except ValueError:
        return default
    return max(lower, min(number, upper))


def _for_window(metadata: dict[str, object]) -> dict[str, object]:
    """Metadata without what the window never shows (word times, voiceprints, the text a new
    transcription replaced), its lines marked where the recording was paused."""

    pending = bool(metadata.get("redaction_chats"))
    metadata = {key: value for key, value in metadata.items() if key != "redaction_chats"}
    if pending:
        metadata["redaction_chat_pending"] = True
    segments, voices = metadata.get("segments"), metadata.get("voices")
    if not isinstance(segments, list) and not isinstance(voices, dict) and "before" not in metadata:
        return metadata
    out = dict(metadata)
    if "before" in metadata:
        out["before"] = earlier_text.for_window(metadata["before"])
    if isinstance(segments, list):
        lines = [
            {k: v for k, v in s.items() if k != "words"} if isinstance(s, dict) else s
            for s in segments
        ]
        out["segments"] = pauses.marked(lines, metadata.get("pauses"))
    if isinstance(voices, dict):
        out["voices"] = {
            key: {k: v for k, v in value.items() if k != "embedding"}
            if isinstance(value, dict)
            else value
            for key, value in voices.items()
        }
    return out


# What earlier_text.shown reads of an item's metadata.
_LOOKED_AT = ("spoken_edit", "summary", "summary_basis")


def _normalise_transcript(row: dict[str, object], zone: str = "") -> dict[str, object]:
    parsed = _parse_metadata(row)
    metadata = _for_window(parsed)
    # Only what these two look at: an hour's meeting takes milliseconds to parse each time, and
    # a search shows forty of them.
    looked_at = {key: parsed[key] for key in _LOOKED_AT if key in parsed}
    small = {**row, "metadata_json": json.dumps(looked_at)}
    text = str(row.get("text") or "")
    status = str(row.get("status") or metadata.get("status") or _default_status(row))
    audio_path = row.get("audio_path")
    if status == "failed" and not has_recording(audio_path):
        audio_path = None
    note_path = row.get("note_path")
    # Without what was copied while it was said, which is nobody's words (while_talking.py).
    said = while_talking.split(text, parsed.get("copied"))[0]
    if shapes.KEPT in metadata:  # each with whether the note has changed since
        metadata = {**metadata, shapes.KEPT: shapes.kept(row, parsed)}
    mine = typed.for_window(parsed) if parsed.get("notes") else []
    clock = {}
    if row.get("mode") == "meeting":
        clock = meeting_time.for_window(meeting_time.meeting_start(row, parsed), zone)
    return {
        **clock,
        "id": int(row.get("id") or 0),
        "created_at": str(row.get("created_at") or ""),
        "mode": str(row.get("mode") or "dictation"),
        "status": status,
        "text": text,
        "audio_path": str(audio_path) if audio_path else None,
        "note_path": str(note_path) if note_path else None,
        "metadata": metadata,
        # The user's own lines, when each was typed and where it stands in the write-up.
        **({"typed": mine} if mine else {}),
        "words": _word_count(said),
        **({"said": said} if said != text else {}),
        "duration_seconds": _duration_seconds(row, metadata),
        "app_name": str(row["app_name"]) if row.get("app_name") else None,
        "raw_text": str(row["raw_text"]) if row.get("raw_text") else None,
        "edited": bool(row.get("edited_at")),
        # Corrected, and not in its timed lines, which are as first heard: not to be shown.
        "text_only": fixed_lines.text_only(row.get("edited_at"), text, parsed),
        "shown": earlier_text.shown(small),  # comes back with a button that replaces the text
        # Its write-up was made from a transcript corrected since (notefile.summary_is_stale).
        "summary_stale": notefile.summary_is_stale(row, parsed),
        "folder_id": int(row["folder_id"]) if row.get("folder_id") is not None else None,
        "folder": str(row["folder_name"]) if row.get("folder_name") else None,
    }


def _parse_metadata(row: dict[str, object]) -> dict[str, object]:
    metadata = row.get("metadata")
    if isinstance(metadata, dict):
        return metadata
    raw = row.get("metadata_json")
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _default_status(row: dict[str, object]) -> str:
    mode = str(row.get("mode") or "")
    if mode == "dictation":
        return "pasted"
    return "saved"


def _duration_seconds(row: dict[str, object], metadata: dict[str, object]) -> float | None:
    value = row.get("duration_seconds", metadata.get("duration_seconds", metadata.get("duration")))
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _word_count(text: str) -> int:
    return len(text.split())


def _is_local_host(value: str, port: int) -> bool:
    """The Host header names this server exactly: a loopback name and the port it is bound
    to (no user part, no trailing text: ``localhost:1@evil.com`` and ``[::1]evil.com`` fail)."""

    allowed = {f"{name}:{port}" for name in LOCAL_HOSTS}
    if port == 80:
        allowed.update(LOCAL_HOSTS)
    return value.lower() in allowed


def _origin_matches_host(value: str, host: str) -> bool:
    return value.lower() == f"http://{host.lower()}"
