"""The Exact cleanup: what was said comes back whole."""

from dataclasses import fields, replace

import pytest
from test_service import service

from talkies.cleanup import CLEANUP_SWITCHES, EXACT, CleanupProfile
from talkies.config import Config
from talkies.text import remove_hesitations


@pytest.fixture
def exact(tmp_path, monkeypatch):
    """Cleaned as the daemon cleans a dictation into a terminal, with everything else on."""

    instance = service(tmp_path, monkeypatch)
    everything = CleanupProfile(
        **{f.name: True for f in fields(CleanupProfile) if f.type == "bool"},
        snippets={"my sign off": "Thanks, Sam"},
        styles={"code": "formal"},
        transforms={"Terminal": "Make it rhyme"},
    )

    def clean(said: str, **more) -> str:
        profile = replace(everything, **EXACT, **more)
        return instance._normalised(said, profile, app_name="Terminal", context=None)

    return clean


@pytest.mark.parametrize(
    "said",
    [
        # Each of these loses or changes words at Standard, or in a styled app.
        "There is an old config file. Delete that.",
        "If the branch is stale, cancel that.",
        "Use port 3000, actually 3001 if it is taken.",
        "The check should be like the one in the parser.",
        "You know the function I mean, the slow one.",
        "I mean the second test, not the first.",
        "It returns false false true for that input.",
        "Yeah, and then yeah again in the log.",
        "First, run the tests. Second, fix the lint. Third, commit.",
        "Hmm is a valid reply here.",
        "Name it with an er suffix.",
        "The word um should stay.",
        "add the flag and rerun",
        "The line is 5 um wide.",
        "Bullet point one is wrong.",
        "End it with my sign off.",
    ],
)
def test_nothing_said_is_lost(exact, said: str) -> None:
    assert exact(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Um, open the file, uh, twice.", "Open the file, twice."),
        ("Open the, uh, second file.", "Open the second file."),
        ("Open uh the second file", "Open the second file"),
        ("Run it again, um.", "Run it again."),
        ("The tests aren't flaky, uh, the runner is.", "The tests aren't flaky, the runner is."),
        ("Um.", ""),
    ],
)
def test_only_um_and_uh_go(exact, said: str, written: str) -> None:
    assert exact(said) == written


def test_a_hesitation_inside_code_is_part_of_it() -> None:
    for kept in ("Open um.py please", "Call uh() twice", "Set um=1", "It said “um” twice"):
        assert remove_hesitations(kept) == kept


def test_marks_code_and_the_users_dictionary_are_written_as_they_should_be(exact) -> None:
    assert (
        exact("Run it with dash dash dry run comma then push") == "Run it with --dry-run, then push"
    )
    assert exact("Rename camel case user id to snake case user id period") == (
        "Rename userId to user_id."
    )
    assert exact("Explain the word comma") == "Explain the word comma"
    assert exact("Call cube control", replacements={"cube control": "kubectl"}) == "Call kubectl"


def test_it_decides_every_cleanup_switch_and_names_no_other_field() -> None:
    names = {f.name for f in fields(CleanupProfile)}
    assert set(CLEANUP_SWITCHES) <= set(EXACT) <= names
    # Left as the user has them: their own words, a key press, and the letters Hindi is written in,
    # which change no word.
    kept = {"replacements", "press_enter_command", "file_mentions", "language", "latin_hindi"}
    assert names - set(EXACT) == kept | {
        "rewrite",
        "local_model",
        "writes",
        "look_over",
    }  # a mode's own: Exact has none


def test_code_said_aloud_is_a_switch_of_its_own_and_off() -> None:
    config = Config()
    assert not CleanupProfile.from_config(config, "dictation").spoken_code
    config.behavior.spoken_code = True
    assert CleanupProfile.from_config(config, "dictation").spoken_code
    # In a meeting or a voice note it is what somebody said.
    assert not CleanupProfile.from_config(config, "meeting").spoken_code
    assert not CleanupProfile.from_config(config, "note").spoken_code
