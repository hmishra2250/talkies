import pytest

from talkies.cursor_fit import fit


@pytest.mark.parametrize(
    ("text", "before", "after", "expected"),
    [
        # the middle of a sentence
        ("And then we ship it.", "We test it ", " on Monday.", "and then we ship it"),
        ("And then we ship it.", "We test it", "", " and then we ship it."),
        ("The second one.", "I prefer this,", "", " the second one."),
        ("It’s ready.", "I think ", "", "it’s ready."),
        ("Don't wait.", "so ", "", "don't wait."),
        # a sentence of its own
        ("And then we ship it.", "", "", "And then we ship it."),
        ("And then we ship it.", "We test it.", "", " And then we ship it."),
        ("And then we ship it.", "We test it. ", " Then we rest.", "And then we ship it."),
        ("The end.", "Really?”", "", " The end."),
        ("The end.", "First line\n", "", "The end."),
        ("The first point.", "Notes\n- ", "", "The first point."),
        ("The first point.", "1. ", "", "The first point."),
        ("The first point.", "- [ ] ", "", "The first point."),
        # the full stop
        ("On Monday.", "We ship ", ", then rest.", "on Monday"),
        ("On Monday.", "We ship ", ".", "on Monday"),
        ("On Monday.", "We ship ", "\nNext line", "on Monday."),
        ("Is it ready?", "", " and tested", "Is it ready?"),
        ("Wait...", "", " and see", "Wait..."),
        ("At 5 p.m.", "We meet ", " on Monday", "at 5 p.m."),
        # spaces
        ("Hello.", "(", ")", "Hello"),
        ("Please.", "Say “", "”", "Please"),
        ("New words.", "old ", "text", "New words "),
        (", he said", "Yes", "", ", he said"),
        ("42", "Room", "", " 42"),
        ("readme", "https://example.org/", "", "readme"),
        ("main", "src/app.", "", "main"),
        ("Yes.", 'He said "no"', "", " Yes."),
        ("今天", "你好", "", "今天"),
        ("ठीक है।", "नमस्ते", "", " ठीक है।"),
    ],
)
def test_a_dictation_fits_the_text_around_it(text, before, after, expected) -> None:
    assert fit(text, before, after) == expected


@pytest.mark.parametrize(
    "text",
    ["Priya agrees", "GitHub is down", "API keys", "I agree", "I'm late", "NASA", "iPhone",
     "Will said so", "Mark it", "Next.js works", "X marks", "Kubernetes"],
)  # fmt: skip
def test_names_and_identifiers_keep_their_case(text: str) -> None:
    assert fit(text, "and then ", "") == text


def test_a_name_of_the_users_that_is_also_an_ordinary_word_keeps_its_case() -> None:
    assert fit("Now is down", "we heard ", "") == "now is down"
    assert fit("Now is down", "we heard ", "", keep=["Now"]) == "Now is down"
    assert fit("Our Place is full", "we heard ", "", keep=["Our Place"]) == "Our Place is full"


@pytest.mark.parametrize(("before", "after"), [(None, None), (None, ""), ("and ", None)])
def test_nothing_changes_when_the_field_cant_be_read(before, after) -> None:
    assert fit("The end.", before, after) == "The end."


def test_nothing_changes_inside_a_word_or_with_nothing_said() -> None:
    assert fit("The end.", "wor", "ld") == "The end."
    assert fit("  ", "word", "") == "  "


def test_a_lowercase_start_is_never_raised() -> None:
    assert fit("kubectl get pods", "", "") == "kubectl get pods"


def test_a_list_keeps_its_full_stops() -> None:
    assert fit("- one.\n- two.", "", " and more") == "- one.\n- two."
