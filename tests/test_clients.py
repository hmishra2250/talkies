"""A folder as a client's page, and the people a voice can be named after (clients.py)."""

from __future__ import annotations

from datetime import datetime, timedelta

from test_service import service

from talkies import clients


def met(store, title: str, days_ago: float, summary: str = "", **metadata: object) -> int:
    return store.save(
        mode="meeting", text="We talked.", audio_path=None, note_path=None, status="saved",
        created_at=datetime.now().astimezone() - timedelta(days=days_ago),
        metadata={"title": title, "summary": summary, **metadata},
    )  # fmt: skip


def test_a_folders_page_has_what_is_open_and_what_was_decided_last(tmp_path, monkeypatch) -> None:
    talkies = service(tmp_path, monkeypatch)
    store = talkies.store
    acme = store.create_folder("Acme")["id"]
    now = met(store, "Kickoff", 1, "**Decisions**\n- Start in May\n**Action items**\n- [ ] You: b")
    old = met(
        store, "First call", 50,
        "**Decisions**\n- Start in May\n- Two seats\n**Action items**\n- [ ] You: a\n- [x] Bo: c",
    )  # fmt: skip
    hidden = met(store, "Pay", 1, "**Action items**\n- [ ] You: secret", private=True)
    met(store, "Other", 1, "**Decisions**\n- Not theirs\n**Action items**\n- [ ] You: elsewhere")
    store.move_to_folder([now, old, hidden], acme)
    talkies.handle({"command": "own_todo_add", "text": "Ring Bo today", "meeting_id": now})
    page = talkies.handle({"command": "folder_page", "id": acme})
    assert [one["say"] for one in page["todos"]] == ["Ring Bo today", "B", "A"]
    assert [(one["text"], one["title"]) for one in page["decisions"]] == [
        ("Start in May", "Kickoff"),
        ("Two seats", "First call"),
    ]
    (folder,) = store.folders()
    assert (folder["count"], folder["meetings"]) == (3, 3)
    assert not talkies.handle({"command": "folder_page", "id": 99})["ok"]


def test_everybody_named_invited_or_known_by_voice_can_be_suggested(tmp_path, monkeypatch) -> None:
    talkies = service(tmp_path, monkeypatch)
    store = talkies.store
    leo = {"them-1": {"name": "Leo Brandt"}, "them-2": {"name": None}}
    met(store, "One", 3, voices={"them-1": {"name": "leo brandt"}})
    newest = met(
        store, "Two", 1, voices=leo,
        calendar={"you": "Imani Cole", "attendees": [{"name": "Imani Cole"}, {"name": "Ana Ruiz"},
                                                      {"name": "bo@acme.com"}]},
    )  # fmt: skip
    store.remember_voice(
        name="Priya Raman", transcript_id=newest, voice="them-9", seconds=40,
        embedding=[0.1, 0.2], source="named",
    )  # fmt: skip
    assert clients.people(store) == [
        {"name": "Leo Brandt", "meetings": 2},
        {"name": "Ana Ruiz", "meetings": 0},
        {"name": "Priya Raman", "meetings": 0},
    ]
