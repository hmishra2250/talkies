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


def test_your_own_items_come_first_and_the_rest_newest_first() -> None:
    newer = "**Action items**\n" + "".join(f"- [ ] Ana: task {n}\n" for n in range(8))
    older = "**Action items**\n- [ ] Bo: book it\n- [ ] **You**: send the draft\n"
    found = meeting_recall.recall([row(2, 1, summary=newer), row(1, 5, summary=older)], now=NOW)
    assert texts(found["actions"])[:2] == ["You: send the draft", "Ana: task 0"]
    assert len(found["actions"]) == meeting_recall.MAX_ACTIONS and found["open_actions"] == 10


def test_whose_an_item_is_comes_from_its_words_alone() -> None:
    def whose(text: str, you: str = "", *people: str) -> str:
        names = meeting_recall.your_names([{"calendar": {"you": you}}])
        return meeting_recall.whose(text, names, {name.casefold() for name in people})

    for text in ("You: send it", "You and Bo: send it", "Bo / You: send it", "You to send it",
                 "You (by Friday): send it"):  # fmt: skip
        assert whose(text) == "you", text
    for text in ("Ana: send it", "Speaker 2: send it", "Ana: ask what you: need"):
        assert whose(text) == "others", text
    for text in ("Send it to Ana", "Send you the draft", "Your slides go out", "Risk: the date"):
        assert whose(text) != "you", text
    assert whose("Send it to Ana") == ""
    # By name only where the calendar said who the user is, and by first name if it is theirs alone.
    assert whose("Ana: send it", "Ana Lopez") == whose("Ana Lopez: send it", "Ana Lopez") == "you"
    assert whose("Ana will send it", "Ana Lopez", "Bo Li") == "you"
    assert whose("Ana: send it", "Ana Lopez", "Ana Ruiz") == "others"
    assert whose("Ana Lopez: send it", "Ana Lopez", "Ana Ruiz") == "you"


def test_all_of_them_keep_the_done_ones_and_their_meetings() -> None:
    newer = "## Next steps\n- [x] You: send the pricing draft\n- Cy: call the venue\n"
    older = "**Action items**\n- [ ] You: Send the pricing draft\n- [ ] Hire a tester\n"
    rows = [row(2, 1, summary=newer), row(1, 5, summary=older), row(3, 45)]
    found = meeting_recall.todos(rows, since=meeting_recall.period(NOW))
    assert [(item["text"], item["done"], item["whose"], item["meeting_id"]) for item in found] == [
        ("You: send the pricing draft", True, "you", 2),
        ("Cy: call the venue", False, "others", 2),
        ("Hire a tester", False, "", 1),
    ]


def test_your_own_items_are_counted_and_said_without_your_name() -> None:
    found = meeting_recall.recall(
        [
            row(
                1,
                summary="**Action items**\n- [ ] You: send Priya the runbook\n- [ ] Ana: book it\n",
            )
        ],
        now=NOW,
    )
    assert found["yours"] == 1
    assert [item["say"] for item in found["actions"]] == ["Send Priya the runbook", "Ana: book it"]
    assert found["actions"][0]["text"] == "You: send Priya the runbook"  # what a tick looks for


def test_the_period_said_is_the_period_read_however_many_meetings(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    now = datetime.now().astimezone()

    def save(days_ago: float, item: str, **metadata) -> int:
        return instance.store.save(
            mode="meeting",
            text="We talked.",
            audio_path=None,
            note_path=None,
            metadata={"summary": f"**Action items**\n- [ ] {item}\n", **metadata},
            status="saved",
            created_at=now - timedelta(days=days_ago),
        )

    for number in range(80):  # four weeks of 20 calls
        save(number * 0.35, f"Ana: task {number}")
    save(29, "You: the oldest that counts")
    save(29.5, "You: a private one", private=True)
    save(31, "You: too old")
    shown = instance.handle({"command": "home_recall"})
    assert (shown["days"], shown["open_actions"], shown["written"]) == (30, 81, 81)
    assert shown["actions"][0]["text"] == "You: the oldest that counts"
    every = instance.handle({"command": "home_todos"})
    assert every["days"] == 30 and len(every["items"]) == 81
    assert texts(every["items"])[0] == "Ana: task 0"
    assert [i["text"] for i in every["items"] if i["whose"] == "you"] == [
        "You: the oldest that counts"
    ]


def test_someone_who_last_met_long_ago_is_not_new(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.store.save(
        mode="meeting", text="We talked.", audio_path=None, note_path=None,
        metadata={"summary": SUMMARY, "title": "Kick-off"}, status="saved",
        created_at=datetime.now().astimezone() - timedelta(days=90),
    )  # fmt: skip
    shown = instance.handle({"command": "home_recall"})
    assert shown["latest"]["title"] == "Kick-off" and shown["actions"] == []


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


def test_what_is_due_comes_first_yours_before_the_others() -> None:
    summary = """**Action items**
- [ ] Ana: send the draft by Friday
- [ ] You: write one page
- [ ] You: pay the bill by Wednesday
- [ ] You: send the numbers by Thursday
- [ ] You: call Bo by Monday
- [x] You: book the room by Thursday
"""
    # NOW is a Thursday, and the meeting was on the Tuesday before.
    found = meeting_recall.recall([row(1, 2, summary=summary)], now=NOW)
    assert [(item["say"], item.get("due", {}).get("says")) for item in found["actions"]] == [
        ("Send the numbers by Thursday", "Due today"),
        ("Pay the bill by Wednesday", "Was due yesterday"),
        ("Write one page", None),
        ("Call Bo by Monday", "Due Monday"),
        ("Ana: send the draft by Friday", "Due tomorrow"),
    ]
    assert found["due"] == {"today": 1, "late": 1}
    done = [item for item in meeting_recall.todos([row(1, summary=summary)],
            since=meeting_recall.period(NOW)) if item["done"]]  # fmt: skip
    assert done and "due" not in done[0]
