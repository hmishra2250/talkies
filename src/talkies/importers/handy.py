"""Read Handy: its custom words (``settings_store.json``) and its past transcripts
(``history.db``). On a Mac and on Linux.

Written against the source of Handy 0.10.3 (MIT). Its settings file also holds the user's API
keys for cloud services: they are never read out of it, shown or imported.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from .base import (
    App,
    ImportProblem,
    Item,
    Left,
    Settings,
    clean,
    inside,
    item,
    open_copy,
    read_json,
    rows,
    support_folder,
    when,
)

FOLDER = "com.pais.handy"


def _marks() -> list[Path]:
    if sys.platform == "darwin":
        return [support_folder(FOLDER)]
    data = os.environ.get("XDG_DATA_HOME") or ""
    return [(Path(data) if data else Path.home() / ".local" / "share") / FOLDER]


def _settings(folder: Path, left: Left) -> Settings:
    out = Settings(left)
    path = folder / "settings_store.json"
    if not path.is_file():
        return out
    kept = read_json(path)
    kept = kept.get("settings", kept) if isinstance(kept, dict) else None
    if not isinstance(kept, dict):
        raise ImportProblem("Handy’s settings_store.json isn’t laid out as expected")
    words = kept.get("custom_words")
    for word in words if isinstance(words, list) else []:
        out.word(word)
    for key, one, many in (
        ("custom_filler_words", "filler word of your own", "filler words of your own"),
        ("post_process_prompts", "post-processing prompt", "post-processing prompts"),
    ):
        value = kept.get(key)
        left.count(one, many, len(value) if isinstance(value, list) else 0)
    return out


def _history(folder: Path, left: Left) -> Iterator[Item]:
    path = folder / "history.db"
    if not path.is_file():
        return
    wanted = (
        "id",
        "file_name",
        "timestamp",
        "transcription_text",
        "post_processed_text",
        "source_name",
    )
    with closing(open_copy(path, "Handy")) as connection:
        for row in rows(connection, "transcription_history", wanted, "ORDER BY id"):
            said = clean(row["transcription_text"])
            source = clean(row["source_name"])  # set for a file it was given to transcribe
            made = item(
                left,
                id=row["id"],
                mode="note" if source else "dictation",
                created_at=when(row["timestamp"]),
                text=clean(row["post_processed_text"]) or said,
                raw_text=said,
                title=source,
                audio=inside(folder / "recordings", row["file_name"]),
            )
            if made:
                yield made


APP = App(
    key="handy",
    name="Handy",
    checked="0.10.3",
    marks=_marks,
    settings=_settings,
    history=_history,
)
