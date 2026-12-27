"""What Talkies keeps: the presets, the settings they stand for, and what pruning may delete."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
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
    assert now["audio"] == {"dictation": 14, "note": 0, "meeting": 0} and now["voices"] is False


@pytest.mark.parametrize(
    ("preset", "days", "audio", "voices"),
    [
        ("everything", 30, {"dictation": 0, "note": 0, "meeting": 0}, False),
        ("audio_days", 7, {"dictation": 7, "note": 7, "meeting": 7}, False),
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


def test_old_dictations_go_whole_only_when_chosen_and_said_yes_to(tmp_path, monkeypatch) -> None:
    """Somebody dictating about pupils wants the words gone after a week, not only the sound."""

    instance = service(tmp_path, monkeypatch)
    store, folder = instance.store, tmp_path / "audio"
    old, new = saved(store, folder, "dictation", 9), saved(store, folder, "dictation", 2)
    failed = saved(store, folder, "dictation", 9, status="failed", text="")
    discarded = saved(store, folder, "dictation", 9, status="cancelled")
    filed = saved(store, folder, "dictation", 9)
    store.move_to_folder([filed], store.create_folder("Parents")["id"])
    note, meeting = saved(store, folder, "note", 9), saved(store, folder, "meeting", 9)
    sound = Path(audio_of(store, old))
    everything = {old, new, failed, discarded, filed, note, meeting}
    left = lambda: {one for one in everything if store.get(one)}  # noqa: E731

    assert instance.prune_words() == 0 and left() == everything  # as Talkies comes: always

    wanted = {"command": "set_retention", "setting": retention.WORDS, "days": 7}
    reply = instance.handle(wanted)
    assert reply["ok"] and reply["saved"] is False and reply["deletes_words"] == 3
    assert reply["deletes"] == 0 and reply["retention"]["words"] == 0
    assert instance.prune_words() == 0 and left() == everything

    reply = instance.handle({**wanted, "confirmed": True})
    assert reply["saved"] and load_config().behavior.dictation_text_retention_days == 7
    assert instance._last_words_prune == float("-inf")  # the loop sees to it in a moment
    assert instance.prune_words() == 3
    assert left() == {new, filed, note, meeting} and not sound.exists()
    found = {row["id"] for row in store.search(query="tea", limit=20)}
    assert filed in found and old not in found
    assert instance.prune_words() == 0


def test_a_longer_time_chosen_meanwhile_stops_the_deleting(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    ids = [saved(instance.store, tmp_path / "audio", "dictation", 9) for _ in range(3)]
    instance.config.behavior.dictation_text_retention_days = 7
    after = instance._after_deleting

    def second_thoughts(row):
        instance.config.behavior.dictation_text_retention_days = 0
        return after(row)

    monkeypatch.setattr(instance, "_after_deleting", second_thoughts)
    assert instance.prune_words() == 1
    assert [bool(instance.store.get(one)) for one in ids] == [False, True, True]


def test_one_being_transcribed_again_is_left_for_the_next_time(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    busy = saved(instance.store, tmp_path / "audio", "dictation", 9)
    instance.config.behavior.dictation_text_retention_days = 7
    instance._retrying.add(busy)
    assert instance.prune_words() == 0 and instance.store.get(busy)
    instance._retrying.discard(busy)
    assert instance.prune_words() == 1 and not instance._deleting


def test_a_day_is_a_day_wherever_it_was_said(tmp_path, monkeypatch) -> None:
    """Dates were compared as text: said in California, a dictation was gone 11 hours later in
    India."""

    instance = service(tmp_path, monkeypatch)
    now = datetime.now().astimezone()
    west = timezone(now.utcoffset() - timedelta(hours=11))

    def said(hours: float) -> int:
        when = (now - timedelta(hours=hours)).astimezone(west)
        return instance.store.save(
            text="tea",
            mode="dictation",
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=when,
        )

    young, old = said(20), said(25)
    instance.config.behavior.dictation_text_retention_days = 1
    assert instance.prune_words() == 1
    assert instance.store.get(young) and not instance.store.get(old)


def test_out_of_its_folder_a_dictation_is_kept_once_more(tmp_path, monkeypatch) -> None:
    """Deleting a folder said "its items stay in History", and they were gone within the hour."""

    instance = service(tmp_path, monkeypatch)
    store = instance.store
    one, two, other = (saved(store, tmp_path / "audio", "dictation", 400) for _ in range(3))
    folder = store.create_folder("Parents")
    store.move_to_folder([one, two], folder["id"])
    instance.config.behavior.dictation_text_retention_days = 30
    assert instance.prune_words() == 1 and not store.get(other)

    assert store.move_to_folder([one], None) == 1
    assert store.delete_folder(folder["id"]) == 1
    assert instance.prune_words() == 0
    store.restore_folder(folder["id"], "Parents", "", [two])  # the window's Undo
    assert store.in_folder(folder["id"]) == [two]

    # A new transcription, which writes what is known of it anew, doesn't make it old again.
    store.update_transcription(
        one, text="tea", raw_text="tea", metadata={"retried": True}, status=None, note_path=None
    )
    assert instance.prune_words() == 0

    long_ago = (datetime.now().astimezone() - timedelta(days=31)).isoformat()
    with store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET metadata_json = json_set(metadata_json, '$.unfiled', ?)",
            (long_ago,),
        )
    assert instance.prune_words() == 1 and store.get(two)


def test_a_deleted_dictations_number_is_not_given_again(tmp_path, monkeypatch) -> None:
    """After a weekend with 1 day chosen, the next dictation had the number of a deleted one: what
    was written down about that one, and ⌘Z, then meant the new one."""

    instance = service(tmp_path, monkeypatch)
    old = [saved(instance.store, tmp_path / "audio", "dictation", 3) for _ in range(3)]
    instance.config.behavior.dictation_text_retention_days = 1
    assert instance.prune_words() == 3
    new = saved(instance.store, tmp_path / "audio", "dictation", 0, status="cancelled")
    assert new == max(old) + 1
    assert TranscriptStore(instance.store.database).delete_discarded(new)
    assert saved(instance.store, tmp_path / "audio", "dictation", 0) == new + 1


def test_one_kind_that_cant_be_cleaned_up_doesnt_keep_the_others(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    tried: list[str] = []

    def broken(_days, mode, **_kwargs):
        tried.append(mode)
        if mode == "dictation":
            raise TypeError("'<=' not supported between instances of 'str' and 'int'")

    monkeypatch.setattr(instance.store, "prune_audio", broken)
    with pytest.raises(TypeError):
        instance._prune_audio()
    assert tried == list(retention.DAYS)


class Now(datetime):
    """The computer's clock, ``ahead`` of the real one."""

    ahead = timedelta(0)

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + cls.ahead


def test_a_clock_far_ahead_deletes_nothing_until_it_stays_so(tmp_path, monkeypatch) -> None:
    first = service(tmp_path, monkeypatch)
    first.config.behavior.dictation_text_retention_days = 30
    kept = [saved(first.store, tmp_path / "audio", "dictation", days) for days in (1, 2)]
    for module in ("retention", "store"):
        monkeypatch.setattr(f"talkies.{module}.datetime", Now)
    Now.ahead = timedelta(days=60)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.dictation_text_retention_days = 30
    assert all(audio_of(instance.store, one) for one in kept)
    # A dictation made meanwhile has the wrong date too: that is no second opinion.
    saved(instance.store, tmp_path / "audio", "dictation", -60)
    instance._prune_audio()
    assert instance.prune_words() == 0
    assert all(audio_of(instance.store, one) for one in kept)

    Now.ahead = timedelta(0)  # put right: gone on as if nothing had been
    instance._prune_audio()
    assert instance._clock.agrees(instance.store.newest)
    assert all(audio_of(instance.store, one) for one in kept)

    Now.ahead = timedelta(days=60)  # two months away, and this time it stays
    instance._prune_audio()
    Now.ahead = timedelta(days=60, hours=23)
    instance._prune_audio()
    assert all(audio_of(instance.store, one) for one in kept)
    Now.ahead = timedelta(days=61, minutes=1)
    service(tmp_path, monkeypatch)  # over a restart too
    assert not any(audio_of(instance.store, one) for one in kept)


def test_without_a_last_look_the_newest_recording_says_how_late_it_is(
    tmp_path, monkeypatch
) -> None:
    store = TranscriptStore(tmp_path / "state" / "talkies" / "history.sqlite3")
    old = saved(store, tmp_path / "audio", "dictation", 50)
    instance = service(tmp_path, monkeypatch)  # the first start of a Talkies that looks
    assert audio_of(instance.store, old)
    assert (tmp_path / "state" / "talkies" / "last-seen.json").stat().st_mode & 0o777 == 0o600
