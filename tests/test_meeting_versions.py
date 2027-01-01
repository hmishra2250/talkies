"""Meeting correction versions keep words and speaker assignments together."""

import json
import time
from copy import deepcopy
from pathlib import Path

import pytest
from test_earlier_text import ask, hears, meta, put_back
from test_retry_turns import saved
from test_service import service

from talkies import earlier_text, fixed_lines, passage_edit
from talkies.taking_back import Replaced


@pytest.fixture
def meeting(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    lines = [
        {
            "start": 0,
            "end": 1,
            "text": "First turn.",
            "speaker": "them",
            "voice": "them-1",
            "words": [0, 0.5],
        },
        {
            "start": 1,
            "end": 2,
            "text": "Second turn.",
            "speaker": "them",
            "voice": "them-2",
            "words": [1, 1.5],
        },
    ]
    number = saved(
        instance,
        tmp_path,
        seconds=2,
        mode="meeting",
        text="First turn. Second turn.",
        raw_text="First turn. Second turn.",
        metadata={
            "segments": lines,
            "voices": {
                "them-1": {"name": "Alice", "embedding": [1, 0]},
                "them-2": {"name": "Bob", "embedding": [0, 1]},
            },
            "voices_status": "done",
            "notes": "Keep my notes.",
            "private": True,
            fixed_lines.KEPT: fixed_lines.fingerprint("First turn. Second turn."),
        },
    )
    return instance, number


def test_confirmed_meeting_retry_keeps_corrections_and_restores_after_restart(meeting):
    instance, number = meeting
    before = instance.store.get(number)
    passage_edit.apply(instance, before, 1, "Corrected answer.", "them-1")
    corrected = instance.store.get(number)
    hears(
        instance,
        "New recognition.",
        segments=[{"start": 0, "end": 2, "text": "New recognition.", "speaker": "them"}],
    )
    assert ask(instance, "retry_transcript", number)["error"] == earlier_text.CORRECTED
    result = ask(instance, "retry_transcript", number, replace_corrected=True)
    assert result["ok"], result
    archive = meta(instance, number)["before"]
    assert archive["text"] == corrected["text"]
    assert archive["metadata"]["segments"] == meta_of(corrected)["segments"]
    assert all("embedding" not in v for v in archive["metadata"]["voices"].values())
    instance.replaced = Replaced()
    instance.store.update_metadata(number, {"notes": "Later notes.", "title": "Later title"})
    result = put_back(instance, number)
    assert result["ok"], result
    restored = instance.store.get(number)
    restored_meta = meta(instance, number)
    assert restored["text"] == corrected["text"]
    assert restored["edited_at"] == corrected["edited_at"]
    assert restored_meta["segments"] == meta_of(corrected)["segments"]
    assert restored_meta["voices"]["them-1"]["name"] == "Alice"
    assert restored_meta["notes"] == "Later notes." and restored_meta["title"] == "Later title"
    assert restored_meta["private"]
    note = instance.store.get(number)["note_path"]
    assert "Corrected answer." in Path(note).read_text()
    assert put_back(instance, number, replace_corrected=True)["text"] == "New recognition."


def meta_of(row):
    return json.loads(row["metadata_json"])


@pytest.mark.parametrize("remember", [True, False])
def test_reanalysis_preserves_explicit_speaker_and_words_without_reusing_voice_id(
    meeting, remember
):
    instance, number = meeting
    instance.config.behavior.remember_voices = remember
    before = instance.store.get(number)
    passage_edit.apply(instance, before, 1, "Corrected answer.", "them-1")
    current = instance.store.get(number)
    target = deepcopy(meta(instance, number)["segments"][1])
    found = {"turns": [[0, 2, 9]], "voices": {"9": {"seconds": 2, "embedding": [0, 1]}}}
    result = instance._label_voices(number, found, None, None, time.perf_counter())
    assert result["ok"], result
    after = meta(instance, number)
    assert after["segments"][1] == target
    assert after["voices"][target["voice"]]["name"] == "Alice"
    other = after["segments"][0]["voice"]
    if remember:  # the voiceprint is Bob's, so it isn't the voice the line was given to
        assert other != target["voice"] and after["voices"][other]["name"] == "Bob"
    else:  # without voiceprints the line says it: still Alice's, and she stays one voice
        assert other == target["voice"] and list(after["voices"]) == [other]
    assert "_review_slot" not in json.dumps(after)
    assert instance.store.get(number)["text"] == current["text"]
    assert after[fixed_lines.KEPT] == fixed_lines.fingerprint(current["text"])


def test_meeting_versions_are_bounded_and_removed_on_redaction_and_deletion(meeting):
    instance, number = meeting
    for at in range(8):
        hears(instance, f"Version {at}.")
        assert ask(instance, "retry_transcript", number)["ok"]
    before = meta(instance, number)["before"]
    assert len(before.get("versions", [])) <= earlier_text.MAX_VERSIONS - 1
    assert "before" not in before["metadata"]
    for version in before.get("versions", []):
        assert "before" not in version["metadata"]
    row = instance.store.get(number)
    instance.store.redact_text(number, "Version", was=row, revision="test-redaction", files=[])
    assert "before" not in meta(instance, number)
    assert put_back(instance, number)["error"] == earlier_text.NONE_KEPT


def test_deleted_meeting_cannot_restore_a_retained_version_key(meeting):
    instance, number = meeting
    hears(instance, "New recognition.")
    assert ask(instance, "retry_transcript", number)["ok"]
    version = earlier_text.for_window(meta(instance, number)["before"])
    assert version
    instance.store.set_status(number, "cancelled")
    assert instance.delete_permanently(number)["ok"]
    assert put_back(instance, number)["error"] == "Transcript not found"


def test_invalid_speaker_mapping_fails_without_overwriting_the_correction(meeting, monkeypatch):
    instance, number = meeting
    passage_edit.apply(instance, instance.store.get(number), 1, "Corrected answer.", "them-1")
    before = instance.store.get(number)
    monkeypatch.setattr(
        "talkies.daemon.diarize.label",
        lambda lines, result: (
            [{k: v for k, v in line.items() if k != "_review_slot"} for line in lines],
            {},
        ),
    )
    with pytest.raises(ValueError, match="corrected speaker"):
        instance._label_voices(number, {"turns": [], "voices": {}}, None, None, time.perf_counter())
    assert instance.store.get(number) == before


def test_protected_passages_do_not_create_unused_machine_speakers():
    before = [
        {
            "start": 0,
            "end": 1,
            "text": "First.",
            "voice": "them-1",
            "speaker": "them",
            passage_edit.VOICE_FIXED: True,
        },
        {
            "start": 1,
            "end": 2,
            "text": "Second.",
            "voice": "them-2",
            "speaker": "them",
            passage_edit.VOICE_FIXED: True,
        },
    ]
    analysed = [{**line, "voice": "them-1"} for line in passage_edit.for_analysis(before)]
    previous = {"them-1": {"name": "Alice"}, "them-2": {"name": "Bob"}}
    lines, voices, named = passage_edit.keep_voices(
        before, analysed, {"them-1": {"name": None}}, previous
    )
    assert lines == before
    assert voices == previous
    assert named == set()


def test_speaker_analysis_and_retry_cannot_start_during_each_other(meeting, tmp_path, monkeypatch):
    instance, number = meeting
    instance._separating.add(number)
    assert ask(instance, "retry_transcript", number)["ok"] is False
    instance._separating.clear()
    instance._retrying.add(number)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **kwargs: True)
    with pytest.raises(ValueError, match="transcribed again"):
        instance.separate_voices(number)
    assert meta(instance, number)["voices_status"] == "done"


def test_versions_do_not_restore_temporary_work_or_voiceprints(meeting):
    instance, number = meeting
    instance.store.update_metadata(
        number,
        {
            "voices_status": "working",
            "voices_audio": "/temporary/private.wav",
            "voices_progress": {"done": 1},
            "voice_hints": {"them-1": {"embedding": [1, 0]}},
        },
    )
    snapshot = earlier_text.replaced(instance.store.get(number), ())
    assert snapshot
    metadata = snapshot["metadata"]
    assert metadata["voices_status"] == "failed"
    assert "Run it again" in metadata["voices_error"]
    assert not {"voices_audio", "voices_progress", "voice_hints"} & metadata.keys()
    assert all("embedding" not in voice for voice in metadata["voices"].values())
    assert meta(instance, number)["voices_status"] == "working"


@pytest.mark.parametrize("named_by", [None, "voice"])
def test_protected_speaker_ids_remap_only_the_newly_named_enrollment(meeting, named_by):
    instance, number = meeting
    instance.config.behavior.remember_voices = True
    segments = [
        {"start": 0, "end": 60, "text": "First turn.", "speaker": "them", "voice": "them-2"},
        {
            "start": 60,
            "end": 120,
            "text": "Second turn.",
            "speaker": "them",
            "voice": "them-1",
            passage_edit.VOICE_FIXED: True,
        },
    ]
    instance.store.update_metadata(
        number,
        {
            "segments": segments,
            "voices": {
                "them-1": {
                    "name": "Alice",
                    "embedding": [1, 0],
                    "seconds": 60,
                    "named_by": named_by,
                },
                "them-2": {"name": "Bob", "live": True},
            },
        },
    )
    instance.store.remember_voice(
        name="Alice",
        transcript_id=number,
        voice="them-1",
        seconds=60,
        embedding=[1, 0],
        source="named",
    )
    instance.forget_person("Alice")
    assert instance.store.voice_samples() == []
    found = {
        "turns": [[0, 60, 9], [60, 120, 10]],
        "voices": {
            "9": {"seconds": 60, "embedding": [0, 1]},
            "10": {"seconds": 60, "embedding": [1, 0]},
        },
    }
    assert instance._label_voices(number, found, None, None, time.perf_counter())["ok"]
    after = meta(instance, number)
    assert after["segments"][1] == segments[1]
    bob = after["segments"][0]["voice"]
    assert bob != "them-1" and after["voices"][bob]["name"] == "Bob"
    assert [(sample["voice"], sample["name"]) for sample in instance.store.voice_samples()] == [
        (bob, "Bob")
    ]


def test_preserving_speaker_does_not_resurrect_cleared_voiceprint(meeting):
    instance, number = meeting
    instance.config.behavior.remember_voices = True
    passage_edit.apply(instance, instance.store.get(number), 1, "Second turn.", "them-1")
    instance.store.update_metadata(
        number, {"voices": {"them-1": {"name": "Alice"}, "them-2": {"name": "Bob"}}}
    )
    found = {"turns": [[0, 2, 9]], "voices": {"9": {"seconds": 60, "embedding": [0, 1]}}}
    assert instance._label_voices(number, found, None, None, time.perf_counter())["ok"]
    voices = meta(instance, number)["voices"]
    assert [voice.get("embedding") for voice in voices.values()] == [[0, 1]]  # heard now
    assert instance.store.voice_samples() == []


def test_restore_serializes_the_snapshot_and_commit_with_speaker_analysis(meeting, monkeypatch):
    import threading

    from talkies import daemon

    instance, number = meeting
    hears(
        instance,
        "New words.",
        segments=[{"start": 0, "end": 2, "text": "New words.", "speaker": "them"}],
    )
    assert ask(instance, "retry_transcript", number)["ok"]
    original_back = earlier_text.put_back
    original_label = daemon.diarize.label
    started, entered, resume = threading.Event(), threading.Event(), threading.Event()
    errors = []
    worker = None

    def label(lines, result):
        answer = original_label(lines, result)
        entered.set()
        assert resume.wait(5)
        return answer

    def analyse():
        started.set()
        try:
            instance._label_voices(
                number,
                {"turns": [[0, 2, 9]], "voices": {"9": {"seconds": 2}}},
                None,
                None,
                time.perf_counter(),
            )
        except BaseException as exc:
            errors.append(exc)

    def restore(*args, **kwargs):
        nonlocal worker
        worker = threading.Thread(target=analyse)
        worker.start()
        assert started.wait(5)
        # The worker cannot read the replacement text while restoration owns the revision.
        assert not entered.wait(0.1)
        return original_back(*args, **kwargs)

    monkeypatch.setattr(daemon.diarize, "label", label)
    monkeypatch.setattr(earlier_text, "put_back", restore)
    try:
        assert instance.put_back_transcript(number)["ok"]
    finally:
        resume.set()
        if worker is not None:
            worker.join(5)
    assert worker is not None and not worker.is_alive() and not errors
    row = instance.store.get(number)
    assert row["text"] == "First turn. Second turn."
    assert " ".join(line["text"] for line in meta(instance, number)["segments"]) == row["text"]


def test_undo_and_redo_restore_the_speaker_protection_marker(meeting):
    instance, number = meeting
    result = passage_edit.apply(instance, instance.store.get(number), 1, "Second turn.", "them-1")
    assert meta(instance, number)["segments"][1][passage_edit.VOICE_FIXED]
    _, redo = instance.replaced.put_back(instance.store, result["undo"])
    assert passage_edit.VOICE_FIXED not in meta(instance, number)["segments"][1]
    instance.replaced.put_back(instance.store, redo)
    assert meta(instance, number)["segments"][1][passage_edit.VOICE_FIXED]
