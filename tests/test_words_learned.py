"""The dictionary: a word fixed in a long meeting is offered, and what it wrote already stays."""

from __future__ import annotations

import random
import time

import pytest

from talkies.text import _replace_words, changed_words, learn_corrections

# ---- learning -----------------------------------------------------------------------------------

SOUNDS = [
    *("the", "build", "release", "screen", "harbor", "meeting", "schedule", "and", "with", "from"),
    *("that", "this", "plan", "budget", "numbers", "would", "people", "going", "really", "yeah"),
    *("so", "we", "think", "about", "it", "every", "time", "because", "they", "asked"),
]


def _long(words: int = 20_000) -> list[str]:
    chance = random.Random(4)
    return [chance.choice(SOUNDS) for _ in range(words)]


def test_a_word_fixed_in_a_long_meeting_is_offered_soon() -> None:
    said = _long()
    for at, heard in ((9, "Kriya"), (10_000, "plimsey"), (19_990, "grafanna")):
        said[at] = heard
    fixes = {"Kriya": "Priya", "plimsey": "Plimsy", "grafanna": "Grafana"}
    fixed = [fixes.get(word, word) for word in said]
    offered = [{"heard": heard, "written": written} for heard, written in fixes.items()]
    learn_corrections("a Kriya", "a Priya")  # the system's word list is read once
    began = time.process_time()  # its own work, however busy the computer is
    assert learn_corrections(" ".join(said), " ".join(fixed)) == offered
    assert time.process_time() - began < 0.5
    one = [*said]
    one[10_000] = "Plimsy"
    assert learn_corrections(" ".join(said), " ".join(one)) == [offered[1]]


def test_other_changes_to_a_long_meeting_do_not_hide_the_word() -> None:
    said = _long()
    said[15_000] = "Kriya"
    fixed = [*said[:3_000], "well", *said[3_100:9_000], *said[9_001:15_000], "Priya"]
    fixed += said[15_001:]
    assert learn_corrections(" ".join(said), " ".join(fixed)) == [
        {"heard": "Kriya", "written": "Priya"}
    ]


def test_a_long_meeting_written_anew_teaches_nothing_and_takes_no_time() -> None:
    said, other = _long(), [f"{word}s" for word in reversed(_long())]
    began = time.process_time()  # its own work, however busy the computer is
    assert learn_corrections(" ".join(said), " ".join(other)) == []
    assert time.process_time() - began < 1


def test_what_changed_is_all_that_changed() -> None:
    chance = random.Random(5)
    for _ in range(3_000):
        old = [chance.choice("abc") for _ in range(chance.randint(0, 40))]
        new = [*old]
        for _ in range(chance.randint(0, 5)):
            at = chance.randint(0, len(new))
            typed = [chance.choice("abcd") for _ in range(chance.randint(0, 3))]
            new[at : at + chance.randint(0, 3)] = typed
        i = j = 0
        for tag, i1, i2, j1, j2 in changed_words(old, new):
            assert old[i:i1] == new[j:j1]
            assert (tag == "insert", tag == "delete") == (i1 == i2, j1 == j2)
            i, j = i2, j2
        assert old[i:] == new[j:]


# ---- the dictionary, applied to what it has written already --------------------------------------

CLOUD = {"Plimsy": "Plimsy Cloud"}


@pytest.mark.parametrize(
    ("replacements", "said", "written"),
    [
        (CLOUD, "On Plimsy now", "On Plimsy Cloud now"),
        (CLOUD, "On Plimsy Cloud now", "On Plimsy Cloud now"),
        (CLOUD, "on plimsy cloud, and plimsy", "on Plimsy Cloud, and Plimsy Cloud"),
        (CLOUD, "Plimsy's build, Plimsy Cloud's", "Plimsy Cloud's build, Plimsy Cloud's"),
        (CLOUD, "Plimsy Clouds", "Plimsy Cloud Clouds"),  # another word
        ({"Cloud": "Plimsy Cloud"}, "the Plimsy cloud", "the Plimsy Cloud"),
        ({"Mendel": "Mendel's"}, "Mendel and Mendel’s", "Mendel's and Mendel's"),
        # The heard form of one in what another writes: that one was asked for as it is.
        ({**CLOUD, "cloud": "Claude"}, "Plimsy and cloud", "Plimsy Cloud and Claude"),
        ({"cloud": "Claude", **CLOUD}, "plimsy cloud", "Plimsy Cloud"),
        ({"Sen": "Sen Roy", "Kriya": "Priya Sen"}, "Kriya, Sen", "Priya Sen, Sen Roy"),
        # What one writes is the whole of what another hears: both, in either order.
        ({"Priya": "Priya Sen", "Kriya": "Priya"}, "Kriya", "Priya Sen"),
        ({"Kriya": "Priya", "Priya": "Priya Sen"}, "Kriya", "Priya Sen"),
        ({"C": "C++"}, "in C and C++", "in C++ and C++"),
    ],
)
def test_the_dictionary_twice_is_the_dictionary_once(replacements, said, written) -> None:
    assert _replace_words(said, replacements) == written
    assert _replace_words(written, replacements) == written


def test_any_words_twice_are_those_words_once() -> None:
    """Words heard, written in any others. Not those that only name one another (Bo as Cy and Cy
    as Bo go round for ever), nor phrases that what is written makes with the words beside it."""

    chance = random.Random(11)
    words = ["ada", "Bo", "cy", "Dee"]

    def some(most: int) -> str:
        return " ".join(chance.choice(words) for _ in range(chance.randint(1, most)))

    for _ in range(3_000):
        entries = {some(1): some(3) for _ in range(chance.randint(1, 3))}
        entries = {heard: to for heard, to in entries.items() if to not in entries}
        once = _replace_words(some(6), entries)
        assert _replace_words(once, entries) == once, entries


def test_words_that_go_round_in_circles_are_replaced_once() -> None:
    circle = {"Bo": "Cy", "Cy": "Dee", "Dee": "Bo Cy"}
    assert len(_replace_words("Dee and Bo", circle).split()) < 8  # and do not grow
