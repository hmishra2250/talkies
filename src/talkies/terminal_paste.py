"""Pasting a dictation into a terminal so that it can be read there, and never sends itself.

Coding agents fold a long paste away. Tried on 23 December 2026 with real prompts (bracketed
pastes into a tmux of our own, the screen read back):

- Claude Code 2.1.357 shows "[Pasted text #1 +3 lines]" for a paste of more than 800 characters
  or more than two line breaks (fewer in a window under 12 rows: rows - 10).
- Codex 0.116 and 0.177 show "[Pasted Content 1001 chars]" above 1000 characters, and any
  number of line breaks.
- Both keep separate pastes separate: 3000 characters in pieces of 700 came out whole, in order
  and in full view, also when the pieces arrived together or while the tool was frozen. The one
  exception was Codex 0.116 given every piece in a single write, which lost words, so pieces
  are never sent back to back.

So a long dictation goes in as several pastes, each short enough to stay readable, cut between
words. Whatever isn't known to hold a line break gets a space instead of one: a program that
hasn't asked for bracketed paste takes it as Return, which would send or run half a dictation.
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from collections.abc import Callable

# Under Claude Code's 800 and Codex's 1000, with room for either to count a little differently.
PIECE_CHARACTERS = 700
PIECE_BREAKS = 2

# Programs seen to take a line break inside a paste as text, by the name the system gives the
# process. Anything else in front (ssh, tmux it can't see into, a REPL, `cat`) gets spaces.
HOLDS_LINE_BREAKS = frozenset({"claude", "codex"})

_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
# Escape could close the paste early, and what follows would be keys; none is ever dictated.
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1b\x1f\x7f-\x84\x86-\x9f]")


def clean(text: str, *, line_breaks: bool) -> str:
    """``text`` with nothing in it a terminal would take as a key: no control characters, and
    line breaks only when the program in front is known to hold them (otherwise a space)."""

    text = _CONTROL.sub("", _BREAK.sub("\n", text))
    if line_breaks:
        return text
    return re.sub(r"[ \t]*\n\s*", " ", text.strip()).replace("\t", " ")


def _units(text: str) -> int:
    """Length as Claude Code counts it (UTF-16 units: an emoji is two)."""

    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _characters(word: str) -> list[str]:
    """What a reader sees as characters: a letter with its accents, vowel signs and joiners."""

    found: list[str] = []
    for character in word:
        joins = (
            unicodedata.category(character) in {"Mn", "Mc", "Me"}
            or character == "\u200d"
            or 0x1F3FB <= ord(character) <= 0x1F3FF
        )
        if found and (joins or found[-1][-1] in "\u200d\u094d"):
            found[-1] += character
        else:
            found.append(character)
    return found


def pieces(
    text: str, *, characters: int = PIECE_CHARACTERS, breaks: int = PIECE_BREAKS
) -> list[str]:
    """``text`` cut into pastes that each stay readable. Joined together they are ``text``.

    Cut after a space or a line break, so no word is split unless it alone is too long (a web
    address), and then never inside a character. No piece is only spaces or line breaks, which
    some prompts drop.
    """

    found: list[str] = []
    piece = ""
    size = held = 0

    def close() -> None:
        nonlocal piece, size, held
        if piece:
            found.append(piece)
        piece, size, held = "", 0, 0

    for token in re.findall(r"\S+[^\S\n]*\n*|\s+", text):
        length, lines = _units(token), token.count("\n")
        if piece.strip() and (size + length > characters or held + lines > breaks):
            close()
        if length > characters:
            for character in _characters(token):
                if piece.strip() and size + _units(character) > characters:
                    close()
                piece += character
                size += _units(character)
            held += lines
            continue
        piece, size, held = piece + token, size + length, held + lines
    if found and not piece.strip():  # trailing space belongs to the words before it
        found[-1] += piece
        return found
    close()
    return found


def plan(text: str, *, line_breaks: bool, readable: bool = True) -> list[str]:
    """The pastes that put ``text`` into a terminal: one when it is short, or when long ones
    needn't stay ``readable``; several otherwise."""

    text = clean(text, line_breaks=line_breaks)
    if not text:
        return []
    return pieces(text) if readable else [text]


# ---- what is running in the terminal ---------------------------------------------------------


def _processes() -> list[tuple[int, int, int, int, str]]:
    """(pid, parent, process group, the terminal's foreground group, name) of every process."""

    result = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,pgid=,tpgid=,comm="],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=2,
    )
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(re.fullmatch(r"-?\d+", part) for part in parts[:4]):
            # macOS gives the path, and a login shell a leading "-".
            name = parts[4].rsplit("/", 1)[-1].lstrip("-")
            rows.append((*(int(part) for part in parts[:4]), name))
    return rows  # type: ignore[return-value]


def programs(
    terminal: int, processes: Callable[[], list[tuple[int, int, int, int, str]]] = _processes
) -> set[str]:
    """The program in front in each tab and window of the terminal app ``terminal`` (a process
    id): the leader of the foreground group. Which tab the user sees isn't known, so all."""

    rows = processes()
    children: dict[int, list[tuple[int, int, int, int, str]]] = {}
    for row in rows:
        children.setdefault(row[1], []).append(row)
    found: set[str] = set()
    todo, seen = [terminal], {terminal}
    while todo:
        for row in children.get(todo.pop(), []):
            pid, _parent, group, front, name = row
            if pid in seen:
                continue
            seen.add(pid)
            todo.append(pid)
            if pid == group == front:
                found.add(name)
    return found


def holds_line_breaks(terminal: int | None, **known: Callable) -> bool:
    """Whether every tab of the terminal app is at a program seen to hold a pasted line break.
    False whenever that can't be told."""

    if not terminal:
        return False
    try:
        front = programs(terminal, **known)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(front) and front <= HOLDS_LINE_BREAKS
