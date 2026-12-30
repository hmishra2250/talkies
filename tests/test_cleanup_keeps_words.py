"""What the cleanup must not take away or rearrange: found in real terminal dictations, told here
with invented sentences."""

import pytest

from talkies.text import normalize_text, remove_fillers, remove_hesitations, remove_verbal_tics

# ---- a word said twice ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        # Ends one clause and begins the next.
        "Once you find it it becomes easy",
        "If I tell you you can go ahead",
        "After we merge this this branch can go",
        "Give her her own login",
        "I asked if they use it it seems they do",
        # A verb or noun that does the same, with the comma heard or not.
        "If you need to stop, stop and ask",
        "If you need to stop stop and ask",
        "When the tests pass, pass the branch on",
        "Whatever you change change the docs too",
        "Whoever owns the cache, cache misses are theirs",
        # The particle of a verb, then a preposition.
        "Turn it on on Monday",
        "The page where you log in in the staging build",
        "Keep the branch it came in in case we need it",
        # Other languages say these twice all the time.
        "Nous nous retrouvons demain",
        "Si vous vous connectez au serveur",
        "Das ist die, die gestern kam",
    ],
)
def test_a_word_that_belongs_to_two_clauses_stays_twice(said: str) -> None:
    assert remove_verbal_tics(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("It it becomes easy", "It becomes easy"),
        ("And it it becomes easy", "And it becomes easy"),
        ("It fails because it, it needs a key", "It fails because it needs a key"),
        ("If you you change the port, restart it", "If you change the port, restart it"),
        ("When the the build fails, stop", "When the build fails, stop"),
        ("I I think we we should wait", "I think we should wait"),
        ("Open the, the second file", "Open the second file"),
        ("Go to to the root of of the repo", "Go to the root of the repo"),
        ("Run run the tests", "Run the tests"),
        ("We should check check the logs", "We should check the logs"),
        ("This this file is wrong", "This file is wrong"),
        ("Put it in in in the config", "Put it in in the config"),
    ],
)
def test_a_stumble_is_still_said_once(said: str, written: str) -> None:
    assert remove_verbal_tics(said) == written


def test_a_sign_said_twice_is_no_stumble() -> None:
    signs = "dash hyphen minus slash backslash dot equals star colon plus underscore ampersand pipe"
    for sign in signs.split():
        said = f"I I think the the line needs {sign} {sign} here"
        assert remove_verbal_tics(said) == f"I think the line needs {sign} {sign} here"


def test_a_flag_said_aloud_survives_the_tics() -> None:
    said = "Run npm test dash dash dry run"
    assert normalize_text(said, tics=True) == said
    assert normalize_text(said, tics=True, code=True) == "Run npm test --dry-run"


# ---- lists ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        # First, second and finally far apart, in what is only prose.
        "First, I looked at the parser because the error came from there. It turned out that the "
        "tokens were fine and the tree was fine as well. Second, I looked at the cache, which took "
        "most of the afternoon and told me nothing new. We talked about that at lunch. Finally, I "
        "found it in the config.",
        "First, let me say what I saw when I opened the page this morning and tried to log in with "
        "the new account that we made. Second, it is slow.",
        "I think first we should look at why the tests are slow on the runner and whether the "
        "cache is even used there, then second we can talk about the images, and finally the docs.",
    ],
)
def test_prose_that_counts_is_not_made_a_list(said: str) -> None:
    assert normalize_text(said, lists=True) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        (
            "First, run the tests. Second, fix the lint. Finally, push.",
            "1. Run the tests\n2. Fix the lint\n3. Push",
        ),
        (
            "There are two reasons. First, the parser reads the whole file before it starts, which "
            "is slow on the big ones we have here and in staging. Second, the cache is cold.",
            "There are two reasons:\n1. The parser reads the whole file before it starts, which is "
            "slow on the big ones we have here and in staging\n2. The cache is cold",
        ),
        (
            "It went well. First, we cut the roadmap in half and worked on three things for the "
            "whole of the quarter. Second, we planned each week. Third, we hired.",
            "It went well:\n1. We cut the roadmap in half and worked on three things for the "
            "whole of the quarter\n2. We planned each week\n3. We hired",
        ),
    ],
)
def test_items_close_together_or_announced_are_a_list(said: str, written: str) -> None:
    assert normalize_text(said, lists=True) == written


# ---- "um" and "er" are words in other languages --------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "Wir treffen uns um drei Uhr.",
        "Um drei Uhr ist es vorbei.",
        "Er kommt morgen um acht.",
        "Preciso de um café e um pão.",
        "Um momento, por favor.",
        "Er is een fout in de code.",
        "Hun er ikke her endnu.",
        "Det er en fejl.",
    ],
)
@pytest.mark.parametrize("clean", [remove_fillers, remove_hesitations])
def test_a_word_of_another_language_is_no_hesitation(clean, said: str) -> None:
    assert clean(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Um, open the file.", "Open the file."),
        ("So, uh, the Berlin office is, um, closed.", "So the Berlin office is closed."),
        ("Um.", ""),
        # What is never a word goes in any language.
        ("Wir treffen uns, uh, um drei Uhr.", "Wir treffen uns um drei Uhr."),
    ],
)
def test_hesitations_still_go(said: str, written: str) -> None:
    assert remove_fillers(said) == written


def test_the_language_chosen_in_settings_decides_where_the_words_cannot() -> None:
    assert normalize_text("Um momento", fillers=True, language="pt") == "Um momento"
    assert normalize_text("Um, momento", fillers=True, language="en") == "Momento"
    assert normalize_text("Er lacht", hesitations=True, fillers=True, language="de") == "Er lacht"


@pytest.mark.parametrize(
    "spelling", ["B E L L", "N O O R", "L L O Y D", "A B B A", "X Y Y Z", "X X T T"]
)
def test_repeated_letters_inside_a_spelled_name_survive_cleanup(spelling: str) -> None:
    said = f"Please use {spelling} here."
    assert normalize_text(said, tics=True, language="en") == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("I I need help", "I need help"),
        ("A A new name", "A new name"),
        ("I, I know", "I know"),
        ("I I see Pat", "I see Pat"),
        ("A a file", "A file"),
        ("Open the the file", "Open the file"),
    ],
)
def test_stumbles_outside_spellings_are_still_removed(said: str, written: str) -> None:
    assert remove_verbal_tics(said) == written
