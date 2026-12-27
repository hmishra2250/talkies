"""Reading a config.toml that somebody edited by hand, whatever became of it.

One typing slip, or a file saved in another encoding, must not keep Talkies from starting. What can
be read is used, the lines that can't be are named, and the file stays as the person left it. Until
it is corrected Talkies keeps to the safe side: nothing is sent and nothing old is deleted, whatever
could still be read (config.load_config). The first change in Settings then writes a file that can
be read again, with the person's own kept beside it (``keep``).

A trouble is what the window, the menu and ``talkies status`` say about such a file: ``short`` for
a menu, ``text`` in whole sentences, and the ``file`` and ``line`` it is about. None of them holds
a value from the file, only names of Talkies' own settings: they go into the report for support.
"""

from __future__ import annotations

import codecs
import os
import re
import shutil
import tomllib
from collections.abc import Collection, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from .platform import settings_page, tilde

MOST_LINES = 100  # more that can't be read than this, and it isn't a settings file any more
UNREAD = "# Talkies couldn't read this line: "
# Settings files that were damaged, and where each was kept when a change was saved in its place.
KEPT: dict[str, Path] = {}

_HEADER = re.compile(r"[ \t]*\[")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
# "[behavior", "[behavior}": a table's name with its brackets wrong.
_NEARLY_A_HEADER = re.compile(r"[ \t]*\[[ \t]*([A-Za-z_]+)[^A-Za-z0-9_\"'.]*(?:#.*)?")


class Read(NamedTuple):
    """What a settings file says. ``lines``: those left out, counted from 1. ``encoding``: it
    wasn't UTF-8. ``text``: its text, with the lines left out as comments."""

    values: dict[str, Any]
    text: str
    lines: tuple[int, ...] = ()
    encoding: bool = False

    @property
    def whole(self) -> bool:
        return not self.lines and not self.encoding


def read(path: Path) -> Read:
    """The file, as far as it can be read; OSError when it can't be opened at all."""

    return parse(path.read_bytes())


def parse(data: bytes) -> Read:
    try:
        text = data.decode("utf-8").replace("\r\n", "\n")
        return Read(tomllib.loads(text), text)
    except (ValueError, RecursionError):  # not UTF-8, or not TOML
        pass
    text, encoding = _decoded(data)
    values, text, lines = _what_can_be_read(text)
    return Read(values, text, lines, encoding)


def _decoded(data: bytes) -> tuple[str, bool]:
    """The text, and whether it was in another encoding than Talkies': the usual ones an editor
    saves in, which it often says in the first bytes."""

    for mark, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(mark):
            return data.decode(encoding, "replace").replace("\r\n", "\n"), True
    try:
        return data.decode("utf-8").replace("\r\n", "\n"), False
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace").replace("\r\n", "\n"), True


def _parses(lines: Iterable[str]) -> bool:
    try:
        tomllib.loads("\n".join(lines))
    except (ValueError, RecursionError):
        return False
    return True


def _what_can_be_read(text: str) -> tuple[dict[str, Any], str, tuple[int, ...]]:
    lines = text.split("\n")
    left_out: set[int] = set()
    below_them: set[int] = set()  # what stands under a table's name that can't be read
    mended: set[int] = set()
    while True:
        try:
            values, told = tomllib.loads("\n".join(lines)), "\n".join(lines)
            return values, told, tuple(sorted(left_out | below_them))
        except tomllib.TOMLDecodeError as exc:
            at = _line_of(exc, len(lines))
        except RecursionError:
            at = 0
        # A list or a text that isn't closed is noticed only further on: the line it began on is
        # the last one before which everything can be read. Only a line that can begin one is
        # asked about: each question reads the file up to there, and it may hold many words.
        while at > 1 and not _parses(lines[: at - 1]):
            at -= 1
            while at > 1 and not _begins_more(lines[at - 1]):
                at -= 1
        if at < 1 or len(left_out) >= MOST_LINES or lines[at - 1].startswith(UNREAD):
            return {}, "", tuple(sorted(left_out)) or (1,)
        line = lines[at - 1]
        left_out.add(at)
        if _HEADER.match(line):
            nearly = _NEARLY_A_HEADER.fullmatch(line)
            if nearly and at not in mended:
                mended.add(at)
                lines[at - 1] = f"[{nearly[1]}]"
                continue
            # Whose settings those below it are can't be told: never taken for another table's.
            for below in range(at, len(lines)):
                if _HEADER.match(lines[below]):
                    break
                if lines[below].strip() and not lines[below].lstrip().startswith("#"):
                    lines[below] = _as_comment(lines[below])
                    below_them.add(below + 1)
        lines[at - 1] = _as_comment(line)


def _begins_more(line: str) -> bool:
    """Whether a value begun on this line may go on below it, or a slip on it be noticed only
    there: a ' that isn't closed is, at the end of the file. (One within "..." is a letter.)"""

    if "=" in line and any(mark in line for mark in ('"""', "[", "{")):
        return True
    return "'" in _QUOTED.sub("", line)


def _line_of(error: tomllib.TOMLDecodeError, last: int) -> int:
    found = re.search(r"\(at line (\d+), column \d+\)", str(error))
    return min(int(found[1]), last) if found else last  # "(at end of document)"


def _as_comment(line: str) -> str:
    return UNREAD + "".join(ch if ch == "\t" or ch.isprintable() else "?" for ch in line)


def mentions(data: str, key: str) -> bool:
    """Whether the text sets ``key``, or was meant to, on a line that isn't a comment. A line
    left out counts."""

    for line in data.split("\n"):
        line = line.removeprefix(UNREAD)
        if not line.lstrip().startswith("#") and re.search(rf"\b{re.escape(key)}\b", line):
            return True
    return False


def line_of(text: str, table: str, key: str = "") -> int:
    """The line a table or one of its settings is on, counted from 1; 0 if that can't be told."""

    inside = ""
    for number, line in enumerate(text.split("\n"), 1):
        if header := re.match(r"[ \t]*\[[ \t]*([A-Za-z_]+)[ \t]*\]", line):
            inside = header[1]
            if inside == table and not key:
                return number
        elif re.match(rf"[ \t]*[\"']?{re.escape(key or table)}[\"']?[ \t]*=", line) and (
            inside == table or (not key and not inside)
        ):
            return number
    return 0


def keep(path: Path) -> Path:
    """A copy of the person's file beside it, under a dated name, before Talkies writes one that
    can be read in its place."""

    target = Path(os.path.realpath(path))
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    kept = target.with_name(f"{target.stem}.damaged-{stamp}{target.suffix}")
    shutil.copy2(target, kept)
    KEPT[str(path)] = kept
    return kept


# What is said -----------------------------------------------------------------------------------


def trouble(path: Path, short: str, text: str, *, line: int = 0, kind: str) -> dict[str, Any]:
    return {"kind": kind, "file": str(path), "line": line, "short": short, "text": text}


def _listed(lines: Collection[int]) -> str:
    first = sorted(lines)
    if len(first) == 1:
        return f"line {first[0]}"
    if len(first) <= 4:
        return f"lines {', '.join(map(str, first[:-1]))} and {first[-1]}"
    return f"{len(first)} lines, the first of them line {first[0]},"


SAFE = "Until then nothing leaves this computer, and nothing old is deleted."


def damaged(path: Path, found: Read) -> dict[str, Any]:
    if found.lines:
        what = f"Talkies can’t read {_listed(found.lines)} of its settings file, {path.name}."
        short = f"{path.name} can’t be read at line {found.lines[0]}"
        do = "Correct it"
    else:
        what = f"Talkies’ settings file, {path.name}, isn’t saved as UTF-8 text."
        short = f"{path.name} isn’t saved as UTF-8"
        do = "Save it as UTF-8"
    used = "The rest is used." if found.values else "None of it can be used."
    return trouble(
        path,
        short,
        f"{what} {used} {do} in {tilde(path)}, then start Talkies again. {SAFE}",
        line=found.lines[0] if found.lines else 0,
        kind="settings",
    )


def closed(path: Path, error: OSError) -> dict[str, Any]:
    """The file is there and can't be opened: not damaged, and left alone."""

    if isinstance(error, FileNotFoundError):
        why = f"{tilde(path)} is a link to a file that isn’t there. Put that file back"
    elif isinstance(error, PermissionError):
        why = f"Talkies isn’t allowed to read its settings file, {tilde(path)}. Allow it"
    else:
        why = f"Talkies can’t open its settings file, {tilde(path)}. Look at the disk it is on"
    return trouble(
        path,
        f"{path.name} can’t be opened",
        f"{why}, then start Talkies again. {SAFE}",
        kind="settings",
    )


def wrong_value(path: Path, line: int, name: str, used: object) -> dict[str, Any]:
    where = f"Line {line} of {path.name}" if line else path.name
    value = str(used).lower() if isinstance(used, bool) else "empty" if used == "" else used
    return trouble(
        path,
        f"{path.name}: {name} has a value Talkies doesn’t know",
        f"{where}: {name} has a value Talkies doesn’t know, so it is “{value}” for now. "
        f"Correct it in {tilde(path)}, or choose it in {settings_page()}.",
        line=line,
        kind="value",
    )


def not_a_table(path: Path, line: int, name: str) -> dict[str, Any]:
    where = f"Line {line} of {path.name}" if line else path.name
    return trouble(
        path,
        f"{path.name}: {name} isn’t a list of settings",
        f"{where}: {name} should be a heading, [{name}], with its settings below it. None of "
        f"them are used. Correct it in {tilde(path)}, then start Talkies again.",
        line=line,
        kind="value",
    )


def as_told(troubles: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """``troubles`` as they are now: once a change was saved, the file can be read again, and what
    there is to say is where the old one is."""

    told = []
    for one in troubles:
        kept = KEPT.get(one["file"])
        if kept is None or one["kind"] != "settings":
            told.append(one)
            continue
        text = (
            f"Your settings file couldn’t be read, so Talkies wrote it anew with what could be. "
            f"The old one is {tilde(kept)}. “Never send anything” is on, and nothing old is "
            f"deleted: see {settings_page()}, Privacy."
        )
        told.append({**one, "short": "Your settings file was written anew", "text": text})
    return told
