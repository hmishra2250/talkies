"""Meeting coverage is separate from dictation activity and excludes private calls."""

from datetime import datetime, timedelta, timezone

import pytest
from test_web_app import MEETING, run_page
from test_web_insights import SHOWN

from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def save(store, *, back=0, text="A completed conversation", metadata=None, **extra):
    return store.save(
        mode="meeting",
        text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata or {},
        created_at=NOW - timedelta(days=back),
        **extra,
    )


def test_meeting_coverage_uses_range_without_changing_dictation_counts(tmp_path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    before = store.insights(days=7, now=NOW)
    save(store, metadata={"summary": "Notes written"})
    save(store, back=6)
    save(store, back=7, metadata={"summary": "Old notes"})
    save(store, back=40)
    after = store.insights(days=7, now=NOW)
    assert after.pop("meetings") == {"count": 2, "with_notes": 1, "without_notes": 1}
    before.pop("meetings")
    assert after == before
    assert store.insights(days=30, now=NOW)["meetings"] == {
        "count": 3,
        "with_notes": 2,
        "without_notes": 1,
    }
    assert store.insights(days=0, now=NOW)["meetings"] == {
        "count": 4,
        "with_notes": 2,
        "without_notes": 2,
    }


def test_only_completed_nonprivate_meetings_with_words_count(tmp_path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for options in [
        {"status": "failed"},
        {"status": "cancelled"},
        {"text": "  "},
        {"text": "\n\t\r"},
        {"metadata": {"private": True}},
        {"back": -1},
    ]:
        save(store, **options)
    save(store, metadata={"summary": " \n\t "})
    save(store, metadata={"summary": {"unexpected": "not notes"}})
    assert store.insights(days=0, now=NOW)["meetings"] == {
        "count": 2,
        "with_notes": 0,
        "without_notes": 2,
    }


def test_meeting_only_insights_offer_review_and_keep_old_payloads_working(tmp_path):
    result = run_page(
        tmp_path,
        SHOWN
        + """
shown = {...shown, words:0, failed:0, first_day:null,
  meetings:{count:3,with_notes:1,without_notes:2}};
const meetings = await open();
delete shown.meetings;
const old = await open();
shown.meetings = {count:0,with_notes:0,without_notes:0};
return {meetings, old, empty:await open()};
""",
    )
    assert "3 meetings in the last 7 days" in result["meetings"]
    assert "1 with notes" in result["meetings"] and "2 without notes" in result["meetings"]
    assert 'data-page-link="meetings"' in result["meetings"]
    assert "Nothing to count yet" not in result["meetings"]
    assert "Nothing to count yet" in result["old"]
    assert "Meeting notes" not in result["empty"]


def test_meeting_coverage_appears_beside_dictations_with_selected_range(tmp_path):
    html = run_page(
        tmp_path,
        SHOWN
        + """
S.insightDays = 30;
shown.meetings = {count:1,with_notes:1,without_notes:0};
return await open();
""",
    )
    assert "1,200" in html and "Where you dictate" in html
    assert "1 meeting in the last 30 days" in html
    assert "1 with notes" in html and "0 without notes" in html


@pytest.mark.parametrize("leaves_page", [False, True])
def test_completed_writeup_refreshes_meeting_counts_without_a_new_history_row(
    tmp_path, leaves_page
):
    result = run_page(
        tmp_path,
        SHOWN
        + MEETING
        + """
shown.meetings = {count:1,with_notes:0,without_notes:1};
go("insights");
await H.advance(0);
const before = nodes.page.innerHTML;
"""
        + ('go("meetings"); await H.advance(0);' if leaves_page else "")
        + """
shown = {...shown, meetings:{count:1,with_notes:1,without_notes:0}};
H.routes["/api/transcripts/7"] = () => ({ok:true,
  item:meeting(7, {metadata:{summary:"# Release review\\n\\n**Summary**\\nReady."}})});
await refreshWritten([7]);
"""
        + ('go("insights"); await H.advance(0);' if leaves_page else "")
        + """
return {before, after:nodes.page.innerHTML};
""",
    )
    assert "0 with notes · 1 without notes" in result["before"]
    assert "1 with notes · 0 without notes" in result["after"]


def test_privacy_change_removes_cached_counts_even_if_the_transcript_refresh_fails(tmp_path):
    result = run_page(
        tmp_path,
        SHOWN
        + MEETING
        + """
S.meetings = [meeting(7)];
shown.meetings = {count:1,with_notes:0,without_notes:1};
go("insights");
await H.advance(0);
shown = {...shown, meetings:{count:0,with_notes:0,without_notes:0}};
H.routes["/api/transcripts/7"] = () => ({ok:false,error:"temporarily unavailable"});
await sawPrivate(7, true);
return {html:nodes.page.innerHTML, counts:S.insights.get(7)?.meetings};
""",
    )
    assert "1 meeting in the last 7 days" not in result["html"]
    assert result["counts"] == {"count": 0, "with_notes": 0, "without_notes": 0}


def test_writeup_completion_retires_a_pending_old_meeting_count(tmp_path):
    result = run_page(
        tmp_path,
        MEETING
        + """
S.insights.clear();
S.page = "meetings";
const pending = [];
H.routes["/api/insights"] = () => new Promise(resolve => pending.push(resolve));
H.routes["/api/transcripts/7"] = () => ({ok:true,
  item:meeting(7, {metadata:{summary:"Notes"}})});
const old = loadInsights(7);
await H.settle();
await refreshWritten([7]);
const fresh = loadInsights(7);
await H.settle();
pending[0]({ok:true, insights:{meetings:{count:1,with_notes:0,without_notes:1}}});
await old;
const stale = S.insights.has(7);
const count = pending.length;
for (const resolve of pending.slice(1)) resolve({ok:true,
  insights:{meetings:{count:1,with_notes:1,without_notes:0}}});
await fresh;
return {stale,count,meetings:S.insights.get(7)?.meetings};
""",
    )
    assert result == {
        "stale": False,
        "count": 2,
        "meetings": {"count": 1, "with_notes": 1, "without_notes": 0},
    }
