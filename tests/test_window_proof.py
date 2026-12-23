"""What the service gives the window for hearing a line's proof, and for the to-do list."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from proof_meetings import TUNED
from test_proof import row_of
from test_service import service

from talkies import window_proof

NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)


def item(text: str, whose: str, days_ago: float = 1, title: str = "Sync") -> dict:
    created = (NOW - timedelta(days=days_ago)).isoformat()
    return {"text": text, "whose": whose, "done": False, "title": title, "created_at": created}


def test_a_to_do_is_somebodys_only_when_the_write_up_says_who() -> None:
    found = window_proof.grouped(
        [
            item("You: call the venue", "you"),
            item("Himadri Mishra: call Bo", "you"),
            item("You and Ana: test it", "you"),
            item("You will send the plan", "you"),
            item("Ana: send the draft", "others"),
            item("Team: test it", "others"),
            item("Speaker 2: write it down", "others"),
            item("Hire a tester", "", 8),
        ],
        now=NOW,
    )
    assert [(one["group"], one["say"], one["older"]) for one in found] == [
        ("you", "Call the venue", False),
        ("you", "Call Bo", False),
        ("you", "You and Ana: test it", False),
        ("you", "You will send the plan", False),
        ("others", "Ana: send the draft", False),
        ("", "Team: test it", False),
        ("", "Speaker 2: write it down", False),
        ("", "Hire a tester", True),
    ]


def test_the_copied_list_has_the_headings_of_the_page() -> None:
    found = window_proof.grouped(
        [
            item("Ana: send the draft", "others"),
            item("You: call the venue", "you", title="Party"),
            item("You: water it", "you", 20),
        ],
        now=NOW,
    )
    assert window_proof.as_text(found) == (
        "You said you would\n- Call the venue (Party)\n\n"
        "You’re waiting for\n- Ana: send the draft (Sync)\n\n"
        "You said you would, older\n- Water it (Sync)"
    )


def test_the_service_copies_what_is_open_or_done_and_never_a_private_meetings(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    for summary, private in (
        ("**Action items**\n- [ ] You: call Bo\n- [x] Ana: book it", False),
        ("**Action items**\n- [ ] You: keep this quiet", True),
    ):
        instance.store.save(
            mode="meeting", text="We talked.", audio_path=None, note_path=None,
            metadata={"summary": summary, "title": "Sync", "private": private}, status="saved",
        )  # fmt: skip
    assert instance.handle({"command": "copy_todos"}) == {"ok": True, "copied": 1}
    assert instance.injector.value == "You said you would\n- Call Bo (Sync)"
    instance.handle({"command": "copy_todos", "done": True})
    assert instance.injector.value == "You’re waiting for\n- Ana: book it (Sync)"
    listed = instance.handle({"command": "home_todos"})["items"]
    assert [(one["group"], one["say"]) for one in listed] == [
        ("you", "Call Bo"),
        ("others", "Ana: book it"),
    ]


def test_the_window_gets_the_places_of_the_meetings_it_asks_for(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    row, _truth = row_of(TUNED[0])
    metadata = json.loads(row["metadata_json"])
    ident = instance.store.save(
        mode="meeting", text=row["text"], audio_path=None, note_path=None,
        metadata=metadata, status="saved",
    )  # fmt: skip
    (found,) = instance.handle({"command": "proofs", "ids": [ident, 999]})["meetings"]
    assert found["id"] == ident and found["audio"] is False
    line = next(one for one in found["lines"] if one["raw"].startswith("Hana: write"))
    (place,) = line["places"]
    # The words begin within their segment; the transcript is marked by whole ones.
    assert place["from"] == metadata["segments"][10]["start"] < place["start"]
    assert place["to"] == metadata["segments"][10]["end"] == place["end"]
    assert instance.handle({"command": "proofs"}) == {"ok": True, "meetings": []}


def test_what_is_due_leads_the_copied_list_and_says_when() -> None:
    today = {"day": "2026-12-24", "when": "today", "says": "Due today"}
    late = {"day": "2026-12-22", "when": "late", "says": "Was due Tuesday"}
    later = {"day": "2026-12-25", "when": "later", "says": "Due tomorrow"}
    found = window_proof.grouped(
        [
            {**item("Ana: send the draft", "others"), "due": today},
            {**item("You: call the venue", "you"), "due": later},
            {**item("You: water it", "you", 20), "due": late},
            {**item("You: pay the bill", "you"), "due": today},
        ],
        now=NOW,
    )
    assert window_proof.as_text(found) == (
        "Due now\n- Pay the bill (Sync, due today)\n- Water it (Sync, was due Tuesday)\n"
        "- Ana: send the draft (Sync, due today)\n\n"
        "You said you would\n- Call the venue (Sync, due tomorrow)"
    )


def test_a_day_is_kept_with_the_meeting_and_the_write_up_stays(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    now = datetime.now().astimezone()
    summary = "**Action items**\n- [ ] You: send it by tomorrow\n- [x] Bo: book the room\n"
    meeting = instance.store.save(
        mode="meeting", text="Bye.", audio_path=None, note_path=None, status="saved",
        created_at=now.replace(hour=12), metadata={"summary": summary},
    )  # fmt: skip

    def set_to(day: str, text: str = "You: send it by tomorrow", number: int = meeting) -> dict:
        return instance.handle(
            {"command": "set_due", "meeting_id": number, "text": text, "day": day}
        )

    def shown() -> dict | None:
        return instance.handle({"command": "home_todos"})["items"][0].get("due")

    assert shown()["says"] == "Due tomorrow"
    today = now.date().isoformat()
    assert set_to(today)["due"] == shown() == {"day": today, "when": "today", "says": "Due today"}
    assert instance.handle({"command": "home_recall"})["due"] == {"today": 1, "late": 0}
    lines = instance.handle({"command": "proofs", "ids": [meeting]})["meetings"][0]["lines"]
    assert [line["due"]["says"] for line in lines if "due" in line] == ["Due today"]
    # Taken away: its own words don't bring it back.
    assert set_to("") == {"ok": True, "due": None} and shown() is None
    assert json.loads(instance.store.get(meeting)["metadata_json"])["summary"] == summary
    for refused in (set_to("soon"), set_to("0026-12-24"), set_to(today, "You: other"),
                    set_to(today, number=meeting + 1)):  # fmt: skip
        assert not refused["ok"] and refused["error"]
    assert shown() is None
