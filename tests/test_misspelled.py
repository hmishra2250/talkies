"""Names Talkies keeps writing several ways, found in invented dictations."""

import pytest

from talkies import misspelled
from talkies import text as text_module
from talkies.misspelled import DICTIONARY, FIXED, GUESS, TOOL, Dictated, find
from talkies.tool_names import ALSO_SAID, TOOL_NAMES, UNTOLD
from talkies.trade_words import TRADE_WORDS

ENGLISH = """
the a an and about after again ask asked at be board build cache came can change cloud code deploy
down every fails fine front end he here in is it later look lunch mash met move now of on open
parser please post put read ready really release restart right said same send service she slow
some start still tests that then this to today tonight we week when with word wrote yesterday you
works working write written written up us use uses was went were what will would your my our man
claw click git hands hub lab rabbit graph draw great meet meeting monday morning note notes
page plan point question run saw sandbox home brew cast roll sales force flow there their each
ask express wide from which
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
    for cached in (misspelled._everyday, misspelled._odd, misspelled._like_a_trade_word):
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


class TestLongerNames:
    """ "Grafana" is known, and so is "Grafana Cloud"."""

    KNOWN = ("Grafana", "Grafana Cloud")

    def found(self, *lines: str) -> dict[str, dict[str, int]]:
        offers = find(said(*lines), {name: name for name in self.KNOWN}, self.KNOWN)
        return {offer.name: forms(offer) for offer in offers}

    def test_one_that_begins_with_another_is_found_as_a_whole(self) -> None:
        found = self.found(
            "Look at grafanna clout again.",
            "Then open grafanna clout.",
            "Restart grafanna clout today.",
            "The grafanna page is slow.",
        )
        assert found == {"Grafana": {"grafanna": 4}, "Grafana Cloud": {"grafanna clout": 3}}

    def test_a_small_word_after_it_is_no_part_of_it(self) -> None:
        found = self.found(
            "Then give Grafana Cloud a page.",
            "Look, Grafana Cloud a week later.",
            "Look at the grafanna clout a week later.",
            "Then open grafanna clout.",
            "Restart grafanna clout today.",
        )
        assert found["Grafana Cloud"] == {"grafanna clout": 3}

    def test_nor_is_the_word_after_a_name_that_no_longer_one_begins_with(self) -> None:
        lines = ("Look at Vercel clout again.", "Then Vercel clout here.", "Vercel clout today.")
        assert self.found(*lines) == {}


def test_every_form_is_offered_however_many() -> None:
    heard = "Zerbina Zirbina Zurbina Zorbena Zorbana Zarbina Zorbeena Zorbinna Zorrbina Sorbina"
    lines = [f"Ask {name} again." for name in heard.split()]
    (offer,) = find(said(*lines), {"Zorbina": "Zorbina"}, ["Zorbina"])
    assert set(forms(offer)) == set(heard.split()) and offer.repairs == 10


class TestTheGuess:
    """Every use of the right spelling would be made wrong by a wrong guess."""

    def often(self, *spelled: tuple[str, int]) -> list[Dictated]:
        return said(*(f"Ask {name} again." for name, count in spelled for _ in range(count)))

    @pytest.mark.parametrize("rare", ["ZerbinA", "ZerBina", "ZERBINA"])
    def test_a_rare_capital_inside_does_not_beat_the_spelling_used_most(self, rare: str) -> None:
        (offer,) = find(self.often(("Zorbina", 5), (rare, 3)))
        assert (offer.source, offer.name, offer.right) == (GUESS, "Zorbina", 5)
        assert forms(offer) == {rare: 3}

    def test_it_decides_between_two_used_equally(self) -> None:
        (offer,) = find(self.often(("Zorbina", 3), ("ZerBina", 3)))
        assert offer.name == "ZerBina"
        (offer,) = find(self.often(("Zorbina", 3), ("ZERBINA", 3)))  # shouted, not spelled
        assert offer.name == "Zorbina"


class TestOrdinaryWords:
    READ_IS = ("The read is cache is slow.", "Put it in the read is cache.", "Restart read is now.")

    def test_a_form_made_of_ordinary_words_is_told_apart(self) -> None:
        (offer,) = find(said(*self.READ_IS, "Redis is slow.", "Look at Redis again."))
        assert offer.name == "Redis" and offer.repairs == 0
        assert [(form.written, form.ordinary) for form in offer.forms] == [("read is", True)]

    def test_a_form_that_takes_the_small_word_beside_a_name(self) -> None:
        """Ticked, it would write "Roland" for "Rolla and"."""

        lines = ("Ask Rowland again.", "Then Rowland said so.")
        beside = ("Then ask Rolla and you again.", "Then Rolla and Marta said so.")
        (offer,) = find(said(*lines, *beside), {"Roland": "Roland"}, ["Roland"])
        assert [(form.written, form.count, form.ordinary) for form in offer.forms] == [
            ("Rowland", 2, False),
            ("Rolla and", 2, True),
        ]

    @pytest.mark.parametrize(
        ("name", "phrase"),
        [("OpenCode", "open code"), ("OpenHands", "open hands"), ("ClickUp", "click up")],
    )
    def test_a_tool_whose_name_is_two_words_with_a_meaning(self, name: str, phrase: str) -> None:
        """It is offered, as it may be the tool, and not ticked, as it may not."""

        lines = (f"Then {phrase} here.", f"Look, {phrase} again.", f"When we {phrase} today.")
        assert find(said(*lines[:2])) == []
        for more in ((), (f"Then ask {name} again.", f"Look at {name} today.")):
            (offer,) = find(said(*lines, *more))
            assert offer.name == name and offer.repairs == 0
            assert [(form.written, form.ordinary) for form in offer.forms] == [(phrase, True)]

    def test_unless_the_recogniser_takes_it_for_a_name(self) -> None:
        """ "Click Up", with both its capitals. "Open API" is an API that is open."""

        lines = ("Then use {} again.", "Look at {} here.", "Now start {} today.")
        (offer,) = find(said(*(line.format("Click Up") for line in lines)))
        assert (offer.name, offer.repairs) == ("ClickUp", 3)
        (offer,) = find(said(*(line.format("open API") for line in lines)))
        assert (offer.name, offer.repairs) == ("OpenAPI", 0)

    def test_it_is_ranked_by_all_its_uses(self) -> None:
        lines = [f"Then {phrase} here." for phrase in ["open code"] * 6 + ["git hub"] * 5]
        offers = find(said(*lines))
        assert [(offer.name, offer.repairs) for offer in offers] == [("OpenCode", 0), ("GitHub", 5)]

    @pytest.mark.parametrize(
        ("name", "phrase"),
        [("GitHub", "git hub"), ("CodeRabbit", "code rabbit"), ("GraphQL", "graph ql")],
    )
    def test_but_not_one_that_can_only_be_the_name(self, name: str, phrase: str) -> None:
        """ "Git" and "hub" are words as well, but nobody says them together for anything else."""

        lines = (f"Then use {phrase} again.", f"Look at {phrase} here.", f"Start {phrase} today.")
        (offer,) = find(said(*lines))
        assert (offer.name, offer.repairs) == (name, 3)

    def test_and_says_nothing_about_a_name_nobody_uses(self) -> None:
        assert find(said(*self.READ_IS)) == []


# What is said of a tool, and what the same two words are said for otherwise.
MEANT = {
    "ClickUp": (
        "Look at the click up page.|Put it in click up today.|Then use click up here.",
        "Then click up here.|You can click up again.|Look, to click up there is slow.",
    ),
    "CodeSandbox": (
        "Open it in code sandbox again.|Look at it on code sandbox.|Then use code sandbox here.",
        "Then start a code sandbox.|Look at the code sandbox again.|Open it in our code sandbox.",
    ),
    "Homebrew": (
        "Then use home brew here.|Look at it with home brew.|The build is from home brew.",
        "Then ask for a home brew.|The home brew is here.|Give me your home brew again.",
    ),
    "Raycast": (
        "Open it from ray cast.|Look at it in ray cast.|Then use ray cast here.",
        "Then start a ray cast here.|Look at the ray cast.|Each ray cast is slow.",
    ),
    "Rollup": (
        "Then build it with roll up.|The build is slow in roll up.|We use roll up here.",
        "Then roll up here.|We roll up again today.|You can roll up the page.",
    ),
    "Salesforce": (
        "Look at it in sales force.|The page is from sales force.|Then use sales force here.",
        "Then ask the sales force.|Our sales force is here.|Look at their sales force again.",
    ),
    "Webflow": (
        "Look at the page in web flow.|Then use web flow here.|We build it with web flow.",
        "Look at the web flow again.|Then start a web flow.|Our web flow is slow.",
    ),
}
# Here the same words come before both, so nothing is ticked.
NOT_TOLD = {
    "OpenAPI": (
        "Look at it in open API.|Then use open API here.|Build the page from open API.",
        "Then build it with open API here.|Give it an open API.|The page is from an open API.",
    ),
    "OpenCode": (
        "Look at it in open code.|Then use open code here.|Start it from open code.",
        "Then open code and look.|Build it with open code.|The page is from open code.",
    ),
    "OpenHands": (
        "Look at it in open hands.|Then use open hands here.|Start it with open hands.",
        "Then ask with open hands.|Give with open hands.|Look, with open hands again.",
    ),
}


class TestTheToolOrTheWords:
    def test_all_ten_are_tried(self) -> None:
        assert {*MEANT, *NOT_TOLD} == ALSO_SAID and set(NOT_TOLD) == UNTOLD

    @pytest.mark.parametrize("name", MEANT)
    def test_the_words_before_tell(self, name: str) -> None:
        tool, words = (lines.split("|") for lines in MEANT[name])
        for lines, ticked in ((tool, 3), (words, 0), (tool + words, 0), (tool * 2 + words, 6 + 3)):
            (offer,) = find(said(*lines))
            assert (offer.name, offer.repairs) == (name, ticked), lines

    @pytest.mark.parametrize("name", NOT_TOLD)
    def test_or_the_user_is_asked(self, name: str) -> None:
        for lines in NOT_TOLD[name]:
            (offer,) = find(said(*lines.split("|")))
            assert (offer.name, offer.repairs) == (name, 0)

    def test_two_that_tell_are_not_enough(self) -> None:
        (offer,) = find(said("Look at it in click up.", "Then use click up.", "Click up again."))
        assert (offer.name, offer.repairs) == ("ClickUp", 0)


class TestAWordOfItsOwn:
    """A codec is also what a recogniser makes of Codex."""

    RIGHT = ("Then ask Codex again.", "Look at Codex today.")

    @pytest.mark.parametrize("word", ["codec", "codecs"])
    def test_a_codec_is_told_by_the_word_before(self, word: str) -> None:
        sound = (f"Look at the {word} here.", f"Which {word} is it?", f"Start the {word} again.")
        tool = (f"Look at it in {word}.", f"Then use {word} here.", f"Build it with {word} again.")
        (offer,) = find(said(*sound, *self.RIGHT))
        assert (offer.name, forms(offer), offer.repairs) == ("Codex", {word: 3}, 0)
        (offer,) = find(said(*tool, *self.RIGHT))
        assert (offer.name, forms(offer), offer.repairs) == ("Codex", {word: 3}, 3)
        assert find(said(*sound)) == []  # with no Codex anywhere, a codec is a codec

    @pytest.mark.parametrize(
        ("word", "name"),
        [("Jennings", "Jenkins"), ("Sybase", "Supabase"), ("Shapiro", "Zapier")],
    )
    def test_a_person_or_a_brand_is_not_ticked(self, word: str, name: str) -> None:
        lines = (f"Look at it with {word}.", f"Then ask {word} again.", f"It is from {word}.")
        assert find(said(*lines)) == []
        (offer,) = find(said(*lines, f"Then use {name} here.", f"Start {name} again."))
        assert (offer.name, forms(offer), offer.repairs) == (name, {word: 3}, 0)

    @pytest.mark.parametrize("word", ["webpage", "Astro", "expresses", "widest"])
    def test_a_word_that_is_right_is_not_offered(self, word: str) -> None:
        lines = (f"Look at the {word} here.", f"Then the {word} again.", f"The {word} is there.")
        assert find(said(*lines)) == []


def test_a_verb_before_a_name_is_no_part_of_it() -> None:
    """Written for "go claud code", the name would take the "go" with it."""

    lines = ("Then go claud code again.", "We go claud code here.", "Now go claud code today.")
    (offer,) = find(said(*lines), {"Claude Code": "Claude Code"}, ["Claude Code"])
    assert (offer.name, forms(offer)) == ("Claude Code", {"claud code": 3})


def test_talkies_is_one_of_the_names() -> None:
    lines = ("Look at it in talkeys.", "Then use talkeys here.", "Start talkeys again.")
    (offer,) = find(said(*lines))
    assert (offer.name, offer.source, offer.repairs) == ("Talkies", "tool", 3)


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
            # Words of the trade are no misheard tools: OAuth is not Auth0.
            ("Use oauth here.", "The OAuth page.", "Then OAuth again.", "Look at oauth now."),
            # Nor is a misheard one: this is "webhook", and no Webpack.
            ("The webook fails.", "Look at the webook.", "Restart the webook.", "A webook again."),
            # A path, an address or an identifier is written as it should be.
            ("Open src/Tomash now.", "See Tomaz.py again.", "See @Tomasch now.", "Use Tomaz_x."),
        ],
    )
    def test_what_is_no_misspelling(self, lines: tuple[str, ...]) -> None:
        assert find(said(*lines)) == []

    @pytest.mark.parametrize(
        ("name", "lines"),
        [
            ("Claude", ("Then run gcloud here.", "The gcloud page.", "Look at gcloud again.")),
            ("Reddit", ("Look at the readout.", "The readout page.", "Then a readout again.")),
            # An address said aloud holds nobody's name.
            (
                "Tomasz",
                (
                    "Write to tomash at example.com.",
                    "Then write tomaz at example dot com.",
                    "Then tomasch at example.org.",
                    "Then tomash at example dot org again.",
                ),
            ),
        ],
    )
    def test_nor_for_a_name_in_the_dictionary(self, name: str, lines: tuple[str, ...]) -> None:
        assert find(said(*lines), {name: name}, [name]) == []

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


def test_words_of_the_trade_are_no_tools() -> None:
    """A tool in both lists could never be found: what sounds like it would be the word."""

    assert TRADE_WORDS.isdisjoint(misspelled.squashed(name) for name in TOOL_NAMES)
    assert all(word == word.lower() for word in TRADE_WORDS)


def test_the_tools_are_no_ordinary_words() -> None:
    assert len(TOOL_NAMES) == len(set(TOOL_NAMES))
    assert set(TOOL_NAMES) >= ALSO_SAID
    assert all(name == name.strip() and 0 < len(name.split()) < 4 for name in TOOL_NAMES)
    for word in ("Linear", "Notion", "Slack", "Cursor", "Render", "Vault"):
        assert word not in TOOL_NAMES
