"""What Talkies keeps: the presets, the settings they stand for, and what pruning may delete."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from talkies import notefile, retention
from talkies.config import BehaviorConfig
from talkies.store import TranscriptStore, write_note


def saved(store: TranscriptStore, folder: Path, mode: str, days_ago: float, **row) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    audio = folder / f"{mode}-{days_ago}-{len(list(folder.iterdir()))}.wav"
    audio.write_bytes(b"RIFF")
    when = datetime.now().astimezone() - timedelta(days=days_ago)
    note = write_note(mode, "Tea at four.", audio, when) if mode != "dictation" else None
    fields = {"text": "Tea at four.", "status": "saved", **row}
    item = store.save(mode=mode, audio_path=audio, note_path=note, metadata={}, **fields)
    with store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET created_at = ? WHERE id = ?", (when.isoformat(), item)
        )
    return item


def audio_of(store: TranscriptStore, item: int) -> str | None:
    return store.get(item)["audio_path"]


def test_a_fresh_install_has_not_chosen() -> None:
    now = retention.current(BehaviorConfig())
    assert now["preset"] == retention.CUSTOM
    assert now["audio"] == {"dictation": 14, "note": 0, "meeting": 0} and now["voices"] is True


@pytest.mark.parametrize(
    ("preset", "days", "audio", "voices"),
    [
        ("everything", 30, {"dictation": 0, "note": 0, "meeting": 0}, True),
        ("audio_days", 7, {"dictation": 7, "note": 7, "meeting": 7}, True),
        ("text_only", 30, {"dictation": None, "note": None, "meeting": None}, False),
    ],
)
def test_a_preset_is_its_settings_and_reads_back_as_itself(preset, days, audio, voices) -> None:
    behavior = BehaviorConfig()
    for key, value in retention.settings_for(preset, days).items():
        setattr(behavior, key, value)
    now = retention.current(behavior)
    assert now["preset"] == preset and now["audio"] == audio and now["voices"] is voices
    if preset == "audio_days":
        assert now["days"] == 7
    behavior.keep_note_audio = not behavior.keep_note_audio
    assert retention.current(behavior)["preset"] == "custom"


def test_pruning_keeps_what_is_failed_busy_or_of_another_kind(tmp_path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    folder = tmp_path / "audio"
    failed = saved(store, folder, "meeting", 90, text="", status="failed")
    busy = saved(store, folder, "meeting", 90)
    done = saved(store, folder, "meeting", 90)
    note = saved(store, folder, "note", 90)
    assert store.count_prunable(30, "meeting") == 2
    assert store.count_prunable(0, "meeting") == 0 and store.prune_audio(0, "meeting") == 0
    assert store.prune_audio(30, "meeting", busy={busy}) == 1
    assert audio_of(store, done) is None
    assert all(audio_of(store, item) for item in (failed, busy, note))
    assert store.prune_audio(30, "meeting") == 1  # done with by the next time


def test_a_note_no_longer_names_a_recording_that_is_gone(tmp_path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = saved(store, tmp_path / "audio", "meeting", 90)
    row = store.get(item)
    path = Path(row["note_path"])
    path.write_text(path.read_text() + f"\n## Mine\n\n- Audio: `{row['audio_path']}`\n")
    assert store.prune_audio(30, "meeting") == 1
    note = path.read_text()
    assert note.count("- Audio: ") == 1  # the user's own line stays; the fact is gone
    assert "- Recorded: " in note and "Tea at four." in note
    notefile.forget_audio(tmp_path / "gone.md", "x.wav")  # a note the user deleted: nothing
