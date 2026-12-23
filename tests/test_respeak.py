"""Saying the right word: which place in the dictation it is for, over a set of invented ones
(respeak_cases.py). A wrong change is never allowed; the few it refuses, or asks about, where one
place was meant are named here, so that a change in how it hears shows up."""

from __future__ import annotations

import time

import pytest
from respeak_cases import FIFTH, FIRST, FOURTH, SECOND, SPELLINGS, THIRD

from talkies import respeak
from talkies.text import known_word

CASES = [*FIRST, *SECOND, *THIRD, *FOURTH, *FIFTH]
REFUSED = {
    "regex",
    "Oliver",
    "load",
    "hai",
    "Leigh",
    "nginx",
    "Carl",
    "Lyle",
    "San Diego",
}  # what was said, where it finds nothing
ASKED = {
    "gaya",
    "Siobhan, S I O B H A N",
    "lint",
    "weights",
    "Adithi",
    "Wednesday",
    "nineteen",
    "khatm",
}  # ... or two places

words_here = pytest.mark.skipif(not known_word("the"), reason="needs the system's word list")


def outcome(found: respeak.Found, text: str) -> str | tuple[str, ...] | None:
    if found.kind == respeak.COMMAND:
        return found.result.text if found.result.text != text else None
    if found.kind == respeak.CHANGE:
        return found.changes[0].text
    if found.kind == respeak.CHOOSE:
        return tuple(change.text for change in found.changes)
    return None


@words_here
@pytest.mark.parametrize(("kind", "text", "said", "wanted"), CASES, ids=range(len(CASES)))
def test_the_right_place_or_none(kind, text, said, wanted) -> None:
    got = outcome(respeak.match(said, text, spellings=SPELLINGS, raw=said), text)
    if said in ASKED and isinstance(got, tuple) and isinstance(wanted, str):
        assert wanted in got
    elif said in REFUSED and got is None:
        assert wanted is not None
    else:
        assert got == wanted


@words_here
def test_nothing_but_the_place_changes() -> None:
    for _kind, text, said, _wanted in CASES:
        for change in respeak.match(said, text, spellings=SPELLINGS).changes:
            assert change.text.startswith(text[: change.start])
            assert change.text.endswith(text[change.end :])
            assert text[change.start : change.end] == change.old


def test_the_dictionary_spells_the_new_word() -> None:
    text = "Store the file with the uploud client."
    found = respeak.match("upload client", text, spellings=["UploadClient"])
    assert found.changes[0].text == "Store the file with the UploadClient."


def test_a_name_heard_the_same_again_is_taken_from_the_dictionary() -> None:
    found = respeak.match("Kriya", "Ask Kriya about it.", spellings=["Priya", "Grafana"])
    assert found.changes[0].text == "Ask Priya about it."


def test_what_is_there_already_is_told_apart_from_nothing_found() -> None:
    assert respeak.match("invoice", "Send the invoice.").kind == respeak.SAME
    assert respeak.match("Priya", "Send the invoice.").kind == respeak.NONE


def test_too_many_places_say_how_many() -> None:
    found = respeak.match("Priya", "Kriya, Kriya and Kriya again.")
    assert (found.kind, found.why) == (respeak.NONE, "It fits in 3 places")


def test_two_places_are_told_apart_by_the_words_around_them() -> None:
    found = respeak.match("Priya", "Call Kriya first, then tell Kriya the plan.")
    assert [change.where for change in found.changes] == ["Call Kriya first", "tell Kriya the"]


def test_undo_goes_back_to_the_text_before() -> None:
    found = respeak.match("undo that", "Ask Priya.", previous="Ask Kriya.", raw="Undo that.")
    assert found.kind == respeak.COMMAND
    assert found.result.text == "Ask Kriya."


def test_words_in_another_script_are_placed_by_their_neighbours() -> None:
    text = "कल की meeting सोमवार को है"
    assert respeak.match("meeting मंगलवार को", text).changes[0].text == "कल की meeting मंगलवार को है"
    assert respeak.match("मंगलवार", text).kind == respeak.NONE


@words_here
def test_a_long_dictation_is_searched_quickly() -> None:
    text = " ".join(f"the {word} of" for word in ["window", "letter", "garden", "number"] * 100)
    started = time.perf_counter()
    respeak.match("the pull request number", f"{text} Kriya")
    assert time.perf_counter() - started < 5
