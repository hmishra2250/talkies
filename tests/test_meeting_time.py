"""The title follows the recording start. The History cursor and subject stay unchanged."""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import meeting_time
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


def test_history_and_detail_share_the_start_and_preserve_the_cursor(tmp_path: Path) -> None:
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
    assert detail["meeting_day"] == "2025-12-31"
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
