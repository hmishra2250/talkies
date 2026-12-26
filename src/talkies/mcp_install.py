"""``talkies mcp install <client>``: connect Talkies to an AI assistant on this computer. Settings
› Connections does the same with a button (connections.py), as does a step of setup.

Each assistant keeps the MCP servers it starts in a file of its own, and that file is the user's:
it holds their other servers, sometimes their keys, sometimes comments. So the entry is put in as
text, where it belongs, and nothing else in the file moves. The result is read back before it is
written: if anything but Talkies' own entry would differ, or the file can't be read at all, it is
left alone and the user is given the lines to add themselves. The file as it was is kept beside
it first.

Nothing is changed before the user has seen the change and said yes: which file, and the lines
that come and go, or the command that would be run. An assistant running this for them has no
terminal to answer in, so it is shown the change and told to ask; ``--yes`` is for after that.

Claude Code is asked to do it itself (``claude mcp add``) when its command is here, as it writes
its file while it runs.

With ``--folder`` it is for one project, the current directory, and gives only what is in that
folder (wall.py). Claude Code is asked to write the project's own file; for the others the lines are
shown, and nothing is written.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .platform import IS_MACOS
from .shell_command import MOVE_FIRST, passing, placed

NAME = "talkies"
CLI_TIMEOUT = 60
LATER = "To do it later: talkies mcp install, or Connections in Talkies' settings."
WHAT_IT_READS = (
    "What it reads from your meetings becomes part of your chat with it, so it goes to the "
    "company that runs its model. Meetings marked private are never read."
)


class InstallError(Exception):
    """Why nothing was changed, in words for the user; ``lines`` is what to put in by hand."""

    def __init__(self, why: str, lines: str = "") -> None:
        super().__init__(why)
        self.lines = lines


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
    app grid don't have the shell's PATH. The script Settings puts in ~/.local/bin, where it is:
    that goes on leading here when the app is moved."""

    script = placed()
    return [str(script), "mcp"] if script else _own_command()


def _own_command() -> list[str]:
    """The same, by where this Talkies is now."""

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
    """What to add by hand, to a file laid out as usual."""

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
    top = _skip(text, 0)
    outer = _members(text, top)[0]
    servers = _find(outer, "mcpServers")
    if servers is None:
        return text
    members = _members(text, servers[2])[0]
    index = next((i for i, member in enumerate(members) if member[0] == NAME), None)
    if index is None:
        return text
    if len(members) == 1 and [member[0] for member in outer].count("mcpServers") == 1:
        # Talkies alone: the list goes too, which is there for it.
        return _without(text, top, outer.index(servers))
    return _without(text, servers[2], index)


def _without(text: str, start: int, index: int) -> str:
    """``text`` without one member of the object at ``start``, by its place in it."""

    members, end = _members(text, start)
    if index + 1 < len(members):  # with the comma after it
        return text[: members[index][1]] + text[members[index + 1][1] :]
    if index:  # the last one: with the comma before it
        return text[: members[index - 1][3]] + text[members[index][3] :]
    return text[: start + 1] + text[end:]


# Codex's TOML file ----------------------------------------------------------------------------

_KEY = r"""(?:"{0}"|'{0}'|{0})"""
_MINE = r"\s*\.\s*".join((_KEY.format("mcp_servers"), _KEY.format(NAME)))
_MY_TABLE = re.compile(rf"(?m)^[ \t]*\[\s*{_MINE}\s*(?:\.[^\]\n]*)?\][ \t]*(?:#[^\n]*)?(?:\n|$)")
_ANY_TABLE = re.compile(r"(?m)^[ \t]*\[")
_IN_BRACES = re.compile(rf"(?m)^[ \t]*{_KEY.format('mcp_servers')}[ \t]*=[ \t]*\{{")


def _toml_table(command: list[str]) -> str:
    # A JSON string is a TOML basic string, escapes included.
    def quoted(value: object) -> str:
        return json.dumps(value, ensure_ascii=False)

    args = ", ".join(quoted(arg) for arg in command[1:])
    return f"[mcp_servers.{NAME}]\ncommand = {quoted(command[0])}\nargs = [{args}]\n"


def _by_hand(client: Client, text: str, command: list[str]) -> tuple[str, str]:
    """What to do to this very file, and the lines for it. Codex reads its servers written as
    tables or inside braces, and a table added to a file with braces makes all of it unreadable."""

    servers = _FORMATS[client.kind].parse(text).get(_FORMATS[client.kind].servers, {})
    if client.kind != "toml" or not (servers and NAME in servers or _IN_BRACES.search(text)):
        return "Add this yourself:", snippet(client, command)
    _header, *lines = _toml_table(command).splitlines()
    if _MY_TABLE.search(text):
        return f"In [mcp_servers.{NAME}], make command and args these:", "\n".join(lines) + "\n"
    inline = f"{NAME} = {{ {', '.join(lines)} }}\n"
    if NAME in servers:
        return f"Make the {NAME} server in it this:", inline
    return "Add this yourself, inside the braces of mcp_servers with a comma between:", inline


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
    """A dated copy beside it, or the one there is already of the file as it is now."""

    now = path.read_bytes()
    for copy in sorted(path.parent.glob(f"{path.name}.before-talkies-*"), reverse=True):
        with contextlib.suppress(OSError):
            if copy.read_bytes() == now:
                return copy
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
    """Its command, also when an app opened from the Dock asks, whose PATH is short."""

    from .llm.cli import find_cli

    return find_cli("claude")


def _run_claude(asks: tuple[str, ...]) -> None:
    try:
        done = subprocess.run(
            asks,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT,
            check=False,
            # It only changes a file: without this it would also look for an update and report on
            # itself (as in llm.cli.child_env).
            env={
                **os.environ,
                "PATH": os.pathsep.join((os.path.dirname(asks[0]), os.environ.get("PATH", ""))),
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            },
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

    try:
        if client.key == "claude-code":
            return path.exists() or (path.parent / ".claude").is_dir()
        return path.exists() or path.parent.is_dir()
    except PermissionError:  # it is, in a folder this account can't enter: reading it says so
        return True


@dataclass(frozen=True, slots=True)
class Change:
    """One change to an assistant's file, worked out but not made."""

    path: Path
    shown: str  # the change itself, for the user to say yes or no to
    done: str  # what to say once it is made
    before: str = ""
    after: str = ""
    asks: tuple[str, ...] = ()  # the assistant's own command, which writes the file instead
    by_hand: tuple[str, str] = ("", "")  # what to do where the file can't be written, and lines

    def make(self) -> str:
        """Make it; what was done, for the user."""

        try:
            if self.asks:
                path = self.path.resolve()
                backup = _back_up(path) if path.exists() else None
                try:
                    _run_claude(self.asks)
                except InstallError as exc:
                    how, lines = self.by_hand
                    raise InstallError(f"{str(exc).rstrip('.')}. {how}", lines) from exc
            else:
                backup = _write(self.path, self.before, self.after)
        except OSError as exc:
            how, lines = self.by_hand
            raise InstallError(
                f"Couldn't change {self.path} ({exc.strerror}), so it was left as it is. {how}",
                lines,
            ) from exc
        first, *rest = self.done.splitlines()
        return "\n".join([first, *([f"The file as it was: {backup}"] if backup else []), *rest])


def _limited(mine: Any) -> int | None:
    """Where an entry's arguments limit it to some folders; None when it reads everything."""

    args = mine.get("args") if isinstance(mine, dict) else None
    found = enumerate(args if isinstance(args, list) else [])
    return next((at for at, arg in found if str(arg).startswith("--folder")), None)


def _leads_here(mine: Any, command: list[str]) -> bool:
    """Whether an entry starts this Talkies, by whichever of its names: ~/.local/bin/talkies and
    what that links to are one program. One limited to some folders does: connecting must not open
    it to everything."""

    if not isinstance(mine, dict):
        return False
    if (limit := _limited(mine)) is not None:
        mine = {**mine, "args": mine["args"][:limit]}
    if {**mine, **entry(command)} == mine:
        return True
    program, args = mine.get("command"), mine.get("args")
    if not isinstance(program, str) or not isinstance(args, list):
        return False
    found = shutil.which(os.path.expanduser(program))
    if found and args == ["mcp"] and Path(found) == placed():
        return True  # the script Settings puts in ~/.local/bin, which runs this Talkies
    for ours in (command, _own_command()):
        # Without -B or with it (platform.python_command) is no other place.
        same = ["-I" if arg == "-IB" else arg for arg in args] == [
            "-I" if arg == "-IB" else arg for arg in ours[1:]
        ]
        if same and found and os.path.realpath(found) == os.path.realpath(ours[0]):
            return True
    return False


def _asking(path: Path, asks: tuple[str, ...], done: str, by_hand: tuple[str, str]) -> Change:
    shown = f"This would run:\n\n    {shlex.join(asks)}\n\nwhich changes {path}."
    return Change(path, shown, done, asks=asks, by_hand=by_hand)


def _runs(mine: Any) -> str:
    """The command an entry starts, in one line."""

    if not isinstance(mine, dict):
        return "nothing"
    args = mine.get("args")
    words = [mine.get("command", ""), *(args if isinstance(args, list) else [])]
    return shlex.join(str(word) for word in words)


def _added(before: str, after: str) -> str:
    """What ``after`` has that ``before`` doesn't, and nothing around it: an assistant reads this
    too, and the line next to it may hold the key of another server."""

    start = len(os.path.commonprefix((before, after)))
    rest = before[start:]
    end = len(os.path.commonprefix((rest[::-1], after[start:][::-1])))
    lines = after[start : len(after) - end].lstrip(",").strip("\n").splitlines()
    return textwrap.indent(textwrap.dedent("\n".join(lines)).strip(), "    ")


def plan(client: Client, command: list[str], path: Path | None = None) -> Change | str:
    """How to connect ``client`` to Talkies, or why there is nothing to do."""

    path = path or config_path(client)
    cli = _claude_cli() if client.key == "claude-code" else None
    if not cli and not _present(client, path):
        raise InstallError(
            f"{client.name} doesn't seem to be on this computer (there is no {path.parent}), so "
            "nothing was changed. Once it is, run this again, or add this yourself:",
            snippet(client, command),
        )
    text, data = _read(client, path)
    mine = data.get(_FORMATS[client.kind].servers, {}).get(NAME)
    if _leads_here(mine, command):
        only = "" if _limited(mine) is None else ", for some folders only"
        return f"{client.name} is already connected to Talkies{only} ({path}). Nothing was changed."
    if (limit := _limited(mine)) is not None:  # another Talkies, for the same folders only
        command = [*command, *mine["args"][limit:]]
    if client.key == "claude-code" and mine is None and _claude_plugin(path):
        return "Claude Code already has the Talkies plugin, which connects it. Nothing was changed."
    done = "\n".join(
        (
            f"{client.name} can now read Talkies ({path}).",
            client.restart,
            WHAT_IT_READS,
        )
    )
    how, lines = by_hand = _by_hand(client, text, command)
    if cli and mine is None:
        asks = (cli, "mcp", "add", "--scope", "user", NAME, "--", *command)
        return _asking(path, asks, done, by_hand)
    try:
        updated = _changed(client, text, command)
    except InstallError as exc:
        raise InstallError(
            f"{path} is laid out in a way this can't change safely, so it was left as it is. {how}",
            lines,
        ) from exc
    if mine is None:
        shown = f"This would be added to {path}:\n\n{_added(text, updated)}"
    else:
        shown = (
            f"{path} already has a {NAME} server. What it starts would change:\n\n"
            f"    from  {_runs(mine)}\n    to    {_runs(entry(command))}"
        )
    return Change(path, shown, done, text, updated, by_hand=by_hand)


def plan_removal(client: Client, path: Path | None = None) -> Change | str:
    """How to disconnect ``client`` from Talkies, or why there is nothing to do."""

    path = path or config_path(client)
    text, data = _read(client, path)
    servers = data.get(_FORMATS[client.kind].servers, {})
    if NAME not in servers:
        return f"{client.name} isn't connected to Talkies in {path}. Nothing was changed."
    done = f"{client.name} no longer reads Talkies ({path})."
    how, lines = by_hand = (
        f"Take the {NAME} server out yourself. It starts:",
        f"{_runs(servers[NAME])}\n",
    )
    cli = _claude_cli() if client.key == "claude-code" else None
    if cli:
        return _asking(path, (cli, "mcp", "remove", "--scope", "user", NAME), done, by_hand)
    try:
        updated = _changed(client, text, None)
    except InstallError as exc:
        raise InstallError(
            f"{path} is laid out in a way this can't change safely, so it was left as it is. {how}",
            lines,
        ) from exc
    shown = (
        f"The {NAME} server would be taken out of {path}, with everything set for it. It "
        f"starts:\n\n    {_runs(servers[NAME])}"
    )
    return Change(path, shown, done, text, updated, by_hand=by_hand)


def state(client: Client, command: list[str], path: Path | None = None) -> dict[str, str]:
    """How ``client`` stands, for a list of them: {"id", "name", "state", "path"}, where state is

    "absent"      not on this computer
    "off"         here, and not connected; "change" is what connecting would do, word for word
    "on"          connected to this Talkies
    "plugin"      connected by the Claude Code plugin, which is taken out in Claude Code
    "older"       connected to a Talkies in another place: "starts" is what it runs
    "unreadable"  its file can't be read or safely changed: "why", and "change" the lines to add

    Its files are read to find out, and the assistant itself isn't asked.
    """

    path = path or config_path(client)
    said = {"id": client.key, "name": client.name, "path": str(path)}
    if not _present(client, path) and not (client.key == "claude-code" and _claude_cli()):
        return {**said, "state": "absent"}
    try:
        servers = _read(client, path)[1].get(_FORMATS[client.kind].servers, {})
        change = plan(client, command, path)
    except InstallError as exc:
        return {
            **said,
            "state": "unreadable",
            "why": str(exc),
            "change": exc.lines or snippet(client, command),
        }
    if isinstance(change, str):
        return {**said, "state": "on" if NAME in servers else "plugin"}
    if NAME in servers:
        return {**said, "state": "older", "starts": _runs(servers[NAME]), "change": change.shown}
    return {**said, "state": "off", "change": change.shown}


def states(command: list[str] | None = None) -> list[dict[str, str]]:
    command = command or server_command()
    return [state(client, command) for client in CLIENTS.values()]


def connect(key: str) -> str:
    """Connect one now, the user having been shown where it is written; what was done."""

    if passing():
        raise InstallError(MOVE_FIRST)
    client = CLIENTS[key]
    change = plan(client, server_command())
    return change if isinstance(change, str) else change.make()


def disconnect(key: str) -> str:
    change = plan_removal(CLIENTS[key])
    return change if isinstance(change, str) else change.make()


def connected() -> list[tuple[Client, Path]]:
    """Those with an entry for a Talkies, this one or another, and the file it is in."""

    found = []
    for client in CLIENTS.values():
        path = config_path(client)
        with contextlib.suppress(InstallError):
            if NAME in _read(client, path)[1].get(_FORMATS[client.kind].servers, {}):
                found.append((client, path))
    return found


def _at_a_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _agreed() -> bool:
    try:
        return input("Go ahead? [y/N] ").strip().lower() in {"y", "yes"}
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _together(names: list[str]) -> str:
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def offer() -> int:
    """``talkies mcp install`` alone, which the source installers end with: every assistant here
    that isn't connected, asked about one after another."""

    now = states()
    waiting = [one for one in now if one["state"] in {"off", "older"}]
    done = [one["name"] for one in now if one["state"] in {"on", "plugin"}]
    if done:
        print(f"{_together(done)} {'is' if len(done) == 1 else 'are'} connected to Talkies.")
    if not waiting:
        if not done:
            names = _together([client.name for client in CLIENTS.values()])
            print(f"{names} can read Talkies once connected. None of them is on this computer.")
            print(LATER)
        return 0
    names = _together([one["name"] for one in waiting])
    print(
        f"{names} {'is' if len(waiting) == 1 else 'are'} on this computer, and can look things up "
        f"in Talkies once connected.\n{WHAT_IT_READS}"
    )
    if _at_a_terminal():
        for one in waiting:
            print(f"\n{one['name']}")
            run(one["id"])
        print(f"\n{LATER}")
    else:
        print("To connect one, which shows the change and asks first:")
        for one in waiting:
            print(f"  talkies mcp install {one['id']}")
    return 0


def run(key: str, *, printing: bool = False, removing: bool = False, yes: bool = False) -> int:
    """The command itself. The status is 1 when nothing could be done, or nothing was as nobody
    has said yes yet."""

    if passing() and not removing:  # what it wrote would lead nowhere tomorrow
        print(f"talkies: {MOVE_FIRST}", file=sys.stderr)
        return 1
    client = CLIENTS[key]
    command = server_command()
    if printing:
        path = config_path(client)
        how, lines = f"Add to {path}:", snippet(client, command)
        with contextlib.suppress(InstallError):  # a file it can't read: the usual lines
            if lines != (right := _by_hand(client, _read(client, path)[0], command))[1]:
                how, lines = f"{path}: {right[0]}", right[1]
        print(how, file=sys.stderr)
        print(lines, end="")
        return 0
    try:
        return _made(plan_removal(client) if removing else plan(client, command), yes=yes)
    except InstallError as exc:
        return _refused(exc, snippet(client, command))


def _made(change: Change | str, *, yes: bool) -> int:
    """Show the change, ask, and make it."""

    if isinstance(change, str):
        print(change)
        return 0
    print(change.shown, end="\n\n", flush=True)
    if not yes:
        if not _at_a_terminal():
            print(
                "Nothing was changed. If the user agrees to this, run it again with --yes.",
                file=sys.stderr,
            )
            return 1
        if not _agreed():
            print("Nothing was changed.")
            return 1
    print(change.make())
    return 0


def _refused(exc: InstallError, lines: str) -> int:
    print(f"talkies: {exc}", file=sys.stderr)
    if str(exc).endswith(":"):
        print(file=sys.stderr)
        print(exc.lines or lines, end="", file=sys.stderr)
    return 1


# For one project, and only what is in some folders -------------------------------------------

# Where each looks for the servers of the project it is opened in. Claude Desktop has no projects
# with servers of their own.
PROJECT_FILES = {
    "claude-code": ".mcp.json",
    "codex": ".codex/config.toml",
    "cursor": ".cursor/mcp.json",
}


def _reads_all(client: Client, here: Path) -> str:
    """That ``client`` is also connected in a way that nothing limits; or ""."""

    path = config_path(client)
    with contextlib.suppress(InstallError, AttributeError):  # one not laid out as it is by now
        data = _read(client, path)[1]
        # What `claude mcp add` alone makes: for this project too, and it comes before .mcp.json.
        own = data.get("projects", {}).get(str(here), {}).get("mcpServers", {}).get(NAME)
        if own is not None and _limited(own) is None:
            return (
                f"{client.name} has a {NAME} server of your own for this project, which it uses "
                f"instead and which reads every folder. To end that: "
                f"claude mcp remove --scope local {NAME}"
            )
        mine = data.get(_FORMATS[client.kind].servers, {}).get(NAME)
        if mine is not None and _limited(mine) is None:
            return (
                f"{client.name} is also connected for all your projects, and reads every folder "
                f"there. To end that: talkies mcp install {client.key} --remove"
            )
    if client.key == "claude-code" and _claude_plugin(path):
        return (
            "Claude Code also has the Talkies plugin, which reads every folder in every project, "
            "this one too. Turn the plugin off with /plugin."
        )
    return ""


def plan_for_project(folders: list[str], command: list[str], here: Path) -> Change | str:
    """How to connect Claude Code in the project at ``here``, through its own command."""

    client = CLIENTS["claude-code"]
    path = here / PROJECT_FILES[client.key]
    mine = _read(client, path)[1].get("mcpServers", {}).get(NAME)
    only = _together([f"“{name}”" for name in folders])
    if mine is not None:
        if {**mine, **entry(command)} == mine:
            return f"{client.name} is already connected to {only} here ({path})."
        raise InstallError(
            f"{path} already has a {NAME} server, so it was left as it is. It starts:\n\n"
            f"    {_runs(mine)}\n\nMake its command and args these yourself:",
            snippet(client, command),
        )
    how, lines = by_hand = f"Add this to {path} yourself:", snippet(client, command)
    cli = _claude_cli()
    if not cli:
        raise InstallError(f"The claude command isn't here, so nothing was changed. {how}", lines)
    done = "\n".join(
        (
            f"In this project, {client.name} can now read what is in {only} ({path}).",
            "Start a new session here, and allow the server when it asks.",
            "The file names the folder: keep it out of a repository that others read.",
            WHAT_IT_READS,
        )
    )
    asks = (cli, "mcp", "add", "--scope", "project", NAME, "--", *command)
    return _asking(path, asks, done, by_hand)


def run_for_project(
    key: str, folders: list[str], *, printing: bool = False, yes: bool = False
) -> int:
    """``talkies mcp install ASSISTANT --folder NAME``."""

    from .config import state_dir
    from .wall import Walled

    if passing():
        print(f"talkies: {MOVE_FIRST}", file=sys.stderr)
        return 1
    client, here = CLIENTS[key], Path.cwd()
    folders = [" ".join(name.split()) for name in folders]
    history = state_dir() / "history.sqlite3"
    missing = Walled(history, folders).missing() if history.exists() else folders
    if missing:
        names = " or ".join(f"“{name}”" for name in missing)
        print(
            f"talkies: There is no folder called {names}, so nothing was changed. "
            "talkies folders lists them.",
            file=sys.stderr,
        )
        return 1
    command = [*server_command(), *(part for name in folders for part in ("--folder", name))]
    if printing or key != "claude-code":
        if where := PROJECT_FILES.get(key):
            how = f"Add this to {here / where}, for this project only:"
        else:
            how = (
                f"{client.name} has no settings for one project: with this in {config_path(client)}"
                ", everything you ask it is limited to that:"
            )
        print(how, file=sys.stderr)
        print(snippet(client, command), end="")
        if where and (also := _reads_all(client, here)):
            print(f"\n{also}", file=sys.stderr)
        return 0
    try:
        change = plan_for_project(folders, command, here)
        status = _made(change, yes=yes)
    except InstallError as exc:
        status = _refused(exc, snippet(client, command))
    if also := _reads_all(client, here):
        print(f"\n{also}")
    return status
