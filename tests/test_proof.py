"""Where a write-up's lines were said: hardly ever a wrong place, and mostly a place at all."""

import json
from typing import Any

import pytest
from proof_meetings import HELD_OUT, TUNED, Meeting

from talkies import proof


def row_of(
    meeting: Meeting, *, named: bool = True, word_times: bool = True
) -> tuple[dict[str, Any], list[tuple]]:
    """A saved meeting, and the lines of its write-up with where each was said."""

    names = list(dict.fromkeys(who for who, _words in meeting.said if who != "You"))
    voices = {
        f"them-{at}": {"name": name if named and not name.startswith("Speaker") else ""}
        for at, name in enumerate(names, 1)
    }
    segments, clock = [], 3.0
    for who, words in meeting.said:
        count = len(words.split())
        length = max(1.5, count / 2.6)
        voice = {} if who == "You" else {"voice": f"them-{names.index(who) + 1}"}
        side = "you" if who == "You" else "them"
        segment = {"start": clock, "end": clock + length, "text": words, "speaker": side, **voice}
        if word_times:  # as they are kept: the moment each word begins
            segment["words"] = [clock + length * at / count for at in range(count)]
        segments.append(segment)
        clock += length + 0.8
    written = ["**Decisions**", *(f"- {text}" for text, _at in meeting.decisions), ""]
    written += ["**Action items**", *(f"- [ ] {text}" for text, _at in meeting.actions), ""]
    written += ["**Notes**", *(f"- {text}" for text, _at in meeting.notes)]
    metadata = {"segments": segments, "voices": voices, "summary": "\n".join(written)}
    row = {
        "id": 1,
        "mode": "meeting",
        "text": "",
        "metadata_json": json.dumps(metadata),
    }
    return row, [*meeting.decisions, *meeting.actions, *meeting.notes]


def judged(meetings: tuple[Meeting, ...], **how: Any) -> dict[str, list[str]]:
    """Every line of their write-ups: "right", "wrong" (a place where it wasn't said), "missed",
    or "rightly none"."""

    found: dict[str, list[str]] = {"right": [], "wrong": [], "missed": [], "rightly none": []}
    for meeting in meetings:
        row, truth = row_of(meeting, **how)
        lasts = [
            (segment["start"], segment["end"]) for segment in proof.row_metadata(row)["segments"]
        ]
        lines = proof.of_meeting(row)
        assert [line.raw for line in lines] == [text for text, _at in truth]
        for line, (text, where) in zip(lines, truth, strict=True):
            places = line.proof.places
            allowed = {at for group in where for at in group}
            said = [
                {at for at, (a, b) in enumerate(lasts) if a < place.end and place.start < b}
                for place in places
            ]
            if not places:
                verdict = "missed" if where else "rightly none"
            else:
                verdict = "right" if all(spot & allowed for spot in said) else "wrong"
            sure = "sure" if line.proof.sure else "probably"
            found[verdict].append(f"{meeting.name}: {text} -> {said} {sure if places else ''}")
    return found


# How good it is -----------------------------------------------------------------------------------


@pytest.mark.parametrize("word_times", [True, False])
def test_hardly_a_line_is_given_a_place_where_it_was_not_said(word_times: bool) -> None:
    found = judged((*TUNED, *HELD_OUT), word_times=word_times)
    right, wrong, missed = (len(found[verdict]) for verdict in ("right", "wrong", "missed"))
    # One in fifty at most; and most lines with something behind them are given it.
    assert wrong * 50 <= right + wrong + 1, found["wrong"]
    assert right / (right + missed) >= 0.8, found["missed"]
    assert len(found["rightly none"]) >= 60


def test_meetings_the_rules_were_not_made_for_do_as_well() -> None:
    found = judged(HELD_OUT)
    assert not found["wrong"]
    assert len(found["right"]) >= 5 * len(found["missed"])


# One line at a time -------------------------------------------------------------------------------

TALK = [
    ("Priya", "The pilot is at nine of twelve people, and it runs four more weeks."),
    ("You", "I'll send you the numbers by Thursday."),
    ("Leo", "Should we use Postgres or stay on SQLite?"),
    ("You", "Let's go with Postgres. The switch is on January twentieth."),
    ("Leo", "Then I'll write the migration, with a test on a four gigabyte file."),
]


def prove(text: str, kind: str = "", said: list[tuple[str, str]] = TALK) -> proof.Proof:
    pieces = [
        proof.Piece(words, at * 10.0, at * 10.0 + 8, who) for at, (who, words) in enumerate(said)
    ]
    people = {who for who, _words in said if who != "You"}
    return proof.Transcript(pieces, people=people).prove(text, kind=kind)


@pytest.mark.parametrize(
    ("text", "at"),
    [
        ("The pilot runs 4 more weeks with 9 of 12 people", 0.0),
        ("Use Postgres, switching on January 20", 30.0),
        ("Use Postgres, switching on Jan 20th", 30.0),
        ("Leo: write the migration and test it with a 4 GB file", 40.0),
    ],
)
def test_a_number_is_the_same_however_it_is_written(text: str, at: float) -> None:
    (place,) = prove(text).places
    assert place.start is not None
    assert place.start <= at < (place.end or 0)


@pytest.mark.parametrize(
    "text",
    [
        "The pilot runs 5 more weeks with 9 of 12 people",
        "The pilot runs 4 more weeks with 10 of 12 people",
        "Use Postgres, switching on January 21",
        "Use Postgres, switching on February 20",
        "Use Oracle, switching on January 20",
        "Priya: write the migration and test it with a 4 GB file",
        "You: write the migration and test it with a 4 GB file",
        "The pilot went better than anybody hoped",
        "Rename the product",
        "",
    ],
)
def test_a_wrong_number_date_or_name_has_no_place(text: str) -> None:
    assert prove(text) == proof.NONE


def test_a_day_named_only_to_rule_it_out_proves_nothing() -> None:
    said = [
        ("Bram", "I can do evening hours on Wednesdays, not Thursdays."),
        ("You", "Wednesday evening hours, then."),
    ]
    assert prove("Evening hours on Wednesday", "decisions", said).places
    assert not prove("Evening hours on Thursday", "decisions", said).places


def test_what_was_only_suggested_is_no_decision() -> None:
    said = [("Nadia", "The school suggested moving the evening to the old gym."), ("You", "Hm.")]
    assert not prove("The evening moves to the old gym", "decisions", said).places
    said[1] = ("You", "Okay, let's do that.")
    assert prove("The school evening is in the old gym", "", said).places


def test_a_question_is_heard_with_its_answer() -> None:
    said = [
        ("Leo", "Can the incident review go to Wednesday?"),
        ("You", "Wednesday it is."),
        ("Leo", "Thanks."),
    ]
    (place,) = prove("The incident review moves to Wednesday", "decisions", said).places
    assert [turn.text for turn in place.turns] == [said[0][1], said[1][1]]


def test_who_promised_leads_and_not_who_asked() -> None:
    said = [
        ("Maya", "Is anyone still using the old webhook endpoint?"),
        ("You", "Two callers. I'll warn everybody before it goes."),
    ]
    (place,) = prove("You: warn everybody using the old webhook endpoint", "actions", said).places
    assert place.speaker == "You"
    assert [turn.speaker for turn in place.turns] == ["Maya", "You"]


def test_a_no_beside_it_is_not_a_no_to_it() -> None:
    said = [("Priya", "Nine of the twelve use it every day. One uses it less, and two stopped.")]
    assert prove("Nine of twelve people use it every day", "", said).places
    said = [("Priya", "The nine of twelve don't use it every day.")]
    assert not prove("Nine of twelve people use it every day", "", said).places


def test_a_line_of_two_parts_may_rest_on_two_places_and_never_more() -> None:
    filler = [("Ana", f"Then something else came up about the garden, part {n}.") for n in range(9)]
    said = [
        ("You", "The cloud bill doubled because of the logs."),
        *filler,
        ("Ana", "The parking permits expire on Friday."),
        *filler,
    ]
    text = "The cloud bill doubled because of the logs, and the parking permits expire on Friday"
    places = prove(text, said=said).places
    assert [place.turns[0].text for place in places] == [said[0][1], said[10][1]]


def test_a_voice_without_a_name_is_never_proof_of_whose_it_is() -> None:
    said = [("Speaker 2", "I'll write the migration guide for the old clients tomorrow.")]
    pieces = [proof.Piece(said[0][1], 0.0, 5.0, "Speaker 2")]
    line = "Priya: write the migration guide for the old clients tomorrow"
    found = proof.Transcript(pieces, people={"Priya"}).prove(line, kind="actions")
    assert found.places
    assert not found.sure
    # It isn't the user's voice, though.
    mine = line.replace("Priya", "You")
    assert not proof.Transcript(pieces).prove(mine, kind="actions").places


# A write-up's lines -------------------------------------------------------------------------------


def test_every_line_that_says_something_is_one_and_headings_are_not() -> None:
    summary = (
        "**In short:** The bill doubled. Nobody knows why.\n\n## Decisions\n- Keep the logs\n"
        "Who does what:\n- [x] Leo: look into it\n- [ ] \n1. Second thing\n\n**Notes**"
    )
    found = [(one.line, one.raw, one.item) for one in proof.lines(summary)]
    assert found[:3] == [
        (0, "**In short:** The bill doubled. ", ""),
        (0, "Nobody knows why.", ""),
        (3, "Keep the logs", "Keep the logs"),
    ]
    assert (5, "Leo: look into it", "Leo: look into it") in found
    assert not [one for one in found if one[0] in {2, 4, 9}]
    for number, line in enumerate(summary.split("\n")):
        mine = "".join(raw for at, raw, _item in found if at == number)
        assert not mine or line.endswith(mine)


def test_the_words_have_the_moment_they_were_said() -> None:
    row, _truth = row_of(TUNED[0])
    line = next(one for one in proof.of_meeting(row) if one.raw.startswith("Hana: write"))
    (place,) = line.proof.places
    segment = proof.row_metadata(row)["segments"][10]
    # "Fine by me." comes before it in the same breath, and isn't played.
    assert place.text == "I'll write the runbook and send it around by Wednesday."
    assert place.start == segment["words"][3]
    assert place.end == segment["end"]
    assert place.speaker == "Hana Weiss"


def test_a_corrected_transcript_gives_the_words_without_times() -> None:
    row, _truth = row_of(TUNED[0])
    row |= {"edited_at": "2026-12-24", "text": "\n".join(words for _who, words in TUNED[0].said)}
    line = next(one for one in proof.of_meeting(row) if "read-only for 2 weeks" in one.raw)
    (place,) = line.proof.places
    assert "read only, and then we delete it" in place.text
    assert place.start is None
    assert proof.for_window(row)["id"] == 1


def test_a_new_name_or_write_up_is_looked_at_again() -> None:
    row, _truth = row_of(TUNED[0])
    assert proof.of_meeting(row) is proof.of_meeting(dict(row))
    renamed = {**row, "metadata_json": row["metadata_json"].replace("Hana Weiss", "Hanna Weiss")}
    speakers = {place.speaker for one in proof.of_meeting(renamed) for place in one.proof.places}
    assert "Hanna Weiss" in speakers
    assert "Hana Weiss" not in speakers


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"summary": "- One thing we did"},
        {"summary": "- One thing we did", "segments": [], "voices": None},
        {"summary": "- One thing we did", "segments": [{"text": "one thing"}, None]},
        {"summary": 3, "segments": "no", "voices": []},
    ],
)
def test_what_is_missing_or_broken_gives_no_places(metadata: dict[str, Any]) -> None:
    row = {"id": 7, "mode": "meeting", "text": "", "metadata_json": json.dumps(metadata)}
    assert not any(line["places"] for line in proof.for_window(row)["lines"])
