"""Read VoiceInk: its vocabulary and word replacements (``dictionary.store``) and its past
transcripts (``default.store``), both SQLite databases written by SwiftData.

Written against the source of VoiceInk 2.30, read for the names of its tables and folders.
VoiceInk is GPL: nothing of it is copied here.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .base import (
    App,
    Item,
    Left,
    Settings,
    apple_time,
    clean,
    inside,
    item,
    open_copy,
    rows,
    seconds,
    support_folder,
)

FOLDER = "com.prakashjoshipax.VoiceInk"


def _settings(folder: Path, left: Left) -> Settings:
    out = Settings(left)
    left.name("Modes and prompts: they are for the AI service set up in VoiceInk")
    path = folder / "dictionary.store"
    if not path.is_file():
        left.name(
            "The dictionary: this VoiceInk doesn’t keep it where version 2 does. Export it from "
            "VoiceInk and import the file"
        )
        return out
    with closing(open_copy(path, "VoiceInk")) as connection:
        wanted = ("ZORIGINALTEXT", "ZREPLACEMENTTEXT", "ZISENABLED")
        for row in rows(connection, "ZWORDREPLACEMENT", wanted, "ORDER BY rowid"):
            if row["ZISENABLED"] == 0:
                left.count("replacement turned off there", "replacements turned off there")
                continue
            # One entry can list several spellings, with commas between them.
            for heard in clean(row["ZORIGINALTEXT"]).split(","):
                out.replacement(heard, row["ZREPLACEMENTTEXT"])
        for row in rows(connection, "ZVOCABULARYWORD", ("ZWORD",), "ORDER BY rowid"):
            out.word(row["ZWORD"])
    return out


def _history(folder: Path, left: Left) -> Iterator[Item]:
    path = folder / "default.store"
    if not path.is_file():
        return
    wanted = (
        "ZID",
        "ZTEXT",
        "ZRAWTEXT",
        "ZENHANCEDTEXT",
        "ZTIMESTAMP",
        "ZDURATION",
        "ZTRANSCRIPTIONSTATUS",
        "ZAUDIOFILEURL",
    )
    with closing(open_copy(path, "VoiceInk")) as connection:
        for row in rows(connection, "ZTRANSCRIPTION", wanted, "ORDER BY rowid"):
            if row["ZTRANSCRIPTIONSTATUS"] not in (None, "", "completed"):
                left.count("dictation that never finished", "dictations that never finished")
                continue
            text = clean(row["ZTEXT"])
            made = item(
                left,
                id=row["ZID"],
                mode="dictation",
                created_at=apple_time(row["ZTIMESTAMP"]),
                text=clean(row["ZENHANCEDTEXT"]) or text,
                raw_text=clean(row["ZRAWTEXT"]) or text,
                seconds=seconds(row["ZDURATION"]),
                audio=_audio(folder, row["ZAUDIOFILEURL"]),
            )
            if made:
                yield made


def _audio(folder: Path, address: object) -> Path | None:
    """Its recording, by the last part of the address alone, in VoiceInk's own folder."""

    try:
        name = unquote(urlsplit(clean(address)).path).rsplit("/", 1)[-1]
    except ValueError:
        return None
    return inside(folder / "Recordings", name)


APP = App(
    key="voiceink",
    name="VoiceInk",
    checked="2.30",
    marks=lambda: [support_folder(FOLDER)],
    settings=_settings,
    history=_history,
)
