"""`talkies agent-waiting`: a notification when a coding agent has stopped and needs its user.

Claude Code, Codex and Cursor run a command of the user's at such moments (a hook) and hand it
JSON about the moment. This is that command. Nothing runs it until the user adds the hook
(docs/agent-loop.md), so it needs no setting.

It says which agent, which folder and why, and nothing of what the agent wrote or wants to run:
a notification can sit on a locked screen or in a shared one. It never answers for the user, and
it stays out of the agent's way: it prints nothing (an agent may read a hook's output as an
answer) and always succeeds (a failing hook can be reported as an error in the session).

A running Talkies is told too (agents.py), which counts the agents that wait and can go to them.
It is given this process, by which it finds the agent and its terminal itself; the tmux server's
socket; and, from Claude Code, where the session is kept. A hook set up before that does all
this as it is.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

# More than any hook sends; Codex and Claude Code include the agent's last message.
MAX_INPUT = 1_000_000

PERMISSION = "needs your permission"
QUESTION = "has a question"
YOUR_TURN = "is waiting for you"
FINISHED = "has finished"

# Claude Code's notification types. The others (signed in, a usage limit reset) aren't waiting.
_NOTIFICATIONS = {
    "permission_prompt": PERMISSION,
    "idle_prompt": YOUR_TURN,
    "elicitation_dialog": QUESTION,
    "elicitation_url_dialog": QUESTION,
    "agent_needs_input": YOUR_TURN,
}
_EVENTS = {"PermissionRequest": PERMISSION, "Stop": FINISHED, "stop": FINISHED}


def reason(event: dict[str, Any]) -> tuple[str, str, str] | None:
    """(agent, why it waits, folder) for a hook's JSON, or None when nobody is waited for."""

    if event.get("type") == "agent-turn-complete":  # Codex's `notify`
        return "Codex", FINISHED, _folder(event.get("cwd"))
    name = event.get("hook_event_name")
    if name == "Notification":
        why = _NOTIFICATIONS.get(str(event.get("notification_type")))
    else:
        why = _EVENTS.get(str(name))
    if why is None or event.get("status") == "aborted":  # the user stopped it themselves
        return None
    if "cursor_version" in event:
        roots = event.get("workspace_roots")
        return "Cursor", why, _folder(roots[0] if isinstance(roots, list) and roots else None)
    return "Codex" if "turn_id" in event else "Claude Code", why, _folder(event.get("cwd"))


def _folder(path: Any) -> str:
    return Path(path).name[:80] if isinstance(path, str) else ""


TELL_SECONDS = 2.0  # Talkies answers at once, and an agent may wait for its hook


def _tell(message: dict[str, Any]) -> None:
    """Tell the Talkies that is running, if one is: none is started for this."""

    from . import client

    client.request(message, timeout=TELL_SECONDS)


def waiting_message(event: dict[str, Any], agent: str, why: str, folder: str) -> dict[str, Any]:
    """What Talkies is told: nothing of what the agent wrote or wants to run."""

    session = event.get("transcript_path")
    return {
        "command": "agent_waits",
        **{"agent": agent, "why": why, "folder": folder, "pid": os.getpid()},
        "tmux": os.environ.get("TMUX", ""),
        "session": session if isinstance(session, str) else "",
    }


def _show(summary: str, body: str) -> None:
    from .platform import IS_MACOS

    if IS_MACOS:
        from .macos_notify import post

        post(summary, body)
        return
    from .daemon import _notify_linux

    _notify_linux(summary, body, "normal")


def run(
    given: str | None = None,
    *,
    stdin: TextIO | None = None,
    show: Callable[[str, str], None] = _show,
    tell: Callable[[dict[str, Any]], None] = _tell,
) -> int:
    """Codex's ``notify`` passes the JSON as an argument (``given``); hooks pass it on stdin."""

    try:
        event = json.loads(given if given is not None else (stdin or sys.stdin).read(MAX_INPUT))
        waiting = reason(event) if isinstance(event, dict) else None
    except Exception as exc:  # noqa: BLE001 - never the agent's problem
        print(f"talkies agent-waiting: {exc}", file=sys.stderr)
        return 0
    if not waiting:
        return 0
    agent, why, folder = waiting
    for step in (
        lambda: tell(waiting_message(event, agent, why, folder)),
        lambda: show(f"{agent} {why}", folder),
    ):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - as above, and the other is still done
            print(f"talkies agent-waiting: {exc}", file=sys.stderr)
    return 0
