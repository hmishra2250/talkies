"""A history.sqlite3 that can't be read: Talkies starts all the same, records, keeps the old file,
brings over what can be read of it, and says so until that was seen."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from test_service import _write_wav, service

from talkies import history_rescue
from talkies.config import state_dir
from talkies.store import TranscriptStore, is_private

PAGE = 4096


def filled(database: Path, rows: int = 400) -> list[int]:
    store = TranscriptStore(database)
    folder = store.create_folder("Garden")
    folder = folder["id"] if isinstance(folder, dict) else folder
    made = []
    with store._connect() as connection:
        for number in range(1, rows + 1):
            metadata = {"private": True} if number % 10 == 0 else {}
            made.append(
                connection.execute(
                    "INSERT INTO transcripts (created_at, mode, text, metadata_json, folder_id) "
                    "VALUES (?, 'dictation', ?, ?, ?)",
                    (
                        f"2026-12-01T10:00:{number % 60:02d}+00:00",
                        f"Row {number}: " + "tea at four, " * 20,
                        json.dumps(metadata),
                        folder if number == 7 else None,
                    ),
                ).lastrowid
            )
    return made


def zero_the_header(data: bytearray) -> None:
    data[:100] = bytes(100)


def cut_in_half(data: bytearray) -> None:
    del data[len(data) // 2 :]


def two_noise_pages(data: bytearray) -> None:
    for page in (len(data) // PAGE // 3, len(data) // PAGE // 2):
        data[page * PAGE : (page + 1) * PAGE] = b"\x5a\xa5" * (PAGE // 2)


def spoiled(database: Path, how) -> bytes:
    data = bytearray(database.read_bytes())
    how(data)
    database.write_bytes(data)
    return bytes(data)


@pytest.mark.parametrize(
    ("how", "least"), [(zero_the_header, 0), (cut_in_half, 100), (two_noise_pages, 250)]
)
def test_talkies_starts_keeps_the_old_file_and_what_can_be_read(
    tmp_path, monkeypatch, how, least
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    database = state_dir() / "history.sqlite3"
    filled(database)
    old = spoiled(database, how)
    with pytest.raises(sqlite3.DatabaseError):
        TranscriptStore(database).recent(limit=1000)

    instance = service(tmp_path, monkeypatch)
    (trouble,) = instance.status()["troubles"]
    aside = Path(trouble["file"])
    assert aside.read_bytes() == old and aside.parent == database.parent
    assert str(aside) in trouble["text"]

    with instance.store._connect() as connection:
        kept = connection.execute("SELECT id, text, metadata_json FROM transcripts").fetchall()
    assert len(kept) >= least
    for number, text, metadata in kept:
        assert text.startswith(f"Row {number}: ")
        assert json.loads(metadata) == ({"private": True} if number % 10 == 0 else {})

    instance.handle({"command": "start", "mode": "dictation"})
    said = instance.handle({"command": "stop"})
    assert said["ok"] and instance.store.get(said["transcript_id"])["text"]
    assert said["transcript_id"] > 400  # never a number that meant another recording


def test_it_is_said_until_it_was_seen_and_the_old_file_stays(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    database = state_dir() / "history.sqlite3"
    filled(database, 20)
    spoiled(database, zero_the_header)
    service(tmp_path, monkeypatch)
    instance = service(tmp_path, monkeypatch)  # the next start opens a sound one
    assert [one["kind"] for one in instance.status()["troubles"]] == ["history"]
    short = instance.status()["troubles"][0]["short"]
    assert instance.handle({"command": "trouble_seen", "short": "another"})["troubles"]
    assert instance.handle({"command": "trouble_seen", "short": short})["ok"]
    assert instance.status()["troubles"] == []
    assert service(tmp_path, monkeypatch).status()["troubles"] == []
    assert len(list(database.parent.glob("history.damaged-*.sqlite3"))) == 1


def test_sound_without_its_words_comes_back_private(tmp_path, monkeypatch) -> None:
    first = service(tmp_path, monkeypatch)
    folder = tmp_path / "data" / "talkies" / "recordings"
    folder.mkdir(parents=True, exist_ok=True)
    sound = folder / "2026-12-20_10-00-00-000000-dictation.wav"
    _write_wav(sound)
    spoiled(first.store.database, zero_the_header)
    instance = service(tmp_path, monkeypatch)
    (row,) = instance.store.recent(limit=10)
    assert row["audio_path"] == str(sound) and is_private(row)
    assert "lost with the damaged history" in str(row)


def test_a_journal_beside_the_old_file_goes_with_it(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database, 20)
    spoiled(database, zero_the_header)
    Path(f"{database}-wal").write_bytes(b"left by another program")
    store = history_rescue.opened(database)
    (aside,) = tmp_path.glob("history.damaged-*.sqlite3")
    assert Path(f"{aside}-wal").exists() or not Path(f"{database}-wal").exists()
    assert store.recent(limit=10) == []


@pytest.mark.parametrize("reason", ["locked", "no permission"])
def test_another_error_is_never_taken_for_damage(tmp_path, monkeypatch, reason) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database, 20)
    if reason == "locked":
        monkeypatch.setattr(TranscriptStore, "_waits", 0.01)
        holder = sqlite3.connect(database, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
    else:
        database.chmod(0)
    try:
        with pytest.raises(sqlite3.OperationalError):
            history_rescue.opened(database)
    finally:
        if reason == "locked":
            holder.close()
        else:
            database.chmod(0o600)
    assert [one.name for one in tmp_path.glob("*.sqlite3")] == ["history.sqlite3"]
    assert len(history_rescue.opened(database).recent(limit=100)) == 20


def test_a_broken_page_that_opening_doesnt_read_is_found_at_the_start(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    TranscriptStore(database)  # its words folded and counted: the next start reads less

    def last_row(data: bytearray) -> None:
        page = data.rindex(b"Row 400: ") // PAGE
        data[page * PAGE : (page + 1) * PAGE] = b"\x5a" * PAGE

    spoiled(database, last_row)
    TranscriptStore(database)  # nothing is noticed here
    store = history_rescue.opened(database)
    assert store.begun_anew and len(store.recent(limit=1000)) > 350


def test_an_empty_file_and_a_sound_one_are_opened_as_ever(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    database.touch()
    assert history_rescue.trouble(history_rescue.opened(database)) is None
    assert [one.name for one in tmp_path.glob("*.sqlite3")] == ["history.sqlite3"]


def test_a_long_history_is_brought_over_in_seconds(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database, 5000)
    spoiled(database, cut_in_half)
    began = time.monotonic()
    history_rescue.opened(database)
    assert time.monotonic() - began < 20
