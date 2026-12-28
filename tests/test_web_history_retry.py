"""History requests keep their search, selection and pagination when retried."""

from pathlib import Path

from test_web_app import run_page

SAID = """
const item = (id, text = `words ${id}`) => ({ id, mode: "dictation", status: "pasted", text,
  words: 2, created_at: new Date().toISOString(), metadata: {} });
go("history"); await H.advance(0);
"""


def test_old_search_cannot_replace_newer_results(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const waiting = {};
H.routes["/api/history"] = ({query}) => new Promise(resolve => {
  waiting[query.get("query")] = resolve;
});
S.hist.query = "old";
const old = loadHistory({reset:true});
S.hist.query = "new";
const fresh = loadHistory({reset:true});
waiting.new({ok:true,items:[item(2,"new result")]}); await fresh;
waiting.old({ok:true,items:[item(1,"old result")]}); await old;
return {ids:S.hist.items.map(one=>one.id),query:S.hist.query,shown:S.hist.shownFor,sel:S.sel};
""",
    )
    assert result == {"ids": [2], "query": "new", "shown": "new", "sel": 2}


def test_old_failed_request_cannot_hide_successful_refresh(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
let later;
H.routes["/api/history"] = () => new Promise(resolve => { later = resolve; });
const old = loadHistory({reset:true});
H.routes["/api/history"] = () => ({ok:true,items:[item(2)]});
await loadHistory({reset:true});
later({ok:false,error:"Old refusal"}); await old;
return {ids:S.hist.items.map(one=>one.id),error:S.hist.error,stale:S.hist.stale};
""",
    )
    assert result == {"ids": [2], "error": "", "stale": False}


def test_failed_refresh_retains_selection_without_exposing_stale_text(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.query="project";S.hist.filter="dictation";
H.routes["/api/history"] = () => ({ok:true,items:[item(3),item(2)]});
await loadHistory({reset:true});S.sel=2;
H.routes["/api/history"] = () => ({ok:false,error:"Permission <refused>"});
await loadHistory({reset:true});updateHistory();
const failed={sel:S.sel,shown:shownItem(),command:openThing(),
  list:region("list").innerHTML,detail:region("detail").innerHTML};
H.routes["/api/history"] = () => ({ok:true,items:[item(4),item(3),item(2)]});
await retryHistory();
return {failed,sel:S.sel,query:S.hist.query,filter:S.hist.filter,error:S.hist.error};
""",
    )
    assert result["failed"]["sel"] == 2
    assert result["failed"]["shown"] is None
    assert result["failed"]["command"] is None
    assert result["failed"]["detail"] == ""
    assert 'data-action="hist-retry"' in result["failed"]["list"]
    assert "Permission &lt;refused&gt;" in result["failed"]["list"]
    assert {key: value for key, value in result.items() if key != "failed"} == {
        "sel": 2,
        "query": "project",
        "filter": "dictation",
        "error": "",
    }


def test_failed_pagination_retries_same_cursor_and_keeps_visible_rows(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:true,items:[item(5),item(4)],has_more:true,
  next_before_id:4,next_before_at:"2026-12-27T09:00:00Z"});
await loadHistory({reset:true});S.sel=4;
H.routes["/api/history"] = () => ({ok:false,error:"Unavailable"});
await loadHistory({append:true});updateHistory();
const failed={sel:S.sel,ids:S.hist.items.map(one=>one.id),
  list:region("list").innerHTML,shown:shownItem()?.id,error:S.hist.error};
let cursor;
H.routes["/api/history"] = ({query}) => {
  cursor=[query.get("before_id"),query.get("before_at")];
  return {ok:true,items:[item(3),item(2)],has_more:false};
};
await retryHistory();
return {failed,cursor,sel:S.sel,ids:S.hist.items.map(one=>one.id),
  error:S.hist.error,appendError:S.hist.appendError};
""",
    )
    assert result["failed"]["ids"] == [5, 4]
    assert result["failed"]["sel"] == result["failed"]["shown"] == 4
    assert result["failed"]["error"] == ""
    assert 'data-action="hist-retry"' in result["failed"]["list"]
    assert "Couldn’t load older" in result["failed"]["list"]
    assert result["cursor"] == ["4", "2026-12-27T09:00:00Z"]
    assert result["ids"] == [5, 4, 3, 2]
    assert result["sel"] == 4
    assert result["error"] == result["appendError"] == ""


def test_a_query_changed_before_response_does_not_get_old_selection(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
let later;
S.hist.query="old";
H.routes["/api/history"] = () => new Promise(resolve => {later=resolve;});
const asked=loadHistory({reset:true});
S.hist.query="new";
later({ok:true,items:[item(9)]});await asked;
return {ids:S.hist.items.map(one=>one.id),query:S.hist.query,sel:S.sel};
""",
    )
    assert result == {"ids": [], "query": "new", "sel": None}


def test_old_filter_and_page_cannot_repopulate_a_refreshed_list(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:true,items:[item(5)],has_more:true,next_before_id:5});
await loadHistory({reset:true});
let later;
H.routes["/api/history"] = () => new Promise(resolve => {later=resolve;});
const older=loadHistory({append:true});
S.hist.filter="note";
H.routes["/api/history"] = () => ({ok:true,items:[{...item(8),mode:"note"}]});
await loadHistory({reset:true});
later({ok:true,items:[item(4)],has_more:true,next_before_id:4});await older;
return {ids:S.hist.items.map(one=>one.id),filter:S.hist.filter,more:S.hist.hasMore,sel:S.sel};
""",
    )
    assert result == {"ids": [8], "filter": "note", "more": False, "sel": 8}


def test_voice_note_retry_keeps_its_search_and_selected_note(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
go("notes");await H.advance(0);
S.hist.query="draft";
const note=id=>({...item(id),mode:"note",status:"saved"});
H.routes["/api/history"] = () => ({ok:true,items:[note(7),note(6)]});
await loadHistory({reset:true});S.sel=6;
H.routes["/api/history"] = () => ({ok:false,error:"Try later"});
await loadHistory({reset:true});updateHistory();
const failed=region("list").innerHTML;
H.routes["/api/history"] = () => ({ok:true,items:[note(8),note(7),note(6)]});
await retryHistory();
return {failed,sel:S.sel,query:S.hist.query,filter:S.hist.filter,page:S.page};
""",
    )
    assert "Couldn’t load voice notes" in result["failed"]
    assert 'data-action="hist-retry"' in result["failed"]
    assert {key: value for key, value in result.items() if key != "failed"} == {
        "sel": 6,
        "query": "draft",
        "filter": "note",
        "page": "notes",
    }


def test_retry_does_not_duplicate_a_pending_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:false,error:"Unavailable"});
await loadHistory({reset:true});
let later,requests=0;
H.routes["/api/history"] = () => {requests++;return new Promise(resolve=>{later=resolve;});};
const first=retryHistory();const second=retryHistory();
const busy=region("list").innerHTML;
later({ok:true,items:[item(4)]});await first;await second;
return {requests,busy,sel:S.sel,loading:S.hist.loading};
""",
    )
    assert result["requests"] == 1
    assert 'data-action="hist-retry" disabled' in result["busy"]
    assert "Trying again…" in result["busy"]
    assert result["loading"] is False
    assert result["sel"] == 4


def test_successful_retry_does_not_restore_an_item_deleted_elsewhere(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:true,items:[item(4),item(3)]});
await loadHistory({reset:true});S.sel=3;
H.routes["/api/history"] = () => ({ok:false,error:"Unavailable"});
await loadHistory({reset:true});
H.routes["/api/history"] = () => ({ok:true,items:[item(4)]});
await retryHistory();
return {ids:S.hist.items.map(one=>one.id),sel:S.sel,shown:shownItem()?.id};
""",
    )
    assert result == {"ids": [4], "sel": 4, "shown": 4}


def test_older_button_after_typing_a_new_query_loads_fresh_results(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:true,items:[item(5)],
  has_more:true,next_before_id:5});
await loadHistory({reset:true});
S.hist.query="new search";
let request;
H.routes["/api/history"] = ({query}) => {request=Object.fromEntries(query);
  return {ok:true,items:[item(9)]};};
await loadHistory({append:true});
return {ids:S.hist.items.map(one=>one.id),request,sel:S.sel};
""",
    )
    assert result == {
        "ids": [9],
        "request": {"limit": "40", "query": "new search", "discarded": "no"},
        "sel": 9,
    }


def test_inflight_result_does_not_restore_deleted_or_edited_content(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ok:true,items:[item(5),item(4)]});
await loadHistory({reset:true});
let later;
H.routes["/api/history"] = () => new Promise(resolve => {later=resolve;});
const pending=loadHistory({reset:true});
replaceItem(item(5,"corrected words"));
S.hist.items=S.hist.items.filter(one=>one.id!==4);
later({ok:true,items:[item(5,"old words"),item(4)]});await pending;
return {items:S.hist.items.map(one=>[one.id,one.text]),stale:S.hist.stale};
""",
    )
    assert result == {"items": [[5, "corrected words"]], "stale": True}
