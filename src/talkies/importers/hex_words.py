"""Read Hex v1 vocabulary exports into the existing dictionary preview.

This is an independent importer for ordinary files described by Hex's public format.
Unsupported entries stay behind with a count. Nothing in a file is executed.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Iterable

from .base import MAX_DICTIONARY, ImportProblem, Settings, clean

MAX_BYTES = 8 * 1024 * 1024
_HIDDEN = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f"
    "\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\ufff9-\ufffb]"
)


def _skip(out: Settings, reason: str) -> None:
    out.left.count(f"Hex entry {reason}", f"Hex entries {reason}")


def _name(value: object, limit: int = 64, words: int | None = None) -> str:
    if not isinstance(value, str):
        return ""
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if (
        not value
        or _HIDDEN.search(value)
        or len(value) > limit
        or not any(character.isalnum() for character in value)
        or (words is not None and len(value.split()) > words)
    ):
        return ""
    return value


def add_terms(
    out: Settings, rows: Iterable[tuple[object, object]], *, blocked: set[str] | None = None
) -> None:
    """Reserve canonical terms first, then add each sounds-like spelling as a correction."""

    blocked = blocked or set()
    kept: list[tuple[str, object]] = []
    seen: set[str] = set()
    used = {key.casefold() for key in out.words | out.replacements}
    for term, aliases in rows:
        word = _name(term)
        if not word:
            _skip(out, "with an invalid or unsupported term")
            continue
        key = word.casefold()
        if key in blocked:
            _skip(out, "whose term conflicts with an unsupported explicit replacement")
            continue
        if key in seen:
            _skip(out, "with a repeated term")
            continue
        if key not in used and len(out.words) + len(out.replacements) >= MAX_DICTIONARY:
            _skip(out, "past the dictionary entry limit")
            continue
        seen.add(key)
        out.word(word)
        used.add(key)
        kept.append((word, aliases))
    existing = {key.casefold(): value for key, value in (out.words | out.replacements).items()}
    for word, aliases in kept:
        if not isinstance(aliases, list):
            _skip(out, "with an invalid sounds-like list")
            continue
        if len(aliases) > 16:
            _skip(out, "with more than 16 sounds-like spellings")
        for value in aliases[:16]:
            alias = _name(value, words=8)
            if not alias:
                _skip(out, "with an invalid sounds-like spelling")
                continue
            if alias.casefold() in blocked:
                _skip(out, "whose spelling conflicts with an unsupported explicit replacement")
                continue
            if alias.casefold() == word.casefold():
                continue
            conflict = existing.get(alias.casefold())
            if conflict is not None and conflict != word:
                _skip(out, "whose sounds-like spelling conflicts with another entry")
                continue
            out.replacement(alias, word)
            if alias in out.replacements:
                existing[alias.casefold()] = word


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("a repeated JSON key")
        result[key] = value
    return result


def _number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("a non-finite JSON number")
    return number


def _constant(_value: str) -> None:
    raise ValueError("a non-finite JSON constant")


def _check_text(text: str) -> None:
    depth, quoted, escaped = 0, False, False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in "[{":
            depth += 1
            if depth > 8:
                raise ValueError("more than eight levels of JSON")
        elif character in "]}":
            depth -= 1


def _check_strings(value: object) -> None:
    if isinstance(value, str):
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise ValueError("a lone Unicode surrogate")
    elif isinstance(value, list):
        for child in value:
            _check_strings(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            _check_strings(key)
            _check_strings(child)


def read(data: bytes, out: Settings) -> None:
    """Add supported entries from a strict v1 file, refusing malformed documents whole."""

    if len(data) > MAX_BYTES:
        raise ImportProblem("The Hex words file is larger than 8 MiB")
    try:
        text = data.decode("utf-8-sig")
        _check_text(text)
        value = json.loads(
            text,
            object_pairs_hook=_object,
            parse_float=_number,
            parse_int=_number,
            parse_constant=_constant,
        )
        _check_strings(value)
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ImportProblem("That is not a valid Hex words file") from exc
    if not isinstance(value, dict) or value.get("format") != "hex.words":
        raise ImportProblem("That is not a Hex words file")
    version = value.get("version")
    if isinstance(version, bool) or version != 1:
        raise ImportProblem("Only Hex words version 1 can be imported")
    replacements = value.get("replacements", [])
    vocabulary = value.get("vocabulary", [])
    if not isinstance(replacements, list):
        _skip(out, "with an invalid replacements list")
        replacements = []
    if len(replacements) > 1000:
        _skip(out, "after the first 1,000 replacements")
    blocked: set[str] = set()
    for entry in replacements[:1000]:
        if not isinstance(entry, dict):
            _skip(out, "with an invalid replacement")
            continue
        heard = _name(entry.get("heard"), limit=128, words=8)
        written = entry.get("write")
        if not heard or not isinstance(written, str):
            _skip(out, "with an invalid replacement")
            continue
        written = unicodedata.normalize("NFC", written.replace("\r\n", "\n").replace("\r", "\n"))
        if _HIDDEN.search(written.replace("\n", "").replace("\t", "")) or len(written) > 1000:
            _skip(out, "with an invalid or unsupported replacement")
            blocked.add(heard.casefold())
        elif clean(written) != written:
            _skip(out, "whose replacement needs leading or trailing spaces")
            blocked.add(heard.casefold())
        else:
            out.replacement(heard, written)
            if not written:
                blocked.add(heard.casefold())
    if not isinstance(vocabulary, list):
        _skip(out, "with an invalid vocabulary list")
        return
    if len(vocabulary) > 500:
        _skip(out, "after the first 500 terms")
    rows = []
    for entry in vocabulary[:500]:
        if not isinstance(entry, dict):
            _skip(out, "with an invalid vocabulary entry")
        else:
            rows.append((entry.get("term"), entry.get("soundsLike", [])))
    add_terms(out, rows, blocked=blocked)
