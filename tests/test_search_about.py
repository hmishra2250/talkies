"""History's search finds a meeting by its title, its people and its notes, not only by what was
said. Those are kept folded in a table of their own, gone as soon as they change."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from test_history_out_of_reach import _full

from talkies import cli, daemon, mcp
from talkies.config import Config
from talkies.daemon import TalkiesService
from talkies.dashboard import _DashboardContext
from talkies.store import TranscriptStore

VOICES = {"them-1": {"name": "Zoë Marsh"}, "them-2": {"name": None}}


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _save(store: TranscriptStore, mode: str = "meeting", **metadata) -> int:
    return store.save(
        mode=mode, text="Good morning.", audio_path=None, note_path=None, metadata=metadata
    )


def _ids(store: TranscriptStore, query: str, **more) -> list[int]:
    return [row["id"] for row in store.search(query=query, about=True, **more)]


def _kept(store: TranscriptStore) -> list[str]:
    with sqlite3.connect(store.database) as connection:
        return [row[0] for row in connection.execute("SELECT words FROM search_about")]


def test_a_meeting_is_found_by_its_title_its_people_and_its_notes(store: TranscriptStore) -> None:
    item = _save(
        store,
        title="Harbour board",
        voices=VOICES,
        summary="## Decisions\n\n- [ ] **Priya** asks for a second pontoon",
        notes="ring the painter",
    )
    for query in ("HARBOUR", "zoe", "priya asks", "pontoon", "Painter", "morning"):
        assert _ids(store, query) == [item], query
    # As the window shows them: no match goes from one line into the next.
    for query in ("board zoe", "**", "decisions priya", "harbour\x1fzoe"):
        assert _ids(store, query) == [], query


def test_a_calendars_title_is_looked_through_while_it_is_the_one_shown(
    store: TranscriptStore,
) -> None:
    item = _save(store)
    assert _ids(store, "quarter") == []
    store.update_metadata(item, {"calendar": {"title": "Quarter plan"}})  # arrives later
    assert _ids(store, "quarter") == [item]
    store.update_metadata(item, {"title": "Budget"})
    assert _ids(store, "quarter") == [] and _ids(store, "budget") == [item]
    store.update_metadata(item, {"title": ""})
    assert _ids(store, "quarter") == [item]


def test_what_is_changed_or_taken_back_is_no_longer_found_nor_kept(store: TranscriptStore) -> None:
    item = _save(store, title="Old name", voices=VOICES, notes="pontoon", summary="- ladder")
    assert _ids(store, "old name") == [item]
    changes = {
        "title": ("old name", "New name"),
        "voices": ("marsh", {"them-1": {"name": None}, "them-2": {"name": "Ana"}}),
        "notes": ("pontoon", ""),
        "summary": ("ladder", "- rope"),
    }
    for key, (before, now) in changes.items():
        assert _ids(store, before) == [item], before
        store.update_metadata(item, {key: now})
        assert not any(before in words for words in _kept(store)), before  # before any search
        assert _ids(store, before) == [], before
    assert _ids(store, "new name") == _ids(store, "ana") == _ids(store, "rope") == [item]
    store.update_metadata(item, {}, drop=("summary",))
    assert _ids(store, "rope") == []
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET status = 'cancelled' WHERE id = ?", (item,))
    assert store.delete_discarded(item) is not None
    assert _kept(store) == []


def test_a_private_meeting_is_found_so_by_the_user_alone(
    store: TranscriptStore, monkeypatch, capsys
) -> None:
    item = _save(store, title="Harbour board", private=True)
    assert _ids(store, "harbour") == [item]
    assert _ids(store, "harbour", include_private=False) == []
    assert store.search(query="harbour") == []
    assistants = mcp.ReadOnlyStore(store.database)
    assert assistants.search(query="harbour", about=True, include_private=False) == []
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    assert cli.main(["history", "--search", "harbour"]) == 0
    assert "Good morning." in capsys.readouterr().out


def test_voice_notes_by_their_notes_and_dictations_by_their_words(store: TranscriptStore) -> None:
    note = _save(store, "note", summary="- second pile sounds hollow", title="Quay")
    _save(store, "dictation", title="hollow")
    assert _ids(store, "hollow") == [note]
    assert _ids(store, "quay") == []  # the window shows a voice note without a title


def test_odd_metadata_is_no_reason_to_fail(store: TranscriptStore) -> None:
    items = [
        _save(store, voices={"them-1": "Zoe", "them-2": {"name": 7}}, title=12, notes=["a"]),
        _save(store, voices=["Zoe"], calendar="Zoe"),
        _save(store),
    ]
    with sqlite3.connect(store.database) as connection:
        connection.execute(
            "UPDATE transcripts SET metadata_json = 'not json' WHERE id = ?", (items[2],)
        )
    assert _ids(store, "zoe") == []
    assert _ids(store, "morning") == items[::-1]


@pytest.mark.parametrize(
    "metadata",
    [
        {"title": "Harbour \ud83d"},
        {"calendar": {"title": "\ud83dHarbour"}},
        {"voices": {"them-1": {"name": "Ana Harbour \ud83d"}}},
        {"summary": "- the harbour \ud83d"},
        {"notes": "\ud83d harbour"},
    ],
    ids=lambda metadata: next(iter(metadata)),
)
def test_half_an_emoji_stops_no_search(store, monkeypatch, capsys, metadata) -> None:
    # As where a name was cut in two: JSON holds it, though SQLite takes no such text.
    item = _save(store, **metadata)
    page = _DashboardContext.from_target(store)
    for query in ("harbour", "morning"):
        assert [row["id"] for row in page.history(limit=5, query=query)["items"]] == [item]
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    assert cli.main(["history", "--search", "harbour"]) == 0
    assert "Good morning." in capsys.readouterr().out


def test_a_history_from_before_is_looked_through_and_an_older_talkies_keeps_it_right(
    tmp_path: Path,
) -> None:
    database = tmp_path / "history.sqlite3"
    shutil.copyfile(
        Path(__file__).with_name("fixtures") / "history-before-folders.sqlite3", database
    )
    store = TranscriptStore(database)
    item = _save(store, title="Harbour board")
    other = _save(store, title="Harbour walk")
    assert _ids(store, "harbour") == [other, item]
    # An older Talkies changes and deletes rows, and knows nothing of the table.
    with sqlite3.connect(database) as connection:
        connection.execute(
            'UPDATE transcripts SET metadata_json = \'{"title": "Pier"}\' WHERE id = ?', (item,)
        )
        connection.execute("DELETE FROM transcripts WHERE id = ?", (other,))
    assert not any("harbour" in words for words in _kept(store))
    assert _ids(store, "harbour") == [] and _ids(store, "pier") == [item]


def test_a_long_history_is_read_a_few_at_a_time(store: TranscriptStore) -> None:
    items = [_save(store, title=f"Harbour {number}") for number in range(25)]
    assert _ids(store, "harbour") == items[:-6:-1]  # the newest first, the rest when idle
    assert _ids(store, "morning") == items[::-1]
    assert store.about_left
    while store.fill_about():
        pass
    assert not store.about_left
    assert _ids(store, "harbour") == items[::-1] and not store.about_left


def test_talkies_reads_it_while_idle_and_again_when_a_search_finds_some_left(monkeypatch) -> None:
    service = TalkiesService(Config())
    for number in range(25):
        _save(service.store, title=f"Harbour {number}")
    idle = [False]
    monkeypatch.setattr(service, "_model_idle", lambda: idle[0])
    service.ready_search_if_idle()
    assert service._search_thread is None  # not while something is recorded or transcribed
    idle[0] = True
    service.ready_search_if_idle()
    service._search_thread.join()
    assert len(_kept(service.store)) == 25 and not service.store.about_left
    done = service._search_thread
    service.ready_search_if_idle()
    assert service._search_thread is done  # nothing left: no more is started
    for number in range(7):  # an import, say
        _save(service.store, title=f"Pier {number}")
    assert len(_ids(service.store, "pier")) == 5
    service.ready_search_if_idle()
    service._search_thread.join()
    assert len(_ids(service.store, "pier")) == 7


def test_where_none_can_be_kept_it_rests_a_minute(monkeypatch) -> None:
    service = TalkiesService(Config())
    _save(service.store, title="Harbour board")
    monkeypatch.setattr(service, "_model_idle", lambda: True)
    clock = [100.0]
    monkeypatch.setattr(daemon.time, "monotonic", lambda: clock[0])
    kept = service.store._fill
    monkeypatch.setattr(service.store, "_fill", lambda *_args, **_more: None)  # a full disk
    service.ready_search_if_idle()
    service._search_thread.join()
    tried = service._search_thread
    monkeypatch.setattr(service.store, "_fill", kept)
    service.ready_search_if_idle()
    assert service._search_thread is tried and service.store.about_left
    clock[0] += daemon.SEARCH_REST_SECONDS
    service.ready_search_if_idle()
    service._search_thread.join()
    assert _kept(service.store) == ["harbour board"]


def test_a_full_disk_leaves_them_for_later(store: TranscriptStore, monkeypatch) -> None:
    items = [_save(store, title="Harbour", notes="pier " * long) for long in (1, 1, 3000, 1, 1)]
    connect = TranscriptStore._connect
    with monkeypatch.context() as patch:
        patch.setattr(TranscriptStore, "_connect", lambda store: _full(connect(store)))
        # The short ones fit and the long one doesn't: none is kept, nor tried again at once.
        assert not store.fill_about() and store.about_left
        assert _ids(store, "harbour") == [] and _ids(store, "morning") == items[::-1]
    assert _kept(store) == []
    assert not store.fill_about() and not store.about_left  # all five, with room again
    assert _ids(store, "harbour") == items[::-1]


def test_a_failure_while_idle_is_said_once_and_not_tried_over_and_over(monkeypatch, caplog) -> None:
    service = TalkiesService(Config())

    def fails() -> bool:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(service, "_model_idle", lambda: True)
    monkeypatch.setattr(service.store, "fill_about", fails)
    service.ready_search_if_idle()
    service._search_thread.join()
    done = service._search_thread
    service.ready_search_if_idle()
    assert service._search_thread is done
    assert caplog.text.count("disk I/O error") == 1


def test_what_an_earlier_talkies_kept_is_folded_again(store: TranscriptStore) -> None:
    people = [{"name": "Dana Whitfield", "email": "dana@acme.example"}]
    item = _save(store, title="Renewal", calendar={"attendees": people})
    with sqlite3.connect(store.database) as connection:  # as 0.2.0 kept it: nobody invited
        connection.execute("INSERT INTO search_about VALUES (?, 'renewal')", (item,))
        connection.execute("PRAGMA user_version = 2")
    assert _ids(store, "dana") == []
    assert _ids(TranscriptStore(store.database), "dana") == [item]
    assert _ids(TranscriptStore(store.database), "acme") == []  # an address isn't looked through
