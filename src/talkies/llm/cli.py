"""Subscription CLIs as note writers: Claude Code (``claude -p``) and OpenAI Codex (``codex exec``).

The owner already pays for these and is signed in to them on this computer. Both are agents that
can run commands and read files, and a transcript can carry instructions someone said aloud, so
every run is boxed in:

- it starts in a fresh, empty folder of its own (0700), removed afterwards;
- the transcript goes on stdin, never in argv, which other users on the computer can see;
- every tool is turned off (Claude), or the run is killed the moment one is used (Codex, whose
  tools can't be turned off; its sandbox is read-only);
- its environment is built from an allowlist (ALLOWED_ENV), so the subscription is used, and
  not a stray API key or another provider (Bedrock, Vertex, Foundry) configured for other work;
- it has a time limit, and its whole process group is killed when that runs out.

Errors carry what the CLI said on stderr or in its JSON, never the prompt.

A meeting's chat (chat.py) is the one use that keeps a session between runs: each chat has a
folder of its own (0700, empty, the CLIs key their sessions by folder), the first turn starts a
session and later turns resume it (``converse``), and clearing the chat deletes the session
from the CLI's history (``forget_session``). Every other part of the box above still holds.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import outbound
from ..config import state_dir
from .base import ProviderError, SendingOff, SessionMissing, ToolUseAttempted

LOG = logging.getLogger(__name__)

# Called with the run's kill, just before the prompt goes to the CLI; returns what to call when
# the run ends (see run_cli).
Gate = Callable[[Callable[[], None]], Callable[[], None]]

# The CLI's environment holds these variables alone. Anything else could change where the
# transcript goes or who pays for it: an API key in place of the subscription, another server
# (ANTHROPIC_BASE_URL), or another company altogether (CLAUDE_CODE_USE_BEDROCK with AWS_*
# credentials, CLAUDE_CODE_USE_VERTEX, CLAUDE_CODE_USE_FOUNDRY), unlike what Settings says.
ALLOWED_ENV = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "TMPDIR",
        "TERM",
        "TZ",
        # Where each CLI keeps its sign-in, when its owner moved it.
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        # Linux: the keyring (Secret Service, over D-Bus) a sign-in may be kept in.
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        # A network that reaches Anthropic or OpenAI only through a proxy, or that inspects
        # TLS with its own certificate authority. Neither changes where the request goes.
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
        "NODE_EXTRA_CA_CERTS",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)
ALLOWED_ENV_PREFIXES: tuple[str, ...] = ("LC_",)
# Keys that would make a CLI bill an API account (or talk to another server) in place of the
# subscription it is signed in with; none is in ALLOWED_ENV.
SCRUBBED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "CODEX_API_KEY",
)
# Where the CLIs install themselves; the daemon's PATH (launchd, systemd) is often just
# /usr/bin:/bin, so these are looked in too.
INSTALL_DIRS = (
    "~/.local/bin",
    "~/.claude/local",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.npm-global/bin",
    "~/.bun/bin",
    "~/.volta/bin",
)
# Node version managers keep a bin folder per Node version; Codex installed with npm under nvm
# lives in one of them. Newest version first.
NODE_VERSION_GLOBS = (
    "~/.nvm/versions/node/*/bin",
    "~/.local/share/fnm/node-versions/*/installation/bin",
)


def _version_key(folder: Path) -> tuple[int, ...]:
    name = folder.parent.name if folder.parent.name != "installation" else folder.parent.parent.name
    return tuple(int(part) for part in name.lstrip("v").split(".") if part.isdigit())


def node_bin_dirs(globs: tuple[str, ...] = NODE_VERSION_GLOBS) -> tuple[str, ...]:
    """The nvm and fnm bin folders, newest Node first."""

    found: list[Path] = []
    for pattern in globs:
        root = Path(pattern.split("*", 1)[0]).expanduser()
        rest = pattern.split("*", 1)[1].lstrip("/")
        if root.is_dir():
            found.extend(path for path in root.glob(f"*/{rest}") if path.is_dir())
    return tuple(str(path) for path in sorted(found, key=_version_key, reverse=True))


# A cloud model reads a whole hour-long meeting (about 60k characters) at once; past this a
# meeting is still written up in parts.
CLOUD_WINDOW_CHARS = 150_000


def find_cli(
    name: str,
    *,
    which: Callable[[str], str | None] = shutil.which,
    install_dirs: tuple[str, ...] = INSTALL_DIRS,
) -> str | None:
    """The CLI's full path: on PATH, or where it installs itself; None if it isn't installed."""

    found = which(name)
    if found:
        return found
    for folder in install_dirs:
        candidate = Path(folder).expanduser() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    # Under nvm or fnm each Node version has its own copy, and the newest Node can hold an old
    # one: take the copy that reports the highest version.
    copies = [
        str(Path(folder) / name)
        for folder in node_bin_dirs()
        if (Path(folder) / name).is_file() and os.access(Path(folder) / name, os.X_OK)
    ]
    if len(copies) > 1:
        copies.sort(key=_tool_version, reverse=True)
    return copies[0] if copies else None


def _tool_version(executable: str) -> tuple[int, ...]:
    """``codex --version`` as numbers ("codex-cli 0.172.0" -> (0, 172, 0)); () if it fails."""

    try:
        done = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            env=child_env(executable),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    words = (done.stdout or "").split()
    numbers = words[-1].split(".") if words else []
    return tuple(int(part) for part in numbers if part.isdigit())


def child_env(executable: str, environ: dict[str, str] | None = None) -> dict[str, str]:
    """The CLI's environment: ours, ALLOWED_ENV alone, with its own folder on PATH (Codex is a
    node script that needs ``node`` from beside it)."""

    env = {
        key: value
        for key, value in (os.environ if environ is None else environ).items()
        if (key in ALLOWED_ENV or key.startswith(ALLOWED_ENV_PREFIXES)) and key not in SCRUBBED_ENV
    }
    folders = [str(Path(executable).parent)]
    folders += [str(Path(folder).expanduser()) for folder in INSTALL_DIRS]
    path = [part for part in env.get("PATH", "/usr/bin:/bin").split(os.pathsep) if part]
    env["PATH"] = os.pathsep.join(dict.fromkeys(folders + path))
    # What Claude Code sends besides the prompt (telemetry, error reports, its update check) is
    # turned off: the settings files that would say so aren't read (--setting-sources).
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def _last_line(text: str, limit: int = 300) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:limit] if lines else ""


# What a CLI says when the session it was asked to resume isn't there (deleted, expired, or
# made in another folder): Claude Code "No conversation found with session ID: ...", Codex
# "thread/resume failed: no rollout found for thread id ...".
SESSION_MISSING = re.compile(
    r"no conversation found|no rollout found|thread not found|session not found", re.IGNORECASE
)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def claude_home(environ: dict[str, str] | None = None) -> Path:
    """Where Claude Code keeps its sessions: $CLAUDE_CONFIG_DIR, or ~/.claude."""

    env = os.environ if environ is None else environ
    return Path(env.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()


def codex_home(environ: dict[str, str] | None = None) -> Path:
    """Where Codex keeps its sessions: $CODEX_HOME, or ~/.codex."""

    env = os.environ if environ is None else environ
    return Path(env.get("CODEX_HOME") or "~/.codex").expanduser()


def claude_project_dir(folder: Path, environ: dict[str, str] | None = None) -> Path:
    """The folder Claude Code keeps the sessions started in ``folder`` in: its real path with
    every character but letters and digits made a dash (/Users/a/.x -> -Users-a--x)."""

    slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(folder))
    return claude_home(environ) / "projects" / slug


def _same_folder(cwd: object, folder: Path) -> bool:
    return isinstance(cwd, str) and bool(cwd) and os.path.realpath(cwd) == os.path.realpath(folder)


def _file_cwd(path: Path, lines: int = 40) -> str | None:
    """The folder a CLI's session file says it ran in (the first line that names one)."""

    try:
        with path.open(encoding="utf-8") as handle:
            for _ in range(lines):
                line = handle.readline()
                if not line:
                    break
                with contextlib.suppress(ValueError):
                    item = json.loads(line)
                    if isinstance(item, dict):
                        found = item.get("cwd") or (item.get("payload") or {}).get("cwd")
                        if isinstance(found, str) and found:
                            return found
    except (OSError, AttributeError):
        return None
    return None


def _codex_rows(session_id: str, home: Path) -> list[str]:
    """The folders Codex's session list says ``session_id`` ran in (read-only)."""

    found: list[str] = []
    for database in sorted(home.glob("state_*.sqlite")):
        try:
            with contextlib.closing(
                sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=2)
            ) as db:
                found += [
                    str(row[0])
                    for row in db.execute("SELECT cwd FROM threads WHERE id = ?", (session_id,))
                ]
        except sqlite3.Error:
            continue
    return found


def _session_missing(*texts: str) -> bool:
    return any(SESSION_MISSING.search(text or "") for text in texts)


def run_cli(
    argv: list[str],
    prompt: str,
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    on_line: Callable[[str], None] | None = None,
    gate: Gate | None = None,
    who: str = "",
    via: str = "",
) -> tuple[int, str, str]:
    """Run ``argv`` in ``cwd`` with ``prompt`` on stdin; (exit code, stdout, stderr).

    ``who`` is the company the prompt goes to and ``via`` the program, for the record of what
    left this computer (outbound.py); what it is for comes with ``gate`` (outbound.about). With
    "Never send anything" on, or when it can't be recorded, the prompt isn't given to the CLI
    and SendingOff is raised.

    ``on_line`` sees each line of stdout as it arrives; if it raises, the run is killed and the
    error raised here. Past ``timeout`` seconds the run is killed and ProviderError raised.
    ``gate`` is called with a function that kills the run, once the CLI has started and just
    before the prompt is written to it: it raises to stop the run there (the meeting was made
    private as the CLI started), and returns what to call when the run ends.
    """

    trip = outbound.to_company(gate, prompt, who=who or Path(argv[0]).name, via=via)
    try:
        outbound.check(trip)  # before it starts: a CLI signs in as it does
    except outbound.Blocked as exc:
        raise SendingOff(str(exc)) from None
    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        # Its own process group, so a kill takes what it started (node, a shell) too.
        start_new_session=True,
    )
    timed_out = threading.Event()

    def kill() -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)

    def expire() -> None:
        timed_out.set()
        kill()

    def feed() -> None:
        # A long transcript is more than a pipe holds: written while stdout is read.
        try:
            assert process.stdin is not None
            process.stdin.write(prompt)
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    errors: list[str] = []

    def drain() -> None:
        assert process.stderr is not None
        errors.append(process.stderr.read())

    ending = contextlib.ExitStack()  # what is undone, or written down, when the run ends
    try:
        if gate is not None:
            ending.callback(gate(kill))
        # Written down now: nothing has been given to the CLI yet.
        going = ending.enter_context(outbound.leave(trip, left=False))
        going.stop = kill
        # Turned on since the first look, perhaps before this run was there to be stopped.
        if outbound.never():
            raise SendingOff(outbound.refusal(trip.kind))
        going.left = True
    except BaseException as exc:
        kill()
        process.wait()
        ending.close()
        if isinstance(exc, outbound.Blocked):
            raise SendingOff(str(exc)) from None
        raise
    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    writer = threading.Thread(target=feed, name="talkies-llm-stdin", daemon=True)
    reader = threading.Thread(target=drain, name="talkies-llm-stderr", daemon=True)
    timer.start()
    writer.start()
    reader.start()
    lines: list[str] = []
    try:
        assert process.stdout is not None
        for line in process.stdout:
            lines.append(line)
            if on_line is not None:
                on_line(line)
        process.wait()
        going.failed = timed_out.is_set() or process.returncode != 0
    except BaseException:
        going.failed = True
        kill()
        process.wait()
        raise
    finally:
        timer.cancel()
        ending.close()
        writer.join(timeout=5)
        reader.join(timeout=5)
    if timed_out.is_set():
        raise ProviderError(f"No answer within {timeout:.0f} seconds; stopped it")
    return process.returncode, "".join(lines), "".join(errors)


class _CLIProvider:
    id = ""
    name = ""
    program = ""
    company = ""
    plan = ""
    default_model = ""  # the CLI's own default
    cloud = True
    window_chars = CLOUD_WINDOW_CHARS

    def __init__(self, executable: str, *, model: str = "") -> None:
        self.executable = executable
        self.model = model.strip() or self.default_model

    @property
    def consent(self) -> str:
        consent = (
            f"Meeting transcripts, and the notes you typed in them, are sent to {self.company} "
            f"({self.name}) when you write up notes."
        )
        return f"{consent} {self.caveat}" if self.caveat else consent

    @property
    def caveat(self) -> str:
        """What else the user should know before choosing this CLI, for any use."""
        return ""

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.id,
            "server": self.program,
            "model": self.name,
            "cloud": True,
            "destination": self.company,
        }

    @property
    def summary_label(self) -> str:
        model = f" {self.model}" if self.model else ""
        return f"{self.name}{model} via {self.program}"

    def complete(
        self, system: str, prompt: str, *, timeout: float, gate: Gate | None = None
    ) -> str:
        # A fresh, empty folder per run: nothing of the user's for the agent to find.
        base = Path(tempfile.mkdtemp(prefix="talkies-llm-"))
        try:
            work = base / "work"
            work.mkdir(mode=0o700)
            text = self._run(system, prompt, base=base, work=work, timeout=timeout, gate=gate)
        finally:
            shutil.rmtree(base, ignore_errors=True)
        text = text.strip()
        if not text:
            raise ProviderError(f"{self.program} returned an empty reply")
        return text

    def _run(
        self,
        system: str,
        prompt: str,
        *,
        base: Path,
        work: Path,
        timeout: float,
        gate: Gate | None = None,
    ) -> str:
        raise NotImplementedError

    # A meeting's chat: a session kept between runs -----------------------------------------

    @property
    def chat_consent(self) -> str:
        """What the user agrees to before a meeting's first chat with this CLI."""

        consent = (
            f"The meeting's transcript, your notes and your questions are sent to "
            f"{self.company} ({self.name}) when you chat about it."
        )
        return " ".join(part for part in (consent, self.caveat, self.history_note) if part)

    @property
    def history_note(self) -> str:
        """Where the CLI keeps a chat's session on this computer."""
        return ""

    def converse(
        self,
        system: str,
        prompt: str,
        *,
        session_id: str | None,
        folder: Path,
        timeout: float,
        gate: Gate | None = None,
        started: Callable[[str], None] | None = None,
    ) -> tuple[str, str]:
        """One turn of a chat: (the reply, the session's id). With ``session_id`` the session
        is resumed (SessionMissing if it can't be); without, a new one is started, with
        ``system`` as its instructions, and ``started`` told its id as soon as it is known
        (so a run stopped halfway still leaves a session that can be deleted). ``folder`` is
        the chat's own: the same every turn."""

        if session_id is not None and not UUID.match(session_id):
            raise SessionMissing(f"{self.program} has no session {session_id[:40]!r}")
        text, session = self._converse(
            system,
            prompt,
            session_id=session_id,
            folder=folder,
            timeout=timeout,
            gate=gate,
            started=started or (lambda _session: None),
        )
        text = text.strip()
        if not text:
            raise ProviderError(f"{self.program} returned an empty reply")
        return text, session

    def _converse(
        self,
        system: str,
        prompt: str,
        *,
        session_id: str | None,
        folder: Path,
        timeout: float,
        gate: Gate | None,
        started: Callable[[str], None],
    ) -> tuple[str, str]:
        raise NotImplementedError

    def forget_session(self, session_id: str, folder: Path) -> bool:
        """Delete a chat's session from the CLI's history on this computer; whether it is gone
        (or was never there)."""
        raise NotImplementedError


def _run_quietly(argv: list[str], executable: str, timeout: float = 30) -> tuple[int, str]:
    """A CLI's housekeeping command (no prompt): (exit code, what it said). Run in Talkies' own
    folder: in Linux's /tmp every account can leave settings for a CLI to find."""

    folder = state_dir()
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=child_env(executable),
            cwd=folder,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)
    return done.returncode, f"{done.stdout}\n{done.stderr}"


class ClaudeCLI(_CLIProvider):
    """``claude -p``: Claude Code, signed in with the owner's Claude plan.

    Not ``--bare``: it never reads the claude.ai login, so it would need an API key."""

    id = "claude-cli"
    name = "Claude"
    program = "Claude Code"
    company = "Anthropic"
    plan = "Claude plan"
    # Quick and plenty for notes, and lighter on the plan's limits than Opus.
    default_model = "sonnet"

    def argv(
        self, system: str, *, session_id: str | None = None, resume: bool = False
    ) -> list[str]:
        """The command line; with ``session_id`` the run starts (or ``resume``s) that session
        and it is kept, as a chat's is. Without, nothing of the run is kept."""

        if session_id is None:
            session = ["--no-session-persistence"]
        else:
            session = ["--resume" if resume else "--session-id", session_id]
        argv = [
            self.executable,
            "-p",
            "--output-format",
            "json",
            # No built-in tools; no MCP servers but the (none) given here.
            "--tools",
            "",
            "--strict-mcp-config",
            # No user hooks, plugins, CLAUDE.md or skills; the login still works.
            "--safe-mode",
            # No settings files either: an "env" in the user's settings.json (Bedrock for work,
            # say) would send the transcript to another company than Settings names. Managed
            # (policy) settings still apply, as an organisation intends.
            "--setting-sources",
            "",
            "--disable-slash-commands",
            *session,
            # Anything that would ask permission is denied: nobody is there to answer.
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--system-prompt",
            system,
        ]
        if self.model:
            argv += ["--model", self.model]
        return argv

    def _run(
        self,
        system: str,
        prompt: str,
        *,
        base: Path,
        work: Path,
        timeout: float,
        gate: Gate | None = None,
    ) -> str:
        code, out, err = run_cli(
            self.argv(system),
            prompt,
            cwd=work,
            env=child_env(self.executable),
            timeout=timeout,
            gate=gate,
            who=self.company,
            via=self.program,
        )
        return self._answer(code, out, err)

    @property
    def history_note(self) -> str:
        where = claude_project_dir(Path("chat")).parent
        return (
            f"Claude Code keeps the chat in its own history on this computer ({_tilde(where)}), "
            "until you clear the chat."
        )

    def _converse(
        self,
        system: str,
        prompt: str,
        *,
        session_id: str | None,
        folder: Path,
        timeout: float,
        gate: Gate | None,
        started: Callable[[str], None],
    ) -> tuple[str, str]:
        session = session_id or str(uuid.uuid4())
        if session_id is None:
            started(session)
        code, out, err = run_cli(
            self.argv(system, session_id=session, resume=session_id is not None),
            prompt,
            cwd=folder,
            env=child_env(self.executable),
            timeout=timeout,
            gate=gate,
            who=self.company,
            via=self.program,
        )
        if session_id is not None and code != 0 and _session_missing(err, out[-500:]):
            raise SessionMissing(f"Claude Code no longer has this chat's session ({session})")
        return self._answer(code, out, err), session

    def forget_session(self, session_id: str, folder: Path) -> bool:
        if not UUID.match(session_id):
            return True
        # Claude Code's own way: everything it kept for the chat's folder (a folder of the
        # chat's own, which only its sessions use), and the folder's entry in ~/.claude.json.
        if os.access(self.executable, os.X_OK) and folder.is_dir():
            _run_quietly([self.executable, "purge", "-y", str(folder)], self.executable)
        # An older Claude Code without purge: the session's file alone, where it is kept (a
        # long folder's name is cut short and hashed, so it is looked for by the session's
        # name too), and only if it ran in the chat's folder.
        projects = claude_home() / "projects"
        candidates = {claude_project_dir(folder) / f"{session_id}.jsonl"}
        if projects.is_dir():
            candidates |= set(projects.glob(f"*/{session_id}.jsonl"))
        left = False
        for kept in candidates:
            if not kept.exists():
                continue
            cwd = _file_cwd(kept)
            if cwd is not None and not _same_folder(cwd, folder):
                LOG.warning("Not deleting Claude Code session %s: it ran elsewhere", session_id)
                continue
            with contextlib.suppress(FileNotFoundError):
                kept.unlink()
            with contextlib.suppress(OSError):
                kept.parent.rmdir()  # only if nothing else is in it
            left = left or kept.exists()
        return not left

    def _answer(self, code: int, out: str, err: str) -> str:
        result = None
        # One JSON object; if anything printed before it, the object is the last line.
        for candidate in (out, out.strip().splitlines()[-1] if out.strip() else ""):
            try:
                result = json.loads(candidate)
                break
            except ValueError:
                continue
        if not isinstance(result, dict):
            detail = _last_line(err) or _last_line(out) or f"exit status {code}"
            raise ProviderError(f"Claude Code didn't answer: {detail}")
        if result.get("is_error") or result.get("subtype") not in (None, "success"):
            detail = str(result.get("result") or result.get("subtype") or "an error")[:300]
            raise ProviderError(f"Claude Code didn't answer: {detail}")
        # One turn is the answer; more, or a denied tool, means it tried to use a tool.
        if int(result.get("num_turns") or 1) > 1 or result.get("permission_denials"):
            raise ToolUseAttempted("Claude Code tried to use a tool; its answer was not used")
        return str(result.get("result") or "")


# What Codex may do in a run; anything else (a command, a file change, an MCP tool, a web
# search) stops it at once.
CODEX_SAFE_ITEMS = frozenset({"agent_message", "reasoning", "todo_list", "error"})
# Codex has no switch for "no tools", but these features are its tools: its shell (the
# read-only sandbox still lets a command read any file of the user's), code mode (whose calls
# raise no event for the tripwire to see), apps, plugins, the browser and computer use, images,
# sub-agents. Turned off as -c settings, which a Codex that doesn't know one ignores (--disable
# refuses to start). Checked with codex-cli 0.174: asked to run a command, it can't.
CODEX_FEATURES_OFF = (
    "shell_tool",
    "unified_exec",
    "code_mode_host",
    "apps",
    "plugins",
    "browser_use",
    "computer_use",
    "in_app_browser",
    "image_generation",
    "view_image",
    "multi_agent",
    "multi_agent_v2",
    "tool_suggest",
)


class CodexCLI(_CLIProvider):
    """``codex exec``: OpenAI Codex, signed in with the owner's ChatGPT plan.

    Codex's tools can't all be turned off: the known ones are (CODEX_FEATURES_OFF), the run is
    sandboxed (read-only), and its JSON events are watched and the run killed on the first
    tool call. A tool the list misses could act before that kill; the consent says so."""

    id = "codex-cli"
    name = "Codex"
    program = "Codex"
    company = "OpenAI"
    plan = "ChatGPT plan"

    @property
    def caveat(self) -> str:
        return (
            "Codex's tools can't be turned off entirely: Talkies turns off the ones it knows and "
            "stops Codex the moment it tries one, but a new one could act on this computer first."
        )

    def argv(
        self,
        work: Path,
        last_message: Path,
        *,
        keep: bool = False,
        resume: str | None = None,
    ) -> list[str]:
        """The command line. ``keep`` keeps the session (a chat's first turn); ``resume`` is the
        session a later turn continues (``codex exec resume``, which runs in the folder it is
        started in and takes the sandbox as a setting)."""

        features = [arg for name in CODEX_FEATURES_OFF for arg in ("-c", f"features.{name}=false")]
        if resume is None:
            head = ["exec", "--json", "-s", "read-only"]
        else:
            head = ["exec", "resume", "--json", "-c", 'sandbox_mode="read-only"']
        argv = [
            self.executable,
            *head,
            "-c",
            'approval_policy="never"',
            "-c",
            'model_reasoning_effort="low"',
            "-c",
            'web_search="disabled"',
            # What Codex sends besides the prompt, and its check for a newer Codex.
            "-c",
            "analytics.enabled=false",
            "-c",
            "feedback.enabled=false",
            "-c",
            "check_for_update_on_startup=false",
            # No AGENTS.md or settings from the folders above: with a .git left in Linux's /tmp,
            # Codex would take what any account puts there for the project's.
            "-c",
            "project_root_markers=[]",
            *features,
            "--skip-git-repo-check",
            *([] if keep or resume else ["--ephemeral"]),
            # No config.toml (and its MCP servers) or execpolicy rules; the login still works.
            "--ignore-user-config",
            "--ignore-rules",
            *(["-C", str(work)] if resume is None else []),
            "-o",
            str(last_message),
        ]
        if self.model:
            argv += ["-m", self.model]
        if resume is not None:
            argv.append(resume)
        return argv + ["-"]  # the prompt, from stdin

    @property
    def history_note(self) -> str:
        return (
            f"Codex keeps the chat in its own history on this computer "
            f"({_tilde(codex_home() / 'sessions')} and its session list), until you clear the chat."
        )

    def _run(
        self,
        system: str,
        prompt: str,
        *,
        base: Path,
        work: Path,
        timeout: float,
        gate: Gate | None = None,
    ) -> str:
        # The final message goes beside the empty folder, not in it.
        text, _thread = self._exec(
            self.argv(work, base / "last-message.txt"),
            f"{system}\n\n{prompt}",  # Codex has no system prompt flag: the instructions first
            work=work,
            last_message=base / "last-message.txt",
            timeout=timeout,
            gate=gate,
        )
        return text

    def _converse(
        self,
        system: str,
        prompt: str,
        *,
        session_id: str | None,
        folder: Path,
        timeout: float,
        gate: Gate | None,
        started: Callable[[str], None],
    ) -> tuple[str, str]:
        # The final message goes in a folder of its own, not the chat's.
        base = Path(tempfile.mkdtemp(prefix="talkies-chat-"))
        try:
            last_message = base / "last-message.txt"
            if session_id is None:
                argv = self.argv(folder, last_message, keep=True)
                stdin = f"{system}\n\n{prompt}"  # the instructions stay in the session
            else:
                argv = self.argv(folder, last_message, resume=session_id)
                stdin = prompt
            text, thread = self._exec(
                argv,
                stdin,
                work=folder,
                last_message=last_message,
                timeout=timeout,
                gate=gate,
                resuming=session_id is not None,
                started=started if session_id is None else None,
            )
        finally:
            shutil.rmtree(base, ignore_errors=True)
        thread = thread or session_id or ""
        if not UUID.match(thread):
            raise ProviderError("Codex didn't say which session it started")
        return text, thread

    def forget_session(self, session_id: str, folder: Path) -> bool:
        if not UUID.match(session_id):
            return True
        home = codex_home()
        sessions = home / "sessions"

        def found() -> tuple[list[Path], list[str]]:
            pattern = f"*/*/*/rollout-*-{session_id}.jsonl"
            files = list(sessions.glob(pattern)) if sessions.is_dir() else []
            return files, _codex_rows(session_id, home)

        files, rows = found()
        if not files and not rows:
            return True  # nothing of it is kept
        # Codex deletes by id, wherever it ran: only a session that ran in the chat's own
        # folder is deleted.
        folders = [_file_cwd(kept) for kept in files] + rows
        if not all(_same_folder(cwd, folder) for cwd in folders if cwd is not None):
            LOG.warning("Not deleting Codex session %s: it ran elsewhere", session_id)
            return True  # not this chat's session: none of the chat's is kept
        # Codex's own way: the session's file and its entries in Codex's session list.
        if os.access(self.executable, os.X_OK):
            _run_quietly([self.executable, "delete", "--force", session_id], self.executable)
        # An older Codex without delete: the session's file alone (its list keeps an entry).
        for kept in found()[0]:
            with contextlib.suppress(FileNotFoundError):
                kept.unlink()
        files, rows = found()
        return not files and not rows

    def _exec(
        self,
        argv: list[str],
        stdin: str,
        *,
        work: Path,
        last_message: Path,
        timeout: float,
        gate: Gate | None,
        resuming: bool = False,
        started: Callable[[str], None] | None = None,
    ) -> tuple[str, str]:
        """Run Codex, stopping it at its first tool: (its final message, its session's id)."""

        failures: list[str] = []
        messages: list[str] = []
        threads: list[str] = []

        def watch(line: str) -> None:
            try:
                event = json.loads(line)
            except ValueError:
                return
            if not isinstance(event, dict):
                return
            if event.get("type") == "thread.started" and event.get("thread_id"):
                threads.append(str(event["thread_id"]))
                if started is not None and len(threads) == 1 and UUID.match(threads[0]):
                    started(threads[0])
            item = event.get("item")
            if isinstance(item, dict):
                kind = str(item.get("type") or item.get("item_type") or "")
                if kind not in CODEX_SAFE_ITEMS:
                    raise ToolUseAttempted(
                        f"Codex tried to use a tool ({kind or 'unknown'}); stopped it"
                    )
                if kind == "agent_message" and event.get("type") == "item.completed":
                    messages.append(str(item.get("text") or ""))
            if event.get("type") in {"error", "turn.failed"}:
                error = event.get("error")
                message = error.get("message") if isinstance(error, dict) else event.get("message")
                failures.append(str(message or event.get("type"))[:300])

        code, out, err = run_cli(
            argv,
            stdin,
            cwd=work,
            env=child_env(self.executable),
            timeout=timeout,
            on_line=watch,
            gate=gate,
            who=self.company,
            via=self.program,
        )
        if code != 0 or failures:
            if resuming and _session_missing(err, *failures):
                raise SessionMissing("Codex no longer has this chat's session")
            detail = (failures[-1] if failures else "") or _last_line(err) or f"exit {code}"
            raise ProviderError(f"Codex didn't answer: {detail}")
        try:
            text = last_message.read_text(encoding="utf-8")
        except OSError:
            text = ""
        return text or (messages[-1] if messages else ""), threads[0] if threads else ""


def _tilde(path: Path) -> str:
    """``path`` as the user would type it: ~/.claude/projects."""

    home = Path.home()
    try:
        return f"~/{path.relative_to(home)}"
    except ValueError:
        return str(path)
