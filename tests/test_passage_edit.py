"""One confirmed meeting passage stays timed, attributable and reversible."""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import fixed_lines, passage_edit
from talkies.notefile import summary_is_stale
from talkies.store import TranscriptStore
from talkies.taking_back import CHANGED, GONE, Replaced


@pytest.fixture
def meeting(tmp_path: Path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    lines = [
        {
            "text": "Same words.",
            "speaker": "them",
            "voice": "them-0",
            "start": 0,
            "end": 2,
            "words": [0, 1],
        },
        {
            "text": "Same words.",
            "speaker": "them",
            "voice": "them-1",
            "start": 2,
            "end": 4,
            "words": [2, 3],
        },
        {"text": "My answer.", "speaker": "you", "start": 4, "end": 6, "words": [4, 5]},
    ]
    text = "Same words. Same words. My answer."
    metadata = {
        "segments": lines,
        "voices": {
            "them-0": {"name": "Alice"},
            "them-1": {"name": "Bob"},
            "room-0": {"name": "Me"},
        },
        "summary": "An existing write-up.",
        "notes": "My own notes.",
        "private": True,
        "redacted": False,
        fixed_lines.KEPT: fixed_lines.fingerprint(text),
    }
    number = store.save(
        mode="meeting",
        text=text,
        raw_text="Original raw words.",
        audio_path=tmp_path / "meeting.wav",
        note_path=None,
        metadata=metadata,
    )
    service = SimpleNamespace(store=store, replaced=Replaced())
    return service, store.get(number)


def _about(row):
    return json.loads(row["metadata_json"])


def _change(service, row, change):
    def update(metadata):
        change(metadata)
        return metadata

    service.store.rework_metadata(row["id"], update)


def test_one_repeated_passage_changes_in_place_and_undo_redo(meeting):
    service, before = meeting
    replacement = " ".join(f"word{index}" for index in range(25))
    result = passage_edit.apply(service, before, 1, replacement)
    after = service.store.get(before["id"])
    old, new = _about(before), _about(after)
    assert after["text"] == f"Same words. {replacement} My answer."
    assert after["raw_text"] == before["raw_text"]
    assert after["edited_at"]
    assert new["segments"][0] == old["segments"][0]
    assert new["segments"][2] == old["segments"][2]
    assert new["segments"][1] == {
        **{key: value for key, value in old["segments"][1].items() if key != "words"},
        "text": replacement,
    }
    assert new[fixed_lines.KEPT] == fixed_lines.fingerprint(after["text"])
    assert new["summary"] == old["summary"] and summary_is_stale(after, new)
    assert new["notes"] == old["notes"] and new["private"]
    number, redo = service.replaced.put_back(service.store, result["undo"])
    restored = service.store.get(number)
    assert restored["text"] == before["text"]
    assert restored["raw_text"] == before["raw_text"]
    assert _about(restored)["segments"] == old["segments"]
    assert not summary_is_stale(restored)
    _, undo = service.replaced.put_back(service.store, redo)
    assert service.store.get(number)["text"] == after["text"]
    assert undo
    with pytest.raises(ValueError, match=GONE):
        service.replaced.put_back(service.store, result["undo"])


def test_mapping_preserves_other_passage_formatting(meeting):
    service, before = meeting
    with service.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET text = ? WHERE id = ?",
            ("same WORDS!\n\n  SAME words;\tMy answer!", before["id"]),
        )
    before = service.store.get(before["id"])
    passage_edit.apply(service, before, 1, "Different answer.")
    assert (
        service.store.get(before["id"])["text"] == "same WORDS!\n\n  Different answer.\tMy answer!"
    )


def test_voice_only_preserves_user_formatting_word_times_and_supports_undo(meeting):
    service, before = meeting
    _change(
        service,
        before,
        lambda metadata: metadata["segments"][1].update(voice=None, attribution="overlap"),
    )
    with service.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET text = ? WHERE id = ?",
            ("same WORDS!\n SAME words; My answer!", before["id"]),
        )
    before = service.store.get(before["id"])
    result = passage_edit.apply(service, before, 1, "Same words.", "them-0")
    after = service.store.get(before["id"])
    assert after["text"] == before["text"]
    line = _about(after)["segments"][1]
    assert line["voice"] == "them-0" and "attribution" not in line
    assert line["words"] == [2, 3] and line["speaker"] == "them"
    service.replaced.put_back(service.store, result["undo"])
    assert _about(service.store.get(before["id"]))["segments"][1] == _about(before)["segments"][1]


def test_choices_are_known_voices_on_same_physical_source(meeting):
    service, before = meeting
    metadata = _about(before)
    assert passage_edit.voice_choices(metadata, metadata["segments"][1]) == [
        {"value": "them-0", "label": "Alice"},
        {"value": "them-1", "label": "Bob"},
    ]
    assert passage_edit.voice_choices(metadata, metadata["segments"][2]) == [
        {"value": "room-0", "label": "Me"}
    ]
    for voice in ("room-0", "them-999", "", 2):
        with pytest.raises(ValueError, match="same recording source"):
            passage_edit.apply(service, before, 1, "Same words.", voice)
    assert service.store.get(before["id"]) == before


def test_imported_mono_choices_require_one_known_physical_source():
    assert passage_edit.voice_choices({"voices": {"them-0": {"name": "Alice"}}}, {}) == [
        {"value": "them-0", "label": "Alice"}
    ]
    assert passage_edit.voice_choices({"voices": {"them-0": {}, "room-0": {}}}, {}) == []
    assert passage_edit.voice_choices({"voices": {"them-0": {}}}, {"speaker": "other"}) == []


def test_undo_preserves_later_other_speaker_and_user_fields(meeting):
    service, before = meeting
    result = passage_edit.apply(service, before, 1, "New words.")

    def other_changes(metadata):
        metadata["segments"][0]["voice"] = "them-1"
        metadata["voices"]["them-1"]["name"] = "A new name"
        metadata["title"] = "A new title"
        metadata["notes"] = "More notes"
        metadata["private"] = False

    _change(service, before, other_changes)
    _, redo = service.replaced.put_back(service.store, result["undo"])
    restored = _about(service.store.get(before["id"]))
    assert restored["segments"][0]["voice"] == "them-1"
    assert restored["segments"][1] == _about(before)["segments"][1]
    assert restored["voices"]["them-1"]["name"] == "A new name"
    assert restored["title"] == "A new title" and restored["notes"] == "More notes"
    assert not restored["private"]
    assert summary_is_stale(service.store.get(before["id"]))
    service.replaced.put_back(service.store, redo)
    assert _about(service.store.get(before["id"]))["segments"][0]["voice"] == "them-1"


@pytest.mark.parametrize(
    "change",
    [
        lambda metadata: metadata["segments"][1].update(voice="them-0"),
        lambda metadata: metadata["segments"][1].update(start=2.5),
        lambda metadata: metadata.update(redacted=True),
        lambda metadata: metadata["segments"].pop(0),
    ],
)
def test_undo_refuses_a_subsequently_changed_target(meeting, change):
    service, before = meeting
    result = passage_edit.apply(service, before, 1, "Changed words.")
    _change(service, before, change)
    current = service.store.get(before["id"])
    with pytest.raises(ValueError, match=CHANGED):
        service.replaced.put_back(service.store, result["undo"])
    assert service.store.get(before["id"]) == current


@pytest.mark.parametrize(
    "column,value",
    [
        ("text", "Other words."),
        ("raw_text", "New raw words"),
        ("audio_path", "a different source.wav"),
        ("mode", "dictation"),
        ("status", "failed"),
        ("created_at", "2026-01-01"),
        ("note_path", "a different note.md"),
        ("metadata_json", '{"segments":[]}'),
    ],
)
def test_atomic_write_refuses_every_stale_identity_or_metadata_field(meeting, column, value):
    service, before = meeting
    with service.store._connect() as connection:
        connection.execute(
            f"UPDATE transcripts SET {column} = ? WHERE id = ?", (value, before["id"])
        )
    current = service.store.get(before["id"])
    with pytest.raises(ValueError, match=CHANGED):
        passage_edit.apply(service, before, 1, "Changed words.")
    assert service.store.get(before["id"]) == current


def test_full_text_corrections_without_timed_mapping_are_left_untouched(meeting):
    service, before = meeting
    with service.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET text = ? WHERE id = ?",
            ("Words that cannot be safely matched.", before["id"]),
        )
    before = service.store.get(before["id"])
    with pytest.raises(ValueError, match="no longer match"):
        passage_edit.apply(service, before, 1, "Changed words.")
    assert service.store.get(before["id"]) == before


@pytest.mark.parametrize("index", [True, -1, 3, 1.0, "1", None])
def test_invalid_indexes_are_refused(meeting, index):
    service, before = meeting
    with pytest.raises(ValueError, match="existing timed passage"):
        passage_edit.apply(service, before, index, "New words.")


@pytest.mark.parametrize("text", ["", "  ", "x" * (passage_edit.MOST + 1), "x\x00y", None])
def test_invalid_text_is_refused(meeting, text):
    service, before = meeting
    with pytest.raises(ValueError, match="characters"):
        passage_edit.apply(service, before, 1, text)


@pytest.mark.parametrize(
    "start,end", [(0, 0), (-1, 3), (4, 3), (float("nan"), 3), (1, float("inf")), ("bad", 3)]
)
def test_invalid_times_are_refused(meeting, start, end):
    service, before = meeting
    changed = deepcopy(_about(before))
    changed["segments"][1].update(start=start, end=end)
    before = {**before, "metadata_json": json.dumps(changed)}
    with pytest.raises(ValueError, match="valid recording time"):
        passage_edit.apply(service, before, 1, "New words.")


def test_noop_does_not_mark_corrected_or_add_undo(meeting):
    service, before = meeting
    assert passage_edit.apply(service, before, 1, "Same words.") == {"ok": True, "undo": ""}
    assert service.store.get(before["id"]) == before


def test_microphone_origin_takes_precedence_over_attributed_call_side(meeting):
    service, before = meeting

    def heard_on_mic(metadata):
        metadata["segments"][1].update(heard="mic", speaker="them")

    _change(service, before, heard_on_mic)
    before = service.store.get(before["id"])
    metadata = _about(before)
    assert passage_edit.voice_choices(metadata, metadata["segments"][1]) == [
        {"value": "room-0", "label": "Me"},
        {"value": "them-1", "label": "Bob"},
    ]
    assert passage_edit.voice_choices(metadata, metadata["segments"][0]) == [
        {"value": "them-0", "label": "Alice"},
        {"value": "them-1", "label": "Bob"},
    ]
    result = passage_edit.apply(service, before, 1, "Same words.", "room-0")
    after = service.store.get(before["id"])
    line = _about(after)["segments"][1]
    assert line["heard"] == "mic" and line["speaker"] == "you" and line["voice"] == "room-0"
    assert after["text"] == before["text"]
    service.replaced.put_back(service.store, result["undo"])
    assert _about(service.store.get(before["id"]))["segments"][1] == metadata["segments"][1]


@pytest.mark.parametrize(
    "change",
    [
        lambda metadata: metadata["voices"].pop("them-1"),
        lambda metadata: metadata["voices"]["them-1"].update(embedding=[1, 0]),
    ],
)
def test_undo_refuses_to_restore_a_removed_or_replaced_voice(meeting, change):
    service, before = meeting
    result = passage_edit.apply(service, before, 1, "Same words.", "them-0")
    _change(service, before, change)
    current = service.store.get(before["id"])
    with pytest.raises(ValueError, match=CHANGED):
        service.replaced.put_back(service.store, result["undo"])
    assert service.store.get(before["id"]) == current


def test_later_full_text_correction_cannot_be_undone_by_a_passage_key(meeting):
    service, before = meeting
    result = passage_edit.apply(service, before, 1, "Changed words.")
    service.store.update_text(before["id"], "User's later correction.")
    current = service.store.get(before["id"])
    with pytest.raises(ValueError, match=CHANGED):
        service.replaced.put_back(service.store, result["undo"])
    assert service.store.get(before["id"]) == current
