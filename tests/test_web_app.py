"""The window's page (web/js) run in node with a small stand-in for the browser.

tests/web_harness.js loads the page's scripts and runs a scenario against them; see there for
what is modelled.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from talkies import dashboard

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("web_harness.js")

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def run_page(tmp_path: Path, scenario: str, search: str = "", hash: str = "") -> object:
    script = tmp_path / "scenario.js"
    script.write_text(scenario)
    done = subprocess.run(
        [str(NODE), str(HARNESS), str(dashboard.WEB_ROOT / "index.html"), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "HARNESS_SEARCH": search, "HARNESS_HASH": hash},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# A meeting row as /api/history returns it; created now, so Meetings shows it as the last one.
MEETING = """
const meeting = (id, extra = {}) => ({
  id, mode: "meeting", status: "saved", text: `meeting ${id}`, words: 2, duration_seconds: 60,
  created_at: new Date(Date.now() - (100 - id) * 1000).toISOString(), metadata: {}, ...extra,
});
const live = (started_at, extra = {}) =>
  ({ ok: true, active: true, started_at, notes: "", segments: [], ...extra });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const type = (value) => {
  const box = notesBox();
  if (box) box.value = value;
  return onInput({ target: { dataset: { input: "mtg-notes" }, value } });
};
const notesBox = () => nodes.page.querySelector('[data-input="mtg-notes"]');
"""


def test_make_private_targets_the_meeting_now_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
let meetings = [meeting(1)];
let count = 1;
H.routes["/api/stats"] = () => ({ ok: true, stats: { count } });
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
await poll();
S.further = 1; // what can be asked about the last one, unfolded
go("meetings");
await H.advance(0);
const before = nodes.page.innerHTML.match(/data-action="private"[^>]*data-id="(\\d+)"/)[1];
// Another meeting starts and ends while the page sits in the background.
meetings = [meeting(2), meeting(1)];
count = 2;
S.further = 2;
await poll();
const after = nodes.page.innerHTML.match(/data-action="private"[^>]*data-id="(\\d+)"/)[1];
return { before, after };
""",
    )
    assert result == {"before": "1", "after": "2"}


def test_stop_from_an_untouched_window_keeps_the_saved_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A", { notes: "typed in the other window" });
go("meetings");
await H.advance(0);
await click({ action: "mtg-stop" });
await H.advance(1000);
return H.requests.filter((r) => r.method === "POST").map((r) => r.path);
""",
    )
    assert result == ["/api/meeting/stop"]


def test_stop_saves_the_last_keystrokes_for_their_own_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A");
go("meetings");
await H.advance(0);
type("- ship friday");
await click({ action: "mtg-stop" });
await H.advance(1000);
return H.requests.filter((r) => r.method === "POST").map((r) => [r.path, r.body]);
""",
    )
    assert result == [
        ["/api/meeting/notes", {"text": "- ship friday", "started_at": "A"}],
        ["/api/meeting/stop", {}],
    ]


def test_a_window_left_on_one_meeting_does_not_write_into_the_next(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
let now = live("A", { private: true, notes: "private A" });
H.routes["/api/live"] = () => now;
go("meetings");
await H.advance(0);
const shownA = notesBox().value;
// A stops and B starts between polls; the page still shows A's notes when the user types.
now = live("B", { private: false });
type("private A, more");
await H.advance(700);
// How long ago it was typed is left out: on a busy computer that is a tenth of a second.
const sent = H.sent("/api/meeting/notes").map(({ body: { ago, ...body } }) => body);
await loadLive();
updateMeetings();
return { shownA, sent, shownB: notesBox().value };
""",
    )
    assert result["shownA"] == "private A"
    # The notes name their meeting, so the service can refuse them for B (test_service).
    assert result["sent"] == [{"text": "private A, more", "started_at": "A"}]
    assert result["shownB"] == ""


def test_make_private_while_typing_keeps_the_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const server = live("A", { private: false, notes: "agenda" });
H.routes["/api/live"] = () => ({ ...server });
H.routes["/api/meeting/notes"] = ({ body }) => {
  server.notes = body.text;
  return { ok: true };
};
H.routes["/api/meeting/private"] = ({ body }) => {
  server.private = body.private;
  return { ok: true };
};
go("meetings");
await H.advance(0);
type("agenda\\n- we decided X");
await click({ action: "private", on: "" });
const shown = notesBox().value;
await H.advance(1000);
type(`${notesBox().value}\\n- next`);
await H.advance(1000);
return { shown, saved: server.notes, private: server.private };
""",
    )
    assert result == {
        "shown": "agenda\n- we decided X",
        "saved": "agenda\n- we decided X\n- next",
        "private": True,
    }


def test_an_update_waits_for_an_unfinished_snippet(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
go("dictionary");
await H.advance(0);
let build = "b2";
H.routes["/api/health"] = () => ({ ok: true, service: {}, build });
// The expansion is typed and the focus has moved on to the Add Snippet button.
nodes.page.fields = [{ value: "https://cal.com/me", defaultValue: "" }];
document.activeElement = new H.El("button");
await loadHealth();
const whileTyped = H.reloads;
nodes.page.fields = [{ value: "", defaultValue: "" }];
await loadHealth();
return { whileTyped, after: H.reloads };
""",
    )
    assert result == {"whileTyped": 0, "after": 1}


def test_opening_an_older_meeting_shows_that_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const newest = Array.from({ length: 40 }, (_, i) => meeting(100 - i, { mode: "dictation" }));
H.routes["/api/history"] = () => ({ ok: true, items: [...newest], has_more: true });
H.routes["/api/transcripts/30"] = () => ({ ok: true, item: meeting(30) });
S.hist.items = [...newest];
S.hist.loaded = true;
S.hist.stale = true; // a dictation arrived while History was closed
await openItem(30);
await H.advance(0);
return { page: S.page, shown: shownItem()?.id,
  listed: S.hist.items.some((item) => item.id === 30) };
""",
    )
    # A meeting has a page of its own; History's list is left as it was.
    assert result == {"page": "meeting", "shown": 30, "listed": False}


def test_the_harness_sees_the_page_render(tmp_path: Path) -> None:
    # Guards the stand-in itself: a page that never rendered would pass the tests above vacuously.
    result = run_page(tmp_path, 'go("meetings"); await H.advance(0); return nodes.page.innerHTML;')
    assert re.search(r'data-action="mtg-start"', str(result)) is None  # in a region, not the page
    assert 'data-region="mtg-acts"' in str(result)


def test_the_native_window_can_ask_about_unsaved_notes(tmp_path: Path) -> None:
    # window.swift asks hasUnsavedWork() before it lets the installer quit it.
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A");
go("meetings");
await H.advance(0);
const before = hasUnsavedWork();
type("- call back");
const typing = hasUnsavedWork();
await H.advance(1000);
return [before, typing, hasUnsavedWork()];
""",
    )
    assert result == [False, True, False]


# Settings' Background select (design system v2): Rich by default, Subtle and Off in the config.
SETTINGS = """
const settings = (background) => ({ replacements: [], snippets: [], background });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings("rich") });
const pick = (value) => onChange({ target: { dataset: { input: "background" }, value } });
"""


def test_the_background_setting_is_saved_and_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
H.routes["/api/appearance"] = ({ body }) => ({ ok: true, settings: settings(body.background) });
go("settings");
await H.advance(0);
const first = document.documentElement.dataset.grad;
const offered = nodes.page.innerHTML.includes('data-input="background"');
pick("off");
const atOnce = document.documentElement.dataset.grad;
await H.advance(0);
return { first, offered, atOnce, after: document.documentElement.dataset.grad,
  sent: H.sent("/api/appearance").map((request) => request.body) };
""",
    )
    assert result == {
        "first": "rich",
        "offered": True,
        "atOnce": "off",
        "after": "off",
        "sent": [{"background": "off"}],
    }


def test_a_background_the_service_refuses_goes_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
H.routes["/api/appearance"] = () => ({ ok: false, error: "No config file" });
go("settings");
await H.advance(0);
const select = { dataset: { input: "background" }, value: "subtle" };
onChange({ target: select });
await H.advance(0);
return { grad: document.documentElement.dataset.grad, select: select.value };
""",
    )
    assert result == {"grad": "rich", "select": "rich"}


def test_an_unknown_background_reads_as_rich(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () =>
  ({ ok: true, settings: { replacements: [], snippets: [], background: "neon" } });
go("settings");
await H.advance(0);
return document.documentElement.dataset.grad;
""",
    )
    assert result == "rich"


def test_the_native_window_hears_the_title_tools_and_background(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
H.routes["/api/appearance"] = ({ body }) => ({ ok: true, settings: settings(body.background) });
go("history");
await H.advance(0);
const history = H.posted.at(-1);
go("settings");
await H.advance(0);
pick("subtle");
await H.advance(0);
const shown = H.posted.at(-1);
return { shell: document.documentElement.dataset.shell,
  history: { page: history.page, title: history.title, kind: history.tools.kind,
             action: history.tools.action, filter: history.tools.filter.action },
  settings: { page: shown.page, title: shown.title, kind: shown.tools.kind || "",
              gradient: shown.gradient } };
""",
        search="?shell=native",
    )
    assert result == {
        "shell": "native",
        "history": {
            "page": "history",
            "title": "History",
            "kind": "search",
            "action": "hist-query",
            "filter": "hist-filter",
        },
        "settings": {"page": "settings", "title": "Settings", "kind": "", "gradient": "subtle"},
    }


def test_the_native_toolbar_drives_the_page(tmp_path: Path) -> None:
    # window.swift calls talkiesTool(action, value) for its search field, filter and range.
    result = run_page(
        tmp_path,
        """
const at = (hours) => new Date(Date.now() - hours * 3600 * 1000).toISOString();
const said = (id, text) =>
  ({ id, mode: "dictation", status: "saved", text, created_at: at(id), metadata: {} });
const items = [said(1, "ship the hotfix"), said(2, "lunch at noon")];
H.routes["/api/history"] = ({ query }) => {
  const q = (query.get("query") || "").toLowerCase();
  return { ok: true, items: items.filter((item) => item.text.includes(q)) };
};
go("history");
await H.advance(0);
talkiesTool("hist-query", "hotfix");
await H.advance(1000);
const searched = { query: S.hist.query, ids: S.hist.items.map((item) => item.id) };
go("home");
await H.advance(0);
const home = toolSpec();
go("insights");
await H.advance(0);
talkiesTool("insight-range", "7");
await H.advance(0);
return { searched, home, days: S.insightDays, tools: toolSpec().value };
""",
        search="?shell=native",
    )
    assert result["searched"] == {"query": "hotfix", "ids": [1]}
    assert result["home"] is None  # Home leads with what to do; the numbers are Insights'
    assert result["days"] == 7 and str(result["tools"]) == "7"


def test_the_native_shells_hear_counts_status_and_toasts(tmp_path: Path) -> None:
    # For gnome_window.py as for window.swift: a count only of what needs the user (recordings
    # that weren't written and can be tried again), never of how many there are; the status
    # without a middle-dot meta string, toasts posted instead of drawn, and on GNOME no toolbar
    # controls (the GNOME pages keep them in the page).
    result = run_page(
        tmp_path,
        """
H.routes["/api/stats"] = () => ({ ok: true, stats: { count: 1900, to_retry: 2,
  by_status: { failed: 9 }, by_mode: { dictation: 1880, note: 6, meeting: 14 } } });
H.routes["/api/hotkey"] = () => ({ ok: true, hotkey: { binding: "Control_R" } });
await refreshAll();
go("history");
await H.advance(0);
const last = H.posted.at(-1);
showToast("Copied");
return { skin: document.documentElement.dataset.skin, counts: last.counts,
  status: last.status.detail, tools: last.tools, toast: H.posted.at(-1).toast,
  drawn: nodes.toast.textContent };
""",
        search="?shell=native&skin=gnome",
    )
    assert result == {
        "skin": "gnome",
        "counts": {"history": "2"},
        "status": "Hold Right Ctrl to dictate",
        "tools": {},
        "toast": {"text": "Copied", "tone": "ok"},
        "drawn": "",
    }


def test_a_detail_page_asks_the_shell_for_back(tmp_path: Path) -> None:
    # A meeting is its own page, one of Meetings in the sidebar; the shell shows Back
    # (back: true) and calls goBack(), which returns to where it was opened.
    result = run_page(
        tmp_path,
        MEETING
        + """
H.narrow = true;
const item = meeting(7);
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item });
go("meetings");
await H.advance(0);
await openItem(7);
await H.advance(0);
const opened = H.posted.at(-1);
const went = goBack();
await H.advance(0);
return { opened: { page: opened.page, back: opened.back }, went, page: S.page,
  back: H.posted.at(-1).back, again: goBack() };
""",
        search="?shell=native",
    )
    assert result == {
        "opened": {"page": "meetings", "back": True},
        "went": True,
        "page": "meetings",
        "back": False,
        "again": False,
    }


# A History item being corrected: the textarea is rebuilt from the page's state on each redraw,
# so what is typed lives in that state, keyed by the transcript.
CORRECTING = """
const item = { id: 7, mode: "dictation", status: "pasted", text: "heard text", words: 2,
  created_at: new Date().toISOString(), metadata: {} };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const typeDraft = (value) => {
  const box = nodes.page.querySelector('[data-input="draft"]');
  if (box) box.value = value;
  onInput({ target: { dataset: { input: "draft" }, value } });
};
const drawn = () => region("detail").innerHTML;
go("history");
await H.advance(0);
S.sel = 7;
"""


def test_a_correction_survives_resizing_across_the_narrow_width(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        CORRECTING
        + """
await click({ action: "edit" });
typeDraft("written text");
H.resize(true);
const narrowed = drawn();
H.resize(false);
const widened = drawn();
await click({ action: "edit-cancel" });
await click({ action: "edit" });
return { narrowed: narrowed.includes("written text"), widened: widened.includes("written text"),
  fresh: drawn().includes("heard text") && !drawn().includes("written text") };
""",
    )
    assert result == {"narrowed": True, "widened": True, "fresh": True}


def test_a_correction_left_unsaved_is_there_to_go_on_with(tmp_path: Path) -> None:
    """Back, a page's key (⌘1, ⌘N, one chosen in ⌘K) or another item: the words typed so far were
    gone without a word. They are kept until they are saved or cancelled."""

    result = run_page(
        tmp_path,
        CORRECTING
        + """
const field = () => nodes.page.querySelector('[data-input="draft"]')?.value ?? null;
const toast = () => H.posted.filter((one) => one.toast).at(-1)?.toast.text || "";
const out = {};
H.narrow = true;
await click({ action: "select", id: "7" });
await click({ action: "edit" });
typeDraft("written text");
out.back = [goBack(), S.editing, S.reading, toast(), hasUnsavedWork()];
H.narrow = false;
await click({ action: "select", id: "7" });
out.said = drawn().includes("it isn’t saved");
await click({ action: "edit" });
out.again = field();
go("settings");
await H.advance(0);
go("history");
await H.advance(0);
S.sel = 7;
await click({ action: "edit" });
out.afterPage = field();
await click({ action: "edit-cancel" });
out.cancelled = [hasUnsavedWork(), drawn().includes("it isn’t saved")];
await click({ action: "edit" });
out.fresh = field();
// Typed back to what it was: nothing to keep.
typeDraft("written");
typeDraft("heard text");
out.same = [S.drafts.size, goBack()];
return out;
""",
        search="?shell=native",
    )
    assert result == {
        "back": [True, False, False, "Your correction is kept until you go on with it", True],
        "said": True,
        "again": "written text",
        "afterPage": "written text",
        "cancelled": [False, False],
        "fresh": "heard text",
        "same": [0, False],
    }


def test_the_keys_belong_to_the_sheet_over_the_list(tmp_path: Path) -> None:
    """Backspace with the sheet of shortcuts open discarded the dictation behind it."""

    result = run_page(
        tmp_path,
        CORRECTING
        + """
const press = (key) => {
  const target = { closest: () => null, matches: () => false, dataset: {} };
  return itemKey({ key, target, preventDefault() {} });
};
await click({ action: "select", id: "7" });
SHEET.show();
const under = press("Backspace");
await H.advance(0);
const sent = H.requests.filter((one) => one.path.includes("/status")).length;
SHEET.close();
return { under, sent, open: SHEET.isOpen() };
""",
    )
    assert result == {"under": False, "sent": 0, "open": False}


def test_keys_and_apps_are_named_as_people_know_them(tmp_path: Path) -> None:
    # Linux laptops send the Copilot key as Super + Shift + a spare XF86 keysym; Talkies' own
    # window reports its app id as its class.
    result = run_page(
        tmp_path,
        """
return {
  copilot: describeBinding("Super_L+Shift_L+XF86TouchpadOff"),
  f23: describeBinding("Shift_L+Super_L+F23"),
  plain: describeBinding("Control_R"),
  xf86: describeBinding("XF86Tools"),
  app: appName({ mode: "dictation", app_name: "dev.talkies.Window" }),
  other: appName({ mode: "dictation", app_name: "Slack" }),
};
""",
        search="?skin=gnome",
    )
    assert result == {
        "copilot": "the Copilot key",
        "f23": "the Copilot key",
        "plain": "Right Ctrl",
        "xf86": "Tools",
        "app": "Talkies",
        "other": "Slack",
    }


def test_the_month_chart_dates_a_day_a_week_and_names_every_bar(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const bars = [];
for (let i = 0; i < 30; i += 1) {
  const d = new Date(2026, 10, 8 + i);  // 8 November to 7 December
  bars.push({ from: isoDay(d), to: isoDay(d), words: i * 10, dictations: i ? 1 : 0, notes: 0 });
}
S.insights.set(30, { bars });
S.insightDays = 30;
const html = wordsChart({ bars });
const under = html.split('class="ch-x"')[1];
return {
  bars: (html.match(/data-bar=/g) || []).length,
  dates: [...under.matchAll(/<span>([^<]+)<\\/span>/g)].map((m) => m[1].replace(/\\D/g, "")),
  first: /aria-label="[^"]*8[^"]*: nothing said"/.test(html),
  last: /aria-label="[^"]*7[^"]*: 290 words in 1 dictation"/.test(html),
  steps: axisSteps(290),
};
""",
    )
    assert result["bars"] == 30
    assert result["dates"] == ["8", "15", "22", "29", "6"]
    assert result["first"] and result["last"]
    assert result["steps"] == [0, 100, 200, 300]


# A voice note as /api/history?mode=note returns it.
NOTE = """
const note = (id, text) => ({
  id, mode: "note", status: "saved", text, words: 2, duration_seconds: 9,
  note_path: "/Users/me/.local/share/talkies/notes/n.md",
  created_at: new Date(Date.now() - (100 - id) * 1000).toISOString(), metadata: {},
});
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
"""


def test_the_voice_notes_page_records_a_note_and_shows_it_when_saved(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTE
        + """
let notes = [note(1, "buy milk")];
let health = { state: "idle" };
H.routes["/api/health"] = () => ({ ok: true, service: health, build: "b1" });
H.routes["/api/history"] = () => ({ ok: true, items: notes });
go("notes");
await H.advance(0);
const idle = region("list").innerHTML;
// The service records the note once the button asks it to.
H.routes["/api/note/start"] = () => {
  const started_at = new Date(Date.now() - 65000).toISOString();
  health = { state: "recording", mode: "note", started_at };
  return { ok: true, state: "recording", mode: "note" };
};
await click({ action: "note-start" });
await H.advance(0);
const recording = region("list").innerHTML;
// Stop waits for the transcript; the saved note comes back at the top.
H.routes["/api/note/stop"] = () => {
  health = { state: "idle" };
  notes = [note(2, "call the bank"), ...notes];
  return { ok: true, state: "idle", mode: "note" };
};
await click({ action: "note-stop" });
await H.advance(0);
const saved = region("list").innerHTML;
return {
  idle, recording, saved, toast: nodes.toast.textContent,
  posts: H.requests.filter((r) => r.method === "POST").map((r) => r.path),
};
""",
    )
    idle, recording, saved = result["idle"], result["recording"], result["saved"]
    assert 'data-action="note-start"' in idle and "Record a voice note" in idle
    # The keys, as keycaps, in place of "Record one from the Talkies menu bar".
    assert "<kbd>fn</kbd><kbd>N</kbd>" in idle and "menu bar" not in idle
    assert "never pasted" in idle
    assert 'data-action="note-stop"' in recording and "Stop and save" in recording
    assert ">1:05<" in recording and 'data-action="note-start"' not in recording
    assert result["posts"] == ["/api/note/start", "/api/note/stop"]
    assert result["toast"] == "Note saved"
    assert 'data-action="note-start"' in saved
    assert saved.index("call the bank") < saved.index("buy milk")


def test_a_note_saved_from_the_keys_shows_saving_then_the_note(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTE
        + """
let notes = [];
let count = 0;
let health = { state: "recording", mode: "note", started_at: new Date().toISOString() };
H.routes["/api/health"] = () => ({ ok: true, service: health, build: "b1" });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count, by_status: {} } });
H.routes["/api/history"] = () => ({ ok: true, items: notes });
await poll();
go("notes");
await H.advance(0);
const empty = region("list").innerHTML;
health = { state: "idle", busy: true };  // fn pressed: the note is being transcribed
await poll();
const saving = region("list").innerHTML;
health = { state: "idle", busy: false };
notes = [note(1, "remember the keys")];
count = 1;
await poll();
await H.advance(0);
return { empty, saving, saved: region("list").innerHTML };
""",
    )
    assert "Stop and save" in result["empty"]
    assert "Saving…" in result["saving"] and "disabled" in result["saving"]
    assert "remember the keys" in result["saved"]
    assert "Record a voice note" in result["saved"]


def test_the_page_refuses_a_note_while_another_recording_runs(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTE
        + """
H.routes["/api/health"] = () => ({ ok: true, service: { state: "recording", mode: "meeting" } });
await poll();
go("notes");
await H.advance(0);
return region("list").innerHTML;
""",
    )
    assert re.search(r'data-action="note-start" disabled', str(result))


def test_the_note_keys_are_shown_on_linux_and_where_they_are_listed(tmp_path: Path) -> None:
    scenario = """
H.routes["/api/setup"] = () => ({ ok: true, state: "done", steps: [], access: [] });
go("notes");
await H.advance(0);
const notes = region("list").innerHTML;
go("shortcuts");
await H.advance(0);
const shortcuts = nodes.page.querySelector('[data-region="keys"]').innerHTML;
go("home");
await H.advance(0);
return { notes, shortcuts, home: region("home-acts").innerHTML };
"""
    linux = run_page(tmp_path, scenario, search="?skin=gnome")
    assert "<kbd>Ctrl</kbd><kbd>Super</kbd><kbd>N</kbd>" in linux["notes"]
    assert "<code>talkies note</code>" in linux["notes"]
    assert "Voice note" in linux["shortcuts"]
    assert "<kbd>Ctrl</kbd><kbd>Super</kbd><kbd>N</kbd>" in linux["shortcuts"]
    mac = run_page(tmp_path, scenario)
    assert "<kbd>fn</kbd><kbd>N</kbd>" in mac["shortcuts"]
    assert "fn saves it" in mac["shortcuts"]
    # Beside Home's button for one.
    assert "Record a voice note" in mac["home"] and "<kbd>fn</kbd><kbd>N</kbd>" in mac["home"]
    assert "<kbd>Ctrl</kbd><kbd>Super</kbd><kbd>N</kbd>" in linux["home"]


def test_the_note_keys_follow_the_setting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.hotkey = { binding: "Alt_R", note_key: "j" };
const moved = caps(noteKeys());
S.hotkey = { binding: "Fn", note_key: "" };
go("notes");
await H.advance(0);
return { moved, off: region("list").innerHTML };
""",
    )
    assert result["moved"] == "<kbd>right ⌥</kbd><kbd>J</kbd>"
    assert "menu bar" in result["off"] and "<kbd>" not in result["off"]


# --- the speech model on Home, once setup is over (test_web_setup.py has setup's own step) --------

MODEL = """
let service = { state: "idle", model_ready: false, model_needed: "parakeet-tdt-0.6b-v3",
  model_size: 2508532829, model_download: null };
H.routes["/api/health"] = () => ({ ok: true, service, build: "b1" });
H.routes["/api/setup"] = () => ({ ok: true, state: "done", steps: [], access: [] });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const step = () => {
  const html = region("home-fix").innerHTML;
  const at = html.indexOf('data-region="model-step"');
  return at < 0 ? "" : html.slice(at, html.indexOf("</div>", at));
};
"""


def test_home_offers_the_speech_model_first_with_its_size(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
await refreshAll();
await H.advance(0);
const html = nodes.page.innerHTML;
return {
  step: step(),
  first: html.indexOf("home-fix") < html.indexOf("home-memory"),
  status: S.status,
};
""",
    )
    assert "Download the speech model" in result["step"]
    assert "Parakeet v3, 2.5 GB. It stays on this Mac" in result["step"]
    assert 'data-action="model-download"' in result["step"] and ">Download<" in result["step"]
    assert result["first"]  # above both lists: nothing is transcribed without it
    assert result["status"] == {
        "state": "busy",
        "title": "Almost ready",
        "detail": "Download the speech model",
    }


def test_download_shows_progress_in_megabytes_and_percent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
H.routes["/api/model/download"] = () => {
  service = { ...service, model_download: { state: "downloading", model: "parakeet-tdt-0.6b-v3",
    done: 0, total: 2471596080, percent: 0, file: "model.safetensors", error: null } };
  return { ok: true, started: true, ...service };
};
await refreshAll();
await H.advance(0);
await click({ action: "model-download" });
const started = step();
service = {
  ...service, model_download: { ...service.model_download, done: 1235798040, percent: 50 },
};
await loadHealth();
return { posted: H.sent("/api/model/download").length, started, half: step(), status: S.status };
""",
    )
    assert result["posted"] == 1
    assert "0 of 2,472 MB, 0%" in result["started"]
    assert "1,236 of 2,472 MB, 50%" in result["half"]
    assert 'role="progressbar"' in result["half"] and 'aria-valuenow="50"' in result["half"]
    assert "width:50%" in result["half"]
    assert 'data-action="model-download"' not in result["half"]  # no second download
    assert result["status"]["title"] == "Downloading the speech model"
    assert result["status"]["detail"] == "50%"


def test_a_failed_download_shows_why_and_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
const why = "Couldn’t reach the model hub. Check the internet connection and try again";
service = { ...service, model_download: { state: "failed", done: 10, total: 2471596080,
  percent: 0, error: why } };
await refreshAll();
await H.advance(0);
const failed = step();
await click({ action: "model-download" });
return { failed, posted: H.sent("/api/model/download").length };
""",
    )
    assert (
        "Couldn’t download it. Couldn’t reach the model hub. Check the internet connection "
        "and try again." in result["failed"]
    )
    assert 'class="s err"' in result["failed"]
    assert ">Try again<" in result["failed"]
    assert result["posted"] == 1


def test_the_step_goes_once_the_model_is_ready(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
await refreshAll();
await H.advance(0);
service = { ...service, model_ready: true, model_download: { state: "done", done: 2471596080,
  total: 2471596080, percent: 100, model: "parakeet-tdt-0.6b-v3" } };
const before = step() !== "";
await loadHealth();
return { before, step: step(), status: S.status.title };
""",
    )
    # The model is available. This profile skipped the live dictation checks.
    assert result == {"before": True, "step": "", "status": "Running"}


def test_a_better_model_is_offered_while_v2_dictates(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
// An optional model upgrade leaves a previously verified setup ready.
H.routes["/api/setup"] = () => ({ ok: true, state: "done", access: [],
  steps: ["microphone", "key", "try", "elsewhere", "paste-verified"] });
service = { ...service, model_ready: true, model: "parakeet-tdt-0.6b-v2",
  model_upgrade: "parakeet-tdt-0.6b-v3" };
await refreshAll();
await H.advance(0);
const offered = step();
const status = S.status.title;
service = { ...service, model_upgrade: null };
await loadHealth();
return { offered, status, after: step() };
""",
    )
    assert "Download the better speech model" in result["offered"]
    assert (
        "Parakeet v3, 2.5 GB: fewer mistakes than Parakeet v2, which you dictate with until "
        "it’s here." in result["offered"]
    )
    assert ">Download<" in result["offered"] and 'class="tick"' in result["offered"]
    assert result["status"] == "Ready"  # dictation works meanwhile
    assert result["after"] == ""


def test_an_older_service_shows_no_model_step(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODEL
        + """
service = { state: "idle" };
await refreshAll();
await H.advance(0);
return step();
""",
    )
    assert result == ""


def test_the_page_takes_the_key_from_the_fragment_and_sends_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
        await sendJson("/api/options", "POST", { key: "paste", value: true });
        return {
          stored: H.storage.get("talkies.key"),
          address: H.replaced,
          hash: window.location.hash,
          page: S.page,
          keyed: H.requests.every((r) => r.headers["X-Talkies-Token"] === "abc_DEF-123"),
          count: H.requests.length,
        };
        """,
        search="?shell=native",
        hash="#t=abc_DEF-123&page=history",
    )
    assert result["stored"] == "abc_DEF-123"
    # Taken out of the address at once: only the page is left in the fragment.
    assert result["address"] == "/?shell=native#history" and "abc" not in result["address"]
    assert result["hash"] == "#history" and result["page"] == "history"
    assert result["keyed"] is True and result["count"] > 3


def test_a_refused_key_asks_the_window_to_load_the_page_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
        H.routes["/api/stats"] = () => ({ ok: false, error: "out of date", auth: "wrong" });
        H.statuses["/api/stats"] = 403;
        await getJson("/api/stats").catch(() => {});
        await getJson("/api/stats").catch(() => {});  // within 15 s: asked once
        return H.posted.filter((message) => message.reload === true).length;
        """,
        search="?shell=native",
        hash="#t=old-key",
    )
    assert result == 1


def test_a_new_key_in_a_later_fragment_is_taken_and_used(tmp_path: Path) -> None:
    # Seen on Linux: after a restart the window loaded the same address with only #t= changed,
    # which WebKit treats as a move within the page; the page kept the old key for good.
    result = run_page(
        tmp_path,
        """
        await H.advance(0);
        window.location.hash = "#t=new-key&page=meetings";
        await H.advance(0);
        await H.advance(0);
        const keys = H.requests.map((r) => r.headers?.["X-Talkies-Token"]).filter(Boolean);
        return { last: keys.at(-1), page: S.page, hash: window.location.hash,
          stored: window.sessionStorage.getItem("talkies.key") };
        """,
        search="?shell=native",
        hash="#t=old-key",
    )
    assert result == {
        "last": "new-key",
        "page": "meetings",
        "hash": "#meetings",
        "stored": "new-key",
    }


# Settings' "Write meeting notes with": this computer, or a subscription CLI that is installed.
NOTES_PROVIDERS = """
const CONSENT = "Meeting transcripts, and the notes you typed in them, are sent to Anthropic "
  + "(Claude) when you write up notes.";
const choices = [
  { id: "local", label: "A model on this computer" },
  { id: "claude-cli", name: "Claude Code", label: "Claude Code, on your Claude plan",
    consent: CONSENT, installed: true },
];
let current = "local";
const settings = () => ({ replacements: [], snippets: [], background: "rich",
  notes_provider: current, notes_providers: choices });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
const CLAUDE = { provider: "claude-cli", server: "Claude Code", model: "Claude", cloud: true,
  destination: "Anthropic" };
H.routes["/api/options"] = ({ body }) => {
  current = body.value;
  return { ok: true, settings: settings() };
};
H.routes["/api/notes-model"] = () =>
  ({ ok: true, templates: [], model: current === "local" ? null : CLAUDE });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const pick = (value) => onChange({ target: { dataset: { input: "notes-provider" }, value } });
"""


def test_choosing_claude_code_for_notes_says_where_they_go_and_waits_for_a_click(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        NOTES_PROVIDERS
        + """
await loadSettings();
go("settings");
await H.advance(0);
const page = () => nodes.page.innerHTML;
const offered = page().includes('data-input="notes-provider"');
const listed = [...page().matchAll(/<option value="([a-z-]+)"[^>]*>[^<]*(?:plan|LM Studio)/g)]
  .map((m) => m[1]);
pick("claude-cli");
await H.advance(0);
const asked = page().includes(CONSENT) && page().includes(">Use Claude Code<");
const before = H.sent("/api/options").length;
await click({ action: "notes-provider-confirm" });
await H.advance(0);
return { offered, listed, asked, before, sent: H.sent("/api/options").map((r) => r.body),
  model: S.notesModel?.model, still: page().includes(CONSENT) };
""",
    )
    assert result == {
        "offered": True,
        "listed": ["local", "claude-cli"],
        "asked": True,
        "before": 0,  # nothing changes until the click
        "sent": [{"key": "notes_provider", "value": "claude-cli"}],
        "model": "Claude",
        "still": True,  # the sentence stays under the picker while it is chosen
    }


def test_cancelling_a_cloud_notes_provider_changes_nothing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES_PROVIDERS
        + """
await loadSettings();
go("settings");
await H.advance(0);
pick("claude-cli");
await H.advance(0);
await click({ action: "notes-provider-cancel" });
await H.advance(0);
pick("local");
await H.advance(0);
const html = nodes.page.innerHTML;
return { asked: html.includes(CONSENT), sent: H.sent("/api/options").map((r) => r.body),
  selected: /<option value="local" selected>/.test(html) };
""",
    )
    # Back to this computer needs no confirming: it is sent straight away.
    assert result == {
        "asked": False,
        "sent": [{"key": "notes_provider", "value": "local"}],
        "selected": True,
    }


def test_without_a_cli_installed_there_is_no_notes_picker(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  notes_provider: "local",
  notes_providers: [{ id: "local", label: "A model on this computer" }] } });
await loadSettings();
go("settings");
await H.advance(0);
return nodes.page.innerHTML.includes('data-input="notes-provider"');
""",
    )
    assert result is False


def test_a_private_meeting_offers_no_cloud_write_up(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const meetings = [meeting(1, { metadata: { private: true } })];
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
H.routes["/api/notes-model"] = () => ({ ok: true, templates: [], model: { provider: "claude-cli",
  server: "Claude Code", model: "Claude", cloud: true, destination: "Anthropic" } });
await poll();
S.further = 1; // unfolded
go("meetings");
await H.advance(0);
await loadNotesModel({ fresh: true });
updatePage();
const privateHtml = nodes.page.innerHTML;
meetings[0] = meeting(1);
await loadMeetings();
updatePage();
return { shown: privateHtml.includes("This meeting is private"),
  privateWriteUp: privateHtml.includes('data-with="local"'),
  onThisComputer: privateHtml.includes("write up notes on this computer"),
  shared: nodes.page.innerHTML.includes('data-with="local"'),
  named: nodes.page.innerHTML.includes(">Claude Code</button>") };
""",
    )
    assert result == {
        "shown": True,
        "privateWriteUp": False,
        "onThisComputer": False,
        "shared": True,
        "named": True,
    }


def test_a_discarded_meeting_is_offered_only_a_write_up_on_this_computer(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const shown = (cloud, extra) => {
  S.notesModel = cloud
    ? { provider: "claude-cli", server: "Claude Code", model: "Claude", cloud: true,
        destination: "Anthropic" }
    : { provider: "local", server: "Ollama", model: "llama3.2", cloud: false };
  const html = detailCard(meeting(1, extra));
  return { here: html.includes('data-with="local"'), claude: html.includes('data-with="claude"'),
    shared: html.includes("Can be shared with AI assistants") };
};
return { cloud: shown(true, { status: "cancelled" }), local: shown(false, { status: "cancelled" }),
  saved: shown(true, {}) };
""",
    )
    assert result == {
        "cloud": {"here": False, "claude": False, "shared": False},
        "local": {"here": True, "claude": False, "shared": False},
        "saved": {"here": True, "claude": True, "shared": True},
    }


# Settings' Language, Speech model and Microphone pickers, as /api/speech describes them.
SPEECH = """
let speech = {
  ok: true, language: "en", model: "auto", in_use: "parakeet-tdt-0.6b-v3", pending: false,
  languages: [
    { value: "auto", label: "Auto", ready: true },
    { value: "en", label: "English", ready: true },
    { value: "de", label: "German", ready: true },
    { value: "fr", label: "French", ready: false, needs: "Parakeet v3", size: 2508532829 },
  ],
  models: [
    { value: "auto", label: "Automatic",
      description: "Picks the best one for your language, now Parakeet v2", downloaded: true,
      size: 2471596080, speaks: true },
    { value: "parakeet-tdt-0.6b-v3", label: "Parakeet v3",
      description: "Most accurate, 25 European languages", downloaded: false, size: 2508532829,
      speaks: true },
    { value: "whisper:small.en", label: "Whisper small.en",
      description: "English only, a smaller download, slower", downloaded: true, size: 486098798,
      speaks: true },
  ],
  microphone: "default", microphone_missing: false,
  microphones: [{ value: "default", label: "System default" },
    { value: "MacBook Air Microphone", label: "MacBook Air Microphone" }],
};
H.routes["/api/speech"] = () => speech;
H.routes["/api/options"] = ({ body }) => {
  speech = { ...speech, [body.key]: body.value };
  return { ok: true, settings: { replacements: [], snippets: [], model: speech.model } };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const pick = (input, value) => onChange({ target: { dataset: { input }, value } });
const page = () => nodes.page.innerHTML;
const select = (input) =>
  (page().match(new RegExp(`<select[^>]*data-input="${input}"[^>]*>.*?</select>`)) || [""])[0];
const options = (input) =>
  [...select(input).matchAll(/<option value="([^"]*)"( selected)?( disabled)?>([^<]*)</g)]
    .map((m) => [m[1], m[4], Boolean(m[2]), Boolean(m[3])]);
"""


def test_settings_shows_the_language_model_and_microphone_pickers(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
go("settings");
await H.advance(0);
const first = H.requests.filter((r) => r.path === "/api/speech").length;
go("home");
await H.advance(0);
go("settings");
await H.advance(0);
return { languages: options("speech-language"), models: options("speech-model"),
  microphones: options("speech-microphone"), listed: first,
  again: H.requests.filter((r) => r.path === "/api/speech").length,
  detail: page().includes(
    "Picks the best one for your language, now Parakeet v2. Loads when you first dictate") };
""",
    )
    assert result["languages"] == [
        ["auto", "Auto", False, False],
        ["en", "English", True, False],
        ["de", "German", False, False],
        ["fr", "French (needs Parakeet v3)", False, False],
    ]
    assert result["models"] == [
        ["auto", "Automatic", True, False],
        ["parakeet-tdt-0.6b-v3", "Parakeet v3 (not downloaded, 2.5 GB)", False, False],
        ["whisper:small.en", "Whisper small.en", False, False],
    ]
    assert result["microphones"] == [
        ["default", "System default", True, False],
        ["MacBook Air Microphone", "MacBook Air Microphone", False, False],
    ]
    assert result["detail"]
    # Listed again each time Settings opens: a microphone plugged in since shows up.
    assert result["listed"] == 1 and result["again"] == 2


def test_a_language_that_is_ready_is_used_at_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
go("settings");
await H.advance(0);
pick("speech-language", "de");
await H.advance(0);
pick("speech-microphone", "MacBook Air Microphone");
await H.advance(0);
return { sent: H.sent("/api/options").map((r) => r.body),
  downloads: H.sent("/api/model/download").length,
  language: options("speech-language").find((o) => o[2])[0],
  microphone: options("speech-microphone").find((o) => o[2])[0] };
""",
    )
    assert result == {
        "sent": [
            {"key": "language", "value": "de"},
            {"key": "microphone", "value": "MacBook Air Microphone"},
        ],
        "downloads": 0,
        "language": "de",
        "microphone": "MacBook Air Microphone",
    }


def test_a_choice_that_needs_a_download_offers_it_and_waits_for_a_click(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
go("settings");
await H.advance(0);
pick("speech-language", "fr");
await H.advance(0);
const asked = page().includes("French needs Parakeet v3, which isn’t downloaded yet (2.5 GB).");
const button = page().includes('data-action="speech-confirm">Download and use<');
const before = H.sent("/api/options").length;
await click({ action: "speech-confirm" });
await H.advance(0);
return { asked, button, before, sent: H.sent("/api/options").map((r) => r.body),
  downloads: H.sent("/api/model/download").length, still: page().includes("speech-confirm") };
""",
    )
    assert result == {
        "asked": True,
        "button": True,
        "before": 0,  # nothing changes until the click
        "sent": [{"key": "language", "value": "fr"}],
        "downloads": 1,  # the existing model download, through /api/model/download
        "still": False,
    }


def test_hindi_suggests_qwen_and_choosing_it_offers_the_download(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
speech = { ...speech, language: "hi", model: "auto",
  languages: [...speech.languages, { value: "hi", label: "Hindi", ready: false,
    model: "qwen3-asr-0.6b", needs: "Qwen3-ASR", size: 3030560703 }],
  models: [...speech.models, { value: "qwen3-asr-0.6b", label: "Qwen3-ASR",
    description: "Hindi and English, also mixed in one sentence. Installs PyTorch with it",
    note: "Hindi + English, Hinglish", suggested: true, downloaded: false, size: 3030560703,
    speaks: true }] };
go("settings");
await H.advance(0);
const offered = options("speech-model").find((o) => o[0] === "qwen3-asr-0.6b");
pick("speech-model", "qwen3-asr-0.6b");
await H.advance(0);
const asked = page().includes("Qwen3-ASR isn’t downloaded yet (3.0 GB).");
await click({ action: "speech-confirm" });
await H.advance(0);
return { offered, asked, sent: H.sent("/api/options").map((r) => r.body),
  downloads: H.sent("/api/model/download").length,
  english: options("speech-model").find((o) => o[0] === "whisper:small.en")[1] };
""",
    )
    assert result == {
        "offered": [
            "qwen3-asr-0.6b",
            "Qwen3-ASR (Hindi + English, Hinglish; suggested; not downloaded, 3.0 GB)",
            False,
            False,
        ],
        "asked": True,
        "sent": [{"key": "model", "value": "qwen3-asr-0.6b"}],
        "downloads": 1,
        "english": "Whisper small.en",  # the others read as before
    }


def test_the_auto_language_note_names_the_model_at_work(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
const notes = [];
for (const in_use of ["qwen3-asr-0.6b", "small", "parakeet-tdt-0.6b-v3"]) {
  speech = { ...speech, language: "auto", model: "qwen3-asr-0.6b", in_use };
  go("settings");
  await H.advance(0);
  const names = ["Qwen3-ASR hears", "Whisper hears", "Parakeet v3 hears"];
  notes.push(names.find((n) => page().includes(n)));
}
return notes;
""",
    )
    assert result == ["Qwen3-ASR hears", "Whisper hears", "Parakeet v3 hears"]


def test_cancelling_a_model_download_changes_nothing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
go("settings");
await H.advance(0);
pick("speech-model", "parakeet-tdt-0.6b-v3");
await H.advance(0);
const asked = page().includes("Parakeet v3 isn’t downloaded yet (2.5 GB).");
await click({ action: "speech-cancel" });
await H.advance(0);
return { asked, sent: H.sent("/api/options").length,
  downloads: H.sent("/api/model/download").length,
  model: options("speech-model").find((o) => o[2])[0], gone: !page().includes("speech-confirm") };
""",
    )
    assert result == {"asked": True, "sent": 0, "downloads": 0, "model": "auto", "gone": True}


def test_the_download_shows_its_progress_in_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true,
  model_download: { state: "downloading", model: "parakeet-tdt-0.6b-v3", done: 1254266414,
    total: 2508532829, percent: 50 } } });
await loadHealth();
go("settings");
await H.advance(0);
return page().match(/<b>Downloading [^<]*<\\/b><span[^>]*>[^<]*</)?.[0] || page();
""",
    )
    assert result == ('<b>Downloading Parakeet v3</b><span class="s">1,254 of 2,509 MB, 50%<')


def test_a_saved_microphone_that_is_missing_reads_as_the_default_with_a_note(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
speech = { ...speech, microphone: "Shure MV7", microphone_missing: true };
go("settings");
await H.advance(0);
return { selected: options("speech-microphone").find((o) => o[2])[0],
  note: page().includes(
    "Shure MV7 isn’t connected. Talkies uses the system default until it is.") };
""",
    )
    assert result == {"selected": "default", "note": True}


def test_a_model_that_doesnt_know_the_language_cannot_be_picked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
speech = { ...speech, language: "de", models: speech.models.map((m) =>
  m.value === "whisper:small.en" ? { ...m, speaks: false } : m) };
go("settings");
await H.advance(0);
return options("speech-model").find((o) => o[0] === "whisper:small.en");
""",
    )
    assert result == ["whisper:small.en", "Whisper small.en (not for German)", False, True]


def test_an_older_service_shows_the_model_as_text(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
H.statuses["/api/speech"] = 404;
go("settings");
await H.advance(0);
return { pickers: page().includes('data-input="speech-language"'),
  text: page().includes("<b>Speech model</b>") };
""",
    )
    assert result == {"pickers": False, "text": True}


ASK_MEETINGS = """
const askBox = () => nodes.page.querySelector('[data-input="ask-meetings"]');
const typeQuestion = (value) => {
  askBox().value = value;
  return onInput({ target: { dataset: { input: "ask-meetings" }, value } });
};
const submitQuestion = () => onSubmit({
  preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="ask-meetings"]' ? {} : null) },
});
const answerText = () => nodes.page.querySelector('[data-region="ask-answer"]').innerHTML;
const goText = () => nodes.page.querySelector('[data-region="ask-go"]').innerHTML;
const source = (ref, id, extra = {}) => ({ ref, id, created_at: new Date().toISOString(),
  app_name: "Zoom", duration_seconds: 1800, text: `meeting ${id}`, lines: [], ...extra });
const said = (ref, meeting, id, start, speaker, quote) => ({ ref, meeting, id, kind: "said",
  start, end: start + 6, time: "", speaker, quote });
const untimed = (ref, meeting, id, kind, quote) => ({ ref, meeting, id, kind, start: null,
  end: null, time: "", speaker: "", quote });
H.routes["/api/notes-model"] = () => ({ ok: true, templates: [], model: { provider: "claude-cli",
  server: "Claude Code", model: "Claude", cloud: true, destination: "Anthropic" } });
"""


CONSENT = (
    "Excerpts from the matching meetings, with their titles and dates, are sent to "
    "Anthropic (Claude) when you ask."
)


def test_asking_about_meetings_shows_where_it_goes_then_cites_the_lines(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + f"const consent = {json.dumps(CONSENT)};"
        + """
const first = said("L2", "M1", 11, 65, "Daniel", "We release on the third.");
const moved = said("L5", "M2", 12, 763, "Priya", "It goes live on <Monday> the tenth.");
const sources = [source("M1", 11, { lines: [first], rank: 1, title: "Lantern weekly" }),
  source("M2", 12, { lines: [moved], rank: 0, audio: true }),
  source("M3", 13, { lines: [untimed("L9", "M3", 13, "text", "Release notes are late.")],
    rank: 2 })];
let answer;
H.routes["/api/meetings/ask"] = ({ body }) => body.preview
  ? { ok: true, preview: true, answer: null, sources, consent,
      model: { model: "Claude", cloud: true } }
  : new Promise((resolve) => { answer = resolve; });
go("meetings");
await H.advance(0);
const before = answerText();
typeQuestion("When will we ship?");
const asking = submitQuestion();
await H.advance(0);
const during = { text: answerText(), go: goText() };
answer({ ok: true, answer: "On the tenth [L5], not the third [L2].\\n- Legal agreed. [no source]",
  sources, cited: ["M2", "M1"], citations: [moved, first], invented: ["L40"], supported: true,
  consent, model: { model: "Claude", cloud: true } });
await asking;
const done = answerText();
// Drawn again with nothing new, the answer is left alone: a citation in focus stays so.
nodes.page.querySelector('[data-region="ask-answer"]').innerHTML = "untouched";
updateMeetings();
return { before, during, done, again: answerText(), go: goText(),
  posts: H.sent("/api/meetings/ask").map((r) => r.body) };
""",
    )
    assert CONSENT in result["before"] and "Private meetings are never searched" in result["before"]
    during = result["during"]["text"]
    assert "Asking Claude about 3 meetings" in during and CONSENT in during
    # The lines found are there while the model writes, the likeliest meeting's first.
    assert during.index("It goes live on") < during.index("We release on the third.")
    assert "disabled" in result["during"]["go"] and "Asking" in result["during"]["go"]
    done = result["done"]
    cites = re.findall(r'class="cite" data-action="cite-open" data-ref="(\w+)"[^>]*>([^<]*)<', done)
    assert cites == [("L5", "12:43 Priya"), ("L2", "1:05 Daniel")]
    # The line itself, and whose meeting, without leaving the page.
    assert 'class="cite-pop"' in done and "It goes live on &lt;Monday&gt; the tenth." in done
    assert "Lantern weekly" in done and "<Monday>" not in done
    assert ">no source</span>" in done and "[no source]" not in done
    assert "One of its references was to a line it was not given" in done
    assert "Answered by Claude from 3 meetings." in done
    assert "1 more meeting read, not cited" in done
    assert result["again"] == "untouched"
    assert "disabled" not in result["go"]
    assert result["posts"] == [
        {"question": "When will we ship?", "preview": True},
        {"question": "When will we ship?"},
    ]
    # Sentence case and no middle dots or arrows, as the design system has it.
    for text in (result["before"], during, done):
        assert "·" not in text and "→" not in text


CITED = """
const segments = [
  { start: 0, end: 4, speaker: "you", text: "So when do we ship?" },
  { start: 763, end: 766, speaker: "them", voice: "them-1", text: "It goes live on Monday" },
  { start: 766, end: 769, speaker: "them", voice: "them-1", text: "the tenth." },
  { start: 770, end: 775, speaker: "them", voice: "them-1", text: "Lunch is at one." },
];
const kept = (id, extra = {}) => ({ ...meeting(id), text: "So when do we ship? It goes live.",
  metadata: { segments, voices: { "them-1": { name: "Priya" } } }, ...extra });
nodes.player.readyState = 1;
nodes.player.play = async () => { nodes.player.started = (nodes.player.started || 0) + 1; };
nodes.player.pause = () => {};
loadPlayer = async () => {};
const cite = (line, item) => {
  H.routes[`/api/transcripts/${line.id}`] = () => ({ ok: true, item });
  S.askMtg = { question: "q", phase: "done", error: "",
    result: { answer: "x", sources: [source("M1", line.id)], citations: [line] } };
  return click({ action: "cite-open", ref: line.ref });
};
const lines = () => nodes.page.querySelector('[data-region="mt-lines"]').innerHTML;
"""


def test_a_citation_opens_the_meeting_at_its_line_and_plays_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + CITED
        + """
go("meetings");
await H.advance(0);
await cite({ ...said("L1", "M1", 12, 763, "Priya", "It goes live on Monday the tenth."), end: 769 },
  kept(12, { audio_path: "x.wav" }));
await H.advance(0);
const played = { page: S.page, shown: S.meeting.id, at: nodes.player.currentTime,
  playing: S.playing, started: nodes.player.started, html: lines() };
// A time in the transcript plays from there.
await click({ action: "play-at", start: "770" });
const later = nodes.player.currentTime;
// Opened from a list, it isn't marked.
await openItem(12);
await H.advance(0);
return { ...played, later, after: lines() };
""",
    )
    assert result["page"] == "meeting" and result["shown"] == 12
    assert result["at"] == 763 and result["playing"] == 12 and result["started"] == 1
    # Both segments of the line are marked, and what she said next isn't.
    marked = re.findall(r'<mark class="at">(.*?)</mark>', result["html"])
    assert "".join(marked) == "It goes live on Monday the tenth."
    assert '<span data-line="3">Lunch is at one.</span>' in result["html"]
    assert 'data-action="play-at" data-start="763"' in result["html"]
    assert result["later"] == 770
    assert "<mark" not in result["after"]


def test_a_citation_without_a_recording_or_a_time_still_shows_the_line(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + CITED
        + """
go("meetings");
await H.advance(0);
await cite(said("L1", "M1", 12, 0, "You", "So when do we ship?"), kept(12));
await H.advance(0);
const silent = { html: lines(), started: nodes.player.started || 0 };
go("meetings");
await H.advance(0);
// Corrected by hand: found by its words, however its lines are broken.
await cite(untimed("L2", "M1", 13, "text", "It goes live (at last)."),
  kept(13, { edited: true, text_only: true, text: "Hello.\\nIt goes\\nlive (at last). <b>" }));
await H.advance(0);
return { silent, text: lines(), started: nodes.player.started || 0,
  gone: markQuote("other words", "It goes live") };
""",
    )
    assert '<mark class="at">So when do we ship?</mark>' in result["silent"]["html"]
    assert "play-at" not in result["silent"]["html"]
    assert result["silent"]["started"] == result["started"] == 0
    assert '<mark class="at">It goes\nlive (at last).</mark> &lt;b&gt;' in result["text"]
    assert result["gone"] == "other words"


def test_an_answer_with_nothing_to_check_it_against_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + """
const lines = [said("L1", "M1", 11, 5, "Priya", "The permits run out in June.")];
const found = { ok: true, sources: [source("M1", 11, { lines, rank: 0 })], loose: true,
  model: { model: "Claude", cloud: true }, consent: "" };
H.routes["/api/meetings/ask"] = ({ body }) => body.preview
  ? { ...found, preview: true, answer: null }
  : { ...found, answer: "It is on Tuesday.", cited: [], citations: [], invented: [],
      supported: false };
go("meetings");
await H.advance(0);
typeQuestion("When is it?");
await submitQuestion();
const unsupported = answerText();
// No model: the lines are shown all the same, and nothing more is asked for.
H.routes["/api/meetings/ask"] = () => ({ ...found, loose: false, preview: true, answer: null,
  model: null, missing: "No local model is running. Start Ollama" });
await submitQuestion();
return { unsupported, lines: answerText(), asks: H.sent("/api/meetings/ask").length };
""",
    )
    assert "It is on Tuesday." in result["unsupported"]
    assert "This answer points to no line in your meetings" in result["unsupported"]
    assert "These lines share few of the words you used" in result["unsupported"]
    assert "The permits run out in June." in result["unsupported"]
    assert "No local model is running. Start Ollama" in result["lines"]
    assert (
        "The permits run out in June." in result["lines"] and "Answered by" not in result["lines"]
    )
    assert result["asks"] == 3


def test_asking_with_no_match_or_no_model_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + """
H.routes["/api/notes-model"] = () => ({ ok: true, templates: [], model: null });
H.routes["/api/meetings/ask"] = () => ({ ok: false,
  error: "No local model is running. Start Ollama or LM Studio to ask about your meetings" });
go("meetings");
await H.advance(0);
const idle = { line: region("ask-need").innerHTML, box: region("ask-have").hidden };
typeQuestion("launch date"); // it had one when the page was opened
await submitQuestion();
const missing = answerText();
H.routes["/api/meetings/ask"] = () => ({ ok: true, no_match: true, answer: null, sources: [],
  message: "No past meeting mentions launch or date. Try words someone would have said in it." });
await submitQuestion();
const none = answerText();
return { idle, missing, none, asks: H.sent("/api/meetings/ask").length };
""",
    )
    assert "Asking needs a model on this Mac" in result["idle"]["line"] and result["idle"]["box"]
    assert "No local model is running" in result["missing"] and "err" in result["missing"]
    assert "No past meeting mentions launch or date." in result["none"]
    # No match is known from the first request: nothing is asked of a model.
    assert result["asks"] == 2


def test_the_question_survives_the_page_being_drawn_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + """
go("meetings");
await H.advance(0);
typeQuestion("launch date");
askBox().dataset.input = "ask-meetings"; // the harness's elements don't read their markup
askBox().focus();
// A meeting starts: the page is drawn afresh.
H.routes["/api/live"] = () => live("A");
await loadLive();
updateMeetings();
return { value: askBox().value, focused: document.activeElement === askBox(),
  unsaved: hasUnsavedWork() };
""",
    )
    assert result == {"value": "launch date", "focused": True, "unsaved": False}


def test_only_page_label_names_the_settings_page() -> None:
    # It is Preferences in a GNOME window and Settings on a Mac, so a hint, note, button or toast
    # that names it goes through pageLabel("settings"). System Settings is the Mac's own.
    named = []
    for script in sorted((dashboard.WEB_ROOT / "js").glob("*.js")):
        text = re.sub(r"(^|\s)/\*.*?\*/", "", script.read_text(encoding="utf-8"), flags=re.M | re.S)
        text = re.sub(r"(^|\s)//.*$", "", text, flags=re.M)
        text = text.replace("System Settings", "")
        text = re.sub(r'(x-apple\.systempreferences:[^"]*">)Open Settings<', r"\1<", text)
        text = re.sub(r'(href="\$\{PRIVACY\}[^>]*>)Open Settings<', r"\1<", text)
        named += [
            (script.name, line.strip()[:60])
            for line in text.splitlines()
            if re.search(r"\b(Settings|Preferences)\b", line)
        ]
    assert named == [
        ("core.js", '["settings", "Settings", "gear"],'),
        ("core.js", 'key === "settings" && !mac() ? "Preferences" : key === "live'),
    ]


def test_the_talk_keys_note_names_the_button_beside_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.hotkey = { binding: "Alt_R", available: true, recommendation: "Fn",
  recommendation_reason: "Fn matches Wispr Flow." };
go("shortcuts");
await H.advance(0);
S.hotkey = { binding: "Alt_R", available: true, recommendation: "Fn",
  recommendation_reason: "Fn matches Wispr Flow." };
paintCapture();
const button = region("talk-key").innerHTML.match(/data-action="capture">([^<]+)</)?.[1];
const note = region("key-state").textContent;
S.hotkey = { ...S.hotkey, available: false, recommendation_reason: "Allow Input Monitoring." };
paintCapture();
return { button, note, off: region("key-state").textContent };
""",
    )
    assert result["button"] and result["note"] == (
        f"Suggested: Fn. Fn matches Wispr Flow. Press {result['button']}, then the key you want "
        "to use."
    )
    assert result["off"] == "Allow Input Monitoring."  # nothing can be detected then


def test_a_meeting_leads_with_its_title_in_every_list(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const voices = { "them-1": { name: "Priya" }, "them-2": { name: null }, "mic-1": { name: "Asha" } };
const summary = "## Summary\\n\\n- **Boats**: one more <from> January\\n- The pontoon waits";
const items = [
  meeting(5, { folder: "Work", metadata: { title: "Timetable <review>", voices, summary } }),
  meeting(4, { metadata: { calendar: { title: "Weekly" } } }),
  meeting(3, { app_name: "Zoom", metadata: { voices: { "them-1": { name: null } } } }),
  meeting(2, { status: "failed", text: "", audio_path: "/a.wav", metadata: { title: "Board" } }),
];
const words = (html) => html.split("<button").slice(1).filter((row) => row.includes('class="row'))
  .map((row) => row.match(/<span>(<span class="say">.*)<\\/span><span class="tm">/)[1]);
S.live = { active: false };
S.meetings = items;
go("meetings");
await H.advance(0);
const past = words(region("mtg-past").innerHTML);
return { past, history: items.map((item) => words(histRow(item, { selectable: true }))[0]) };
""",
    )
    small = '</span><span class="app-n">'
    assert result["past"] == result["history"]
    assert result["past"] == [
        f'<span class="say">Timetable &lt;review&gt;{small}1 min, with Priya, Asha and 1 more, '
        'in Work, notes written</span><span class="begins">Boats: one more &lt;from&gt; January'
        "</span>",
        f'<span class="say">Weekly{small}1 min</span><span class="begins">meeting 4</span>',
        f'<span class="say">Zoom call{small}1 min</span><span class="begins">meeting 3</span>',
        f'<span class="say">Board{small}Not written, sound kept, 1 min</span>',
    ]


def test_a_row_shows_where_a_search_found_its_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const voices = {};
["Ana", "Ben", "Cy", "Priya <P>"].forEach((name, i) => { voices[`them-${i + 1}`] = { name }; });
const titled = { metadata: { title: "Board", voices } };
const row = (found, extra = titled) =>
  histRow(meeting(1, { ...extra, found }), { selectable: true })
  .match(/<span>(<span class="say">.*)<\\/span><span class="tm">/)[1];
const words = { where: "words", passage: ["…ask the ", "<harbour>", " office…"] };
const said = { mode: "dictation", app_name: "Mail" };
return {
  words: row(words),
  title: row({ where: "title", passage: ["", "Bo", "ard"] }),
  name: row({ where: "name", passage: ["", "Priya", " <P>"] }),
  notes: row({ where: "notes", passage: ["Ilse ", "writes", ""] }),
  mine: row({ where: "mine", passage: ["ring the ", "painter", ""] }),
  invited: row({ where: "invited", passage: ["", "Dana", " <W>"] }),
  untitled: row(words, {}),
  failed: row(words, { ...titled, status: "failed" }),
  dictation: row(words, said),
  heard: row({ where: "heard", passage: ["to ", "tie oh", ""] }, said),
};
""",
    )
    small = '</span><span class="app-n">'
    third = '</span><span class="begins found">'
    match = '…ask the <mark class="at">&lt;harbour&gt;</mark> office…'
    people = "1 min, with Ana, Ben, Cy and 1 more"
    begins = '</span><span class="begins">meeting 1</span>'
    assert result["words"] == f'<span class="say">Board{small}{people}{third}{match}</span>'
    assert result["title"] == (
        f'<span class="say"><mark class="at">Bo</mark>ard{small}{people}{begins}'
    )
    # The one looked for is named first, not among the "1 more".
    assert result["name"] == (
        f'<span class="say">Board{small}1 min, with <mark class="at">Priya</mark> &lt;P&gt;, Ana, '
        f"Ben and 1 more{begins}"
    )
    assert result["notes"].endswith(f'{third}Ilse <mark class="at">writes</mark></span>')
    assert result["mine"].endswith(
        f'{third}My notes: ring the <mark class="at">painter</mark></span>'
    )
    assert result["invited"].endswith(
        f'{third}Invited: <mark class="at">Dana</mark> &lt;W&gt;</span>'
    )
    assert result["untitled"] == f'<span class="say">Meeting{small}1 min{third}{match}</span>'
    assert result["failed"].endswith(f"{third}{match}</span>")
    assert result["dictation"] == f'<span class="say">{match}{small}Mail · 1 min</span>'
    assert result["heard"].endswith(f'{third}Heard “to <mark class="at">tie oh</mark>”</span>')


def test_a_meetings_pane_shows_ones_own_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const pane = (metadata, extra = {}) => detailCard(meeting(1, { metadata, ...extra }));
return {
  mine: pane({ notes: "ring <Ana>\\n- the painter" }),
  none: pane({ notes: "  " }),
  dictation: pane({ notes: "ring" }, { mode: "dictation" }),
};
""",
    )
    assert (
        '<div class="sect">My notes</div><div class="summary"><p>ring &lt;Ana&gt;</p>'
        '<ul><li>the painter</li></ul></div><div class="sect">Transcript</div>'
    ) in result["mine"]
    assert "My notes" not in result["none"] + result["dictation"]
    assert "Transcript</div>" not in result["none"]


def test_a_searched_item_opens_where_the_words_were_found(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const segments = [
  { start: 0, end: 4, speaker: "them", text: "Good morning." },
  { start: 1800, end: 1806, speaker: "them", text: "Ask the harbour office." },
];
const at = { kind: "said", start: 1800, end: 1806, speaker: "Them" };
const items = [
  meeting(2, { metadata: { segments } }),
  { ...meeting(1), mode: "dictation", text: "The harbour is shut" },
];
const places = { 2: at, 1: { kind: "text", quote: "harbour" } };
H.routes["/api/history"] = ({ query }) => ({
  ok: true,
  items: items.map((item) => (query.get("query")
    ? { ...item, found: { where: "words", passage: ["", "harbour", ""], at: places[item.id] } }
    : item)),
});
const marked = () => region("detail").innerHTML.match(/<mark class="at">[^<]*/g) || [];
// The harness finds no marks by class: the pane's spot stands in for it.
const seen = [];
const spot = { focus: () => seen.push("focus"), scrollIntoView: () => seen.push("scroll") };
const show = () => {
  seen.length = 0;
  showMoment({ querySelector: () => spot });
  return [...seen];
};
go("history");
await H.advance(0);
const before = marked();
talkiesTool("hist-query", "harbour");
await H.advance(1000);
const typed = { marked: marked(), moves: show(), again: show() };
await loadHistory({ reset: true }); // a new item arrives meanwhile
const refreshed = show();
await click({ action: "select", id: "1" });
const selected = { marked: marked(), moves: show() };
talkiesTool("hist-query", "");
await H.advance(1000);
return { before, typed, refreshed, selected, cleared: marked(), at: S.at };
""",
    )
    assert result["before"] == []
    # The pane goes to the match, and the focus stays in the search.
    assert result["typed"] == {
        "marked": ['<mark class="at">Ask the harbour office.'],
        "moves": ["scroll"],
        "again": [],
    }
    assert result["refreshed"] == []  # the reader stays where they have scrolled to
    assert result["selected"] == {"marked": ['<mark class="at">harbour'], "moves": ["scroll"]}
    assert result["cleared"] == [] and result["at"] is None


def test_while_a_meeting_records_it_comes_before_the_question_about_past_ones(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + """
const order = () => {
  const html = nodes.page.innerHTML;
  return ["mtg-idle", "mtg-lines", "ask-panel", "mtg-past"]
    .filter((name) => html.includes(`data-region="${name}"`))
    .sort((a, b) => html.indexOf(`data-region="${a}"`) - html.indexOf(`data-region="${b}"`));
};
go("meetings");
await H.advance(0);
const before = order();
H.routes["/api/live"] = () => live("A");
await loadLive();
updateMeetings();
return { before, during: order() };
""",
    )
    assert result == {
        "before": ["ask-panel", "mtg-idle", "mtg-past"],
        "during": ["mtg-lines", "ask-panel", "mtg-past"],
    }


def test_ask_about_meetings_waits_for_a_meeting_and_says_what_it_needs_on_linux(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
let meetings = [];
let count = 0;
H.routes["/api/stats"] = () => ({ ok: true, stats: { count } });
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
H.routes["/api/notes-model"] = () => ({ ok: true, templates: [], model: null });
const panel = () => nodes.page.querySelector('[data-region="ask-panel"]');
await poll();
go("meetings");
await H.advance(0);
const none = panel().hidden;
meetings = [meeting(1)];
count = 1;
await poll();
go("meetings");
await H.advance(0);
await H.advance(0);
const hint = region("ask-need").innerHTML;
return { none, some: panel().hidden, text: hint };
""",
        search="?shell=native&skin=gnome",
    )
    assert result["none"] is True and result["some"] is False
    assert "Asking needs a model on this computer" in result["text"]


def test_a_new_key_loads_again_what_the_old_one_was_refused(tmp_path: Path) -> None:
    # A 403 still marks History loaded (with the refusal as its error) and the notes model as
    # none; with only the key changed, both stayed as they were after the new key worked.
    result = run_page(
        tmp_path,
        """
        const paths = ["/api/health", "/api/stats", "/api/history", "/api/notes-model"];
        for (const path of paths) {
          H.routes[path] = () => ({ ok: false, error: "Forbidden", auth: "wrong" });
          H.statuses[path] = 403;
        }
        await H.advance(0);
        // Talkies restarted: what the page asks for now is refused.
        await load("history", { fresh: true });
        await loadNotesModel({ fresh: true });
        const refused = { error: S.hist.error, loaded: S.hist.loaded };
        for (const path of paths) {
          delete H.routes[path];
          delete H.statuses[path];
        }
        H.routes["/api/history"] = () => ({ ok: true, items: [{ id: 7, mode: "dictation",
          status: "saved", text: "hello again", words: 2, metadata: {},
          created_at: new Date().toISOString() }] });
        const model = { name: "llama" };
        H.routes["/api/notes-model"] = () => ({ ok: true, model, templates: [] });
        window.location.hash = "#t=new-key&page=history";
        await H.advance(0);
        await H.advance(0);
        return { refused, error: S.hist.error, ids: S.hist.items.map((item) => item.id),
          notesModel: S.notesModel };
        """,
        search="?shell=native",
        hash="#t=old-key&page=history",
    )
    assert result == {
        "refused": {"error": "Forbidden", "loaded": True},
        "error": "",
        "ids": [7],
        "notesModel": {"name": "llama"},
    }


def test_a_meeting_with_notes_copies_them_alone(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const notes = { summary: "**Summary** Launch moved.", summary_model: "Claude" };
H.routes["/api/history"] = () =>
  ({ ok: true, items: [meeting(13), meeting(12, { metadata: notes })] });
go("history");
await H.advance(0);
S.sel = 12;
updateHistory();
const withNotes = region("detail").innerHTML.includes('data-action="copy-notes"');
await click({ action: "copy-notes" });
await H.advance(0);
const sent = H.sent("/api/transcripts/12/paste").map((r) => r.body);
const toast = nodes.toast.textContent;
S.sel = 13;
updateHistory();
return { withNotes, sent, toast,
  without: region("detail").innerHTML.includes('data-action="copy-notes"') };
""",
    )
    assert result["withNotes"] is True and result["without"] is False
    assert result["sent"] == [{"what": "notes"}]
    assert result["toast"].startswith("Notes copied")


# The calendar: meeting names, the brief, invitees as speaker names, and Settings.
BRIEF = """
const brief = {
  headline: "2 earlier meetings, 1 open action item",
  actions: [{ text: "Ana: draft the post", meeting_id: 4 }],
  decisions: [{ text: "Ship on Friday", meeting_id: 4 }],
  meetings: [
    { id: 4, title: "Launch sync", why: "Same meeting", written: true,
      created_at: new Date().toISOString() },
    { id: 2, title: "Zoom call", why: "With Ana Lopez", written: false,
      created_at: new Date().toISOString() },
  ],
};
const allHtml = (el) => el.innerHTML + [...el.children.values()].map(allHtml).join("");
const event = { title: "Launch sync", start: new Date(Date.now() + 240000).toISOString(),
  end: new Date(Date.now() + 2040000).toISOString(),
  attendees: [{ name: "Ana Lopez" }, { name: "Ben Okafor" }] };
"""


def test_a_meeting_named_from_the_calendar_shows_its_brief(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + BRIEF
        + """
H.routes["/api/live"] = () => live("A", { app: "Zoom", calendar: { title: "Launch sync" }, brief });
const named = meeting(4, { metadata: { calendar: { title: "Launch sync" } } });
H.routes["/api/history"] = () => ({ ok: true, items: [named, meeting(2, { app_name: "Zoom" })] });
go("meetings");
await H.advance(0);
const html = allHtml(nodes.page);
return {
  title: nodes.page.querySelector('[data-region="mtg-title"]').innerHTML.includes("Launch sync"),
  brief: ["Before this meeting", "Ana: draft the post", "Ship on Friday"]
    .every((text) => html.includes(text)),
  past: html.includes('<span class="say">Launch sync</span><span class="app-n">1 min</span>')
    && html.includes('<span class="say">Zoom call</span><span class="app-n">1 min</span>'),
  open: html.includes('data-action="open-item" data-id="4"'),
};
""",
    )
    assert result == {"title": True, "brief": True, "past": True, "open": True}


def test_the_next_meeting_and_its_brief_while_idle(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + BRIEF
        + """
H.routes["/api/live"] = () =>
  ({ ok: true, active: false, segments: [], upcoming: { event, brief } });
go("meetings");
await H.advance(0);
const html = allHtml(nodes.page);
return {
  next: html.includes("Up next: Launch sync"),
  who: html.includes("From your calendar, with Ana Lopez, Ben Okafor."),
  brief: html.includes("2 earlier meetings, 1 open action item")
    && html.includes("no notes written up"),
};
""",
    )
    assert result == {"next": True, "who": True, "brief": True}


def test_invitees_are_offered_as_speaker_names(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + BRIEF
        + """
const item = meeting(7, { metadata: {
  segments: [{ start: 0, end: 2, text: "Hi", speaker: "them", voice: "them-1" },
             { start: 2, end: 4, text: "Yo", speaker: "them", voice: "them-2" }],
  voices: { "them-1": { name: "Ana Lopez", seconds: 40 }, "them-2": { name: null, seconds: 30 } },
  calendar: { title: "Launch sync", attendees: [{ name: "Ana Lopez" }, { name: "Ben Okafor" }] },
} });
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item });
H.routes["/api/transcripts/7/voices"] = ({ body }) => ({ ok: true, item });
go("history");
await H.advance(0);
await openItem(7);
await H.advance(0);
const html = allHtml(nodes.page);
await click({ action: "voice-accept", voice: "them-2", name: "Ben Okafor" });
await H.advance(0);
return {
  button: html.includes('data-action="voice-accept" data-voice="them-2" data-name="Ben Okafor"'),
  listed: namesFor("them-2", item.metadata).map((one) => [one.name, one.why]),
  note: html.includes("Invited: Ben Okafor."),
  sent: H.sent("/api/transcripts/7/voices").map((request) => request.body),
  pure: invitedNames({ attendees: [{ name: "Ana Lopez" }] }, {}),
  cut: invitedNames({ attendees: [{ name: `${"a".repeat(59)}😀 Lopez` }] }, {}).invited,
};
""",
    )
    assert result == {
        "button": True,
        "listed": [["Ben Okafor", "invited"], ["Ana Lopez", "already named here"]],
        "note": True,
        "sent": [{"voice": "them-2", "name": "Ben Okafor"}],
        "pure": {"invited": ["Ana Lopez"], "byVoice": {"them": "Ana Lopez"}},
        "cut": ["a" * 59 + "😀"],  # an emoji whole, or not at all
    }


def test_names_said_in_the_meeting_are_offered_with_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + BRIEF
        + """
const item = meeting(7, { metadata: {
  segments: [{ start: 0, end: 2, text: "Hi, this is Meera.", speaker: "them", voice: "them-1" },
             { start: 2, end: 4, text: "Yo", speaker: "them", voice: "them-2" },
             { start: 4, end: 6, text: "Hey", speaker: "them", voice: "them-3" }],
  voices: { "them-1": { name: null, seconds: 40, suggestion: { name: "Dev Shah", match: 0.6 } },
            "them-2": { name: null, seconds: 30 }, "them-3": { name: null, seconds: 30 } },
  calendar: { title: "Sync", attendees: [{ name: "Meera Iyer" }, { name: "Rahul Mehta" }] },
  voice_hints: {
    "them-1": { offer: { name: "Meera Iyer", why: "introduced themselves" },
                names: ["Meera Iyer"] },
    "them-2": { names: ["Rahul Mehta"] },
  },
} });
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item });
go("history");
await H.advance(0);
await openItem(7);
await H.advance(0);
const html = allHtml(nodes.page);
const offer = 'data-action="voice-accept" data-voice="them-1" data-name="Meera Iyer" '
  + 'title="Introduced themselves">It’s Meera Iyer</button><small>introduced themselves</small>';
const names = (voice) => namesFor(voice, item.metadata).map((one) => one.name);
return {
  // The suggestions kept with the meeting win over a remembered voice's.
  offer: html.includes(offer),
  dev: html.includes('data-name="Dev Shah"'),
  // No offer for a voice the meeting's suggestions have none for.
  others: ["them-2", "them-3"].some((key) => html.includes(`data-voice="${key}" data-name=`)),
  // Each voice's likeliest names first in its field; those invited, as they were, otherwise.
  ranked: names("them-2"),
  shared: names("them-3"),
};
""",
    )
    assert result == {
        "offer": True,
        "dev": False,
        "others": False,
        "ranked": ["Rahul Mehta", "Meera Iyer"],
        "shared": ["Meera Iyer", "Rahul Mehta"],
    }


def test_the_live_speakers_card_offers_names_said_so_far(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const segments = [
  { start: 0, end: 2, text: "Rahul, can you start?", speaker: "them", voice: "them-1" },
  { start: 3, end: 5, text: "Sure.", speaker: "them", voice: "them-2" },
];
const voices = { "them-1": { name: null, seconds: 40, live: true },
                 "them-2": { name: null, seconds: 30, live: true } };
const offer = { name: "Rahul Mehta", why: "was asked a question by name" };
const voice_hints = { "them-2": { offer } };
H.routes["/api/live"] = () => live("A", { segments, voices, voice_hints });
go("meetings");
await H.advance(0);
const html = region("mtg-speakers").innerHTML;
return {
  offer: html.includes('data-action="live-voice-accept" data-voice="them-2" '
    + 'data-name="Rahul Mehta"'),
  why: html.includes("<small>was asked a question by name</small>"),
};
""",
    )
    assert result == {"offer": True, "why": True}


def test_the_calendar_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + BRIEF
        + """
let calendar = { names: false, source: "system", address: "", brief: false, reminder: true };
const settings = () =>
  ({ replacements: [], snippets: [], background: "rich", calendar: { ...calendar } });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/options"] = ({ body }) => {
  const key = { calendar_names: "names", calendar_source: "source", calendar_ics: "address",
    meeting_brief: "brief", meeting_reminder: "reminder" }[body.key];
  calendar[key] = body.key === "calendar_ics" ? "https://calendar.example.com/…" : body.value;
  return { ok: true, settings: settings() };
};
H.routes["/api/calendar"] = () => ({ ok: true,
  state: calendar.source === "ics" ? "ok" : "permission", source: calendar.source, events: 3,
  next: { title: "Launch sync", start: new Date().toISOString() },
  ...(calendar.address ? { refresh_error: "The calendar address answered 404 Not Found",
    fetched_at: new Date().toISOString() } : {}),
  message: "Talkies needs access to your calendars" });
H.routes["/api/calendar/allow"] = () => ({ ok: true, asking: true });
go("settings");
await loadSettings();
await H.advance(0);
const off = allHtml(nodes.page);
const toggle = { dataset: { action: "calendar-option", key: "calendar_names" },
  getAttribute: () => "false" };
await onClick({ target: { closest: (sel) => (sel === "[data-action]" ? toggle : null) } });
await H.advance(0);
const on = allHtml(nodes.page);
const reminder = { dataset: { action: "calendar-option", key: "meeting_reminder" },
  getAttribute: () => "true" };
await onClick({ target: { closest: (sel) => (sel === "[data-action]" ? reminder : null) } });
await click({ action: "calendar-allow" });
onChange({ target: { dataset: { input: "calendar-source" }, value: "ics" } });
await H.advance(0);
const ics = allHtml(nodes.page);
calendar.address = "https://calendar.example.com/…";
await loadSettings();
await loadCalendar();
await H.advance(0);
const saved = allHtml(nodes.page);
await click({ action: "calendar-remove" });
await H.advance(0);
return {
  offOnlySwitch: off.includes("Names meetings from your calendar")
    && off.includes('data-input="calendar-source"') // chosen before turning it on
    && !off.includes("Briefs you before meetings")
    && !off.includes("Reminds you as meetings start"),
  saved: saved.includes("Using https://calendar.example.com/….")
    && saved.includes('data-action="calendar-remove"')
    && saved.includes("404 Not Found: using the copy from"),
  onRows: ["Briefs you before meetings", "Reminds you as meetings start", "Allow access",
    'data-input="calendar-source"'].every((text) => on.includes(text)),
  icsRows: ics.includes('data-form="calendar-ics"')
    && ics.includes("Reading your calendar address: 3 events today."),
  sent: H.requests.filter((r) => r.method === "POST").map((r) => [r.path, r.body]),
};
""",
    )
    assert result == {
        "offOnlySwitch": True,
        "onRows": True,
        "icsRows": True,
        "saved": True,
        "sent": [
            ["/api/options", {"key": "calendar_names", "value": True}],
            ["/api/options", {"key": "meeting_reminder", "value": False}],
            ["/api/calendar/allow", {}],
            ["/api/options", {"key": "calendar_source", "value": "ics"}],
            ["/api/options", {"key": "calendar_ics", "value": ""}],
        ],
    }


def test_a_live_call_without_a_calendar_event_is_named_after_its_app(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
return [meetingTitle({ app: "Zoom" }), meetingTitle({ app_name: "Teams" }), meetingTitle({})];
""",
    )
    assert result == ["Zoom call", "Teams call", "Meeting"]


def test_automatic_microphone_says_which_one_it_picked_and_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + """
speech = { ...speech, microphone: "auto",
  microphones: [{ value: "auto", label: "Automatic" },
    { value: "default", label: "System default" },
    { value: "USB Headset", label: "USB Headset", kind: "headset" },
    { value: "MacBook Air Microphone", label: "MacBook Air Microphone", kind: "builtin" },
    { value: "BlackHole 2ch", label: "BlackHole 2ch", kind: "virtual" },
    { value: "Demo iPhone Microphone", label: "Demo iPhone Microphone", kind: "phone" }],
  automatic: { value: "USB Headset", label: "USB Headset",
    reason: "a headset: its microphone is nearest your mouth" } };
go("settings");
await H.advance(0);
return { options: options("speech-microphone"),
  why: page().includes("Using USB Headset: a headset: its microphone is nearest your mouth") };
""",
    )
    assert result == {
        "options": [
            ["auto", "Automatic (USB Headset)", True, False],
            ["default", "System default", False, False],
            ["USB Headset", "USB Headset", False, False],
            ["MacBook Air Microphone", "MacBook Air Microphone", False, False],
            ["BlackHole 2ch", "BlackHole 2ch (virtual)", False, False],
            [
                "Demo iPhone Microphone",
                "Demo iPhone Microphone (iPhone, only when chosen)",
                False,
                False,
            ],
        ],
        "why": True,
    }


def test_settings_puts_the_pill_back_in_its_place(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
H.routes["/api/pill/reset"] = () => ({ ok: true });
go("settings");
await H.advance(0);
const shown = nodes.page.innerHTML.includes('data-action="pill-reset"');
const button = { dataset: { action: "pill-reset" } };
await onClick({ target: { closest: (s) => (s === "[data-action]" ? button : null) } });
await H.advance(0);
return { shown, sent: H.sent("/api/pill/reset").length };
""",
    )
    assert result == {"shown": True, "sent": 1}


def test_the_live_transcript_says_who_on_the_call_spoke_and_names_stay(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const segments = [
  { start: 0, end: 2, text: "hello all", speaker: "you" },
  { start: 2, end: 4, text: "hi there", speaker: "them", voice: "them-1" },
  { start: 4, end: 6, text: "morning", speaker: "them", voice: "them-2" },
  { start: 6, end: 8, text: "still listening", speaker: "them" },
];
const voices = {
  "them-1": { name: null, seconds: 70, live: true, suggestion: { name: "Priya", match: 0.6 } },
  "them-2": { name: null, seconds: 12, live: true },
};
H.routes["/api/live"] = () => live("A", { segments, voices });
go("meetings");
await H.advance(0);
const html = region("mtg-lines").innerHTML + region("mtg-speakers").innerHTML;
const name = { dataset: { input: "live-voice-name", voice: "them-2" }, value: "Sam" };
await onChange({ target: name });
await H.advance(0);
return {
  speaker1: html.includes(">Speaker 1<small>"),
  speaker2: html.includes(">Speaker 2<small>"),
  them: html.includes(">Them<small>"),  // a line after what has been told apart so far
  card: html.includes('data-form="live-voice" data-voice="them-1"'),
  offer: html.includes('data-action="live-voice-accept" data-voice="them-1" data-name="Priya"'),
  sent: H.sent("/api/meeting/voices").map((r) => r.body),
};
""",
    )
    assert result["speaker1"] and result["speaker2"] and result["them"]
    assert result["card"] and result["offer"]
    assert result["sent"] == [{"voice": "them-2", "name": "Sam", "started_at": "A"}]


def test_one_voice_on_the_call_can_be_named_in_the_speakers_card(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const segments = [{ start: 2, end: 4, text: "hi there", speaker: "them", voice: "them-1" }];
const voices = { "them-1": { name: null, live: true } };
H.routes["/api/live"] = () => live("A", { segments, voices });
go("meetings");
await H.advance(0);
return {
  card: region("mtg-speakers").innerHTML.includes('data-form="live-voice"'),
  them: region("mtg-lines").innerHTML.includes(">Them<small>"),
};
""",
    )
    assert result == {"card": True, "them": True}


def test_telling_voices_apart_after_the_call_shows_how_many_and_how_far(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const v = { name: null, live: true };
return [
  tellingApart({ voices: { "them-1": v, "them-2": v, "them-3": v }, voices_progress: 0.4 }),
  tellingApart({ voices: { "them-1": v } }),
  tellingApart({}),
];
""",
    )
    assert result == [
        "Telling 3 voices apart… 40%",
        "Telling the voices on the call apart…",
        "Telling the voices on the call apart…",
    ]


def test_history_says_which_input_stopped_mid_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const at = "2026-12-07T12:04:00Z";
const mic = [{ input: "microphone", at, error: "Input/output error" }];
const call = [{ input: "call", at, error: null }];
return {
  meeting: detailCard(meeting(1, { metadata: { inputs_ended: mic } })),
  failed: detailCard(
    meeting(2, { status: "failed", audio_path: "/a.wav", metadata: { inputs_ended: mic } }),
  ),
  call: detailCard(meeting(3, { metadata: { inputs_ended: call } })),
  dictation: detailCard(meeting(4, { mode: "dictation", metadata: { inputs_ended: mic } })),
  none: detailCard(meeting(5)),
  clock: timeLabel(at),
};
""",
    )
    clock = result["clock"]
    assert f"Your microphone stopped at {clock}; the call kept recording." in result["meeting"]
    assert f"Your microphone stopped at {clock}; the call kept recording." in result["failed"]
    assert (
        f"The other side of the call stopped recording at {clock}; your microphone kept recording."
        in result["call"]
    )
    assert f"Your microphone stopped at {clock}." in result["dictation"]
    assert "stopped at" not in result["none"]


def test_history_says_how_much_of_a_recording_is_missing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const audio_missing = { recorded_seconds: 754.2, missing_seconds: 83.1, missing_percent: 11 };
return {
  short: detailCard(meeting(1, { metadata: { audio_missing } })),
  whole: detailCard(meeting(2)),
};
""",
    )
    assert "About 1 min 23 s of this recording’s 12 min 34 s was never captured" in result["short"]
    assert "never captured" not in result["whole"]


def test_notes_an_assistant_adds_show_up_and_are_kept(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const server = live("A", { notes: "- agenda" });
H.routes["/api/live"] = () => ({ ...server });
H.routes["/api/meeting/notes"] = ({ body }) => {
  server.notes = body.text;
  return { ok: true };
};
go("meetings");
await H.advance(0);
// An assistant adds a note (talkies mcp) while the page shows the meeting.
server.notes = "- agenda\\n\\n- Assistant: pricing agreed";
await loadLive();
updateMeetings();
const shown = notesBox().value;
type(shown + "\\n- mine");
await H.advance(700);
return { shown, saved: server.notes };
""",
    )
    assert result["shown"] == "- agenda\n\n- Assistant: pricing agreed"
    assert result["saved"] == "- agenda\n\n- Assistant: pricing agreed\n- mine"


LEFT = """
const place = (who, kind, extra = {}) =>
  ({ who, kind, stopped: false, count: 1, last: "2026-12-20T09:00:00+00:00", ...extra });
const trip = (id, who, extra = {}) => ({
  id, who, kind: "sent", via: "", why: "write_up", what: "", words: 12, times: 1, state: "done",
  at: "2026-12-20T09:00:00+00:00", until: "2026-12-20T09:00:00+00:00", items: [], ...extra,
});
let left = {
  since: "2026-12-01T10:00:00+00:00", because: "", days: 0, never: false, left: 0, places: [],
};
let trips = [];
H.routes["/api/left"] = () => ({ ok: true, ...left, trips, more: false });
const switches = () => ({ switches: { never_send: left.never } });
H.routes["/api/settings"] = () => ({ ok: true, settings: switches() });
H.routes["/api/options"] = ({ body }) => {
  left = { ...left, never: body.value };
  return { ok: true, settings: switches() };
};
const text = () => nodes.page.innerHTML.replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ");
"""


def test_what_left_says_nothing_since_when_and_what_it_cant_see(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LEFT
        + """
await refreshAll();
go("settings");
await H.advance(0);
const settings = text();
go("left");
await H.advance(0);
return { settings, page: text(), title: headerTitle(), line: leftLine() };
""",
    )
    assert "Nothing of yours has left this Mac since" in result["settings"]
    assert "Nothing Nothing you said, wrote or recorded has left this Mac since" in (result["page"])
    assert "2026" in result["page"] and "What left </h2>" not in result["page"]
    assert "What an assistant does next" in result["page"]
    assert "What you dictate into an app" in result["page"]
    assert result["title"] == "What left this Mac"
    assert 'data-page-link="left"' in result["line"]  # Home's


def test_what_left_lists_each_trip_with_its_item_and_how_it_ended(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LEFT
        + """
left = {
  ...left, left: 2,
  places: [place("Slack", "sent", { count: 2 }), place("Hugging Face", "fetched")],
};
const made = "2026-12-20T08:00:00+00:00";
trips = [
  trip(3, "Slack", { why: "send_to", what: "notes", via: "Team", state: "blocked" }),
  trip(2, "Slack", { state: "failed", items: [{ id: 5, made, title: "<b>Weekly</b>" }] }),
  trip(1, "Claude Code", {
    kind: "read", via: "MCP", what: "get_transcript", items: [{ id: 6, made, gone: true }],
  }),
];
go("left");
await H.advance(0);
const page = text();
const html = nodes.page.innerHTML;
trips = [trip(9, "Hugging Face", { kind: "fetched", what: "the speech model", words: 0 })];
await click({ action: "left-who", who: "Hugging Face" });
await H.advance(0);
const asked = H.requests.filter((r) => r.path === "/api/left").at(-1).query;
return { page, html, filtered: text(), asked };
""",
    )
    page = result["page"]
    assert "2 times" in page and "sent twice" in page
    assert "Stopped by Never send anything" in page
    assert "It went, but the answer was an error or never came" in page
    assert "Read a transcript" in page and "An item deleted since" in page
    assert 'data-action="open-item" data-id="5"' in result["html"]
    assert "<b>Weekly</b>" not in result["html"] and "&lt;b&gt;Weekly" in result["html"]
    assert "Nothing of yours was sent for these" in page
    assert "What Talkies asked for" in result["filtered"]
    assert "The speech model" in result["filtered"]
    assert result["asked"] == "who=Hugging+Face"


def test_what_left_says_so_when_what_it_was_about_couldnt_be_saved(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LEFT
        + """
left = { ...left, left: 1, places: [place("Anthropic", "sent")] };
const made = "2026-12-20T08:00:00+00:00";
const lost = { id: 0, made, lost: true };
const unsaved = { id: null, made, unsaved: true };
const said = {};
for (const [name, extra] of Object.entries({
  rewrite: { why: "rewrite", items: [lost] },
  chat: { why: "chat", items: [lost] },
  recording: { why: "chat", items: [unsaved] },
  edit: { why: "edit", state: "failed", items: [unsaved] },
  editing: { why: "edit", state: "going", items: [unsaved] },
})) {
  trips = [trip(1, "Anthropic", extra)];
  go("left");
  await loadTrips();
  updatePage();
  await H.advance(0);
  said[name] = text();
}
return said;
""",
    )
    assert "To rewrite a dictation · 12 words" in result["rewrite"]
    assert "The dictation itself couldn’t be saved" in result["rewrite"]
    assert "The recording itself couldn’t be saved" in result["chat"]
    assert "A recording that wasn’t saved, or is still going" in result["recording"]
    assert "The edit isn’t in History" in result["edit"]
    assert "isn’t in History" not in result["editing"] and "Under way" in result["editing"]


def test_never_send_anything_is_one_press_and_the_page_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LEFT
        + """
await refreshAll();
go("left");
await H.advance(0);
const button = { dataset: { action: "option", key: "never_send" }, on: "false",
  getAttribute() { return this.on; }, setAttribute(_name, value) { this.on = value; } };
await onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
await H.advance(0);
const sent = H.requests.filter((r) => r.path === "/api/options").map((r) => r.body);
const on = /aria-checked="true"[^>]*data-key="never_send"/.test(nodes.page.innerHTML);
goBack();
await H.advance(0);
return { sent, on, back: S.page, note: privacyNote(S.settings) };
""",
    )
    assert result["sent"] == [{"key": "never_send", "value": True}] and result["on"]
    assert result["back"] == "home"  # where it was opened from
    assert result["note"].startswith("Never send anything is on.")
    assert "Other apps" in result["note"]


def test_since_when_is_true_of_the_whole_day_it_names(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LEFT
        + """
await refreshAll();
const said = {};
for (const [name, extra] of Object.entries({
  began: {}, cleared: { because: "cleared" }, damaged: { because: "damaged" },
  quarter: { because: "kept", days: 90 }, year: { because: "kept", days: 365 },
  before: { because: "kept" },
  sent: { because: "kept", days: 90, left: 2, places: [place("Slack", "sent", { count: 2 })] },
})) {
  left = { ...left, because: "", days: 0, left: 0, places: [], ...extra };
  await loadLeft();
  const line = leftSentence();
  go("left");
  await H.advance(0);
  said[name] = { line, page: text() };
}
return { said, date: dateSince(left.since) };
""",
    )
    said, date = result["said"], result["date"]
    nothing = "Nothing of yours has left this Mac"
    assert said["began"]["line"] == f"{nothing} since {date}"
    assert "when Talkies began to keep this record" in said["began"]["page"]
    # Something may have left that same morning: the date alone would deny it, on Home too.
    assert said["cleared"]["line"] == f"{nothing} since you cleared the record on {date}"
    assert f"has left this Mac since you cleared the record on {date}." in said["cleared"]["page"]
    assert said["damaged"]["line"] == f"{nothing} since {date}, when a new record was begun"
    assert "The record before it was damaged and set aside." in said["damaged"]["page"]
    assert said["quarter"]["line"] == f"{nothing} in the last 90 days"
    assert said["year"]["line"] == f"{nothing} in the last year"
    assert said["before"]["line"] == f"{nothing} since {date}"
    assert said["sent"]["line"] == "Words of yours have left this Mac twice in the last 90 days"
    assert "have left this Mac in the last 90 days: sent twice." in said["sent"]["page"]
    for name in ("cleared", "quarter", "before"):
        assert "may have left, though nothing here says so" in said[name]["page"], name
        assert "when Talkies began" not in said[name]["page"], name
    assert f"Anything before {date}." in said["began"]["page"]


def test_the_record_is_cleared_once_it_is_confirmed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LEFT
        + """
const settings = () => ({ ...switches(), options: { left_retention_days: 0 } });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
let fails = false;
H.routes["/api/left"] = ({ method, body }) => {
  if (method === "POST") {
    if (fails) return { ok: false, error: "The record couldn’t be cleared: disk I/O error" };
    left = { ...left, left: 0, places: [], because: "cleared" };
    trips = [];
  }
  return { ok: true, ...left, trips, more: false };
};
await refreshAll();
go("left");
await H.advance(0);
const empty = text();
left = { ...left, left: 1, places: [place("Slack", "sent")] };
trips = [trip(1, "Slack")];
await loadTrips();
updatePage();
const posted = (r) => r.path === "/api/left" && r.method === "POST";
const posts = () => H.requests.filter(posted).map((r) => r.body);
const before = text();
await click({ action: "left-clear" });
const asked = text();
await click({ action: "left-clear-cancel" });
const cancelled = { text: text(), posts: posts() };
await click({ action: "left-clear" });
go("home");
await H.advance(0);
go("left"); // left and come back: it isn't still asking
await H.advance(0);
const back = text();
await click({ action: "left-clear-confirm" });
const unasked = posts();
fails = true;
await click({ action: "left-clear" });
await click({ action: "left-clear-confirm" });
await H.advance(0);
const failed = text();
fails = false;
await click({ action: "left-clear" });
await click({ action: "left-clear-confirm" });
await H.advance(0);
return { empty, before, asked, cancelled, back, unasked, failed, posts: posts(), after: text() };
""",
    )
    assert "Clear the record" not in result["empty"]  # there is nothing to clear
    assert "Keeps each line for" in result["empty"] and "Always" in result["empty"]
    assert "Clear the record…" in result["before"] and "Cancel" not in result["before"]
    assert "doesn’t call back anything that was sent" in result["asked"]
    assert "except for a send still under way" in result["asked"]
    assert result["cancelled"]["posts"] == [] and "Cancel" not in result["cancelled"]["text"]
    assert "Clear the record?" not in result["back"] and result["unasked"] == []
    row = "To write up notes · 12 words"
    assert row in result["before"]
    assert row in result["failed"] and "since you cleared" not in result["failed"]
    assert result["posts"] == [{"action": "clear"}, {"action": "clear"}]
    assert row not in result["after"]
    assert "since you cleared the record on" in result["after"]


def test_a_record_that_cant_be_opened_is_said(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LEFT
        + """
left = { unreadable: "disk I/O error", never: false };
trips = undefined;
go("left");
await H.advance(0);
return text();
""",
    )
    assert "The record can’t be opened" in result and "disk I/O error" in result


def test_never_send_shows_local_search_results_without_asking_the_cloud(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + """
H.routes["/api/meetings/ask"] = () => ({ ok: true, answer: null, preview: true,
  model: { model: "Claude", cloud: true }, sources: [source("M1", 11, { lines: [
    said("L2", "M1", 11, 65, "Daniel", "We release on the third.") ] })] });
go("meetings");
await H.advance(0);
S.settings = { switches: { never_send: true } };
updateAskMeetings();
const before = answerText();
typeQuestion("When will we release?");
await submitQuestion();
return { before, after: answerText(), requests: H.sent("/api/meetings/ask").map(r => r.body) };
""",
    )
    assert "Never send anything" in result["before"]
    assert "sent to Anthropic" not in result["before"]
    assert "We release on the third." in result["after"]
    assert "Never send anything" in result["after"]
    assert result["requests"] == [{"question": "When will we release?", "preview": True}]


@pytest.mark.parametrize("initially_blocked", [True, False])
def test_switching_privacy_during_meeting_search_never_upgrades_it_to_a_cloud_request(
    tmp_path: Path, initially_blocked: bool
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ASK_MEETINGS
        + f"const initial = {json.dumps(initially_blocked)};"
        + """
let finish;
const found = { ok: true, preview: true, model: { model: "Claude", cloud: true },
  answer: null, sources: [source("M1", 11, { lines: [
    said("L2", "M1", 11, 65, "Daniel", "Release planned for Friday.") ] })] };
H.routes["/api/meetings/ask"] = ({ body }) => body.preview
  ? new Promise(resolve => { finish = resolve; }) : found;
go("meetings");
await H.advance(0);
S.settings = { switches: { never_send: initial } };
typeQuestion("When will we release?");
const button = goText();
const request = submitQuestion();
await H.advance(0);
S.settings.switches.never_send = !initial;
finish(found);
await request;
return { button, text: answerText(), requests: H.sent("/api/meetings/ask").map(r => r.body) };
""",
    )
    assert result["requests"] == [{"question": "When will we release?", "preview": True}]
    assert "Release planned for Friday." in result["text"]
    assert ("Never send anything" in result["text"]) is not initially_blocked
    assert (">Search<" in result["button"]) is initially_blocked
