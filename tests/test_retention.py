"""What Talkies keeps: the presets, the settings they stand for, and what pruning may delete."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_service import service

from talkies import notefile, retention
from talkies.config import BehaviorConfig, load_config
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


@pytest.mark.parametrize(
    ("preset", "days"),
    [("everythin", 30), ("", 30), ("audio_days", 0), ("audio_days", True), ("audio_days", "7")],
)
def test_a_choice_that_is_not_one_changes_nothing(tmp_path, monkeypatch, preset, days) -> None:
    instance = service(tmp_path, monkeypatch)
    before = retention.current(instance.config.behavior)
    reply = instance.handle({"command": "set_retention", "preset": preset, "days": days})
    assert reply["ok"] is False
    assert retention.current(instance.config.behavior) == before
    assert instance.first_run.progress.read()["steps"] == []


def test_a_preset_is_saved_to_config_and_remembered_as_chosen(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    reply = instance.handle({"command": "set_retention", "preset": "audio_days", "days": 90})
    assert reply["ok"] and reply["saved"] and reply["retention"]["preset"] == "audio_days"
    behavior = load_config().behavior
    assert behavior.meeting_audio_retention_days == behavior.note_audio_retention_days == 90
    assert behavior.dictation_audio_retention_days == 90
    assert instance.first_run.progress.read()["steps"] == ["keep"]
    assert instance.handle({"command": "set_retention", "preset": "text_only"})["saved"]
    assert load_config().behavior.keep_meeting_audio is False
    assert load_config().behavior.meeting_audio_retention_days == 90  # said when old audio goes


def test_deleting_audio_already_saved_is_asked_about_first(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    old = saved(instance.store, tmp_path / "audio", "meeting", 40)
    new = saved(instance.store, tmp_path / "audio", "meeting", 2)
    wanted = {"command": "set_retention", "preset": "audio_days", "days": 30}
    reply = instance.handle(wanted)
    assert reply["ok"] and reply["saved"] is False and reply["deletes"] == 1
    assert instance.config.behavior.meeting_audio_retention_days == 0
    instance._prune_audio()
    assert audio_of(instance.store, old)
    assert instance.handle({**wanted, "confirmed": True})["saved"]
    instance.prune_audio_if_due()  # the service's loop, in a moment
    assert audio_of(instance.store, old) is None and audio_of(instance.store, new)
    assert instance.store.get(old)["text"] == "Tea at four."


def test_a_clean_up_that_fails_is_tried_again_in_an_hour_not_at_once(tmp_path, monkeypatch) -> None:
    """A database held by another program costs five seconds a try, on the thread that answers."""

    instance = service(tmp_path, monkeypatch)
    tries: list[str] = []

    def held(_days, mode, **_kwargs):
        tries.append(mode)
        if mode == "dictation":
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(instance.store, "prune_audio", held)
    instance._last_audio_prune = float("-inf")
    with pytest.raises(sqlite3.OperationalError):
        instance.prune_audio_if_due(now=10_000.0)
    first = len(tries)
    instance.prune_audio_if_due(now=10_001.0)
    assert len(tries) == first
    with pytest.raises(sqlite3.OperationalError):
        instance.prune_audio_if_due(now=13_600.0)
    assert len(tries) == 2 * first


def test_days_changed_while_a_clean_up_runs_are_not_forgotten(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    change = {"command": "set_option", "key": "note_audio_retention_days", "value": 30}

    def changed_meanwhile(_days, mode, **_kwargs):
        if mode == "meeting" and not instance.config.behavior.note_audio_retention_days:
            assert instance.handle(change)["ok"]

    monkeypatch.setattr(instance.store, "prune_audio", changed_meanwhile)
    instance.prune_audio_if_due(now=1e9)
    assert instance._last_audio_prune == float("-inf")  # the loop looks again in a moment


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
