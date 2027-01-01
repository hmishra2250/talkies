"""The title follows the recording start. The History cursor and subject stay unchanged."""

import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from test_service import service

from talkies import ask, destinations, mcp, meeting_time, share
from talkies.config import Config
from talkies.dashboard import _DashboardContext
from talkies.store import TranscriptStore


@pytest.mark.parametrize(
    ("when", "zone", "shown"),
    [
        ("2026-01-01T04:59:00Z", "", "Dec 31, 2025, 11:59 PM EST"),
        ("2026-07-01T12:00:00Z", "EST", "Jul 1, 2026, 7:00 AM EST"),
        ("2026-07-01T12:00:00Z", "America/New_York", "Jul 1, 2026, 8:00 AM EDT"),
        ("2026-11-01T05:30:00Z", "America/New_York", "Nov 1, 2026, 1:30 AM EDT"),
        ("2026-11-01T06:30:00Z", "America/New_York", "Nov 1, 2026, 1:30 AM EST"),
        ("2026-12-31T18:30:00+00:00", "Asia/Kolkata", "Jan 1, 2027, 12:00 AM IST"),
        ("2026-12-22T19:33:57+05:30", "bad/zone", "Dec 22, 2026, 9:03 AM EST"),
        ("2026-12-22T12:00:00+00:00", "UTC", "Dec 22, 2026, 12:00 PM UTC"),
    ],
)
def test_meeting_clock(when: str, zone: str, shown: str) -> None:
    assert meeting_time.dated_title("Review", when, zone) == f"Review · {shown}"
    assert meeting_time.for_window(when, zone)["meeting_stamp"] == shown


@pytest.mark.parametrize("when", [None, "", "bad", "2026-01-01", "0001-01-01T00:00:00Z"])
def test_a_missing_or_malformed_start_does_not_invent_a_time(when: object) -> None:
    assert meeting_time.dated_title("Review", when) == "Review"
    assert meeting_time.for_window(when, "") == {}


@pytest.fixture
def clock_of(monkeypatch: pytest.MonkeyPatch):
    def use(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("here", "zone", "day", "stamp"),
    [
        ("Asia/Kolkata", "", "2027-01-01", "Dec 31, 2026, 10:32 PM EST"),
        ("Asia/Kolkata", "EST", "2026-12-31", "Dec 31, 2026, 10:32 PM EST"),
        ("America/Los_Angeles", "", "2026-12-31", "Dec 31, 2026, 10:32 PM EST"),
        ("America/Los_Angeles", "Asia/Kolkata", "2027-01-01", "Jan 1, 2027, 9:02 AM IST"),
    ],
)
def test_a_days_meetings_are_this_computers_day_until_a_zone_is_chosen(
    clock_of, here: str, zone: str, day: str, stamp: str
) -> None:
    clock_of(here)
    shown = meeting_time.for_window("2027-01-01T09:02:00+05:30", zone)
    assert (shown["meeting_day"], shown["meeting_stamp"]) == (day, stamp)
    now = datetime.now(ZoneInfo({"": here, "EST": "Etc/GMT+5"}.get(zone, zone)))
    assert shown["meeting_today"] == now.date().isoformat()


def test_every_place_tells_when_the_call_began_and_whose_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock_of
) -> None:
    """A 90-minute call was given by the time it was saved in Slack, Notion, Share and MCP."""

    clock_of("Asia/Kolkata")
    s = service(tmp_path, monkeypatch)
    monkeypatch.setattr(meeting_time, "chosen_zone", lambda: s.config.behavior.meeting_timezone)
    saved = "2026-12-30T17:00:00+05:30"
    key = s.store.save(
        mode="meeting",
        text="hello",
        audio_path=None,
        note_path=None,
        metadata={
            "title": "Review",
            "summary": "- Ship it",
            "meeting_started_at": "2026-12-30T10:00:00+00:00",
        },
        created_at=datetime.fromisoformat(saved),
        duration_seconds=5400,
    )
    for zone, clock in (("", "15:30 IST"), ("UTC", "10:00 UTC")):
        s.config.behavior.meeting_timezone = zone
        row = s.store.get(key)
        item = s._send_item(row)
        assert (
            f"Wed 30 Dec 2026, {clock}, 90 min" in destinations.slack_body(item, ["notes"])["text"]
        )
        notion = destinations.Destination(id="n", kind="notion", name="Notes", parent_id="p")
        sent = destinations.notion_outgoing(notion, item, ["notes"]).requests[0].body
        assert f"Wed 30 Dec 2026, {clock}" in json.dumps(sent)
        body = destinations.webhook_body(item, ["notes"])
        assert body["created_at"] == saved  # as receivers have known it
        assert datetime.fromisoformat(body["started_at"]) == datetime.fromisoformat(
            "2026-12-30T10:00:00+00:00"
        )
        assert share.paper(row, zone=zone).facts == f"Wednesday 30 December 2026, {clock}"
        told = mcp._summary(row)
        assert told["local_time"] == f"Wed 30 Dec 2026, {clock}" and told["created_at"] == saved
        assert f"Wed 30 Dec 2026, {clock}" in mcp._meeting_line(row)
        prompt = s._row_context(row, preset="catch_up", max_chars=5000).text
        assert "started 15:30" in prompt
        asked = ask.meeting_label(row)
        assert asked == f"Review, Meeting on Wednesday 30 December 2026 at {clock[:5]}"
        began = s._chat_view(row).started_at
        assert began == datetime.fromisoformat("2026-12-30T10:00:00+00:00")


def test_the_zone_is_read_again_once_the_settings_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert meeting_time.chosen_zone() == ""
    settings = tmp_path / "talkies" / "config.toml"
    settings.parent.mkdir()
    settings.write_text('[behavior]\nmeeting_timezone = "UTC"\n')
    assert meeting_time.chosen_zone() == "UTC"
    settings.write_text('[behavior]\nmeeting_timezone = "Asia/Kolkata"\n')
    assert meeting_time.chosen_zone() == "Asia/Kolkata"


def test_history_and_detail_share_the_start_and_preserve_the_cursor(
    tmp_path: Path, clock_of
) -> None:
    clock_of("Asia/Kolkata")
    store = TranscriptStore(tmp_path / "items.sqlite3")
    config = Config()
    page = _DashboardContext.from_target(SimpleNamespace(store=store, config=config))
    saved = "2026-01-01T05:10:00+00:00"
    metadata = {"title": "Review", "meeting_started_at": "2026-01-01T04:55:00Z"}
    key = store.save(
        mode="meeting",
        text="hello",
        audio_path=None,
        note_path=None,
        metadata=metadata,
        created_at=datetime.fromisoformat(saved),
    )
    detail = page.get(key)
    assert page.history(limit=10)["items"][0]["meeting_stamp"] == detail["meeting_stamp"]
    assert detail["meeting_stamp"] == "Dec 31, 2025, 11:55 PM EST"
    assert detail["meeting_day"] == "2026-01-01"  # by this computer's own clock, in Kolkata
    config.behavior.meeting_timezone = "Asia/Kolkata"
    assert page.get(key)["meeting_stamp"] == "Jan 1, 2026, 10:25 AM IST"
    assert page.history(limit=10)["items"][0]["meeting_day"] == "2026-01-01"
    row = store.get(key)
    assert row["created_at"] == saved and json.loads(row["metadata_json"]) == metadata
    note = store.save(mode="note", text="hello", audio_path=None, note_path=None, metadata={})
    assert "meeting_stamp" not in page.get(note)


def test_old_recordings_use_the_original_offset_and_skip_external_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(meeting_time, "data_dir", lambda: tmp_path)
    folder = tmp_path / "meetings"
    folder.mkdir()
    start = "2026-12-22T19:33:57+05:30"
    saved = "2026-12-22T19:45:59+05:30"
    note = folder / "review.md"
    note.write_text(f"# Review\n\n- Recorded: {start}\n\n## Transcript\n")
    row = {"created_at": saved, "note_path": str(note)}
    assert (
        meeting_time.meeting_stamp(meeting_time.meeting_start(row, {}))
        == "Dec 22, 2026, 9:03 AM EST"
    )
    assert meeting_time.meeting_start(row, {"file": {"name": "review.wav"}}) == saved
    external = note.rename(tmp_path / "other.md")
    assert meeting_time.meeting_start(row, {}) == saved
    assert meeting_time.meeting_start({**row, "note_path": external}, {}) == saved
    note.symlink_to(external)
    assert meeting_time.meeting_start(row, {}) == saved
