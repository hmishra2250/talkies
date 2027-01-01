"""Generated meeting names reach visible rows and headings after a notes job."""

from pathlib import Path

from test_web_app import MEETING, run_page
from test_web_meeting import TALK


def test_automatic_title_refreshes_an_open_meeting_between_polls(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
await open(talk());
S.service = {state: "idle", meeting_analysis: {done: 1, revision: 1}};
const written = talk({title: "Atlas rollout review",
  summary: "# Atlas rollout review\n\n## Summary\nDelay until Monday.",
  summary_template: "general"});
H.routes["/api/transcripts/7"] = () => ({ok:true, item:written});
H.routes["/api/health"] = () => ({ok:true, service:{state:"idle", writing_up:[],
  meeting_analysis:{done:1, revision:2, completed_id:7}}});
await loadHealth(); await H.advance(0);
return {title:html("mt-title"), window:document.title, name:S.meeting.item.metadata.title};
""",
    )
    assert "Atlas rollout review" in result["title"]
    assert "mt-use-title" not in result["title"]
    assert result["window"] == "Atlas rollout review, Talkies"
    assert result["name"] == "Atlas rollout review"


def test_automatic_title_keeps_a_rename_being_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
await open(talk());
await press({action:"title-edit"});
S.titleEdit.text = "My preferred release title";
updateMeeting();
const box = nodes.page.querySelector('[data-input="title-text"]');
box.value = S.titleEdit.text; box.focus();
const written = talk({title:"Atlas rollout review",
  summary:"# Atlas rollout review\n\n## Summary\nMonday."});
H.routes["/api/transcripts/7"] = () => ({ok:true, item:written});
H.routes["/api/health"] = () => ({ok:true, service:{state:"idle", writing_up:[],
  meeting_analysis:{done:1, revision:1, completed_id:7}}});
await loadHealth(); await H.advance(0);
return {draft:S.titleEdit.text, value:nodes.page.querySelector('[data-input="title-text"]').value,
  focused:document.activeElement === box, saved:S.meeting.item.metadata.title};
""",
    )
    assert result == {
        "draft": "My preferred release title",
        "value": "My preferred release title",
        "focused": True,
        "saved": "Atlas rollout review",
    }


def test_manual_writeup_refreshes_the_window_title(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
await open(talk());
S.writing = [7];
const written = talk({title:"Atlas rollout review",
  summary:"# Atlas rollout review\n\n## Summary\nMonday."});
H.routes["/api/transcripts/7"] = () => ({ok:true, item:written});
H.routes["/api/health"] = () => ({ok:true, service:{state:"idle", writing_up:[]}});
await loadHealth(); await H.advance(0);
return {title:html("mt-title"), window:document.title};
""",
    )
    assert "Atlas rollout review" in result["title"]
    assert result["window"] == "Atlas rollout review, Talkies"


def test_automatic_title_updates_history_without_losing_older_rows(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + r"""
const before = meeting(7);
H.routes["/api/history"] = () => ({ok:true, items:[before]});
go("history"); await H.advance(0);
S.hist.items.push(meeting(1)); S.hist.hasMore = true; S.hist.next = 1;
S.service = {state:"idle", meeting_analysis:{revision:1, done:1}};
const written = meeting(7, {metadata:{title:"Atlas rollout review", summary:"Ready"}});
H.routes["/api/transcripts/7"] = () => ({ok:true, item:written});
H.routes["/api/health"] = () => ({ok:true, service:{state:"idle", writing_up:[],
  meeting_analysis:{revision:2, done:1, completed_id:7}}});
await loadHealth(); await H.advance(0);
return {rows:S.hist.items.map(item => item.id), title:region("list").innerHTML,
  next:S.hist.next, hasMore:S.hist.hasMore};
""",
    )
    assert result["rows"] == [7, 1]
    assert "Atlas rollout review" in result["title"]
    assert result["next"] == 1 and result["hasMore"] is True


def test_titles_for_multiple_completions_refresh_history_between_polls(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + r"""
H.routes["/api/history"] = () => ({ok:true, items:[meeting(7), meeting(6)]});
go("history"); await H.advance(0);
S.service = {state:"idle", meeting_analysis:{revision:1, done:1}};
for (const id of [7, 6]) H.routes[`/api/transcripts/${id}`] = () => ({ok:true,
  item:meeting(id, {metadata:{title:`Release review ${id}`, summary:"Ready"}})});
H.routes["/api/health"] = () => ({ok:true, service:{state:"idle", writing_up:[],
  meeting_analysis:{revision:3, done:1, completed_id:6}}});
await loadHealth(); await H.advance(0);
const before = H.requests.length;
await loadHealth(); await H.advance(0);
return {titles:S.hist.items.map(item => item.metadata.title),
  repeated:H.requests.slice(before).filter(r => /^\/api\/transcripts\/\d+$/.test(r.path))};
""",
    )
    assert result == {"titles": ["Release review 7", "Release review 6"], "repeated": []}


def test_an_automatically_named_meeting_hides_only_the_redundant_heading(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
const item = talk({title:"Atlas rollout review", summary_template:"general",
  summary:"# Meeting Notes\n\n## Summary\nThe launch is Monday."});
await open(item);
return {header:html("mt-title"), rendered:notesTab(item), raw:item.metadata.summary};
""",
    )
    assert "Atlas rollout review" in result["header"]
    assert "Meeting Notes" not in result["rendered"]
    assert "The launch is Monday" in result["rendered"]
    assert result["raw"].startswith("# Meeting Notes")


def test_meeting_stamp_is_visible_once_and_stays_out_of_rename(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
const item = talk({title:"Atlas review"}, {
  created_at: "2026-01-01T05:10:00Z", meeting_day:"2025-12-31", meeting_today:"2026-01-01",
  meeting_stamp:"Dec 31, 2025, 11:55 PM EST"
});
S.meetings = [item];
const rows = pastMeetings(), history = histRow(item);
await open(item);
const title = html("mt-title"), facts = meetingFacts(item), win = document.title;
await press({action:"title-edit"});
const draft = S.titleEdit.text;
S.titleEdit = null;
H.routes["/api/options"] = () => ({ok:true, settings:{options:{meeting_timezone:"UTC"}}});
await saveOption("meeting_timezone", "UTC");
return {rows, history, title, facts, win, draft, stale:S.lists.history.stale,
  invalidated:S.meetings === null};
""",
    )
    stamp = "Dec 31, 2025, 11:55 PM EST"
    for name in ("rows", "history", "title", "win"):
        assert result[name].count(stamp) == 1
        assert "Atlas review" in result[name]
    assert "Yesterday" in result["rows"] and 'class="tm"' not in result["rows"]
    assert "2025" not in result["facts"] and "2026" not in result["facts"]
    assert result["draft"] == "Atlas review"
    assert result["stale"] and result["invalidated"]
