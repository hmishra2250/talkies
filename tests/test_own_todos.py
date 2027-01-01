"""To-dos the user adds by hand: where they are kept, and who gets to see them (own_todos.py)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from test_mcp import call
from test_service import service

from talkies import ask_todos, own_todos
from talkies.store import TranscriptStore

SEGMENTS = [
    {"start": 0.0, "end": 4.0, "text": "Shall we begin?", "speaker": "them", "voice": "them-1"},
    {"start": 5.0, "end": 9.0, "text": "I'll find the five people.", "speaker": "you"},
    {"start": 9.5, "end": 14.0, "text": "I'll send you the list.", "speaker": "them",
     "voice": "them-1"},
]  # fmt: skip


def call_with(store: TranscriptStore, **metadata: object) -> int:
    return store.save(
        mode="meeting",
        text="\n".join(line["text"] for line in SEGMENTS),
        audio_path=None,
        note_path=None,
        status="saved",
        duration_seconds=20,
        metadata={
            "title": "Kickoff",
            "segments": SEGMENTS,
            "voices": {"them-1": {"name": "Priya Raman"}},
            **metadata,
        },
    )


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    return service(tmp_path, monkeypatch)


def added(talkies, text: str, **more: object) -> dict:
    answer = talkies.handle({"command": "own_todo_add", "text": text, **more})
    assert answer["ok"], answer
    return answer["item"]


def listed(talkies) -> list[dict]:
    return talkies.handle({"command": "home_todos"})["items"]


def test_one_by_itself_is_added_ticked_given_a_day_and_taken_away_again(
    talkies, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.due.NIGHT", 0)  # after midnight, "tomorrow" is left open
    item = added(talkies, "  Call the   bank by tomorrow ")
    assert (item["text"], item["whose"], item["meeting_id"], item["title"]) == (
        "Call the bank by tomorrow", "you", 0, "",
    )  # fmt: skip
    assert item["due"]["says"] == "Due tomorrow"
    own = {"own": item["own"]}
    taken = talkies.handle({"command": "set_due", **own, "day": ""})
    assert taken == {"ok": True, "due": None} and "due" not in listed(talkies)[0]
    ticked = talkies.handle({"command": "tick_action", **own, "done": True})
    assert ticked == {"ok": True, "done": True} and listed(talkies)[0]["done"]
    home = talkies.handle({"command": "home_recall"})
    assert home["actions"] == [] and home["yours"] == 0
    undone = talkies.handle({"command": "tick_action", **own, "done": False})
    assert undone["at"] and not listed(talkies)[0]["done"]
    was = talkies.handle({"command": "own_todo_remove", **own})["was"]
    assert listed(talkies) == []
    back = added(talkies, **was)
    assert "due" not in back and back["text"] == "Call the bank by tomorrow"
    assert not talkies.handle({"command": "tick_action", "own": 99, "done": True})["ok"]
    assert "Write what" in talkies.handle({"command": "own_todo_add", "text": " "})["error"]


def test_one_made_of_a_line_is_heard_there_and_a_new_write_up_leaves_it(talkies) -> None:
    meeting = call_with(talkies.store)
    item = added(talkies, "Find the five people", meeting_id=meeting, start=5.0, end=9.0)
    theirs = added(talkies, "Priya: send you the list", meeting_id=meeting, start=9.5, end=14.0)
    assert (item["title"], item["whose"], theirs["whose"]) == ("Kickoff", "you", "others")
    (found,) = talkies.handle({"command": "proofs", "ids": [meeting]})["meetings"]
    mine = next(one for one in found["lines"] if one.get("item") == item["text"])
    (place,) = mine["places"]
    assert (place["start"], place["end"], place["speaker"]) == (5.0, 9.0, "You")
    assert place["turns"][0]["text"] == "I'll find the five people."
    summary = "**Action items**\n- [ ] You: find the five people.\n- [ ] Priya: book a room\n"
    talkies.store.update_metadata(meeting, {"summary": summary})
    # Said by the write-up in the same words, it is one thing to do.
    assert [(one["say"], one.get("own")) for one in listed(talkies)] == [
        ("Priya: send you the list", theirs["own"]),
        ("Find the five people", item["own"]),
        ("Priya: book a room", None),
    ]


def test_one_of_a_speaker_without_a_name_is_waited_for(talkies) -> None:
    meeting = call_with(talkies.store)
    added(talkies, "Speaker 3: find them", meeting_id=meeting, start=5.0, end=9.0)
    assert [one["group"] for one in listed(talkies)] == ["others"]


def test_an_old_one_stays_until_it_is_done_and_goes_with_its_meeting(talkies) -> None:
    long_ago = (datetime.now().astimezone() - timedelta(days=80)).isoformat()
    old = added(talkies, "Renew the passport", added_at=long_ago)
    assert [(one["own"], one["older"]) for one in listed(talkies)] == [(old["own"], False)]
    talkies.handle({"command": "tick_action", "own": old["own"], "done": True, "at": long_ago})
    assert listed(talkies) == []
    meeting = call_with(talkies.store)
    added(talkies, "Find the five people", meeting_id=meeting, start=5.0, end=9.0)
    talkies.store.set_status(meeting, "cancelled")
    assert listed(talkies) == []
    talkies.store.delete_discarded(meeting)
    with closing(sqlite3.connect(talkies.store.database)) as history:
        left = history.execute("SELECT text FROM own_todos").fetchall()
    assert left == [("Renew the passport",)]


def test_a_private_meetings_is_shown_in_the_window_alone(talkies) -> None:
    meeting = call_with(talkies.store, private=True)
    added(talkies, "Find the five people", meeting_id=meeting, start=5.0, end=9.0)
    assert [one["private"] for one in listed(talkies)] == [True]
    assert "nothing" in talkies.handle({"command": "copy_todos"})["error"]
    assert talkies.handle({"command": "home_day"})["update"]["todo"] == []
    assert ask_todos.answer(talkies.store, "What did I promise?") is None
    result = call("get_action_items", store=talkies.store)
    assert "five people" not in result["content"][0]["text"]


def test_the_list_as_text_and_the_days_update_have_them(talkies) -> None:
    call_with(talkies.store, summary="**Action items**\n- [ ] You: book a room\n")
    added(talkies, "Call the bank")
    assert talkies.handle({"command": "copy_todos"})["copied"] == 2
    assert talkies.injector.value == (
        "You said you would\n- Call the bank\n- Book a room (Kickoff)"
    )
    todo = talkies.handle({"command": "home_day"})["update"]["todo"]
    assert [(one["text"], one["from"]) for one in todo] == [
        ("Call the bank", ""),
        ("Book a room", "Kickoff"),
    ]


def test_ask_lists_them_with_the_line_they_were_made_of(talkies) -> None:
    meeting = call_with(talkies.store)
    added(talkies, "Find the five people", meeting_id=meeting, start=5.0, end=9.0)
    added(talkies, "Call the bank")
    answer = ask_todos.answer(talkies.store, "What did I promise?")
    assert answer["answer"].splitlines()[2:] == [
        "- Call the bank (added by you)",
        "- Find the five people (Kickoff) [L1]",
    ]
    assert "and those you added" in answer["answer"]
    assert answer["citations"][0]["quote"] == "I'll find the five people."
    about = ask_todos.answer(talkies.store, "What did I promise Priya?")
    assert "five people" in about["answer"] and "bank" not in about["answer"]


def test_an_assistant_gets_them_as_the_users_own_words(talkies) -> None:
    meeting = call_with(talkies.store)
    added(talkies, "Find the five people", meeting_id=meeting, start=5.0, end=9.0)
    added(talkies, "Priya: call the bank", day="2026-12-31")
    result = call("get_action_items", store=talkies.store)
    text = result["content"][0]["text"]
    by = "(added by the user)"
    assert f"- Find the five people {by} [own-1]\n  [00:05] You: “I'll find the five" in text
    bank = f"- Priya: call the bank (due 2026-12-31) {by} [own-2]"
    assert f"Added by the user, about no meeting\n{bank}" in text
    found = result["structuredContent"]
    items = found["meetings"][0]["items"]
    assert items[0]["added_by_user"] and items[0]["at"] == "00:05"
    # What it was made of isn't a guess beside it; what else only sounds like one still is.
    assert [one.get("quote") for one in items[1:]] == ["I'll send you the list."]
    assert found["added_by_user"][0]["owner"] == "Priya"
    mine = call("get_action_items", {"mine": True}, store=talkies.store)["structuredContent"]
    assert "added_by_user" not in mine and len(mine["meetings"][0]["items"]) == 1
    one = call("get_action_items", {"id": meeting}, store=talkies.store)["structuredContent"]
    assert "added_by_user" not in one


def test_joining_two_parts_of_a_call_moves_the_moment_with_the_lines(talkies) -> None:
    first, second = call_with(talkies.store), call_with(talkies.store)
    added(talkies, "Find the five people", meeting_id=second, start=5.0, end=9.0)
    before = tuple(talkies.store.get(one)["metadata_json"] for one in (first, second))
    talkies.store.join(
        first, second, text="", raw_text="", metadata={}, duration_seconds=41.0, unchanged=before
    )
    (row,) = own_todos.rows(talkies.store)
    assert (row["transcript_id"], row["start"], row["end"]) == (first, 26.0, 30.0)


def test_a_history_without_the_table_is_read_and_brought_up_to_date(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    TranscriptStore(database)
    with closing(sqlite3.connect(database)) as history:  # as the Talkies before this one left it
        history.executescript("DROP TRIGGER transcripts_deleted_todos; DROP TABLE own_todos;")
        version = history.execute("PRAGMA user_version").fetchone()
    old = TranscriptStore.__new__(TranscriptStore)
    old.__dict__.update(TranscriptStore(tmp_path / "other.sqlite3").__dict__, database=database)
    assert own_todos.rows(old) == []
    TranscriptStore(database)
    with closing(sqlite3.connect(database)) as history:
        assert history.execute("SELECT count(*) FROM own_todos").fetchone() == (0,)
        # Not a new version: an older Talkies reads the tables it knows, and never sees this one.
        assert history.execute("PRAGMA user_version").fetchone() == version


def test_put_back_it_has_its_number_again_and_no_other_ever_gets_it(talkies) -> None:
    """The steps before it, as its tick, are taken back by that number (⌘Z)."""

    item = added(talkies, "Call the bank")
    was = talkies.handle({"command": "own_todo_remove", "own": item["own"]})["was"]
    other = added(talkies, "Order paper")
    assert other["own"] != item["own"]
    assert added(talkies, **was)["own"] == item["own"]
    assert "already" in talkies.handle({"command": "own_todo_add", **was})["error"]
    assert len(listed(talkies)) == 2


def test_a_discarded_meetings_line_makes_none(talkies) -> None:
    meeting = call_with(talkies.store)
    talkies.store.set_status(meeting, "cancelled")
    request = {"command": "own_todo_add", "text": "Send it", "meeting_id": meeting, "start": 0}
    assert "discarded" in talkies.handle(request)["error"]
    assert own_todos.rows(talkies.store, meeting_id=meeting) == []
    with talkies.store._connect() as connection:
        assert connection.execute("SELECT count(*) FROM own_todos").fetchone() == (0,)


def test_an_old_to_do_cannot_be_put_back_after_its_recording_was_redacted(talkies) -> None:
    meeting = call_with(talkies.store)
    first = added(talkies, "Check the private contract", meeting_id=meeting, start=0, end=3)
    was = talkies.handle({"command": "own_todo_remove", "own": first["own"]})["was"]
    talkies.store.update_metadata(meeting, {"redacted": "new"}, drop=("segments",))
    for payload in (was, {"text": "Another copy", "meeting_id": meeting, "start": 1}):
        answer = talkies.handle({"command": "own_todo_add", **payload})
        assert "removed" in answer["error"]
    assert own_todos.rows(talkies.store, meeting_id=meeting) == []
