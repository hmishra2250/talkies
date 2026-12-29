"""Notes on this computer first, the next call, and the call that just ended, in the window
(js/notes-here.js, js/next-call.js)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import run_page

GEMMA = '{ id: "gemma3:4b", name: "Gemma 3 4B", maker: "Google", size: 3300000000 }'
SHEET = (
    """
const dialog = (el) => {
  el.showModal = () => { el.open = true; };
  el.close = () => { el.open = false; for (const each of el.listeners.close || []) each(); };
};
dialog(answererSheet);
dialog(callSheet);
let here = { ok: true, phase: "", meetings: [], never: false, memory: 16, model: """
    + GEMMA
    + """ };
let runner = { id: "ollama", name: "Ollama", state: "absent", do: "get" };
H.routes["/api/notes-here"] = ({ method, body }) => {
  if (method === "POST") here = body.stop
    ? { ...here, phase: "", meetings: [] }
    : { ...here, phase: "install", name: "Ollama", meetings: [body.transcript_id] };
  return here;
};
H.routes["/api/notes-here/look"] = () => ({ ...here, runner });
S.settings = { switches: {}, options: {}, calendar: { names: false, brief: false } };
S.notesModel = null;
const press = (what) => answererDo(what);
"""
)


def test_writing_here_comes_first_and_who_is_given_the_transcript_second(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
const open = writeUpRow(7);
const kept = writeUpRow(7, { privateOnly: true });
const live = writeUpRow(null, { live: true });
S.notesModel = { provider: "local", server: "Ollama", model: "m", cloud: false };
return { open, kept, live, ready: writeUpRow(7) };
""",
    )
    here, others = result["open"].split("Or give the transcript to")
    assert here.count("btn pri") == 1 and ">Write notes on this Mac</button>" in here
    assert "btn" not in others and "Gives Anthropic the whole transcript" in others
    # A private meeting has the way that stays here, and no other.
    assert "Write notes on this Mac" in result["kept"] and "Claude" not in result["kept"]
    # Nothing to write yet while it records, and with a model here it is that one.
    assert "Write notes on this Mac" not in result["live"] + result["ready"]


def test_the_sheet_says_what_comes_how_big_how_long_and_what_to_expect(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
const opening = openNotesHere(7);
const looking = answererSheet.innerHTML;
await opening;
const first = answererSheet.innerHTML;
runner = { ...runner, state: "no_model" };
await lookNotesHere();
const second = answererSheet.innerHTML;
runner = { ...runner, state: "stopped", do: "", run: "ollama serve" };
await lookNotesHere();
return { looking, first, second, third: answererSheet.innerHTML };
""",
    )
    # The one button there is before it knows, so that the cursor goes on to the one that starts.
    assert result["looking"].count("<button") == 1 and 'data-do="close"' in result["looking"]
    first = result["first"]
    for said in (
        "Gemma 3 4B, from Google",
        "3.3 GB, downloaded once. About 5 minutes at 100\u00a0Mbit/s, 22 at 20\u00a0Mbit/s",
        "16 GB of memory",
        "summary, what was decided and who does what",
        "hasn’t been measured",
        "Nothing you said leaves it",
        ">Get Ollama</button>",
    ):
        assert said in first, said
    assert ">Download Gemma 3 4B</button>" in result["second"]
    # What only its owner can start is said, with no button that would do nothing.
    assert "ollama serve" in result["third"] and "btn pri" not in result["third"]


def test_one_press_does_the_rest_and_the_page_says_how_far_it_is(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
let model = null;
H.routes["/api/notes-model"] = () => ({ ok: true, model, templates: [] });
await openNotesHere(7);
await press("here-go");
const waiting = { sheet: answererSheet.innerHTML, row: writeUpRow(7), other: writeUpRow(8) };
here = { ...here, phase: "fetch", done: 1200000000, total: 3300000000, left: 170 };
await H.advance(1000);
const fetching = { sheet: answererSheet.innerHTML, row: writeUpRow(7) };
closeAnswerers();
here = { ...here, phase: "done", meetings: [] };
model = { provider: "local", server: "Ollama", model: "gemma3:4b-talkies", cloud: false };
await H.advance(1000);
return { waiting, fetching, sent: H.sent("/api/notes-here").map((r) => r.body),
  model: S.notesModel?.model };
""",
    )
    assert result["sent"] == [{"transcript_id": 7, "template": "general"}]
    assert "Install it from the page in your browser" in result["waiting"]["sheet"]
    assert "Waiting for Ollama to be installed" in result["waiting"]["row"]
    assert "Write notes on this Mac" in result["waiting"]["other"]  # another meeting's
    for shown in result["fetching"].values():
        assert "1.2 of 3.3 GB, about 3 min left" in shown and 'aria-valuenow="36"' in shown
    assert result["model"] == "gemma3:4b-talkies"  # found by itself, with the sheet closed


def test_keys_pressed_in_a_sheet_are_not_for_the_page_under_it(tmp_path: Path) -> None:
    """Escape in it left the meeting, and the sheet stayed."""

    result = run_page(
        tmp_path,
        SHEET
        + """
const goesOn = (el) => {
  let on = true;
  for (const each of el.listeners.keydown || []) {
    each({ key: "Escape", target: el, stopPropagation: () => { on = false; } });
  }
  return on;
};
return [goesOn(answererSheet), goesOn(callSheet)];
""",
    )
    assert result == [False, False]


def test_the_sheet_closed_gives_the_keyboard_to_what_took_its_buttons_place(
    tmp_path: Path,
) -> None:
    """The button that opened it is drawn again as the download's row, so nothing had the focus."""

    result = run_page(
        tmp_path,
        SHEET
        + """
const show = new H.El("button");
const find = nodes.page.querySelector.bind(nodes.page);
nodes.page.querySelector = (what) => (what === '[data-focus="notes-here"]' ? show : find(what));
const closedFrom = async (where) => {
  await openNotesHere(7);
  where.focus();
  closeAnswerers();
  return document.activeElement === show;
};
const field = new H.El("input");
return [await closedFrom(answererSheet), await closedFrom(document.body), await closedFrom(field)];
""",
    )
    assert result == [True, True, False]  # and where somebody already is, it stays


def test_the_sheet_opened_again_while_it_downloads_shows_the_download(tmp_path: Path) -> None:
    """After a reload the page only knows how far it is, not what runs the model."""

    shown = run_page(
        tmp_path,
        SHEET
        + """
here = { ...here, phase: "fetch", name: "Ollama", meetings: [7], done: 1200000000,
  total: 3300000000, left: 170 };
runner = { ...runner, state: "no_model" };
await loadNotesHere();
await openNotesHere();
return answererSheet.innerHTML;
""",
    )
    assert "1.2 of 3.3 GB, about 3 min left" in shown and 'data-do="here-stop"' in shown


def test_never_send_is_said_in_the_sheet_and_nothing_can_be_pressed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
here.never = true;
await openNotesHere(7);
const shut = answererSheet.innerHTML;
runner = { ...runner, state: "ready", do: "use", model: "mine" };
await lookNotesHere();
return { shut, ready: answererSheet.innerHTML };
""",
    )
    assert "“Never send anything” is on" in result["shut"]
    assert 'data-do="here-go"' not in result["shut"]
    # With a model here nothing has to leave, so nothing is in the way.
    assert ">Write the notes</button>" in result["ready"] and "Never" not in result["ready"]


OFFER = (
    SHEET
    + """
const keptThings = new Map();
window.localStorage = { getItem: (key) => keptThings.get(key) ?? null,
  setItem: (key, value) => keptThings.set(key, value) };
yearOffered = () => 0;
S.stats = { by_mode: { dictation: 400, meeting: 2 } };
S.recall = {};
"""
)


def test_the_calendar_is_offered_once_to_who_records_meetings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
const offered = homeRows();
const both = calendarLine();
S.stats.by_mode.meeting = 1;
const few = homeRows();
S.stats.by_mode.meeting = 9;
S.settings.calendar.names = true;
const on = homeRows();
S.settings.calendar.names = false;
await answererAction("calendar-offer", { dataset: { yes: "" } });
return { offered, both, few, on, after: homeRows() + calendarLine() };
""",
    )
    assert "See your next meeting here" in result["offered"] and "Not now" in result["offered"]
    assert "See your next meeting here" in result["both"]
    assert result["few"] == result["on"] == result["after"] == ""


def test_turning_the_calendar_on_shows_the_next_meeting_and_its_brief(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
let state = { ok: true, state: "off" };
const soon = (minutes) => new Date(Date.now() + minutes * 60000).toISOString();
const found = { ok: true, state: "ok", event: { title: "Pilot check-in", start: soon(95),
  end: soon(125), attendees: [{ name: "Priya Raman" }] }, brief: { headline: "1 earlier meeting",
  meetings: [{ id: 3, title: "Pilot review", created_at: soon(-9000), written: true }],
  actions: [{ text: "You: send the numbers" }], decisions: [{ text: "One more week" }] } };
H.routes["/api/next-call"] = () => state;
H.routes["/api/options"] = ({ body }) => {
  state = { ok: true, state: "permission" };
  return { ok: true, settings: { ...S.settings, calendar: { names: true, brief: true } } };
};
H.routes["/api/calendar/allow"] = () => ({ ok: true });
await openNextCall();
const off = callSheet.innerHTML;
await turnCalendarOn();
const asks = callSheet.innerHTML;
state = found;
await H.advance(2000);
return { off, asks, on: callSheet.innerHTML,
  sent: H.sent("/api/options").map((r) => r.body.key),
  allowed: H.sent("/api/calendar/allow").length };
""",
    )
    assert "Your next meeting on Home" in result["off"] and "macOS asks you once" in result["off"]
    assert result["sent"] == ["calendar_names", "meeting_brief"] and result["allowed"] == 1
    assert "Choose Allow Full Access" in result["asks"]
    for said in (
        "Pilot check-in in 1 h 35 min",
        "Priya Raman",
        "send the numbers",
        "One more week",
    ):
        assert said in result["on"], said


def test_links_in_the_sheets_lead_somewhere(tmp_path: Path) -> None:
    """They closed the sheet and did nothing: only the page itself was listened to."""

    result = run_page(
        tmp_path,
        OFFER
        + """
const follow = async (sheet, dataset) => {
  sheet.open = true;
  const link = { dataset, closest: (what) => {
    const asked = what.includes("page-link") && dataset.pageLink;
    return asked || (what.includes("data-do") && dataset.do) ? link : null;
  } };
  for (const each of sheet.listeners.click) await each({ target: link });
  return [sheet.open, window.location.hash, S.set.land];
};
const never = await follow(answererSheet,
  { pageLink: "settings", setting: "never_send", do: "close" });
go("home");
const address = await follow(callSheet, { pageLink: "settings", setting: "calendar_source" });
return { never, address };
""",
    )
    assert result["never"] == [False, "#settings", "never_send"]
    assert result["address"] == [False, "#settings", "calendar_source"]


def test_the_keyboard_is_not_lost_when_the_offer_that_opened_the_sheet_is_gone(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
H.routes["/api/next-call"] = () => ({ ok: true, state: "ok", event: null });
const first = new H.El("button");
nodes.page.querySelector = (what) => (what === ".todo.fix button" ? first : null);
await openNextCall();
callSheet.focus();
callSheet.close();
const stays = document.activeElement === first;
// A link in it leads to another page, which has the focus from there.
await openNextCall();
callSheet.focus();
const link = { dataset: { pageLink: "settings" },
  closest: (what) => (what.includes("data-page-link") ? link : null) };
for (const each of callSheet.listeners.click) each({ target: link });
return [stays, callSheet.open, document.activeElement === first];
""",
    )
    assert result == [True, False, False]


@pytest.mark.parametrize(
    "typed", ["next call", "next meeting", "calendar", "brief", "prepare", "agenda"]
)
def test_the_next_call_is_found_in_peoples_own_words(tmp_path: Path, typed: str) -> None:
    names = run_page(tmp_path, OFFER + f"return rowsNow({typed!r}).map((row) => row.name);")
    assert "Show the next meeting in your calendar" in names[:2], names[:6]


def test_a_recent_calls_follow_up_survives_opening_until_done_or_put_away(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
keepChoice(CALENDAR_OFFER, "no");
const call = (more) => ({ meeting_id: 7, title: "Zoom call", unnamed: 2, written: false,
  ended_at: new Date(Date.now() - 12 * 60000).toISOString(), ...more });
const shown = (more) => { S.recall = { ended: [call(more)] }; return homeCall(); };
const names = shown({ written: true });
const notes = shown({ unnamed: 0 });
const unnamedNotes = shown({});
const read = shown({ unnamed: 0, written: true });
const old = shown({ unnamed: 0, written: true, stale: true });
const item = { meeting_id: 7, text: "Send it", title: "Zoom call", created_at: call({}).ended_at };
const lines = [saidIn(item), saidIn({ ...item, stale: true })];
S.recall = { ended: [call({}), call({ meeting_id: 6, title: "Stand-up" })] };
callOpened(7);
const opened = homeCall();
await homeAction("home-call-dismiss", { dataset: { id: "7" } });
const next = homeCall();
callOpened(6);
const unfinished = homeCall();
S.recall.ended[1].written = true;
return { names, notes, unnamedNotes, read, old, lines, opened, next, unfinished,
  none: homeCall(), dismissed: keptChoice(CALLS_DISMISSED, []) };
""",
    )
    assert "Ended 12 min ago. 2 voices have no name yet." in result["names"]
    assert ">Name the voices</button>" in result["names"]
    assert ">Write notes</button>" in result["notes"] and ">Read them</button>" in result["read"]
    assert ">Write notes</button>" in result["unnamedNotes"]
    assert ">Name the voices</button>" not in result["unnamedNotes"]
    # A name corrected since: its notes are there, and its to-dos stay and say they are older.
    assert (
        "from before your last change" in result["old"]
        and ">Review notes</button>" in result["old"]
    )
    assert "out of date" not in result["lines"][0]
    assert result["lines"][1] == f"{result['lines'][0]}, notes out of date"
    for row in (result["names"], result["notes"], result["read"], result["old"]):
        assert row.count('class="row home-row"') == 1 and "btn pri" not in row
    assert "Stand-up" in result["next"] and "Zoom call" not in result["next"]
    assert "Zoom call" in result["opened"] and "Stand-up" in result["unfinished"]
    assert result["dismissed"] == [7]
    assert result["none"] == ""


def test_unfinished_call_leads_home_once_and_dismissal_preserves_the_meeting(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
keepChoice(CALENDAR_OFFER, "no");
S.recall = { ended: [{ meeting_id: 7, title: "Zoom <call>", written: false, unnamed: 2,
  ended_at: new Date().toISOString() }] };
S.stats = { by_mode: { meeting: 1 } };
const top = homeTop(), rows = homeRows();
await homeAction("home-call-dismiss", { dataset: { id: "7" } });
return { top, rows, remaining: S.recall.ended.length, after: homeTop() };
""",
    )
    assert "Finish your meeting notes" in result["top"]
    assert "Zoom &lt;call&gt;" in result["top"] and ">Write notes</button>" in result["top"]
    assert "Zoom" not in result["rows"]
    assert result["remaining"] == 1 and "Your recordings are here" in result["after"]


def test_putting_a_call_away_works_when_local_storage_is_blocked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OFFER
        + """
keepChoice(CALENDAR_OFFER, "no");
const recent = { meeting_id: 7, written: false, ended_at: new Date().toISOString() };
S.recall = { ended: [recent] };
window.localStorage.setItem = () => { throw new Error("Storage disabled"); };
dismissCall(7);
const first = callJustEnded() ?? null;
// A poll gives the same unfinished meeting back, without reviving the dismissed offer.
S.recall = { ended: [{ ...recent }] };
return { first, afterReload: callJustEnded() ?? null };
""",
    )
    assert result == {"first": None, "afterReload": None}
