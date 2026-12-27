"""A write-up put right by hand, a line at a time (corrections.py): what is read out of it, its
to-dos, decisions, days and moments, has to stay true; and the user's own notes typed later."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from test_service import service

from talkies import brief, corrections, due, notefile, outcomes, proof, share, window_home
from talkies.dashboard import DashboardError, _DashboardContext
from talkies.meeting_recall import todos
from talkies.store import write_note

NOTES = """**Summary**
We went through the pilot. Nine of twelve still use it every day.

**Decisions**
- The pilot ends on the **30th of January**
- Single sign-on comes after the export

**Action items**
- [ ] You: send Priya the numbers by Friday
- [x] Priya: ask finance about the budget
- [ ] Leo: test the export

**Open questions**
- Who pays for the second year?
"""
SAID = [
    ("them-1", "Nine of the twelve people still use it every day."),
    ("you", "Then the pilot ends on the thirtieth of January, agreed."),
    ("them-1", "Single sign-on can come after the export."),
    ("you", "I will send you the numbers by Friday."),
    ("them-1", "And I will ask finance about the budget."),
    ("them-1", "Leo said he will test the export himself."),
]
CREATED = "2026-12-23T10:00:00+00:00"  # a Wednesday


def metadata(summary: str = NOTES, **more: Any) -> dict[str, Any]:
    segments = [
        {"start": 10.0 * n, "end": 10.0 * n + 5, "text": text,
         "speaker": "you" if who == "you" else "them",
         **({} if who == "you" else {"voice": who})}
        for n, (who, text) in enumerate(SAID, 1)
    ]  # fmt: skip
    return {
        "summary": summary,
        "segments": segments,
        "voices": {"them-1": {"name": "Priya"}},
        **more,
    }


def row(about: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": 7,
        "mode": "meeting",
        "status": "saved",
        "created_at": CREATED,
        "text": " ".join(text for _who, text in SAID),
        "metadata_json": json.dumps(about),
    }


def change(about: dict[str, Any], was: str, text: str, *, add: bool = False) -> dict[str, Any]:
    """The metadata once the line ``was`` reads ``text``, as the page asks for it."""

    lines = about["summary"].split("\n")
    changes, _line = corrections.corrected(
        about, lines.index(was), was, text, add=add, row=row(about)
    )
    return {k: v for k, v in {**about, **changes}.items() if v is not None}


def line_of(about: dict[str, Any], words: str) -> str:
    return next(line for line in about["summary"].split("\n") if words in line)


def moment(about: dict[str, Any], words: str) -> tuple[float | None, bool]:
    one = next(one for one in proof.of_meeting(row(about)) if words in one.raw)
    return (one.proof.places[0].start if one.proof.places else None), one.proof.sure


# The line itself ----------------------------------------------------------------------------------


def test_a_decision_is_reworded_where_it_stands_and_nothing_else_moves() -> None:
    about = metadata()
    after = change(about, "- Single sign-on comes after the export", "SSO comes after the export")
    before = NOTES.replace("Single sign-on comes", "SSO comes")
    assert after["summary"] == before
    assert after["corrected"]
    assert [text for text, _done in brief.sections(after["summary"])["decisions"]] == [
        "The pilot ends on the 30th of January",
        "SSO comes after the export",
    ]


def test_what_was_bold_and_is_still_there_stays_bold() -> None:
    about = metadata()
    line = "- The pilot ends on the **30th of January**"
    kept = change(about, line, "The pilot stops on the 30th of January")
    assert "- The pilot stops on the **30th of January**\n" in kept["summary"]
    gone = change(about, line, "The pilot stops in February")
    assert "- The pilot stops in February\n" in gone["summary"]


@pytest.mark.parametrize(
    ("typed", "line"),
    [
        ("- send it", "- send it"),
        ("  send\tit \u2028 now ", "- send it now"),
        ("# send it", "- # send it"),
        ("[ ] send it", "- [ ] send it"),
        ("3. send it", "- 3. send it"),
        ("send | it", "- send | it"),
        ("**send** it", "- **send** it"),
    ],
)
def test_what_is_typed_stays_one_line_of_its_list(typed: str, line: str) -> None:
    about = metadata()
    after = change(about, "- Who pays for the second year?", typed)
    assert after["summary"] == NOTES.replace("- Who pays for the second year?", line)


@pytest.mark.parametrize("typed", ["# Pilot", "- Pilot", "> Pilot", "```Pilot", "| Pilot"])
def test_a_sentence_does_not_become_a_heading_a_list_or_a_fence(typed: str) -> None:
    about = metadata("**Summary**\nWe talked.\n")
    assert change(about, "We talked.", typed)["summary"] == "**Summary**\nPilot\n"


def test_a_to_do_cannot_be_ticked_or_boxed_twice_by_what_is_typed() -> None:
    about = metadata()
    after = change(about, "- [ ] Leo: test the export", "[x] Leo: test the import")
    assert "- [ ] Leo: test the import\n" in after["summary"]


def test_a_pasted_list_becomes_that_many_lines() -> None:
    about = metadata()
    after = change(
        about, "- [ ] Leo: test the export", "Leo: test it\n- Ana: ship it\n\n2) Bo: rest"
    )
    assert "- [ ] Leo: test it\n- [ ] Ana: ship it\n- [ ] Bo: rest\n" in after["summary"]


def test_an_emptied_line_is_taken_out_with_what_was_kept_of_it() -> None:
    about = metadata(
        ticked={"Priya: ask finance about the budget": "2026-12-23T12:00:00+00:00"},
        due={"Priya: ask finance about the budget": "2026-12-30"},
    )
    after = change(about, "- [x] Priya: ask finance about the budget", "  ")
    assert "finance" not in after["summary"]
    assert after["ticked"] == {} and after["due"] == {}
    assert len(brief.sections(after["summary"])["actions"]) == 2


def test_a_paragraph_taken_out_leaves_one_empty_line() -> None:
    about = metadata("One here.\n\nTwo here.\n\nThree here.\n")
    assert change(about, "Two here.", "")["summary"] == "One here.\n\nThree here.\n"


def test_a_line_that_changed_meanwhile_is_refused_and_a_tick_does_not_matter() -> None:
    about = metadata()
    at = NOTES.split("\n").index("- [ ] Leo: test the export")
    ticked = {**about, "summary": NOTES.replace("- [ ] Leo", "- [x] Leo")}
    changes, _line = corrections.corrected(ticked, at, "- [ ] Leo: test the export", "Leo: test it")
    assert "- [x] Leo: test it" in changes["summary"]
    # A line above it was added in another window: it is found by its words.
    moved = {**about, "summary": "New first line.\n\n" + NOTES}
    changes, line = corrections.corrected(moved, at, "- [ ] Leo: test the export", "Leo: test it")
    assert line == at + 2
    other = {**about, "summary": NOTES.replace("test the export", "rest")}
    with pytest.raises(ValueError, match="changed since"):
        corrections.corrected(other, at, "- [ ] Leo: test the export", "Leo: test it")


def test_a_table_keeps_its_columns() -> None:
    table = "**Action items**\n\n| Owner | Task |\n|---|---|\n| Ana | send it |\n"
    about = metadata(table)
    after = change(about, "| Ana | send it |", "| Ana | send it today |")
    assert brief.sections(after["summary"])["actions"] == [("Ana: send it today", False)]
    with pytest.raises(ValueError, match="between the columns"):
        change(about, "| Ana | send it |", "Ana sends it")
    with pytest.raises(ValueError, match="table"):
        change(about, "| Ana | send it |", "Bo", add=True)


def test_lines_that_end_as_windows_does_keep_that() -> None:
    about = metadata(NOTES.replace("\n", "\r\n"))
    after = change(about, "- [ ] Leo: test the export\r", "Leo: test it")
    assert "- [ ] Leo: test it\r\n" in after["summary"]


# Added lines --------------------------------------------------------------------------------------


def test_a_line_added_under_a_to_do_is_one_and_is_open() -> None:
    about = metadata()
    after = change(about, "- [x] Priya: ask finance about the budget", "Ana: book it", add=True)
    assert "budget\n- [ ] Ana: book it\n- [ ] Leo" in after["summary"]
    assert ("Ana: book it", False) in brief.sections(after["summary"])["actions"]


def test_a_line_added_goes_below_what_is_listed_under_that_one() -> None:
    about = metadata("**Notes**\n- One\n  - its part\n- Two\n")
    assert change(about, "- One", "New", add=True)["summary"] == (
        "**Notes**\n- One\n  - its part\n- New\n- Two\n"
    )


def test_a_line_added_under_a_heading_is_the_first_of_its_list() -> None:
    after = change(metadata(), "**Decisions**", "We stay with Leo", add=True)
    assert "**Decisions**\n- We stay with Leo\n- The pilot" in after["summary"]
    empty = metadata("## Action items\n\n## Notes\nHello there.\n")
    after = change(empty, "## Action items", "Ana: book it", add=True)
    assert brief.sections(after["summary"])["actions"] == [("Ana: book it", False)]


def test_a_numbered_list_is_counted_again() -> None:
    about = metadata("**Notes**\n1. One\n2. Two\n3. Three\n")
    assert (
        "1. One\n2. New\n3. Two\n4. Three\n" in change(about, "1. One", "New", add=True)["summary"]
    )
    assert "1. One\n2. Three\n" in change(about, "2. Two", "")["summary"]


def test_a_line_the_user_wrote_is_said_to_be_theirs_and_not_without_a_source() -> None:
    about = change(metadata(), "**Decisions**", "Lunch is on Bo", add=True)
    one = next(o for o in proof.of_meeting(row(about)) if o.raw == "Lunch is on Bo")
    assert one.yours and not one.proof.places
    shown = next(o for o in proof.for_window(row(about))["lines"] if o["raw"] == "Lunch is on Bo")
    assert shown["yours"] is True
    marks = [part.marks for block in share.paper(row(about)).blocks for part in block.parts
             if part.text == "Lunch is on Bo"]  # fmt: skip
    assert marks == [()]


# What is read out of it ---------------------------------------------------------------------------


def test_a_reworded_to_do_keeps_its_tick_and_when_it_was_done() -> None:
    old, new = "Priya: ask finance about the budget", "Priya: ask finance for the budget"
    about = metadata(ticked={old: "2026-12-23T12:00:00+00:00"})
    after = change(about, f"- [x] {old}", new)
    assert (new, True) in brief.sections(after["summary"])["actions"]
    assert after["ticked"] == {new: "2026-12-23T12:00:00+00:00"}


def test_a_day_the_user_set_goes_along_unless_the_words_name_another() -> None:
    old = "You: send Priya the numbers by Friday"
    about = metadata(due={old: "2026-12-29"})
    same = change(about, f"- [ ] {old}", "You: send Priya all the numbers by Friday")
    assert same["due"] == {"You: send Priya all the numbers by Friday": "2026-12-29"}
    none = change(about, f"- [ ] {old}", "You: send Priya the numbers")
    assert none["due"] == {"You: send Priya the numbers": "2026-12-29"}
    other = "You: send Priya the numbers by January 8"
    named = change(about, f"- [ ] {old}", other)
    assert named["due"] == {}
    assert due.of(other, row(named), named)[0].day.isoformat() == "2027-01-08"
    listed = todos([row(named)], since=datetime.fromisoformat(CREATED))
    [item] = [one for one in listed if "numbers" in one["text"]]
    assert item["due"]["day"] == "2027-01-08"


def test_a_day_that_was_taken_away_stays_away() -> None:
    old, new = "You: send Priya the numbers by Friday", "You: send Priya the figures by Friday"
    after = change(metadata(due={old: ""}), f"- [ ] {old}", new)
    assert due.of(new, row(after), after) == (None, True)


def test_what_an_older_write_up_kept_is_not_given_to_new_words() -> None:
    about = metadata(ticked={"Leo: test the import": "2026-01-01T00:00:00+00:00"},
                     due={"Leo: test the import": "2026-01-02"})  # fmt: skip
    after = change(about, "- [ ] Leo: test the export", "Leo: test the import")
    assert after["ticked"] == {} and after["due"] == {}


def test_two_to_dos_of_the_same_words_each_keep_what_was_kept() -> None:
    twice = "**Action items**\n- [ ] Ana: call\n- [ ] Ana: call\n"
    about = metadata(twice, due={"Ana: call": "2026-12-30"})
    after = change(about, "- [ ] Ana: call", "Ana: call Bo")
    assert after["due"] == {"Ana: call": "2026-12-30", "Ana: call Bo": "2026-12-30"}


def test_another_name_over_to_dos_takes_what_was_kept_of_each_with_it() -> None:
    summary = "## Action items\n### Ana\n- [x] send it\n- [ ] book it\n### Bo\n- [ ] rest\n"
    days = {"Ana: book it": "2026-12-30", "Bo: rest": "2027-01-04"}
    about = metadata(summary, ticked={"Ana: send it": "T"}, due=days)
    after = change(about, "### Ana", "Anna")
    assert after["ticked"] == {"Anna: send it": "T"}
    assert after["due"] == {"Anna: book it": "2026-12-30", "Bo: rest": "2027-01-04"}


def test_a_heading_cannot_take_the_to_dos_or_decisions_from_under_it() -> None:
    about = metadata()
    with pytest.raises(ValueError, match="no longer be to-dos"):
        change(about, "**Action items**", "What we said")
    with pytest.raises(ValueError, match="no longer be decisions"):
        change(about, "**Decisions**", "Topics")
    with pytest.raises(ValueError, match="Take out the lines under it first"):
        change(about, "**Action items**", "")
    after = change(about, "**Action items**", "Next steps")
    assert "**Next steps**\n" in after["summary"]
    assert brief.sections(after["summary"]) == brief.sections(NOTES)


def test_a_line_that_would_read_as_a_heading_takes_nothing_with_it() -> None:
    about = metadata("**Decisions**\nWe ship it.\n- Leo tests it\n")
    with pytest.raises(ValueError, match="no longer be decisions"):
        change(about, "We ship it.", "Next steps:")


# The moment a line rests on -----------------------------------------------------------------------


def test_a_line_said_a_little_better_keeps_its_moment() -> None:
    about = metadata()
    assert moment(about, "Single sign-on") == (30.0, True)
    after = change(
        about, "- Single sign-on comes after the export", "Single sign-in follows the export"
    )
    assert moment(after, "Single sign-in") == (30.0, True)
    again = change(
        after, "- Single sign-in follows the export", "Single sign-in follows that export"
    )
    assert moment(again, "Single sign-in") == (30.0, True)
    back = change(
        again, "- Single sign-in follows that export", "Single sign-on comes after the export"
    )
    assert back["reworded"] == {}


def test_another_day_in_it_is_looked_up_and_else_only_probably_there() -> None:
    about = metadata()
    line = "- The pilot ends on the **30th of January**"
    after = change(about, line, "The pilot ends on the 31st of January")
    start, sure = moment(after, "31st")
    assert start == moment(about, "The pilot ends")[0] and not sure


def test_a_line_that_says_something_else_is_looked_up_again() -> None:
    about = metadata()
    after = change(
        about, "- Who pays for the second year?", "Nine of twelve people use it every day"
    )
    assert moment(after, "Nine of twelve people")[0] == 10.0
    assert after["reworded"] == {"Nine of twelve people use it every day": ""}


def test_a_sentence_reworded_leaves_the_others_of_its_paragraph() -> None:
    about = metadata()
    line = "We went through the pilot. Nine of twelve still use it every day."
    after = change(about, line, "We looked at the pilot. Nine of twelve still use it every day.")
    assert after["reworded"] == {"We looked at the pilot.": "We went through the pilot."}
    assert moment(after, "Nine of twelve") == moment(about, "Nine of twelve")


def test_an_assistant_gets_the_new_words_with_the_old_moment() -> None:
    after = change(
        metadata(), "- Single sign-on comes after the export", "Single sign-in follows the export"
    )
    found = outcomes.find(row(after), after, after["voices"], outcomes.DECISIONS)
    [item] = [one for one in found.items if "sign-in" in one.text]
    assert item.line.at == 30.0


# In the service -----------------------------------------------------------------------------------


def _meeting(instance: Any, **more: Any) -> tuple[int, Path]:
    about = metadata(**more)
    note = write_note("meeting", "said", None, datetime.now(), notes=str(more.get("notes") or ""))
    notefile.update(note, summary=about["summary"])
    ident = instance.store.save(
        mode="meeting", text="said", audio_path=None, note_path=note, metadata=about
    )
    return ident, note


def _ask(instance: Any, path: str, **asked: Any) -> dict[str, Any]:
    command, fields = window_home.WRITES[path]
    assert set(asked) <= set(fields)
    return window_home.run(instance, {"command": command, **asked})


def _about(instance: Any, ident: int) -> dict[str, Any]:
    return json.loads(instance.store.get(ident)["metadata_json"])


def _fix(instance: Any, ident: int, was: str, text: str, **more: Any) -> dict[str, Any]:
    at = _about(instance, ident)["summary"].split("\n").index(was)
    return _ask(instance, "/api/notes/line", id=ident, line=at, was=was, text=text, **more)


def test_a_correction_reaches_the_note_and_is_taken_back(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    old = "Priya: ask finance about the budget"
    ident, note = _meeting(instance, ticked={old: "T"})
    before = _about(instance, ident)
    done = _fix(instance, ident, f"- [x] {old}", "Priya: ask finance for it")
    assert done["ok"] and "ask finance for it" in note.read_text()
    # Another one ticked since is another step: it stays, and so does its time.
    window_home.run(
        instance, {"command": "tick_action", "meeting_id": ident, "text": "Leo: test the export"}
    )
    with pytest.raises(DashboardError, match="notes have changed since"):
        context.take_back(done["undo"])
    window_home.run(
        instance,
        {
            "command": "tick_action",
            "meeting_id": ident,
            "text": "Leo: test the export",
            "done": False,
        },
    )
    back = context.take_back(done["undo"])
    assert _about(instance, ident) == before
    assert old in note.read_text()
    context.take_back(str(back["undo"]))
    assert "ask finance for it" in _about(instance, ident)["summary"]


def test_a_correction_is_refused_while_the_notes_are_being_written(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    ident, _note = _meeting(instance)
    instance._writing_up.add(ident)
    answer = _fix(instance, ident, "- [ ] Leo: test the export", "Leo: rest")
    assert not answer["ok"] and "writing this meeting up" in answer["error"]
    assert _about(instance, ident)["summary"] == NOTES
    assert not _ask(instance, "/api/notes/line", id=999, line=0, was="x", text="y")["ok"]


def test_written_again_only_once_asked_and_the_corrections_come_back(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    ident, _note = _meeting(instance)
    _fix(instance, ident, "- [ ] Leo: test the export", "Leo: test it twice")
    mine = _about(instance, ident)

    class Model:
        cloud = False
        name = summary_label = "A model"
        window_chars = 40_000

        def complete(self, *_args: Any, **_kwargs: Any) -> str:
            return "**Decisions**\n- All new\n"

        def describe(self) -> dict[str, str]:
            return {"model": "A model"}

    monkeypatch.setattr(instance, "_notes_provider", Model)
    with pytest.raises(ValueError, match="corrected these notes by hand"):
        instance.write_up_meeting(transcript_id=ident)
    assert not instance._writing_up
    instance.write_up_meeting(transcript_id=ident, replace_corrected=True)
    for thread in threading.enumerate():
        if thread.name == "talkies-write-up":
            thread.join(10)
    now = _about(instance, ident)
    assert "All new" in now["summary"] and "corrected" not in now and "reworded" not in now
    key = _ask(instance, "/api/notes/rewritten", id=ident)["undo"]
    context.take_back(key)
    # As they were, and what they were made from, which nobody had noted before.
    made_from = notefile.summary_fingerprint(instance.store.get(ident))
    assert _about(instance, ident) == {**mine, "summary_basis": made_from}
    assert _ask(instance, "/api/notes/rewritten", id=ident)["undo"] == ""


def test_own_notes_typed_later_are_saved_with_their_times_and_note(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    ident, note = _meeting(instance, notes="call Bo", note_times=[12.0])
    one = _ask(instance, "/api/notes/mine", id=ident, text="call Bo\nand A", was="call Bo")
    more = {"was": "call Bo\nand A", "since": one["undo"]}
    two = _ask(instance, "/api/notes/mine", id=ident, text="call Bo\nand Ana", **more)
    about = _about(instance, ident)
    assert (about["notes"], about["note_times"]) == ("call Bo\nand Ana", [12.0, None])
    assert "## My notes\n\ncall Bo\nand Ana\n\n## Transcript" in note.read_text()
    refused = _ask(instance, "/api/notes/mine", id=ident, text="mine", was="call Bo")
    assert refused["error"] == corrections.NOTES_CHANGED
    context.take_back(two["undo"])  # all that was typed there, not its last letters
    assert _about(instance, ident)["notes"] == "call Bo"
    assert "and Ana" not in note.read_text()


def test_own_notes_for_a_call_where_nothing_was_typed(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    ident, note = _meeting(instance)
    done = _ask(instance, "/api/notes/mine", id=ident, text="## ring Bo", was="")
    assert "## My notes\n\n\\## ring Bo\n\n## Transcript" in note.read_text()
    context.take_back(done["undo"])
    assert "My notes" not in note.read_text() and "notes" not in _about(instance, ident)


def test_notes_changed_in_an_editor_are_left_as_they_are_there() -> None:
    note = "# Call\n\n## My notes\n\nmine, by hand\n\n## Transcript\n\nHi\n"
    assert notefile.with_my_notes(note, "typed", "typed more") == note
    assert notefile.with_my_notes("# Call\n\n## Transcript\n\nHi\n", "typed", "more") == (
        "# Call\n\n## Transcript\n\nHi\n"
    )


def test_what_was_deleted_for_good_cannot_be_put_back(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    ident, _note = _meeting(instance)
    done = _fix(instance, ident, "- [ ] Leo: test the export", "Leo: rest")
    instance.replaced.forget(ident)
    assert instance.replaced.own_notes(done["undo"]) is None
    with pytest.raises(ValueError, match="any more"):
        instance.replaced.put_back(instance.store, done["undo"])
