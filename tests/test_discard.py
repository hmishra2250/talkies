"""Discard does what the window says: a discarded item stops counting in stats and is left out
of Ask, search and MCP; Restore brings it back; Delete permanently removes it and its files."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from test_ask import FakeProvider, _asking, _meeting
from test_mcp import call
from test_service import service

from talkies import notefile
from talkies.config import data_dir
from talkies.dashboard import _DashboardContext
from talkies.store import TranscriptStore, recording_sidecar, write_note, write_sidecar

TWENTY_WORDS = " ".join(f"word{i}" for i in range(20))


def _dictation(store: TranscriptStore, text: str = TWENTY_WORDS) -> int:
    return store.save(
        mode="dictation",
        text=text,
        audio_path=None,
        note_path=None,
        metadata={},
        duration_seconds=10.0,
    )


def test_a_discarded_dictation_no_longer_counts_in_stats(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _dictation(store, "kept for good")
    discarded = _dictation(store)
    before = store.stats()
    store.set_status(discarded, "cancelled")
    stats = store.stats()
    assert stats["words_today"] == stats["total_words"] == 3
    assert before["total_words"] == 23
    insights = store.insights(days=7)
    assert insights["words"] == 3 and insights["dictations"] == 1
    assert store.term_counts(["word5"]) == {"word5": 0}
    # Restored, it counts again.
    store.set_status(discarded, "saved")
    assert store.stats()["total_words"] == 23
    assert store.insights(days=7)["dictations"] == 2


def test_a_discarded_meeting_is_left_out_of_ask(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The acquisition price is 40 million.")
    instance.store.set_status(meeting, "cancelled")
    answer = instance.handle({"command": "ask_meetings", "question": "acquisition price?"})
    assert answer["ok"] and answer["no_match"] and provider.calls == []


def test_a_discarded_meeting_is_left_out_of_mcp(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    kept = store.save(
        mode="meeting", text="Budget review", audio_path=None, note_path=None, metadata={}
    )
    gone = store.save(
        mode="meeting", text="Budget gossip", audio_path=None, note_path=None, metadata={}
    )
    store.set_status(gone, "cancelled")
    listed = call("list_meetings", {}, store=store)["structuredContent"]["items"]
    assert [item["id"] for item in listed] == [kept]
    found = call("search_transcripts", {"query": "Budget"}, store=store)["structuredContent"]
    assert [item["id"] for item in found["items"]] == [kept]
    refused = call("get_transcript", {"id": gone}, store=store)
    assert refused["isError"] is True and "discarded" in refused["content"][0]["text"]
    # History still lists it, so it can be restored.
    assert gone in {row["id"] for row in store.search(limit=10)}


@pytest.fixture(autouse=True)
def _chat_threads(monkeypatch) -> None:
    # A feature that keeps a file with a meeting registers its suffix (meeting chat, say).
    monkeypatch.setattr(notefile, "ASSET_SUFFIXES", [*notefile.ASSET_SUFFIXES, ".chat.json"])


def _meeting_with_files(instance) -> tuple[int, list[Path]]:
    recordings = data_dir() / "recordings"
    recordings.mkdir(parents=True, exist_ok=True)
    audio = recordings / "2026-12-01_10-00-00-123456-meeting.wav"
    audio.write_bytes(b"RIFF" + b"0" * 64)
    write_sidecar(audio, private=False, notes="pricing")
    note = write_note("meeting", "Them: The launch slips a week.", audio, datetime.now())
    chat = note.with_name(note.stem + ".chat.json")  # what another feature keeps beside it
    chat.write_text("{}", encoding="utf-8")
    meeting = instance.store.save(
        mode="meeting",
        text="Them: The launch slips a week.",
        audio_path=audio,
        note_path=note,
        metadata={},
    )
    instance.store.remember_voice(
        name="Priya",
        transcript_id=meeting,
        voice="them-1",
        seconds=12.0,
        embedding=[1.0, 0.0],
        source="named",
    )
    return meeting, [audio, recording_sidecar(audio), note, chat]


def test_delete_permanently_removes_a_discarded_meeting_and_its_files(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting, files = _meeting_with_files(instance)
    note = files[2]
    backup = note.with_name(note.stem + ".backup.md")  # the user's own: not Talkies'
    backup.write_text("mine", encoding="utf-8")
    other = _dictation(instance.store, "keep me")
    assert all(path.exists() for path in files)

    refused = instance.handle({"command": "delete_permanently", "transcript_id": meeting})
    assert refused["ok"] is False and "Discard" in refused["error"]
    assert instance.store.get(meeting) is not None and all(p.exists() for p in files)

    instance.store.set_status(meeting, "cancelled")
    deleted = instance.handle({"command": "delete_permanently", "transcript_id": meeting})
    assert deleted["ok"] is True, deleted
    assert instance.store.get(meeting) is None
    assert not any(path.exists() for path in files)
    assert instance.store.voice_samples("them") == []
    assert instance.store.get(other) is not None
    assert backup.exists()


def test_the_window_deletes_permanently_only_after_discard(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting, files = _meeting_with_files(instance)
    context = _DashboardContext.from_target(instance)
    context.set_status(meeting, "cancelled")
    restored = context.set_status(meeting, "saved")  # Restore still works until then
    assert restored["status"] == "saved"
    context.set_status(meeting, "cancelled")
    response = context.service_call({"command": "delete_permanently", "transcript_id": meeting})
    assert response["ok"] and instance.store.get(meeting) is None
    assert not any(path.exists() for path in files)
    sends = json.dumps(response)
    assert "Deleted" in sends


def test_a_file_another_item_names_is_kept(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting, files = _meeting_with_files(instance)
    row = instance.store.get(meeting)
    twin = instance.store.save(  # recorded in the same second: the same note file
        mode="meeting", text="other", audio_path=None, note_path=Path(row["note_path"]), metadata={}
    )
    instance.store.set_status(meeting, "cancelled")
    assert instance.handle({"command": "delete_permanently", "transcript_id": meeting})["ok"]
    assert Path(row["note_path"]).exists() and instance.store.get(twin) is not None
    assert not Path(row["audio_path"]).exists()


def test_delete_permanently_over_the_window_api(tmp_path: Path, monkeypatch) -> None:
    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    instance = service(tmp_path, monkeypatch)
    meeting, files = _meeting_with_files(instance)
    instance.store.set_status(meeting, "cancelled")
    handle = start_dashboard(instance, port=0, token=TOKEN)
    try:
        deleted = _send_json(f"{handle.url}api/transcripts/{meeting}/delete", "POST", {})
    finally:
        handle.shutdown()
    assert deleted["ok"] and deleted["deleted"] and deleted["message"] == "Deleted permanently"
    assert instance.store.get(meeting) is None and not any(p.exists() for p in files)


def test_a_retry_and_a_permanent_delete_never_run_together(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting, files = _meeting_with_files(instance)
    deleted: dict[str, object] = {}

    class DeletingTranscriber:
        loaded = True
        backend = "stub"

        def transcribe(self, _path):
            # The user discards it, then deletes it, while it is being transcribed again: the
            # second is refused for now.
            instance.store.set_status(meeting, "cancelled")
            try:
                instance.delete_permanently(meeting)
            except ValueError as exc:
                deleted["error"] = str(exc)
            return "The launch slips two weeks.", {"model": "stub"}

    instance.transcriber = DeletingTranscriber()
    retried = instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    assert retried["ok"] is False and "discarded" in retried["error"]
    assert "still working on it" in str(deleted["error"])
    row = instance.store.get(meeting)
    assert row["status"] == "cancelled" and row["text"] == "Them: The launch slips a week."
    # Once it is done it can be deleted, and nothing writes its note back.
    assert instance.handle({"command": "delete_permanently", "transcript_id": meeting})["ok"]
    assert not any(path.exists() for path in files)


def test_the_latest_meeting_for_an_assistant_is_never_a_discarded_one(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    kept = instance.store.save(
        mode="meeting", text="Kept meeting", audio_path=None, note_path=None, metadata={}
    )
    gone = instance.store.save(
        mode="meeting", text="Discarded meeting", audio_path=None, note_path=None, metadata={}
    )
    instance.store.set_status(gone, "cancelled")
    context = instance.handle({"command": "meeting_context"})
    assert context["ok"] and "Kept meeting" in context["text"]
    assert "Discarded meeting" not in context["text"] and kept
