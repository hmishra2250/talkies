"""Names that begin with a dot keep the space before it, through the whole Standard cleanup."""

import pytest
from test_service import service

from talkies.cleanup import LEVEL_SWITCHES, CleanupProfile
from talkies.config import Config
from talkies.edits import parse


@pytest.fixture
def clean(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    config = Config()
    for switch, on in LEVEL_SWITCHES["standard"].items():
        setattr(config.behavior, switch, on)
    profile = CleanupProfile.from_config(config, "dictation")
    return lambda said: instance._normalised(
        said, profile, app_name="Terminal", context=["Redis", "PyTorch"]
    )


@pytest.mark.parametrize(
    "said",
    [
        "Put it in the .env file.",
        "Add .gitignore and .zshrc to it.",
        "Set the opacity to .5 please.",
        "It fails on .NET and in .github/workflows.",
        "Run ./build.sh and then cd .. again.",
        "Run git add . and commit.",
        "Edit .env, .envrc and .zshrc.",
        "Is it .env? No, .env.local.",
    ],
)
def test_it_is_left_as_it_was_heard(clean, said: str) -> None:
    assert clean(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        # Where a cleanup takes something out just before it.
        ("Um, open the .env file.", "Open the .env file."),
        ("The, uh, .env file is wrong.", "The .env file is wrong."),
        ("It is, you know, .gitignore that is wrong.", "It is .gitignore that is wrong."),
        ("Open the .env comma then the .zshrc period", "Open the .env, then the .zshrc."),
        # And a mark that is loose is still closed up.
        ("Is it here , or there ?", "Is it here, or there?"),
        ("That is all , um .", "That is all."),
    ],
)
def test_a_space_is_closed_up_only_before_a_mark(clean, said: str, written: str) -> None:
    assert clean(said) == written


def test_a_spoken_edit_keeps_it_too() -> None:
    edit = parse("change .env to .env.local")
    assert edit is not None
    assert ".env" in str(edit) and ".env.local" in str(edit)
