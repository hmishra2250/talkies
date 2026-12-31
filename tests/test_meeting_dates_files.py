"""The same dated meeting heading in local notes and Markdown exports."""

import json
from datetime import datetime

import pytest
from test_service import service

from talkies import exports, notefile
from talkies.store import write_note

START = datetime.fromisoformat("2026-12-23T10:05:00+05:30")
EST_TITLE = "Launch schedule · Dec 22, 2026, 11:35 PM EST"
IST_TITLE = "Launch schedule · Dec 23, 2026, 10:05 AM IST"


def _legacy(subject="Launch schedule"):
    return (
        f"# {notefile.as_words(subject)}\n\n- Recorded: {START.isoformat()}\n\n"
        "## My notes\n\nMy decision.\n\n## Transcript\n\nShip Friday.\n\n"
        "## Follow-up\n\nAn external addition.\n"
    )


@pytest.mark.parametrize("zone,title", [("", EST_TITLE), ("Asia/Kolkata", IST_TITLE)])
def test_new_meeting_notes_use_configured_zone_or_est(tmp_path, monkeypatch, zone, title):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    path = write_note(
        "meeting",
        "Ship Friday.",
        None,
        START,
        calendar={"title": "Launch schedule"},
        meeting_timezone=zone,
    )
    assert path.read_text().startswith(f"# {title}\n\n- Recorded: ")


def test_voice_note_heading_keeps_its_existing_format(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    path = write_note("note", "Reminder", None, START, meeting_timezone="Asia/Kolkata")
    assert path.read_text().startswith("# Voice note\n\n- Recorded: ")


def test_legacy_note_backfill_and_zone_changes_preserve_the_body(tmp_path):
    path = tmp_path / "meeting.md"
    original = _legacy()
    path.write_text(original)
    assert notefile.update(path, meeting_heading=("Launch schedule", START, ""))
    expected = original.replace("# Launch schedule\n", f"# {EST_TITLE}\n", 1)
    assert path.read_text() == expected
    assert notefile.update(path, meeting_heading=("Launch schedule", START, "Asia/Kolkata"))
    assert path.read_text() == original.replace("# Launch schedule\n", f"# {IST_TITLE}\n", 1)
    first = path.stat().st_mtime_ns
    assert notefile.update(path, meeting_heading=("Launch schedule", START, "Asia/Kolkata"))
    assert path.stat().st_mtime_ns == first


@pytest.mark.parametrize(
    "original",
    [
        _legacy("A title edited elsewhere"),
        _legacy("Launch schedule · My note"),
        _legacy().replace("- Recorded:", "- Custom:"),
        _legacy().replace("## Transcript", "## My transcript"),
        "My introduction.\n\n" + _legacy(),
    ],
)
def test_backfill_preserves_external_edits(tmp_path, original):
    path = tmp_path / "meeting.md"
    path.write_text(original)
    assert notefile.update(path, meeting_heading=("Launch schedule", START, ""))
    assert path.read_text() == original


def test_generated_subject_and_stamp_change_atomically(tmp_path):
    path = tmp_path / "meeting.md"
    before = notefile.with_meeting_heading(
        _legacy("Meeting transcript"), "Meeting transcript", START
    )
    path.write_text(before)
    assert notefile.update(
        path,
        generated_title=("Meeting transcript", "Launch schedule"),
        meeting_heading=("Launch schedule", START, "Asia/Kolkata"),
    )
    assert path.read_text() == _legacy().replace("# Launch schedule\n", f"# {IST_TITLE}\n", 1)


def test_a_120_character_subject_still_receives_a_date_after_automatic_rename(tmp_path):
    path = tmp_path / "meeting.md"
    path.write_text(
        notefile.with_meeting_heading(_legacy("Meeting transcript"), "Meeting transcript", START)
    )
    title = "a" * 120
    assert notefile.update(
        path,
        generated_title=("Meeting transcript", title),
        meeting_heading=(title, START, ""),
    )
    assert path.read_text().splitlines()[0] == f"# {title} · Dec 22, 2026, 11:35 PM EST"


def test_sync_refreshes_only_heading_and_preserves_summary_basis(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "existing.md"
    path.write_text(_legacy())
    key = instance.store.save(
        mode="meeting",
        text="Ship Friday.",
        audio_path=None,
        note_path=path,
        metadata={"title": "Launch schedule", "meeting_started_at": START.isoformat()},
        created_at=START,
    )
    row = instance.store.get(key)
    fingerprint = notefile.summary_fingerprint(row)
    instance.config.behavior.meeting_timezone = "Asia/Kolkata"
    assert instance._sync_note(key) == ""
    assert path.read_text().startswith(f"# {IST_TITLE}\n")
    assert "## Follow-up\n\nAn external addition.\n" in path.read_text()
    now = instance.store.get(key)
    assert notefile.summary_fingerprint(now) == fingerprint
    assert json.loads(now["metadata_json"])["title"] == "Launch schedule"


def test_untitled_legacy_meetings_keep_their_default_heading_when_syncing(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "existing.md"
    path.write_text(_legacy("Meeting transcript"))
    key = instance.store.save(
        mode="meeting",
        app_name="Zoom",
        text="Ship Friday.",
        audio_path=None,
        note_path=path,
        metadata={"meeting_started_at": START.isoformat()},
        created_at=START,
    )
    assert instance._sync_note(key) == ""
    assert path.read_text().startswith("# Meeting transcript · Dec 22, 2026, 11:35 PM EST\n")
    assert not json.loads(instance.store.get(key)["metadata_json"]).get("title")


def test_window_export_uses_start_time_and_configured_zone(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.meeting_timezone = "Asia/Kolkata"
    row = {
        "mode": "meeting",
        "created_at": "2026-12-23T10:25:00+05:30",
        "text": "Ship Friday.",
        "metadata_json": json.dumps(
            {"title": "Launch schedule", "meeting_started_at": START.isoformat()}
        ),
    }
    text = exports.for_window(instance, row, "md")
    assert text == f"# {IST_TITLE}\n\nShip Friday.\n"
    assert "10:25" not in text


def test_export_falls_back_to_est_without_changing_voice_notes():
    row = {
        "mode": "meeting",
        "created_at": START.isoformat(),
        "text": "Ship Friday.",
        "metadata_json": json.dumps({"title": "Launch schedule"}),
    }
    assert exports.export(row, "md", lines=[]) == f"# {EST_TITLE}\n\nShip Friday.\n"
    row["mode"] = "note"
    assert exports.export(row, "md", lines=[]) == (
        "# Launch schedule\n\n23 December 2026, 10:05\n\nShip Friday.\n"
    )
