"""Read Aqua Voice: its dictionary, its replacements and the last dictations it keeps, all in
one ``settings.json``.

Written against the published layout of Aqua Voice 0.17.2, which keeps the last 100.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .base import (
    App,
    ImportProblem,
    Item,
    Left,
    Settings,
    clean,
    item,
    read_json,
    support_folder,
    when,
)


def _kept(folder: Path) -> dict[str, Any]:
    path = folder / "settings.json"
    kept = read_json(path) if path.is_file() else {}
    if not isinstance(kept, dict):
        raise ImportProblem("Aqua Voice’s settings.json isn’t laid out as expected")
    return kept


def _list(kept: dict[str, Any], key: str) -> list[Any]:
    value = kept.get(key)
    return value if isinstance(value, list) else []


def _settings(folder: Path, left: Left) -> Settings:
    kept = _kept(folder)
    out = Settings(left)
    for entry in _list(kept, "replacements"):
        if isinstance(entry, dict):
            out.replacement(entry.get("from"), entry.get("to"))
    for word in _list(kept, "dictionary"):
        out.word(word)
    if kept.get("customInstructions") or kept.get("promptSet"):
        left.name("Custom instructions: they are for Aqua Voice’s cloud model")
    return out


def _history(folder: Path, left: Left) -> Iterator[Item]:
    for entry in _list(_kept(folder), "history"):
        if not isinstance(entry, dict):
            continue
        said = clean(entry.get("rawText"))
        made = item(
            left,
            id=entry.get("sessionId"),
            mode="dictation",
            created_at=when(entry.get("timestamp")),
            text=clean(entry.get("content")) or said,
            raw_text=said,
        )
        if made:
            yield made


APP = App(
    key="aqua",
    name="Aqua Voice",
    checked="0.17.2",
    marks=lambda: [support_folder("Aqua Voice")],
    settings=_settings,
    history=_history,
)
