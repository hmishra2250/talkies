"""The text a new transcription replaces is kept beside it and can be put back; one the user
corrected is replaced only when they say so (earlier_text.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_retry_turns import saved
from test_service import service

from talkies import earlier_text
from talkies.again import SAME_WORDS
from talkies.store import as_imported


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch) -> Any:
    return service(tmp_path, monkeypatch)


def hears(instance: Any, words: str, **metadata: Any) -> None:
    instance.transcriber.transcribe = lambda _path: (words, {"model": "new", **metadata})


def ask(instance: Any, command: str, key: int, **request: Any) -> dict[str, Any]:
    return instance.handle({"command": command, "transcript_id": key, **request})


def again(instance: Any, key: int, words: str, **request: Any) -> dict[str, Any]:
    hears(instance, words)
    answer = ask(instance, "retry_transcript", key, **request)
    assert answer["ok"], answer
    return answer


def put_back(instance: Any, key: int, **request: Any) -> dict[str, Any]:
    return ask(instance, "put_back_transcript", key, **request)


def meta(instance: Any, key: int) -> dict[str, Any]:
    return json.loads(instance.store.get(key)["metadata_json"])


@pytest.fixture
def one(talkies, tmp_path: Path) -> int:
    return saved(
        talkies,
        tmp_path,
        seconds=2,
        text="First text.",
        raw_text="first text",
        status="pasted",
        metadata={"model": "old", "title": "Mine", "timing": {"total": 1.0}, "submitted": True},
    )


def test_the_text_before_is_put_back_and_the_new_one_after_that(talkies, one) -> None:
    first = talkies.store.get(one)
    again(talkies, one, "Second text.")
    second = talkies.store.get(one)
    assert second["text"] == "Second text." and second["status"] == "pasted"
    now = meta(talkies, one)
    assert now["model"] == "new" and "timing" not in now
    assert now["title"] == "Mine" and now["submitted"] is True

    talkies.store.update_metadata(one, {"title": "Mine, later"})  # the item's, not the text's
    assert put_back(talkies, one)["text"] == "First text."
    row, back = talkies.store.get(one), meta(talkies, one)
    assert [row[k] for k in ("text", "raw_text", "status")] == [
        first[k] for k in ("text", "raw_text", "status")
    ]
    assert back["model"] == "old" and back["timing"] == {"total": 1.0}
    assert back["title"] == "Mine, later" and back["before"]["newer"] is True

    assert put_back(talkies, one)["text"] == "Second text."
    assert meta(talkies, one)["model"] == "new"
    assert "newer" not in meta(talkies, one)["before"]


def test_the_first_text_is_kept_however_often_it_is_tried(talkies, one) -> None:
    again(talkies, one, "Second text.")
    again(talkies, one, "Third text.")
    assert meta(talkies, one)["before"]["text"] == "First text."
    put_back(talkies, one)
    assert meta(talkies, one)["before"]["text"] == "Third text."
    again(talkies, one, "Fourth text.")  # and from there too
    assert meta(talkies, one)["before"]["text"] == "First text."


def test_the_same_words_again_change_nothing(talkies, one) -> None:
    again(talkies, one, "Second text.")
    row = talkies.store.get(one)
    answer = again(talkies, one, "Second text.")
    assert answer["unchanged"] == SAME_WORDS and talkies.store.get(one) == row


def test_a_corrected_text_is_replaced_only_when_the_user_says_so(talkies, one) -> None:
    again(talkies, one, "Second text.")
    talkies.correct_text(one, "Second, as I want it.")
    corrected = talkies.store.get(one)
    hears(talkies, "Third text.")
    refused = ask(talkies, "retry_transcript", one)
    assert refused == {"ok": False, "error": earlier_text.CORRECTED}
    assert put_back(talkies, one) == {"ok": False, "error": earlier_text.CORRECTED}
    assert talkies.store.get(one) == corrected

    again(talkies, one, "Third text.", replace_corrected=True)
    assert talkies.store.get(one)["edited_at"] is None
    # The corrected one is what is kept now, and put back it is a correction again.
    assert put_back(talkies, one)["text"] == "Second, as I want it."
    assert talkies.store.get(one)["edited_at"] == corrected["edited_at"]
    assert ask(talkies, "retry_transcript", one)["error"] == earlier_text.CORRECTED


def test_a_corrected_text_is_kept_when_the_one_put_back_over_it_is_replaced(talkies, one) -> None:
    """The text shown is then the first one, not a corrected one, so nobody is asked."""

    again(talkies, one, "Second text.")
    talkies.correct_text(one, "Second, as I want it.")
    edited_at = talkies.store.get(one)["edited_at"]
    assert put_back(talkies, one, replace_corrected=True)["text"] == "First text."
    again(talkies, one, "Third text.")
    before = meta(talkies, one)["before"]
    assert before["text"] == "Second, as I want it." and "newer" not in before
    again(talkies, one, "Fourth text.")
    assert put_back(talkies, one)["text"] == "Second, as I want it."
    assert talkies.store.get(one)["edited_at"] == edited_at


def test_a_dictation_edited_by_voice_counts_as_corrected(talkies, one) -> None:
    record = {"original": "First text.", "edits": ["change first to last"]}
    talkies.store.record_spoken_edit(one, "Last text.", record)
    hears(talkies, "Second text.")
    assert ask(talkies, "retry_transcript", one)["error"] == earlier_text.CORRECTED
    again(talkies, one, "Second text.", replace_corrected=True)
    assert "spoken_edit" not in meta(talkies, one)
    put_back(talkies, one)
    assert talkies.store.get(one)["text"] == "Last text."
    assert meta(talkies, one)["spoken_edit"] == record


def test_a_voice_notes_file_follows(talkies, tmp_path: Path) -> None:
    key = saved(talkies, tmp_path, seconds=2, mode="note", metadata={"notes": "typed by me"})
    again(talkies, key, "Buy oat milk.")
    note = Path(talkies.store.get(key)["note_path"])
    assert "Buy oat milk." in note.read_text()
    put_back(talkies, key)
    text = note.read_text()
    assert "As it was." in text and "Buy oat milk." not in text and "typed by me" in text


def test_a_meeting_asks_and_keeps_the_corrected_version(talkies, tmp_path: Path) -> None:
    key = saved(talkies, tmp_path, seconds=2, mode="meeting")
    talkies.correct_text(key, "As I corrected it.")
    hears(talkies, "What was said.")
    assert ask(talkies, "retry_transcript", key)["error"] == earlier_text.CORRECTED
    again(talkies, key, "What was said.", replace_corrected=True)
    assert meta(talkies, key)["before"]["text"] == "As I corrected it."
    assert put_back(talkies, key)["text"] == "As I corrected it."


def test_a_failed_recording_has_no_text_to_put_back(talkies, tmp_path: Path) -> None:
    key = saved(talkies, tmp_path, seconds=2, text="", status="failed")
    again(talkies, key, "Found after all.")
    assert talkies.store.get(key)["status"] == "saved" and "before" not in meta(talkies, key)


def test_an_imported_item_stays_one_and_counts_as_worked_on(talkies, tmp_path: Path) -> None:
    marks = {"source": "other", "source_id": "7", "imported": "2026-12-01", "model": "Other"}
    marks["imported_as"] = as_imported("As it was.", marks)
    key = saved(talkies, tmp_path, seconds=2, metadata=marks)
    assert [row.worked_on for row in talkies.store.imported_rows("other")] == [False]
    again(talkies, key, "Second text.")
    assert [(row.id, row.worked_on) for row in talkies.store.imported_rows("other")] == [
        (key, True)
    ]


def test_a_discarded_item_is_restored_first(talkies, one) -> None:
    again(talkies, one, "Second text.")
    talkies.store.set_status(one, "cancelled")
    answer = put_back(talkies, one)
    assert answer["ok"] is False and "restore it" in answer["error"]
    assert talkies.store.get(one)["text"] == "Second text."


def test_an_item_with_damaged_metadata_is_still_listed() -> None:
    from talkies.dashboard import _normalise_transcript

    for damaged in ("{", "[]", ""):
        row = {"id": 1, "text": "Here.", "metadata_json": damaged}
        assert _normalise_transcript(row)["shown"] == earlier_text.shown(row)


def test_the_earlier_text_goes_to_no_one(talkies, one) -> None:
    """The window hears that there is one; an assistant hears nothing of it."""

    from test_mcp import call

    from talkies.dashboard import _normalise_transcript

    def found(word: str) -> list[int]:
        result = call("search_transcripts", {"query": word}, store=talkies.store)
        assert result["isError"] is False
        return [item["id"] for item in result["structuredContent"]["items"]]

    assert found("first") == [one] and found("second") == []
    again(talkies, one, "Second text.")
    item = _normalise_transcript(talkies.store.get(one))
    assert item["metadata"]["before"] == {"newer": False, "corrected": False, "mode": None}
    assert "First text" not in json.dumps(item)
    read = json.dumps(call("get_transcript", {"id": one}, store=talkies.store))
    assert "Second text." in read and "first text" not in read.casefold()
    # Nor by searching for a word that only the text not shown has, whichever that is.
    assert found("first") == [] and found("second") == [one]
    put_back(talkies, one)
    assert found("first") == [one] and found("second") == []


def test_versions_are_bounded_and_each_can_be_restored_without_losing_the_original(talkies, one):
    from talkies.dashboard import _normalise_transcript

    for number in range(2, 10):
        again(talkies, one, f"Candidate {number}.")
    before = meta(talkies, one)["before"]
    assert before["text"] == "First text."
    assert [v["text"] for v in before["versions"]] == [
        "Candidate 8.",
        "Candidate 7.",
        "Candidate 6.",
        "Candidate 5.",
    ]
    assert not any("versions" in v or "before" in v.get("metadata", {}) for v in before["versions"])
    visible = _normalise_transcript(talkies.store.get(one))
    versions = visible["metadata"]["before"]["versions"]
    assert len(versions) == earlier_text.MAX_VERSIONS
    assert "Candidate 8" not in json.dumps(visible)
    assert versions[1]["model"] == "new" and versions[1]["saved_at"]
    answer = put_back(talkies, one, version=versions[1]["key"], shown=visible["shown"])
    assert answer["text"] == "Candidate 8."
    assert put_back(talkies, one)["text"] == "Candidate 9."
    assert any(v["text"] == "First text." for v in meta(talkies, one)["before"]["versions"])
    assert put_back(talkies, one, version="not-a-version")["error"] == earlier_text.CHANGED


def test_selecting_a_version_still_requires_permission_to_replace_a_correction(talkies, one):
    again(talkies, one, "Second text.")
    again(talkies, one, "Third text.")
    versions = earlier_text.for_window(meta(talkies, one)["before"])["versions"]
    talkies.correct_text(one, "My correction.")
    assert put_back(talkies, one, version=versions[1]["key"])["error"] == earlier_text.CORRECTED
    answer = put_back(talkies, one, version=versions[1]["key"], replace_corrected=True)
    assert answer["text"] == "Second text."
    assert put_back(talkies, one)["text"] == "My correction."


def test_version_text_is_not_exposed_to_assistants_and_private_stays_private(talkies, one):
    from test_mcp import call

    again(talkies, one, "Secret intermediate.")
    again(talkies, one, "Public final.")
    read = json.dumps(call("get_transcript", {"id": one}, store=talkies.store))
    assert "Public final." in read and "Secret intermediate" not in read
    search = call("search_transcripts", {"query": "intermediate"}, store=talkies.store)
    assert search["structuredContent"]["items"] == []
    versions = earlier_text.for_window(meta(talkies, one)["before"])["versions"]
    talkies.store.update_metadata(one, {"private": True})
    assert put_back(talkies, one, version=versions[1]["key"])["text"] == "Secret intermediate."
    assert meta(talkies, one)["private"] is True
    assert call("get_transcript", {"id": one}, store=talkies.store)["isError"] is True


def test_redaction_removes_all_versions_and_cannot_restore_from_an_old_token(talkies, one):
    again(talkies, one, "Secret intermediate.")
    again(talkies, one, "Public final.")
    version = earlier_text.for_window(meta(talkies, one)["before"])["versions"][1]["key"]
    row = talkies.store.get(one)
    talkies.store.redact_text(one, "Public", was=row, revision="redacted", files=[])
    assert "before" not in meta(talkies, one)
    assert put_back(talkies, one, version=version)["error"] == earlier_text.NONE_KEPT
    # Even damaged or legacy metadata cannot resurrect a version after redaction.
    talkies.store.update_metadata(one, {"before": {"text": "Secret intermediate."}})
    assert put_back(talkies, one)["error"] == earlier_text.NONE_KEPT


def test_meetings_never_restore_versions_even_if_metadata_contains_them(talkies, tmp_path):
    key = saved(talkies, tmp_path, seconds=2, mode="meeting", metadata={"before": {"text": "Old"}})
    assert put_back(talkies, key)["error"] == earlier_text.NONE_KEPT


def test_deleted_recording_cannot_restore_any_version(talkies, one):
    again(talkies, one, "Second text.")
    again(talkies, one, "Third text.")
    version = earlier_text.for_window(meta(talkies, one)["before"])["versions"][1]["key"]
    talkies.store.set_status(one, "cancelled")
    result = talkies.delete_permanently(one)
    assert result["ok"] and talkies.store.get(one) is None
    assert put_back(talkies, one, version=version)["error"] == "Transcript not found"


def test_selected_version_restores_through_the_dashboard_and_rejects_a_stale_page(talkies, one):
    from talkies.dashboard import DashboardError, _DashboardContext

    again(talkies, one, "Second text.")
    again(talkies, one, "Third text.")
    context = _DashboardContext(talkies, talkies.store)
    item = context.get(one)
    version = item["metadata"]["before"]["versions"][1]["key"]
    result = context.retry("put_back_transcript", one, {"version": version, "shown": item["shown"]})
    assert result["text"] == "Second text."
    with pytest.raises(DashboardError, match="changed since"):
        context.retry("put_back_transcript", one, {"version": version, "shown": item["shown"]})


def test_damaged_version_details_do_not_break_history():
    before = {
        "text": "Original",
        "metadata": [],
        "versions": [{"text": "Other", "metadata": {"dictation_mode": "damaged"}}],
    }
    shown = earlier_text.for_window(before)
    assert shown["versions"][0]["model"] is None
    assert shown["versions"][1]["mode"] is None
    assert "text" not in shown["versions"][0]
