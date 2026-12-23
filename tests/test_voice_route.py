import pytest

from talkies.voice_route import (
    Ambiguous,
    Route,
    as_command,
    is_terminal,
    may_submit,
    resolve,
    route,
)

RUNNING = ["Slack", "Terminal", "Google Chrome", "Notes", "Code", "Mail", "Talkies", "Finder"]


@pytest.mark.parametrize(
    ("heard", "app", "text"),
    [
        ("Type in Slack, I'll be five minutes late.", "Slack", "I'll be five minutes late."),
        ("type in slack: the build is green", "Slack", "the build is green"),
        ("Type in Slack. The build is green.", "Slack", "The build is green."),
        ("Okay, write in Notes, buy milk and eggs.", "Notes", "buy milk and eggs."),
        ("Please type this into Chrome, weather in Pune", "Google Chrome", "weather in Pune"),
        ("In Terminal, git status.", "Terminal", "git status."),
        ("In the terminal, npm run build", "Terminal", "npm run build"),
        ("Type in VS Code, fix the parser", "Code", "fix the parser"),
        ("Type in the browser, train times", "Google Chrome", "train times"),
        ("Type in Slack \u2014 on my way", "Slack", "on my way"),
    ],
)
def test_words_said_for_an_app_go_there(heard, app, text) -> None:
    found = route(heard, RUNNING)
    assert isinstance(found, Route)
    assert (found.app, found.text) == (app, text)


@pytest.mark.parametrize(
    "heard",
    [
        "Let's discuss this in Slack tomorrow.",
        "Let's discuss this in Slack, tomorrow works.",
        "Put the meeting in Notes, please.",
        "Send it to Mail, then close it.",
        "Type in Slack I'll be late.",  # no pause: it could be anything
        "Type in Terminal.",
        "Type in Terminal, ...",
        "Type in Terminal, then press Enter.",
        "Type in Slack, Notes or Mail.",
        "In Slack, we have a channel for that.",
        "In Slack, I said Monday.",
        "In Terminal, you can run git status.",
        "In Terminal, the prompt is green.",
        "In Notes, there's a list.",
        "In Discord, five minutes late.",  # not running
        "In short, it works.",
        "In 2026, sales doubled.",
        "Typing Slack, hello.",
        "Type in Talkies, hello.",
        "He said type in Slack, hello.",
        "",
    ],
)
def test_everything_else_is_an_ordinary_dictation(heard) -> None:
    assert route(heard, RUNNING) is None


def test_a_name_two_running_apps_share_is_never_guessed() -> None:
    found = route("Type in the browser, train times", [*RUNNING, "Safari"])
    assert found == Ambiguous("browser", ("Google Chrome", "Safari"))
    found = route("In Terminal, git status", [*RUNNING, "Ghostty"])
    assert isinstance(found, Ambiguous)
    assert route("Type in Safari, train times", [*RUNNING, "Safari"]) == Route(
        "Safari", "train times", "Safari"
    )


def test_two_windows_of_one_app_are_one_app() -> None:
    assert resolve("Slack", ["Slack", "Slack"]) == "Slack"


def test_a_near_miss_or_a_beginning_is_not_a_name() -> None:
    assert resolve("Slac", RUNNING) is None
    assert resolve("Note", RUNNING) is None
    assert resolve("Black", RUNNING) is None
    assert resolve("", RUNNING) is None


def test_the_users_own_name_for_an_app() -> None:
    mine = {"work chat": "Slack", "notes": "Obsidian"}
    assert route("Type in work chat, on my way", RUNNING, mine) == Route(
        "Slack", "on my way", "work chat"
    )
    assert route("Type in Notes, on my way", RUNNING, mine) is None  # Obsidian isn't running
    assert route("Type in Notes, on my way", [*RUNNING, "Obsidian"], mine) == Route(
        "Obsidian", "on my way", "Notes"
    )


def test_a_command_loses_only_the_sentence_full_stop() -> None:
    assert as_command("git status.") == "git status"
    assert as_command("cd ..") == "cd .."
    assert as_command("ls -la") == "ls -la"
    assert is_terminal("iTerm2") and is_terminal("gnome-terminal-server")
    assert not is_terminal("Slack")


def test_return_is_not_pressed_in_the_same_breath_unless_allowed() -> None:
    assert may_submit(asked=True, routed=False, allowed=False)
    assert not may_submit(asked=True, routed=True, allowed=False)
    assert may_submit(asked=True, routed=True, allowed=True)
    assert not may_submit(asked=False, routed=True, allowed=True)
