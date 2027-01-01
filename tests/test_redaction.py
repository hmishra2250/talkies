"""A removed passage cannot reappear from a local transcript source or derivative."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_dashboard import _send_json
from test_service import _write_wav, service

from talkies import collections, own_todos
from talkies.dashboard import start_dashboard
from talkies.redaction import command

PHRASE = "confidentialprojectalpha"


def meeting(instance, tmp_path, *, mode="meeting", **options):
    audio = tmp_path / "recording.wav"
    note = tmp_path / "recording.md"
    _write_wav(audio)
    note.write_text(f"# Meeting\n\n## Transcript\n\nKeep {PHRASE} and follow up.\n")
    item = instance.store.save(
        mode=mode,
        text=f"Keep {PHRASE} and follow up with {PHRASE}.",
        raw_text=PHRASE,
        audio_path=audio,
        note_path=note,
        metadata={
            "private": True,
            "title": PHRASE,
            "summary": f"Notes about {PHRASE}",
            "notes": f"I typed {PHRASE}",
            "segments": [{"start": 0, "end": 1, "text": PHRASE, "speaker": "them-0"}],
            "before": {"text": PHRASE},
            "voices": {"them-0": {"name": "Priya", "embedding": [1, 0]}},
            **options,
        },
    )
    return item, audio, note


def preview(instance, item, phrase=PHRASE):
    return command(instance, {"command": "redact_preview", "id": item, "phrase": phrase})


def apply(instance, item, shown, phrase=PHRASE, **changes):
    return command(
        instance,
        {
            "command": "redact_transcript",
            "id": item,
            "phrase": phrase,
            "token": shown["token"],
            "confirm": True,
            **changes,
        },
    )


def test_preview_discloses_full_scope_without_changing_files(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    before = instance.store.get(item)
    shown = preview(instance, item)
    assert shown["matches"] == 2
    assert PHRASE not in shown["text"] and shown["text"].count("[removed]") == 2
    assert str(audio) in shown["files"] and str(note) in shown["files"]
    assert "entire linked recording" in " ".join(shown["effects"])
    assert "including changes made to the note" in " ".join(shown["effects"])
    assert "original imported" in shown["warning"]
    assert instance.store.get(item) == before
    assert audio.exists() and note.exists()


def test_apply_clears_variants_search_speakers_todos_files_and_undo(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    sidecar = audio.with_suffix(".json")
    sidecar.write_text(json.dumps({"text": PHRASE}))
    own_todos.add(instance, {"meeting_id": item, "text": PHRASE})
    instance.store.remember_voice(
        name="Priya",
        transcript_id=item,
        voice="them-0",
        seconds=20,
        embedding=[1, 0],
        source="named",
    )
    before = instance.store.get(item)
    instance.replaced.keep(before, {**before, "text": "different"})
    instance.store.search(query=PHRASE, about=True)
    with instance.store._connect() as connection:
        connection.execute(
            "INSERT INTO line_vectors VALUES (?, ?, ?, ?)", (item, "test", "key", b"old")
        )
    result = apply(instance, item, preview(instance, item))
    row = instance.store.get(item)
    assert result["redacted"] is True and not result["left"]
    assert row["text"] == "Keep [removed] and follow up with [removed]."
    assert row["raw_text"] is None and row["audio_path"] is None and row["note_path"] is None
    about = json.loads(row["metadata_json"])
    assert about["private"] is True and len(about["redacted"]) == 32
    assert set(about) == {"private", "redacted", "redaction_chats", "redaction_left"}
    assert not own_todos.rows(instance.store, meeting_id=item)
    assert not instance.store.voice_samples()
    assert not instance.replaced._kept
    assert not audio.exists() and not note.exists() and not sidecar.exists()
    assert not instance.store.search(query=PHRASE, about=True)
    assert not list(instance.store.line_vectors("test"))
    assert PHRASE.encode() not in instance.store.database.read_bytes()


@pytest.mark.parametrize(
    "change", ["text", "metadata", "audio", "created_at", "folder", "note", "sidecar"]
)
def test_stale_confirmation_refuses_without_deleting_files(tmp_path, monkeypatch, change):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    shown = preview(instance, item)
    if change == "text":
        instance.store.update_text(item, f"Now keep {PHRASE}")
    elif change == "metadata":
        instance.store.update_metadata(item, {"notes": "new typed notes"})
    elif change == "folder":
        folder = instance.store.create_folder("Elsewhere")
        instance.store.move_to_folder([item], int(folder["id"]))
    elif change == "note":
        note.write_text("Externally edited document")
    elif change == "sidecar":
        audio.with_suffix(".json").write_text("New sidecar")
    else:
        column = "audio_path" if change == "audio" else "created_at"
        with instance.store._connect() as connection:
            connection.execute(f"UPDATE transcripts SET {column} = ? WHERE id = ?", ("new", item))
    with pytest.raises(ValueError, match="changed"):
        apply(instance, item, shown)
    assert audio.exists() and note.exists()
    assert PHRASE in instance.store.get(item)["text"]
    assert not instance._deleting


@pytest.mark.parametrize("phrase", ["", "   ", "does not occur", PHRASE.upper(), "x" * 1001])
def test_empty_missing_or_differently_cased_phrase_is_refused(tmp_path, monkeypatch, phrase):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    with pytest.raises(ValueError):
        preview(instance, item, phrase)
    assert audio.exists() and note.exists()


@pytest.mark.parametrize("confirm", [None, False, "yes", 1])
def test_explicit_confirmation_is_required(tmp_path, monkeypatch, confirm):
    instance = service(tmp_path, monkeypatch)
    item, audio, _ = meeting(instance, tmp_path)
    with pytest.raises(ValueError, match="confirm"):
        apply(instance, item, preview(instance, item), confirm=confirm)
    assert audio.exists()


@pytest.mark.parametrize(
    "busy", ["_retrying", "_writing_up", "_separating", "_deleting", "voices", "files", "finishing"]
)
def test_work_in_progress_refuses_removal(tmp_path, monkeypatch, busy):
    instance = service(tmp_path, monkeypatch)
    item, audio, _ = meeting(instance, tmp_path)
    if busy.startswith("_"):
        getattr(instance, busy).add(item)
    elif busy == "voices":
        instance.store.update_metadata(item, {"voices_status": "working"})
    elif busy == "files":
        instance.files = SimpleNamespace(busy=True)
    else:
        instance._finishing.append(object())
    with pytest.raises(ValueError, match="still working"):
        preview(instance, item)
    assert audio.exists()


def test_shared_files_survive_and_are_reported(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    other = instance.store.save(
        mode="meeting", text="other", audio_path=audio, note_path=note, metadata={}
    )
    result = apply(instance, item, preview(instance, item))
    assert str(audio) in result["left"] and str(note) in result["left"]
    assert audio.exists() and note.exists()
    assert instance.store.get(other)["audio_path"] == str(audio)
    assert json.loads(instance.store.get(item)["metadata_json"])["redaction_left"] == result["left"]


def test_failed_unlink_is_reported_and_cannot_recover_as_new_history(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    item, audio, _ = meeting(instance, recordings)
    original = Path.unlink

    def blocked(path, *args, **kwargs):
        if path == audio:
            raise PermissionError("not allowed")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", blocked)
    result = apply(instance, item, preview(instance, item))
    assert str(audio) in result["left"] and audio.exists()
    assert not instance.store.recover_orphaned_audio(recordings)
    instance.store.set_status(item, "cancelled")
    instance.store.delete_discarded(item)
    assert not instance.store.recover_orphaned_audio(recordings)


def test_repeated_removals_have_unique_revisions_and_keep_unresolved_files(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, _ = meeting(instance, tmp_path)
    instance.store.save(mode="meeting", text="other", audio_path=audio, note_path=None, metadata={})
    apply(instance, item, preview(instance, item))
    first = json.loads(instance.store.get(item)["metadata_json"])["redacted"]
    result = apply(instance, item, preview(instance, item, "follow up"), "follow up")
    about = json.loads(instance.store.get(item)["metadata_json"])
    assert about["redacted"] != first
    assert str(audio) in about["redaction_left"] and str(audio) in result["left"]


def test_published_pages_remain_explicitly_reported(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, _, _ = meeting(instance, tmp_path)
    pages = {"said": "Reading page still shows it.", "do": "Delete or refresh the page."}
    monkeypatch.setattr(collections, "showing", lambda _: pages)
    shown = preview(instance, item)
    assert shown["pages"] == pages
    assert apply(instance, item, shown)["pages"] == pages


def test_dashboard_preview_and_apply_return_updated_normalized_item(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, _, _ = meeting(instance, tmp_path)
    server = start_dashboard(instance, port=0, token="test-key-0123456789abcdefghijklmnopqrstuv")
    try:
        body = {"id": item, "phrase": PHRASE}
        shown = _send_json(f"{server.url}api/meeting/redact/preview", "POST", body)
        result = _send_json(
            f"{server.url}api/meeting/redact",
            "POST",
            {**body, "token": shown["token"], "confirm": True},
        )
        assert result["redacted"] and result["item"]["id"] == item
        assert PHRASE not in result["item"]["text"]
        assert result["item"]["metadata"]["redacted"]
        assert "redaction_chats" not in result["item"]["metadata"]
    finally:
        server.shutdown()


def test_chat_is_cleared_and_pending_ids_are_hidden_from_the_window(tmp_path, monkeypatch):
    from talkies.chat import Thread
    from talkies.dashboard import _DashboardContext

    instance = service(tmp_path, monkeypatch)
    thread = Thread.new()
    thread.messages = [{"role": "user", "text": PHRASE}]
    instance.chats.save(thread)
    item, _, _ = meeting(instance, tmp_path, chat_thread=thread.id)
    result = apply(instance, item, preview(instance, item))
    assert not result["kept"] and instance.chats.load(thread.id) is None
    assert "redaction_chats" not in _DashboardContext.from_target(instance).get(item)["metadata"]


def test_failed_chat_cleanup_is_durable_and_clear_chat_retries_old_and_new(tmp_path, monkeypatch):
    from talkies.chat import Thread

    instance = service(tmp_path, monkeypatch)
    previous = Thread.new()
    previous.messages = [{"role": "user", "text": PHRASE}]
    instance.chats.save(previous)
    item, _, _ = meeting(instance, tmp_path, chat_thread=previous.id)
    real_clear = instance._drop_chat
    monkeypatch.setattr(
        instance, "_drop_chat", lambda _: (_ for _ in ()).throw(RuntimeError("wait"))
    )
    result = apply(instance, item, preview(instance, item))
    assert "Local chat" in result["kept"]
    assert json.loads(instance.store.get(item)["metadata_json"])["redaction_chats"] == [previous.id]
    new = Thread.new()
    instance.chats.save(new)
    instance.store.update_metadata(item, {"chat_thread": new.id})
    monkeypatch.setattr(instance, "_drop_chat", real_clear)
    assert instance.chat_clear(transcript_id=item)["cleared"]
    assert instance.chats.load(previous.id) is None and instance.chats.load(new.id) is None
    about = json.loads(instance.store.get(item)["metadata_json"])
    assert not about.get("redaction_chats") and not about.get("chat_thread")


def test_redaction_retry_endpoint_protects_a_new_chat(tmp_path, monkeypatch):
    from talkies.chat import Thread

    instance = service(tmp_path, monkeypatch)
    old, new = Thread.new(), Thread.new()
    instance.chats.save(old)
    instance.chats.save(new)
    item, _, _ = meeting(instance, tmp_path, redaction_chats=[old.id], chat_thread=new.id)
    server = start_dashboard(instance, port=0, token="test-key-0123456789abcdefghijklmnopqrstuv")
    try:
        url = f"{server.url}api/meeting/redact/retry-chat"
        assert _send_json(url, "POST", {"transcript_id": item})["cleared"]
        assert not _send_json(url, "POST", {"transcript_id": item})["cleared"]
        assert instance.chats.load(old.id) is None
        assert instance.chats.load(new.id) is not None
        about = json.loads(instance.store.get(item)["metadata_json"])
        assert about["chat_thread"] == new.id and not about["redaction_chats"]
    finally:
        server.shutdown()


def test_permanent_delete_preserves_retryable_row_until_pending_chat_can_clear(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    item, _, _ = meeting(instance, tmp_path, redaction_chats=["a" * 32])
    instance.store.set_status(item, "cancelled")
    real_clear = instance._drop_chat
    monkeypatch.setattr(
        instance, "_drop_chat", lambda _: (_ for _ in ()).throw(RuntimeError("wait"))
    )
    with pytest.raises(RuntimeError, match="wait"):
        instance.delete_permanently(item)
    assert instance.store.get(item) and not instance._deleting
    monkeypatch.setattr(instance, "_drop_chat", real_clear)
    assert instance.delete_permanently(item)["deleted"]


def test_database_rejection_leaves_chat_and_files_intact(tmp_path, monkeypatch):
    from talkies.chat import Thread

    instance = service(tmp_path, monkeypatch)
    thread = Thread.new()
    instance.chats.save(thread)
    item, audio, note = meeting(instance, tmp_path, chat_thread=thread.id)
    shown = preview(instance, item)
    monkeypatch.setattr(
        instance.store, "redact_text", lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError, match="disk"):
        apply(instance, item, shown)
    assert audio.exists() and note.exists() and instance.chats.load(thread.id)
    assert PHRASE in instance.store.get(item)["text"]


def test_cleanup_failure_reports_committed_redaction_and_retains_sources_for_review(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    monkeypatch.setattr(
        instance.store, "files_in_use", lambda: (_ for _ in ()).throw(OSError("disk"))
    )
    result = apply(instance, item, preview(instance, item))
    assert result["redacted"] and result["cleanup_failed"]
    assert str(audio) in result["left"] and str(note) in result["left"]
    assert "interrupted" in result["message"]
    assert PHRASE not in instance.store.get(item)["text"]


@pytest.mark.parametrize("alias", ["symlink", "dotdot", "hardlink"])
def test_shared_path_aliases_and_sidecars_survive_removal(tmp_path, monkeypatch, alias):
    import os

    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    sidecar = audio.with_suffix(".json")
    sidecar.write_text("still belongs to the shared source")
    if alias == "symlink":
        folder = tmp_path / "alias"
        folder.symlink_to(tmp_path, target_is_directory=True)
        sound, markdown = folder / audio.name, folder / note.name
    elif alias == "dotdot":
        folder = tmp_path / "other"
        folder.mkdir()
        sound, markdown = folder / ".." / audio.name, folder / ".." / note.name
    else:
        sound, markdown = tmp_path / "linked.wav", tmp_path / "linked.md"
        os.link(audio, sound)
        os.link(note, markdown)
    instance.store.save(
        mode="meeting", text="other", audio_path=sound, note_path=markdown, metadata={}
    )
    result = apply(instance, item, preview(instance, item))
    assert str(audio) in result["left"] and str(note) in result["left"]
    assert audio.exists() and note.exists()
    if alias != "hardlink":
        assert sidecar.exists()


def test_file_change_while_a_send_stops_refuses_commit(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path)
    shown = preview(instance, item)
    instance._sending[item] = {lambda: note.write_text("edited while cancelling")}
    with pytest.raises(ValueError, match="files changed"):
        apply(instance, item, shown)
    assert audio.exists() and PHRASE in instance.store.get(item)["text"]


def test_crash_after_row_commit_keeps_durable_cleanup_inventory(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, note = meeting(instance, tmp_path, chat_thread="a" * 32)
    row = instance.store.get(item)
    instance.store.redact_text(
        item, PHRASE, was=row, revision="first", files=[str(audio), str(note)]
    )
    about = json.loads(instance.store.get(item)["metadata_json"])
    assert about["redaction_cleanup_error"]
    assert about["redaction_left"] == sorted([str(audio), str(note)])
    assert about["redaction_chats"] == ["a" * 32]
    assert not instance.store.recover_orphaned_audio(tmp_path)


def test_provider_session_cleanup_can_be_retried_after_redaction(tmp_path, monkeypatch):
    from talkies.dashboard import _DashboardContext

    instance = service(tmp_path, monkeypatch)
    thread = "b" * 32
    item, _, _ = meeting(instance, tmp_path, chat_thread=thread)
    monkeypatch.setattr(instance, "_drop_chat", lambda _: ["Claude"])
    result = apply(instance, item, preview(instance, item))
    assert result["kept"] == ["Claude"]
    about = json.loads(instance.store.get(item)["metadata_json"])
    assert about["redaction_chats"] == [thread]
    shown = _DashboardContext.from_target(instance).get(item)["metadata"]
    assert shown["redaction_chat_pending"] and "redaction_chats" not in shown
    assert instance.chat_clear(transcript_id=item)["kept"] == ["Claude"]
    monkeypatch.setattr(instance, "_drop_chat", lambda _: [])
    assert instance.chat_clear(transcript_id=item)["cleared"]
    assert not json.loads(instance.store.get(item)["metadata_json"])["redaction_chats"]


def test_symlinked_source_leaves_its_target_visible_as_a_remaining_copy(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, audio, _ = meeting(instance, tmp_path)
    target = tmp_path / "original.wav"
    audio.rename(target)
    audio.symlink_to(target)
    result = apply(instance, item, preview(instance, item))
    assert target.exists() and not audio.is_symlink()
    assert str(target) in result["left"]


def test_redacted_words_leave_the_brief_held_for_a_call(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    item, *_ = meeting(instance, tmp_path)
    instance.store.update_metadata(item, {"private": False})
    brief = {
        "meetings": [{"id": item, "title": "Last week"}],
        "decisions": [{"meeting_id": item, "text": PHRASE}],
        "actions": [{"meeting_id": item, "text": PHRASE}],
        "headline": "1 earlier meeting, 1 open action item",
    }
    instance.config.behavior.calendar_names = True
    instance._upcoming = {"event": {"title": "Sync"}, "brief": brief}
    instance.active = active = SimpleNamespace(brief=dict(brief))
    apply(instance, item, preview(instance, item))
    assert PHRASE not in json.dumps([instance._upcoming, active.brief])
    assert instance._upcoming["event"] == {"title": "Sync"}
    assert active.brief["headline"].startswith("No earlier meetings")
