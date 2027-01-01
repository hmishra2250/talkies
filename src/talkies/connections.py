"""Settings › Connections, and the end of setup: the ``talkies`` command in a terminal
(shell_command.py), and the assistants on this computer that can read Talkies (mcp_install.py).
Nothing here is remembered: how each stands is looked up in its own file each time."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import mcp_install, shell_command


def _connections(_service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "terminal": shell_command.status(),
        "assistants": [_shown(one) for one in mcp_install.states()],
    }


def _shown(one: dict[str, str]) -> dict[str, str]:
    short = shell_command.short(one["path"])
    why = {"why": one["why"].replace(one["path"], short)} if "why" in one else {}
    return {**one, **why, "path": short}


def _terminal(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    change = shell_command.place if request.get("on") is True else shell_command.remove
    change()
    return _connections(service, request)


def _assistant(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    key = str(request.get("id") or "")
    if key not in mcp_install.CLIENTS:
        raise ValueError("Talkies doesn’t know that assistant")
    change = mcp_install.connect if request.get("on") is True else mcp_install.disconnect
    try:
        said = change(key)
    except mcp_install.InstallError as exc:
        # What to add by hand is in the assistant's row.
        why = str(exc).replace(f"{Path.home()}/", "~/")
        raise ValueError(f"{why.rpartition('. ')[0]}." if why.endswith(":") else why) from exc
    # What it can read is said on the page already.
    said = said.replace(f"\n{mcp_install.WHAT_IT_READS}", "").replace(f"{Path.home()}/", "~/")
    return {**_connections(service, request), "said": said}


def _coding(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.coding.view()


READS = {"/api/connections": "connections", "/api/coding-agents": "coding_agents"}
WRITES: dict[str, Any] = {
    # The command put in place, or taken away: {"on"}.
    "/api/connections/terminal": ("connect_terminal", ("on",)),
    # Talkies put into an assistant's own file, or taken out of it: {"id": "codex", "on"}.
    "/api/connections/assistant": ("connect_assistant", ("id", "on")),
    # "I dictate to coding agents", on or undone: {"on"}. It changes modes and a setting, so the
    # service does it in its turn, as it does any change in Settings (coding_choice.py).
    "/api/coding-agents": ("dictate_to_agents", ("on",)),
}
COMMANDS = {
    "connections": _connections,
    "coding_agents": _coding,
    "connect_terminal": _terminal,
    "connect_assistant": _assistant,
}
