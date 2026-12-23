"""The Exact profile: what was said comes back whole."""

import pytest

from talkies.exact import EXACT, exact_arguments, takes_code
from talkies.text import normalize_text, remove_hesitations


def exact(said: str, **words) -> str:
    return normalize_text(said, **exact_arguments(), **words)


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
        "Open the file.",
        "add the flag and rerun",
        "The line is 5 um wide.",
        "The word um should stay.",
        "Bullet point one is wrong.",
    ],
)
def test_nothing_said_is_lost(said: str) -> None:
    assert exact(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Um, open the file.", "Open the file."),
        ("Open the, uh, second file.", "Open the second file."),
        ("Open uh the second file", "Open the second file"),
        ("Run it again, um.", "Run it again."),
        ("The tests aren't flaky, uh, the runner is.", "The tests aren't flaky, the runner is."),
        ("Run it with dash dash dry run comma then push", "Run it with --dry-run, then push"),
        (
            "Rename camel case user id to snake case user id period New line Then, um, run it.",
            "Rename userId to user_id.\nThen, run it.",
        ),
        ("Um.", ""),
    ],
)
def test_only_hesitations_go_and_only_commands_change(said: str, written: str) -> None:
    assert exact(said) == written


def test_the_users_own_words_still_apply() -> None:
    out = exact(
        "Call cube control from type script, my sign off",
        replacements={"cube control": "kubectl"},
        vocabulary=["TypeScript"],
        snippets={"my sign off": "Thanks,\nSam"},
    )
    assert out == "Call kubectl from TypeScript, Thanks,\nSam"


def test_a_hesitation_inside_code_is_part_of_it() -> None:
    for kept in ("Open um.py please", "Call uh() twice", "Set um=1", "It said “um” twice"):
        assert remove_hesitations(kept) == kept


def test_every_cleanup_switch_is_decided() -> None:
    from talkies.cleanup import CLEANUP_SWITCHES

    assert set(CLEANUP_SWITCHES) <= set(EXACT)


def test_code_is_expected_in_terminals_and_editors_only() -> None:
    for app in ("Terminal", "iTerm2", "Ghostty", "Visual Studio Code", "Cursor", "kitty"):
        assert takes_code(app), app
    for app in ("Slack", "Mail", "Safari", "", None):
        assert not takes_code(app), app
