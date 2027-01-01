"""Talkies' own dictionary as a file, out and in, and other apps’ CSV, JSON and Hex words files.

Written out, a CSV has three columns (``kind``, ``heard``, ``write``) and JSON three lists, and
either read back gives the same dictionary. Read in, a file may be simpler or someone else's:
one word on each line, two columns (what is heard, what to write), a JSON list of words, or an
object with the lists under the names other apps use. A Dragon word list has a word on each line,
as it is written and then, after two backslashes, as it is said.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import hex_words
from .base import App, ImportProblem, Item, Left, Settings, clean, one_line, read_file

MAX_BYTES = 5_000_000
FORMATS = ("csv", "json")

_HEARD = ("heard", "phrase", "original", "from", "find", "spoken", "trigger", "incorrect")
_WRITE = ("write", "written", "replacement", "with", "to", "replace", "expansion", "correct")
_WORD = ("word", "words", "term", "terms", "vocabulary")
_WORD_LISTS = ("words", "vocabulary", "dictionary", "custom_words", "vocabularyWords")
_PAIR_LISTS = ("replacements", "wordReplacements")
# A spreadsheet works out a cell that begins with one of these, which may fetch a page or start a
# program, and a word may have come with somebody else's list. With an apostrophe before it, it is
# text. One that has its own apostrophe there gets another, so that taking one off gives it back.
_FORMULA = re.compile(r"'*[=+\-@\t\r]")


# ---- out -------------------------------------------------------------------------------------


def write(replacements: dict[str, str], snippets: dict[str, str], kind: str = "csv") -> str:
    """The dictionary and the snippets as text."""

    ordered = sorted(replacements.items(), key=lambda pair: pair[0].casefold())
    words = [phrase for phrase, text in ordered if phrase == text]
    pairs = [(phrase, text) for phrase, text in ordered if phrase != text]
    saved = sorted(snippets.items(), key=lambda pair: pair[0].casefold())
    if kind == "json":
        data = {
            "talkies_dictionary": 1,
            "words": words,
            "replacements": [{"heard": heard, "write": text} for heard, text in pairs],
            "snippets": [{"heard": heard, "write": text} for heard, text in saved],
        }
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if kind != "csv":
        raise ValueError(f"Not a format: {kind}")
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("kind", "heard", "write"))
    rows = [("word", "", word) for word in words]
    rows += [("replacement", *pair) for pair in pairs] + [("snippet", *pair) for pair in saved]
    for row in rows:
        writer.writerow(f"'{cell}" if _FORMULA.match(cell) else cell for cell in row)
    return out.getvalue()


# ---- in --------------------------------------------------------------------------------------


def read(path: Path, left: Left) -> Settings:
    out = Settings(left)
    if path.suffix.casefold() == ".hexwords":
        hex_words.read(read_file(path, hex_words.MAX_BYTES), out)
        return out
    data = read_file(path, MAX_BYTES)
    try:
        # A spreadsheet's "Unicode text" is UTF-16, and starts with a mark that says so.
        wide = data[:2] in (b"\xff\xfe", b"\xfe\xff")
        text = data.decode("utf-16" if wide else "utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportProblem(f"{path.name} isn’t UTF-8 text") from exc
    if path.suffix.casefold() == ".json" or text.lstrip()[:1] in ("{", "["):
        try:
            kept = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ImportProblem(f"{path.name} isn’t JSON Talkies can read") from exc
        if isinstance(kept, dict) and kept.get("format") == "hex.words":
            hex_words.read(data, out)
        else:
            _from_json(kept, out)
    elif _is_dragon(text, path.suffix.casefold()):
        _from_dragon(text, out)
    else:
        try:
            _from_table(text, out)
        except csv.Error as exc:
            raise ImportProblem(f"{path.name} isn’t CSV Talkies can read") from exc
    return out


_DRAGON = "@version=plato"  # the first line of a list made for Dragon


# Two backslashes may also begin a shared folder's path, which is what to write: "team,\\host".
_SAID_AS = re.compile(r"[^\s\\,;:\"']\\\\[^\s\\]")


def _is_dragon(text: str, suffix: str) -> bool:
    if text.lstrip().casefold().startswith(_DRAGON):
        return True
    return suffix == ".txt" and _SAID_AS.search(text) is not None


def _from_dragon(text: str, out: Settings) -> None:
    for line in text.splitlines():
        written, _, said = (part.strip() for part in line.partition("\\\\"))
        if not written or written.casefold().startswith(_DRAGON):
            continue
        if said:
            out.replacement(said, written)
        else:
            out.word(written)


def _from_table(text: str, out: Settings) -> None:
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(",;\t", key=first.count)
    lines = [
        [cell.strip() for cell in row]
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        if any(cell.strip() for cell in row)
    ]
    if not lines:
        return
    # A Hex vocabulary CSV puts the preferred spelling first. A plain two-column
    # dictionary has the opposite order. Only switch when both headers identify it.
    headings = [one_line(cell).casefold() for cell in lines[0][:2]]
    if headings[0] in ("term (required)", "term") and headings[1:] == ["sounds like"]:
        hex_words.add_terms(
            out,
            ((row[0], row[1].split(",") if len(row) > 1 and row[1] else []) for row in lines[1:]),
        )
        return
    kind, heard, written = _header(lines[0])
    if written is None and heard is None:
        heard, written = 0, 1
    else:
        del lines[0]
    for row in lines:

        def cell(index: int | None, row: list[str] = row) -> str:
            text = row[index] if index is not None and index < len(row) else ""
            ours = kind is not None and text.startswith("'") and _FORMULA.match(text)
            return text[1:] if ours else text

        said, text = cell(heard), cell(written)
        if cell(kind).casefold() == "snippet":
            out.snippet(said, text)
        elif said and text:
            out.replacement(said, text)
        else:
            out.word(said or text)


def _header(row: list[str]) -> tuple[int | None, int | None, int | None]:
    """The columns a first line names (kind, heard, write), or none when it is an entry."""

    names = [one_line(cell).casefold() for cell in row]

    def column(known: tuple[str, ...]) -> int | None:
        return next((i for i, name in enumerate(names) if name in known), None)

    kind, heard, written = column(("kind", "type")), column(_HEARD), column(_WRITE)
    if heard is not None and written is not None:
        return kind, heard, written
    word = column(_WORD)
    if word is not None and len(names) == 1:
        return None, None, word
    return None, None, None


def _from_json(kept: Any, out: Settings) -> None:
    if isinstance(kept, dict):
        known = [key for key in (*_WORD_LISTS, *_PAIR_LISTS, "snippets") if key in kept]
        if not known:  # what is heard: what to write
            _pairs(kept, out.replacement)
            return
        for key in _PAIR_LISTS:
            _pairs(kept.get(key), out.replacement)
        for key in _WORD_LISTS:
            _words(kept.get(key), out)
        _pairs(kept.get("snippets"), out.snippet)
        return
    if not isinstance(kept, list):
        raise ImportProblem("That JSON holds neither a list of words nor replacements")
    _words(kept, out)


def _words(entries: Any, out: Settings) -> None:
    """Words, or among them the pairs some apps keep in the same list."""

    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, str):
            out.word(entry)
        elif isinstance(entry, dict | list):
            heard, text = _pair(entry)
            if heard and text:
                out.replacement(heard, text)
            elif isinstance(entry, dict) and not heard and not text:
                out.word(next((entry[key] for key in _WORD if key in entry), ""))
            else:
                out.word(heard or text)


def _pairs(entries: Any, add: Any) -> None:
    if isinstance(entries, dict):
        for heard, text in entries.items():
            add(heard, text)
    for entry in entries if isinstance(entries, list) else []:
        heard, text = _pair(entry)
        if heard:
            add(heard, text)


def _pair(entry: Any) -> tuple[str, str]:
    if isinstance(entry, list):
        texts = [clean(value) for value in entry[:2]] + ["", ""]
        return texts[0], texts[1]
    if not isinstance(entry, dict):
        return "", ""
    heard = next((entry[key] for key in _HEARD if key in entry), "")
    text = next((entry[key] for key in _WRITE if key in entry), "")
    return clean(heard), clean(text)


def _nothing(_path: Path, _left: Left) -> Iterator[Item]:
    return iter(())


APP = App(
    key="file",
    name="Dictionary file",
    checked="",
    marks=lambda: [],
    settings=read,
    history=_nothing,
)
