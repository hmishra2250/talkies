"""User-requested backlog and automatic post-call notes use the same safe writer."""

import json
import threading
import time
import wave
from pathlib import Path

import pytest
from test_dashboard import TOKEN, _send_json
from test_note_integrity import _local_writer, _note, _plain_meeting, _wait_for_write_up
from test_service import FakeCloudProvider, _live_meeting, service

from talkies import notefile
from talkies.dashboard import _DashboardContext, start_dashboard
from talkies.llm import ProviderError
from talkies.wall import Walled
from talkies.writeup import LocalModel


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
    s.store.update_metadata(_plain_meeting(s), {"corrected": True})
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


def test_never_send_in_the_middle_of_a_batch_stops_it_and_says_so(tmp_path, monkeypatch):
    """The window said "Check your meeting notes model" to somebody whose switch had worked."""

    from talkies import outbound

    s = service(tmp_path, monkeypatch)
    for _ in range(3):
        _plain_meeting(s)
    s.config.behavior.notes_provider = "claude-cli"
    provider = FakeCloudProvider()
    monkeypatch.setattr(s, "_notes_provider", lambda: provider)
    check = _call(s, "preview")
    assert check["count"] == 3
    monkeypatch.setattr(outbound, "never", lambda: True)
    assert _call(s, "start", token=check["token"], consent=True)["ok"]
    state = _wait(s)
    assert not provider.prompts
    assert (state["failed"], state["skipped"], state["done"]) == (0, 3, 0)
    assert "Never send anything" in state["error"]


@pytest.mark.parametrize("change", ["cancelled", "summary", "edit", "file"])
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
            s.store.update_metadata(key, {change: "handwritten"})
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


def test_a_private_meeting_gets_its_notes_from_a_model_on_this_computer(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(s, "_auto_send", sent.append)
    monkeypatch.setattr(s, "send_to", lambda *a, **kw: sent.append(a))
    _local_writer(monkeypatch, "# Severance terms\n\n## Summary\nAgreed.")
    key = _plain_meeting(s)
    s.store.update_metadata(key, {"private": True})
    s._auto_analyze_meeting(key)
    assert _wait(s)["done"] == 1
    after = _meta(s, key)
    assert after["summary"].startswith("# Severance terms")
    assert after["private"] is True and not after.get("title") and not sent
    other = _plain_meeting(s)
    s.store.update_metadata(other, {"private": True})
    assert _start(s)["count"] == 1
    assert _wait(s)["done"] == 1 and _meta(s, other)["private"] is True and not sent


def test_a_private_meeting_is_never_given_to_a_cloud_model(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    writer = FakeCloudProvider()
    monkeypatch.setattr(s, "_notes_provider", lambda: writer)
    key = _plain_meeting(s)
    s.store.update_metadata(key, {"private": True})
    # A writer that turns out to be a cloud one, whatever the setting says.
    s._auto_analyze_meeting(key)
    assert _wait(s)["failed"] == 1
    s.config.behavior.notes_provider = "claude-cli"
    s._auto_analyze_meeting(key)
    assert _call(s, "preview")["count"] == 0
    open_one = _plain_meeting(s)
    _start(s, consent=True)
    assert _wait(s)["done"] == 1 and len(writer.prompts) == 1
    assert _meta(s, open_one).get("summary") and not _meta(s, key).get("summary")


def test_made_private_during_a_cloud_batch_it_is_left_out(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    s.config.behavior.notes_provider = "claude-cli"
    writer = FakeCloudProvider()
    monkeypatch.setattr(s, "_notes_provider", lambda: writer)
    key = _plain_meeting(s)
    check = _call(s, "preview")
    s.store.update_metadata(key, {"private": True})
    assert _call(s, "start", token=check["token"], consent=True)["ok"]
    assert _wait(s)["skipped"] == 1
    assert not writer.prompts and not _meta(s, key).get("summary")


def _until(what):
    for _ in range(300):
        if what():
            return
        time.sleep(0.02)
    raise AssertionError("it never happened")


def _long_meeting(s):
    return _plain_meeting(s, "\n".join(f"Them: word word word word {n}" for n in range(3000)))


@pytest.mark.parametrize("then", ["go on", "stop", "turn off", "correct", "by hand"])
def test_notes_give_way_between_parts_to_what_is_recorded(tmp_path, monkeypatch, then):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch)
    asked, was_free = [], []

    def write(*a, **kw):
        asked.append(1)
        was_free.append(s._model_idle())
        if len(asked) == 1:
            s._retrying.add(999)  # the speech model is in use, as while recording
        return "# Plan for release\n\n## Summary\nDone."

    monkeypatch.setattr("talkies.llm.local.chat", write)
    key = _long_meeting(s)
    s._auto_analyze_meeting(key)
    _until(lambda: asked and key not in s._writing_up)
    time.sleep(0.3)
    assert len(asked) == 1 and s.analysis.status()["running"]
    if then == "stop":
        _call(s, "stop")
        state = _wait(s)
    elif then == "turn off":
        s.set_option("auto_analyze_meetings", False)
        state = _wait(s)
    else:
        if then == "correct":
            s.store.update_metadata(key, {"notes": "It was Thursday"})
        elif then == "by hand":
            s.store.update_metadata(key, {"summary": "Mine"})
        s._retrying.clear()
        state = _wait(s)
    assert not s._writing_up
    if then == "go on":
        assert state["done"] == 1 and len(asked) > 2 and all(was_free)
        assert _meta(s, key)["summary"].startswith("# Plan for release")
    else:
        assert state["skipped"] == 1 and len(asked) == 1
        assert _meta(s, key).get("summary") == ("Mine" if then == "by hand" else None)


def test_notes_written_by_hand_during_the_wait_keep_their_place(tmp_path, monkeypatch):
    """The automatic run lets go of the meeting, and must not let go of it for the other one."""

    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch)
    asked, entered, release = [], threading.Event(), threading.Event()

    def write(*a, **kw):
        asked.append(1)
        if len(asked) == 1:
            s._retrying.add(999)
        else:
            entered.set()
            assert release.wait(4)
        return "# Plan for release\n\n## Summary\nDone."

    monkeypatch.setattr("talkies.llm.local.chat", write)
    key = _long_meeting(s)
    s._auto_analyze_meeting(key)
    _until(lambda: asked and key not in s._writing_up)
    try:
        assert s.write_up_meeting(transcript_id=key)["ok"]
        assert entered.wait(2)
        s._retrying.clear()
        assert _wait(s)["skipped"] == 1
        assert key in s._writing_up
    finally:
        release.set()
    _wait_for_write_up(s)
    assert _meta(s, key)["summary"].startswith("# Plan for release")


def test_a_meeting_saved_while_stop_is_finishing_still_gets_its_notes(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    old = [_plain_meeting(s) for _ in range(2)]
    _local_writer(monkeypatch)
    entered, release, stopping = threading.Event(), threading.Event(), []

    def write(*a, **kw):
        stopping.append(s.analysis.status()["stopping"])
        entered.set()
        assert release.wait(4)
        return "finished"

    monkeypatch.setattr("talkies.llm.local.chat", write)
    _start(s)
    try:
        assert entered.wait(2)
        assert _call(s, "stop")["meeting_analysis"]["stopping"]
        new = _plain_meeting(s)
        s._auto_analyze_meeting(new)
    finally:
        release.set()
    state = _wait(s)
    assert (state["done"], state["skipped"], state["total"]) == (2, 1, 3)
    assert stopping == [False, False]  # not "Stopping" over the new one
    assert _meta(s, new)["summary"] == "finished"
    assert sum(bool(_meta(s, key).get("summary")) for key in old) == 1


def _call_in_two_parts(s, monkeypatch, first_done):
    s.config.behavior.meeting_detection = "notify"
    _local_writer(monkeypatch)
    prompts = []

    def write(model, system, prompt, **kw):
        prompts.append(prompt)
        whole = "first half" in prompt and "second half" in prompt
        name = "Whole release call" if whole else "Opening of the call"
        return f"# {name}\n\n## Decisions\n- Ship on {'Monday' if whole else 'Friday'}"

    monkeypatch.setattr("talkies.llm.local.chat", write)
    first = _plain_meeting(s, "Them: the first half, we ship on Friday")
    if first_done:
        s._auto_analyze_meeting(first)
        assert _wait(s)["done"] == 1
        assert _meta(s, first)["title"] == "Opening of the call"
    second = _plain_meeting(s, "Them: the second half, no, we ship on Monday")
    s.calls.joins.append((first, second))
    return first, second, prompts


@pytest.mark.parametrize("first_done", [True, False])
def test_a_call_in_two_parts_gets_one_write_up_of_the_whole(tmp_path, monkeypatch, first_done):
    s = service(tmp_path, monkeypatch)
    first, second, prompts = _call_in_two_parts(s, monkeypatch, first_done)
    if not first_done:
        s._auto_analyze_meeting(first)
    s._auto_analyze_meeting(second)
    time.sleep(0.5)
    assert len(prompts) == first_done  # the parts wait to be joined
    s.calls.join_waiting()
    assert _wait(s)["failed"] == 0
    assert s.store.get(second) is None and len(prompts) == first_done + 1
    after = _meta(s, first)
    assert after["summary"] == "# Whole release call\n\n## Decisions\n- Ship on Monday"
    assert after["title"] == "Whole release call" and after["summary_partial"] is False
    assert _note(s, first).startswith("# Whole release call · ")
    assert "Friday" not in _note(s, first).split("## Transcript")[0]
    assert not s.store.meetings_without_notes()


@pytest.mark.parametrize("second_done", [True, False])
def test_parts_joined_by_hand_get_one_write_up_of_the_whole(tmp_path, monkeypatch, second_done):
    """Their notes stayed those of the first part, or one after the other."""

    s = service(tmp_path, monkeypatch)
    first, second, prompts = _call_in_two_parts(s, monkeypatch, True)
    s.calls.joins.clear()  # Talkies isn't sure they are one call: it offers to join them
    if second_done:
        s._auto_analyze_meeting(second)
        assert _wait(s)["done"] == 1
    else:
        monkeypatch.setattr(s, "_model_idle", lambda: False)  # its notes still wait
        s._auto_analyze_meeting(second)
    s.calls.join(first, second)
    monkeypatch.setattr(s, "_model_idle", lambda: True)
    assert _wait(s)["failed"] == 0
    assert len(prompts) == 2 + second_done
    after = _meta(s, first)
    assert after["summary"] == "# Whole release call\n\n## Decisions\n- Ship on Monday"
    assert after["title"] == "Whole release call" and after["summary_partial"] is False


@pytest.mark.parametrize("by_hand", [True, False])
@pytest.mark.parametrize("touch", ["corrected", "ticked", "text", "title", "no model"])
def test_notes_on_a_part_that_somebody_worked_on_stay(tmp_path, monkeypatch, touch, by_hand):
    s = service(tmp_path, monkeypatch)
    first, second, prompts = _call_in_two_parts(s, monkeypatch, True)
    s.store.update_metadata(
        first,
        {
            "corrected": {"corrected": True},
            "ticked": {"ticked": {"Ship on Friday": "2027-01-01"}},
            "text": {"summary": "# My own notes"},
            "title": {"title": "Atlas weekly"},
            "no model": {},
        }[touch],
    )
    if touch == "no model":
        monkeypatch.setattr(s, "_notes_provider", lambda: None)
    if by_hand:
        s.calls.joins.clear()
        s.calls.join(first, second)
    else:
        s.calls.join_waiting()
    _wait(s)
    after = _meta(s, first)
    if touch == "title":  # the name is the user's, the notes weren't
        assert after["title"] == "Atlas weekly" and "Monday" in after["summary"]
        return
    assert len(prompts) == 1 and after["summary_partial"] is True
    assert ("My own notes" if touch == "text" else "Ship on Friday") in after["summary"]


def test_parts_left_apart_are_written_up_each(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    first, second, prompts = _call_in_two_parts(s, monkeypatch, True)
    s._auto_analyze_meeting(second)
    s.store.update_text(second, "Them: corrected by hand")
    s.calls.join_waiting()
    assert _wait(s)["done"] == 1 and len(prompts) == 2
    assert _meta(s, second).get("summary") and "Friday" in _meta(s, first)["summary"]


def test_notes_are_not_written_unasked_by_a_model_nobody_chose(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch, "# Vendor payments\n\n## Summary\nPaid.")
    found = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen2.5-coder:1.5b")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: found)
    key = _plain_meeting(s)
    s._auto_analyze_meeting(key)
    state = _wait(s)
    assert state["skipped"] == 1 and "qwen2.5-coder:1.5b" in state["error"]
    assert not _meta(s, key).get("summary")
    s.config.behavior.notes_model = "qwen2.5-coder:1.5b"  # the user's choice
    s._auto_analyze_meeting(key)
    assert _wait(s)["done"] == 1


def test_a_meeting_saved_by_try_again_gets_its_notes(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch, "# Release plan\n\n## Summary\nDone.")
    sound = tmp_path / "kept.wav"
    with wave.open(str(sound), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(b"\x00\x01" * 16000)
    monkeypatch.setattr(
        "talkies.daemon._transcribe_again", lambda *a, **kw: ("we ship on friday", {})
    )
    key = s.store.save(
        mode="meeting", status="failed", text="", metadata={}, audio_path=sound, note_path=None
    )
    assert s.retry_transcript(key)["ok"]
    assert _wait(s)["done"] == 1
    assert _meta(s, key)["summary"].startswith("# Release plan")
    s.retry_transcript(key)  # a saved one, transcribed again, is not queued
    assert not s.analysis.status()["running"]
