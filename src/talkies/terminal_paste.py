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
import shutil
import subprocess
import unicodedata
from typing import NamedTuple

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


class Process(NamedTuple):
    pid: int
    parent: int
    group: int
    front: int  # the foreground process group of its terminal
    tty: str
    name: str


class Pane(NamedTuple):
    id: str
    tty: str


# Programs that show other terminals inside this one, whose panes can't be asked about here.
HIDES_PLACES = frozenset({"screen", "zellij", "ssh", "mosh-client", "mosh", "et", "docker"})


def processes() -> list[Process]:
    result = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,pgid=,tpgid=,tty=,comm="],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=2,
    )
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6 and all(re.fullmatch(r"-?\d+", part) for part in parts[:4]):
            # macOS gives the path, and a login shell a leading "-"; Linux "tmux: client".
            name = parts[5].rsplit("/", 1)[-1].lstrip("-").split(":")[0]
            pid, parent, group, front = (int(part) for part in parts[:4])
            rows.append(Process(pid, parent, group, front, parts[4], name))
    return rows


def tmux_panes() -> dict[str, Pane]:
    """The pane each attached tmux client is in, by the client's own terminal: of the usual
    server only (one started with -L or -S isn't found, and counts as not known)."""

    if not shutil.which("tmux"):
        return {}
    result = subprocess.run(
        ["tmux", "list-clients", "-F", "#{client_tty} #{pane_id} #{pane_tty}"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=1,
    )
    found = {}
    for line in result.stdout.splitlines() if result.returncode == 0 else ():
        parts = line.split()
        if len(parts) == 3:
            client, pane, tty = parts
            found[client.removeprefix("/dev/")] = Pane(pane, tty.removeprefix("/dev/"))
    return found


def in_front(terminal: int, rows: list[Process]) -> list[Process]:
    """The program in front in each tab and window of the terminal app ``terminal`` (a process
    id): the leader of the foreground group. Which tab the user sees isn't known, so all."""

    children: dict[int, list[Process]] = {}
    for row in rows:
        children.setdefault(row.parent, []).append(row)
    found = []
    todo, seen = [terminal], {terminal}
    while todo:
        for row in children.get(todo.pop(), []):
            if row.pid in seen:
                continue
            seen.add(row.pid)
            todo.append(row.pid)
            if row.pid == row.group == row.front:
                found.append(row)
    return found


def holds_line_breaks(terminal: int | None) -> bool:
    """Whether every tab of the terminal app (looking through tmux) is at a program seen to
    hold a pasted line break. False whenever that can't be told."""

    if not terminal:
        return False
    try:
        rows = processes()
        front = in_front(terminal, rows)
        panes = tmux_panes() if any(row.name == "tmux" for row in front) else {}
    except (OSError, subprocess.SubprocessError):
        return False
    names = set()
    for row in front:
        if row.name == "tmux" and row.tty in panes:
            tty = panes[row.tty].tty
            names |= {
                each.name
                for each in rows
                if each.tty == tty and each.pid == each.group == each.front
            } or {"tmux"}
        else:
            names.add(row.name)
    return bool(names) and names <= HOLDS_LINE_BREAKS


def inside(terminal: int | None) -> frozenset[str] | None:
    """What tells one place inside the terminal app from another when its own window and tab
    are the same: the pane each tmux in it shows. Empty when there is nothing inside; None
    when there is and it can't be asked (ssh, screen, a tmux server of another name)."""

    if not terminal:
        return None
    try:
        front = in_front(terminal, processes())
        if not front or any(row.name in HIDES_PLACES for row in front):
            return None
        clients = [row for row in front if row.name == "tmux"]
        panes = tmux_panes() if clients else {}
    except (OSError, subprocess.SubprocessError):
        return None
    if any(row.tty not in panes for row in clients):
        return None
    return frozenset(f"{row.tty} {panes[row.tty].id}" for row in clients)
