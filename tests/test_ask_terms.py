"""Words as Ask compares them: Indic scripts whole, names of code whole, Go apart from "go", and
a word found in the other script or under another name."""

from __future__ import annotations

import pytest

from talkies import synonyms
from talkies.terms import MAX_TERMS, question_terms, stem, term_hits, words
from talkies.translit import across


def _keys(text: str) -> list[str]:
    return [word.key for word in words(text)]


# Questions


@pytest.mark.parametrize(
    ("question", "written"),
    [
        ("लॉन्च की तारीख क्या है?", ["लॉन्च", "तारीख"]),
        ("भुगतान कब तक होगा?", ["भुगतान"]),
        ("मीटिंग में बजट के बारे में क्या तय हुआ?", ["बजट", "तय"]),
        ("website ka launch kab hai?", ["website", "launch"]),
        ("Vendor ne payment ke baare mein kya bola tha?", ["Vendor", "payment"]),
        ("বাজেট কত?", ["বাজেট", "কত"]),
        ("பட்ஜெட் எவ்வளவு", ["பட்ஜெட்", "எவ்வளவு"]),
        ("ಬಜೆಟ್ ಎಷ್ಟು", ["ಬಜೆಟ್", "ಎಷ್ಟು"]),
    ],
)
def test_a_word_in_an_indian_language_is_one_word(question: str, written: list[str]) -> None:
    from talkies.terms import question_words

    assert [word.written for word in question_words(question)] == written


@pytest.mark.parametrize(
    ("question", "terms"),
    [
        ("Do we use C++ or C#?", ["use", "c++", "c#"]),
        ("F# vs .NET", ["f#", ".net"]),
        ("JS or TS?", ["js", "ts"]),
        ("What about AI and ML?", ["ai", "ml"]),
        ("UX, QA, PR and CI", ["ux", "qa", "pr", "ci"]),
        ("Is it R or Python?", ["R", "python"]),
        ("the Q3 plan for v2", ["q3", "plan", "v2"]),
        ("Who is on IT?", ["IT"]),
        ("is it done with us?", []),
        ("what did R&D say?", ["r&d"]),
        ("the lunch at 3 pm", ["lunch", "3"]),  # no product manager
    ],
)
def test_short_names_are_searched_for(question: str, terms: list[str]) -> None:
    assert question_terms(question) == terms


def test_names_joined_by_dots_and_hyphens_are_one_word_and_their_parts() -> None:
    [word] = words("node.js")
    assert word.key == stem("nodejs") and word.parts == ("node", "js")
    [word] = words("auth-service")
    assert word.parts == (stem("auth"), stem("service"))
    assert words("worker_v2")[0].parts == ("worker", "v2")
    assert words("3.5")[0].key == "3.5"
    # Punctuation at the end of a sentence isn't part of the last word.
    assert _keys("It runs on .NET.") == _keys("it runs on .net")


@pytest.mark.parametrize(
    "said",
    [
        "Is it written in Go?",
        "is it written in go?",
        "Go or Rust",
        "are we moving to Go?",
        "we port it from Go to Rust",
        "the Go service",
        "our golang worker",
        "The Go one took two days.",
    ],
)
def test_go_the_language(said: str) -> None:
    assert "golang" in _keys(said)


@pytest.mark.parametrize(
    "said",
    [
        "Go ahead.",
        "Should we go with React?",
        "We go live on Monday.",
        "OK. Go and ask her.",
        "let's go to Delhi",
        "How did it go?",
        "GO LIVE DATE",
    ],
)
def test_go_the_verb(said: str) -> None:
    assert "golang" not in _keys(said)


def test_a_name_spelled_out_aloud_is_the_name() -> None:
    assert "c++" in _keys("we rewrote it in C plus plus")
    assert "c#" in _keys("the c sharp client")
    assert ".net" in _keys("on dot net eight")


def test_forms_of_a_word_are_one() -> None:
    for forms in (
        ("ship", "ships", "shipped", "shipping"),
        ("release", "releases", "released", "releasing"),
        ("policy", "policies"),
        ("decide", "decided", "decides", "deciding"),
        ("pay", "paid", "pays"),
        ("PR", "PRs"),
        ("तारीख", "तारीखें", "तारीखों"),
        ("लॉन्च", "लांच"),
    ):
        assert len({key for form in forms for key in _keys(form)}) == 1, forms
    # And these are not.
    assert _keys("news") != _keys("new") and _keys("bus") != _keys("bu")


def test_a_long_question_is_searched_by_its_first_distinctive_words() -> None:
    question = " ".join(f"topic{i}" for i in range(30))
    assert len(question_terms(question)) == MAX_TERMS


# The same word in the other script


@pytest.mark.parametrize(
    ("roman", "hindi"),
    [
        ("launch", "लॉन्च"),
        ("payment", "पेमेंट"),
        ("vendor", "वेंडर"),
        ("budget", "बजट"),
        ("server", "सर्वर"),
        ("tareekh", "तारीख"),
        ("bhugtan", "भुगतान"),
    ],
)
def test_a_word_is_known_in_the_other_script(roman: str, hindi: str) -> None:
    from talkies.fold import fold
    from talkies.terms import regular

    assert across(roman).fullmatch(regular(fold(hindi)))
    assert across(regular(fold(hindi))).fullmatch(roman)


def test_another_word_is_not_taken_for_it() -> None:
    from talkies.terms import regular

    for roman, hindi in (("budget", "बाज़ार"), ("payment", "पानी"), ("server", "सवेरा")):
        assert not across(roman).fullmatch(regular(hindi)), (roman, hindi)


# Other names


def test_synonyms_go_both_ways_and_say_how_close_they_are() -> None:
    ship, release = (stem("ship"),), (stem("release"),)
    assert synonyms.others(ship)[release] is False  # related
    assert ship in synonyms.others(release)
    assert synonyms.others(("js",))[(stem("javascript"),)] is True  # the same thing
    assert synonyms.others(("zebra",)) == {}


@pytest.mark.parametrize(
    ("asked", "said", "hits"),
    [
        ("the launch date", "We launched. The dates moved, the launch did not.", 3),
        ("लॉन्च की तारीख", "लॉन्च की तारीख बदल गई", 2),
        ("C++ or Rust?", "C is fine, but the parser is in C++", 1),
        ("Rewrite it in Go", "Let's go, everyone is going", 0),
        ("Rewrite it in Go", "I would rewrite the worker in Go", 2),
        ("AI budget", "We aim to say it again", 0),
        ("auth", "Authentication is in auth-service", 2),
        ("", "Anything at all", 0),
    ],
)
def test_terms_are_counted_as_words_of_what_was_said(asked: str, said: str, hits: int) -> None:
    assert term_hits(said, question_terms(asked)).total() == hits
