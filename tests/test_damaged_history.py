"""A history.sqlite3 that can't be read: Talkies starts all the same, records, keeps the old file,
brings over what can be read of it, and says so until that was seen."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from test_service import _write_wav, service

from talkies import history_rescue, recording_inbox
from talkies.config import state_dir
from talkies.platform import in_words
from talkies.store import TranscriptStore, is_private
from talkies.wall import Walled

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
        original = f"Row {number}: " + "tea at four, " * 20
        if text != original:
            # A cut through a leaf page can leave the start of one row. Check the exact
            # bytes left in the old file, independently of how many schema pages preceded it.
            assert how is cut_in_half and original.startswith(text) and old.endswith(text.encode())
            assert json.loads(metadata) == {"private": True, "history_partial": True}
        else:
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


def test_it_comes_back_private_at_a_later_start_too(tmp_path, monkeypatch) -> None:
    """Talkies ended, or the disk was full, before it was in the new history."""

    first = service(tmp_path, monkeypatch)
    spoiled(first.store.database, zero_the_header)
    history_rescue.opened(first.store.database)
    folder = tmp_path / "data" / "talkies" / "recordings"
    folder.mkdir(parents=True, exist_ok=True)
    _write_wav(folder / "2026-12-20_10-00-00-000000-dictation.wav")
    instance = service(tmp_path, monkeypatch)
    (row,) = instance.store.recent(limit=10)
    assert is_private(row) and "lost with the damaged history" in str(row)


def leaves(database: Path, words: bytes) -> list[int]:
    """The pages that hold rows with these words."""

    data = database.read_bytes()
    pages = [data[at : at + PAGE] for at in range(0, len(data), PAGE)]
    return [number for number, page in enumerate(pages) if page[:1] == b"\x0d" and words in page]


def readable(database: Path, last: int, what: str = "*") -> list[int]:
    found = []
    with sqlite3.connect(database) as connection:
        for number in range(1, last + 1):
            try:
                ask = f"SELECT {what} FROM transcripts WHERE id = {number}"
                found += [number] if connection.execute(ask).fetchone() else []
            except sqlite3.DatabaseError:
                continue
    return found


@pytest.mark.parametrize("broken", [(3,), (0, 5, 6), (-1,), (2, -2, -1)])
def test_every_row_that_can_be_read_comes_over_also_beside_a_broken_page(tmp_path, broken) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    TranscriptStore(database)
    pages = leaves(database, b": tea at four")

    def noise(data: bytearray) -> None:
        for one in broken:
            data[pages[one] * PAGE : (pages[one] + 1) * PAGE] = b"\x5a\xa5" * (PAGE // 2)

    spoiled(database, noise)
    whole = readable(database, 400)
    assert 300 < len(whole) < 400
    store = history_rescue.opened(database)
    assert sorted(row["id"] for row in store.recent(limit=1000)) == whole


@pytest.mark.parametrize("number", [2**40, 3])
def test_a_last_number_that_is_damage_too_neither_ends_it_early_nor_keeps_it_counting(
    tmp_path, number
) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    TranscriptStore(database)
    pages = leaves(database, b": tea at four")

    def noise(data: bytearray) -> None:
        data[pages[2] * PAGE : (pages[2] + 1) * PAGE] = b"\x5a\xa5" * (PAGE // 2)
        last = pages[-1] * PAGE  # a page of cells, the last of which has the highest number
        cells = int.from_bytes(data[last + 3 : last + 5], "big")
        cell = last + 8 + 2 * (cells - 1)
        at = last + int.from_bytes(data[cell : cell + 2], "big")
        # A length that can't be, then the number, as SQLite writes both.
        parts = [number >> shift & 0x7F for shift in range(42, -1, -7)]
        said = bytes([*(one | 0x80 for one in parts[:-1]), parts[-1]])
        data[at : at + 51] = b"\xff\xff\xff\x7f" + said + b"\xff" * 40

    spoiled(database, noise)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT max(id) FROM transcripts").fetchone() == (number,)
    whole = [one for one in readable(database, 400) if one != number or number > 400]
    began = time.monotonic()
    kept = {row["id"] for row in history_rescue.opened(database).recent(limit=1000)}
    assert time.monotonic() - began < 20
    assert kept >= set(whole) and len(kept) > 350


def test_a_long_meeting_keeps_its_words_when_only_its_lines_are_broken(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    store = TranscriptStore(database)
    for number in range(1, 6):
        store.save(
            mode="meeting",
            text=f"Meeting {number}. " + "We ship on Friday. " * 40,
            audio_path=None,
            note_path=None,
            metadata={"title": f"M{number}", "segments": [f"LINES-{number} " * 6000]},
        )

    def one_page_of_the_third(data: bytearray) -> None:
        page = data.index(b"LINES-3 " * 400) // PAGE + 3
        assert b"LINES-3" in data[page * PAGE : (page + 1) * PAGE]
        data[page * PAGE : page * PAGE + 4] = b"\xff\xff\xff\xff"  # where it goes on

    spoiled(database, one_page_of_the_third)
    rows = {row["id"]: row for row in history_rescue.opened(database).recent(limit=10)}
    assert sorted(rows) == [1, 2, 3, 4, 5]
    assert rows[3]["text"].startswith("Meeting 3.") and is_private(rows[3])
    assert not is_private(rows[2]) and "LINES-2" in rows[2]["metadata_json"]


@pytest.mark.parametrize("room", [12, 40, None])
def test_without_room_on_the_disk_nothing_is_changed_and_it_is_said(
    tmp_path, monkeypatch, room
) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    old = spoiled(database, two_noise_pages)
    connect = TranscriptStore._connect

    def limited(self, waits=None):
        connection = connect(self, waits)
        if "anew" in self.database.name:
            connection.execute(f"PRAGMA max_page_count = {room}")
        return connection

    with monkeypatch.context() as full:
        if room:
            full.setattr(TranscriptStore, "_connect", limited)
        else:
            nearly = shutil.disk_usage(tmp_path)._replace(free=1000)
            full.setattr(history_rescue.shutil, "disk_usage", lambda _path: nearly)
        with pytest.raises(OSError, match="Make room, then start Talkies again") as said:
            history_rescue.opened(database)
    assert "MB free on the disk" in in_words(said.value)
    assert database.read_bytes() == old
    assert [one.name for one in tmp_path.iterdir()] == ["history.sqlite3"]
    assert len(history_rescue.opened(database).recent(limit=1000)) > 300


def test_cut_off_between_its_last_two_steps_the_next_start_finishes_it(
    tmp_path, monkeypatch
) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    spoiled(database, two_noise_pages)

    def no_links(*_paths) -> None:
        raise OSError("this disk has no links")

    replace = os.replace

    def cut_off(old, new) -> None:
        if Path(new) == database:
            raise KeyboardInterrupt
        replace(old, new)

    with monkeypatch.context() as patch:
        patch.setattr(history_rescue.os, "link", no_links)
        patch.setattr(history_rescue.os, "replace", cut_off)
        with pytest.raises(KeyboardInterrupt):
            history_rescue.opened(database)
    assert not database.exists()
    store = history_rescue.opened(database)
    said = history_rescue.trouble(store)
    assert len(store.recent(limit=1000)) > 300 and said
    # Putting a backup in its place would lose what came since, and nothing said so.
    assert "move the one that is there to another folder" in said["text"]
    assert "what you recorded since the backup is only in the one you moved" in said["text"]


def test_a_recording_folder_doesnt_bring_in_again_what_was_deleted(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database)
    recording_inbox.remember(TranscriptStore(database), "abc" * 10)
    spoiled(database, two_noise_pages)
    assert recording_inbox.known(history_rescue.opened(database), "abc" * 10)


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
    assert history_rescue.trouble(store) and len(store.recent(limit=1000)) > 350


def checked(database: Path) -> str:
    with sqlite3.connect(database) as connection:
        ((said,),) = connection.execute("PRAGMA quick_check(20)").fetchall()
    return said


def test_damage_that_leaves_other_pages_unused_is_found_too(tmp_path) -> None:
    """SQLite says it all in one answer, and ends with the pages that nothing leads to any more."""

    database = tmp_path / "history.sqlite3"
    filled(database)
    store = TranscriptStore(database)
    for number in range(3):
        text = f"Long {number}. " + "We ship on Friday. " * 2000
        store.save(mode="note", text=text, audio_path=None, note_path=None, metadata={})
    TranscriptStore(database)

    def where_the_second_goes_on(data: bytearray) -> None:
        page = data.index(b"Long 1. ") // PAGE
        first = data.index(b"We ship on Friday. " * 200, (page + 1) * PAGE) // PAGE
        data[(first + 2) * PAGE : (first + 3) * PAGE] = bytes(PAGE)

    spoiled(database, where_the_second_goes_on)
    assert checked(database).endswith("never used")
    store = history_rescue.opened(database)
    assert history_rescue.trouble(store) and len(store.recent(limit=1000)) > 350


def test_room_that_nothing_uses_is_no_damage(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database, 20)

    def one_page_more(data: bytearray) -> None:
        data[28:32] = (int.from_bytes(data[28:32], "big") + 1).to_bytes(4, "big")
        data += bytes(PAGE)

    spoiled(database, one_page_more)
    assert checked(database).endswith("never used")
    assert history_rescue.trouble(history_rescue.opened(database)) is None


def test_a_folder_whose_name_was_lost_keeps_what_was_in_it_apart(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    filled(database, 20)
    with sqlite3.connect(database) as connection:
        ask = "SELECT rootpage FROM sqlite_master WHERE name = 'folders'"
        ((page,),) = connection.execute(ask).fetchall()

    def the_folders(data: bytearray) -> None:
        data[(page - 1) * PAGE : page * PAGE] = bytes(PAGE)

    spoiled(database, the_folders)
    store = history_rescue.opened(database)
    (folder,) = store.folders()
    assert folder["name"] == "Recovered folder 1" and store.in_folder(folder["id"]) == [7]
    assert "“Recovered folder 1”" in history_rescue.trouble(store)["text"]
    other = store.create_folder("Another client")
    assert store.in_folder(other["id"]) == []
    assert Walled(database, ["Another client"]).recent(limit=10) == []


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


@pytest.mark.parametrize("metadata", ["{}", "{", None, '{"title":"Check"}'])
def test_recovered_zero_filled_text_keeps_only_the_readable_prefix_private(metadata) -> None:
    row = {
        "id": 127,
        "mode": "note",
        "text": "Review the latest " + "\0" * 61,
        "metadata_json": metadata,
        "created_at": "2026-12-01T10:00:00+00:00",
    }
    assert history_rescue._recording(row)
    assert row["text"] == "Review the latest "
    kept = json.loads(row["metadata_json"])
    assert kept["private"] and kept["history_partial"]
    if metadata and "title" in metadata:
        assert kept["title"] == "Check"
