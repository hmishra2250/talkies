"""What `talkies doctor` says beside its checks, for whoever helps: which Talkies on which computer,
the models here, whether Talkies' files can be read, and the last errors.

No word that was said, and no name: of a person, a client, a mode, a recording or its file. The log
isn't copied, as an error may quote what it was about. Of each error there is only what Talkies' own
code says: its message with everything filled in left out (``_templates``), the kind of error and
the places in the code. The account's name goes too, with the home folder (``without_home``).

Every part works by itself, with damaged files and with Talkies not running.
"""

from __future__ import annotations

import ast
import contextlib
import functools
import os
import platform as system
import re
import shutil
import sqlite3
import subprocess
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

from . import build, history_rescue, why_not
from .config import config_dir, load_config, runtime_dir, state_dir
from .platform import IS_MACOS

ERRORS = 10  # the last ones, each kind once
READ_BYTES = 2_000_000  # of the end of each log
JOURNAL = ("journalctl", "--user", "-u", "talkies.service", "-o", "cat", "--no-pager", "-n")
OWN_MODEL = "one of your own"
# The words in the names of writing models anybody may have ("qwen3-vl:30b-a3b-instruct-q4_K_M"),
# less their numbers. One with any other word may be named after a client.
_MODEL_NAMES = (
    "llama gemma qwen mistral ministral mixtral magistral nemo phi gpt oss deepseek r granite "
    "smollm olmo falcon command aya cohere yi glm gguf mlx community lmstudio google meta "
    "microsoft mistralai openai ibm small medium large mini nano micro tiny moe vl it instruct "
    "chat text base latest preview distill thinking dense cloud v e n a b k m s l x q f fp bf bit "
    "int qat dwq awq gptq"
)
_MODEL_WORDS = frozenset(_MODEL_NAMES.split())
_LEFT_OUT = "…"
_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ ([A-Z]+) (talkies[\w.]*): (.*)")
_FRAME = re.compile(r' {2}File "([^"]+)", line (\d+), in ([\w<>.]+)')
_KIND = re.compile(r"([A-Za-z_][\w.]*)(?::|$)")
_FILLED_IN = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[a-z]")  # "%s", "%.1f"
_TRACEBACK = "Traceback (most recent call last):"


def without_home(text: str) -> str:
    return text.replace(str(Path.home()), "~")


def model_shown(name: str) -> str:
    """A writing model's name where anybody may have that model, else that it is the user's own."""

    words = re.findall(r"[^\W\d_]+", name.casefold())
    return name if words and _MODEL_WORDS.issuperset(words) else OWN_MODEL


def _part(what: str, lines: Callable[[], Iterable[str]]) -> Iterator[str]:
    """A part of the report, or that it couldn't be made: the others are there all the same."""

    try:
        yield from list(lines())
    except Exception as exc:  # noqa: BLE001 - what is broken is what the report is about
        yield f"{what}: couldn't be looked at ({type(exc).__name__})"


def about() -> Iterator[str]:
    """Talkies and the computer."""

    yield f"Talkies {build()}"
    yield from _part("System", lambda: [f"System: {_system()}"])
    yield from _part("Chip", lambda: [f"Chip: {_chip()}, {_memory()} GB of memory"])


def _system() -> str:
    if IS_MACOS:
        return f"macOS {system.mac_ver()[0]}, {system.machine()}"
    name = system.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    return f"{name}, kernel {system.release()}, {system.machine()}"


def _chip() -> str:
    if IS_MACOS:
        asked = ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]
        found = subprocess.run(asked, capture_output=True, text=True, timeout=5, check=False)
        return found.stdout.strip() or system.machine()
    for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("model name"):
            return line.partition(":")[2].strip()
    return system.machine()


def _memory() -> int:
    return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30)


def rest() -> Iterator[str]:
    """The models, Talkies' own files, where the logs are and what went wrong lately."""

    yield from _part("Speech models here", _models)
    yield from _part("Settings file", _settings)
    yield from _part("History", _history)
    yield from _part("Last start", _last_start)
    yield from _part("Logs", _logs_are)
    yield from _part("Last errors", _errors)


def _models() -> Iterator[str]:
    from .transcriber import installed_models

    yield f"Speech models here: {', '.join(installed_models()) or 'none'}"


def _settings() -> Iterator[str]:
    if not (config_dir() / "config.toml").exists():
        yield "Settings file: none yet"
        return
    troubles = load_config().troubles
    yield "Settings file: " + ("it needs a look" if troubles else "fine")
    yield from (f"  {one['text']}" for one in troubles)


def _history() -> Iterator[str]:
    database = state_dir() / "history.sqlite3"
    if not database.exists():
        yield "History: none yet"
        return
    try:
        with contextlib.closing(
            sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        ) as connection:
            wrong = history_rescue.broken(connection)
            (rows,) = connection.execute("SELECT count(*) FROM transcripts").fetchone()
        many = "1 entry" if rows == 1 else f"{rows} entries"
        yield f"History: {'damaged' if wrong else 'fine'}, {many}"
    except sqlite3.Error as exc:
        how = "damaged" if history_rescue.damaged(exc) else "can't be opened now"
        yield f"History: {how} ({getattr(exc, 'sqlite_errorname', type(exc).__name__)})"
    if aside := len(list(database.parent.glob("history.damaged-*.sqlite3"))):
        yield f"  Damaged ones kept beside it: {aside}"


def _last_start() -> Iterator[str]:
    kind = why_not.kind()
    yield f"Last start: {f'failed ({kind})' if kind else 'fine'}"


def _log_files() -> list[Path]:
    if IS_MACOS:
        from .macos_app import log_dir

        names = ("app.log.1", "app.log", "daemon.log.1", "daemon.log")
        return [log_dir() / name for name in names]
    return [runtime_dir() / "daemon.log"]  # where the service writes without systemd


def _logs_are() -> Iterator[str]:
    if IS_MACOS:
        yield f"Logs: {_log_files()[0].parent}"
    else:
        yield f"Logs: {' '.join(JOURNAL[:4])}, or {_log_files()[0]}"


def _log_texts() -> Iterator[str]:
    for path in _log_files():
        with contextlib.suppress(OSError), path.open("rb") as log:
            log.seek(max(0, path.stat().st_size - READ_BYTES))
            yield log.read().decode("utf-8", "replace")
    if not IS_MACOS and shutil.which(JOURNAL[0]):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            asked = [*JOURNAL, "5000"]
            found = subprocess.run(asked, capture_output=True, timeout=15, check=False)
            yield found.stdout[-READ_BYTES:].decode("utf-8", "replace")


class Failure(NamedTuple):
    at: str  # "" for a start that failed, which writes no time
    what: str


def _errors() -> Iterator[str]:
    last: dict[str, Failure] = {}
    for text in _log_texts():
        for one in failures(text):
            last.pop(one.what, None)
            last[one.what] = one  # the same again: only the last time it happened
    # A start that failed has no time of its own: it stands where the log has it.
    shown = list(last.values())[-ERRORS:]
    yield "Last errors:" if shown else "Last errors: none"
    yield from (f"  {one.at or 'at a start':19}  {one.what}" for one in shown)


def failures(text: str) -> Iterator[Failure]:
    """The errors in a log, without anything that Talkies' own code doesn't say."""

    at, what, how = "", "", ""
    lines = text.splitlines()
    number = 0
    while number < len(lines):
        line = lines[number]
        number += 1
        if head := _LINE.fullmatch(line):
            if what:
                yield Failure(at, what + how)
            at, what, how = head[1], "", ""
            if head[2] in {"ERROR", "CRITICAL"}:
                module, said = _said(head[3], head[4])
                what = f"{module}: {said}"
        elif line == _TRACEBACK:
            kind, place, number = _traceback(lines, number)
            if not at and not what:
                what = "Talkies ended"
            if kind:
                how = f" ({kind}{f' at {place}' if place else ''})"
    if what:
        yield Failure(at, what + how)


def _traceback(lines: list[str], number: int) -> tuple[str, str, int]:
    """The kind of error and the last place in Talkies' code of the traceback that begins at line
    ``number``, and the line after it. The code's lines and what the error says are left out."""

    place = ""
    while number < len(lines) and (lines[number].startswith(" ") or not lines[number]):
        if frame := _FRAME.fullmatch(lines[number]):
            path = Path(frame[1])
            if "talkies" in path.parts and path.suffix == ".py":
                place = f"{path.name}:{frame[2]} {frame[3]}"
        number += 1
    kind = _KIND.match(lines[number]) if number < len(lines) else None
    return kind[1] if kind else "", place, number + 1


def _said(logger: str, message: str) -> tuple[str, str]:
    """The module, and the message as its code has it, with what was filled in left out."""

    module = logger.partition(".")[2]
    literals = _templates(module)
    if literals is None:
        return "talkies", _LEFT_OUT
    for pieces in literals:
        if _filled_in(pieces, message):
            return module or "talkies", " ".join(_LEFT_OUT.join(pieces).split())
    return module or "talkies", _LEFT_OUT


def _filled_in(pieces: list[str], message: str) -> bool:
    """Whether ``message`` is these pieces in this order, with something between them."""

    first, *others = pieces
    if not others:
        return message == first
    *between, last = others
    if not message.startswith(first) or not message.endswith(last):
        return False
    at = len(first)
    for piece in between:
        at = message.find(piece, at)
        if at < 0:
            return False
        at += len(piece)
    return at <= len(message) - len(last)


@functools.cache
def _templates(module: str) -> list[list[str]] | None:
    """What a module of Talkies can write into the log as an error, each cut where something is
    filled in, the longest first; None for no module of Talkies'."""

    name = {"app": "macos_app", "": "__init__"}.get(module, module)
    source = Path(__file__).parent.joinpath(*name.split(".")).with_suffix(".py")
    if not source.is_file():
        return None
    found = {
        argument.value
        for call in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr in {"error", "exception", "critical", "log"}
        for argument in call.args[:2]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
    }
    cut = (_FILLED_IN.split(literal) for literal in sorted(found, key=len, reverse=True))
    return [pieces for pieces in cut if "".join(pieces).strip(" :.")]


def write(path: Path, text: str) -> None:
    """The report as a file of the user's, never over one that is there (FileExistsError)."""

    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(text.encode("utf-8"))
