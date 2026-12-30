"""Older windows and background operations must not restore removed meeting text."""

import json
from pathlib import Path

import pytest
from test_retry_turns import saved
from test_service import service
from test_web_app import CORRECTING, run_page

from talkies.dashboard import DashboardError, _DashboardContext


def test_queued_chat_cannot_send_during_or_after_sensitive_words_are_removed(
    tmp_path: Path, monkeypatch
) -> None:
    from test_redaction import apply, meeting, preview

    instance = service(tmp_path, monkeypatch)
    thread = "a" * 32
    key, _, _ = meeting(instance, tmp_path, private=False, chat_thread=thread)
    target = instance.store.get(key)
    gate = instance._chat_gate(target, thread, lambda: None)

    def clear_after_commit(_thread):
        assert json.loads(instance.store.get(key)["metadata_json"])["redacted"]
        with pytest.raises(ValueError, match="being deleted or redacted"):
            gate(lambda: None)
        assert key not in instance._sending
        return []

    monkeypatch.setattr(instance, "_drop_chat", clear_after_commit)
    assert apply(instance, key, preview(instance, key))["redacted"]
    with pytest.raises(ValueError, match="Words were removed"):
        gate(lambda: None)
    assert key not in instance._sending
    # A deliberate question based on the remaining transcript is still allowed.
    current_gate = instance._chat_gate(instance.store.get(key), thread, lambda: None)
    release = current_gate(lambda: None)
    release()
    assert key not in instance._sending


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


@pytest.mark.parametrize("stage", ["preview", "commit"])
def test_redaction_waits_for_an_active_takeout(tmp_path: Path, monkeypatch, stage: str) -> None:
    import threading

    from test_redaction import PHRASE, apply, meeting, preview

    from talkies import takeout

    instance = service(tmp_path, monkeypatch)
    key, audio, note = meeting(instance, tmp_path)
    shown = preview(instance, key)
    out = tmp_path / "out"
    out.mkdir()
    entered, release = threading.Event(), threading.Event()
    recording = takeout._Writer._recording

    def paused(writer, row, with_sound):
        entered.set()
        assert release.wait(5)
        return recording(writer, row, with_sound)

    monkeypatch.setattr(takeout._Writer, "_recording", paused)
    instance.takeout.start(str(out), sound=False, private=True)
    try:
        assert entered.wait(5)
        assert instance.takeout.running
        with pytest.raises(ValueError, match="taking everything out"):
            preview(instance, key) if stage == "preview" else apply(instance, key, shown)
        assert PHRASE in instance.store.get(key)["text"]
        assert audio.exists() and note.exists()
    finally:
        release.set()
        instance.takeout.close()
    # Once the existing copy is finished, the normal explicit redaction remains possible.
    assert not instance.takeout.running
    assert apply(instance, key, preview(instance, key))["redacted"]


def test_takeout_waits_for_an_inflight_redaction(tmp_path: Path, monkeypatch) -> None:
    import threading

    from test_redaction import PHRASE, apply, meeting, preview

    from talkies.takeout import TakeOutError

    instance = service(tmp_path, monkeypatch)
    key, _, _ = meeting(instance, tmp_path)
    shown = preview(instance, key)
    out = tmp_path / "out"
    out.mkdir()
    entered, release = threading.Event(), threading.Event()
    failures = []

    def cancel_send():
        # command() has marked this source as deleting, then released its writing lock.
        entered.set()
        assert release.wait(5)

    instance._sending[key] = {cancel_send}

    def remove():
        try:
            apply(instance, key, shown)
        except Exception as exc:
            failures.append(exc)

    redacting = threading.Thread(target=remove)
    redacting.start()
    try:
        assert entered.wait(5)
        assert key in instance._deleting
        with pytest.raises(TakeOutError, match="being removed"):
            instance.takeout.start(str(out), sound=False, private=True)
        assert not instance.takeout.running
        assert not list(out.iterdir())
    finally:
        release.set()
        redacting.join(5)
        instance.takeout.close()
    assert not redacting.is_alive() and not failures
    assert PHRASE not in instance.store.get(key)["text"]
    # Exporting the remaining text afterwards is allowed and contains no original phrase.
    instance.takeout.start(str(out), sound=False, private=True)
    instance.takeout._thread.join(5)
    assert instance.takeout.status()["state"] == "done"
    assert all(PHRASE not in path.read_text() for path in out.rglob("*") if path.is_file())
