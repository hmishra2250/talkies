"""A misheard word fixed in a saved meeting (fixed_lines.py): its lines keep who spoke and when, and
every reader shows the same words."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest
from test_mcp import call
from test_service import service

from talkies import exports, joining
from talkies.dashboard import _DashboardContext
from talkies.fixed_lines import across, mended
from talkies.found import found
from talkies.passages import meeting_lines

LINES = [
    ("you", None, 0.0, "Good morning, is Kriya here?"),
    ("them", "them-1", 4.0, "Yes. I moved the plim see cloud build to Friday."),
    ("them", "them-1", 9.0, "It was slow."),
    ("you", None, 12.0, "Fine, tell Kriya."),
]
TEXT = " ".join(text for *_who, text in LINES)
VOICES = {"them-1": {"name": "Ines", "seconds": 8.0}}


def _segment(speaker: str, voice: str | None, start: float, text: str) -> dict[str, Any]:
    words = [round(start + 0.3 * i, 2) for i in range(len(text.split()))]
    line = {"speaker": speaker, "start": start, "end": start + 3.0, "text": text, "words": words}
    return {**line, "voice": voice} if voice else line


def _meeting(instance: Any, text: str = TEXT, lines: Any = LINES, **about: Any) -> int:
    metadata = {"segments": [_segment(*line) for line in lines], "voices": VOICES, **about}
    return instance.store.save(
        mode="meeting", text=text, audio_path=None, note_path=None, metadata=metadata
    )


@pytest.fixture
def window(tmp_path: Path, monkeypatch) -> _DashboardContext:
    return _DashboardContext.from_target(service(tmp_path, monkeypatch))


def _kept(context: _DashboardContext, item: int) -> dict[str, Any]:
    return json.loads(context.store.get(item)["metadata_json"])


def _texts(context: _DashboardContext, item: int) -> list[str]:
    return [line["text"] for line in _kept(context, item)["segments"]]


def _readers(context: _DashboardContext, item: int) -> dict[str, str]:
    """The transcript as each of those who read it is given it."""

    row = context.store.get(item)
    shown = context.get(item)
    lines = [] if shown["text_only"] else shown["metadata"]["segments"]
    return {
        "page": " ".join(line["text"] for line in lines) or shown["text"],
        "MCP": call("get_transcript", {"id": item}, store=context.store)["structuredContent"][
            "transcript"
        ]
        or "",
        "write-up": context.target._labelled_transcript(row),
        "export": exports.for_window(context.target, row, "md"),
        "search": " ".join(line.text for line in meeting_lines(row)),
    }


def test_a_fixed_word_keeps_the_speakers_and_the_times_everywhere(window) -> None:
    item = _meeting(window.target)
    fixed = TEXT.replace("Kriya", "Priya")
    shown = window.update_text(item, fixed)
    assert (shown["text"], shown["edited"], shown["text_only"]) == (fixed, True, False)
    before = [_segment(*line) for line in LINES]
    after = _kept(window, item)["segments"]
    assert after == [{**line, "text": line["text"].replace("Kriya", "Priya")} for line in before]
    for reader, text in _readers(window, item).items():
        assert text.count("Priya") == 2 and "Kriya" not in text, reader
    timed = "[00:00] You: Good morning, is Priya here?\n[00:04] Ines: Yes."
    assert _readers(window, item)["MCP"].startswith(timed)
    assert _readers(window, item)["write-up"].startswith(timed)
    assert "00:00:04,000" in exports.for_window(window.target, window.store.get(item), "srt")


def test_an_assistant_reads_the_lines_of_a_fixed_meeting(window) -> None:
    item = _meeting(window.target)
    window.update_text(item, TEXT.replace("Kriya", "Priya"))

    def read(name: str, **asked: Any) -> dict[str, Any]:
        return call(name, asked, store=window.store)["structuredContent"]

    whole = read("get_transcript", id=item, lines=True)
    assert whole["lines"][0]["text"] == "Good morning, is Priya here?"
    assert "lines_of" not in whole["metadata"]
    around = read("get_transcript", id=item, around="00:12")
    assert "Fine, tell Priya." in [line["text"] for line in around["lines"]]
    (hit,) = read("search_transcripts", query="Priya")["items"]
    assert [line["speaker"] for line in hit["lines"]] == ["You", "You"]


def test_a_second_fix_is_as_good_as_the_first_and_each_goes_back(window) -> None:
    item = _meeting(window.target)
    once = window.update_text(item, TEXT.replace("Kriya", "Priya"))
    twice = window.update_text(item, str(once["text"]).replace("plim see cloud", "Plimsy Cloud"))
    line = _kept(window, item)["segments"][1]
    assert line["text"] == "Yes. I moved the Plimsy Cloud build to Friday."
    # Two words from three: a time for each still, and those of the words after it unmoved.
    assert line["words"] == [4.0, 4.3, 4.6, 4.9, 5.2, 5.5, 6.1, 6.4, 6.7]
    assert not twice["text_only"]
    window.take_back(str(twice["undo"]))
    assert _texts(window, item)[1] == LINES[1][3]
    window.take_back(str(once["undo"]))
    assert _kept(window, item)["segments"] == [_segment(*line) for line in LINES]


def test_a_voice_named_since_the_fix_keeps_its_name_when_the_fix_is_taken_back(window) -> None:
    lines = [*LINES, ("them", "them-2", 16.0, "Bye.")]
    voices = {**VOICES, "them-2": {"name": None, "seconds": 1.0}}
    item = _meeting(window.target, f"{TEXT} Bye.", lines, voices=voices)
    fixed = window.update_text(item, f"{TEXT} Bye.".replace("Kriya", "Priya"))
    window.target._name_voice("them-2", "Ines", item)  # one person, split in two
    window.take_back(str(fixed["undo"]))
    kept = _kept(window, item)
    assert [line["text"] for line in kept["segments"]] == [text for *_who, text in lines]
    assert {line.get("voice") for line in kept["segments"]} == {None, "them-1"}


@pytest.mark.parametrize(
    ("change", "line", "written"),
    [
        (("was slow", "was very slow"), 2, "It was very slow."),  # a word more
        (("the plim", "plim"), 1, "Yes. I moved plim see cloud build to Friday."),
        (("Friday. It was slow.", "Friday."), 2, "Fine, tell Kriya."),  # a line gone
        (("Fine, tell Kriya.", "Fine, tell Kriya. Bye."), 3, "Fine, tell Kriya. Bye."),
        (("Friday. It", "Friday, it"), 2, "it was slow."),  # word for word over two lines
        (("Friday. It was", "Friday, and it was"), 1, None),  # one person's: with the line before
    ],
)
def test_words_added_and_taken_out_go_to_their_line(window, change, line, written) -> None:
    item = _meeting(window.target)
    text = TEXT.replace(*change)
    assert not window.update_text(item, text)["text_only"]
    assert " ".join(_texts(window, item)).split() == text.split()  # none lost, none twice
    if written is not None:
        assert _texts(window, item)[line] == written


@pytest.mark.parametrize(
    "text",
    [
        "What we agreed: the build moves to Friday, and that is all there is to say.",
        TEXT.replace("here? Yes.", "here? Hello. Yes."),  # said by whom?
        TEXT.replace("is Kriya here? Yes. I", "is she there then we"),
        TEXT.replace("It was slow.", " ".join(["It was slow, and then some more of it."] * 4)),
        f"You: {TEXT} " + " ".join(f"word{n}" for n in range(40)),
    ],
)
def test_what_no_line_can_be_told_for_is_kept_as_typed(window, text: str) -> None:
    item = _meeting(window.target)
    shown = window.update_text(item, text)
    assert (shown["text"], shown["text_only"]) == (text, True)
    assert _texts(window, item) == [words for *_who, words in LINES]  # as first heard, unshown
    readers = _readers(window, item)
    assert readers.pop("MCP") == ""
    assert readers.pop("page") == text == readers.pop("write-up")
    assert all(" ".join(text.split()) in " ".join(one.split()) for one in readers.values())
    # Put back by hand, the lines are the meeting's again.
    assert window.update_text(item, TEXT)["text_only"] is False


def test_no_word_typed_is_lost_or_put_twice() -> None:
    chance = random.Random(3)
    put = 0
    for _ in range(2_000):
        lines = [
            _segment(
                chance.choice(["you", "them"]),
                None,
                10.0 * n,
                " ".join(chance.choices("abcd", k=k)),
            )
            for n, k in enumerate(chance.choices(range(1, 9), k=6))
        ]
        before = " ".join(line["text"] for line in lines)
        words = before.split()
        for _ in range(chance.randint(1, 3)):
            at = chance.randint(0, len(words))
            words[at : at + chance.randint(0, 3)] = chance.choices("abcdXY", k=chance.randint(0, 3))
        fixed = mended(lines, before, " ".join(words))
        if fixed is None:
            continue
        put += 1
        assert " ".join(line["text"] for line in fixed).split() == words
        whose = {line["start"]: line["speaker"] for line in lines}
        assert all(whose[line["start"]] == line["speaker"] for line in fixed)
        assert all(len(line["words"]) == len(line["text"].split()) for line in fixed)
    assert put > 1_000


def test_a_meeting_fixed_before_lines_were_gets_them_back_with_the_next_fix(window) -> None:
    item = _meeting(window.target)
    window.update_text(item, TEXT.replace("Kriya", "Priya"))
    lines = [_segment(*line) for line in LINES]  # as first heard, and nothing to say they are not
    window.store.update_metadata(item, {"segments": lines}, drop=("lines_of",))
    assert window.get(item)["text_only"]
    fixed = TEXT.replace("Kriya", "Priya").replace("plim see cloud", "Plimsy Cloud")
    assert not window.update_text(item, fixed)["text_only"]
    assert " ".join(_texts(window, item)) == fixed


def test_names_written_in_the_text_alone_are_no_words_of_a_line(window) -> None:
    text = "\n".join(f"{'You' if who == 'you' else 'Ines'}: {said}" for who, _v, _s, said in LINES)
    item = _meeting(window.target, text)
    assert not window.update_text(item, text.replace("Kriya", "Priya"))["text_only"]
    assert _texts(window, item)[0] == "Good morning, is Priya here?"
    # A name is in no line: nothing to put the fix in.
    assert window.update_text(item, text.replace("Ines:", "Inez:"))["text_only"]


def test_a_search_opens_the_line_of_a_fixed_meeting(window) -> None:
    item = _meeting(window.target)
    window.update_text(item, TEXT.replace("Kriya", "Priya"))
    row = window.store.get(item)
    looked = {**row, "edited": True, "metadata": json.loads(row["metadata_json"])}
    assert found(looked, "Priya")["at"]["start"] == 0.0


def test_two_meetings_are_joined_with_the_fixes_in_their_lines(window) -> None:
    one, two = _meeting(window.target), _meeting(window.target)
    window.update_text(one, TEXT.replace("Kriya", "Priya"))
    joined = joining.join(window.store, one, two)
    assert window.get(int(joined["id"]))["text_only"] is False
    assert "[00:00] You: Good morning, is Priya here?" in _readers(window, one)["write-up"]
    three = _meeting(window.target)
    window.update_text(three, "What we agreed, in my own words, and nothing of what was said.")
    with pytest.raises(joining.CannotJoin, match="by hand"):
        joining.join(window.store, one, three)


def test_a_word_added_since_changes_no_reader_of_an_older_meeting(window) -> None:
    item = _meeting(window.target)
    window.target.config.replacements = {"Kriya": "Priya", "cloud": "Plimsy Cloud"}
    for reader, text in _readers(window, item).items():
        assert text.count("Kriya") == 2 and "plim see cloud build" in text, reader
    assert _texts(window, item) == [text for *_who, text in LINES]


def test_a_word_over_the_end_of_a_line_is_right_in_the_lines_too(window) -> None:
    """The text is cleaned as a whole and each line by itself: a name that goes on in the next
    line was right in one and not in the other, before the user changed anything and after."""

    talkies = window.target
    talkies.config.replacements["plim see cloud"] = "Plimsy Cloud"
    pieces = ("I moved plim see", "cloud to Friday. Tell Kriya.")
    lines = [_segment("them", "them-1", 4.0 * at, said) for at, said in enumerate(pieces)]
    cleaned = talkies._clean_segments(lines, to_keep=True)
    assert [line["text"] for line in cleaned] == [
        "I moved Plimsy Cloud",
        "to Friday. Tell Kriya.",
    ]
    assert [line["start"] for line in cleaned] == [0.0, 4.0]
    assert [len(line["words"]) for line in cleaned] == [4, 4]
    text = " ".join(line["text"] for line in cleaned)
    item = talkies.store.save(
        mode="meeting",
        text=text,
        audio_path=None,
        note_path=None,
        metadata={"segments": cleaned, "voices": VOICES},
    )
    window.update_text(item, text.replace("Kriya", "Priya"))
    for reader, said in _readers(window, item).items():
        assert "Plimsy Cloud" in said and "Priya" in said, reader


def test_lines_are_read_on_only_for_what_one_person_said() -> None:
    def clean(text: str) -> str:
        return text.replace("plim see cloud", "Plimsy Cloud")

    two = [_segment("them", "them-1", 0.0, "the plim see"), _segment("you", None, 3.0, "cloud is")]
    assert across(two, clean) == two
    same = [_segment("you", None, 0.0, "nothing here"), _segment("you", None, 3.0, "to change")]
    assert across(same, clean) == same
    assert across([], clean) == []


def test_a_line_isnt_changed_for_having_been_cut_short() -> None:
    """What would be written otherwise in only a part of a line says nothing of the line."""

    def clean(text: str) -> str:
        return text[:1].upper() + text[1:]

    lines = [
        _segment("you", None, 0.0, "We saw one two three four five six"),
        _segment("you", None, 3.0, "And then we left"),
    ]
    assert across(lines, clean) == lines
