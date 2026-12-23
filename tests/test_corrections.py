"""Taking words back: made only when it is certain, else the words stay exactly as said. An agent
understands "tabs, no, I mean spaces"; it can't recover what was erased."""

import pytest

from talkies.text import apply_backtrack, normalize_text


def _written(said: str) -> str:
    """As Everyday writes it."""

    return normalize_text(said, fillers=True, backtrack=True, tics=True, lists=True)


@pytest.mark.parametrize(
    "said",
    [
        # A tester's six.
        "Fix the login bug. Never mind the styling.",
        "If you find any dead code, delete that.",
        "Use tabs, no, I mean spaces.",
        "Delete the staging database, I mean the test database.",
        "Start the dev server on port 3000, wait 10 seconds, then run the end to end tests.",
        "Column 2 is too narrow, make it 300 pixels.",
        # "Never mind" with its object, in a condition, or running on.
        "Look at the parser. Never mind the tests for now.",
        "Never mind the lint warnings, just fix the type errors.",
        "Update the changelog. Never mind if the date is wrong.",
        "Never mind what the linter says, keep the any type.",
        "If the file is missing, never mind, just create it.",
        "Run the slow tests too, but if they time out, never mind.",
        "The cache may be empty. Never mind, just fill it.",
        "Only the README, never mind the docs.",
        "Never mind. Run the other test instead.",
        "Fix the login bug. Never mind… the styling can wait.",
        # What an agent is asked to delete, cancel or forget.
        "There's a stale lock file. Delete that.",
        "Find the old config file and delete that.",
        "Look for the unused import and delete that. Then run the linter.",
        "The nightly job is still running, please cancel that.",
        "There is a job running on staging. Cancel that.",
        "If there's a cached token, forget that.",
        "Forget that, let's go with the first option.",
        "There's a second paragraph about pricing. Strike that.",
        "Delete that. Then add the date.",
        "Cancel that.",
        # "I mean" before the words it corrects to, or in a sentence.
        "Rename the function to get user, I mean, fetch user.",
        "Put it in utils. I mean, helpers.",
        "Make the header sticky, I mean, not sticky, fixed.",
        "Deploy to production, no, I mean staging.",
        "It's done, I mean, almost done.",
        "I mean the staging server, not production.",
        "I mean you, not the bot.",
        "By Friday I mean Thursday evening.",
        # A wait, and a size or a time of its own.
        "Retry 3 times, wait 30 seconds between tries.",
        "Set the retries to 3, wait 5 seconds between them.",
        "Open the page at 1280, wait 500 milliseconds, then scroll.",
        "Step 1, wait 2 seconds.",
        "The meeting is at 3, make it 30 minutes.",
        "Set the font size to 14, make it 16 on mobile.",
        "The button is 40 pixels high, make it 48.",
        "The first 2 make it 5.",
        # "Actually" and "sorry" before a new sentence about the second one.
        "We have three environments, actually two are the same.",
        "The first request took 5 seconds, actually two of them did.",
        "The timeout is 30, actually 30 is too short.",
        "Set the ratio to 2, actually 1.5 is too small.",
        "Meet at 2 p.m., actually 3 p.m. is better.",
        "It should return 200, actually 201 for a create.",
        "We ship on Friday, actually Thursday is a holiday.",
        "Let's ship it Friday, actually Monday at noon works.",
        "Assign it to Tom, actually Priya is on leave.",
        "I met Sarah, actually Tom introduced us.",
        "I gave it to Priya, sorry Tom.",
        "Test it on Chrome, no Firefox.",
        "We ran 5, no, 2 failed.",
        # What stood between would be lost.
        "Book the room for Tuesday at 2, no, Wednesday.",
        "Set the timeout to 30 seconds, no, 60.",
        # Part of a longer number or name.
        "It costs twenty five, no, thirty dollars.",
        "It takes a hundred, no, two hundred.",
        "Put it on Google Drive, no, Dropbox.",
        "Assign it to John Smith, I mean Jane.",
        "Column 2, make it 300.",
        "Open Settings, make it Dark.",
        "I gave it to Priya, sorry, Tom, I forgot.",
        "Check with Sarah, actually Tom, can you do it?",
        "Use port 3000, actually 3001, if it is free.",
        # After a "not" the second is what holds, not what doesn't.
        "The port isn't 3000, actually 3001.",
        "It's not on Tuesday, no, Wednesday.",
        "Don't ask Tom, I mean Priya.",
    ],
)
def test_in_doubt_the_words_stay_as_said(said: str) -> None:
    assert apply_backtrack(said) == said
    assert _written(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Meet Tuesday, no, Wednesday.", "Meet Wednesday."),
        ("Move the call to Tuesday, no, Wednesday at 3.", "Move the call to Wednesday at 3."),
        ("Meet on Tuesday at 2, no, Wednesday at 3.", "Meet on Wednesday at 3."),
        ("Is that for Friday, no, Monday?", "Is that for Monday?"),
        ("Ship it today, actually tomorrow morning.", "Ship it tomorrow morning."),
        ("Why don't we meet Tuesday, no, Wednesday?", "Why don't we meet Wednesday?"),
        ("Let's say Tuesday, no wait, Wednesday.", "Let's say Wednesday."),
        ("Let's say Tuesday, no, I mean Wednesday.", "Let's say Wednesday."),
        ("Let's say Tuesday, wait, no, Wednesday.", "Let's say Wednesday."),
        ("Book it for March 3, no, April 4.", "Book it for April 4."),
        ("Book it for March 3rd, no, April 4th.", "Book it for April 4th."),
        ("Do it in the morning, no, afternoon.", "Do it in the afternoon."),
        ("Lunch at 2 p.m., actually 3 p.m.", "Lunch at 3 p.m."),
        ("Lunch at 2 p.m., actually 3 p.m. on Tuesday.", "Lunch at 3 p.m. on Tuesday."),
        ("Lunch at noon, or rather midnight.", "Lunch at midnight."),
        ("Port 3000, actually 3001.", "Port 3001."),
        ("Port 3000, wait, 3001.", "Port 3001."),
        ("We need 5 chairs, actually 6 chairs.", "We need 6 chairs."),
        ("Set padding to 8, make that 12.", "Set padding to 12."),
        ("Set the timeout to 30, no, 60 seconds.", "Set the timeout to 60 seconds."),
        ("Raise it from 3 to 5, sorry, 10.", "Raise it from 3 to 10."),
        ("Bump the version to 1.2.3, I mean 1.3.0.", "Bump the version to 1.3.0."),
        ("Meet at 2, no, 3, no, 4.", "Meet at 4."),
        ("I talked to Priya, sorry, Anna.", "I talked to Anna."),
        ("Assign it to Tom, no, Priya.", "Assign it to Priya."),
        ("Ask Tom, actually Priya.", "Ask Priya."),
        ("Assign it to John Smith, I mean Jane Doe.", "Assign it to Jane Doe."),
        ("Set the retries to 3, no, make it 5.", "Set the retries to 5."),
        ("Set the width to 8, make it 12, and test it.", "Set the width to 12, and test it."),
        (
            "Raise it from twenty to twenty five, no, thirty six.",
            "Raise it from twenty to thirty six.",
        ),
        ("Send it to John, I mean Jane from sales.", "Send it to Jane from sales."),
        # The whole sentence.
        ("Add a retry. Never mind. Just log the error.", "Just log the error."),
        ("Run the tests. Fix the lint. Never mind.", "Run the tests."),
        ("Lunch at noon, never mind.", ""),
        ("Lunch at noon. Never mind…", ""),
        ("Never mind.", ""),
        ("Delete the temp folder. Scratch that. Empty it.", "Empty it."),
        ("Lunch at noon, scratch that, dinner at six.", "Dinner at six."),
        ("Delete that.", ""),  # to Talkies: an edit of the dictation before (edits.py)
    ],
)
def test_a_certain_correction_is_made(said: str, written: str) -> None:
    assert apply_backtrack(said) == written
    assert _written(said) == written


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Can we move it to Friday, actually Monday question mark", "Can we move it to Monday?"),
        ("Meet at 2, actually 3 comma and bring it", "Meet at 3, and bring it"),
        ("Meet at 2, actually 3 full stop", "Meet at 3."),
    ],
)
def test_punctuation_said_aloud_ends_the_corrected_words(said: str, written: str) -> None:
    assert _written(said) == written


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("I mean, we could try it.", "We could try it."),
        ("I mean we could try it.", "We could try it."),
        ("It's slow. I mean, it works.", "It's slow. It works."),
        ("I mean, the tests pass.", "The tests pass."),
    ],
)
def test_i_mean_goes_only_as_a_mere_opening(said: str, written: str) -> None:
    assert normalize_text(said, tics=True) == written
