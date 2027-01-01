"""Where a write-up's lines were said: hardly ever a wrong place, and mostly a place at all."""

import json
from typing import Any

import pytest
from proof_meetings import HELD_OUT, TUNED, Meeting

from talkies import proof
from talkies.live import speaker_label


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


@pytest.mark.parametrize(("word_times", "one_in"), [(True, 50), (False, 20)])
def test_hardly_a_line_is_given_a_place_where_it_was_not_said(
    word_times: bool, one_in: int
) -> None:
    found = judged((*TUNED, *HELD_OUT), word_times=word_times)
    right, wrong, missed = (len(found[verdict]) for verdict in ("right", "wrong", "missed"))
    # Without the time of each word a passage is whole turns, and holds more by chance.
    assert wrong * one_in <= right + wrong, found["wrong"]
    # And most lines with something behind them are given it.
    assert right / (right + missed) >= 0.78, found["missed"]
    assert len(found["rightly none"]) >= 125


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


@pytest.mark.parametrize(
    ("said", "kind", "text", "found"),
    [
        # Asked, and not agreed to.
        (["Can we stop the Thursday report?", "Sales reads it, I'll ask them first."], "decisions",
         "Stop the Thursday report", False),
        (["Can we stop the Thursday report?", "Yes, please."], "decisions",
         "Stop the Thursday report", True),
        # How often, and how many of how many.
        (["Let's practise an outage once a quarter."], "decisions",
         "Practise an outage once a month", False),
        (["Let's practise an outage once a quarter."], "decisions",
         "Practise an outage quarterly", True),
        (["Five of the eight sensors went silent.", "The three others still send."], "",
         "3 of 8 sensors went silent", False),
        # What a line does without has to be turned down there.
        (["Nine dishes on the menu.", "The lamb stays, the fish goes."], "",
         "Nine dishes on the menu, without lamb", False),
        (["Nine dishes on the menu.", "The lamb stays, the fish goes."], "",
         "Nine dishes on the menu, without fish", True),
        # A day said of something else, just before.
        (["I'll do it on Monday.", "Good.", "Did we answer Kestrel?", "Legal is still reading.",
          "The laptop comes the day after Tamsin starts."], "", "Tamsin starts on Monday", False),
        # Both parts of a date.
        (["The permit is for the sixth and seventh of June."], "", "The permit covers June 6 and 7",
         True),
        (["The permit is for the sixth and seventh of June."], "", "The permit covers June 6 to 8",
         False),
    ],
)  # fmt: skip
def test_the_near_misses_a_model_makes(said: list[str], kind: str, text: str, found: bool) -> None:
    talk = [(("Rosa", "You")[at % 2], words) for at, words in enumerate(said)]
    assert bool(prove(text, kind, talk).places) == found


def test_a_to_do_somebody_else_took_on_is_not_theirs() -> None:
    said = [
        ("Amara", "The brass band asks whether we pay for the hotel."),
        ("You", "I don't know yet. I'll call them about the hotel on Monday."),
    ]
    line = "call the brass band about the hotel on Monday"
    assert prove(f"You: {line}", "actions", said).places
    assert not prove(f"Amara: {line}", "actions", said).places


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


NOBODYS = [
    speaker_label({"speaker": speaker, "attribution": attribution})
    for speaker in ("them", "you", "mic", "")
    for attribution in ("overlap", "uncertain", None)
    if attribution or speaker not in ("you", "")
]


@pytest.mark.parametrize("label", NOBODYS)
def test_a_line_nobody_could_be_given_is_still_the_source_to_check(label: str) -> None:
    said = [
        proof.Piece("The venue is booked for the spring.", 0.0, 4.0, "You"),
        proof.Piece("I'll send the pricing spreadsheet to the client on Friday.", 4.0, 9.0, label),
    ]
    text = said[1].text
    line = "Priya: send the pricing spreadsheet to the client on Friday"
    found = proof.Transcript(said, people={"Priya"}).prove(line, kind="actions")
    assert [turn.text for place in found.places for turn in place.turns] == [text]
    assert not found.sure
    # On the microphone it may be the user's own.
    mine = proof.Transcript(said).prove(line.replace("Priya", "You"), kind="actions")
    assert bool(mine.places) == (label in proof.MAYBE_YOU) and not mine.sure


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


def test_a_decision_is_heard_where_it_was_settled_not_where_it_was_asked() -> None:
    said = [
        proof.Piece("The other thing is single sign-on.", 52.0, 54.0, "Priya Raman"),
        proof.Piece("My security people keep asking for a date.", 54.0, 57.0, "Priya Raman"),
        proof.Piece("I had said January, but I don't want to rush it.", 58.0, 61.0, "You"),
        proof.Piece("February is realistic.", 61.0, 63.0, "You"),
        proof.Piece("February is fine.", 63.5, 65.0, "Priya Raman"),
    ]
    transcript = proof.Transcript(said, people={"Priya Raman"})
    (place,) = transcript.prove(
        "Single sign-on ships in February, not January", kind="decisions"
    ).places
    assert (place.start, place.at, place.speaker) == (52.0, 58.0, "You")
    # What was asked is still in the passage, to be read.
    assert place.turns[0].text.startswith("The other thing is single sign-on")


_REVIEW_WORDS = "I can also check the logs in KubanEats and post the link in Slack."


def review_row(
    bullet: str, *, heading: str = "Check recording", spoken: str = _REVIEW_WORDS
) -> dict[str, Any]:
    return {
        "id": 91,
        "mode": "meeting",
        "text": "",
        "metadata_json": json.dumps(
            {
                "summary": f"# Launch\n\n**{heading}**\n- {bullet}",
                "segments": [
                    {"start": 4.0, "end": 6.0, "text": "Thanks for joining.", "speaker": "them"},
                    {"start": 54.8, "end": 59.4, "text": spoken, "speaker": "them"},
                ],
            }
        ),
    }


@pytest.mark.parametrize("stamp", ["00:54", "00:04", "09:59"])
@pytest.mark.parametrize("quotes", [("“", "”"), ('"', '"')])
def test_review_quote_finds_words_and_keeps_rendered_line(
    stamp: str, quotes: tuple[str, str]
) -> None:
    bullet = (
        f"[{stamp}] {quotes[0]}{_REVIEW_WORDS}{quotes[1]} "
        "Confirm the system name before recording this as a task."
    )
    (line,) = proof.for_window(review_row(bullet))["lines"]
    assert line["line"] == 3
    assert line["raw"] == bullet
    assert "item" not in line
    assert not line["sure"]
    (place,) = line["places"]
    assert (place["start"], place["end"]) == (54.8, 59.4)
    assert place["turns"][0]["text"] == _REVIEW_WORDS


@pytest.mark.parametrize(
    "quoted",
    [
        "Thanks for joining.",
        "We need to work on this and then discuss the next step.",
        _REVIEW_WORDS.replace("KubanEats", "Kubernetes"),
        _REVIEW_WORDS.replace("post", "delete"),
        _REVIEW_WORDS.replace("I can", "I cannot"),
        "check the logs in KubanEats ... post the link in Slack",
        _REVIEW_WORDS.replace("KubanEats", "KubanEats …"),
        _REVIEW_WORDS.replace("KubanEats", "KubanEats ..."),
    ],
)
def test_review_quote_needs_distinctive_exact_words(quoted: str) -> None:
    spoken = quoted if quoted.startswith("We need") else _REVIEW_WORDS
    (line,) = proof.for_window(
        review_row(f"[00:54] “{quoted}” Confirm the system name.", spoken=spoken)
    )["lines"]
    assert not line["places"]


def test_review_quote_does_not_match_generated_instruction() -> None:
    (line,) = proof.for_window(
        review_row(
            "[00:54] “An entirely invented quote about payment processing.” " + _REVIEW_WORDS
        )
    )["lines"]
    assert not line["places"]


def test_review_requires_a_quotation() -> None:
    (line,) = proof.for_window(review_row(f"[00:54] {_REVIEW_WORDS}"))["lines"]
    assert not line["places"]


def test_quote_does_not_bypass_decision_safety() -> None:
    bullet = f"“{_REVIEW_WORDS}” The budget is $50,000."
    (line,) = proof.for_window(review_row(bullet, heading="Decisions"))["lines"]
    assert not line["places"]


@pytest.mark.parametrize("kind", ["decisions", "actions"])
def test_review_lookup_does_not_strip_other_kinds(kind: str) -> None:
    said = proof.Transcript([proof.Piece(_REVIEW_WORDS, 54.8, 59.4)])
    text = f"[00:54] “{_REVIEW_WORDS}” The budget is $50,000."
    assert not said.prove(text, kind=kind).places


@pytest.mark.parametrize("heading", ["## Check recording", "Check the recording:"])
def test_review_recognizes_existing_section_formats(heading: str) -> None:
    row = review_row(f"“{_REVIEW_WORDS}” Verify the name.")
    row["metadata_json"] = row["metadata_json"].replace("**Check recording**", heading)
    (line,) = proof.for_window(row)["lines"]
    assert line["places"][0]["start"] == 54.8


def test_review_does_not_guess_between_repeated_quotes() -> None:
    said = proof.Transcript(
        [
            proof.Piece(_REVIEW_WORDS, 4.0, 8.0),
            proof.Piece(_REVIEW_WORDS, 54.8, 59.4),
        ]
    )
    assert not said.prove(f"[00:54] “{_REVIEW_WORDS}” Verify the name.", kind="review").places


@pytest.mark.parametrize("gap,second_speaker", [(1.0, "Ravi"), (1.0, "Karen"), (60.0, "Ravi")])
def test_review_quote_across_sentences_keeps_context_boundaries(
    gap: float, second_speaker: str
) -> None:
    first = "I will investigate the payment service logs."
    second = "Then I will send the results to Slack."
    said = proof.Transcript(
        [
            proof.Piece(first, 50.0, 54.0, "Ravi"),
            proof.Piece(second, 54.0 + gap, 59.0 + gap, second_speaker),
        ]
    )
    found = said.prove(f"“{first} {second}” Verify the service name.", kind="review")
    assert bool(found.places) == (gap == 1.0 and second_speaker == "Ravi")
    if found.places:
        assert found.places[0].text == f"{first} {second}"
        assert not found.sure


@pytest.mark.parametrize("kind", ["decisions", "actions"])
def test_a_long_quote_cannot_confirm_a_new_commitment_after_it(kind: str) -> None:
    said = proof.Transcript([proof.Piece(_REVIEW_WORDS, 54.8, 59.4)])
    quote = f"“{_REVIEW_WORDS}”"
    assert said.prove(quote, kind=kind).sure
    added = said.prove(f"{quote} We decided to delete the logs instead.", kind=kind)
    assert not added.sure


@pytest.mark.parametrize("quote", [f"“{_REVIEW_WORDS}”", f'"{_REVIEW_WORDS}"'])
def test_review_source_when_the_explanation_precedes_the_quote(quote: str) -> None:
    bullet = f"[00:54] The system name needs verification: {quote}"
    (line,) = proof.for_window(review_row(bullet))["lines"]
    assert line["places"][0]["start"] == 54.8
    assert not line["sure"]


def test_review_with_two_quotations_cannot_be_assigned_to_one() -> None:
    bullet = f'“{_REVIEW_WORDS}” Or was it "the wrong server"?'
    (line,) = proof.for_window(review_row(bullet))["lines"]
    assert not line["places"]
