import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from talkies.store import (
    TranscriptStore,
    is_private,
    replace_note_transcript,
    write_note,
    write_sidecar,
)
from talkies.wall import ReadOnlyStore


def test_store_round_trip(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="dictation",
        text="local speech",
        audio_path=None,
        note_path=None,
        metadata={"model": "small.en"},
    )
    row = store.recent(1)[0]
    assert row["id"] == transcript_id
    assert row["text"] == "local speech"


def test_search_cursor_reaches_older_transcripts(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    ids = [
        store.save(
            mode="dictation", text=f"entry {index}", audio_path=None, note_path=None, metadata={}
        )
        for index in range(4)
    ]
    first = store.search(limit=2)
    second = store.search(limit=2, before_id=int(first[-1]["id"]))
    assert [row["id"] for row in first + second] == list(reversed(ids))


def test_history_is_in_the_order_things_were_said_not_added(tmp_path: Path) -> None:
    import sqlite3

    database = tmp_path / "history.sqlite3"
    store = TranscriptStore(database)
    india, new_york = timezone(timedelta(hours=5, minutes=30)), timezone(timedelta(hours=-5))
    now = datetime(2026, 12, 9, 8, 0, tzinfo=india)

    def save(text: str, created_at: datetime) -> int:
        return store.save(
            mode="dictation",
            text=text,
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=created_at,
        )

    today = save("today", now)
    yesterday = save("yesterday", now - timedelta(days=1))
    # Imported afterwards from another app: older, with newer ids. And one said in New York,
    # earlier on its clock (01:00) but later in fact (11:30 in India).
    imported_old = save("last month", now - timedelta(days=30))
    in_new_york = save("in New York", datetime(2026, 12, 9, 1, 0, tzinfo=new_york))
    said = [in_new_york, today, yesterday, imported_old]
    assert [row["id"] for row in store.search()] == said
    first = store.search(limit=2)
    second = store.search(limit=2, before_id=int(first[-1]["id"]))
    assert [row["id"] for row in first + second] == said
    # The row a page ended with is deleted before the next page: it goes on by id.
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM transcripts WHERE id = ?", (today,))
    assert [row["id"] for row in store.search(before_id=today, before_at=now.isoformat())] == [
        yesterday,
        imported_old,
    ]


def test_store_migrates_and_keeps_searchable_corrections(tmp_path: Path) -> None:
    import sqlite3

    database = tmp_path / "history.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """CREATE TABLE transcripts (
                id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL,
                text TEXT NOT NULL, audio_path TEXT, note_path TEXT, metadata_json TEXT NOT NULL
            )"""
        )
        connection.execute(
            """INSERT INTO transcripts(created_at, mode, text, metadata_json)
               VALUES('2026-01-01T00:00:00+00:00', 'dictation', 'old text', '{}')"""
        )
    store = TranscriptStore(database)
    assert store.search(query="old")[0]["status"] == "saved"
    assert store.update_text(1, "corrected text")
    assert store.search(query="corrected")[0]["raw_text"] is None
    assert store.get(1)["edited_at"] is not None


def test_expired_dictation_audio_is_pruned_but_note_audio_remains(tmp_path: Path) -> None:
    import sqlite3

    store = TranscriptStore(tmp_path / "history.sqlite3")
    dictation_audio = tmp_path / "dictation.wav"
    note_audio = tmp_path / "note.wav"
    dictation_audio.write_bytes(b"audio")
    note_audio.write_bytes(b"audio")
    first = store.save(
        mode="dictation",
        text="old dictation",
        audio_path=dictation_audio,
        note_path=None,
        metadata={},
    )
    second = store.save(
        mode="note",
        text="old note",
        audio_path=note_audio,
        note_path=None,
        metadata={},
    )
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET created_at = '2020-01-01T00:00:00+00:00'")
    assert store.prune_audio(14) == 1
    assert store.get(first)["audio_path"] is None
    assert store.get(second)["audio_path"] == str(note_audio)
    assert not dictation_audio.exists()
    assert note_audio.exists()


def test_corrected_audio_can_be_exported_for_benchmark(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio = tmp_path / "dictation.wav"
    audio.write_bytes(b"audio")
    transcript_id = store.save(
        mode="dictation",
        text="heard words",
        audio_path=audio,
        note_path=None,
        metadata={},
        raw_text="heard words",
    )
    assert store.corrected_pairs() == []
    assert store.update_text(transcript_id, "correct words")
    assert store.corrected_pairs() == [{"audio": str(audio), "reference": "correct words"}]


def test_stats_keep_word_totals_but_ignore_untrusted_durations_for_wpm(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    store.save(
        mode="dictation",
        text="one two three four five six seven eight nine ten",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=6.0,
        status="pasted",
    )
    store.save(
        mode="dictation",
        text="missing duration still counts",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=None,
        status="pasted",
    )
    store.save(
        mode="dictation",
        text="tiny duration would explode wpm",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=0.005,
        status="pasted",
    )
    store.save(
        mode="dictation",
        text="this row has an implausibly short captured duration",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=1.0,
        status="saved",
    )
    store.save(
        mode="dictation",
        text="failed transcript ignored",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=10.0,
        status="failed",
    )
    store.save(
        mode="note",
        text="notes do not affect dictation speed",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=10.0,
    )

    stats = store.stats()

    assert stats["total_words"] == 27
    assert stats["words_today"] == 27
    assert stats["words_week"] == 27
    assert stats["words_per_minute"] == 100
    assert stats["speaking_seconds"] == 6.0


def test_stats_leave_out_cancelled_dictations(tmp_path: Path) -> None:
    # Cancelled or discarded: History says it no longer counts in stats (it is still listed).
    store = TranscriptStore(tmp_path / "history.sqlite3")
    store.save(
        mode="dictation",
        text="one two three four",
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=12.0,
        status="cancelled",
    )

    stats = store.stats()

    assert stats["words_per_minute"] == 0 and stats["total_words"] == 0
    assert stats["by_status"]["cancelled"] == 1


def test_write_note_creates_markdown(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    path = write_note("note", "remember this", None, datetime.now().astimezone())
    assert path.parent == tmp_path / "talkies" / "notes"
    assert "remember this" in path.read_text(encoding="utf-8")


def _moved(tmp_path: Path) -> tuple[TranscriptStore, Path, Path]:
    """A history whose files were at /old/talkies and are in the folder returned last."""

    old, data = tmp_path / "old" / "talkies", tmp_path / "home" / "talkies"
    for folder in ("recordings", "meetings"):
        (data / folder).mkdir(parents=True)
    return TranscriptStore(tmp_path / "history.sqlite3"), old, data


def test_a_history_moved_to_another_home_finds_its_files(tmp_path: Path) -> None:
    store, old, data = _moved(tmp_path)
    audio, note = Path("recordings/a.wav"), Path("meetings/a.md")
    (data / audio).write_bytes(b"sound")
    (data / note).write_text(f"# Standup\n\n- Audio: `{old / audio}`\n\nSee `{old / audio}`\n")
    first = store.save(
        mode="meeting", text="Hello.", audio_path=old / audio, note_path=old / note, metadata={}
    )
    gone = store.save(
        mode="note", text="Gone.", audio_path=old / "recordings/b.wav", note_path=None, metadata={}
    )
    assert store.find_moved(data) == 1
    row = store.get(first)
    assert (row["audio_path"], row["note_path"]) == (str(data / audio), str(data / note))
    assert store.get(gone)["audio_path"] == str(old / "recordings/b.wav")
    # Its own line follows, so that it goes when the recording does; what the user wrote stays.
    assert (data / note).read_text() == (
        f"# Standup\n\n- Audio: `{data / audio}`\n\nSee `{old / audio}`\n"
    )
    assert store.find_moved(data) == 0


def test_a_moved_meeting_whose_voices_were_being_told_apart_isnt_there_twice(tmp_path) -> None:
    store, old, data = _moved(tmp_path)
    name = "2026-12-20_10-00-00-000000-meeting.wav"
    (data / "recordings").mkdir(parents=True, exist_ok=True)
    (data / "recordings" / name).write_bytes(b"RIFF" + b"0" * 100)
    about = {"title": "Standup", "voices_audio": str(old / "recordings" / name)}
    kept = store.save(
        mode="meeting", text="Hello.", audio_path=None, note_path=None, metadata=about
    )
    assert store.find_moved(data) == 1
    metadata = json.loads(store.get(kept)["metadata_json"])
    assert metadata == {**about, "voices_audio": str(data / "recordings" / name)}
    assert store.recover_orphaned_audio(data / "recordings") == []
    assert store.find_moved(data) == 0


@pytest.mark.parametrize("seen_before", [True, False])
def test_a_byte_that_isnt_text_is_shown_as_such_and_left_as_it_is(tmp_path, seen_before) -> None:
    database = tmp_path / "history.sqlite3"
    store = TranscriptStore(database)
    for text in ("Tea at four.", "Bring the spare key.", "Call Ana."):
        store.save(mode="dictation", text=text, audio_path=None, note_path=None, metadata={})
    if seen_before:
        TranscriptStore(database)
    data = database.read_bytes()
    data = data.replace(b"Bring the spare", b"Bring \xffhe spare")
    database.write_bytes(data)

    for opened in (ReadOnlyStore(database), TranscriptStore(database)):
        texts = [row["text"] for row in opened.recent(limit=10)]
        assert texts == ["Call Ana.", "Bring �he spare key.", "Tea at four."]
        assert [row["id"] for row in opened.search(query="spare")] == [2]
        assert opened.stats()["words_today"] == 9
    assert b"Bring \xffhe spare" in database.read_bytes()


def test_a_file_still_in_its_place_or_another_rows_is_left_alone(tmp_path: Path) -> None:
    store, old, data = _moved(tmp_path)
    for folder in (old, data):
        (folder / "recordings").mkdir(parents=True, exist_ok=True)
    for path in (old / "recordings/a.wav", data / "recordings/a.wav", data / "recordings/b.wav"):
        path.write_bytes(b"sound")
    paths = [
        old / "recordings/a.wav",  # still there: this computer's own, elsewhere
        data / "recordings/b.wav",
        old / "recordings/b.wav",  # what is here is the one above
        tmp_path / "elsewhere" / "b.wav",  # never was in Talkies' folder
        old / "../talkies/../b.wav",
    ]
    ids = [
        store.save(mode="note", text="x", audio_path=path, note_path=None, metadata={})
        for path in paths
    ]
    assert store.find_moved(data) == 0
    assert [store.get(one)["audio_path"] for one in ids] == [str(path) for path in paths]


def test_recover_orphaned_audio_skips_known_and_empty_recordings(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    known = recordings / "2026-09-30_20-48-09-292315-dictation.wav"
    known.write_bytes(b"RIFF" + b"0" * 100)
    store.save(mode="dictation", text="done", audio_path=known, note_path=None, metadata={})
    (recordings / "2026-09-30_20-50-00-000000-dictation.wav").write_bytes(b"RIFF")
    lost = recordings / "2026-08-28_18-07-02-789426-note.wav"
    lost.write_bytes(b"RIFF" + b"0" * 100)

    recovered = store.recover_orphaned_audio(recordings)

    assert len(recovered) == 1
    item = store.get(recovered[0])
    assert item["audio_path"] == str(lost)
    assert item["mode"] == "note"
    assert item["status"] == "failed"
    assert item["created_at"].startswith("2026-08-28T18:07:02")
    assert store.recover_orphaned_audio(recordings) == []
    assert store.recover_orphaned_audio(tmp_path / "missing") == []


def test_recovered_recordings_keep_private_and_notes_and_fail_closed(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    shared = recordings / "2026-09-30_10-00-00-000000-meeting.wav"
    private = recordings / "2026-09-30_11-00-00-000000-meeting.wav"
    unknown = recordings / "2026-09-30_12-00-00-000000-note.wav"
    dictation = recordings / "2026-09-30_13-00-00-000000-dictation.wav"
    for path in (shared, private, unknown, dictation):
        path.write_bytes(b"RIFF" + b"0" * 100)
    write_sidecar(shared, private=False, notes="")
    write_sidecar(private, private=True, notes="- the offer")
    # Audio a saved meeting kept only to tell its voices apart: not a recording to recover.
    separating = recordings / "2026-09-30_14-00-00-000000-meeting.wav"
    separating.write_bytes(b"RIFF" + b"0" * 100)
    store.save(
        mode="meeting",
        text="hi",
        audio_path=None,
        note_path=None,
        metadata={"voices_audio": str(separating), "private": True},
    )

    rows = {
        store.get(i)["audio_path"]: store.get(i) for i in store.recover_orphaned_audio(recordings)
    }

    assert set(rows) == {str(shared), str(private), str(unknown), str(dictation)}
    assert not is_private(rows[str(shared)])
    assert is_private(rows[str(private)])
    assert json.loads(rows[str(private)]["metadata_json"])["notes"] == "- the offer"
    assert is_private(rows[str(unknown)])  # no sidecar: kept from assistants
    assert "private" not in json.loads(rows[str(dictation)]["metadata_json"])
    assert not list(recordings.glob("*.json"))


def test_metadata_updates_never_undo_each_other(tmp_path: Path) -> None:
    """Private switched on while another writer (voices, a write-up) is mid-update stays on."""

    store = TranscriptStore(tmp_path / "history.sqlite3")
    other = TranscriptStore(tmp_path / "history.sqlite3")
    meeting = store.save(mode="meeting", text="hi", audio_path=None, note_path=None, metadata={})
    real_connect = store._connect
    racing: list[threading.Thread] = []

    def connect():
        connection = real_connect()

        def trace(statement: str) -> None:
            if statement.startswith("UPDATE transcripts SET metadata_json") and not racing:
                # Between this writer's read and its write, the user makes it private.
                racing.append(
                    threading.Thread(
                        target=other.update_metadata, args=(meeting, {"private": True})
                    )
                )
                racing[0].start()
                racing[0].join(0.5)

        connection.set_trace_callback(trace)
        return connection

    store._connect = connect
    store.update_metadata(meeting, {"summary": "notes"})
    racing[0].join(10)
    metadata = json.loads(store.get(meeting)["metadata_json"])
    assert metadata == {"private": True, "summary": "notes"}

    store.update_metadata(meeting, {"voices_audio": "/tmp/x.wav"})
    store.update_metadata(meeting, {}, drop=("voices_audio",))
    assert "voices_audio" not in json.loads(store.get(meeting)["metadata_json"])


def test_a_new_transcription_keeps_what_the_user_changed_meanwhile(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    meeting = store.save(
        mode="meeting", text="old", audio_path=None, note_path=None, metadata={"notes": "a"}
    )
    snapshot = {"notes": "a"}  # read when the new transcription began
    store.update_metadata(meeting, {"private": True})  # then the user made it private
    store.update_transcription(
        meeting,
        text="new",
        raw_text="new",
        metadata={"model": "m", **snapshot},
        status="saved",
        note_path=None,
        keep=("notes", "private"),
    )
    metadata = json.loads(store.get(meeting)["metadata_json"])
    assert metadata == {"model": "m", "notes": "a", "private": True}


def test_insights_cover_range_series_apps_and_hours(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    tz = timezone(timedelta(hours=5, minutes=30))
    now = datetime(2026, 12, 6, 18, 0, tzinfo=tz)  # a Sunday

    def save(days_ago: int, text: str, **extra: object) -> int:
        fields = {"status": "pasted", "duration_seconds": 3.0, "app_name": "Mail", **extra}
        return store.save(
            mode=str(fields.pop("mode", "dictation")),
            text=text,
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=now - timedelta(days=days_ago, hours=1),
            **fields,
        )

    save(0, "one two three four five six")
    edited = save(1, "seven eight nine", app_name="Slack")
    store.update_text(edited, "seven eight nine ten")
    save(2, "a voice note here", mode="note", status="saved")
    save(3, "never transcribed", status="failed")
    save(10, "last week words here", app_name="Slack")

    week = store.insights(days=7, now=now)
    assert week["words"] == 6 + 4 + 4
    assert week["dictations"] == 2
    assert week["notes"] == 1
    assert week["fixed"] == 1
    assert week["since"] == "2026-11-30"
    assert week["wpm"] == round(10 * 60 / 6)  # dictations only; the voice note is left out
    assert week["previous_wpm"] == round(4 * 60 / 3)
    # Each dictation typed at 40 wpm against its 3 s said; the voice note saves nothing.
    assert week["saved_minutes"] == round((6 / 40 - 3 / 60) + (4 / 40 - 3 / 60), 1)
    assert [app["name"] for app in week["apps"]] == ["Mail", "Slack", "Voice notes"]
    assert len(week["daily"]) == 30
    assert week["daily"][-1] == {"date": "2026-12-06", "words": 6}
    assert week["daily"][-11]["words"] == 4
    assert len(week["weekly"]) == 12
    assert week["weekly"][-1]["fixed_pct"] == 50.0
    assert week["weekly"][-2]["words"] == 4
    assert week["hours"][6][17 // 2] == 6  # Sunday, 17:00

    everything = store.insights(days=0, now=now)
    assert everything["words"] == 18
    assert everything["since"] == "2026-11-26"
    assert everything["previous_wpm"] is None


def test_words_are_counted_again_once_a_text_changes(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")

    def save(text: str) -> int:
        return store.save(mode="dictation", text=text, audio_path=None, note_path=None, metadata={})

    first = save("Kubernetes, kubernetes_1 and re-Kubernetes. Naïve NAÏVE")
    terms = ["Kubernetes", "naïve", "ubern"]
    assert store.term_counts(terms) == {"Kubernetes": 2, "naïve": 2, "ubern": 0}
    save("kubernetes")
    assert store.term_counts([*terms, "and"])["Kubernetes"] == 3
    store.set_status(first, "cancelled")
    assert store.term_counts(terms) == {"Kubernetes": 1, "naïve": 0, "ubern": 0}


def test_only_what_was_said_since_is_counted_on(tmp_path: Path, monkeypatch) -> None:
    """Settings asks after every dictation: with a long history and many words, going through all
    of it each time kept the page waiting for 20 seconds."""

    from talkies import store as module

    store = TranscriptStore(tmp_path / "history.sqlite3")
    read: list[str] = []
    count = module._count_terms

    def counted(texts, terms):
        texts = list(texts)
        read.extend(texts)
        return count(texts, terms)

    monkeypatch.setattr(module, "_count_terms", counted)

    def save(text: str) -> int:
        return store.save(mode="dictation", text=text, audio_path=None, note_path=None, metadata={})

    terms = ["Atlas Kit", "Priya", "C++", "->", "never said"]
    assert set(store.term_counts(terms).values()) == {0}  # an empty history has a first one too
    first = save("Priya -> atlas kit, in C++. Priya's")
    save("the Atlas Kits and the atlas  kit")
    counts = {"Atlas Kit": 1, "Priya": 2, "C++": 1, "->": 1, "never said": 0}
    assert store.term_counts(terms) == counts
    read.clear()
    third = save("Ask priya about Atlas Kit atlas kit")
    assert store.term_counts(terms) == counts | {"Atlas Kit": 3, "Priya": 3}
    assert read == ["Ask priya about Atlas Kit atlas kit"]
    read.clear()
    assert store.term_counts(terms)["Priya"] == 3
    assert read == []
    # An earlier one corrected or gone, with a new one or without: all are counted again.
    store.update_text(first, "Nobody")
    save("Priya")
    assert store.term_counts(terms)["Priya"] == 2
    store.set_status(third, "cancelled")
    assert store.term_counts(terms)["Priya"] == 1


def test_term_counts_match_whole_words_case_insensitively(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for text, status in (
        ("Talkies and talkies", "pasted"),
        ("Talkiesque", "pasted"),
        ("Talkies", "failed"),
    ):
        store.save(
            mode="dictation", text=text, audio_path=None, note_path=None, metadata={}, status=status
        )
    assert store.term_counts(["Talkies", "kubectl", " "]) == {"Talkies": 2, "kubectl": 0, " ": 0}


def test_empty_dictations_are_hidden_from_history_and_insights(tmp_path) -> None:
    store = TranscriptStore(tmp_path / "t.db")
    kept = store.save(
        mode="dictation",
        text="hello there",
        audio_path=None,
        note_path=None,
        metadata={},
        status="pasted",
        duration_seconds=2,
    )
    store.save(
        mode="dictation",
        text="  ",
        audio_path=None,
        note_path=None,
        metadata={},
        status="saved",
        duration_seconds=0.2,
    )
    retry = store.save(
        mode="dictation",
        text="",
        audio_path=tmp_path / "a.wav",
        note_path=None,
        metadata={},
        status="failed",
    )
    assert [row["id"] for row in store.search()] == [retry, kept]
    assert store.insights()["dictations"] == 1


def test_insights_count_day_streaks(tmp_path) -> None:
    from datetime import datetime, timedelta

    from talkies.store import TranscriptStore

    store = TranscriptStore(tmp_path / "history.sqlite3")
    now = datetime(2026, 3, 20, 18, 0).astimezone()
    # A 4-day run long ago, then yesterday and the two days before (nothing yet today).
    for back in (30, 29, 28, 27, 3, 2, 1):
        store.save(
            mode="dictation",
            text="a few words",
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=now - timedelta(days=back),
        )
    streak = store.insights(days=7, now=now)["streak"]
    assert streak == {"current": 3, "longest": 4, "active_days": 7}
    later = store.insights(days=7, now=now + timedelta(days=2))["streak"]
    assert later["current"] == 0  # a whole day missed


def test_a_notes_transcript_is_replaced_and_the_rest_kept(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    path = write_note("meeting", "[00:00] Them: hi", None, datetime.now(), notes="Budget")
    replace_note_transcript(path, "[00:00] Priya: hi")
    text = path.read_text()
    assert "## My notes\n\nBudget" in text
    assert text.endswith("## Transcript\n\n[00:00] Priya: hi\n")
    replace_note_transcript(tmp_path / "missing.md", "x")  # gone: nothing to do
    # A section the user added below the transcript in their editor stays.
    path.write_text(path.read_text() + "\n## Follow-up\n\n- email Priya\n")
    replace_note_transcript(path, "[00:00] Sam: hi")
    text = path.read_text()
    assert "## Transcript\n\n[00:00] Sam: hi\n\n## Follow-up\n\n- email Priya\n" in text
    assert "Priya: hi" not in text and text.count("## Follow-up") == 1


def test_voice_samples_follow_their_meeting(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "h.sqlite3")
    meeting = store.save(mode="meeting", text="x", audio_path=None, note_path=None, metadata={})
    store.remember_voice(
        name="Priya",
        transcript_id=meeting,
        voice="them-1",
        seconds=40,
        embedding=[1.0, 0.0],
        source="named",
    )
    store.remember_voice(  # the same voice renamed: replaced, not added
        name="Ana",
        transcript_id=meeting,
        voice="them-1",
        seconds=40,
        embedding=[1.0, 0.0],
        source="named",
    )
    assert [(s["name"], s["side"], s["embedding"]) for s in store.voice_samples()] == [
        ("Ana", "them", [1.0, 0.0])
    ]
    store.set_status(meeting, "cancelled")  # discarded: not counted
    assert store.voice_samples() == []
    store.set_status(meeting, "saved")
    assert len(store.voice_samples()) == 1
    assert store.forget_person(" ana ") == 1 and store.voice_samples() == []


def test_a_recording_cut_off_before_its_header_was_finished_has_its_real_length(
    tmp_path: Path,
) -> None:
    # The disk filled mid-dictation: the header claimed ~37 hours for 8.6 s of audio.
    import struct

    from talkies.store import _wav_seconds

    path = tmp_path / "cut.wav"
    samples = 16_000 * 2  # two seconds of 16 kHz mono
    header = (
        b"RIFF"
        + struct.pack("<I", 0xFFFFFFFF)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 16_000, 32_000, 2, 16)
        + b"data"
        + struct.pack("<I", 0x7FFFFFF0)
    )
    path.write_bytes(header + b"\0\0" * samples)
    assert abs(_wav_seconds(path) - 2.0) < 0.01


def test_retention_keeps_the_only_copy_of_what_was_never_transcribed(tmp_path: Path) -> None:
    import sqlite3

    store = TranscriptStore(tmp_path / "history.sqlite3")

    def dictation(name: str, **row) -> tuple[int, Path]:
        audio = tmp_path / f"{name}.wav"
        audio.write_bytes(b"audio")
        fields = {"text": "words", "raw_text": "words", **row}
        return store.save(
            mode="dictation", audio_path=audio, note_path=None, metadata={}, **fields
        ), audio

    pasted, pasted_audio = dictation("pasted", status="pasted")
    failed, failed_audio = dictation("failed", text="", raw_text="", status="failed")
    # Recovered after a crash: failed too, until it is transcribed again.
    recovered, recovered_audio = dictation("recovered", text="", raw_text="", status="failed")
    unheard, unheard_audio = dictation("unheard", text="", raw_text="", status="cancelled")
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET created_at = '2020-01-01T00:00:00+00:00'")
    assert store.prune_audio(14) == 1
    assert store.get(pasted)["audio_path"] is None and not pasted_audio.exists()
    for kept, audio in [
        (failed, failed_audio),
        (recovered, recovered_audio),
        (unheard, unheard_audio),
    ]:
        assert store.get(kept)["audio_path"] == str(audio) and audio.exists()


def test_retention_rechecks_a_row_a_retry_failed_meanwhile(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio = tmp_path / "dictation.wav"
    audio.write_bytes(b"audio")
    row = store.save(
        mode="dictation", text="words", raw_text="words", audio_path=audio, note_path=None,
        metadata={}, status="pasted",
    )  # fmt: skip
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET created_at = '2020-01-01T00:00:00+00:00'")
    connect = store._connect

    class Racing:
        """The pruning connection; a retry fails the row right after the rows are listed."""

        def __init__(self):
            self.inner = connect()

        def __enter__(self):
            self.inner.__enter__()
            return self

        def __exit__(self, *exc):
            return self.inner.__exit__(*exc)

        def commit(self):
            self.inner.commit()

        def execute(self, sql, params=()):
            result = self.inner.execute(sql, params)
            if sql.lstrip().startswith("SELECT"):
                rows = result.fetchall()
                with connect() as retry:
                    retry.execute("UPDATE transcripts SET status = 'failed', text = ''")
                return type("Rows", (), {"fetchall": lambda _self: rows})()
            return result

    monkeypatch.setattr(store, "_connect", Racing)
    assert store.prune_audio(14) == 0
    monkeypatch.setattr(store, "_connect", connect)
    assert store.get(row)["audio_path"] == str(audio) and audio.exists()


def test_how_often_project_names_helped_is_counted_from_history(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    assert store.project_word_counts() == {"dictations": 0, "spelled": 0, "names": 0}

    def dictated(metadata: dict, **more) -> None:
        kept = {"mode": "dictation", "text": "x", "audio_path": None, "note_path": None, **more}
        store.save(metadata=metadata, **kept)

    pair = ["auth provider", "AuthProvider"]
    dictated({"project_words": [pair, ["use session hook", "useSessionHook"]]})
    dictated({"project_words": [pair]})
    dictated({"project_words": []})  # made in a project, with none of its names said
    dictated({})  # not made in one
    dictated({"project_words": [pair]}, status="cancelled")
    assert store.project_word_counts() == {"dictations": 3, "spelled": 2, "names": 3}


def test_own_words_leave_out_what_is_not_the_users_or_not_to_be_read(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    empty = store.words_mark()

    def keep(text: str, *, mode: str = "dictation", **more) -> int:
        given = {"audio_path": None, "note_path": None, "metadata": {}, **more}
        return store.save(mode=mode, text=text, **given)

    first = keep("Ask Priya", raw_text="Ask Kriya")
    keep("A note", mode="note")
    keep("What they said", mode="meeting")
    keep("Private", metadata={"private": True})
    keep("From another app", metadata={"source": "wispr-flow"})
    keep("Discarded", status="cancelled")
    keep("", status="failed")
    assert [(row["heard"], row["text"], row["fixed"]) for row in store.own_words()] == [
        ("Ask Kriya", "Ask Priya", False),
        ("A note", "A note", False),
    ]
    assert [row["text"] for row in store.own_words(limit=1)] == ["A note"]
    mark = store.words_mark()
    assert mark != empty
    store.update_text(first, "Ask Priya now")
    assert store.words_mark() != mark
    assert store.own_words()[0]["fixed"]
    mark = store.words_mark()
    store.update_metadata(first, {"private": True})
    assert store.words_mark() != mark


def test_failed_redaction_cleanup_is_not_a_crashed_recording(tmp_path: Path) -> None:
    from talkies.store import protect_redacted_audio

    history = tmp_path / "history.sqlite3"
    store = TranscriptStore(history)
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    removed, unfinished = [
        recordings / f"2026-09-30_20-48-09-{at}-meeting.wav" for at in ("292315", "292316")
    ]
    for file in (removed, unfinished):
        file.write_bytes(b"RIFF" + b"0" * 100)
    # The row was detached in a committed redaction. Even if the item is later
    # deleted and the folder moved, a leftover WAV must never reappear for retry.
    with store._connect() as connection:
        protect_redacted_audio(connection, [str(removed)])
    moved = recordings.rename(tmp_path / "moved")
    reopened = TranscriptStore(history)
    (recovered,) = reopened.recover_orphaned_audio(moved)
    assert reopened.get(recovered)["audio_path"] == str(moved / unfinished.name)
    assert reopened.recover_orphaned_audio(moved) == []
    assert (moved / removed.name).exists()


def test_recording_recovery_marker_is_atomic_and_can_be_retired(tmp_path: Path) -> None:
    from talkies.store import protect_redacted_audio

    store = TranscriptStore(tmp_path / "history.sqlite3")
    paths = [str(tmp_path / f"meeting-{i}.wav") for i in range(2)]
    for path in paths:
        Path(path).write_bytes(b"RIFF" + b"0" * 100)
    with store._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        protect_redacted_audio(connection, paths)
        connection.rollback()
        protect_redacted_audio(connection, paths[1:])
    store.release_redacted_audio(paths[1:])
    assert len(store.recover_orphaned_audio(tmp_path)) == 2
