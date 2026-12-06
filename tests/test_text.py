from talkies.text import normalize_text


def test_normalize_text_handles_spoken_layout_and_replacements() -> None:
    result = normalize_text(
        " hello   world new paragraph talkies new line done ",
        replacements={"talkies": "Talkies"},
    )
    assert result == "hello world\n\nTalkies\ndone"


def test_normalize_text_can_leave_spoken_commands_alone() -> None:
    result = normalize_text("a new line b", spoken_commands=False)
    assert result == "a new line b"


def test_fillers_are_removed_with_their_commas() -> None:
    from talkies.text import remove_fillers

    cases = {
        "Um, so we should ship it.": "So we should ship it.",
        "We should, um, ship it on Friday.": "We should ship it on Friday.",
        "I think, uh.": "I think.",
        "and uh then we left": "and then we left",
        "It works. Uh, mostly.": "It works. Mostly.",
        "Hmm... let me check.": "Let me check.",
        "Erm -- the numbers are fine": "The numbers are fine",
        "First line\nUm, second line": "First line\nSecond line",
        "Uhm, yes": "Yes",
    }
    for spoken, written in cases.items():
        assert remove_fillers(spoken) == written, spoken


def test_words_that_look_like_fillers_stay() -> None:
    from talkies.text import remove_fillers

    for kept in (
        "Take him to the ER now.",
        "Uh-huh, that's right.",
        "Uh-oh.",
        "A 5 mm screw.",
        "The umbrella and the hummus.",
        "Summer, user, her.",
    ):
        assert remove_fillers(kept) == kept


def test_normalize_text_removes_fillers_only_when_asked() -> None:
    assert normalize_text("Um, hello", fillers=True) == "Hello"
    assert normalize_text("Um, hello") == "Um, hello"
