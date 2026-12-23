"""Transcribe again in History (again.py): the choice of mode, its rewrite, who gets the words, and
what stays as it is when no better text comes back."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_ai_editing import FakeCLI, _local, _no_local_model, _use_cli
from test_dashboard import TOKEN, _read_json, _send_json
from test_outbound import never
from test_retry_turns import saved
from test_service import service

from talkies import again, earlier_text
from talkies.dashboard import start_dashboard
from talkies.llm import SendingOff
from talkies.transforms import CANCELLED, Rewrite

SAID = "Um, so we ship on Tuesday, no, Wednesday."
CLEAN = "So we ship on Wednesday."
EXACTLY = "So we ship on Tuesday, no, Wednesday."
POEM = "Ships on a Wednesday, quietly."


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch) -> Any:
    instance = service(tmp_path, monkeypatch)
    hears(instance, SAID)
    fields = {"instruction": "Write a line of poetry about it", "writes": "new"}
    made = instance.handle(
        {"command": "set_mode", "name": "Poet", "fields": fields, "adding": True}
    )
    assert made["ok"], made
    return instance


def hears(instance: Any, words: str) -> None:
    instance.transcriber.transcribe = lambda _path: (words, {"model": "new"})


def dictation(instance: Any, tmp_path: Path, **row: Any) -> int:
    row = {"text": CLEAN, "raw_text": SAID, "status": "pasted", "app_name": "Notes", **row}
    return saved(instance, tmp_path, seconds=2, **row)


def press(instance: Any, key: int, mode: str | None, **request: Any) -> dict[str, Any]:
    chosen = {"mode": mode} if mode else {}
    return instance.handle(
        {"command": "retry_transcript", "transcript_id": key, **chosen, **request}
    )


def now(instance: Any, key: int) -> tuple[str, dict[str, Any]]:
    row = instance.store.get(key)
    return row["text"], json.loads(row["metadata_json"])


def choices(instance: Any, key: int) -> dict[str, Any]:
    found = instance.handle({"command": "again_choices", "transcript_id": key})
    assert found["ok"], found
    return found


def rewrites(found: dict[str, Any]) -> dict[str, Any]:
    return {mode["name"]: mode["rewrite"] for mode in found["modes"]}


# ---- the mode ----------------------------------------------------------------------------------


def test_a_dictation_is_made_again_in_the_mode_picked(talkies, tmp_path, monkeypatch) -> None:
    _no_local_model(monkeypatch)
    key = dictation(talkies, tmp_path)
    assert press(talkies, key, "Exact")["text"] == EXACTLY
    text, metadata = now(talkies, key)
    assert text == EXACTLY and metadata["dictation_mode"] == {"name": "Exact", "why": "again"}
    assert talkies.injector.value == ""  # nothing is pasted
    # Trying them one after another never loses the first text, nor how it was made.
    assert press(talkies, key, "Everyday")["text"] == CLEAN
    text, metadata = now(talkies, key)
    assert "dictation_mode" not in metadata and metadata["before"]["text"] == CLEAN


def test_the_same_mode_and_words_change_nothing(talkies, tmp_path) -> None:
    key = dictation(talkies, tmp_path)
    row = talkies.store.get(key)
    assert press(talkies, key, "Everyday")["unchanged"] == again.SAME_WORDS
    assert talkies.store.get(key) == row


def test_a_mode_removed_since_can_still_be_picked_for_its_own(talkies, tmp_path) -> None:
    made_in = {"name": "Raw", "why": "picked", "level": "none"}
    key = dictation(talkies, tmp_path, text=SAID, metadata={"dictation_mode": made_in})
    listed = choices(talkies, key)["modes"]
    assert [mode["name"] for mode in listed if mode["made_in"]] == ["Raw"]
    hears(talkies, "Um, on Friday.")
    assert press(talkies, key, "Raw")["text"] == "Um, on Friday."
    assert now(talkies, key)[1]["dictation_mode"] == made_in
    refused = press(talkies, key, "Gone")
    assert refused["ok"] is False and "no mode called Gone" in refused["error"]


def test_project_names_come_back_with_the_mode_that_writes_them(talkies, tmp_path) -> None:
    fields = {"level": "exact", "project_names": False}
    made = talkies.handle(
        {"command": "set_mode", "name": "Plain", "fields": fields, "adding": True}
    )
    assert made["ok"], made
    talkies.config.project_folders = {"~/Dev": "names"}  # nothing is read from it
    hears(talkies, "The cart service.")
    pairs = [["cart service", "CartService"]]
    key = dictation(talkies, tmp_path, text="The CartService.", metadata={"project_words": pairs})
    # Exact writes them too. Plain doesn't, and the item keeps them for a mode that does.
    for mode, text in (
        ("Exact", "The CartService."),
        ("Plain", "The cart service."),
        ("Everyday", "The CartService."),
    ):
        press(talkies, key, mode)
        written, metadata = now(talkies, key)
        assert (mode, written) == (mode, text) and metadata["project_words"] == pairs


def test_the_text_that_had_the_project_names_says_how_they_are_written(
    talkies, tmp_path, monkeypatch
) -> None:
    fields = {"level": "exact", "project_names": False}
    assert talkies.handle(
        {"command": "set_mode", "name": "Plain", "fields": fields, "adding": True}
    )["ok"]
    hears(talkies, "The cart service.")
    seen = []
    monkeypatch.setattr(
        talkies.project_words, "written_before", lambda noted, text: seen.append((noted, text))
    )
    pairs = [["cart service", "CartService"]]
    key = dictation(talkies, tmp_path, text="The CartService.", metadata={"project_words": pairs})
    press(talkies, key, "Plain")
    assert seen == [] and now(talkies, key)[0] == "The cart service."
    press(talkies, key, "Everyday")
    assert seen == [(pairs, "The CartService.")]  # the earlier text, not Plain's


@pytest.mark.parametrize(
    ("row", "why"),
    [
        ({"mode": "note"}, again.NO_CHOICE),
        ({"mode": "meeting"}, again.NO_CHOICE),
        ({"metadata": {"answered_question": {"agent": "x"}}}, again.NO_CHOICE),
        ({"metadata": {"private": True}}, again.PRIVATE),
    ],
)
def test_what_has_no_mode_to_pick(talkies, tmp_path, row, why) -> None:
    key = dictation(talkies, tmp_path, **row)
    before = talkies.store.get(key)
    assert press(talkies, key, "Exact") == {"ok": False, "error": why}
    assert talkies.store.get(key) == before


def test_an_answer_to_an_agent_is_never_rewritten(talkies, tmp_path, monkeypatch) -> None:
    _no_local_model(monkeypatch)
    talkies.config.transforms = {"Notes": "Make it formal"}
    answered = {"agent": "Claude Code", "question": "Ship it?", "given": True}
    key = dictation(talkies, tmp_path, metadata={"answered_question": answered})
    found = choices(talkies, key)
    assert found["offered"] and found["modes"] == []
    hears(talkies, "Yes, press enter")
    assert press(talkies, key, None)["text"] == "Yes, press enter"
    assert now(talkies, key)[1]["answered_question"] == answered


@pytest.mark.parametrize(
    ("row", "offered"),
    [
        ({}, True),
        ({"mode": "note"}, True),
        ({"mode": "meeting"}, False),
        ({"status": "failed"}, False),
        ({"status": "cancelled"}, False),
        ({"metadata": {"private": True}}, False),
    ],
)
def test_where_the_button_is(talkies, tmp_path, row, offered) -> None:
    key = dictation(talkies, tmp_path, **row)
    assert choices(talkies, key)["offered"] is offered
    Path(talkies.store.get(key)["audio_path"]).unlink()
    assert choices(talkies, key)["offered"] is False


# ---- the rewrite -------------------------------------------------------------------------------


def test_a_modes_rewrite_runs_as_when_dictating(talkies, tmp_path, monkeypatch) -> None:
    asked = _local(monkeypatch, POEM)
    key = dictation(talkies, tmp_path)
    assert press(talkies, key, "Poet")["text"] == POEM and len(asked) == 1
    text, metadata = now(talkies, key)
    assert text == POEM and metadata["transform"]["original"] == CLEAN
    assert metadata["transform"]["name"] == "Poet"
    # "Use what you said" works on it as on any other.
    undo = {"command": "transform_transcript", "transcript_id": key, "action": "undo"}
    assert talkies.handle(undo)["text"] == CLEAN


def test_a_rewrite_that_cannot_run_leaves_the_words_as_spoken(
    talkies, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    key = dictation(talkies, tmp_path, text="An older text.", raw_text="An older text.")
    assert press(talkies, key, "Poet")["text"] == CLEAN
    text, metadata = now(talkies, key)
    assert text == CLEAN and metadata["transform"]["fallback"] == "No local model running"
    assert metadata["before"]["text"] == "An older text."


def test_a_rewritten_text_never_becomes_an_unrewritten_one_by_itself(
    talkies, tmp_path, monkeypatch
) -> None:
    _local(monkeypatch, POEM)
    key = dictation(talkies, tmp_path)
    press(talkies, key, "Poet")
    before = talkies.store.get(key)
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    heard: list[int] = []

    def transcribe(_path: Path) -> tuple[str, dict[str, Any]]:
        heard.append(1)
        return "We ship on Friday.", {"model": "new"}

    talkies.transcriber.transcribe = transcribe
    answer = press(talkies, key, "Poet")
    assert answer["ok"] and answer["as_spoken"] is True and answer["text"] == POEM
    assert answer["unchanged"] == "Not rewritten: no local model running. The text is unchanged"
    assert talkies.store.get(key) == before

    # The second press uses the words just heard, without transcribing or asking a model.
    _no_local_model(monkeypatch)
    assert press(talkies, key, "Poet", as_spoken=True)["text"] == "We ship on Friday."
    assert len(heard) == 1
    text, metadata = now(talkies, key)
    assert text == "We ship on Friday." and metadata["transform"]["fallback"]
    assert metadata["before"]["text"] == CLEAN  # the first text of all


@pytest.mark.parametrize("text", [CLEAN, POEM])
def test_a_cancelled_rewrite_changes_nothing(talkies, tmp_path, monkeypatch, text: str) -> None:
    """Whether the text there is as spoken or a model's."""

    record = {"transform": {"kind": "mode", "name": "Poet", "original": CLEAN}}
    key = dictation(talkies, tmp_path, text=text, metadata=record if text == POEM else {})
    before = talkies.store.get(key)
    hears(talkies, "We ship on Friday.")

    def cancelled(_app: Any, words: str, **_kwargs: Any) -> Rewrite:
        return Rewrite(words, {"fallback": CANCELLED, "original": words}, CANCELLED)

    monkeypatch.setattr(talkies, "_rewrite_for_app", cancelled)
    answer = press(talkies, key, "Poet")
    assert answer["ok"] and answer["unchanged"] == again.CANCELLED and "as_spoken" not in answer
    assert talkies.store.get(key) == before


def test_the_transform_held_runs_again_unless_it_was_put_back(
    talkies, tmp_path, monkeypatch
) -> None:
    record = {
        "kind": "transform",
        "name": "Verse",
        "instruction": "Write a poem",
        "original": CLEAN,
    }
    key = dictation(talkies, tmp_path, text="Old verse.", metadata={"transform": record})
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    assert rewrites(choices(talkies, key))["Exact"]["name"] == "Verse"  # in every mode
    record["undone"] = True
    other = dictation(talkies, tmp_path, metadata={"transform": record})
    assert rewrites(choices(talkies, other))["Exact"] is None
    _local(monkeypatch, POEM)
    assert press(talkies, key, "Exact")["text"] == POEM
    assert press(talkies, other, "Exact")["text"] == EXACTLY


# ---- who gets the words ------------------------------------------------------------------------


def test_who_gets_the_words_is_said_first(talkies, tmp_path, monkeypatch) -> None:
    key = dictation(talkies, tmp_path)
    assert rewrites(choices(talkies, key)) == {
        "Everyday": None,
        "Exact": None,
        "Polished": {"kind": "polish", "name": "Notes", "by": "", "to": "", "cant": ""},
        "Poet": {"kind": "mode", "name": "Poet", "by": "", "to": "", "cant": ""},
    }
    _use_cli(talkies, monkeypatch, FakeCLI(POEM))
    told = rewrites(choices(talkies, key))["Poet"]
    assert (told["by"], told["to"], told["cant"]) == ("Claude Code", "Anthropic", "")
    never()
    told = rewrites(choices(talkies, key))["Poet"]
    assert (told["by"], told["to"], told["cant"]) == ("Claude Code", "", "Sending is off")
    never(False)
    _use_cli(talkies, monkeypatch, None)
    told = rewrites(choices(talkies, key))["Poet"]
    assert (told["to"], told["cant"]) == ("", "Claude Code isn’t installed")


def test_the_words_go_only_where_the_page_said(talkies, tmp_path, monkeypatch) -> None:
    key = dictation(talkies, tmp_path)
    before = talkies.store.get(key)
    cli = FakeCLI(POEM)
    _use_cli(talkies, monkeypatch, cli)
    for told in ({}, {"sends_to": "OpenAI"}):  # said nothing, or another
        refused = press(talkies, key, "Poet", **told)
        assert refused["ok"] is False and "would go to Anthropic" in refused["error"]
    assert cli.sent == [] and talkies.store.get(key) == before
    assert press(talkies, key, "Poet", sends_to="Anthropic")["text"] == POEM
    assert len(cli.sent) == 1


def test_a_provider_chosen_while_it_was_transcribed_gets_nothing(
    talkies, tmp_path, monkeypatch
) -> None:
    key = dictation(talkies, tmp_path)
    before = talkies.store.get(key)
    cli = FakeCLI(POEM)

    def transcribe(_path: Path) -> tuple[str, dict[str, Any]]:
        _use_cli(talkies, monkeypatch, cli)
        return SAID, {"model": "new"}

    talkies.transcriber.transcribe = transcribe
    refused = press(talkies, key, "Poet")
    assert refused["ok"] is False and "Nothing was sent" in refused["error"]
    assert cli.sent == [] and talkies.store.get(key) == before


def test_the_words_go_to_the_provider_that_was_checked(talkies, tmp_path, monkeypatch) -> None:
    """Settings changed right after the check: another is not looked up for the sending."""

    key = dictation(talkies, tmp_path)
    named, other = FakeCLI(POEM), FakeCLI("Not this one.")
    _use_cli(talkies, monkeypatch, named)
    choices = [(True, named), (True, named)]  # for the button, and once it was transcribed
    monkeypatch.setattr(
        talkies, "_cloud_choice", lambda: choices.pop(0) if choices else (True, other)
    )
    assert press(talkies, key, "Poet", sends_to="Anthropic")["text"] == POEM
    assert (len(named.sent), other.sent, choices) == (1, [], [])


def test_the_words_of_an_item_discarded_meanwhile_go_to_no_model(
    talkies, tmp_path, monkeypatch
) -> None:
    _no_local_model(monkeypatch)
    key = dictation(talkies, tmp_path)

    def transcribe(_path: Path) -> tuple[str, dict[str, Any]]:
        talkies.store.set_status(key, "cancelled")
        return SAID, {"model": "new"}

    talkies.transcriber.transcribe = transcribe
    refused = press(talkies, key, "Poet")
    assert refused["ok"] is False and "discarded meanwhile" in refused["error"]


def test_nothing_is_sent_while_sending_is_off(talkies, tmp_path, monkeypatch) -> None:
    cli = FakeCLI(POEM)
    _use_cli(talkies, monkeypatch, cli)
    key = dictation(talkies, tmp_path, text="An older text.", raw_text="An older text.")
    never()

    def refuse(*_args: Any, **_kwargs: Any) -> str:  # as run_cli does, before the CLI starts
        raise SendingOff("Sending is off")

    monkeypatch.setattr(cli, "complete", refuse)
    assert press(talkies, key, "Poet")["text"] == CLEAN
    assert now(talkies, key)[1]["transform"]["fallback"] == "Sending is off"


# ---- words that were missing -------------------------------------------------------------------


def test_no_more_words_leave_the_text_or_clean_the_old_ones(talkies, tmp_path) -> None:
    model = talkies._name_of(talkies.transcriber)
    key = dictation(talkies, tmp_path, metadata={"words_missing": True, "model": model})
    before = talkies.store.get(key)
    hears(talkies, "We ship.")
    assert press(talkies, key, "Everyday")["unchanged"] == again.NO_MORE_WORDS
    hears(talkies, "")
    assert press(talkies, key, None)["unchanged"] == again.NO_MORE_WORDS
    assert talkies.store.get(key) == before
    # Another mode is what was asked for: it gets the words there are.
    assert press(talkies, key, "Exact")["text"] == EXACTLY
    metadata = now(talkies, key)[1]
    assert metadata["words_missing"] is True and metadata["model"] == model
    hears(talkies, f"{SAID} And then we rest.")
    assert press(talkies, key, "Exact")["text"] == f"{EXACTLY} And then we rest."
    assert "words_missing" not in now(talkies, key)[1]


def test_another_model_is_asked_for_its_own_text(talkies, tmp_path) -> None:
    """The words were missing from another model's text: this one's may be fewer and right."""

    key = dictation(talkies, tmp_path, metadata={"words_missing": True, "model": "another"})
    hears(talkies, "We ship.")
    assert press(talkies, key, "Everyday")["text"] == "We ship."


# ---- what the page showed ----------------------------------------------------------------------


@pytest.mark.parametrize("command", ["retry_transcript", "put_back_transcript"])
def test_a_button_is_for_the_text_the_page_showed(talkies, tmp_path, command: str) -> None:
    key = dictation(talkies, tmp_path)
    hears(talkies, "We ship on Friday.")
    press(talkies, key, "Everyday")
    seen = earlier_text.shown(talkies.store.get(key))
    talkies.store.update_text(key, "Edited by voice since.", by_user=False)
    row = talkies.store.get(key)
    hears(talkies, "We ship on Monday.")
    request = {"command": command, "transcript_id": key, "shown": seen}
    assert talkies.handle(request) == {"ok": False, "error": earlier_text.CHANGED}
    assert talkies.store.get(key) == row
    assert talkies.handle({**request, "shown": earlier_text.shown(row)})["ok"]


def test_a_recording_deleted_meanwhile_leaves_the_text(talkies, tmp_path) -> None:
    """By the time dictations are kept for, while it is transcribed or waits."""

    key = dictation(talkies, tmp_path, created_at=datetime.now().astimezone() - timedelta(days=40))

    def transcribe(_path: Path) -> tuple[str, dict[str, Any]]:
        assert talkies.store.prune_audio(30) == 1
        return "We ship on Friday.", {"model": "new"}

    talkies.transcriber.transcribe = transcribe
    refused = press(talkies, key, "Everyday")
    assert refused["ok"] is False and "recording was deleted meanwhile" in refused["error"]
    assert talkies.store.get(key)["text"] == CLEAN
    refused = press(talkies, key, "Everyday")
    assert refused["ok"] is False and "no longer available" in refused["error"]


# ---- through the window's server ---------------------------------------------------------------


def test_the_window_asks_and_presses(talkies, tmp_path, monkeypatch) -> None:
    _use_cli(talkies, monkeypatch, FakeCLI(POEM))
    key = dictation(talkies, tmp_path)
    window = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        url = f"{window.url}api/transcripts/{key}"
        found = _read_json(f"{url}/again")
        assert found["offered"] and rewrites(found)["Poet"]["to"] == "Anthropic"
        body = {"mode": "Poet", "sends_to": "Anthropic"}
        item = _send_json(f"{url}/retry", "POST", body)["item"]
        assert item["text"] == POEM and item["metadata"]["before"]["newer"] is False
        body = {"mode": "Exact", "shown": item["shown"]}
        same = _send_json(f"{url}/retry", "POST", body)["item"]
        assert same["text"] == EXACTLY and "unchanged" not in same
        assert same["shown"] not in ("", item["shown"])
        same = _send_json(f"{url}/retry", "POST", {"mode": "Exact"})["item"]
        assert same["unchanged"] == again.SAME_WORDS
        assert _send_json(f"{url}/put-back", "POST", {})["item"]["text"] == CLEAN
    finally:
        window.shutdown()
