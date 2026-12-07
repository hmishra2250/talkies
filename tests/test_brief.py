"""Pre-meeting briefs (brief.py) from invented past meetings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from talkies import brief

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
