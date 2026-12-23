"""Home's decisions and open action items: read from write-ups, and ticked in them."""

from __future__ import annotations

import contextlib
import json
import threading
from datetime import datetime, timedelta

from test_service import service

from talkies import brief, meeting_recall

NOW = datetime(2026, 12, 10, 12, 0).astimezone()
SUMMARY = """**Decisions**
- Ship the beta on Friday
- Keep the old importer until March

**Action items**
- [ ] Ana: send the pricing draft
- [x] Bo: book the room
"""


def row(number: int, days_ago: float = 1, *, summary: str = SUMMARY, **extra) -> dict:
    metadata = {"summary": summary, **extra.pop("metadata", {})}
    return {
        "id": number,
        "mode": "meeting",
        "status": "saved",
        "app_name": "Zoom",
        "created_at": (NOW - timedelta(days=days_ago)).isoformat(),
        "metadata_json": json.dumps(metadata),
        **extra,
    }


def texts(items: list[dict]) -> list[str]:
    return [item["text"] for item in items]


def test_decisions_and_open_items_name_their_meeting() -> None:
    found = meeting_recall.recall([row(4, metadata={"title": "Beta check-in"})], now=NOW)
    assert texts(found["decisions"]) == [
        "Ship the beta on Friday",
        "Keep the old importer until March",
    ]
    assert texts(found["actions"]) == ["Ana: send the pricing draft"]
    assert found["actions"][0]["meeting_id"] == 4
    assert found["actions"][0]["title"] == "Beta check-in"
    assert found["open_actions"] == 1 and found["meetings"] == found["written"] == 1


def test_private_discarded_failed_and_old_meetings_are_left_out() -> None:
    found = meeting_recall.recall(
        [
            row(1, metadata={"private": True}),
            row(2, status="cancelled"),
            row(3, status="failed"),
            row(4, mode="note"),
            row(5, 45),
        ],
        now=NOW,
    )
    assert found["decisions"] == found["actions"] == []
    assert found["meetings"] == 1 and found["written"] == 0
    assert found["latest"]["meeting_id"] == 5


def test_an_item_done_or_said_again_in_a_newer_meeting_shows_once() -> None:
    newer = "## Next steps\n- [x] Ana: send the pricing draft\n- Cy: call the venue\n"
    older = "**Action items**\n- [ ] Ana: Send the pricing draft\n- [ ] Cy: call the venue\n"
    found = meeting_recall.recall([row(2, 1, summary=newer), row(1, 5, summary=older)], now=NOW)
    assert texts(found["actions"]) == ["Cy: call the venue"]
    assert found["actions"][0]["meeting_id"] == 2


def test_a_long_list_is_cut_and_counted() -> None:
    summary = "**Action items**\n" + "".join(f"- [ ] Task {n}\n" for n in range(20))
    found = meeting_recall.recall([row(1, summary=summary)], now=NOW)
    assert len(found["actions"]) == meeting_recall.MAX_ACTIONS and found["open_actions"] == 20


def test_ticking_changes_one_line_and_reads_back_as_done() -> None:
    ticked = brief.tick(SUMMARY, "ana: send the pricing draft")
    assert ticked == SUMMARY.replace("[ ] Ana", "[x] Ana")
    assert brief.tick(ticked, "Ana: send the pricing draft", False) == SUMMARY
    plain = "## Next steps\r\n1. **Cy**: call the venue\r\n"
    assert brief.tick(plain, "Cy: call the venue") == (
        "## Next steps\r\n1. [x] **Cy**: call the venue\r\n"
    )


def test_only_an_action_item_can_be_ticked() -> None:
    # The same words under Decisions, or in a section of its own, are not the action item.
    twice = "**Decisions**\n- Call Cy\n\n**Topics**\n- Call Cy\n\n**Action items**\n- [ ] Call Cy\n"
    assert brief.tick(twice, "Call Cy") == twice.replace("[ ]", "[x]")
    assert brief.tick(SUMMARY, "Ship the beta on Friday") is None
    assert brief.tick(SUMMARY, "Something else") is None
    assert brief.tick("Next steps: Cy calls the venue\n", "Cy calls the venue") is None  # no bullet


def test_ticking_on_home_reaches_the_meeting_and_its_note(tmp_path, monkeypatch) -> None:
    from talkies.store import write_note

    instance = service(tmp_path, monkeypatch)
    started = datetime.now().astimezone()
    note = write_note("meeting", "We talked.", None, started)
    item = instance.store.save(
        mode="meeting",
        text="We talked.",
        audio_path=None,
        note_path=note,
        metadata={"summary": SUMMARY},
        status="saved",
    )
    shown = instance.handle({"command": "home_recall"})
    assert texts(shown["actions"]) == ["Ana: send the pricing draft"]
    tick = {"command": "tick_action", "meeting_id": item, "text": shown["actions"][0]["text"]}
    assert instance.handle(tick) == {"ok": True, "done": True}
    assert instance.handle({"command": "home_recall"})["actions"] == []
    assert "- [x] Ana: send the pricing draft" in note.read_text()
    assert instance.handle({**tick, "done": False})["ok"]  # Undo
    assert texts(instance.handle({"command": "home_recall"})["actions"]) == [tick["text"]]
    assert instance.handle({**tick, "text": "Nothing like it"})["ok"] is False
    assert instance.handle({**tick, "meeting_id": 999})["ok"] is False
    instance._writing_up.add(item)
    assert "writing this meeting up" in instance.handle(tick)["error"]


def test_a_write_up_begins_before_or_after_a_tick_never_during_it(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = instance.store.save(
        mode="meeting", text="We talked.", audio_path=None, note_path=None,
        metadata={"summary": SUMMARY}, status="saved",
    )  # fmt: skip
    order: list[str] = []
    begun: list[threading.Thread] = []

    def write_up() -> None:
        with contextlib.suppress(ValueError):  # no model here: it had claimed the meeting by then
            instance.write_up_meeting(transcript_id=meeting)

    def tick(summary: str, text: str, done: bool) -> str | None:
        begun.append(threading.Thread(target=write_up))
        begun[0].start()
        begun[0].join(0.3)  # all the time it needs, were nothing in its way
        return real_tick(summary, text, done)

    def save(*args, **kwargs):
        order.append("ticked")
        return real_save(*args, **kwargs)

    real_tick, real_save = brief.tick, instance.store.update_metadata
    monkeypatch.setattr(brief, "tick", tick)
    monkeypatch.setattr(instance.store, "update_metadata", save)
    monkeypatch.setattr(instance, "_notes_provider", lambda: order.append("writing up"))
    request = {
        "command": "tick_action",
        "meeting_id": meeting,
        "text": "Ana: send the pricing draft",
    }
    assert instance.handle({**request, "done": True})["ok"]
    begun[0].join(5)
    assert order == ["ticked", "writing up"]
    assert "- [x] Ana" in json.loads(instance.store.get(meeting)["metadata_json"])["summary"]
