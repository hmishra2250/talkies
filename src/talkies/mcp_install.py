"""``talkies mcp install <client>``: connect Talkies to an AI assistant on this computer.

Each assistant keeps the MCP servers it starts in a file of its own, and that file is the user's:
it holds their other servers, sometimes their keys, sometimes comments. So the entry is put in as
text, where it belongs, and nothing else in the file moves. The result is read back before it is
written: if anything but Talkies' own entry would differ, or the file can't be read at all, it is
left alone and the user is given the lines to add themselves. The file as it was is kept beside
it first.

Claude Code is asked to do it itself (``claude mcp add``) when its command is here, as it writes
its file while it runs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .platform import IS_MACOS

NAME = "talkies"
CLI_TIMEOUT = 60


class InstallError(Exception):
    """Why nothing was changed, in words for the user."""


@dataclass(frozen=True, slots=True)
class Client:
    key: str
    name: str
    kind: str  # "json" (an mcpServers object) or "toml" ([mcp_servers.<name>])
    restart: str  # what makes it read the change


CLIENTS: dict[str, Client] = {
    client.key: client
    for client in (
        Client(
            "claude-code",
            "Claude Code",
            "json",
            "Start a new session (or /mcp in an open one) to use it.",
        ),
        Client(
            "claude-desktop", "Claude Desktop", "json", "Quit Claude Desktop and open it again."
        ),
        Client("codex", "Codex", "toml", "Start a new Codex session to use it."),
        Client("cursor", "Cursor", "json", "Turn it on in Cursor's MCP settings if it asks."),
    )
}


def config_path(client: Client, environ: dict[str, str] | None = None) -> Path:
    """The file ``client`` keeps its MCP servers in, for every project."""

    env = os.environ if environ is None else environ
    home = Path(env.get("HOME") or Path.home())
    if client.key == "claude-code":
        folder = env.get("CLAUDE_CONFIG_DIR")
        return (Path(folder) if folder else home) / ".claude.json"
    if client.key == "claude-desktop":
        if IS_MACOS:
            base = home / "Library" / "Application Support"
        else:
            base = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        return base / "Claude" / "claude_desktop_config.json"
    if client.key == "codex":
        return Path(env.get("CODEX_HOME") or home / ".codex") / "config.toml"
    return home / ".cursor" / "mcp.json"


def server_command() -> list[str]:
    """How an assistant starts Talkies: always a full path, as apps opened from the Dock or the
    app grid don't have the shell's PATH."""

    from .install import talkies_command

    command = talkies_command()
    # ~/.local/bin/talkies rather than the folder it points into, when they are the same.
    on_path = shutil.which(NAME)
    if (
        on_path
        and os.path.isabs(on_path)
        and len(command) == 1
        and os.path.realpath(on_path) == os.path.realpath(command[0])
    ):
        command = [on_path]
    return [*command, "mcp"]


def entry(command: list[str]) -> dict[str, Any]:
    return {"command": command[0], "args": command[1:]}


def snippet(client: Client, command: list[str]) -> str:
    """What to add by hand."""

    if client.kind == "toml":
        return _toml_table(command)
    return json.dumps({"mcpServers": {NAME: entry(command)}}, indent=2, ensure_ascii=False) + "\n"


# The JSON files -------------------------------------------------------------------------------

_DECODER = json.JSONDecoder()
_SPACE = re.compile(r"[ \t\r\n]*")


def _skip(text: str, at: int) -> int:
    match = _SPACE.match(text, at)
    return match.end() if match else at


def _members(text: str, start: int) -> tuple[list[tuple[str, int, int, int]], int]:
    """The members of the object whose "{" is at ``start``: (key, where the key starts, where
    its value starts, where it ends), and where the object's "}" is. The text has parsed."""

    members = []
    at = _skip(text, start + 1)
    while text[at] != "}":
        key_at = at
        key, at = _DECODER.raw_decode(text, at)
        value_at = _skip(text, _skip(text, at) + 1)  # past the colon
        _value, at = _DECODER.raw_decode(text, value_at)
        members.append((key, key_at, value_at, at))
        at = _skip(text, at)
        if text[at] == ",":
            at = _skip(text, at + 1)
    return members, at


def _find(members: list[tuple[str, int, int, int]], name: str) -> tuple[str, int, int, int] | None:
    # The last one, as a JSON reader takes a repeated key.
    return next((member for member in reversed(members) if member[0] == name), None)


def _line_indent(text: str, at: int) -> str | None:
    """The white space before ``at`` on its line; None when something else is before it."""

    before = text[text.rfind("\n", 0, at) + 1 : at]
    return before if not before.strip() else None


def _insert(text: str, start: int, name: str, value: Any) -> str:
    """``text`` with a member added at the end of the object at ``start``, laid out as the
    object's other members are."""

    members, end = _members(text, start)
    line_start = text.rfind("\n", 0, start) + 1
    outer = re.match(r"[ \t]*", text[line_start:]).group()  # type: ignore[union-attr]
    if members:
        indent = _line_indent(text, members[-1][1])
        if indent is None:  # all on one line: keep it so
            added = f", {json.dumps(name)}: {json.dumps(value, ensure_ascii=False)}"
            return text[: members[-1][3]] + added + text[members[-1][3] :]
        step = indent[len(outer) :] if indent.startswith(outer) and indent != outer else "  "
        body = _value(value, indent, step)
        added = f",\n{indent}{json.dumps(name)}: {body}"
        return text[: members[-1][3]] + added + text[members[-1][3] :]
    step = "\t" if outer.startswith("\t") else (outer or "  ")
    indent = outer + step
    added = f"\n{indent}{json.dumps(name)}: {_value(value, indent, step)}\n{outer}"
    return text[: start + 1] + added + text[end:]


def _value(value: Any, indent: str, step: str) -> str:
    return json.dumps(value, indent=step, ensure_ascii=False).replace("\n", "\n" + indent)


def _json_servers(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("it isn't a JSON object")
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("its mcpServers isn't an object")
    return servers


def _parse_json(text: str) -> dict[str, Any]:
    data = json.loads(text) if text.strip() else {}
    _json_servers(data)
    return data


def _add_json(text: str, command: list[str]) -> str:
    if not text.strip():
        return json.dumps({"mcpServers": {NAME: entry(command)}}, indent=2) + "\n"
    top = _skip(text, 0)
    servers = _find(_members(text, top)[0], "mcpServers")
    if servers is None:
        return _insert(text, top, "mcpServers", {NAME: entry(command)})
    mine = _find(_members(text, servers[2])[0], NAME)
    if mine is None:
        return _insert(text, servers[2], NAME, entry(command))
    # Theirs already, for another Talkies: only how it is started changes (their env stays).
    current = json.loads(text[mine[2] : mine[3]])
    value = {**(current if isinstance(current, dict) else {}), **entry(command)}
    indent = _line_indent(text, mine[1])
    if indent is None:
        body = json.dumps(value, ensure_ascii=False)
    else:
        outer = _line_indent(text, servers[1]) or ""
        step = indent[len(outer) :] if indent.startswith(outer) and indent != outer else "  "
        body = _value(value, indent, step)
    return text[: mine[2]] + body + text[mine[3] :]


def _remove_json(text: str) -> str:
    servers = _find(_members(text, _skip(text, 0))[0], "mcpServers")
    if servers is None:
        return text
    members, _end = _members(text, servers[2])
    index = next((i for i, member in enumerate(members) if member[0] == NAME), None)
    if index is None:
        return text
    if index + 1 < len(members):  # with the comma after it
        return text[: members[index][1]] + text[members[index + 1][1] :]
    if index:  # the last one: with the comma before it
        return text[: members[index - 1][3]] + text[members[index][3] :]
    return text[: servers[2]] + "{}" + text[servers[3] :]


# Codex's TOML file ----------------------------------------------------------------------------

_KEY = r"""(?:"{0}"|'{0}'|{0})"""
_MINE = r"\s*\.\s*".join((_KEY.format("mcp_servers"), _KEY.format(NAME)))
_MY_TABLE = re.compile(rf"(?m)^[ \t]*\[\s*{_MINE}\s*(?:\.[^\]\n]*)?\][ \t]*(?:#[^\n]*)?(?:\n|$)")
_ANY_TABLE = re.compile(r"(?m)^[ \t]*\[")


def _toml_table(command: list[str]) -> str:
    # A JSON string is a TOML basic string, escapes included.
    def quoted(value: object) -> str:
        return json.dumps(value, ensure_ascii=False)

    args = ", ".join(quoted(arg) for arg in command[1:])
    return f"[mcp_servers.{NAME}]\ncommand = {quoted(command[0])}\nargs = [{args}]\n"


def _parse_toml(text: str) -> dict[str, Any]:
    data = tomllib.loads(text)
    if not isinstance(data.get("mcp_servers", {}), dict):
        raise ValueError("its mcp_servers isn't a table")
    return data


def _table_end(text: str, start: int) -> int:
    """Where the table whose header ends at ``start`` ends: before the next header, and before
    the comment written above that."""

    following = _ANY_TABLE.search(text, start)
    if following is None:
        return len(text)
    end = following.start()
    lines = text[start:end].splitlines(keepends=True)
    while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith("#")):
        end -= len(lines.pop())
    return end


def _add_toml(text: str, command: list[str]) -> str:
    table = _toml_table(command)
    mine = _MY_TABLE.search(text)
    if mine is None:
        if not text.strip():
            return table
        return text.rstrip("\n") + "\n\n" + table
    end = _table_end(text, mine.end())
    body = text[mine.end() : end]
    _header, command_line, args_line = table.splitlines(keepends=True)
    for key, line in (("args", args_line), ("command", command_line)):
        pattern = re.compile(rf"(?m)^[ \t]*{key}[ \t]*=[^\n]*(?:\n|$)")
        body, found = pattern.subn(lambda _match, line=line: line, body, count=1)
        if not found:
            body = line + body
    return text[: mine.end()] + body + text[end:]


def _remove_toml(text: str) -> str:
    while mine := _MY_TABLE.search(text):  # its own table, and [mcp_servers.talkies.env]
        end = _table_end(text, mine.end())
        before, after = text[: mine.start()], text[end:]
        text = before.rstrip("\n") + "\n" * (2 if after.strip() else 1) + after.lstrip("\n")
        if not before.strip():
            text = after.lstrip("\n")
    return text


# Reading, checking and writing ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Format:
    parse: Callable[[str], dict[str, Any]]
    add: Callable[[str, list[str]], str]
    remove: Callable[[str], str]
    servers: str


_FORMATS = {
    "json": _Format(_parse_json, _add_json, _remove_json, "mcpServers"),
    "toml": _Format(_parse_toml, _add_toml, _remove_toml, "mcp_servers"),
}


def _others(data: dict[str, Any], servers: str) -> dict[str, Any]:
    """Everything in the file but Talkies' own entry (and a servers table left empty)."""

    kept = {name: value for name, value in data.get(servers, {}).items() if name != NAME}
    rest = {key: value for key, value in data.items() if key != servers}
    return {**rest, servers: kept} if kept else rest


def _read(client: Client, path: Path) -> tuple[str, dict[str, Any]]:
    try:
        text = path.read_bytes().decode("utf-8") if path.exists() else ""
        return text, _FORMATS[client.kind].parse(text)
    except (OSError, ValueError) as exc:  # bad JSON, TOML and UTF-8 are all ValueErrors
        reason = exc.strerror if isinstance(exc, OSError) else str(exc)
        raise InstallError(
            f"Couldn't read {path} ({reason}), so it was left as it is. "
            "Fix it, or add Talkies to it yourself:"
        ) from exc


def _changed(client: Client, text: str, command: list[str] | None) -> str:
    """The file's new text, with Talkies in it (or, with no ``command``, out of it), checked to
    hold everything else it did."""

    form = _FORMATS[client.kind]
    before = form.parse(text)
    problem = "Talkies couldn't be put in"
    try:
        updated = form.add(text, command) if command else form.remove(text)
        after = form.parse(updated)
    except (ValueError, IndexError) as exc:
        raise InstallError(problem) from exc
    mine = after.get(form.servers, {}).get(NAME)
    right = (
        isinstance(mine, dict) and {**mine, **entry(command)} == mine if command else mine is None
    )
    if not right or _others(before, form.servers) != _others(after, form.servers):
        raise InstallError(problem)
    return updated


def _write(path: Path, before: str, after: str) -> Path | None:
    """Swap the new text in, whole, and keep the old file beside it; where that is."""

    path = path.resolve()  # a link (a dotfiles folder, say) stays a link
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if path.exists():
        # The assistant may have written it since it was read.
        if path.read_bytes().decode("utf-8", errors="replace") != before:
            raise InstallError(f"{path} changed just now, so it was left as it is. Try again.")
        backup = _back_up(path)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(after.encode("utf-8"))
        if backup:
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return backup


def _back_up(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.before-talkies-{stamp}")
    number = 1
    while backup.exists():
        number += 1
        backup = path.with_name(f"{path.name}.before-talkies-{stamp}-{number}")
    shutil.copy2(path, backup)
    return backup


# Claude Code's own command --------------------------------------------------------------------


def _claude_cli() -> str | None:
    return shutil.which("claude")


def _run_claude(cli: str, arguments: list[str]) -> None:
    try:
        done = subprocess.run(
            [cli, "mcp", *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"Claude Code didn't answer ({exc}).") from exc
    if done.returncode:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise InstallError(f"Claude Code refused: {said[-1] if said else 'it gave no reason'}")


def _claude_plugin(path: Path) -> bool:
    """Whether Talkies' Claude Code plugin is on, which brings the server with it."""

    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    settings = (Path(folder) if folder else path.parent / ".claude") / "settings.json"
    try:
        enabled = json.loads(settings.read_text(encoding="utf-8")).get("enabledPlugins")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(enabled, dict) and any(
        on is True and str(plugin).split("@")[0] == NAME for plugin, on in enabled.items()
    )


# What the command does ------------------------------------------------------------------------


def _present(client: Client, path: Path) -> bool:
    """Whether ``client`` is on this computer, as far as its own folder says."""

    if client.key == "claude-code":
        return path.exists() or (path.parent / ".claude").is_dir()
    return path.exists() or path.parent.is_dir()


def install(client: Client, command: list[str], path: Path | None = None) -> str:
    """Connect ``client`` to Talkies; what was done, for the user."""

    path = path or config_path(client)
    cli = _claude_cli() if client.key == "claude-code" else None
    if not cli and not _present(client, path):
        raise InstallError(
            f"{client.name} doesn't seem to be on this computer (there is no {path.parent}), so "
            "nothing was changed. Once it is, run this again, or add this yourself:"
        )
    text, data = _read(client, path)
    mine = data.get(_FORMATS[client.kind].servers, {}).get(NAME)
    if isinstance(mine, dict) and {**mine, **entry(command)} == mine:
        return f"{client.name} is already connected to Talkies ({path}). Nothing was changed."
    if client.key == "claude-code" and mine is None and _claude_plugin(path):
        return "Claude Code already has the Talkies plugin, which connects it. Nothing was changed."
    if cli and mine is None:
        backup = _back_up(path.resolve()) if path.exists() else None
        _run_claude(cli, ["add", "--scope", "user", NAME, "--", *command])
    else:
        try:
            updated = _changed(client, text, command)
        except InstallError as exc:
            raise InstallError(
                f"{path} is laid out in a way this can't change safely, so it was left as it "
                "is. Add this yourself:"
            ) from exc
        backup = _write(path, text, updated)
    lines = [f"{client.name} can now read Talkies ({path})."]
    if backup:
        lines.append(f"The file as it was: {backup}")
    lines += [
        client.restart,
        "What it reads from your meetings becomes part of your chat with it, so it goes to the "
        "company that runs its model. Meetings marked private are never read.",
    ]
    return "\n".join(lines)


def remove(client: Client, path: Path | None = None) -> str:
    """Disconnect ``client`` from Talkies; what was done, for the user."""

    path = path or config_path(client)
    text, data = _read(client, path)
    if NAME not in data.get(_FORMATS[client.kind].servers, {}):
        return f"{client.name} isn't connected to Talkies in {path}. Nothing was changed."
    cli = _claude_cli() if client.key == "claude-code" else None
    if cli:
        backup: Path | None = _back_up(path.resolve())
        _run_claude(cli, ["remove", "--scope", "user", NAME])
    else:
        try:
            updated = _changed(client, text, None)
        except InstallError as exc:
            raise InstallError(
                f"{path} is laid out in a way this can't change safely, so it was left as it "
                f"is. Take the {NAME} server out yourself. It was added as:"
            ) from exc
        backup = _write(path, text, updated)
    return f"{client.name} no longer reads Talkies ({path}).\nThe file as it was: {backup}"


def run(key: str, *, printing: bool = False, removing: bool = False) -> int:
    """The command itself. The status is 1 when nothing could be done."""

    import sys

    client = CLIENTS[key]
    command = server_command()
    if printing:
        print(f"Add to {config_path(client)}:", file=sys.stderr)
        print(snippet(client, command), end="")
        return 0
    try:
        print(remove(client) if removing else install(client, command))
    except InstallError as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        if str(exc).endswith(":"):
            print(file=sys.stderr)
            print(snippet(client, command), end="", file=sys.stderr)
        return 1
    return 0
