"""What the service keeps for the window's ⌘Z (taking_back.py): texts it replaced, in memory alone,
and gone at once with an item that is deleted; folders with what was in them; a deleted template."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from test_service import _write_wav, service

from talkies import templates
from talkies.dashboard import DashboardError, _DashboardContext
from talkies.store import is_private, write_note

SAID = "ship the Kriya build"
FIXED = "ship the Priya build"


def _note(instance, text: str = SAID) -> tuple[int, Path]:
    note = write_note("note", text, None, datetime.now())
    item = instance.store.save(
        mode="note", text=text, audio_path=None, note_path=note, metadata={"title": "Build"}
    )
    return item, note


def test_a_correction_goes_back_with_its_mark_and_its_markdown_note(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    item, note = _note(instance)
    fixed = context.update_text(item, FIXED)
    assert fixed["edited"] is True and FIXED in note.read_text()
    # A name given meanwhile is no part of the text: it stays.
    context.set_title(item, "Friday’s build")
    back = context.take_back(str(fixed["undo"]))
    assert (back["text"], back["edited"]) == (SAID, False)
    assert SAID in note.read_text() and FIXED not in note.read_text()
    assert back["metadata"]["title"] == "Friday’s build"
    again = context.take_back(str(back["undo"]))
    assert (again["text"], again["edited"]) == (FIXED, True)
    with pytest.raises(DashboardError, match="any more"):
        context.take_back(str(fixed["undo"]))  # each key once


def test_a_text_that_changed_since_is_left_as_it_is(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    item, _note_file = _note(instance)
    fixed = context.update_text(item, FIXED)
    instance.store.update_text(item, "corrected somewhere else")
    with pytest.raises(DashboardError, match="changed since"):
        context.take_back(str(fixed["undo"]))
    assert instance.store.get(item)["text"] == "corrected somewhere else"


def test_a_rewrite_put_back_can_be_used_again(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    rewrite = {"kind": "app", "app": "Slack", "original": SAID, "model": "small"}
    item = instance.store.save(
        mode="dictation",
        text="Shipping the build.",
        audio_path=None,
        note_path=None,
        metadata={"transform": rewrite},
    )
    said = context.transform(item, "undo")
    assert said["text"] == SAID and said["metadata"]["transform"]["undone"] is True
    back = context.take_back(str(said["undo"]))
    assert back["text"] == "Shipping the build."
    assert json.loads(instance.store.get(item)["metadata_json"])["transform"] == rewrite


def test_a_deleted_items_texts_go_with_it_at_once(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    item, note = _note(instance)
    other, _other_note = _note(instance, "another")
    fixed = context.update_text(item, FIXED)
    kept = context.update_text(other, "another one")
    context.set_status(item, "cancelled")
    assert instance.handle({"command": "delete_permanently", "transcript_id": item})["ok"]
    assert not note.exists() and instance.store.get(item) is None
    assert {swap.transcript_id for swap in instance.replaced._kept.values()} == {other}
    with pytest.raises(DashboardError, match="any more"):
        context.take_back(str(fixed["undo"]))
    assert context.take_back(str(kept["undo"]))["text"] == "another"


def test_a_deleted_folder_comes_back_as_it_was(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    (first, _), (second, _) = _note(instance), _note(instance, "another")
    folder = instance.store.create_folder("Clients", "Acme")
    elsewhere = instance.store.create_folder("Elsewhere")
    instance.store.move_to_folder([first, second], int(folder["id"]))
    gone = context.change_folder({"action": "delete", "id": folder["id"]})
    assert gone["held"] == [first, second] and gone["moved"] == 2
    instance.store.move_to_folder([second], int(elsewhere["id"]))  # filed elsewhere since: stays
    restore = {
        "action": "restore",
        "id": folder["id"],
        "name": "Clients",
        "rule": "Acme",
        "move": gone["held"],
    }
    back = context.change_folder(restore)["folder"]
    assert (back["id"], back["name"], back["rule"]) == (folder["id"], "Clients", "Acme")
    assert instance.store.get(first)["folder_id"] == folder["id"]
    assert instance.store.get(second)["folder_id"] == elsewhere["id"]
    with pytest.raises(DashboardError):  # it is there already
        context.change_folder(restore)


def test_a_tick_put_back_keeps_the_day_it_was_done(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = instance.store.save(
        mode="meeting",
        text="We talked.",
        audio_path=None,
        note_path=None,
        metadata={"summary": "## Action items\n- [ ] Ana: send the draft"},
        status="saved",
    )
    tick = {"command": "tick_action", "meeting_id": meeting, "text": "Ana: send the draft"}
    then = "2026-12-20T09:00:00+00:00"
    assert instance.handle({**tick, "at": then})["ok"]
    was = instance.handle({**tick, "done": False})["at"]
    assert datetime.fromisoformat(was) == datetime.fromisoformat(then)
    assert instance.handle({**tick, "at": was})["ok"]
    assert json.loads(instance.store.get(meeting)["metadata_json"])["ticked"][tick["text"]] == was


def test_a_deleted_template_comes_back_by_its_own_name(tmp_path: Path) -> None:
    path = tmp_path / "templates.json"
    made = templates.save(name="First call", instructions="Their budget", path=path)
    templates.delete(made.id, path)
    with pytest.raises(templates.TemplateError):  # saving a change makes no new one
        templates.save(name="First call", instructions="x", template_id=made.id, path=path)
    back = templates.save(
        name="First call", instructions="Their budget", template_id=made.id, restore=True, path=path
    )
    assert back.id == made.id and [one.id for one in templates.custom(path)] == [made.id]
    with pytest.raises(templates.TemplateError):
        templates.save(name="Odd", instructions="x", template_id="../odd", restore=True, path=path)


def test_what_was_set_while_it_was_transcribed_again_stays_after_an_undo(
    tmp_path: Path, monkeypatch
) -> None:
    """The model takes a while. A note made private, named or written up meanwhile keeps all that
    when the old words come back."""

    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    audio = tmp_path / "note.wav"
    _write_wav(audio)
    note = instance.store.save(
        mode="note", text="the old words", audio_path=audio, note_path=None, metadata={}
    )
    heard = instance.transcriber.transcribe

    def slow(*args, **options):
        instance.handle({"command": "set_private", "transcript_id": note, "private": True})
        instance.store.update_metadata(note, {"title": "The doctor", "summary": "- a write-up"})
        return heard(*args, **options)

    monkeypatch.setattr(instance.transcriber, "transcribe", slow)
    again = context.retry("retry_transcript", note, {})
    kept = json.loads(instance.store.get(note)["metadata_json"])
    context.take_back(again["undo"])
    row = instance.store.get(note)
    about = json.loads(row["metadata_json"])
    assert row["text"] == "the old words" and is_private(row)
    assert about["title"] == "The doctor"
    assert about.get("summary") == kept.get("summary")
