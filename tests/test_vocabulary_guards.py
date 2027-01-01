"""The dictionary spells the user's words, and leaves ordinary English that resembles them alone.

The guards come from Run 14 (talkies-experiments/run14-vocab); the sentences here are new and
invented, none of them that study's lines.
"""

import pytest

from talkies import text as text_module
from talkies.text import apply_vocabulary, normalize_text

WORDS = [
    *("Salesforce", "Dropbox", "Firebase", "Copilot", "Homebrew", "Basecamp", "Snowflake"),
    *("Postman", "Notion", "Docker", "Priya", "Kubernetes"),
    *("GitHub", "useEffect", "TypeScript", "OpenTelemetry", "PostgreSQL"),
]


@pytest.fixture(autouse=True)
def word_list(monkeypatch) -> None:
    """The same few words on every machine, in place of the system's list."""

    common = "motion the our team asked for a cellist hosted dinner last week today sales force"
    monkeypatch.setattr(text_module, "_COMMON", set(common.split()))
    monkeypatch.setattr(text_module, "_LISTED_NAMES", {"docherty"})


@pytest.mark.parametrize(
    "said",
    [
        # Lowercase words, apart or hyphenated, are English.
        "Our sales force doubled in March.",
        "Put the forms in the drop box by the door.",
        "They built a fire base above the river.",
        "The co-pilot read the checklist aloud.",
        "He sells home brew at the market.",
        "We walked back to base camp before dark.",
        "Sales force planning starts on Monday.",  # its capital only starts the sentence
        # Another word or name, not a misspelling of the user's.
        "We tried the Motion app for a week.",
        "I met Clara Portman at the station.",
        "Ask Mr. Dockes about the keys.",
        "Give it to Kriya Raman.",
    ],
)
def test_ordinary_english_is_not_turned_into_a_dictionary_word(said: str) -> None:
    assert apply_vocabulary(said, WORDS) == said


@pytest.mark.parametrize(
    ("heard", "written"),
    [
        # Heard as a name, a name it is.
        ("Export it from Sales Force tonight.", "Export it from Salesforce tonight."),
        ("The file is in Drop Box.", "The file is in Dropbox."),
        ("Ask Co-Pilot to write it.", "Ask Copilot to write it."),
        # Terms with a capital inside, or that start in lowercase, are still joined.
        ("Move the call into use effect.", "Move the call into useEffect."),
        ("It is written in type script.", "It is written in TypeScript."),
        ("Send traces to open telemetry.", "Send traces to OpenTelemetry."),
        ("Restore the Postgres QL dump.", "Restore the PostgreSQL dump."),
        # A misheard name on its own is still corrected.
        ("I asked Kriya about it.", "I asked Priya about it."),
        ("Push it to Jithub now.", "Push it to GitHub now."),
        ("Import it into Postmen today.", "Import it into Postman today."),
    ],
)
def test_the_users_own_words_are_still_spelled(heard: str, written: str) -> None:
    assert apply_vocabulary(heard, WORDS) == written


def test_the_guards_hold_without_a_system_word_list(monkeypatch) -> None:
    monkeypatch.setattr(text_module, "_COMMON", set())
    monkeypatch.setattr(text_module, "_LISTED_NAMES", set())
    for said in ("Our sales force doubled.", "The co-pilot slept.", "I met Clara Portman."):
        assert apply_vocabulary(said, WORDS) == said
    assert apply_vocabulary("I asked Kriya about it.", WORDS) == "I asked Priya about it."


def test_a_dictionary_of_thousands_changes_the_same_words() -> None:
    """An imported dictionary: each entry is looked for before its pattern is tried."""

    many = {f"Zorb{'abcdefghij'[i % 10]}{i:04}x": f"Zorb {i}" for i in range(3000)}
    many |= {"cube control": "kubectl", "STRASSE": "Straße", "ığdır": "Iğdır", "Kubectl get": "kg"}
    said = "Run Cube Control get in the strasse near IĞDIR and İzmir"
    assert normalize_text(said, replacements=many) == "Run kg in the Straße near Iğdır and İzmir"
    names = [*many.values(), "Kubernetes", "Priya"]
    assert normalize_text("we told Kriya about Kubernets today", vocabulary=names) == (
        "we told Priya about Kubernetes today"
    )


def test_several_of_a_joined_word_are_joined_too() -> None:
    words = ["subagent", "ClickUp", "Salesforce"]
    assert (
        apply_vocabulary("three sub agents and sub-agents", words)
        == "three subagents and subagents"
    )
    assert apply_vocabulary("one sub agent", words) == "one subagent"
    assert apply_vocabulary("our sales forces", words) == "our sales forces"


@pytest.mark.parametrize(
    ("said", "words"),
    [
        ("Use FooBar for this call.", ["FooBar", "Foobar"]),
        ("Use Foobar for this call.", ["FooBar", "Foobar"]),
        ("I asked Jose about it.", ["José", "Jose"]),
        ("I asked José about it.", ["José", "Jose"]),
        ("Send it to Open Telemetry.", ["OpenTelemetry", "Open Telemetry"]),
        ("Send it to OpenTelemetry.", ["OpenTelemetry", "Open Telemetry"]),
        ("Use foo bar for this call.", ["FooBar", "Foobar"]),
    ],
)
def test_competing_dictionary_spellings_do_not_choose_for_the_user(said, words) -> None:
    for listed in (words, words[::-1], set(words)):
        assert apply_vocabulary(said, listed) == said


@pytest.mark.parametrize(
    ("heard", "words"),
    [
        ("Kalina", ["Malina", "Dalina"]),
        ("Marina", ["Marisa", "Marita"]),
        ("Kriya", ["Priya", "Kriyo"]),
        ("Kithub", ["GitHub", "JitHub"]),
        ("Kubernets", ["Kubernetes", "Kubernet"]),
    ],
)
def test_similar_dictionary_names_need_a_clear_winner(heard, words) -> None:
    said = f"I asked {heard} about it."
    for listed in (words, words[::-1], set(words)):
        assert apply_vocabulary(said, listed) == said


def test_unambiguous_names_are_still_corrected_with_nearer_competitors_absent() -> None:
    assert apply_vocabulary("I asked Kriya about it.", ["Priya", "GitHub"]) == (
        "I asked Priya about it."
    )
    assert apply_vocabulary("Use Foo Bar here.", ["FooBar"]) == "Use FooBar here."
    assert apply_vocabulary("I asked Jose about it.", ["José"]) == "I asked José about it."


def test_an_explicit_dictionary_alias_can_choose_between_similar_names() -> None:
    assert (
        normalize_text(
            "I asked Kriya about it.",
            replacements={"Kriya": "Priya", "Kriyo": "Kriyo"},
            vocabulary=["Priya", "Kriyo"],
        )
        == "I asked Priya about it."
    )


@pytest.mark.parametrize(
    ("heard", "written"),
    [
        ("Run /code-review now", "Run /code-review now"),
        ("Run /Code-Review now", "Run /code-review now"),
        ("Run code review now", "Run /code-review now"),
        ("Edit .gitignore", "Edit .gitignore"),
        ("Look in my-docs/", "Look in my-docs/"),
    ],
)
def test_signs_that_are_there_already_are_not_written_twice(heard: str, written: str) -> None:
    assert apply_vocabulary(heard, ["/code-review", ".gitignore", "my-docs/"]) == written


def test_a_name_that_ends_in_a_sign_gets_its_capitals_and_one_sign() -> None:
    names = ["Acme Inc.", "Yahoo!", ".NET"]
    for heard, written in {
        "We met acme inc. Then left": "We met Acme Inc. Then left",
        "We met Acme inc. Then left": "We met Acme Inc. Then left",
        "We met acme inc yesterday": "We met Acme Inc. yesterday",
        "Search on yahoo! first": "Search on Yahoo! first",
        "Open example.net first": "Open example.net first",
    }.items():
        assert apply_vocabulary(heard, names) == written


@pytest.mark.parametrize("code", [False, True])
def test_a_replacement_that_begins_with_a_slash_is_written_once(code: bool) -> None:
    command = {"slash code review": "/code-review"}
    words = ["/code-review"]
    said = "run slash code review"
    written = normalize_text(said, replacements=command, vocabulary=words, code=code)
    assert written == "run /code-review"
