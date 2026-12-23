"""A search in History shows where it found its words, and opens the item there."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.request import Request, urlopen

from test_dashboard import KEY, TOKEN

from talkies.dashboard import start_dashboard
from talkies.found import PASSAGE_CHARS, around, found
from talkies.live import format_segments
from talkies.store import TranscriptStore

VOICES = {"them-1": {"name": "Ilse Brandt"}, "them-2": {"name": None}, "you-1": {"name": "Zoë"}}
SAID = [
    (0.0, 6.0, "them-1", "Good morning, everybody. Shall we begin with the timetable for January?"),
    (
        9.0,
        15.0,
        "them-2",
        "The later boat is full on most evenings, as far as I can see from here.",
    ),
    (1800.0, 1806.0, "you-1", "Then we ask the harbour office for a second"),
    (1806.5, 1809.0, "you-1", "pontoon before the spring."),
]
SEGMENTS = [
    {"start": start, "end": end, "text": text, "voice": voice, "speaker": voice.split("-")[0]}
    for start, end, voice, text in SAID
]


def _item(text: str = "", *, mode: str = "dictation", edited: bool = False, **more) -> dict:
    return {"mode": mode, "text": text, "edited": edited, "raw_text": None, "metadata": {}, **more}


def _meeting(**metadata) -> dict:
    kept = {"segments": SEGMENTS, "voices": VOICES, **metadata}
    return _item(format_segments(SEGMENTS, VOICES), mode="meeting", metadata=kept)


def test_a_match_late_in_a_meeting_is_shown_and_opened_at_its_line() -> None:
    match = found(_meeting(title="Board"), "HARBOUR")
    assert match["where"] == "words"
    assert match["passage"] == [
        "Then we ask the ",
        "harbour",
        " office for a second pontoon before the spring.",
    ]
    assert match["at"] == {"kind": "said", "start": 1800.0, "end": 1809.0, "speaker": "Zoë"}


def test_the_title_a_name_and_the_notes_come_before_what_was_said() -> None:
    title = found(_meeting(calendar={"title": "Harbour board"}), "harbour")
    assert title == {"where": "title", "passage": ["", "Harbour", " board"]}

    name = found(_meeting(title="Board"), "brandt")
    assert (name["where"], name["passage"]) == ("name", ["Ilse ", "Brandt", ""])
    assert name["at"]["start"] == 0.0  # where they first speak

    summary = "## Summary\n\n- [ ] **Ilse** writes to the harbour office\n"
    notes = found(_meeting(title="Board", summary=summary), "harbour")
    assert notes["where"] == "notes"
    assert "".join(notes["passage"]) == "Ilse writes to the harbour office"
    assert notes["at"] == {"kind": "notes", "quote": "Ilse writes to the harbour office"}


def test_ones_own_notes_come_after_the_write_up() -> None:
    match = found(_meeting(title="Board", notes="ring the\n- painter, then Ilse"), "painter")
    assert match == {
        "where": "mine",
        "passage": ["", "painter", ", then Ilse"],
        "at": {"kind": "notes", "quote": "painter, then Ilse"},
    }


def test_words_that_go_on_in_the_next_line_are_found_as_one() -> None:
    lines = [
        {"start": 0.0, "end": 5.0, "speaker": "them", "text": "x" * 70 + " as we said on Monday."},
        {"start": 5.5, "end": 9.0, "speaker": "them", "text": "Tickets stay as they are."},
    ]
    item = _item(format_segments(lines), mode="meeting", metadata={"segments": lines})
    match = found(item, "monday. tickets")
    assert match["passage"][1] == "Monday. Tickets"
    assert (match["at"]["start"], match["at"]["end"]) == (0.0, 9.0)


def test_a_match_from_one_person_into_the_next_is_passed_over() -> None:
    lines = [
        {"start": n * 30.0, "end": n * 30.0 + 5, "speaker": who, "text": text}
        for n, (who, text) in enumerate(
            [("them", "I say yes."), ("you", "Then go."), ("you", ""), *[("them", "So.")] * 40]
            + [("you", "She said yes. Then she left.")]
        )
    ]
    item = _item(format_segments(lines), mode="meeting", metadata={"segments": lines})
    match = found(item, "yes. then")
    assert match["passage"] == ["She said ", "yes. Then", " she left."]
    assert match["at"]["start"] == 43 * 30.0


def test_a_label_before_the_words_is_shown_too() -> None:
    lines = [{"start": 12.0, "end": 14.0, "speaker": "them", "text": "Good evening."}]
    item = _item(format_segments(lines), mode="meeting", metadata={"segments": lines})
    match = found(item, "them")
    assert match == {"where": "words", "passage": ["[00:12] ", "Them", ": Good evening."]}


def test_a_dictation_shows_the_words_around_the_match_as_written() -> None:
    text = (
        "Please buy bread.\n\n"
        + "And then some more words. " * 20
        + "Ask Élodie about the map. "
        + "Thanks. " * 30
    )
    match = found(_item(text), "elodie")
    before, word, after = match["passage"]
    assert word == "Élodie"
    assert before == "…And then some more words. Ask "
    assert after.startswith(" about the map. Thanks.") and after.endswith("…")
    assert len(before + word + after) <= PASSAGE_CHARS + 2
    assert match["at"] == {"kind": "text", "quote": "Élodie"}


def test_what_was_heard_before_a_correction_says_so() -> None:
    match = found(_item("Send it to Tayo.", raw_text="send it to tie oh"), "tie oh")
    assert match == {"where": "heard", "passage": ["send it to ", "tie oh", ""]}


def test_a_corrected_meeting_is_found_in_its_text() -> None:
    item = {**_meeting(title="Board"), "text": "[30:00] Zoë: Ask the harbor office", "edited": True}
    match = found(item, "harbor")
    assert match["at"] == {"kind": "text", "quote": "harbor"}
    assert match["passage"][1] == "harbor"


def test_a_passage_is_cut_between_words_where_there_are_any() -> None:
    text = "one two three " * 20
    before, match, after = around(text, 140, 143)
    assert before.startswith("…") and before[1:].split()[0] in {"one", "two", "three"}
    assert after.endswith("…") and after[:-1].split()[-1] in {"one", "two", "three"}
    unspaced = "港" * 300
    before, match, after = around(unspaced, 150, 152)
    assert (len(before), match, after[-1]) == (37, "港港", "…")
    assert around("a b", 0, 1) == ["", "a", " b"]


def test_history_says_where_only_while_it_is_searched(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    store.save(
        mode="dictation",
        text="Thank Élodie for the map",
        audio_path=None,
        note_path=None,
        metadata={},
    )
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        items = []
        for query in ("", "?query=elodie"):
            request = Request(f"{handle.url}api/history{query}", headers=KEY)
            with urlopen(request, timeout=5) as response:
                items += json.loads(response.read())["items"]
    finally:
        handle.shutdown()
    assert "found" not in items[0]
    assert items[1]["found"]["passage"] == ["Thank ", "Élodie", " for the map"]
