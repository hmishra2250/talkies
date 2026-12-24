"""Shift and the talk key, in the service: what is said changes the last dictation where it is, or
on the clipboard, and is never pasted itself."""

from __future__ import annotations

import json

import pytest
from test_edits import _edit_service, _row
from test_edits import _say as dictate

from talkies import finishing, second_pill
from talkies.overlay import _normalise_state, pill_content


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    # Off, spoken edits leave the plain talk key alone; the second key has them all the same.
    instance, states = _edit_service(tmp_path, monkeypatch, on=False)
    monkeypatch.setattr(finishing.unheard, "missing", lambda *_args: False)
    monkeypatch.setattr("talkies.text.known_word", lambda word: word.casefold() != "kriya")
    instance.states = states
    return instance


def correct(instance, said: str) -> dict:
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    begun = instance.handle({"command": "start", "mode": "dictation", "correct": True})
    assert begun["ok"], begun
    return instance.handle({"command": "stop"})


def test_the_right_word_takes_the_place_of_the_wrong_one(talkies) -> None:
    first = dictate(talkies, "Ask Kriya about the invoice.")
    rows = len(talkies.store.recent(50))
    done = correct(talkies, "Priya.")
    assert done["status"] == "corrected" and done["delivery"] == "app"
    assert talkies.injector.field == "Ask Priya about the invoice."
    row, metadata = _row(talkies, first["transcript_id"])
    assert row["text"] == "Ask Priya about the invoice."
    assert metadata["spoken_edit"] == {
        "original": "Ask Kriya about the invoice.",
        "edits": ["Kriya → Priya"],
    }
    assert len(talkies.store.recent(50)) == rows  # no dictation of its own, and no sound kept
    state = talkies.states[-1]
    assert (state["kind"], state["old"], state["message"]) == ("fixed", "Kriya", "Priya")
    assert (state["action"], state["second_action"]) == ("undo_fix", "remember_fix")


def test_it_is_never_new_text(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    before = talkies.injector.field
    done = correct(talkies, "Elephants are large.")
    assert done["status"] == "unchanged" and talkies.injector.field == before
    assert talkies.states[-1]["message"] == "Nothing sounds like “Elephants are large”"
    assert talkies.injector.value == "Ask Kriya about the invoice."  # nor on the clipboard
    # Perhaps a dictation after all: the words are among the discarded, to be brought back.
    assert talkies.states[-1]["detail"] == "In History, Discarded"
    kept = talkies.store.get(done["transcript_id"])
    assert (kept["text"], kept["status"]) == ("Elephants are large.", "cancelled")


def test_many_words_that_fit_nowhere_are_kept_in_history(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    done = correct(talkies, "Can we move the standup to ten because the train is late")
    assert talkies.states[-1]["detail"] == "Your words are in History"
    assert talkies.store.get(done["transcript_id"])["status"] == "saved"
    assert "standup" not in talkies.injector.field


def test_undo_puts_the_old_word_back(talkies) -> None:
    first = dictate(talkies, "Ask Kriya about the invoice.")
    correct(talkies, "Priya")
    assert talkies.handle({"command": "undo_fix"})["ok"]
    assert talkies.injector.field == "Ask Kriya about the invoice."
    row, metadata = _row(talkies, first["transcript_id"])
    assert row["text"] == "Ask Kriya about the invoice."
    assert metadata["spoken_edit"]["undone"] is True
    assert talkies.learned()["suggestions"] == []
    assert not talkies.handle({"command": "undo_fix"})["ok"]  # once
    correct(talkies, "Priya")  # and it can be made again
    assert talkies.injector.field == "Ask Priya about the invoice."


def test_undo_said_with_the_same_key(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    correct(talkies, "Priya")
    correct(talkies, "Undo that.")
    assert talkies.injector.field == "Ask Kriya about the invoice."


def test_remember_adds_it_to_the_dictionary(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    correct(talkies, "Priya")
    assert talkies.learned()["suggestions"][0]["heard"] == "Kriya"  # the window offers it too
    assert talkies.handle({"command": "remember_fix"})["ok"]
    assert talkies.config.replacements == {"Kriya": "Priya"}
    assert talkies.learned()["suggestions"] == []
    assert talkies.states[-1]["message"] == "Added to your dictionary"


def test_two_places_are_asked_about(talkies) -> None:
    dictate(talkies, "Call Kriya first, then tell Kriya the plan.")
    before = talkies.injector.field
    assert correct(talkies, "Priya")["status"] == "choose"
    assert talkies.injector.field == before
    assert talkies.states[-1]["places"] == ["Call Kriya first", "tell Kriya the"]
    assert talkies.handle({"command": "choose_2"})["ok"]
    assert talkies.injector.field == "Call Kriya first, then tell Priya the plan."
    assert not talkies.handle({"command": "choose_1"})["ok"]  # answered


def test_the_second_can_be_said(talkies) -> None:
    dictate(talkies, "Call Kriya first, then tell Kriya the plan.")
    correct(talkies, "Priya")
    correct(talkies, "The second one.")
    assert talkies.injector.field == "Call Kriya first, then tell Priya the plan."


@pytest.mark.parametrize("change", ["another app", "typed on", "selected"])
def test_what_cant_be_changed_in_the_app_is_copied(talkies, change) -> None:
    first = dictate(talkies, "Ask Kriya about the invoice.")
    if change == "another app":
        talkies.injector.front = "7"
    elif change == "typed on":
        talkies.injector.field += " And more."
    else:
        talkies.injector.selected = True
    field = talkies.injector.field
    copied: list[tuple[str, bool]] = []
    talkies.injector.inject = lambda text, *, paste=True, **_more: copied.append((text, paste))
    done = correct(talkies, "Priya")
    assert done["delivery"] == "clipboard" and talkies.injector.field == field
    assert copied == [("Ask Priya about the invoice.", False)]
    assert _row(talkies, first["transcript_id"])[0]["text"] == "Ask Priya about the invoice."
    state = talkies.states[-1]
    assert (state["detail"], state["action"]) == ("On the clipboard", "remember_fix")


def test_nothing_is_deleted_where_it_cant_be_checked(talkies) -> None:
    first = dictate(talkies, "Ask Kriya about the invoice.")
    talkies.injector.front = "7"
    correct(talkies, "Delete that.")
    assert _row(talkies, first["transcript_id"])[0]["status"] == "pasted"
    assert talkies.states[-1]["message"] == "Not deleted"


def test_an_edit_of_the_whole_dictation(talkies) -> None:
    dictate(talkies, "Milk, eggs and bread.")
    correct(talkies, "Make that a list.")
    assert talkies.injector.field == "- Milk\n- Eggs\n- Bread"


def test_the_dictionary_spells_the_new_word(talkies) -> None:
    talkies.config.replacements = {"cube cuttle": "kubectl"}
    dictate(talkies, "Run cube cuddle get pods.")
    correct(talkies, "Cube control.")
    dictate(talkies, "Run cube cuddle get pods.")
    correct(talkies, "Cube cuttle.")
    assert talkies.injector.field.endswith("Run kubectl get pods.")


def test_nothing_is_recorded_with_nothing_to_correct(talkies) -> None:
    answer = talkies.handle({"command": "start", "mode": "dictation", "correct": True})
    assert not answer["ok"] and talkies.active is None
    assert talkies.states[-1]["message"] == "Nothing to correct yet"


def test_the_pill_shows_the_last_words_while_held(talkies) -> None:
    dictate(talkies, "I think that we should ask Kriya about the invoice today.")
    talkies.handle({"command": "start", "mode": "dictation", "correct": True})
    state = talkies._recording_state()
    talkies.handle({"command": "cancel"})
    content = pill_content(_normalise_state(state))
    assert content.live and content.glyph == "pencil"
    assert content.text == "…we should ask Kriya about the invoice today."


def test_another_programs_shortcut_leaves_no_trace(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    rows = len(talkies.store.recent(50))
    talkies.handle({"command": "start", "mode": "dictation", "correct": True})
    path = talkies.active.path
    talkies.handle({"command": "cancel", "dropped": True})
    assert talkies.states[-1] == {"status": "hidden"}
    assert len(talkies.store.recent(50)) == rows and not path.exists()


def test_a_plain_dictation_is_as_before(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    done = dictate(talkies, "Priya.")
    assert done["status"] == "pasted"
    assert talkies.injector.field == "Ask Kriya about the invoice.Priya."
    metadata = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])
    assert "spoken_edit" not in metadata


def test_a_picked_mode_and_a_question_wait_for_a_dictation(talkies) -> None:
    dictate(talkies, "Ask Kriya about the invoice.")
    talkies.modes.picked = "Everyday"
    correct(talkies, "Priya")
    assert talkies.modes.picked == "Everyday"


# ---- the pill --------------------------------------------------------------------------------


def shown(**state):
    return pill_content(_normalise_state(state))


def test_done_strikes_the_old_word() -> None:
    content = shown(kind="fixed", old="Kriya", message="Priya", action="undo_fix")
    assert content.text == "Kriya → Priya" and content.text[: content.struck] == "Kriya"
    assert (content.control_text, content.second) == ("Undo", "")
    assert content.auto_hide_ms == second_pill.AUTO_HIDE_MS["fixed"]


def test_which_one_shows_both_with_their_digits() -> None:
    content = shown(
        kind="choose",
        places=["Call Kriya first", "tell Kriya the"],
        action="choose_1",
        second_action="choose_2",
    )
    assert (content.control_text, content.second_text) == (
        "1  Call Kriya first",
        "2  tell Kriya the",
    )
    assert (content.action, content.second) == ("choose_1", "choose_2")


def test_long_words_are_cut_between_words() -> None:
    assert second_pill.short("the design team and the other team", 22) == "the design team and…"
    assert len(second_pill.short("x" * 90, 22)) <= 22
