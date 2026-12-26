"""An update never costs a word or a setting, and the version before can be put back: what 0.2.1
wrote is opened by this version, and what this version writes stays what 0.2.1 can read and add
to. tests/last_release.py says how its files were made, and makes those of the next release."""

from __future__ import annotations

import shutil
import sqlite3
import tomllib
from pathlib import Path

import last_release
import pytest

from talkies import config, modes
from talkies.store import TranscriptStore

RELEASE = Path(__file__).with_name("fixtures") / "release-0.2.1"
SECTIONS = ("audio", "transcription", "behavior", "window")


@pytest.fixture
def kept(tmp_path: Path) -> Path:
    """The release's files where they can be written to."""

    return Path(shutil.copytree(RELEASE, tmp_path / "release"))


def _tables(path: Path) -> dict[str, list[tuple]]:
    """Each table's columns as (name, type, may not be empty, default, key)."""

    with sqlite3.connect(path) as connection:
        names = [
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {
            name: [row[1:] for row in connection.execute(f"PRAGMA table_info({name})")]
            for name in names
        }


def _rows(path: Path, columns: str = "*") -> list[tuple]:
    with sqlite3.connect(path) as connection:
        return connection.execute(f"SELECT {columns} FROM transcripts ORDER BY id").fetchall()


def test_the_history_of_the_last_release_opens_with_every_word(kept: Path) -> None:
    path = kept / "history.sqlite3"
    # search_text and word_count are worked out from the rest, when a history is opened.
    worked_out = {"search_text", "word_count"}
    names = [name for name, *_ in _tables(path)["transcripts"] if name not in worked_out]
    columns = ", ".join(names)
    before = _rows(path, columns)
    store = TranscriptStore(path)
    assert _rows(path, columns) == before and len(before) == 5
    corrected, lost, note, meeting, private = (store.get(row) for row in range(1, 6))
    assert corrected["text"] == "Ask Priya about it." and corrected["edited_at"]
    assert corrected["raw_text"] == "um ask Kriya about it" and corrected["app_name"] == "Slack"
    assert lost["status"] == "failed" and lost["audio_path"] == "/invented/lost.wav"
    assert note["text"] == "Naïve “quotes” and अलग words"
    assert "Ship on Friday" in meeting["metadata_json"] and meeting["folder_id"]
    assert '"private": true' in private["metadata_json"]
    assert [folder["name"] for folder in store.folders()] == ["Atlas"]
    # And goes on being used.
    new = store.save(mode="note", text="New", audio_path=None, note_path=None, metadata={})
    assert store.get(new)["text"] == "New" and len(_rows(path)) == 6


def test_the_last_release_can_go_on_with_a_history_of_this_version(tmp_path: Path) -> None:
    """Whoever puts the version before back has all that was said since. It opens any later
    history and writes the columns it knows, so columns and tables may only be added."""

    path = tmp_path / "history.sqlite3"
    last_release.history(path)
    now = _tables(path)
    for table, columns in _tables(RELEASE / "history.sqlite3").items():
        there = now[table]
        known = [name for name, *_ in columns]
        assert [row for row in there if row[0] in known] == columns, table
        for name, _type, needed, default, _key in there:
            assert name in known or not needed or default is not None, f"{table}.{name}"
    # As 0.2.1's store.save and update_text write.
    with sqlite3.connect(path) as connection:
        connection.execute(
            """INSERT INTO transcripts (id, created_at, mode, text, audio_path, note_path,
                                        metadata_json, status, raw_text, duration_seconds, app_name)
               VALUES (90, '2026-12-22T10:00:00+00:00', 'dictation', 'Said with the older one',
                       NULL, NULL, '{}', 'pasted', 'said with the older one', 2.0, 'Slack')"""
        )
        connection.execute(
            "UPDATE transcripts SET text = 'Ask Ana about it.', edited_at = ? WHERE id = 1",
            ("2026-12-22T10:01:00+00:00",),
        )
    store = TranscriptStore(path)
    assert store.get(90)["text"] == "Said with the older one"
    assert [row["id"] for row in store.search(limit=5, query="older one")] == [90]
    assert [row["id"] for row in store.search(limit=5, query="Ask Ana")] == [1]


def test_the_settings_of_the_last_release_are_all_kept(kept: Path) -> None:
    path = kept / "config.toml"
    said, now = tomllib.loads(path.read_text(encoding="utf-8")), config.load_config(path)
    for section in SECTIONS:
        for key, value in said[section].items():
            assert getattr(getattr(now, section), key) == value, f"{section}.{key}"
    assert now.behavior.never_send is True and now.transcription.language == "hi"
    for table in ("replacements", "snippets", "transforms", "named_transforms", "transform_keys"):
        assert getattr(now, table) == said[table] != {}, table
    assert now.styles["Notes"] == "formal" and now.project_folders == said["project_folders"]
    assert modes.of(now)["Client"].instruction == "Write as an email"


def test_what_the_last_release_doesnt_know_is_still_there_after_it(kept: Path) -> None:
    """A file of this version in which 0.2.1 turned pasting off, added a word and changed and
    renamed a mode: the client's words and the mode's website came back with this version."""

    path = kept / "config-changed-by-it.toml"
    _all_there(config.load_config(path))


def test_what_a_later_version_adds_is_kept_by_this_one(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    last_release.newer(path)
    text = path.read_text(encoding="utf-8")
    text = text.replace("[behavior]\n", '[behavior]\nfrom_later = "kept"\n', 1)
    path.write_text(text + '\n[later]\n"a" = 1\n', encoding="utf-8")
    tables = config.load_config(path).modes
    tables["Client"]["later_field"] = "kept"
    config.save_modes(tables, path)
    last_release.change(path)
    _all_there(config.load_config(path))
    said = tomllib.loads(path.read_text(encoding="utf-8"))
    assert said["behavior"]["from_later"] == "kept" and said["later"] == {"a": 1}
    assert said["modes"]["Client mail"]["later_field"] == "kept"


def test_the_last_release_reads_what_this_version_writes(tmp_path: Path) -> None:
    """0.2.1 takes a value as it finds it: one that turned from a number into a text would stop
    it. A setting that has to become something else needs a new name."""

    path = tmp_path / "config.toml"
    last_release.newer(path)
    now = tomllib.loads(path.read_text(encoding="utf-8"))
    then = tomllib.loads((RELEASE / "config.toml").read_text(encoding="utf-8"))
    for section in SECTIONS:
        for key, value in then[section].items():
            if key in now[section]:
                assert type(now[section][key]) is type(value), f"{section}.{key}"


def _all_there(now: config.Config) -> None:
    assert now.dictionaries == last_release.CLIENTS
    assert now.audio.system_audio_app == "com.example.calls"
    mode = modes.of(now)["Client mail"]
    assert mode.instruction == "Write as a short email"
    for key, value in last_release.CLIENT_MODE.items():
        kept = getattr(mode, key)
        assert (list(kept) if isinstance(kept, tuple) else kept) == value, key
    assert now.behavior.paste is False and now.behavior.never_send is True
    assert now.replacements["foo bar"] == "FooBar" and now.replacements["talkys"] == "Talkies"
