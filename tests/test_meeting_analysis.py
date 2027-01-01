"""User-requested backlog and automatic post-call notes use the same safe writer."""

import json
import threading
import time
from pathlib import Path

import pytest
from test_dashboard import TOKEN, _send_json
from test_note_integrity import _local_writer, _note, _plain_meeting, _wait_for_write_up
from test_service import FakeCloudProvider, _live_meeting, service

from talkies import notefile
from talkies.dashboard import _DashboardContext, start_dashboard
from talkies.llm import ProviderError
from talkies.wall import Walled


def _wait(s):
    for _ in range(300):
        state = s.analysis.status()
        if not state["running"]:
            return state
        time.sleep(0.02)
    raise AssertionError(s.analysis.status())


def _call(s, action, **rest):
    return s.handle({"command": "analyze_meetings", "action": action, **rest})


def _meta(s, key):
    return json.loads(s.store.get(key)["metadata_json"])


def _start(s, **rest):
    check = _call(s, "preview")
    assert check["ok"] and check["count"] > 0
    reply = _call(s, "start", token=check["token"], **rest)
    assert reply["ok"] and reply["meeting_analysis"]["running"]
    return check


def test_default_live_analysis_after_speakers_does_not_forward(tmp_path, monkeypatch):
    s = _live_meeting(tmp_path, monkeypatch)
    assert s.config.behavior.auto_analyze_meetings is True
    _local_writer(monkeypatch, "# New release\n\n## Decisions\n- Ship Friday")
    sent = []
    monkeypatch.setattr(s, "_auto_send", sent.append)
    s._separating.add(1)
    saved = s.handle({"command": "stop"})
    key = saved["transcript_id"]
    assert s.analysis.status()["running"]
    assert not _meta(s, key).get("summary")
    s._separating.clear()
    assert _wait(s)["done"] == 1
    assert "New release" in _note(s, key)
    assert not notefile.summary_is_stale(s.store.get(key))
    assert not sent


def test_preview_and_start_via_dashboard_use_only_snapshot_and_keep_notes(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    s.config.behavior.auto_analyze_meetings = False
    _local_writer(monkeypatch, "# Release strategy\n\n## Summary\nDone.")
    sent = []
    monkeypatch.setattr(s, "_auto_send", sent.append)
    chosen = _plain_meeting(s)
    s.store.update_metadata(chosen, {"notes": "my notes", "title": "My preferred title"})
    existing = _plain_meeting(s)
    s.store.update_metadata(existing, {"summary": "keep"})
    for meta in ({"private": True}, {"corrected": True}):
        s.store.update_metadata(_plain_meeting(s), meta)
    for mode, status, text in [
        ("meeting", "failed", "failed"),
        ("meeting", "cancelled", "cancelled"),
        ("note", "saved", "voice note"),
        ("dictation", "pasted", "dictation"),
        ("meeting", "saved", " \n\t"),
    ]:
        s.store.save(
            mode=mode, status=status, text=text, metadata={}, audio_path=None, note_path=None
        )
    handle = start_dashboard(s, port=0, token=TOKEN)
    try:
        url = f"{handle.url}api/meetings/analyze"
        check = _send_json(url, "POST", {"action": "preview"})
        assert check["count"] == 1 and not check["model"]["cloud"]
        later = _plain_meeting(s)
        assert not _meta(s, chosen).get("summary")
        assert _send_json(url, "POST", {"action": "start", "token": check["token"]})["ok"]
        assert _wait(s)["done"] == 1
        assert not _call(s, "start", token=check["token"])["ok"]
        assert not _meta(s, later).get("summary")
        result = _meta(s, chosen)
        assert result["summary"].startswith("# Release strategy")
        assert result["notes"] == "my notes" and result["title"] == "My preferred title"
        assert _meta(s, existing)["summary"] == "keep"
        assert not sent
        assert _call(s, "preview")["count"] == 1
    finally:
        handle.shutdown()


def test_toggling_off_before_separation_finishes_skips_waiting_job(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch)
    key = _plain_meeting(s)
    s._separating.add(key)
    s._auto_analyze_meeting(key)
    s.set_option("auto_analyze_meetings", False)
    s._separating.clear()
    assert _wait(s)["skipped"] == 1
    s._auto_analyze_meeting(key)
    assert not s.analysis.status()["running"]
    assert not _meta(s, key).get("summary")
    _start(s)
    assert _wait(s)["done"] == 1


def test_cloud_needs_current_preview_and_confirmation_and_never_automatic(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    s.config.behavior.notes_provider = "claude-cli"
    writer = FakeCloudProvider()
    monkeypatch.setattr(s, "_notes_provider", lambda: writer)
    s._auto_analyze_meeting(key)
    assert _wait(s)["total"] == 0
    check = _call(s, "preview")
    for consent in (None, "yes", 1, False):
        assert not _call(s, "start", token=check["token"], consent=consent)["ok"]
    s.config.behavior.notes_provider_model = "another"
    assert not _call(s, "start", token=check["token"], consent=True)["ok"]
    assert not writer.prompts
    _start(s, consent=True)
    assert _wait(s)["done"] == 1 and len(writer.prompts) == 1


@pytest.mark.parametrize("change", ["private", "cancelled", "summary", "edit", "file"])
def test_no_overwrite_or_new_data_after_concurrent_change(tmp_path, monkeypatch, change):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    entered, release = threading.Event(), threading.Event()
    _local_writer(monkeypatch)

    def write(*a, **kw):
        entered.set()
        assert release.wait(4)
        return "generated text"

    monkeypatch.setattr("talkies.llm.local.chat", write)
    _start(s)
    try:
        assert entered.wait(2)
        if change == "cancelled":
            s.store.set_status(key, "cancelled")
        elif change == "edit":
            s.store.update_metadata(key, {"notes": "new content"})
        elif change == "file":
            notefile.update(Path(s.store.get(key)["note_path"]), summary="handwritten")
        else:
            s.store.update_metadata(key, {change: True if change == "private" else "handwritten"})
    finally:
        release.set()
    assert _wait(s)["skipped"] == 1
    assert not s._writing_up
    assert "generated text" not in _note(s, key)
    assert _meta(s, key).get("summary") == ("handwritten" if change == "summary" else None)
    if change == "file":
        assert "handwritten" in _note(s, key)


def test_stop_remaining_finishes_just_one_and_can_resume(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    for _ in range(3):
        _plain_meeting(s)
    _local_writer(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def write(*a, **kw):
        entered.set()
        assert release.wait(4)
        return "finished"

    monkeypatch.setattr("talkies.llm.local.chat", write)
    _start(s)
    try:
        assert entered.wait(2)
        assert _call(s, "stop")["meeting_analysis"]["stopping"]
    finally:
        release.set()
    state = _wait(s)
    assert (state["done"], state["skipped"], state["total"]) == (1, 2, 3)
    assert _start(s)["count"] == 2
    assert _wait(s)["done"] == 2
    assert _call(s, "preview")["count"] == 0


def test_failed_one_does_not_hide_reason_or_block_another(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _plain_meeting(s, "First meeting")
    _plain_meeting(s, "Second meeting")
    _local_writer(monkeypatch)

    def writer(model, system, prompt, **kw):
        if "Second meeting" in prompt:
            raise ProviderError("Local model file is missing")
        return "summary"

    monkeypatch.setattr("talkies.llm.local.chat", writer)
    _start(s)
    status = _wait(s)
    assert status["failed"] == status["done"] == 1
    assert "file is missing" in status["error"]
    assert not s._writing_up


def test_no_model_no_consent_and_no_manual_write_blocked(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    monkeypatch.setattr(s, "_notes_provider", lambda: None)
    s._auto_analyze_meeting(key)
    assert "Set up" in _wait(s)["error"]
    assert not s._writing_up
    response = _call(s, "preview")
    assert response["count"] == 1 and not response["model"]
    assert not _call(s, "start", token=response["token"])["ok"]


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_title_the_model_made_never_files_a_meeting_with_a_client(tmp_path, monkeypatch, by_hand):
    s = service(tmp_path, monkeypatch)
    s.store.create_folder("Atlas", "Atlas")
    _local_writer(monkeypatch, "# Borealis pricing compared with Atlas\n\n## Summary\nIt is 40.")
    key = _plain_meeting(s, "Them: Borealis will charge 40.")
    if by_hand:
        assert s.write_up_meeting(transcript_id=key)["ok"]
        _wait_for_write_up(s)
    else:
        s._auto_analyze_meeting(key)
        assert _wait(s)["done"] == 1
    assert _meta(s, key)["title"].startswith("Borealis pricing")
    assert s.store.get(key)["folder_id"] is None
    assert not Walled(s.store.database, ["Atlas"]).search(include_private=False)
    _DashboardContext.from_target(s).set_title(key, "Atlas call")
    assert s.store.get(key)["folder_id"] is not None


def test_a_reply_cut_short_is_not_saved_as_the_notes(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch)

    def cut(*a, finish_reasons, **kw):
        finish_reasons.append("length")
        return "# Vendor payment plan\n\n## Summary\nWe agreed not to"

    monkeypatch.setattr("talkies.llm.local.chat", cut)
    key = _plain_meeting(s)
    s._auto_analyze_meeting(key)
    state = _wait(s)
    assert state["failed"] == 1 and "cut short" in state["error"]
    assert not _meta(s, key).get("summary") and not _meta(s, key).get("title")
    assert [number for number, _ in s.store.meetings_without_notes()] == [key]
