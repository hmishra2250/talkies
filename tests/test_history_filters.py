"""Recall by day and app is a full-library query in both desktop shells."""

from datetime import date
from pathlib import Path

import pytest
from test_web_app import run_page

from talkies.looking import looking

SAID = """
const item = (id, text = `words ${id}`) => ({id, mode:"dictation", status:"pasted", text,
  words:2, created_at:new Date().toISOString(), metadata:{}});
go("history"); await H.advance(0);
"""


@pytest.mark.parametrize(
    ("period", "since", "until"),
    [
        ("today", date(2026, 12, 29), date(2026, 12, 30)),
        ("yesterday", date(2026, 12, 28), date(2026, 12, 29)),
        ("week", date(2026, 12, 23), date(2026, 12, 30)),
    ],
)
def test_quick_dates_are_local_inclusive_days_and_keep_search_words(
    tmp_path: Path, period: str, since: date, until: date
) -> None:
    result = run_page(
        tmp_path,
        SAID
        + f'S.hist.period="{period}"; S.hist.query="launch -beta"; '
        + 'return {query:historySearch(S.hist,"2026-12-29"),typed:S.hist.query};',
    )
    parsed = looking(result["query"])
    assert (parsed.since, parsed.until) == (since, until)
    assert parsed.words == ("launch",)
    assert parsed.without == ("beta",)
    assert result["typed"] == "launch -beta"


def test_quick_dates_intersect_explicit_dates_and_cross_year_boundaries(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.period="week"; S.hist.query="after:2026-12-28 before:2027-01-02";
return historySearch(S.hist,"2027-01-03");
""",
    )
    parsed = looking(result)
    assert (parsed.since, parsed.until) == (date(2026, 12, 29), date(2027, 1, 2))


def test_place_cannot_inject_qualifiers_and_matches_multiword_names(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.place='Visual Studio Code" on:yesterday'; S.hist.query='launch';
return historySearch();
""",
    )
    parsed = looking(result)
    assert parsed.places == ("Visual Studio Code on:yesterday",)
    assert parsed.since is parsed.until is None
    assert parsed.words == ("launch",)


@pytest.mark.parametrize("shell", ["", "?shell=native"])
def test_controls_are_available_in_both_shells_with_optional_place_field(
    tmp_path: Path, shell: str
) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const before=region("list").innerHTML;
toggleHistPlace();
const field=region("list").querySelector('[data-input="hist-place"]');
const opened={html:region("list").innerHTML,focused:document.activeElement===field};
toggleHistPlace();
return {before,opened,closed:region("list").innerHTML};
""",
        search=shell,
    )
    for label in ("All dates", "Today", "Yesterday", "7 days", "App or folder"):
        assert label in result["before"]
    assert 'data-input="hist-place"' not in result["before"]
    assert 'aria-expanded="true"' in result["opened"]["html"]
    assert result["opened"]["focused"] is True
    assert 'data-input="hist-place"' not in result["closed"]


def test_queries_reach_server_with_folder_filter_and_keep_pagination(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.period="week"; S.hist.place="Visual Studio Code";
S.hist.query="constraint"; S.hist.filter="folder:8";
const calls=[];
H.routes["/api/history"]=({query})=>{
  calls.push(Object.fromEntries(query));
  return query.has("before_id") ? {ok:true,items:[item(50)],has_more:false}
    : {ok:true,items:[item(80)],total:81,has_more:true,next_before_id:80,
      next_before_at:"2026-12-27T12:00:00Z"};
};
await loadHistory(); S.sel=80;
await loadHistory({append:true});
return {calls,ids:S.hist.items.map(one=>one.id),sel:S.sel,typed:S.hist.query};
""",
    )
    first, older = result["calls"]
    assert first["query"] == older["query"]
    parsed = looking(first["query"])
    assert parsed.words == ("constraint",)
    assert parsed.places == ("Visual Studio Code",)
    assert parsed.since and parsed.until
    assert first["folder"] == older["folder"] == "8"
    assert first["discarded"] == older["discarded"] == "no"
    assert "before_id" not in first
    assert older["before_id"] == "80"
    assert older["before_at"] == "2026-12-27T12:00:00Z"
    assert result["ids"] == [80, 50]  # includes a row returned only by the older-page server query
    assert result["sel"] == 80
    assert result["typed"] == "constraint"


def test_changed_place_resets_cursor_before_debounce_and_prunes_selection(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"]=()=>({ok:true,items:[item(8),item(7)],has_more:true,next_before_id:7});
await loadHistory(); S.multi.add(8); S.multi.add(7); S.newFolder={ids:[8,7]};
S.hist.place="Slack";
let requested;
H.routes["/api/history"]=({query})=>{
  requested=Object.fromEntries(query);return {ok:true,items:[item(3)]};
};
await loadHistory({append:true});
return {requested,ids:S.hist.items.map(one=>one.id),sel:S.sel,
  multi:[...S.multi],folder:S.newFolder};
""",
    )
    assert "before_id" not in result["requested"]
    assert looking(result["requested"]["query"]).places == ("Slack",)
    assert result["ids"] == [3]
    assert result["sel"] == 3
    assert result["multi"] == []
    assert result["folder"] is None


def test_old_period_response_cannot_replace_newer_results(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
let oldReply;
S.hist.period="yesterday";
H.routes["/api/history"]=()=>new Promise(resolve=>{oldReply=resolve;});
const old=loadHistory();
S.hist.period="today";
H.routes["/api/history"]=()=>({ok:true,items:[item(2,"today")]});
await loadHistory();
oldReply({ok:true,items:[item(1,"yesterday")]}); await old;
return {ids:S.hist.items.map(one=>one.id),period:S.hist.period,sel:S.sel};
""",
    )
    assert result == {"ids": [2], "period": "today", "sel": 2}


def test_unrequested_place_change_invalidates_inflight_response(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
let reply;
H.routes["/api/history"]=()=>new Promise(resolve=>{reply=resolve;});
const pending=loadHistory(); S.hist.place="Slack";
reply({ok:true,items:[item(1,"wrong app")]}); await pending;
return {ids:S.hist.items.map(one=>one.id),stale:S.hist.stale};
""",
    )
    assert result == {"ids": [], "stale": True}


def test_clear_quick_filters_keeps_search_and_kind_then_show_all_clears_everything(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.query="launch"; S.hist.filter="folder:8";
S.hist.period="week"; S.hist.place="Slack"; S.hist.placeOpen=true;
const calls=[];
H.routes["/api/history"]=({query})=>{
  calls.push(Object.fromEntries(query));return {ok:true,items:[]};
};
await resetHistScope();
const reset={query:S.hist.query,filter:S.hist.filter,period:S.hist.period,
  place:S.hist.place,open:S.hist.placeOpen};
await showEverything();
return {reset,calls,query:S.hist.query,filter:S.hist.filter};
""",
    )
    assert result["reset"] == {
        "query": "launch",
        "filter": "folder:8",
        "period": "all",
        "place": "",
        "open": False,
    }
    assert result["calls"][0]["query"] == "launch"
    assert result["calls"][0]["folder"] == "8"
    assert "query" not in result["calls"][1]
    assert "folder" not in result["calls"][1]
    assert result["query"] == ""
    assert result["filter"] == "all"


def test_notes_keep_their_own_scope_and_show_all_stays_within_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.period="today"; S.hist.place="Slack";
go("notes"); await H.advance(0);
const notes={period:S.hist.period||"all",place:S.hist.place||""};
S.hist.period="week";
let request;
H.routes["/api/history"]=({query})=>{request=Object.fromEntries(query);return {ok:true,items:[]};};
await showEverything();
go("history"); await H.advance(0);
return {notes,request,history:{period:S.hist.period,place:S.hist.place}};
""",
    )
    assert result["notes"] == {"period": "all", "place": ""}
    assert result["request"]["mode"] == "note"
    assert result["history"] == {"period": "today", "place": "Slack"}


def test_empty_or_failed_scope_keeps_controls_and_explains_no_matches(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.period="yesterday";
H.routes["/api/history"]=()=>({ok:true,items:[]});
await loadHistory(); updateHistory(); const empty=region("list").innerHTML;
H.routes["/api/history"]=()=>({ok:false,error:"Offline"});
await loadHistory(); updateHistory();
return {empty,failed:region("list").innerHTML};
""",
    )
    assert "Nothing matches these filters" in result["empty"]
    assert "Nothing yet" not in result["empty"]
    for state in ("empty", "failed"):
        assert 'data-action="hist-scope-clear"' in result[state]
        assert (
            'data-action="hist-period" data-value="yesterday" aria-pressed="true"' in result[state]
        )
    assert 'data-action="hist-retry"' in result["failed"]


def test_date_shortcut_keeps_keyboard_focus_on_the_selected_control(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"]=()=>({ok:true,items:[item(4)]});
const button=region("list").querySelector('[data-action="hist-period"][data-value="today"]');
button.closest=(selector)=>selector==='[data-action]'?button:null;
button.focus(); await onClick({target:button});
return {period:S.hist.period,focused:document.activeElement.dataset,
  ids:S.hist.items.map(one=>one.id)};
""",
    )
    assert result == {
        "period": "today",
        "focused": {"action": "hist-period", "value": "today"},
        "ids": [4],
    }


def test_app_input_debounces_full_query_without_replacing_the_editing_field(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
S.hist.query="launch";
toggleHistPlace();
const field=region("list").querySelector('[data-input="hist-place"]');
field.value="Slack"; field.setSelectionRange(3,3);
let query;
H.routes["/api/history"]=({query:asked})=>{query=asked.get("query");
  return {ok:true,items:[item(9)]};};
onInput({target:field}); await H.advance(220);
return {query,typed:S.hist.query,place:S.hist.place,same:document.activeElement===field,
  selection:[field.selectionStart,field.selectionEnd]};
""",
    )
    assert looking(result["query"]).places == ("Slack",)
    assert looking(result["query"]).words == ("launch",)
    assert result["typed"] == "launch"
    assert result["place"] == "Slack"
    assert result["same"] is True
    assert result["selection"] == [3, 3]


def test_older_keyboard_action_focuses_first_row_when_pending_filter_resets_page(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"]=()=>({ok:true,items:[item(8),item(7)],
  has_more:true,next_before_id:7});
await loadHistory(); updateHistory();
const button=region("list").querySelector('[data-action="hist-more"]');
button.closest=(selector)=>selector==='[data-action]'?button:null;
button.focus(); S.hist.place="Slack";
H.routes["/api/history"]=()=>({ok:true,items:[item(3),item(2)]});
await onClick({target:button});
return {focused:document.activeElement.dataset,ids:S.hist.items.map(one=>one.id)};
""",
    )
    assert result["focused"]["id"] == "3"
    assert result["ids"] == [3, 2]
