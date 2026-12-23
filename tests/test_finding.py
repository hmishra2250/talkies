"""What the palette (⌘K) finds among the recordings (finding.py), and the routes it uses."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote

import pytest
from test_dashboard import TOKEN, FakeService, _read_json, _send_json

from talkies import finding
from talkies.dashboard import start_dashboard
from talkies.looking import by_day
from talkies.store import TranscriptStore

START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _save(store: TranscriptStore, day: int, text: str, mode: str = "dictation", **more) -> int:
    metadata = more.pop("metadata", {})
    return store.save(
        mode=mode,
        text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        created_at=START + timedelta(days=day),
        **more,
    )


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def test_a_meeting_called_that_comes_before_a_newer_one_where_it_was_said(store) -> None:
    called = _save(store, 1, "hello", "meeting", metadata={"title": "Harbour board"})
    event = _save(store, 2, "hello", "meeting", metadata={"calendar": {"title": "The harbour"}})
    said = _save(store, 3, "we talked about the harbour", "note", metadata={"title": "Walk"})
    _save(store, 4, "nothing of the kind", "note")

    found = finding.find(store, "harbour")

    assert [row["id"] for row in found["titled"]] == [event, called, said]
    assert found["titled"][1]["found"]["where"] == "title"
    assert found["titled"][2]["found"]["passage"][1] == "harbour"
    assert found["said"] == []
    assert found["total"] == 3


def test_a_voice_note_s_title_is_marked_as_a_meeting_s_is(store) -> None:
    _save(store, 1, "the price is right", "note", metadata={"title": "Walk home, pricing"})
    (row,) = finding.find(store, "pric")["titled"]
    assert row["found"] == {"where": "title", "passage": ["Walk home, ", "pric", "ing"]}


def test_a_row_carries_what_it_shows_and_not_the_transcript(store) -> None:
    ident = _save(store, 1, "The harbour. " + "And so on. " * 500, app_name="Slack")

    (row,) = finding.find(store, "harbour")["said"]

    assert set(row) == {"id", "mode", "title", "app_name", "created_at", "begins", "found"}
    assert (row["id"], row["app_name"]) == (ident, "Slack")
    assert len(row["begins"]) <= finding.BEGINS_CHARS + 1


def test_dictations_come_newest_first_and_the_rest_are_counted(store) -> None:
    ids = [_save(store, day, f"harbour {day}") for day in range(9)]
    _save(store, 10, "harbour, thrown away", status="cancelled")

    found = finding.find(store, "harbour")

    assert [row["id"] for row in found["said"]] == ids[::-1][: finding.SAID]
    assert found["total"] == 10  # as History counts them, where "Show all" leads


@pytest.mark.parametrize("typed", ["", "   "])
def test_nothing_typed_finds_nothing(store, typed: str) -> None:
    _save(store, 1, "harbour")
    assert finding.find(store, typed) == finding.NOTHING


def test_places_gone_to_are_named_unless_deleted_or_thrown_away(store) -> None:
    kept = _save(store, 1, "hello", "meeting", metadata={"title": "Board"})
    thrown = _save(store, 2, "no", status="cancelled")

    rows = finding.by_id(store, [kept, thrown, 999])["rows"]

    assert [(row["id"], row["title"]) for row in rows] == [(kept, "Board")]


def test_the_palette_s_routes(store) -> None:
    ident = _save(store, 1, "the harbour & more")
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        found = _read_json(f"{handle.url}api/find?query={quote('harbour &')}")
        assert [row["id"] for row in found["said"]] == [ident]
        named = _read_json(f"{handle.url}api/find?ids={ident},x,-1")
        assert [row["id"] for row in named["rows"]] == [ident]

        assert _send_json(f"{handle.url}api/dictation/start", "POST", {})["ok"]
        assert service.requests[-1] == {
            "command": "start",
            "mode": "dictation",
            "hands_free": True,
            "source": "dashboard",
        }
        _send_json(f"{handle.url}api/last/copy", "POST", {})
        assert service.requests[-1] == {"command": "copy_last", "source": "dashboard"}
    finally:
        handle.shutdown()


@pytest.mark.parametrize(
    ("status", "stops"),
    [
        ({"state": "recording", "mode": "dictation"}, True),
        ({"state": "recording", "mode": "meeting"}, False),
        ({"state": "idle"}, False),
    ],
)
def test_stop_and_cancel_end_a_dictation_and_never_a_meeting(store, status, stops) -> None:
    class Busy(FakeService):
        def status(self) -> dict[str, object]:
            return {"ok": True, **status}

    service = Busy(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        for how in ("stop", "cancel"):
            if stops:
                _send_json(f"{handle.url}api/dictation/{how}", "POST", {})
                assert service.requests[-1]["command"] == how
                continue
            with pytest.raises(HTTPError) as error:
                _send_json(f"{handle.url}api/dictation/{how}", "POST", {})
            assert error.value.code == 400
        assert stops or not service.requests
    finally:
        handle.shutdown()


def test_a_day_typed_plainly_is_the_day_when_nobody_said_it(store, monkeypatch) -> None:
    monkeypatch.setattr(
        "talkies.finding.by_day", lambda typed: by_day(typed, today=date(2026, 12, 24))
    )
    tuesday = _save(store, 21, "The pricing page needs a second look")
    _save(store, 19, "The pricing page is done")
    found = finding.find(store, "pricing tuesday")
    assert [row["id"] for row in found["said"]] == [tuesday]
    assert found["day"] == {
        "name": "Tuesday, December 22",
        "typed": "pricing on:2026-12-22",
        "used": True,
    }
    # Somebody did say both: that is found, and the day can still be asked for.
    said = _save(store, 22, "Send Priya the pricing by Tuesday")
    found = finding.find(store, "pricing tuesday")
    assert [row["id"] for row in found["said"]] == [said]
    assert found["day"]["used"] is False
    assert "day" not in finding.find(store, "pricing friday")  # nothing from then
    assert "day" not in finding.find(store, "pricing")
