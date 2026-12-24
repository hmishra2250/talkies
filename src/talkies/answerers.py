"""What on this computer could answer a question about meetings, for when nothing does.

Asking needs a model. When none answers, the window says so in one line, and its button shows this
list: the programs that run models here (Ollama, LM Studio), which keep every word on this
computer, and the subscriptions' own programs (Claude Code, Codex), which send the lines a question
is about to their makers. Each with how it is now and the one thing to do next: use it, start it,
or get it.

Only this computer is looked at, and only when the list is opened: nothing is fetched, installed or
sent. "Get" opens the maker's own page in the browser, when it is pressed, and goes in the record of
what left like every other link (outbound.py).
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import Request

from . import outbound, writeup
from .llm import CLI_PROVIDERS
from .llm.cli import find_cli
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

READY, NO_MODEL, STOPPED, ABSENT = "ready", "no_model", "stopped", "absent"
USE, OPEN, GET = "use", "open", "get"


@dataclass(frozen=True, slots=True)
class Runner:
    """A program that runs models here, with a server of its own on this computer."""

    id: str
    name: str
    url: str
    app: str  # its application on a Mac
    command: str  # its command line tool
    get: str
    models: str  # where its models are


RUNNERS = (
    Runner(
        "ollama",
        "Ollama",
        "http://127.0.0.1:11434/v1",
        "Ollama.app",
        "ollama",
        "https://ollama.com/download",
        "https://ollama.com/library",
    ),
    Runner(
        "lm-studio",
        "LM Studio",
        "http://127.0.0.1:1234/v1",
        "LM Studio.app",
        "lms",
        "https://lmstudio.ai/download",
        "https://lmstudio.ai/models",
    ),
)
_GET_CLI = {
    "claude-cli": "https://claude.com/claude-code",
    "codex-cli": "https://developers.openai.com/codex/cli",
}


def _application(name: str) -> Path | None:
    if not IS_MACOS:
        return None
    for folder in (Path("/Applications"), Path.home() / "Applications"):
        if (folder / name).is_dir():
            return folder / name
    return None


def _command(name: str) -> str | None:
    found = find_cli(name)
    if found is None and name == "lms":  # LM Studio keeps its own out of the PATH
        own = Path.home() / ".lmstudio" / "bin" / "lms"
        found = str(own) if own.is_file() else None
    return found


def _answers(url: str) -> bool:
    """Whether a server of the user's own is there at all, with a model or without."""

    try:
        writeup._fetch_json(
            Request(f"{url}/models", headers={"Accept": "application/json"}), writeup.LOOK_SECONDS
        )
    except (OSError, ValueError):  # nobody there, or another account's (ForeignServerError)
        return False
    return True


def _runner(runner: Runner, asked_for: str) -> dict[str, Any]:
    """How a program that runs models here is now. ``asked_for``: the model set in Settings."""

    row: dict[str, Any] = {"id": runner.id, "name": runner.name, "leaves": False}
    app, command = _application(runner.app), _command(runner.command)
    if _answers(runner.url):
        model = None
        for wanted in dict.fromkeys((asked_for, "")):  # the one set, else whichever it has
            try:
                model = writeup.find_model(runner.url, wanted, listed=True)
            except (OSError, ValueError):
                continue
            if model:
                break
        if model:
            return {**row, "state": READY, "do": USE, "model": model.model, "url": runner.url}
        return {**row, "state": NO_MODEL, "do": GET}
    if app or (command and runner.id == "lm-studio"):
        return {**row, "state": STOPPED, "do": OPEN}
    if command:  # a command alone is started by its owner, who knows how it is kept running
        return {**row, "state": STOPPED, "do": "", "run": f"{runner.command} serve"}
    return {**row, "state": ABSENT, "do": GET}


def found(
    behavior: Any, *, cli: Callable[[str], str | None] = find_cli, never: bool | None = None
) -> list[dict[str, Any]]:
    """Everything that could answer: those that keep the words here first, then those that send
    them out, and to whom. With "Never send anything" on, the second kind can't be used."""

    asked_for = str(getattr(behavior, "notes_model", "") or "")
    rows = [_runner(runner, asked_for) for runner in RUNNERS]
    refused = outbound.never() if never is None else never
    for provider_id, (cls, command) in CLI_PROVIDERS.items():
        path = cli(command)
        row = {"id": provider_id, "name": cls.program, "leaves": True, "to": cls.company}
        if not path:
            rows.append({**row, "state": ABSENT, "do": GET})
        else:
            rows.append({**row, "state": READY, "do": "" if refused else USE, "refused": refused})
    return rows


def get(answerer_id: str) -> None:
    """Open the page where one that isn't here is got, or a model for one that has none."""

    runner = next((each for each in RUNNERS if each.id == answerer_id), None)
    if runner is not None:
        who, page = runner.name, runner.models if _answers(runner.url) else runner.get
    elif answerer_id in _GET_CLI:
        who, page = CLI_PROVIDERS[answerer_id][0].company, _GET_CLI[answerer_id]
    else:
        raise ValueError("Talkies can’t open that")
    outbound.open_target(page, outbound.Trip(outbound.OPENED, who, "get_answerer"))


def start(runner_id: str) -> str:
    """Start one of the programs that run models here. What is left for the user to do, if
    anything: LM Studio opens without its server."""

    runner = next((each for each in RUNNERS if each.id == runner_id), None)
    if runner is None:
        raise ValueError("Talkies can’t open that")
    if outbound.never():  # what it does by itself, looking for updates say, isn't seen from here
        raise outbound.Blocked(f"Not started: {outbound.switch()}. Open {runner.name} yourself")
    app, command = _application(runner.app), _command(runner.command)
    quiet: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if runner.id == "lm-studio" and command:
        subprocess.Popen([command, "server", "start"], **quiet)
        return ""
    if app is None:
        raise ValueError(f"{runner.name} isn’t where Talkies looked for it: open it yourself")
    subprocess.Popen(["/usr/bin/open", "-g", str(app)], **quiet)
    return "In LM Studio, start the server under Developer." if runner.id == "lm-studio" else ""
