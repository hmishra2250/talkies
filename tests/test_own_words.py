"""The user's own words checked against the sound: where they may have been said, the sum over the
frames, and how a change is written. The model itself is tried in docs/benchmark.md."""

from __future__ import annotations

import itertools
import math
import threading
from types import SimpleNamespace

import pytest

from talkies import own_words
from talkies.own_words import Pieces, places, total

WORDS = ("Supabase", "Cursor", "Claude", "Vercel", "Stack Overflow", "Kestrevo", "kubectl")


def near(text: str, words: tuple[str, ...] = WORDS) -> list[tuple[str, str]]:
    return [(place.heard, word) for place in places(text.split(), words) for _, word in place.near]


@pytest.fixture(autouse=True)
def few_ordinary_words(monkeypatch):
    """The system's word list, which a small Linux has not."""

    said = (
        "the a move cursor in cloud to region stack overflow happens when versal is by way get pods"
        " i use and launch deploy our on we orbit lane so call with"
    )
    known = set(said.split())
    monkeypatch.setattr(own_words, "known_word", known.__contains__)
    monkeypatch.setattr(own_words, "common_word", known.__contains__)
    own_words._one_ordinary.cache_clear()
    own_words._worth_it.cache_clear()
    yield
    own_words._one_ordinary.cache_clear()
    own_words._worth_it.cache_clear()


def test_a_word_that_is_none_is_compared_with_the_users():
    assert near("we use superbase, and deploy") == [("superbase,", "Supabase")]


def test_ordinary_words_with_other_letters_are_never_the_users():
    assert near("move the cloud to a region") == []


def test_ordinary_words_with_the_same_letters_are_compared():
    assert near("move the cursor") == [("cursor", "Cursor")]
    assert near("a stack overflow happens") == [("stack overflow", "Stack Overflow")]


def test_a_name_that_is_also_a_word_counts_only_inside_a_sentence():
    assert near("we deploy to Versal") == [("Versal", "Vercel")]
    assert near("Versal is by the way") == []


def test_a_name_of_two_words_counts_only_with_two_capitals_inside_a_sentence():
    words = ("Orbilane", "Sowie")
    assert near("a call with Orbit Lane.", words) == [("Orbit Lane.", "Orbilane")]
    assert near("move the orbit lane", words) == near("move the Orbit lane", words) == []
    assert near("We deploy. Orbit Lane is on", words) == []
    assert near("a call, So I use", words) == []  # "I" has a capital wherever it stands


def test_a_word_that_is_right_already_is_left_alone():
    assert near("we use Supabase and Supabase's") == []
    assert near("a call with Ana", ("Anna",)) == [("Ana", "Anna")]
    assert near("a call with Ana", ("Anna", "Ana")) == []  # listed, if too short to listen for


def test_no_place_goes_across_a_comma():
    assert near("a stack, overflow happens") == []


def test_a_small_word_doesnt_take_the_capital_of_a_sentence():
    assert near("Kubectl get pods") == []
    assert near("i use Kubectl") == [("Kubectl", "kubectl")]


@pytest.mark.parametrize("word", ["by the way", "Vue", "ana@kestrevo.example", "a/b/cd", "20250"])
def test_what_isnt_listened_for(word):
    assert not own_words._worth_it(word)


def test_several_hundred_words_find_the_same():
    more = tuple(f"Zq{a}x{b}vv" for a, b in itertools.product("abcdefghij", repeat=2))
    assert near("we use superbase", (*more, *WORDS)) == [("superbase", "Supabase")]


@pytest.mark.parametrize(
    ("heard", "word", "allowed"),
    [
        ("we use cursor", "Cursor", own_words.SAME_LETTERS),
        ("we use Versal", "Vercel", own_words.NAME_OR_WORD),
        ("we use cloud", "Claude", -math.inf),
    ],
)
def test_how_much_a_word_may_cost(heard, word, allowed):
    place = own_words.Place(2, 1, heard.split()[2], ((0.9, word),))
    assert own_words._allowed(heard.split(), place, 0.9, word) == allowed


def test_the_more_alike_the_more_a_word_may_cost():
    place = own_words.Place(2, 1, "superbase", ((0.9, "Supabase"),))
    texts = ["we", "use", "superbase"]
    far, close = (own_words._allowed(texts, place, a, "Supabase") for a in (0.75, 0.95))
    assert own_words.NO_WORD < far < close


def test_the_sum_is_over_every_way_the_pieces_can_lie():
    """Against all ways written out by hand, for a stretch of three frames."""

    import numpy as np

    steps, frames, pieces = [0, 1, 2], 3, 2
    chance = np.random.default_rng(7)
    emit, blank = (np.log(chance.uniform(0.1, 0.4, (1, frames, pieces + 1))) for _ in range(2))
    lasting = np.log(chance.dirichlet([1, 1, 1], (1, frames, pieces + 1)))

    def ways(t: int, u: int) -> float:
        if t >= frames:
            return 1.0 if u == pieces else 0.0
        found = 0.0
        for k, step in enumerate(steps):
            moved = math.exp(lasting[0, t, u, k])
            if step:
                found += math.exp(blank[0, t, u]) * moved * ways(t + step, u)
            if u < pieces:
                found += math.exp(emit[0, t, u]) * moved * ways(t + step, u + 1)
        return found

    assert total(emit, blank, lasting, [pieces], steps)[0] == pytest.approx(math.log(ways(0, 0)))


def test_a_shorter_spelling_isnt_changed_by_a_longer_one_beside_it():
    import numpy as np

    chance = np.random.default_rng(3)
    emit, blank = (np.log(chance.uniform(0.1, 0.4, (2, 5, 4))) for _ in range(2))
    lasting = np.log(chance.dirichlet([1, 1, 1], (2, 5, 4)))
    both = total(emit, blank, lasting, [1, 3], [0, 1, 2])
    alone = total(emit[:1, :, :2], blank[:1, :, :2], lasting[:1, :, :2], [1], [0, 1, 2])
    assert both[0] == pytest.approx(alone[0])


def test_a_word_is_written_in_the_fewest_pieces():
    pieces = Pieces(["<unk>", "▁", "▁Su", "pa", "base", "b", "a", "s", "e", "▁Supa"])
    assert pieces.ways("Supabase")[0] == (9, 4)
    assert pieces.ways("Qdrant") == ()
    assert [word.text for word in pieces.words([9, 4, 2, 3])] == ["Supabase", "Supa"]


def test_the_possessive_and_the_comma_stay():
    assert own_words._with_marks("superbase's,", "Supabase") == "Supabase's,"
    assert own_words._with_marks('"superbase",', "Supabase") == '"Supabase",'


def test_words_are_listened_for_only_inside_and_on_one_thread():
    seen = []
    hear = own_words.checked(
        lambda sound: seen.append((sound, own_words.wanted())), lambda: ["Ana"]
    )
    with own_words.listening_for(["Kestrevo", "Kestrevo"]):
        other = threading.Thread(target=lambda: seen.append(own_words.wanted()))
        other.start()
        other.join()
        hear("sound")
        assert own_words.wanted() == ("Kestrevo",)
    assert seen == [(), ("sound", ("Ana",))] and own_words.wanted() == ()
    assert own_words.checked(None, lambda: []) is None


def test_a_change_takes_the_time_of_what_it_replaces():
    pytest.importorskip("parakeet_mlx")
    from talkies.parakeet import _rewritten

    def token(start: float) -> SimpleNamespace:
        return SimpleNamespace(id=0, text=" a", start=start, end=start + 0.5, confidence=0.8)

    tokens = [token(0.0), token(1.0), token(1.5), token(2.0)]
    change = own_words.Change(1, 3, (1, 2), "a a", "Supabase")
    new = _rewritten(tokens, [change], ["▁a", "▁Supa", "base"])
    assert [piece.text for piece in new] == [" a", " Supa", "base", " a"]
    assert [piece.start for piece in new] == [0.0, 1.0, 1.5, 2.0] and new[2].end == 2.0


@pytest.mark.parametrize(
    ("said", "word"),
    [
        ("we use an API here", "APIs"),
        ("we call the API is", "APIs"),  # "the API is down"
        ("we use a PaaS", "APIs"),
        ("we use CPUs", "GPUs"),
        ("we use HTTPS", "HTTP"),
        ("we use https", "HTTP"),
        ("we use KCB", "KCD"),  # abbreviations nobody listed here
        ("we use JSON", "Jason"),
        ("we use GPT-4", "GPT-5"),
        ("we use Kestrevo 2", "Kestrevo 3"),
        ("we use Kestrev", "Kestrev 3"),
        ("we use Deploying", "Deploy"),  # "the Computing Foundation"
        ("we use Cloud", "Clouds"),
    ],
)
def test_a_term_of_its_own_is_never_the_users(said, word):
    assert near(said, (word,)) == []


@pytest.mark.parametrize(
    ("said", "word"),
    [
        ("we use the CNC F", "CNCF"),
        ("we use Apis", "APIs"),
        ("we use JRA", "Jira"),  # an abbreviation of nothing, and a name
        ("we use kestr QA", "Kestrqa"),  # two letters can be a piece of one
        ("we use Clouding", "Cloude"),  # "Claude in Chrome": a name has no other endings
        ("we use GPT 5", "GPT-5"),
    ],
)
def test_the_users_abbreviations_are_still_listened_for(said, word):
    assert [found for _heard, found in near(said, (word,))] == [word]


def test_in_another_language_a_word_is_most_likely_a_word():
    german = "das ist auf Dauer besser und nicht so"
    assert near(german, ("Bauer",)) == []
    assert near("das ist nicht von Tomas Baur und", ("Tomas Bauer",)) == [
        ("Tomas Baur", "Tomas Bauer")
    ]
    assert near("não é para uma claudia que não", ("Claudie",)) == []
    assert near("não é para uma Claudia que não", ("Claudie",)) == [("Claudia", "Claudie")]
    assert near("as no superbase", WORDS) == [("superbase", "Supabase")]  # too little to tell
