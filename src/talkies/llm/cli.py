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
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import ProviderError, ToolUseAttempted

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
    return env


def _last_line(text: str, limit: int = 300) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:limit] if lines else ""


def run_cli(
    argv: list[str],
    prompt: str,
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    on_line: Callable[[str], None] | None = None,
    gate: Gate | None = None,
) -> tuple[int, str, str]:
    """Run ``argv`` in ``cwd`` with ``prompt`` on stdin; (exit code, stdout, stderr).

    ``on_line`` sees each line of stdout as it arrives; if it raises, the run is killed and the
    error raised here. Past ``timeout`` seconds the run is killed and ProviderError raised.
    ``gate`` is called with a function that kills the run, once the CLI has started and just
    before the prompt is written to it: it raises to stop the run there (the meeting was made
    private as the CLI started), and returns what to call when the run ends.
    """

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

    release: Callable[[], None] | None = None
    if gate is not None:
        try:
            release = gate(kill)
        except BaseException:
            kill()
            process.wait()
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
    except BaseException:
        kill()
        process.wait()
        raise
    finally:
        timer.cancel()
        if release is not None:
            release()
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
            f"Meeting transcripts are sent to {self.company} ({self.name}) when you write up notes."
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

    def argv(self, system: str) -> list[str]:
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
            "--no-session-persistence",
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
        )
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

    def argv(self, work: Path, last_message: Path) -> list[str]:
        features = [arg for name in CODEX_FEATURES_OFF for arg in ("-c", f"features.{name}=false")]
        argv = [
            self.executable,
            "exec",
            "--json",
            "-s",
            "read-only",
            "-c",
            'approval_policy="never"',
            "-c",
            'model_reasoning_effort="low"',
            "-c",
            'web_search="disabled"',
            *features,
            "--skip-git-repo-check",
            "--ephemeral",
            # No config.toml (and its MCP servers) or execpolicy rules; the login still works.
            "--ignore-user-config",
            "--ignore-rules",
            "-C",
            str(work),
            "-o",
            str(last_message),
        ]
        if self.model:
            argv += ["-m", self.model]
        return argv + ["-"]  # the prompt, from stdin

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
        last_message = base / "last-message.txt"
        failures: list[str] = []
        messages: list[str] = []

        def watch(line: str) -> None:
            try:
                event = json.loads(line)
            except ValueError:
                return
            if not isinstance(event, dict):
                return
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

        # Codex has no system prompt flag: the instructions go first in the prompt.
        code, out, err = run_cli(
            self.argv(work, last_message),
            f"{system}\n\n{prompt}",
            cwd=work,
            env=child_env(self.executable),
            timeout=timeout,
            on_line=watch,
            gate=gate,
        )
        if code != 0 or failures:
            detail = (failures[-1] if failures else "") or _last_line(err) or f"exit {code}"
            raise ProviderError(f"Codex didn't answer: {detail}")
        try:
            text = last_message.read_text(encoding="utf-8")
        except OSError:
            text = ""
        return text or (messages[-1] if messages else "")
