"""Pre-meeting briefs (brief.py) from invented past meetings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from talkies import brief
from talkies.joining import NEXT_WRITE_UP

GENERAL = """**Summary**
The team reviewed the launch plan.

**Key points**
- Beta is on track

**Decisions**
- Ship the beta on **Friday**
- Keep pricing as is

**Action items**
- [ ] Ana: draft the announcement, by Thursday
- [x] Ben: book the room
- [ ] Ben: check the pricing page
"""

HEADINGS = """## Summary
Sprint planning.

## Decisions
None noted.

## Next steps
1. Chen: write the migration plan
2. none
"""

STANDUP = """**Ana**
- Done: release notes

**Blockers**: none

- [ ] Chen: unblock the build
"""


def row(
    meeting_id: int,
    created: str,
    *,
    calendar: dict[str, Any] | None = None,
    summary: str = "",
    voices: dict[str, Any] | None = None,
    private: bool = False,
    app: str | None = "Zoom",
) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if calendar:
        metadata["calendar"] = calendar
    if summary:
        metadata["summary"] = summary
    if voices:
        metadata["voices"] = voices
    if private:
        metadata["private"] = True
    return {
        "id": meeting_id,
        "mode": "meeting",
        "status": "saved",
        "created_at": created,
        "app_name": app,
        "metadata_json": json.dumps(metadata),
    }


SYNC = {
    "title": "Launch sync #12",
    "uid": "launch@example.com",
    "start": "2026-12-07T10:00:00+00:00",
    "attendees": [
        {"name": "Ana Lopez", "email": "ana@example.com"},
        {"name": "Ben Okafor", "email": "ben@example.com"},
    ],
}


def test_sections_of_a_write_up() -> None:
    assert brief.sections(GENERAL) == {
        "decisions": [("Ship the beta on Friday", False), ("Keep pricing as is", False)],
        "actions": [
            ("Ana: draft the announcement, by Thursday", False),
            ("Ben: book the room", True),
            ("Ben: check the pricing page", False),
        ],
    }
    assert brief.sections(HEADINGS) == {
        "decisions": [],
        "actions": [("Chen: write the migration plan", False)],
    }
    # No action items heading: a checklist line anywhere counts.
    assert brief.sections(STANDUP)["actions"] == [("Chen: unblock the build", False)]
    assert brief.sections("**Decisions:** Go with plan B\n") == {
        "decisions": [("Go with plan B", False)],
        "actions": [],
    }


def decisions(summary: str) -> list[str]:
    return [text for text, _done in brief.sections(summary)["decisions"]]


def actions(summary: str) -> list[str]:
    return [text for text, _done in brief.sections(summary)["actions"]]


# Write-ups as the templates ask for them, and what was read from them before other shapes were.
USUAL = [
    (GENERAL, 2, 3),
    (HEADINGS, 0, 1),
    (STANDUP, 0, 1),
    ("**Summary**\nA quiet week.\n\n**Decisions**\n- None\n\n**Action items**\n- [ ] None\n", 0, 0),
    (
        "## Decisions\n- Move to Postgres\n- **Pricing**: keep it as is\n  - until March\n\n"
        "## Action items\n- [ ] Ben: book the room\n  - the one upstairs\n- [x] You: tell Ana\n\n"
        "## Budget review\n- 80% spent\n",
        3,
        3,
    ),
    (
        "**Summary**\nA one-on-one.\n\n**Topics**\n- Growth\n\n**Feedback**\n- Good demo\n\n"
        "**Action items**\n- [ ] Ana: share the plan\n\n_Written from half of the call._\n",
        0,
        1,
    ),
    (
        "**Needs and pain points**\n- Slow exports\n\n**Objections and questions**\n- Price\n\n"
        "**Commitments**\n- Send the quote\n\n**Next steps**\n- [ ] You: send it, by Friday\n",
        0,
        2,
    ),
    (
        "**Strengths** and **Concerns**\n- Clear\n\n**Questions asked**\n- Why us?\n\n"
        "**Next steps**\n1. Chen: a second round\n2. Ana: the references\n\n**Risks**: none\n",
        0,
        2,
    ),
    (
        "# Notes\n\nKey decisions:\n* Hire two\n\nTo-dos:\n* Cy: the advert\n\nOther:\n* Lunch\n",
        1,
        1,
    ),
]


@pytest.mark.parametrize(("summary", "decided", "to_do"), USUAL)
def test_usual_write_ups_read_as_they_did(summary: str, decided: int, to_do: int) -> None:
    lines = [" ".join(line.replace("**", "").split()) for line in summary.splitlines()]
    assert (len(decisions(summary)), len(actions(summary))) == (decided, to_do)
    for text in [*decisions(summary), *actions(summary)]:  # its own words, with nothing before
        assert any(line.partition(" ")[2] in {text, f"[ ] {text}", f"[x] {text}"} for line in lines)


@pytest.mark.parametrize(
    "heading",
    ["## 2. Decisions", "2. Decisions", "2. **Decisions**", "**2. Decisions**", "- **Decisions:**"]
    + ["## What we decided", "**Agreed**", "**Agreements**", "**Decision**", "What was agreed:"]
    + ["**Decisions & agreements**", "### Decisions (final)", "**Key points and decisions**"]
    + ["## ✅ Decisions", "**Decisions** we made", "**Decisions from the call**"],
)
def test_headings_of_decisions(heading: str) -> None:
    assert decisions(f"Hello.\n\n{heading}\n- Stop the second region\n") == [
        "Stop the second region"
    ]


@pytest.mark.parametrize(
    "heading",
    ["## Tasks", "**Next steps & owners**", "**3. Action items**", "3. Action items", "**To do:**"]
    + ["**Action items (open)**", "**Commitments** we made", "Agreed next steps:", "## Action plan"]
    + ["**Next steps for the team**", "**Follow-up actions**", "**Risks and next steps**"]
    + ["**Who does what**", "**Next steps (by owner)**"],
)
def test_headings_of_to_dos(heading: str) -> None:
    for bullet in ("- ", "- [ ] ", "- [] ", "[ ] "):
        summary = f"{heading}\n{bullet}Ben: start load testing\n"
        assert actions(summary) == ["Ben: start load testing"]


@pytest.mark.parametrize(
    "heading",
    ["## Summary", "**Discussion**", "**Open questions**", "**Risks & blockers**", "Notes:"]
    + ["**Open questions:** who pays?", "4. **Discussion**", "**Questions for Ana**", NEXT_WRITE_UP]
    + ["## Budget review", "# Cloud", "**Open decisions**", "**Decisions needed**"]
    + ["**Previous action items**", "**Undecided**", "**Follow-up questions**"]
    + ["**Check recording**", "**Check the recording:**", "## Check recording"],
)
def test_a_section_of_its_own_ends_the_one_before(heading: str) -> None:
    after = f"\n\n{heading}\n- The second region is slow\n\nIt costs too much.\n"
    assert decisions(f"## Decisions\n- Stop it{after}") == ["Stop it"]
    assert actions(f"## Next steps\n- Ben: stop it{after}") == ["Ben: stop it"]


@pytest.mark.parametrize("heading", ["**Decisions**", "**Action items**"])
def test_an_unclear_commitment_never_becomes_a_confirmed_outcome(heading: str) -> None:
    summary = f'{heading}\n- Check the logs\n\n**Check recording**\n- [01:24] "Cancel the launch."'
    assert actions(summary) + decisions(summary) == ["Check the logs"]


def test_review_checkboxes_are_excluded_from_the_loose_checklist_fallback() -> None:
    summary = (
        "- [ ] Leo: email the team\n\n**Check recording**\n- [ ] Cancel the launch?\n"
        "## Decisions\n- Retain the backup"
    )
    assert actions(summary) == ["Leo: email the team"]
    assert decisions(summary) == ["Retain the backup"]
    assert brief.tick(summary, "Cancel the launch?") is None


@pytest.mark.parametrize("heading", ["**Cloud**", "### Cloud", "**Cloud:**", "Cloud:", "__Cloud__"])
def test_a_topic_inside_the_decisions_does_not_end_them(heading: str) -> None:
    for first in ("", "- Hire two\n"):
        summary = (
            f"## Decisions\n{first}\n{heading}\n- Stop the second region\n\n"
            f"{heading.replace('Cloud', 'Risk engine')}\n- Keep it\n\n"
            "**Next steps**\n- Ben: the budget\n"
        )
        assert decisions(summary) == (
            ["Hire two"] * bool(first) + ["Cloud: Stop the second region", "Risk engine: Keep it"]
        )
        assert actions(summary) == ["Ben: the budget"]
    # Headings that are all as deep: the first comes straight after the section's.
    flat = "## Decisions\n\n## Cloud\n- Stop it\n\n## Hiring\n- Hire two\n\n## Summary\n- Short\n"
    assert decisions(flat) == ["Cloud: Stop it", "Hiring: Hire two"]


def test_after_a_checklist_only_more_of_it_goes_on_under_another_heading() -> None:
    summary = (
        "**Action items**\n- [ ] Ana: the plan\n\n**Ben**\n- [ ] start load testing\n\n"
        "**Budget**\n- 80% spent\n\nIt will do.\n"
    )
    assert actions(summary) == ["Ana: the plan", "Ben: start load testing"]
    assert actions(summary.replace("**Action", "## **Action").replace("**B", "## **B")) == [
        "Ana: the plan",
        "Ben: start load testing",
    ]


def test_sections_that_are_bullets_themselves() -> None:
    summary = (
        "1. **Summary**\n   - Short\n2. **Decisions**\n   - Stop it\n3. **Action items**\n"
        "   - Ben: tell them\n4. **Risks**\n   - Many\n"
    )
    assert (decisions(summary), actions(summary)) == (["Stop it"], ["Ben: tell them"])
    topic = "**Cloud**\n- Costs rose\n- **Decisions:**\n  - Stop it\n- Latency is fine\n"
    assert decisions(topic) == ["Stop it"]
    inside = "**Next steps**\n- **Tasks:**\n  - Ben: go\n- **Updates:**\n  - Cy: ask\n- Ana: dig\n"
    assert actions(inside) == ["Ben: go", "Cy: ask", "Ana: dig"]


OWNED = [
    "**Action items**\n\n**You**\n- [ ] send the quote\n\n**Ben**\n- [ ] start load testing\n",
    "**Action items**\n\n**You:**\n- send the quote\n\n**Ben:**\n- start load testing\n",
    "## Action items\n### You\n1. send the quote\n### Ben\n1. start load testing\n",
    "**Action items**\n- **You**\n  - [ ] send the quote\n- **Ben**\n  - [ ] start load testing\n",
    "**Tasks**\n- You:\n\t- send the quote\n- Ben:\n\t- start load testing\n",
    "**Tasks**\n**You:** send the quote\n**Ben:** start load testing\n",
    "**Your next steps**\nYou: send the quote\nBen: start load testing\n",
    "**Tasks**\n| Owner | Task |\n|---|---|\n| You | send the quote |\n"
    "| **Ben** | start load testing |\n",
    "**Tasks**\n\nWhat | Who\n:-- | --:\nsend the quote | You\nstart load testing | Ben\n",
    "**Tasks**\n\n| # | Task | Who | Status |\n|---|---|---|---|\n"
    "| 1 | send the quote | You | Open |\n| 2 | start load testing | Ben | – |\n",
]


@pytest.mark.parametrize("summary", OWNED)
def test_whose_a_to_do_is_goes_before_it_and_each_can_be_ticked(summary: str) -> None:
    you, ben = "You: send the quote", "Ben: start load testing"
    assert brief.sections(summary)["actions"] == [(you, False), (ben, False)]
    for text in (you, ben):
        ticked = brief.tick(summary, text)
        assert ticked is not None
        assert brief.sections(ticked)["actions"] == [(you, text == you), (ben, text == ben)]
        again = brief.tick(ticked, text, False)
        assert again is not None
        assert brief.sections(again)["actions"] == [(you, False), (ben, False)]
        assert len(ticked.splitlines()) == len(again.splitlines()) == len(summary.splitlines())


def test_whose_it_is_is_said_once() -> None:
    summary = (
        "**Action items**\n**Cloud**\n- [ ] Ben: stop it\n- [ ] ask Ana\n\n"
        "**Ana Lopez**\n- [ ] Ana Lopez to answer\n\n**Action items for Cy**\n- [ ] dig\n"
    )
    assert actions(summary) == [
        "Ben: stop it",
        "Cloud: ask Ana",
        "Ana Lopez to answer",
        "Cy: dig",
    ]


def test_a_table_of_to_dos() -> None:
    summary = (
        "**Action items**\n\n| Owner | Task | By | Status |\n|---|---|---|---|\r\n"
        "| You | send: the quote | Wed | Open |\r\n| – | book a room | – | Done |\n"
        "| None | None | – | |\n\nBen will also call.\n"
    )
    assert brief.sections(summary)["actions"] == [
        ("You: send: the quote, by Wed", False),
        ("book a room", True),
        ("Ben will also call.", False),
    ]
    assert brief.tick(summary, "You: send: the quote, by Wed") == summary.replace(
        "| You", "| [x] You"
    )
    assert brief.sections(brief.tick(summary, "book a room", False) or "")["actions"][1] == (
        "book a room",
        False,
    )


def test_sentences_under_their_heading() -> None:
    summary = (
        "**Decisions**\nThe team agreed to stop the second region.\n\n"
        "**Action items**\nBen will start load testing.\n**Ana** sends the quote.\n"
    )
    assert decisions(summary) == ["The team agreed to stop the second region."]
    assert actions(summary) == ["Ben will start load testing.", "Ana sends the quote."]
    ticked = brief.tick(summary, "Ben will start load testing.")
    assert ticked == summary.replace("Ben will", "[x] Ben will")
    assert brief.sections(ticked)["actions"][0] == ("Ben will start load testing.", True)
    # A decision in bold with nothing under it is one; with reasons under it, it goes before them.
    bold = "**Decisions**\n\n**Stop the second region**\n\n**Keep the price**\n- It sells\n"
    assert decisions(bold) == ["Stop the second region", "Keep the price: It sells"]


def test_a_sentence_about_the_list_is_no_item() -> None:
    summary = (
        "**Decisions**\nThe team made two decisions.\n- Ship on Friday\n- Hire two\n\n"
        "**Next steps**\nHere is what was agreed on:\n- Ben: tag it\n\n"
        "Let me know if I missed any.\n"
    )
    assert decisions(summary) == ["Ship on Friday", "Hire two"]
    assert actions(summary) == ["Ben: tag it"]
    checklist = "**Action items**\nBusy week.\n- [ ] Ben: tag it\n\nThey meet again in May.\n"
    assert actions(checklist) == ["Ben: tag it"]


def test_ticking_one_leaves_the_others_on_the_list() -> None:
    """A plain bullet has a box once it is ticked: that makes no checklist of the rest."""

    summary = "**Tasks**\n- Ben: tag it\n\nAna will call.\n\n**Cy**\n- dig\n"
    items = ["Ben: tag it", "Ana will call.", "Cy: dig"]
    for text in items:
        summary = brief.tick(summary, text) or ""
        assert actions(summary) == items
    assert [done for _text, done in brief.sections(summary)["actions"]] == [True] * 3


def test_decisions_and_to_dos_under_one_heading() -> None:
    summary = "**Decisions and action items**\n- Stop the second region\n- [ ] Ben: tell them\n"
    assert decisions(summary) == ["Stop the second region"]
    assert actions(summary) == ["Ben: tell them"]


@pytest.mark.parametrize(
    "nothing",
    ["None", "None.", "None noted", "No decisions", "No decisions were made.", "None were made."]
    + ["None discussed", "(none)", "*None*", "_None._", "–", "—", "N/A", "Nothing decided"]
    + ["No action items were assigned.", "No formal decisions were made during the call."]
    + ["No decisions or action items were recorded.", "There were no decisions.", "Ben: none"]
    + ["None explicitly stated in the transcript.", "No decisions were made about the price."]
    + ["No action items yet", "Not discussed", "None (a status call)", "No further action needed"]
    + ["No decisions were made. It was a status call.", "Nothing to report.", "**None**"]
    + ["The team did not make any decisions.", "None identified in the provided transcript."],
)
def test_nothing_is_never_an_item(nothing: str) -> None:
    for heading in ("**Decisions**", "## Action items"):
        for line in (f"- {nothing}", f"- [ ] {nothing}", nothing, f"\n{nothing}\n"):
            read = brief.sections(f"{heading}\n{line}\n\n**Summary**\nShort.\n")
            assert read == {"decisions": [], "actions": []}
    assert decisions(f"**Decisions:** {nothing}\n") == []


@pytest.mark.parametrize(
    "item",
    ["No deploys on Fridays", "None of the old keys may be used after Monday", "No new hires"]
    + ["No decisions without Ana in the room", "Nothing ships before the audit", "Not in March"]
    + ["No tasks are assigned without an owner", "No action items go out before Ben has read them"]
    + ["None, but Ben will check the price", "No decision was made on price; Ben to ask Ana"]
    + ["Nothing decided in the call goes out before Friday", "Nil returns are sent by Ben"],
)
def test_an_item_that_begins_with_no_stays(item: str) -> None:
    for line in (f"- {item}", item):
        assert decisions(f"**Decisions**\n{line}\n") == [item]
        assert actions(f"**Action items**\n{line}\n") == [item]


def test_titles_compare_without_dates_and_numbers() -> None:
    assert brief.normalise_title("Launch sync #12") == brief.normalise_title("Launch Sync - #11")
    assert brief.normalise_title("Weekly 1:1, Dec 7") == brief.normalise_title("weekly 1:1")
    assert brief.normalise_title("Launch sync") != brief.normalise_title("Design review")


def test_a_brief_from_the_same_series_title_and_people() -> None:
    rows = [
        # Newest first, as store.search returns them.
        row(9, "2026-12-07T10:01:00+00:00", calendar=SYNC),  # the meeting being recorded
        row(
            8,
            "2026-12-03T15:00:00+00:00",
            calendar={"title": "Design review", "attendees": [{"name": "Chen Wu"}]},
            summary=GENERAL,
        ),
        row(
            7,
            "2026-11-30T10:00:00+00:00",
            calendar={**SYNC, "title": "Launch sync #11"},
            summary=GENERAL,
        ),
        row(
            6,
            "2026-11-28T09:00:00+00:00",
            voices={"them-1": {"name": "Ana"}},
            summary=HEADINGS,
            app=None,
        ),
        row(
            5,
            "2026-11-23T10:00:00+00:00",
            calendar={"title": "Launch Sync #10", "attendees": []},
            summary=STANDUP,
        ),
        row(4, "2026-11-20T10:00:00+00:00", calendar=SYNC, summary=GENERAL, private=True),
        row(3, "2026-11-16T10:00:00+00:00", calendar=SYNC),
    ]
    built = brief.build(SYNC, rows, exclude=[9])
    assert [(m["id"], m["why"]) for m in built["meetings"]] == [
        (7, "Same meeting"),
        (5, "Same name"),
        (3, "Same meeting"),
    ]
    assert built["meetings"][0]["title"] == "Launch sync #11"
    assert built["meetings"][0]["written"] and not built["meetings"][2]["written"]
    assert [item["text"] for item in built["decisions"]] == [
        "Ship the beta on Friday",
        "Keep pricing as is",
    ]
    assert [(item["text"], item["meeting_id"]) for item in built["actions"]] == [
        ("Ana: draft the announcement, by Thursday", 7),
        ("Ben: check the pricing page", 7),
        ("Chen: unblock the build", 5),
    ]
    assert built["headline"] == "3 earlier meetings, 3 open action items"
    assert built["attendees"] == ["Ana Lopez", "Ben Okafor"]


def test_people_alone_find_meetings_for_a_small_meeting() -> None:
    one_on_one = {  # from Calendar on a Mac, which says which invitee is the user
        "title": "Catch-up",
        "self_known": True,
        "attendees": [{"name": "Ana Lopez", "email": "ana@example.com"}],
    }
    rows = [
        row(6, "2026-11-28T09:00:00+00:00", voices={"them-1": {"name": "Ana"}}, summary=HEADINGS),
        row(
            5,
            "2026-11-20T09:00:00+00:00",
            calendar={
                "title": "Hiring",
                "attendees": [{"name": "A. Lopez", "email": "ANA@example.com"}],
            },
        ),
        row(4, "2026-11-10T09:00:00+00:00", voices={"them-1": {"name": "Chen"}}),
    ]
    built = brief.build(one_on_one, rows)
    assert [(m["id"], m["why"], m["title"]) for m in built["meetings"]] == [
        (6, "With Ana Lopez", "Zoom call"),
        (5, "With Ana Lopez", "Hiring"),
    ]
    assert [item["text"] for item in built["actions"]] == ["Chen: write the migration plan"]
    # In a big meeting one shared person is not enough.
    big = {
        "title": "All hands",
        "attendees": [{"name": f"Person {n}"} for n in range(8)] + one_on_one["attendees"],
    }
    assert brief.build(big, rows)["meetings"] == []


def test_nothing_known_yet() -> None:
    built = brief.build({"title": "Intro call", "attendees": [{"name": "Dana Kim"}]}, [])
    assert built["meetings"] == [] and built["actions"] == []
    assert built["headline"] == "No earlier meetings with this name or these people"
    unwritten = brief.build(SYNC, [row(3, "2026-11-16T10:00:00+00:00", calendar=SYNC)])
    assert unwritten["headline"] == "1 earlier meeting, no notes written up"


def test_meetings_after_now_are_left_out() -> None:
    rows = [row(3, "2026-12-08T10:00:00+00:00", calendar=SYNC)]
    assert brief.build(SYNC, rows, now=datetime(2026, 12, 7, 10, tzinfo=UTC))["meetings"] == []


def test_from_an_ics_the_user_is_not_someone_two_meetings_share() -> None:
    me = {"name": "Sam Rivera", "email": "sam@example.com"}
    ana = {"name": "Ana Lopez", "email": "ana@example.com"}
    ben = {"name": "Ben Okafor", "email": "ben@example.com"}
    rows = [
        row(9, "2026-11-28T09:00:00+00:00", calendar={"title": "Pricing", "attendees": [me, ben]}),
        row(8, "2026-11-27T09:00:00+00:00", calendar={"title": "Hiring", "attendees": [me, ana]}),
    ]
    with_ana = {"title": "Catch-up", "attendees": [me, ana]}  # no self_known: an .ics
    # Too little history to tell who the user is: Sam alone in common is not enough (Ben's
    # meeting), Sam and Ana are.
    assert [m["id"] for m in brief.build(with_ana, rows)["meetings"]] == [8]
    rows.append(
        row(7, "2026-11-26T09:00:00+00:00", calendar={"title": "Design", "attendees": [me, ben]})
    )
    # Sam is on every invitation, so Sam is the user: Ana's meeting is found, Ben's aren't.
    assert [m["id"] for m in brief.build(with_ana, rows)["meetings"]] == [8]


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("**You:** move `__init__.py`", "You: move `__init__.py`"),
        ("__You:__ rename user__id to id", "You: rename user__id to id"),
        ("__Ben__: call Ana", "Ben: call Ana"),
        ("__call ana back__ today", "call ana back today"),
    ],
)
def test_bold_goes_and_the_underscores_of_code_stay(written: str, read: str) -> None:
    summary = f"## Action items\n- [ ] {written}\n"
    assert brief.sections(summary)["actions"] == [(read, False)]
