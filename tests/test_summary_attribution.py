"""A write-up belongs to the speaker attribution its writer received."""

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_note_integrity import _local_writer, _note, _voiced_meeting, _wait_for_write_up
from test_service import service

from talkies import brief, meeting_recall, notefile
from talkies.dashboard import _DashboardContext


@pytest.mark.parametrize("legacy", [False, "untracked", "text-only"])
def test_renaming_a_speaker_marks_the_existing_write_up_stale(tmp_path, monkeypatch, legacy):
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    if legacy:
        metadata = {"summary": "- Them: approve the transfer"}
        if legacy == "text-only":
            metadata["summary_basis"] = notefile.fingerprint(instance.store.get(meeting)["text"])
        instance.store.update_metadata(meeting, metadata)
    else:
        _local_writer(monkeypatch)
        instance.write_up_meeting(transcript_id=meeting)
        _wait_for_write_up(instance)
    assert not notefile.summary_is_stale(instance.store.get(meeting))
    instance._name_voice("them", "Priya", meeting)
    assert notefile.summary_is_stale(instance.store.get(meeting))
    assert _DashboardContext.from_target(instance).get(meeting)["summary_stale"]
    assert notefile.STALE_LINE in _note(instance, meeting)
    _local_writer(monkeypatch)
    instance.write_up_meeting(transcript_id=meeting)
    _wait_for_write_up(instance)
    assert not notefile.summary_is_stale(instance.store.get(meeting))
    assert not _DashboardContext.from_target(instance).get(meeting)["summary_stale"]


def test_speaker_changes_during_generation_do_not_relabel_the_write_up_as_current(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    gate = threading.Event()
    _local_writer(monkeypatch, gate=gate)
    instance.write_up_meeting(transcript_id=meeting)
    try:
        instance._name_voice("them", "Priya", meeting)
    finally:
        gate.set()
    _wait_for_write_up(instance)
    assert notefile.summary_is_stale(instance.store.get(meeting))
    assert "Priya: Yes" in _note(instance, meeting)


def test_what_an_old_write_up_says_is_shown_as_out_of_date():
    """One name corrected took a meeting's to-dos off Home and To-dos without a word, and Home
    said that it had no notes. They stay, and say that they are from before."""

    now = datetime.now().astimezone()
    row = {
        "id": 1,
        "mode": "meeting",
        "text": "The corrected transcript",
        "status": "saved",
        "created_at": now.isoformat(),
        "metadata_json": json.dumps(
            {
                "summary": "## Decisions\n- Ship Friday\n\n## Action items\n- [ ] You: ship Friday",
                "summary_basis": notefile.fingerprint("The old transcript"),
            }
        ),
    }
    (item,) = meeting_recall.todos([row], since=now - timedelta(days=1))
    assert item["say"] == "Ship Friday" and item["stale"]
    recall = meeting_recall.recall([row], now=now)
    assert [one["stale"] for one in recall["actions"] + recall["decisions"]] == [True, True]
    assert recall["meetings"] == recall["written"] == 1
    (ended,) = meeting_recall.ended([row], now=now)
    assert ended["written"] and ended["stale"]
    metadata = json.loads(row["metadata_json"])
    metadata["calendar"] = {"uid": "weekly"}
    row["metadata_json"] = json.dumps(metadata)
    found = brief.build({"uid": "weekly"}, [row])
    assert found["actions"] and found["decisions"]
    assert found["meetings"][0]["written"] and found["meetings"][0]["stale"]


def test_late_speaker_separation_invalidates_old_action_owners(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    segments = json.loads(instance.store.get(meeting)["metadata_json"])["segments"]
    segments = [
        segments[0],
        {**segments[1], "end": 3.0, "text": "Yes,"},
        {**segments[1], "start": 3.0, "text": "approve it."},
    ]
    instance.store.update_metadata(
        meeting, {"summary": "- Them: approve the transfer", "segments": segments}
    )
    result = {
        "turns": [[2.0, 3.0, 1], [3.0, 4.0, 2]],
        "voices": {
            "1": {"seconds": 1.0, "embedding": [1.0, 0.0]},
            "2": {"seconds": 1.0, "embedding": [0.0, 1.0]},
        },
    }
    assert instance._label_voices(meeting, result, None, None, time.perf_counter())["ok"]
    assert notefile.summary_is_stale(instance.store.get(meeting))
    assert notefile.STALE_LINE in _note(instance, meeting)


def test_only_changes_to_the_writer_inputs_invalidate_a_new_summary():
    metadata = {
        "summary": "Priya approved it",
        "segments": [{"start": 0, "end": 2, "text": "Approved", "voice": "them-1"}],
        "voices": {"them-1": {"name": "Priya", "embedding": [1, 0]}},
    }
    row = {"text": "Approved", "mode": "meeting"}
    metadata["summary_basis"] = notefile.summary_fingerprint(row, metadata)
    metadata["voices"]["them-1"]["embedding"] = [0, 1]
    metadata["voice_hints"] = {"them-1": "Ana"}
    assert not notefile.summary_is_stale(row, metadata)
    metadata["voices"]["them-1"]["name"] = "Ana"
    assert notefile.summary_is_stale(row, metadata)
    row["edited_at"] = "now"
    metadata["summary_basis"] = notefile.summary_fingerprint(row, metadata)
    metadata["voices"]["them-1"]["name"] = "Bo"
    assert not notefile.summary_is_stale(row, metadata)
    metadata["notes"] = "The approval was withdrawn"
    assert notefile.summary_is_stale(row, metadata)


@pytest.mark.parametrize("change", ["append", "replace"])
@pytest.mark.parametrize("basis", ["new", "untracked", "text-only", "stale"])
def test_notes_changes_refresh_the_summary_warning_without_losing_personal_sections(
    tmp_path, monkeypatch, change, basis
):
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    _local_writer(monkeypatch)
    instance.write_up_meeting(transcript_id=meeting)
    _wait_for_write_up(instance)
    if basis != "new":
        old = {
            "untracked": None,
            "text-only": notefile.fingerprint(instance.store.get(meeting)["text"]),
            "stale": notefile.fingerprint("An older transcript"),
        }[basis]
        instance.store.update_metadata(meeting, {"summary_basis": old})
    path = Path(instance.store.get(meeting)["note_path"])
    personal = "Keep this paragraph from my editor."
    follow_up = "## Follow-up\n\nKeep this section too.\n"
    path.write_text(path.read_text() + f"\n## My notes\n\n{personal}\n\n{follow_up}")
    added = "The approval was withdrawn."
    if change == "append":
        assert instance.add_meeting_note(meeting, added).get("note_error") is None
    else:
        assert instance.handle(
            {"command": "write_my_notes", "id": meeting, "text": added, "was": ""}
        )["ok"]
    assert notefile.summary_is_stale(instance.store.get(meeting))
    assert _DashboardContext.from_target(instance).get(meeting)["summary_stale"]
    note = path.read_text()
    assert notefile.STALE_LINE in note
    assert personal in note and follow_up in note
    # Replacement preserves a My notes section edited outside Talkies.
    assert (added in note) == (change == "append")
    assert "You: Shall we approve it?" in note
    assert instance.handle({"command": "write_my_notes", "id": meeting, "text": "", "was": added})[
        "ok"
    ]
    assert notefile.summary_is_stale(instance.store.get(meeting)) == (basis == "stale")
    note = path.read_text()
    assert (notefile.STALE_LINE in note) == (basis == "stale")
    if basis == "stale":
        assert json.loads(instance.store.get(meeting)["metadata_json"])["summary_basis"] == old
    assert personal in note and follow_up in note


@pytest.mark.parametrize("basis", ["text-only", "new"])
def test_home_tells_a_current_write_up_from_an_old_one(tmp_path, monkeypatch, basis):
    """Home's rows come without what was said, by which a write-up is told to be current: every
    one looked old."""

    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    written = "## Decisions\n- Launch in March\n\n## Action items\n- [ ] You: send the contract"
    instance.store.update_metadata(meeting, {"summary": written})
    row = instance.store.get(meeting)
    made_from = (
        notefile.summary_fingerprint(row) if basis == "new" else notefile.fingerprint(row["text"])
    )
    instance.store.update_metadata(meeting, {"summary_basis": made_from})

    def shown():
        todos = instance.handle({"command": "home_todos"})["items"]
        home = instance.handle({"command": "home_recall"})
        return [
            (one.get("say") or one["text"], "stale" in one) for one in todos + home["decisions"]
        ]

    assert shown() == [("Send the contract", False), ("Launch in March", False)]
    instance._name_voice("them", "Priya", meeting)
    assert notefile.summary_is_stale(instance.store.get(meeting))
    assert shown() == [("Send the contract", True), ("Launch in March", True)]
    (listed,) = instance.store.written_since(None)
    assert listed["summary_stale"] and not {"text", "whole"} & set(listed)


@pytest.mark.parametrize("how", ["typed", "added by an assistant"])
def test_a_note_leaves_the_summary_as_the_user_changed_it(tmp_path, monkeypatch, how):
    """Only the line that says it is out of date goes in, and out again."""

    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    _local_writer(monkeypatch)
    instance.write_up_meeting(transcript_id=meeting)
    _wait_for_write_up(instance)
    path = Path(instance.store.get(meeting)["note_path"])
    mine = path.read_text().replace("- Transfer approved", "- Transfer approved\n- Priya signs it")
    path.write_text(mine)
    if how == "typed":
        write = {"command": "write_my_notes", "id": meeting, "text": "Call the bank", "was": ""}
        assert instance.handle(write)["ok"]
    else:
        instance.add_meeting_note(meeting, "Call the bank")
    note = path.read_text()
    assert f"{notefile.STALE_LINE}\n\n- Transfer approved\n- Priya signs it\n" in note
    assert "## My notes\n\nCall the bank" in note
    write = {"command": "write_my_notes", "id": meeting, "text": "", "was": "Call the bank"}
    assert instance.handle(write)["ok"]
    assert path.read_text() == mine
    path.write_text(mine.replace("## Summary", "## What we said"))
    instance.add_meeting_note(meeting, "Call them")
    assert "## Summary" not in path.read_text()  # taken out in the editor, it stays out


@pytest.mark.parametrize("basis", ["untracked", "text-only", "new"])
@pytest.mark.parametrize("change", ["notes", "correction", "write-up"])
def test_undo_leaves_a_write_up_out_of_date_when_a_speaker_was_named_since(
    tmp_path, monkeypatch, change, basis
):
    """By an assistant or in the terminal, or the voices were told apart meanwhile: naming one in
    the window is a step of Undo's own."""

    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    meeting = _voiced_meeting(instance)
    instance.store.update_metadata(meeting, {"summary": "- Them: approve the transfer"})
    row = instance.store.get(meeting)
    if basis != "untracked":
        made = notefile.fingerprint(row["text"])
        made = notefile.summary_fingerprint(row) if basis == "new" else made
        instance.store.update_metadata(meeting, {"summary_basis": made})
    if change == "notes":
        write = {"command": "write_my_notes", "id": meeting, "text": "Call the bank", "was": ""}
        key = instance.handle(write)["undo"]
    elif change == "correction":
        key = context.update_text(meeting, "Shall we approve this? Yes, approve it.")["undo"]
    else:
        _local_writer(monkeypatch)
        instance.write_up_meeting(transcript_id=meeting)
        _wait_for_write_up(instance)
        key = instance.rewritten.pop(meeting)
    instance._name_voice("them", "Priya", meeting)
    back = context.take_back(key)
    assert back["metadata"]["summary"] == "- Them: approve the transfer"
    assert back["summary_stale"] and notefile.STALE_LINE in _note(instance, meeting)
    instance._name_voice("them-1", "", meeting)
    assert not context.get(meeting)["summary_stale"]  # as it was when the notes were written


@pytest.mark.parametrize("basis", [None, "text-only"])
def test_notes_can_be_taken_back_after_a_new_write_up(tmp_path, monkeypatch, basis):
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    kept = basis and notefile.fingerprint(instance.store.get(meeting)["text"])
    instance.store.update_metadata(meeting, {"summary": "- Old", "summary_basis": kept})
    write = {"command": "write_my_notes", "id": meeting, "text": "Call the bank", "was": ""}
    key = instance.handle(write)["undo"]
    _local_writer(monkeypatch)
    instance.write_up_meeting(transcript_id=meeting)
    _wait_for_write_up(instance)
    back = _DashboardContext.from_target(instance).take_back(key)
    assert not back["metadata"].get("notes") and back["metadata"]["summary"] != "- Old"
    assert back["summary_stale"]  # it was made with them


def test_one_sentence_says_everywhere_why_a_write_up_is_out_of_date(tmp_path, monkeypatch):
    """A line added to the notes was called a corrected transcript."""

    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    _local_writer(monkeypatch)
    instance.write_up_meeting(transcript_id=meeting)
    _wait_for_write_up(instance)
    page = {"command": "collection", "action": "preview", "ids": [meeting], "title": "Acme"}
    assert instance.handle(page)["ok"]
    instance.add_meeting_note(meeting, "Call the bank")
    why = "written before the transcript, a name or the notes changed"
    assert why in _note(instance, meeting)
    assert why in instance._summary_as_kept(instance.store.get(meeting))
    assert why in instance.handle(page)["error"]
    scripts = Path(notefile.__file__).parent / "web/js"
    assert f'OUT_OF_DATE = "{notefile.STALE_SUMMARY}"' in (scripts / "format.js").read_text()
    for name in ("history.js", "meeting.js", "share.js"):
        assert "${OUT_OF_DATE}" in (scripts / name).read_text()


@pytest.mark.parametrize("stale", [True, False])
def test_the_line_of_an_earlier_version_makes_way(stale):
    body = "- Transfer approved\n\n## Transcript\n\nYes\n"
    before = "> Summary written before the transcript was corrected. "
    before += "Write it up again in Talkies to bring it up to date."
    note = notefile.with_stale_line(f"# Meeting\n\n## Summary\n\n{before}\n\n{body}", stale)
    line = f"{notefile.STALE_LINE}\n\n" if stale else ""
    assert note == f"# Meeting\n\n## Summary\n\n{line}{body}"
