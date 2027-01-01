"""To-dos finished and added from outside the window: by an assistant (mcp.py), or by
``talkies todos`` in a terminal.

Each to-do has an id: ``own-12`` for one added by hand (own_todos.py), ``41-3fa9c2d1`` for a line of
a meeting's write-up (outcomes.todo_id). It is ticked by that alone, never by words that are only
like it.

An assistant does this under the rules for all it may change (daemon._assistant_refusal): with the
user's switch on, and never in a private or discarded meeting. So does ``talkies todos`` when a
coding agent runs it, which the agent's own environment tells. What one did is kept with its name:
the window shows it, and has Undo and Remove for it.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping
from typing import Any

from . import brief, meeting_recall, outbound, outcomes, own_todos

_WRITTEN = re.compile(r"(\d{1,18})-[0-9a-f]{8}")
GONE = "There is no open to-do with the id {id}. Its write-up may have changed: list them again"
# What coding agents set for the commands they run.
_RUN_BY = (
    ("CLAUDECODE", "Claude Code"),
    ("CODEX_THREAD_ID", "Codex"),
    ("CODEX_SANDBOX", "Codex"),
    ("CURSOR_AGENT", "Cursor"),
    ("GEMINI_CLI", "Gemini CLI"),
)


def number(todo: str) -> int | None:
    """The number of one added by hand; None for a write-up's."""

    given = todo.removeprefix(outcomes.OWN)
    return int(given) if given != todo and given.isdecimal() and len(given) < 19 else None


def meeting(todo: str) -> int | None:
    found = _WRITTEN.fullmatch(todo)
    return int(found[1]) if found else None


def _refuse(service: Any, request: dict[str, Any], meeting_id: int | None) -> None:
    """Raise when an assistant may not make this change; the user always may."""

    target = {"id": meeting_id} if meeting_id else None
    refused = service._assistant_refusal(request, target)
    if not refused and request.get("via") == "mcp" and outbound.never():
        refused = outbound.refusal(outbound.READ)
    if refused:
        raise ValueError(refused)


def _agent(request: dict[str, Any]) -> str | None:
    if request.get("via") != "mcp":
        return None
    return own_todos.line(request.get("agent"), own_todos.BY_CHARS) or "An assistant"


def done(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Tick one: {"todo": its id, "note"}. Ticked already, it stays as it is."""

    todo = str(request.get("todo") or "").strip()
    by = {"done_by": _agent(request), "done_note": request.get("note")}
    if own := number(todo):
        found = own_todos.rows(service.store, number=own)
        _refuse(service, request, found[0]["transcript_id"] if found else None)
        if not found:
            raise ValueError(GONE.format(id=todo))
        text, already = found[0]["text"], bool(found[0]["done_at"])
        if not already:
            own_todos.tick(service, {"own": own, **by})
        return {"ok": True, "text": text, "already": already}
    ident = meeting(todo)
    row = service.store.get(ident) if ident else None
    _refuse(service, request, ident if row else None)
    about = meeting_recall._metadata(row) if row else {}
    for text, ticked in brief.sections(str(about.get("summary") or ""))["actions"]:
        if outcomes.todo_id(ident, text) != todo:
            continue
        if ticked:
            return {"ok": True, "text": text, "already": True}
        from .window_home import tick_action  # which imports this module

        asked = {"meeting_id": ident, "text": text, "via": request.get("via"), **by}
        answer = tick_action(service, asked)
        return {**answer, "text": text, "already": False}
    raise ValueError(GONE.format(id=todo))


def add(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """A new one: {"text"}, with {"meeting_id"} of the meeting it is from, {"day"} it is due, and
    {"start", "end"} where it was said. ``done``: done already, as with a line of a meeting that
    nobody wrote up. The same one again, still open, is not added twice."""

    meeting_id = int(request.get("meeting_id") or 0) or None
    _refuse(service, request, meeting_id)
    text = " ".join(str(request.get("text") or "").split())
    for one in own_todos.rows(service.store):
        if one["transcript_id"] == meeting_id and one["text"] == text and not one["done_at"]:
            own, already = one["own"], True
            break
    else:
        asked = {key: request[key] for key in ("text", "day", "start", "end") if key in request}
        asked |= {"meeting_id": meeting_id, "added_by": _agent(request)}
        own, already = own_todos.add(service, asked)["item"]["own"], False
    if request.get("done") is True:
        by = {"done_by": _agent(request), "done_note": request.get("note")}
        own_todos.tick(service, {"own": own, **by})
    return {"ok": True, "todo": f"{outcomes.OWN}{own}", "text": text, "already": already}


def listed(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    """The open ones of the last month, as To-dos has them, with their ids. Those of private
    meetings are in the window alone."""

    since = meeting_recall.period()
    own = own_todos.items(own_todos.rows(service.store), since=since)
    items = meeting_recall.todos(service.store.written_since(since), since=since, own=own)
    return {
        "ok": True,
        "items": [
            {
                "todo": f"{outcomes.OWN}{item['own']}"
                if item.get("own")
                else outcomes.todo_id(item["meeting_id"], item["text"]),
                **{key: item.get(key) or "" for key in ("text", "title", "added_by")},
                "due": (item.get("due") or {}).get("says") or "",
            }
            for item in items
            if not item["done"]
        ],
    }


COMMANDS = {"todo_done": done, "todo_add": add, "todo_list": listed}


# In a terminal ------------------------------------------------------------------------------------


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "todos", help="what is still to do: list it, tick it off or add to it"
    )
    parser.set_defaults(todos_command="list")
    does = parser.add_subparsers(dest="todos_command")
    does.add_parser(
        "list", help="the open to-dos of the last month, each with its id (the default)"
    )
    ticked = does.add_parser("done", help="tick one off, in its meeting's write-up too")
    ticked.add_argument("todo", help="its id, from “talkies todos”")
    ticked.add_argument("--note", default="", help="a link or a few words, such as a pull request")
    made = does.add_parser("add", help="add a to-do")
    made.add_argument("text", help="what there is to do; a day in it is the day it is due")
    made.add_argument("--meeting", type=int, help="the meeting it is from (see talkies history)")
    made.add_argument("--due", default=None, metavar="DAY", help="the day it is due: 2026-12-31")


def run_by(environment: Mapping[str, str] = os.environ) -> str:
    """The coding agent that runs this command; "" when none says it does."""

    return next((name for key, name in _RUN_BY if environment.get(key)), "")


def run(
    args: argparse.Namespace,
    ask: Callable[[dict[str, Any]], dict[str, Any]],
    say: Callable[[str], None] = print,
) -> int:
    agent = run_by()
    who = {"via": "mcp", "agent": agent} if agent else {}
    what = args.todos_command or "list"
    if what == "done":
        request = {"command": "todo_done", "todo": args.todo, "note": args.note, **who}
    elif what == "add":
        request = {"command": "todo_add", "text": args.text, "meeting_id": args.meeting, **who}
        if args.due is not None:
            request["day"] = args.due
    else:
        request = {"command": "todo_list"}
    answer = ask(request)
    if not answer.get("ok"):
        print(f"talkies: {answer.get('error') or 'That didn’t work'}", file=sys.stderr)
        return 1
    if what == "done":
        say(f"{'Done already' if answer['already'] else 'Done'}: {answer['text']}")
        if answer.get("note_error"):
            print(f"talkies: {answer['note_error']}", file=sys.stderr)
    elif what == "add":
        say(f"{'There already' if answer['already'] else 'Added'}: {answer['text']}")
        say(f"  {answer['todo']}")
    elif not answer["items"]:
        say("Nothing is left open.")
    else:
        for item in answer["items"]:
            added = f"added by {item['added_by']}" if item["added_by"] else ""
            about = ", ".join(part for part in (item["title"], added, item["due"]) if part)
            say(f"{item['todo']:<16}  {item['text']}" + (f"  ({about})" if about else ""))
    return 0
