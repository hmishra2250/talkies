"""Names Talkies keeps writing several ways, found in invented dictations."""

import pytest

from talkies import misspelled
from talkies import text as text_module
from talkies.misspelled import DICTIONARY, FIXED, GUESS, TOOL, Dictated, find
from talkies.tool_names import TOOL_NAMES

ENGLISH = """
the a an and about after again ask asked at be board build cache came can change cloud code deploy
down every fails fine front end he here in is it later look lunch mash met move now of on open
parser please post put read ready really release restart right said same send service she slow
some start still tests that then this to today tonight we week when with word wrote yesterday you
works working write written written up us use uses was went were what will would your my our man
hub lab graph draw great meet meeting monday morning note notes page plan point question run saw
"""


@pytest.fixture(autouse=True)
def word_list(monkeypatch) -> None:
    """Every machine's own word list is different, or missing."""

    monkeypatch.setattr(text_module, "_COMMON", set(ENGLISH.split()))
    monkeypatch.setattr(text_module, "_LISTED_NAMES", {"marta", "martha", "thomas"})
    _forget()
    yield
    monkeypatch.undo()
    _forget()


def _forget() -> None:
    for cached in (misspelled._everyday, misspelled._odd):
        cached.cache_clear()


def said(*lines: str, fixed: dict[int, str] | None = None) -> list[Dictated]:
    """Each on a day of its own."""

    fixed = fixed or {}
    return [
        Dictated(line, fixed.get(index, line), f"2026-12-{index + 1:02}", index in fixed)
        for index, line in enumerate(lines)
    ]


def forms(offer) -> dict[str, int]:
    return {form.written: form.count for form in offer.forms}


TOMASZ = said(
    "Ask Tomash about the release.",
    "We asked Tomaz about the tests.",
    "Send it to Tomash today.",
    "I met Tomasch at lunch.",
    "Tomaz wrote the parser.",
)


class TestFinding:
    def test_a_name_in_several_spellings_is_a_guess(self) -> None:
        (offer,) = find(TOMASZ)
        assert (offer.source, offer.name) == (GUESS, "Tomash")
        assert forms(offer) == {"Tomaz": 2, "Tomasch": 1}
        assert offer.repairs == 3

    def test_the_dictionary_knows_the_name_but_not_its_forms(self) -> None:
        (offer,) = find(TOMASZ, {"Tomasz": "Tomasz"}, ["Tomasz"])
        assert (offer.source, offer.name) == (DICTIONARY, "Tomasz")
        assert forms(offer) == {"Tomash": 2, "Tomaz": 2, "Tomasch": 1}

    def test_forms_the_dictionary_has_are_not_offered_again(self) -> None:
        known = {"tomash": "Tomasz", "Tomaz": "Tomasz", "Tomasch": "Tomasz"}
        assert find(TOMASZ, known, ["Tomasz"]) == []

    def test_a_tool_is_spelled_as_it_should_be(self) -> None:
        (offer,) = find(
            said(
                "Deploy it to versel tonight.",
                "The Versel build fails again.",
                "Then open Vercel and look.",
            )
        )
        assert (offer.source, offer.name, offer.right) == (TOOL, "Vercel", 1)
        assert offer.repairs == 2

    def test_a_name_in_pieces(self) -> None:
        (offer,) = find(
            said(
                "Restart the cube cuddle service.",
                "Then use cube cuddle again.",
                "You can use kubectl to look.",
            )
        )
        assert offer.name == "kubectl" and forms(offer) == {"cube cuddle": 2}

    def test_a_fix_made_by_hand_gives_the_spelling_even_in_lowercase(self) -> None:
        (offer,) = find(
            said(
                "Restart the zorbix service.",
                "The zorbix cache is slow.",
                "Look at the zorbicks page.",
                "Start zorbicks again.",
                fixed={0: "Restart the zorbyx service."},
            )
        )
        assert (offer.source, offer.name) == (FIXED, "zorbyx")
        assert forms(offer) == {"zorbix": 2, "zorbicks": 2}

    def test_the_most_repairs_come_first_and_the_list_is_short(self) -> None:
        few = said("Open versel.", "Move it to versel.", "The Versel page is down.")
        offers = find([*few, *TOMASZ, *TOMASZ, *TOMASZ])
        assert [offer.name for offer in offers] == ["Tomash", "Vercel"]
        assert len(find([*few, *TOMASZ], limit=1)) == 1


class TestOrdinaryWords:
    READ_IS = ("The read is cache is slow.", "Put it in the read is cache.", "Restart read is now.")

    def test_a_form_made_of_ordinary_words_is_told_apart(self) -> None:
        (offer,) = find(said(*self.READ_IS, "Redis is slow.", "Look at Redis again."))
        assert offer.name == "Redis" and offer.repairs == 0
        assert [(form.written, form.ordinary) for form in offer.forms] == [("read is", True)]

    def test_and_says_nothing_about_a_name_nobody_uses(self) -> None:
        assert find(said(*self.READ_IS)) == []


class TestNotOffered:
    @pytest.mark.parametrize(
        "lines",
        [
            # One spelling, however often.
            ("Ask Zorbix now.", "Ask Zorbix again.", "Zorbix is slow.", "Open Zorbix."),
            # The same word with another ending.
            ("We Zorbix it.", "He Zorbixes it.", "Zorbixed again.", "Still Zorbixing it."),
            # Spacing alone, of what is no known name.
            ("The front end is slow.", "Our frontend is slow.", "The front end again."),
            # Two people whose names are both listed.
            ("Ask Marta now.", "Ask Martha now.", "Marta said so.", "Martha said so."),
            # Lowercase words that sound alike are words of the trade, not names.
            ("The blorp is slow.", "A blurp here.", "Look at the blorp.", "Look at the blurp."),
            # A path, an address or an identifier is written as it should be.
            ("Open src/Tomash now.", "See Tomaz.py again.", "See @Tomasch now.", "Use Tomaz_x."),
        ],
    )
    def test_what_is_no_misspelling(self, lines: tuple[str, ...]) -> None:
        assert find(said(*lines)) == []

    def test_too_little_to_go_by(self) -> None:
        assert find(TOMASZ[:2]) == []
        assert find([]) == []
        same_day = [Dictated(item.heard, item.text, "2026-12-01") for item in TOMASZ]
        assert find(same_day) == []

    def test_another_language(self) -> None:
        german = said(
            "Ich treffe Tomash heute Abend wieder.",
            "Heute kommt Tomaz nicht mehr dazu.",
            "Danach fragt Tomasch wieder nach.",
            "Vielleicht kennt Tomash diese Leute.",
        )
        assert find(german) == []

    def test_what_was_turned_down(self) -> None:
        assert find(TOMASZ, refused=["Tomash", "Tomaz", "tomasch"]) == []
        (offer,) = find(TOMASZ, {"Tomasz": "Tomasz"}, ["Tomasz"], refused=["Tomaz"])
        assert forms(offer) == {"Tomash": 2, "Tomasch": 1}

    def test_without_a_word_list_nothing_is_guessed(self, monkeypatch) -> None:
        monkeypatch.setattr(text_module, "_COMMON", set())
        monkeypatch.setattr(text_module, "_LISTED_NAMES", set())
        _forget()
        assert find(TOMASZ) == []


def test_the_tools_are_no_ordinary_words() -> None:
    assert len(TOOL_NAMES) == len(set(TOOL_NAMES))
    assert all(name == name.strip() and 0 < len(name.split()) < 4 for name in TOOL_NAMES)
    for word in ("Linear", "Notion", "Slack", "Cursor", "Render", "Vault"):
        assert word not in TOOL_NAMES
