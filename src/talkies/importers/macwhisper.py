"""Read MacWhisper: its dictations, its recorded meetings with their speakers, and the files it
has transcribed, from ``Database/main.sqlite``.

Written against MacWhisper 15.10 as an open tool (mac-whisper-tool, MIT) reads it. Of the
``dictation`` table only the text, app and deletion columns are published, so the others are
looked for by name, and a dictation with no date that can be read stays behind. Where its
replacements are kept isn't published either.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from itertools import groupby
from pathlib import Path
from typing import Any

from .base import (
    App,
    Item,
    Left,
    Settings,
    app_name,
    apple_time,
    clean,
    columns,
    item,
    number,
    open_copy,
    record_id,
    rows,
    seconds,
    support_folder,
    talk,
    when,
)

CONTAINER = "Library/Containers/com.goodsnooze.MacWhisper"
_DATES = ("dateCreated", "date", "createdAt", "timestamp")
_LENGTHS = ("duration", "audioDuration", "playbackDuration")
# Where a session came from: the column naming it, its table, and that table's title columns.
_SOURCES = (
    ("recordedMeetingID", "recordedmeeting", ("title", "matchedCalendarTitle")),
    ("systemAudioRecordingID", "systemaudiorecording", ("title",)),
    ("voiceMemoID", "voicememos", ("title",)),
    ("podcastID", "podcast", ("title",)),
    ("downloadMetadataID", "downloadmetadata", ("youtubeTitle",)),
)
_MEETINGS = ("recordedMeetingID", "systemAudioRecordingID")


def _marks() -> list[Path]:
    # The second is the App Store edition's: only that the folder is there is looked at.
    return [support_folder("MacWhisper"), Path.home() / CONTAINER]


def _locate() -> Path | None:
    places = [
        support_folder("MacWhisper"),
        Path.home() / CONTAINER / "Data/Library/Application Support/MacWhisper",
    ]
    return next((place for place in places if _database(place).is_file()), None)


def _database(folder: Path) -> Path:
    return folder / "Database" / "main.sqlite"


def _settings(folder: Path, left: Left) -> Settings:
    left.name("Replacements: where MacWhisper keeps them isn’t published. Export and import them")
    left.name("AI prompts: they are for the services set up in MacWhisper")
    return Settings(left)


def _history(folder: Path, left: Left) -> Iterator[Item]:
    path = _database(folder)
    if not path.is_file():
        return
    with closing(open_copy(path, "MacWhisper")) as connection:
        yield from _dictations(connection, left)
        yield from _sessions(connection, left)


def _date(value: object) -> Any:
    """A date as text, or a number: since 1970 when it is large enough to be, else since 2001."""

    stamp = number(value)
    if stamp is None:
        return when(value)
    return when(stamp) if stamp > 1_000_000_000 else apple_time(stamp)


def _dictations(connection: sqlite3.Connection, left: Left) -> Iterator[Item]:
    have = columns(connection, "dictation")
    date = next((name for name in _DATES if name in have), "dateCreated")
    length = next((name for name in _LENGTHS if name in have), "duration")
    wanted = ("id", "transcribedText", "processedText", "targetAppBundleID", "dateDeleted")
    for row in rows(connection, "dictation", (*wanted, date, length), "ORDER BY rowid"):
        if row["dateDeleted"] is not None:
            continue
        said = clean(row["transcribedText"])
        made = item(
            left,
            id=f"dictation-{key}" if (key := record_id(row["id"])) else "",  # not a session's
            mode="dictation",
            created_at=_date(row[date]),
            text=clean(row["processedText"]) or said,
            raw_text=said,
            seconds=seconds(row[length]),
            app=app_name(row["targetAppBundleID"]),
        )
        if made:
            yield made


def _sessions(connection: sqlite3.Connection, left: Left) -> Iterator[Item]:
    named = {
        column: {row["id"]: row for row in rows(connection, table, ("id", "duration", *titles))}
        for column, table, titles in _SOURCES
    }
    titles = {column: names for column, _table, names in _SOURCES}
    people = {row["id"]: row["name"] for row in rows(connection, "speaker", ("id", "name"))}
    wanted = (
        "id",
        "dateCreated",
        "dateDeleted",
        "playbackDuration",
        "aiTitle",
        "userChosenTitle",
        "originalFilename",
        *named,
    )
    sessions = {
        row["id"]: row
        for row in rows(connection, "session", wanted, "ORDER BY rowid")
        if row["dateDeleted"] is None
    }

    def made(key: object, lines: Any, text: str = "") -> Item | None:
        row = sessions.pop(key)
        column = next((name for name in named if row[name] is not None), "")
        source = named[column].get(row[column], {}) if column else {}
        own = [source.get(name) for name in titles.get(column, ())]
        title = next(
            (
                value
                for value in (row["userChosenTitle"], row["aiTitle"], *own, row["originalFilename"])
                if clean(value)
            ),
            "",
        )
        segments, voices, spoken = talk(lines)
        return item(
            left,
            id=key,
            mode="meeting" if column in _MEETINGS else "note",
            created_at=_date(row["dateCreated"]),
            text=spoken or text,
            seconds=seconds(source.get("duration")) or seconds(row["playbackDuration"]),
            title=title,
            segments=segments,
            voices=voices,
        )

    spoken = rows(
        connection,
        "transcriptline",
        ("sessionId", "start", "end", "text", "speakerID"),
        "ORDER BY sessionId, start",
    )
    for key, lines in groupby(spoken, key=lambda row: row["sessionId"]):
        if key in sessions:
            found = made(key, (_line(row, people) for row in lines))
            if found:
                yield found
    # Those with no lines of their own have their text in one piece, if they have any.
    for row in rows(connection, "session", ("id", "fullText"), "ORDER BY rowid"):
        if row["id"] in sessions:
            found = made(row["id"], (), clean(row["fullText"]))
            if found:
                yield found


def _line(row: dict[str, Any], people: dict[Any, Any]) -> tuple[object, object, object, object]:
    begins, ends = number(row["start"]), number(row["end"])  # in milliseconds
    who = row["speakerID"]
    return (
        None if begins is None else begins / 1000,
        None if ends is None else ends / 1000,
        row["text"],
        clean(people.get(who)) or who,
    )


APP = App(
    key="macwhisper",
    name="MacWhisper",
    checked="15.10",
    marks=_marks,
    locate=_locate,
    settings=_settings,
    history=_history,
)
