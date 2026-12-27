"""Insights describes saved activity and opens a day that can be reviewed."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from test_web_app import run_page
from test_web_insights import SHOWN

from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def save(store, back=0, *, mode="dictation", status="saved", metadata=None, words=3, seconds=3):
    return store.save(
        mode=mode,
        text=" ".join(["word"] * words),
        audio_path=None,
        note_path=None,
        metadata=metadata or {},
        status=status,
        duration_seconds=seconds,
        created_at=NOW - timedelta(days=back),
    )


def test_activity_days_use_selected_range_and_review_only_eligible_content(tmp_path: Path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    save(store, 0, metadata={"private": True})
    save(store, 1)
    save(store, 1, mode="note")
    save(store, 2, metadata={"source": {"app": "Other app"}})
    save(store, 4, words=0, mode="note")
    save(store, 5, status="cancelled")
    save(store, 6, status="failed")
    save(store, 8)
    save(store, 10, mode="meeting")
    shown = store.insights(days=7, now=NOW)
    assert shown["active_days"] == 3  # saved-word dates, including private and imported history
    assert shown["latest_day"] == "2026-12-27"  # an update can show these words
    assert shown["imported"] == 1
    assert shown["private"] == 1
    assert store.insights(days=0, now=NOW)["active_days"] == 4
    assert store.insights(days=1, now=NOW)["latest_day"] is None


def test_failed_delivery_is_separate_from_uncertain_failures_and_copy_is_honest(tmp_path: Path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    save(store, 0, status="failed", metadata={"delivery": {"state": "failed"}})
    save(
        store,
        1,
        status="failed",
        metadata={"delivery": {"state": "failed", "copied_at": NOW.isoformat()}},
    )
    save(store, 2, status="failed", metadata={"error": "decoder stopped"})
    save(
        store,
        3,
        status="failed",
        metadata={"delivery": {"state": "failed"}, "recovery": {"reason": "no_output"}},
    )
    save(store, 10, status="failed", metadata={"delivery": {"state": "failed"}})
    save(store, 0, mode="meeting", status="failed")
    shown = store.insights(days=7, now=NOW)
    assert shown["failed"] == 4
    assert shown["delivery_failed"] == 3  # Includes the partial transcript with a failed paste.
    assert shown["delivery_copied"] == 1
    assert shown["active_days"] == 0
    assert shown["latest_day"] is None


def test_typing_estimate_is_actual_words_even_when_speaking_is_slower(tmp_path: Path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    save(store, words=20, seconds=60)
    save(store, mode="note", words=100, seconds=60)
    save(store, words=80, seconds=None)
    shown = store.insights(days=7, now=NOW, typing_wpm=40)
    assert shown["typing_minutes"] == 0.5
    assert shown["seconds"] == 60
    assert shown["saved_minutes"] == 0


def test_insights_day_link_uses_observed_day_and_discloses_imports(tmp_path: Path):
    result = run_page(
        tmp_path,
        SHOWN
        + """
shown = {...shown, active_days: 3, latest_day: '2026-12-23', imported: 2, private: 1,
  typing_minutes: 5, delivery_failed: 1, delivery_copied: 1};
H.routes['/api/day'] = ({query}) => ({ok:true, first:query.get('first'),
  days:1, items:[], private:0, words:0, update:{did:[],todo:[]}, today:'2026-12-28'});
const html = await open();
await insightAction('insight-day', {dataset:{day:'2026-12-23'}});
await H.advance(0);
return {html, day:S.day.first, page:S.page};
""",
    )
    assert "Words saved on 3 days" in result["html"]
    assert 'data-action="insight-day" data-day="2026-12-23"' in result["html"]
    assert "2 imported recordings" in result["html"]
    assert "private recordings" in result["html"]
    assert "would have taken 5 min" in result["html"]
    assert "Waiting and corrections" in result["html"]
    assert result["day"] == "2026-12-23"
    assert result["page"] == "day"


def test_failures_never_claim_transcription_or_paste_success(tmp_path: Path):
    result = run_page(
        tmp_path,
        SHOWN
        + """
shown = {...shown, dictations:2, failed:3, delivery_failed:2, delivery_copied:1};
const failures = await open();
shown = {...shown, failed:0, delivery_failed:0, delivery_copied:0};
return {failures, saved:await open()};
""",
    )
    assert "3 of 5 dictations had a problem" in result["failures"]
    assert "2 have text saved after a paste failure" in result["failures"]
    assert "1 copied since" in result["failures"]
    assert "All 2 dictations have text saved" in result["saved"]
    assert "were written" not in result["saved"]


def test_private_only_saved_days_have_no_day_link(tmp_path: Path):
    html = run_page(
        tmp_path,
        SHOWN
        + """
shown = {...shown, active_days:1, latest_day:null, private:1};
return await open();
""",
    )
    assert "Words saved on 1 day" in html
    assert 'data-action="insight-day"' not in html


def test_activity_uses_local_dates_and_ignores_future_timestamps(tmp_path: Path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for at in (
        NOW.replace(hour=0, minute=5),
        (NOW - timedelta(days=1)).replace(hour=23, minute=55),
        NOW + timedelta(days=1),
    ):
        store.save(
            mode="dictation",
            text="saved words",
            audio_path=None,
            note_path=None,
            metadata={},
            status="pasted",
            created_at=at.astimezone(UTC),
        )
    shown = store.insights(days=7, now=NOW)
    assert shown["active_days"] == 2
    assert shown["latest_day"] == "2026-12-28"
    assert shown["words"] == 4
