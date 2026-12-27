"""Older windows and background operations must not restore removed meeting text."""

import json
from pathlib import Path

import pytest
from test_retry_turns import saved
from test_service import service
from test_web_app import CORRECTING, run_page

from talkies.dashboard import DashboardError, _DashboardContext


def test_a_late_comparison_cannot_restore_the_recording_to_the_cache(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    key = saved(instance, tmp_path, mode="meeting", seconds=1)

    def finish_after_removal(*args):
        with instance.store._connect() as connection:
            connection.execute("UPDATE transcripts SET audio_path=NULL WHERE id=?", (key,))
        return "Confidential conversation", {}

    monkeypatch.setattr(instance, "_transcribe_with", finish_after_removal)
    with pytest.raises(RuntimeError, match="recording was deleted"):
        instance.compare_transcript(key, "another")
    assert not instance._compared


def test_no_new_work_starts_while_the_meeting_is_being_removed(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    key = saved(
        instance, tmp_path, mode="meeting", seconds=1, metadata={"segments": [{"text": "A"}]}
    )
    instance._deleting.add(key)
    target = instance._chat_target(key, None)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    monkeypatch.setattr(instance, "_separate_voices_later", lambda *a, **k: pytest.fail("started"))
    with pytest.raises(RuntimeError, match="being deleted"):
        instance.write_up_meeting(transcript_id=key)
    with pytest.raises(RuntimeError, match="being deleted"):
        instance.separate_voices(key)
    with pytest.raises(RuntimeError, match="being deleted"):
        instance._chat_thread_id(target, create=True)
    assert not instance._writing_up and not instance._separating
    assert json.loads(instance.store.get(key)["metadata_json"]) == {"segments": [{"text": "A"}]}


def test_a_stale_correction_cannot_undo_a_redaction(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    key = saved(instance, tmp_path, mode="meeting", seconds=1, text="Friday at 6")
    original = instance.store.get(key)
    old = context.get(key)
    instance.store.update_text(key, "Friday [redacted]")
    instance.store.update_metadata(key, {"redacted": "new"})
    current = context.get(key)
    for seen in (old["shown"], ""):
        with pytest.raises(DashboardError, match="changed"):
            context.update_text(key, "Friday at 6 pm", shown=seen)
    assert context.get(key)["text"] == "Friday [redacted]"
    assert not instance.replaced.keep(original, instance.store.get(key))
    edited = context.update_text(key, "Friday! [redacted]", shown=current["shown"])
    assert context.take_back(edited["undo"])["text"] == "Friday [redacted]"


def test_correction_sends_the_revision_the_draft_started_with(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        CORRECTING
        + """
item.shown = "original";
await click({ action: "edit" });
typeDraft("written text");
item.shown = "new";
await saveEdit(item);
return H.sent("/api/transcripts/7").find(one => one.method === "PATCH").body;
""",
    )
    assert result == {"text": "written text", "shown": "original"}


def test_old_notes_cannot_autosave_over_a_redaction_even_if_the_field_was_empty(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    key = saved(instance, tmp_path, mode="meeting", seconds=1, metadata={"redacted": "new"})
    draft = {"command": "write_my_notes", "id": key, "text": "Old secret"}
    for previous in ({"was": ""}, {"redacted": "older"}, {}):
        refused = instance.handle({**draft, **previous})
        assert not refused["ok"] and "removed" in refused["error"]
    assert "Old secret" not in instance.store.get(key)["metadata_json"]
    accepted = instance.handle({**draft, "redacted": "new", "text": "New notes"})
    assert accepted["ok"] and "New notes" in instance.store.get(key)["metadata_json"]
