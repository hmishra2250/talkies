"""The Dictionary page's own requests: words changed several at a time, and where each came from.

The dictionary is one table of config.toml, what is heard -> what is written, and says of no entry
who put it there. Those an import added are in its own record (importers.move); those Talkies
offered and the user took are noted here, in a private file, so that the page can say so. A note
holds only as long as the entry is as it was added: once changed, it is the user's own.
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from .config import locked_file, state_dir, write_private_file

LOG = logging.getLogger(__name__)

# Where a word Talkies offered came from: a fix the user made, or the list of names it found
# misspelled in History (misspelled.py).
FIXED, FOUND = "fix", "found"
MOST_AT_ONCE = 2000


def _path() -> Path:
    return state_dir() / "word-origins.json"


def _read() -> dict[str, list[str]]:
    with contextlib.suppress(OSError, ValueError):
        kept = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(kept, dict):
            return {
                str(phrase): [str(one) for one in note]
                for phrase, note in kept.items()
                if isinstance(note, list) and len(note) == 2
            }
    return {}


def remember(entries: Mapping[str, str], source: str, now: Mapping[str, str]) -> None:
    """Note that ``entries`` came from ``source``. ``now``: the dictionary as it is, for the notes
    of words no longer in it to go. A note is a nicety: failing to keep it is only logged."""

    try:
        with locked_file(_path()):
            notes = _read() | {phrase: [text, source] for phrase, text in entries.items()}
            kept = {phrase: note for phrase, note in notes.items() if now.get(phrase) == note[0]}
            write_private_file(_path(), json.dumps(kept) + "\n")
    except OSError as exc:
        LOG.warning("Where a word came from couldn't be noted: %s", type(exc).__name__)


def origins(now: Mapping[str, str]) -> dict[str, str]:
    """Phrase -> "fix", "found", or the name of the app it was brought over from."""

    out = {phrase: note[1] for phrase, note in _read().items() if now.get(phrase) == note[0]}
    from .importers.move import added_words

    for app, entries in added_words().items():
        out |= {phrase: app for phrase, text in entries.items() if now.get(phrase) == text}
    return out


def _change_words(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """{"set": {heard: written}, "remove": [heard], "source": ""}: all of it or none, saved once.
    "dictionary": in the client's list of that name, not the user's own; what those words were
    there comes back as "was"."""

    entries = request.get("set") or {}
    remove = request.get("remove") or []
    if not isinstance(entries, dict) or not isinstance(remove, list):
        raise ValueError("Which words to change is missing")
    if len(entries) + len(remove) > MOST_AT_ONCE:
        raise ValueError(f"That is more than {MOST_AT_ONCE:,} words at once")
    entries = {_line(heard): str(written).strip() for heard, written in entries.items()}
    if name := _line(request.get("dictionary") or ""):
        return {"ok": True, "was": service.change_list(name, entries, _lines(remove))}
    service.add_replacements(entries, _lines(remove))
    source = request.get("source")
    if source in (FIXED, FOUND):
        remember(entries, source, service.config.replacements)
    return {"ok": True}


def _line(text: object) -> str:
    return " ".join(str(text).split())


def _lines(texts: Iterable[object]) -> list[str]:
    return [_line(text) for text in texts]


READS: dict[str, str] = {}
WRITES = {"/api/words": ("change_words", ("set", "remove", "source", "dictionary"))}
COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "change_words": _change_words,
}
