"""Is "comma" the mark or the word? The table the rule was written against.

``WORDS`` are sentences about a command word, or that merely contain one: they come out as said.
``MARKS`` are commands: (said, written). Both lists were written before the rule was changed
(23 Dec 2026), and include the cases of the older tests; every sentence is invented.
"""

import pytest

from talkies.text import normalize_text, take_submit_command

WORDS = (
    # Named outright.
    "please explain the word comma",
    "Please explain the word comma.",
    "What does the word period mean here?",
    "The word colon has five letters.",
    "Why does it turn the word full stop into a dot?",
    "Print the words comma and period at the top.",
    "The word new line should stay as words.",
    "Write the words new paragraph in the heading.",
    "The variable is called period.",
    "The button is labelled question mark.",
    "Add a branch named semicolon.",
    'It wrote "comma" where I wanted the mark.',
    "The token ‘colon’ is missing from the table.",
    "Add `semicolon` to the list of tokens.",
    # Said, typed, pressed.
    "When I say comma, write the mark.",
    "If I say period I want the word, not the mark.",
    "You can say comma or period out loud.",
    "Say new line to start on the next row.",
    "She said comma, not colon.",
    "Press period to repeat the last change.",
    "Press comma twice.",
    "Type colon to open the command line.",
    "Type comma, then a space.",
    "How do you spell semicolon?",
    "How do I type em dash on a Mac?",
    "What's the shortcut for em dash?",
    # Worked on.
    "Replace every comma with a semicolon.",
    "Replace comma with semicolon in the parser.",
    "Change comma to semicolon.",
    "Don't convert question mark into a symbol.",
    "Don't use em dash in the copy.",
    "Try using semicolon instead of comma.",
    "Find the last semicolon.",
    "After each comma, add a space.",
    "Remove the semicolons.",
    "There are too many commas in this line.",
    "Add a question mark to the end of the title.",
    # A delimiter.
    "Split the string on comma.",
    "Split on comma, then trim each part.",
    "Split the log on new line.",
    "Set the delimiter to comma.",
    "The separator is semicolon by default.",
    "Should the separator be comma or semicolon?",
    "Comma is the default delimiter.",
    "Comma, colon and semicolon are all supported.",
    "Handle comma and period the same way.",
    "Is it a comma or a colon?",
    "The line ends with question mark.",
    "Use a comma separated list.",
    "Export comma separated values.",
    "Export comma-separated values.",
    "The file is semicolon delimited.",
    "It writes tab or comma separated files.",
    "Press the period key.",
    "The new line character is missing.",
    # One particular mark.
    "That's a comma splice.",
    "What does the question mark mean?",
    "The trailing comma in the header is deliberate.",
    "There is a trailing comma in the column list.",
    "There's an extra close paren on line nine.",
    "The open paren is never closed.",
    "Every open paren needs a close paren.",
    "Match each open quote with a close quote.",
    "This comma is in the wrong place.",
    "Remove that semicolon before you commit.",
    "The stack trace ends in dot dot dot, and nothing else.",
    "Write it without commas.",
    # Another meaning altogether.
    "The trial period ends Friday.",
    "Wait for the grace period, then pay.",
    "It ran for a two week period.",
    "Over a long period of time it drifts.",
    "The billing period starts on Monday.",
    "He was screened for colon cancer.",
    "She loves a good period drama.",
    "He is a quote unquote expert.",
    # Layout words as things and names (older tests).
    "The New Line Cinema logo appears first.",
    "New Line is the name of the poetry night my friend runs.",
    "Can you put a new line under each of the names?",
    "Counsel asked us to start a new paragraph at the indemnity clause.",
    "The file has a line break inside a quoted field.",
)

MARKS = {
    # The older tests.
    "Hello comma how are you question mark": "Hello, how are you?",
    "Hello, comma, how are you? Question mark.": "Hello, how are you?",
    "ship it period then, tell Sam exclamation point.": "ship it. Then, tell Sam!",
    "Agenda colon budget comma hiring": "Agenda: budget, hiring",
    "She said open quote hello close quote and left period.": "She said “hello” and left.",
    "Bring snacks open paren chips or fruit close paren period": "Bring snacks (chips or fruit).",
    "Dear Sam comma new line thanks for the notes full stop": "Dear Sam,\nthanks for the notes.",
    "Well dot dot dot maybe": "Well… maybe",
    "Done. New paragraph. Next topic.": "Done.\n\nNext topic.",
    "Line one next line line two": "Line one\nline two",
    "First line new line second line": "First line\nsecond line",
    "Where is it from question mark": "Where is it from?",
    "Is this a question question mark": "Is this a question?",
    "Please log in period": "Please log in.",
    "Come in comma sit down": "Come in, sit down",
    # After a word that can end a clause as well as begin a noun.
    "After that comma we shipped it": "After that, we shipped it",
    "I like that period": "I like that.",
    "Can you do this question mark": "Can you do this?",
    "Use this colon npm run build": "Use this: npm run build",
    "First comma open the file": "First, open the file",
    "At the same time comma check the logs": "At the same time, check the logs",
    "If they are the same comma merge them": "If they are the same, merge them",
    "I told her comma then I left": "I told her, then I left",
    "No comma that's the wrong file": "No, that's the wrong file",
    "They cost five dollars each comma plus tax": "They cost five dollars each, plus tax",
    "It works every time period": "It works every time.",
    "The app is free period": "The app is free.",
    "We are still waiting period": "We are still waiting.",
    "One way or another comma we ship today": "One way or another, we ship today",
    # A letter, not an article.
    "Option A comma option B": "Option A, option B",
    "Compare plan A comma plan B and plan C": "Compare plan A, plan B and plan C",
    # Verbs of saying and typing whose object came earlier, or that need none.
    "As I said comma the tests pass": "As I said, the tests pass",
    "I'd say comma let's wait": "I'd say, let's wait",
    "He said colon we are done": "He said: we are done",
    "Here is what to type colon npm install": "Here is what to type: npm install",
    "What should I type question mark": "What should I type?",
    "Which one should we use question mark": "Which one should we use?",
    "It's easy to use comma fast and small": "It's easy to use, fast and small",
    "I have nothing to add period": "I have nothing to add.",
    "If you want comma we can wait": "If you want, we can wait",
    "What is it called question mark": "What is it called?",
    "In other words comma it failed": "In other words, it failed",
    "Type npm test comma then push": "Type npm test, then push",
    "Press escape comma then save": "Press escape, then save",
    # Plain ones.
    "Add milk comma eggs comma and bread period": "Add milk, eggs, and bread.",
    "Use tabs comma not spaces": "Use tabs, not spaces",
    "The build is green semicolon ship it": "The build is green; ship it",
    "Some of them open paren two close paren failed": "Some of them (two) failed",
    "So we can use that comma right question mark": "So we can use that, right?",
    "Fix it now exclamation mark": "Fix it now!",
    # A mark right after the word for one.
    "Explain the word comma period": "Explain the word comma.",
    "Is it the word period question mark": "Is it the word period?",
    "Remove the comma comma then run it": "Remove the comma, then run it",
    # The escape: "literal" keeps the word that follows, and goes.
    "Use literal comma between the names": "Use comma between the names",
    "It is spelled literal period": "It is spelled period",
    "Write literal new line at the end": "Write new line at the end",
    "Literal question mark goes in the title": "Question mark goes in the title",
    "Say literal comma comma then stop": "Say comma, then stop",
}


@pytest.mark.parametrize("said", WORDS)
def test_a_mark_that_is_talked_about_stays_a_word(said: str) -> None:
    assert normalize_text(said) == said


@pytest.mark.parametrize(("said", "written"), MARKS.items())
def test_a_mark_that_is_said_as_a_command_is_written(said: str, written: str) -> None:
    assert normalize_text(said) == written


@pytest.mark.parametrize(
    "said",
    [
        "Open .env and check the port.",
        "Run git add . and commit it.",
        "cd .. and list the files",
        "Type :wq to leave.",
        "Whisper models are single .bin files.",
        "Keep .gitignore as it is.",
    ],
)
def test_a_mark_that_begins_a_name_keeps_the_space_before_it(said: str) -> None:
    assert normalize_text(said, fillers=True, tics=True, backtrack=True, lists=True) == said


@pytest.mark.parametrize(
    "said",
    [
        "The dialog closes when I press enter.",
        "Nothing happens if you press enter",
        "Write the words press enter",
        "It should say press enter.",
        "Submit the form after you hit return.",
        "The button is called press enter",
        "Add a test for press enter.",
        "Add a keyboard handler for press enter.",
        "Close on press escape and submit on press enter.",
        "Fix the bug with press enter.",
        "Handle press enter.",
        "Test press enter.",
    ],
)
def test_press_enter_that_is_talked_about_never_sends(said: str) -> None:
    assert take_submit_command(said) == (said, False)


def test_press_enter_still_sends() -> None:
    assert take_submit_command("Run the tests press enter") == ("Run the tests", True)
    assert take_submit_command("Run the tests and press enter.") == ("Run the tests", True)
    assert take_submit_command("Run the test press enter") == ("Run the test", True)
    assert take_submit_command("Turn it on, press enter") == ("Turn it on", True)
    assert take_submit_command("Turn it on and press enter") == ("Turn it on", True)
    # Said after a pause it is the command, whatever came before.
    assert take_submit_command("That is what I say. Press enter.") == ("That is what I say.", True)


def test_the_literal_escape_leaves_the_ordinary_word_alone() -> None:
    for said in ("It is a literal comma.", "The value is a string literal."):
        assert normalize_text(said) == said
    assert normalize_text("Pass a string literal comma then a number") == (
        "Pass a string literal, then a number"
    )
    # With spoken commands off nothing is a command, so there is nothing to escape.
    assert normalize_text("Use literal comma", spoken_commands=False) == "Use literal comma"


def test_no_sign_of_the_marking_is_left_behind() -> None:
    for said in (*WORDS, *MARKS):
        assert "\u2060" not in normalize_text(said) and "\u2061" not in normalize_text(said)
