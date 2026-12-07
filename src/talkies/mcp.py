"""A read-only MCP server: lets an AI assistant read the live meeting transcript and history.

Speaks the Model Context Protocol over stdio: one JSON-RPC 2.0 message per line on stdin and
stdout, logs on stderr. It only reads: the live transcript comes from the running daemon over its
Unix socket, history from the local SQLite store, and nothing leaves the machine except the
replies written to the client that launched this process.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from .companion import PRESETS
from .config import state_dir
from .fold import fold_find
from .live import format_segments
from .store import TranscriptStore, is_private
from .templates import all_templates, find
from .writeup import TEMPLATES

LOG = logging.getLogger("talkies.mcp")

# Handshake-based (initialize) protocol revisions, newest first. 2026-07-28 and later drop the
# handshake; dual-era clients probe with server/discover first and fall back to initialize when
# it fails, which the method-not-found reply below triggers.
SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST_VERSION = SUPPORTED_VERSIONS[0]
DAEMON_TIMEOUT_SECONDS = 10

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

INSTRUCTIONS = (
    "Talkies transcribes the user's meetings, voice notes and dictation on their own machine. "
    "Use live_meeting for what is being said in the meeting happening right now, and "
    "list_meetings, search_transcripts and get_transcript for earlier ones; list_folders names "
    "the folders the user files them in, which the others can be limited to. Meetings include "
    "the user's own notes and any write-up. Meetings the user marked private are not available. "
    "Read-only."
)

# Prompts the user can pick in their assistant (Claude Desktop's + menu, say): the meeting so
# far, or the latest one, with a request. Built by the daemon, which knows the live meeting.
PROMPTS: list[dict[str, Any]] = [
    {
        "name": key,
        "title": f"Talkies: {label}",
        "description": f"{label}: the meeting in progress, or the one that just ended.",
        "arguments": [
            {
                "name": "minutes",
                "description": "Only the last N minutes (default: all of it)",
                "required": False,
            }
        ],
    }
    for key, (label, _question) in PRESETS.items()
    if key != "context"
] + [
    {
        "name": "write_up",
        "title": "Talkies: Write Up Notes",
        "description": "Notes for the meeting in progress or just ended: summary, decisions "
        "and action items.",
        "arguments": [
            {
                "name": "template",
                "description": "Kind of meeting, a template's id or name: " + ", ".join(TEMPLATES),
                "required": False,
            }
        ],
    },
    {
        "name": "context",
        "title": "Talkies: Meeting So Far",
        "description": "The meeting in progress, or the one that just ended, to ask about.",
        "arguments": [],
    },
]

READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "live_meeting",
        "title": "Live meeting transcript",
        "description": (
            "Transcript of the meeting or voice note Talkies is recording right now, as "
            "timestamped lines labelled You/Them. Pass minutes to get only the last N minutes. "
            "The newest few seconds may not be transcribed yet."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "minutes": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Only the last N minutes (default: the whole recording)",
                }
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Live meeting transcript", **READ_ONLY},
    },
    {
        "name": "list_meetings",
        "title": "Recent meetings",
        "description": (
            "Recent meeting recordings and voice notes, newest first: id, time, duration, "
            "word count and opening words. Use get_transcript with an id for the full text."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 10,
                    "description": "How many to list",
                },
                "folder": {
                    "type": "string",
                    "description": "Only those in this folder (a name from list_folders), or "
                    '"none" for those in no folder',
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Recent meetings", **READ_ONLY},
    },
    {
        "name": "get_transcript",
        "title": "Get transcript",
        "description": "Full text of one saved meeting, voice note or dictation, by id.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "integer", "description": "Transcript id"}},
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Get transcript", **READ_ONLY},
    },
    {
        "name": "search_transcripts",
        "title": "Search transcripts",
        "description": (
            "Find saved meetings, voice notes and dictations containing a word or phrase "
            "(case-insensitive substring), newest first, with a snippet around the match."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "description": "Text to look for"},
                "mode": {
                    "type": "string",
                    "enum": ["dictation", "note", "meeting"],
                    "description": "Only this kind of recording",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 20,
                    "description": "Most results to return",
                },
                "folder": {
                    "type": "string",
                    "description": "Only those in this folder (a name from list_folders), or "
                    '"none" for those in no folder',
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Search transcripts", **READ_ONLY},
    },
    {
        "name": "list_folders",
        "title": "Folders",
        "description": (
            "The folders the user files meetings, voice notes and dictations in, with how many "
            "each holds. Pass a folder's name to list_meetings or search_transcripts."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "Folders", **READ_ONLY},
    },
]

MODE_NAMES = {"meeting": "Meeting", "note": "Voice note", "dictation": "Dictation"}
SPEAKERS = {"you": "You", "them": "Them"}


class ToolError(Exception):
    """A failure to report to the model as a tool result with isError set."""


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def server_version() -> str:
    try:
        from . import __version__

        return __version__
    except ImportError:
        from importlib.metadata import PackageNotFoundError, version

        try:
            return version("talkies-local")
        except PackageNotFoundError:
            return "0"


def _daemon_request(payload: dict[str, Any]) -> dict[str, Any]:
    from .cli import send_request

    # Never start Talkies on the assistant's behalf; just report that it is not running.
    return send_request(payload, autostart=False, timeout=DAEMON_TIMEOUT_SECONDS)


class ReadOnlyStore(TranscriptStore):
    """The history opened read-only. TranscriptStore() brings an older database's tables up to
    date as it opens it; this server only reads, so it leaves that to Talkies itself, and a
    database Talkies has not updated yet is reported as unreadable rather than changed."""

    # Rows not folded or counted yet are worked out as they are read, never written back.
    read_only = True

    def __init__(self, database: Path) -> None:
        self.database = database  # no schema set-up: that writes

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"{self.database.resolve().as_uri()}?mode=ro", uri=True)


def _default_store() -> TranscriptStore | None:
    database = state_dir() / "history.sqlite3"
    # TranscriptStore() would create an empty database; there is simply no history yet.
    return ReadOnlyStore(database) if database.exists() else None


class Server:
    def __init__(
        self,
        *,
        request: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        store: TranscriptStore | None = None,
    ) -> None:
        self._request = request or _daemon_request
        self._store = store
        self._tools: dict[str, Callable[[dict[str, Any]], tuple[str, dict[str, Any]]]] = {
            "live_meeting": self.live_meeting,
            "list_meetings": self.list_meetings,
            "get_transcript": self.get_transcript,
            "search_transcripts": self.search_transcripts,
            "list_folders": self.list_folders,
        }

    # JSON-RPC ---------------------------------------------------------------------------------

    def handle_line(self, line: str) -> Any | None:
        """The reply to one line of input, or None when nothing should be written."""

        try:
            message = json.loads(line)
        except ValueError as exc:
            return _error(None, PARSE_ERROR, f"Parse error: {exc}")
        if isinstance(message, list):
            # JSON-RPC batches (only the 2025-03-26 revision allowed them in MCP).
            if not message:
                return _error(None, INVALID_REQUEST, "Invalid Request: empty batch")
            replies = [reply for item in message if (reply := self.handle_message(item))]
            return replies or None
        return self.handle_message(message)

    def handle_message(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "Invalid Request: expected an object")
        is_request = "id" in message
        request_id = message.get("id")
        method = message.get("method")
        if not isinstance(method, str):
            if not is_request or "result" in message or "error" in message:
                return None  # a response to a request we never send; ignore it
            return _error(request_id, INVALID_REQUEST, "Invalid Request: missing method")
        params = message.get("params")
        if params is None:
            params = {}
        if not is_request:
            # Notifications (initialized, cancelled, ...) need no reply and get none.
            return None
        if not isinstance(params, dict):
            return _error(request_id, INVALID_PARAMS, "Invalid params: expected an object")
        try:
            result = self.dispatch(method, params)
        except JsonRpcError as exc:
            return _error(request_id, exc.code, exc.message)
        except Exception as exc:  # keep serving after a bug in one request
            LOG.exception("MCP request failed: %s", method)
            return _error(request_id, INTERNAL_ERROR, f"Internal error: {exc}")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            requested = params.get("protocolVersion")
            return {
                "protocolVersion": (
                    requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
                ),
                "capabilities": {"tools": {}, "prompts": {}},
                "serverInfo": {"name": "talkies", "title": "Talkies", "version": server_version()},
                "instructions": INSTRUCTIONS,
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            return self.call_tool(params)
        if method == "prompts/list":
            return {"prompts": _prompts()}
        if method == "prompts/get":
            return self.get_prompt(params)
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown tool: {name}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise JsonRpcError(INVALID_PARAMS, "Tool arguments must be an object")
        try:
            text, structured = tool(arguments)
            is_error = False
        except ToolError as exc:
            text, structured, is_error = str(exc), {"error": str(exc)}, True
        except sqlite3.Error as exc:
            LOG.warning("Reading Talkies history failed: %s", exc)
            message = f"Could not read Talkies history: {exc}"
            text, structured, is_error = message, {"error": message}, True
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": is_error,
        }

    def get_prompt(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not any(prompt["name"] == name for prompt in PROMPTS):
            raise JsonRpcError(INVALID_PARAMS, f"Unknown prompt: {name}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise JsonRpcError(INVALID_PARAMS, "Prompt arguments must be an object")
        request: dict[str, Any] = {"command": "meeting_context"}
        if name == "write_up":
            template = find(str(arguments.get("template") or "general"))
            if template is None:
                names = ", ".join(t.id for t in all_templates())
                raise JsonRpcError(INVALID_PARAMS, "template must be one of " + names)
            request["template"] = template.id
        else:
            request["preset"] = name
            minutes = arguments.get("minutes")
            if minutes not in (None, ""):
                try:
                    request["minutes"] = float(minutes)
                except (TypeError, ValueError) as exc:
                    raise JsonRpcError(INVALID_PARAMS, "minutes must be a number") from exc
        response = self._request(request)
        if not response.get("ok"):
            # Not a protocol error: the client shows this text, which says what to do.
            text = _daemon_problem(response)
            return {
                "description": text,
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }
        title = next(prompt["title"] for prompt in PROMPTS if prompt["name"] == name)
        return {
            "description": title,
            "messages": [
                {"role": "user", "content": {"type": "text", "text": str(response["text"])}}
            ],
        }

    # Tools ------------------------------------------------------------------------------------

    def live_meeting(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        minutes = _number(arguments, "minutes")
        if minutes is not None and minutes <= 0:
            raise ToolError("minutes must be greater than 0")
        # The whole transcript is fetched and the window cut here, so the answer does not depend
        # on how the daemon reads since_seconds; a long meeting is still only tens of kilobytes.
        response = self._request({"command": "live_transcript", "since_seconds": None})
        if not response.get("ok"):
            raise ToolError(_daemon_problem(response))
        if not response.get("active"):
            latest = self._latest_meeting()
            text = "Talkies is not recording anything right now."
            if latest:
                text += (
                    f" The most recent meeting is #{latest['id']} from "
                    f"{_local_time(latest['created_at'])}; get_transcript reads it."
                )
            return text, {"active": False, "latest_meeting": latest}

        if response.get("private"):
            return (
                "Talkies is recording a private meeting; the user keeps it away from assistants.",
                {"active": True, "private": True},
            )
        elapsed = _float(response.get("elapsed"))
        pending = _float(response.get("pending_seconds"))
        # Word times are of no use to an assistant (and an older daemon still sends them).
        segments = [
            {key: value for key, value in segment.items() if key != "words"}
            for segment in response.get("segments") or []
            if isinstance(segment, dict)
        ]
        if minutes is not None:
            cutoff = elapsed - minutes * 60
            segments = [s for s in segments if _float(s.get("end", s.get("start"))) > cutoff]
        mode = response.get("mode")
        kind = MODE_NAMES.get(str(mode), "Recording")
        header = [f"{kind} in progress"]
        started_at = response.get("started_at")
        if started_at:
            header[0] += f", started {_local_time(started_at, with_date=False)}"
        header[0] += f" ({_duration(elapsed)} so far)."
        if pending >= 1:
            header.append(f"{round(pending)} s of audio not transcribed yet.")
        lines = [_segment_line(segment) for segment in segments]
        if not lines:
            window = f" in the last {minutes:g} min" if minutes is not None else " yet"
            lines = [f"Nothing transcribed{window}."]
        elif minutes is not None:
            header.append(f"Showing the last {minutes:g} min.")
        structured = {
            "active": True,
            "mode": mode,
            "started_at": started_at,
            "elapsed": elapsed,
            "pending_seconds": pending,
            "minutes": minutes,
            "segments": segments,
            "notes": str(response.get("notes") or ""),
        }
        notes = structured["notes"].strip()
        tail = f"\n\nThe user's own notes so far:\n{notes}" if notes else ""
        return " ".join(header) + "\n\n" + "\n".join(lines) + tail, structured

    def list_meetings(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        limit = _limit(arguments, default=10)
        store = self._history()
        if store is None:
            return "No meetings or voice notes yet.", {"items": []}
        folder = self._folder(store, arguments)
        rows = store.search(
            limit=limit, mode="meeting", include_private=False, folder=folder
        ) + store.search(limit=limit, mode="note", include_private=False, folder=folder)
        rows = sorted(rows, key=lambda row: int(row["id"]), reverse=True)[:limit]
        if not rows:
            return "No meetings or voice notes yet.", {"items": []}
        items = []
        lines = []
        for row in rows:
            item = _summary(row)
            item["preview"] = _preview(str(row["text"] or ""), 100)
            items.append(item)
            lines.append(f"{_summary_line(item)}\n    {item['preview'] or _empty_note(row)}")
        return "\n".join(lines), {"items": items}

    def get_transcript(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        transcript_id = _integer(arguments, "id", required=True)
        store = self._history()
        row = store.get(transcript_id) if store else None
        if row is None:
            raise ToolError(f"No transcript with id {transcript_id}.")
        if is_private(row):
            raise ToolError(f"#{transcript_id} is private: the user keeps it away from assistants.")
        if row.get("status") == "cancelled":
            raise ToolError(f"#{transcript_id} was discarded by the user.")
        item = _summary(row)
        text = str(row["text"] or "")
        metadata = _metadata(row.get("metadata_json"))
        if row.get("edited_at"):
            metadata.pop("segments", None)  # as first heard; the user has edited the text since
        if row["mode"] == "note":
            # A voice note's text is the whole of it; its timed lines are as first heard, and
            # can hold words the speaker took back ("scratch that") that the text leaves out.
            metadata.pop("segments", None)
        # Voiceprints stay on this machine: an assistant gets the names, not the voices.
        voices = {
            key: {k: v for k, v in value.items() if k != "embedding"}
            for key, value in (metadata.get("voices") or {}).items()
        }
        if voices:
            metadata["voices"] = voices
        if isinstance(metadata.get("calendar"), dict):
            # The event's name, time and who was invited, by name: not their addresses, nor
            # the call link (it can carry the meeting's passcode).
            calendar = metadata["calendar"]
            metadata["calendar"] = {
                **{key: calendar[key] for key in ("title", "start", "end") if key in calendar},
                "attendees": [
                    str(person.get("name") or "")
                    for person in calendar.get("attendees") or []
                    if isinstance(person, dict) and person.get("name")
                ],
            }
        if isinstance(metadata.get("segments"), list):  # word times: of no use to an assistant
            metadata["segments"] = [
                {k: v for k, v in s.items() if k != "words"} for s in metadata["segments"]
            ]
        item.update(
            text=text,
            note_path=row.get("note_path"),
            audio_path=row.get("audio_path"),
            edited_at=row.get("edited_at"),
            metadata=metadata,
        )
        header = [_summary_line(item)]
        if item["app_name"]:
            header.append(f"App: {item['app_name']}")
        if item["note_path"]:
            header.append(f"Saved as: {item['note_path']}")
        segments = metadata.get("segments") or []
        labelled = format_segments(segments, voices) if row["mode"] == "meeting" else ""
        body = labelled or text or _empty_note(row, metadata)
        sections = []
        if str(metadata.get("summary") or "").strip():
            sections.append(f"## Written-up notes\n\n{str(metadata['summary']).strip()}")
        if str(metadata.get("notes") or "").strip():
            sections.append(f"## The user's own notes\n\n{str(metadata['notes']).strip()}")
        if sections:
            body = "\n\n".join([*sections, f"## Transcript\n\n{body}"])
        return "\n".join(header) + "\n\n" + body, item

    def search_transcripts(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolError("query must be a non-empty string")
        query = query.strip()
        mode = arguments.get("mode")
        if mode is not None and mode not in MODE_NAMES:
            raise ToolError("mode must be one of dictation, note, meeting")
        limit = _limit(arguments, default=20)
        store = self._history()
        folder = self._folder(store, arguments) if store else None
        rows = (
            store.search(limit=limit, query=query, mode=mode, include_private=False, folder=folder)
            if store
            else []
        )
        items = []
        lines = []
        for row in rows:
            item = _summary(row)
            item["snippet"] = _snippet(str(row["text"] or row.get("raw_text") or ""), query)
            items.append(item)
            lines.append(f"{_summary_line(item)}\n    {item['snippet']}")
        structured = {"query": query, "mode": mode, "items": items}
        if not rows:
            return f"Nothing in Talkies history mentions {query!r}.", structured
        found = f"{len(rows)} match{'es' if len(rows) != 1 else ''} for {query!r}"
        if len(rows) == limit:
            found += " (newest first; raise limit for more)"
        return found + ":\n\n" + "\n".join(lines), structured

    def list_folders(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        store = self._history()
        folders = store.folders(include_private=False) if store else []
        items = [
            {"id": f["id"], "name": f["name"], "count": f["count"], "rule": f["rule"] or None}
            for f in folders
        ]
        if not items:
            return "The user has no folders.", {"folders": []}
        lines = [
            f"{item['name']}: {item['count']} item{'s' if item['count'] != 1 else ''}"
            + (f" (meetings titled with “{item['rule']}” are filed here)" if item["rule"] else "")
            for item in items
        ]
        return "\n".join(lines), {"folders": items}

    # Helpers ----------------------------------------------------------------------------------

    @staticmethod
    def _folder(store: TranscriptStore, arguments: dict[str, Any]) -> int | str | None:
        name = arguments.get("folder")
        if name is None:
            return None
        if not isinstance(name, str) or not name.strip():
            raise ToolError("folder must be a folder's name")
        if name.strip().lower() == "none":
            return "none"
        found = store.folder(name)
        if found is None:
            known = ", ".join(str(f["name"]) for f in store.folders()) or "none yet"
            raise ToolError(f"No folder called {name!r}. Folders: {known}")
        return int(found["id"])

    def _history(self) -> TranscriptStore | None:
        if self._store is None:
            self._store = _default_store()
        return self._store

    def _latest_meeting(self) -> dict[str, Any] | None:
        try:
            store = self._history()
            rows = store.search(limit=1, mode="meeting", include_private=False) if store else []
        except sqlite3.Error as exc:
            LOG.warning("Reading Talkies history failed: %s", exc)
            return None
        return _summary(rows[0]) if rows else None


def _prompts() -> list[dict[str, Any]]:
    """PROMPTS, with the user's own write-up templates named among the kinds of meeting."""

    names = ", ".join(f"{t.id} ({t.name})" if not t.builtin else t.id for t in all_templates())
    prompts = []
    for prompt in PROMPTS:
        if prompt["name"] == "write_up":
            argument = {**prompt["arguments"][0]}
            argument["description"] = f"Kind of meeting, a template's id or name: {names}"
            prompt = {**prompt, "arguments": [argument]}
        prompts.append(prompt)
    return prompts


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _daemon_problem(response: dict[str, Any]) -> str:
    error = str(response.get("error") or "unknown error")
    if response.get("unreachable"):
        return (
            "Talkies isn't running, so there is no live transcript. Open the Talkies app "
            "(or run `talkies restart`); saved meetings can still be read with list_meetings."
        )
    if response.get("timeout"):
        return "Talkies is busy (probably transcribing) and did not answer; try again shortly."
    if "Unknown command" in error:
        return (
            "This Talkies daemon is too old to share live transcripts; update Talkies and run "
            "`talkies restart`."
        )
    return f"Talkies could not share the live transcript: {error}"


def _number(arguments: dict[str, Any], name: str) -> float | None:
    value = arguments.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ToolError(f"{name} must be a number")
    return float(value)


def _integer(arguments: dict[str, Any], name: str, *, required: bool = False) -> int | None:
    value = arguments.get(name)
    if value is None:
        if required:
            raise ToolError(f"{name} is required")
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().lstrip("#").isdigit():
        value = int(value.strip().lstrip("#"))
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{name} must be an integer")
    return value


def _limit(arguments: dict[str, Any], *, default: int) -> int:
    limit = _integer(arguments, "limit")
    return default if limit is None else max(1, min(limit, 100))


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _local_time(value: Any, *, with_date: bool = True) -> str:
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    stamp = stamp.astimezone() if stamp.tzinfo else stamp
    return stamp.strftime("%a %d %b %Y, %H:%M" if with_date else "%H:%M")


def _duration(seconds: Any) -> str:
    total = round(_float(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min"
    return f"{secs} s"


def _clock(seconds: Any) -> str:
    total = max(0, int(_float(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _segment_line(segment: dict[str, Any]) -> str:
    speaker = SPEAKERS.get(str(segment.get("speaker")))
    text = " ".join(str(segment.get("text") or "").split())
    return f"[{_clock(segment.get('start'))}] {f'{speaker}: ' if speaker else ''}{text}"


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    text = str(row.get("text") or "")
    return {
        "id": int(row["id"]),
        "mode": row.get("mode"),
        "created_at": row.get("created_at"),
        "local_time": _local_time(row.get("created_at")),
        "duration_seconds": row.get("duration_seconds"),
        "words": len(text.split()),
        "status": row.get("status"),
        "app_name": row.get("app_name"),
        "folder": row.get("folder_name"),
    }


def _summary_line(item: dict[str, Any]) -> str:
    parts = [f"#{item['id']}", item["local_time"], MODE_NAMES.get(str(item["mode"]), item["mode"])]
    if item["duration_seconds"] is not None:
        parts.append(_duration(item["duration_seconds"]))
    parts.append(f"{item['words']:,} words")
    if item.get("folder"):
        parts.append(f"in {item['folder']}")
    if item["status"] not in {None, "saved", "pasted"}:
        parts.append(str(item["status"]))
    return " · ".join(str(part) for part in parts)


def _preview(text: str, length: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= length else flat[:length].rstrip() + "…"


def _snippet(text: str, query: str, radius: int = 80) -> str:
    flat = " ".join(text.split())
    # Found as search finds it: folded, so "elodie" quotes "Élodie" (fold.py).
    found = fold_find(flat, " ".join(query.split()))
    if found is None:
        return _preview(flat, 2 * radius)
    start = max(0, found[0] - radius)
    end = min(len(flat), found[1] + radius)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def _metadata(value: Any) -> dict[str, Any]:
    try:
        metadata = json.loads(value) if value else {}
    except ValueError:
        return {}
    return metadata if isinstance(metadata, dict) else {}


def _empty_note(row: dict[str, Any], metadata: dict[str, Any] | None = None) -> str:
    if row.get("status") == "failed":
        error = (metadata or _metadata(row.get("metadata_json"))).get("error")
        return f"(No text: transcription failed{f': {error}' if error else ''}.)"
    return "(No text.)"


def serve(
    stdin: IO[str] | None = None,
    stdout: IO[str] | None = None,
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    store: TranscriptStore | None = None,
) -> int:
    """Answer MCP messages from stdin until it closes."""

    if stdin is None:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        stdin = sys.stdin
    if stdout is None:
        stdout = sys.stdout
        # stdout carries protocol messages only: send any stray print() to stderr instead.
        sys.stdout = sys.stderr
    if not logging.getLogger().handlers:
        logging.basicConfig(
            stream=sys.stderr, level=logging.INFO, format="talkies mcp: %(levelname)s %(message)s"
        )
    server = Server(request=request, store=store)
    LOG.debug("Serving MCP on stdio")
    try:
        while line := stdin.readline():
            if not line.strip():
                continue
            reply = server.handle_line(line)
            if reply is None:
                continue
            # ensure_ascii keeps each message on one line and independent of the stream encoding.
            stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            stdout.flush()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    return 0
