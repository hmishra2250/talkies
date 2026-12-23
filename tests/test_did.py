"""What setup says Talkies did with a dictation (did.py): only what both its texts show."""

from __future__ import annotations

import itertools
import re

import pytest
from test_dashboard import TOKEN, _read_json
from test_service import service

from talkies import did
from talkies.dashboard import start_dashboard
from talkies.text import normalize_text

LINE = "Um, can we, like, move lunch to one? Actually no, let's say one thirty."


def cleaned(raw: str, **switches: bool) -> str:
    on = {"fillers": True, "backtrack": True, "tics": True, "numbers": True, **switches}
    return normalize_text(raw, **on)


def changed(raw: str, text: str) -> tuple[str, str] | None:
    change = did.change_of_mind(raw, text)
    return (change["from"], change["to"]) if change else None


def test_the_line_of_the_page_shows_all_three() -> None:
    item = {"raw_text": LINE, "text": cleaned(LINE), "duration_seconds": 6.0}
    assert item["text"] == "Can we move lunch to one thirty?"
    assert did.with_dictation(item, typing_wpm=40) == {
        "left_out": ["um", "like"],
        "change": {"from": "one", "to": "one thirty"},
        "spoken_wpm": 140,
        "typing_wpm": 40,
    }


@pytest.mark.parametrize(
    ("raw", "text", "out", "change"),
    [
        # As recognisers write the same line.
        ("Um, can we like move lunch to 1? Actually no, let's say 1:30.",
         "Can we like move lunch to 1:30?", ["um"], ("1", "1:30")),
        ("Um can we, like, move lunch to one, actually no, one thirty",
         "Can we move lunch to 1:30", ["um", "like"], ("one", "1:30")),
        # The change of mind wasn't followed: the text still has both.
        (LINE, "Can we move lunch to one? Actually no, let's say one thirty.",
         ["um", "like"], None),
        # Nothing was done, by choice (Exact) or because there was nothing to do.
        (LINE, LINE, [], None),
        ("Let's meet at noon.", "Let's meet at noon.", [], None),
        # A model's version: what it kept isn't claimed, nor what it lost.
        (LINE, "Um, can we move lunch to one thirty?", ["like"], ("one", "one thirty")),
        (LINE, "Can we move lunch?", ["um", "like"], None),
        (LINE, "Can we move lunch to two?", ["um", "like"], None),
        (LINE, "", [], None),
        # "Like" as a word of the sentence, and as one that went with others.
        ("I'd like tea, um, please.", "I'd like tea, please.", ["um"], None),
        ("I would like the blue one, thanks.", "The blue one, thanks.", [], None),
        ("Ask John, I mean Jane, to call.", "Ask Jane, to call.", [], ("John", "Jane")),
        ("It is hard, you know, to say.", "It is hard to say.", ["you know"], None),
        ("Twenty five of them, um, today.", "25 of them today.", ["um"], None),
        # A word in the language spoken, though a sound in English.
        ("Wir treffen uns um drei.", "Wir treffen uns um drei.", [], None),
        ("Do meet at 2, actually 3. Yes, 2 rooms.", "Do meet at 3. Yes, 2 rooms.", [], ("2", "3")),
    ],
)  # fmt: skip
def test_each_is_worked_out_from_both_texts(raw, text, out, change) -> None:
    assert (did.left_out(raw, text), changed(raw, text)) == (out, change)


def _bare(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.casefold())


def test_no_tick_claims_what_the_text_does_not_show() -> None:
    """Every sentence made of these parts, under every set of switches, as its cleanup writes it
    and as another line's text (a wrong one must bring no claim that isn't seen in it)."""

    opens = ["", "Um, ", "So, uh, ", "You know, ", "I like it, but "]
    asks = ["can we, like, move lunch to ", "let's move, um, lunch to ", "they'd like it at "]
    ends = [
        "one.", "one? Actually no, let's say one thirty.", "2, actually 3.", "Tuesday, no, Friday.",
        "noon. Scratch that.", "Priya, I mean Tom.", "2, not 3.", "one, no one minds.",
    ]  # fmt: skip
    raws = ["".join(parts) for parts in itertools.product(opens, asks, ends)]
    seen = {"out": 0, "change": 0}
    for switches in itertools.product((True, False), repeat=3):
        fillers, backtrack, tics = switches
        texts = [cleaned(raw, fillers=fillers, backtrack=backtrack, tics=tics) for raw in raws]
        for i, raw in enumerate(raws):
            for text in {texts[i], texts[(i + 7) % len(texts)]}:
                heard, written = _bare(raw), _bare(text)
                for word in did.left_out(raw, text):
                    said = _bare(word)
                    assert set(said) <= set(heard), (raw, text, word)
                    assert " ".join(heard).count(" ".join(said)) > " ".join(written).count(
                        " ".join(said)
                    ), (raw, text, word)
                    seen["out"] += 1
                if change := did.change_of_mind(raw, text):
                    assert change["to"] in text, (raw, text, change)
                    assert change["from"] in raw and change["from"] != change["to"]
                    assert "actually" not in written and "mean" not in written, (raw, text)
                    seen["change"] += 1
                if text == texts[i] and not (fillers or tics):
                    assert did.left_out(raw, text) == [], (raw, text)
                if text == texts[i] and not backtrack:
                    assert did.change_of_mind(raw, text) is None, (raw, text)
    assert seen["out"] > 500 and seen["change"] >= 300


def test_a_speed_is_said_only_of_enough_words_and_time() -> None:
    assert did.words_a_minute("one two three four five", 2.0) == 150
    assert did.words_a_minute("one two three four", 2.0) is None
    assert did.words_a_minute("one two three four five", 0.5) is None
    assert did.words_a_minute("one two three four five", None) is None
    assert did.words_a_minute("one two three four five six", 1.0) is None  # nobody talks so fast


def test_the_page_asks_for_one_dictation(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    number = instance.store.save(
        mode="dictation",
        text="Can we move lunch to one thirty?",
        raw_text=LINE,
        duration_seconds=6.0,
        audio_path=None,
        note_path=None,
        metadata={},
    )
    instance.config.behavior.typing_wpm = 52
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:  # by its address, as the page does: the number has to get through
        answer = _read_json(f"{window.url}api/setup/did?id={number}")
    finally:
        window.shutdown()
    assert answer["ok"] and answer["left_out"] == ["um", "like"]
    assert (answer["spoken_wpm"], answer["typing_wpm"]) == (140, 52)
    assert instance.handle({"command": "setup_did", "id": "999"})["ok"] is False
