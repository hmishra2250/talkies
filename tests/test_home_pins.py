"""User-chosen Home shortcuts retain identities, never another copy of private words."""

from __future__ import annotations

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError

import pytest
from test_dashboard import TOKEN, _read_json, _send_json
from test_service import service

from talkies.dashboard import start_dashboard
from talkies.store import HOME_PINS, TranscriptStore
from talkies.wall import ReadOnlyStore


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def saved(store: TranscriptStore, *, mode="dictation", text="Keep this thought", **kwargs) -> int:
    return store.save(
        mode=mode,
        text=text,
        audio_path=None,
        note_path=None,
        metadata=kwargs.pop("metadata", {}),
        **kwargs,
    )


def ids(store: TranscriptStore) -> list[int]:
    return [item["id"] for item in store.home_pins()]


def test_pins_survive_restart_and_retry_without_reordering_or_copying_words(store) -> None:
    first = saved(store)
    second = saved(store, mode="note", text="Another thought")
    store.set_home_pin(first, True)
    result = store.set_home_pin(second, True)
    assert store.set_home_pin(first, True) == result
    assert [pin["id"] for pin in result] == [second, first]
    assert set(result[0]) == {"id", "mode", "created_at", "label"}
    assert result[0]["mode"] == "note"
    assert result[0]["created_at"] == store.get(second)["created_at"]
    assert TranscriptStore(store.database).home_pins() == result
    with sqlite3.connect(store.database) as connection:
        assert {row[1] for row in connection.execute("PRAGMA table_info(home_pins)")} == {
            "transcript_id",
            "transcript_created_at",
            "pinned_at",
        }
    assert store.set_home_pin(first, False) == result[:1]
    assert store.set_home_pin(first, False) == result[:1]
    assert store.set_home_pin(123456, False) == result[:1]


def test_labels_use_current_title_calendar_or_text_and_stay_one_short_line(store) -> None:
    item = saved(store, mode="meeting", text="old words", metadata={"title": "Old title"})
    store.set_home_pin(item, True)
    store.update_metadata(item, {"title": "  Updated\n\tmeeting   title  "})
    assert store.home_pins()[0]["label"] == "Updated meeting title"
    store.update_metadata(item, {"title": None, "calendar": {"title": "Calendar\r\nname"}})
    assert store.home_pins()[0]["label"] == "Calendar name"
    store.update_metadata(item, {"title": ["invalid"], "calendar": None})
    store.update_text(item, "\n New\twords  " + "x" * 300)
    label = store.home_pins()[0]["label"]
    assert label.startswith("New words ") and len(label) == 96 and "\n" not in label
    store.update_text(item, "   ")
    assert store.home_pins()[0]["label"] == "Meeting"


@pytest.mark.parametrize("number", [None, True, False, "1", 0, -1, 1.0, 1 << 63])
def test_pin_id_must_be_positive_integer(store, number) -> None:
    with pytest.raises(ValueError, match="whole-number"):
        store.set_home_pin(number, True)


@pytest.mark.parametrize("pinned", [None, "true", 1, 0, [], {}])
def test_pin_state_must_be_boolean(store, pinned) -> None:
    item = saved(store)
    with pytest.raises(ValueError, match="whether"):
        store.set_home_pin(item, pinned)


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "cancelled"},
        {"status": "failed"},
        {"mode": "command"},
        {"metadata": {"private": True}},
        {"metadata": {"private": "false"}},
        {"metadata": {"guard": {"code": "changed"}}},
        {"metadata": {"transform": {"guard": {"code": "changed"}, "fallback": "Kept words"}}},
    ],
)
def test_hidden_failed_or_guarded_recordings_cannot_be_pinned(store, changes) -> None:
    item = saved(store, **changes)
    with pytest.raises(ValueError, match="cannot be pinned"):
        store.set_home_pin(item, True)
    assert store.home_pins() == []


@pytest.mark.parametrize(
    "metadata",
    [
        {"private": False, "guard": False},
        {"shadow": {"guard": {"code": "audit"}}},
        {"transform": {"guard": {"code": "changed"}, "used": True}},
    ],
)
def test_audit_and_explicitly_accepted_versions_are_pinnable(store, metadata) -> None:
    item = saved(store, metadata=metadata, status="pasted")
    assert store.set_home_pin(item, True)[0]["id"] == item


def test_capacity_requires_human_choice_without_eviction(store) -> None:
    chosen = [saved(store, text=f"Thought {n}") for n in range(HOME_PINS + 1)]
    for item in chosen[:-1]:
        store.set_home_pin(item, True)
    before = store.home_pins()
    assert store.set_home_pin(chosen[0], True) == before
    with pytest.raises(ValueError, match="Unpin one"):
        store.set_home_pin(chosen[-1], True)
    assert store.home_pins() == before
    store.set_home_pin(chosen[0], False)
    assert store.set_home_pin(chosen[-1], True)[0]["id"] == chosen[-1]


def test_concurrent_last_slot_cannot_exceed_capacity(store) -> None:
    chosen = [saved(store) for _ in range(HOME_PINS + 1)]
    for item in chosen[:-2]:
        store.set_home_pin(item, True)

    def pin(item):
        try:
            store.set_home_pin(item, True)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(pin, chosen[-2:])) == [False, True]
    assert len(store.home_pins()) == HOME_PINS


@pytest.mark.parametrize(
    "changes",
    [
        {"private": True},
        {"guard": {"code": "held"}},
        {"transform": {"fallback": "Held back", "guard": {"code": "held"}}},
    ],
)
def test_hiding_a_pin_removes_it_and_undo_does_not_restore_it(store, changes) -> None:
    item = saved(store)
    store.set_home_pin(item, True)
    store.update_metadata(item, changes)
    assert store.home_pins() == []
    store.update_metadata(item, {key: None for key in changes})
    assert store.home_pins() == []
    assert store.set_home_pin(item, True)[0]["id"] == item


def test_discard_delete_and_redaction_remove_pins(store) -> None:
    item = saved(store, mode="meeting", text="Keep secret details")
    store.set_home_pin(item, True)
    store.set_status(item, "cancelled")
    assert store.home_pins() == []
    store.set_status(item, "saved")
    assert store.home_pins() == []
    store.set_home_pin(item, True)
    store.redact_text(item, "secret", was=store.get(item), revision="test-redaction", files=[])
    assert store.home_pins() == []
    assert store.set_home_pin(item, True)[0]["label"] == "Keep [removed] details"
    with sqlite3.connect(store.database) as connection:
        connection.execute("DELETE FROM transcripts WHERE id = ?", (item,))
        assert connection.execute("SELECT count(*) FROM home_pins").fetchone()[0] == 0
    assert store.home_pins() == []
    with pytest.raises(ValueError, match="cannot be pinned"):
        store.set_home_pin(item, True)


@pytest.mark.parametrize("metadata", ['{"private":true}', '{"guard":{}}', '{"a":', "[]"])
def test_read_filters_unsafe_metadata_even_if_an_external_writer_removed_trigger(store, metadata):
    item = saved(store)
    store.set_home_pin(item, True)
    with sqlite3.connect(store.database) as connection:
        connection.execute("DROP TRIGGER transcripts_hidden_pins")
        connection.execute(
            "UPDATE transcripts SET metadata_json = ? WHERE id = ?", (metadata, item)
        )
    assert store.home_pins() == []
    with pytest.raises(ValueError, match="cannot be pinned"):
        store.set_home_pin(item, True)


def test_stale_pin_identity_is_not_reused_and_does_not_consume_capacity(store) -> None:
    item = saved(store)
    with sqlite3.connect(store.database) as connection:
        connection.executemany(
            "INSERT INTO home_pins VALUES (?, ?, ?)",
            [
                (item, "different-created-at", "2026-12-29"),
                *[(100 + n, "gone", "2026-12-29") for n in range(HOME_PINS - 1)],
            ],
        )
    assert store.home_pins() == []
    assert store.set_home_pin(item, True)[0]["id"] == item
    with sqlite3.connect(store.database) as connection:
        assert connection.execute("SELECT count(*) FROM home_pins").fetchone()[0] == 1


def test_legacy_history_adds_empty_pin_table_without_changing_recordings(tmp_path) -> None:
    fixture = Path(__file__).with_name("fixtures") / "history-before-folders.sqlite3"
    path = tmp_path / "history.sqlite3"
    shutil.copyfile(fixture, path)
    assert ReadOnlyStore(path).home_pins() == []
    with sqlite3.connect(path) as connection:
        before = connection.execute("SELECT * FROM transcripts ORDER BY id").fetchall()
    store = TranscriptStore(path)
    assert store.home_pins() == []
    with sqlite3.connect(path) as connection:
        after = connection.execute("SELECT * FROM transcripts ORDER BY id").fetchall()
    assert [row[: len(before[0])] for row in after] == before
    assert store.set_home_pin(saved(store), True)
    assert len(TranscriptStore(path).home_pins()) == 1


def test_poll_joins_from_bounded_pin_table_and_looks_up_transcript_identity(store, monkeypatch):
    store.set_home_pin(saved(store), True)
    queries = []
    connect = store._connect

    def traced():
        connection = connect()
        connection.set_trace_callback(queries.append)
        return connection

    monkeypatch.setattr(store, "_connect", traced)
    assert len(store.home_pins()) == 1
    query = next(query for query in queries if "FROM home_pins CROSS JOIN" in query)
    with connect() as connection:
        plan = [row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + query)]
    assert any("SCAN home_pins" in step for step in plan)
    assert any("SEARCH transcripts USING INTEGER PRIMARY KEY" in step for step in plan)
    assert not any("SCAN transcripts" in step for step in plan)


def test_authenticated_dashboard_pin_and_independent_refresh(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    item = saved(instance.store)
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:
        url = f"{window.url}api/home/pin"
        with pytest.raises(HTTPError) as wrong_token:
            _send_json(url, "POST", {"id": item, "pinned": True}, {"X-Talkies-Token": "wrong"})
        assert wrong_token.value.code == 403
        assert instance.store.home_pins() == []
        response = _send_json(url, "POST", {"id": item, "pinned": True, "private": True})
        assert response == {"ok": True, "pins": instance.store.home_pins()}
        assert _read_json(f"{window.url}api/home/pins") == response
        assert _read_json(f"{window.url}api/home")["pins"] == response["pins"]
        with pytest.raises(HTTPError) as invalid:
            _send_json(url, "POST", {"id": str(item), "pinned": True})
        assert invalid.value.code == 400
        assert json.load(invalid.value)["ok"] is False
        assert _send_json(url, "POST", {"id": item, "pinned": False}) == {"ok": True, "pins": []}
    finally:
        window.shutdown()


def test_copy_pin_uses_current_text_with_its_layout_and_exact_visible_identity(store):
    item = saved(store, text="First line\n\nSecond line", metadata={"title": "Reference"})
    pin = store.set_home_pin(item, True)[0]
    store.update_text(item, "Updated first line\n\nSecond line")
    assert store.pinned_text(item, pin["created_at"], pin["label"]) == (
        "Updated first line\n\nSecond line"
    )
    with pytest.raises(ValueError, match="Refresh Home"):
        store.pinned_text(item, "wrong-created-at", pin["label"])
    with pytest.raises(ValueError, match="Refresh Home"):
        store.pinned_text(item, pin["created_at"], "different title")
    store.update_metadata(item, {"title": "New title"})
    with pytest.raises(ValueError, match="Refresh Home"):
        store.pinned_text(item, pin["created_at"], pin["label"])


@pytest.mark.parametrize("change", ["unpin", "private", "guard", "discard", "delete", "edit"])
def test_pin_copy_rejects_an_item_that_is_no_longer_shown(store, change):
    item = saved(store)
    pin = store.set_home_pin(item, True)[0]
    if change == "unpin":
        store.set_home_pin(item, False)
    elif change in ("private", "guard"):
        store.update_metadata(item, {change: True})
    elif change == "discard":
        store.set_status(item, "cancelled")
    elif change == "delete":
        with sqlite3.connect(store.database) as connection:
            connection.execute("DELETE FROM transcripts WHERE id = ?", (item,))
    else:
        store.update_text(item, "Different words")
    with pytest.raises(ValueError, match="Refresh Home"):
        store.pinned_text(item, pin["created_at"], pin["label"])


def test_blank_pin_cannot_be_copied_and_invalid_identity_is_rejected(store):
    item = saved(store, text="  \n  ")
    pin = store.set_home_pin(item, True)[0]
    with pytest.raises(ValueError, match="no text to copy"):
        store.pinned_text(item, pin["created_at"], pin["label"])
    for invalid in (None, True, "1", 0, -1, 1 << 63):
        with pytest.raises(ValueError, match="whole-number"):
            store.pinned_text(invalid, pin["created_at"], pin["label"])
    for created, shown in ((None, pin["label"]), (pin["created_at"], None)):
        with pytest.raises(ValueError, match="Refresh Home"):
            store.pinned_text(item, created, shown)


def test_pin_copy_keeps_one_snapshot_if_an_external_writer_changes_privacy(store, monkeypatch):
    # WAL lets another writer commit while this read transaction remains open. It is
    # enabled only for this race test; ordinary Talkies uses a single-file history.
    with sqlite3.connect(store.database) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
    item = saved(store)
    pin = store.set_home_pin(item, True)[0]
    original = store._home_pins

    def while_looking(connection):
        found = original(connection)
        store.update_metadata(item, {"private": True})
        return found

    monkeypatch.setattr(store, "_home_pins", while_looking)
    assert store.pinned_text(item, pin["created_at"], pin["label"]) == "Keep this thought"
    monkeypatch.setattr(store, "_home_pins", original)
    with pytest.raises(ValueError, match="Refresh Home"):
        store.pinned_text(item, pin["created_at"], pin["label"])
