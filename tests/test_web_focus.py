"""The window by keyboard and by dictation alone: nothing being typed, focused or read is taken
away when a page is drawn again (web/js/draw.js), and what happens is said to a screen reader."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_web_app import run_page

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node runs the window's script"
)

# Settings with a transform to write, a service that can be told what it is doing, and the ways a
# user leaves a field and sends a form.
SETTINGS = """
let service = { state: "idle" }, count = 5;
let settings = { replacements: [], snippets: [], named_transforms: [], switches: { paste: true },
  options: { meeting_detection: "notify", max_dictation_minutes: 10 } };
H.routes["/api/health"] = () => ({ ok: true, service, build: "b1" });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count, by_status: {} } });
H.routes["/api/settings"] = () => ({ ok: true, settings });
const page = () => nodes.page.innerHTML;
const field = (name = "tx-text") => nodes.page.querySelector(`[data-input="${name}"]`);
const beat = async () => { await poll(); await H.advance(0); };
const write = (box, value) => { box.value = value; onInput({ target: box }); };
const leave = async (to = document.body) => {
  document.activeElement = to;
  nodes.page.listeners.focusout.forEach((callback) => callback({}));
  await H.advance(0);
};
await loadSettings();
go("settings");
await H.advance(0);
await beat();
"""

DICTATIONS = """
const item = (id) => ({ id, mode: "dictation", status: "pasted", text: `Ship it ${id}`,
  raw_text: "", words: 3, duration_seconds: 125, audio_path: "x.wav",
  created_at: "2026-12-23T10:00:00+05:30", metadata: {} });
let items = Array.from({ length: 40 }, (_, i) => item(100 - i)), count = 40;
H.routes["/api/history"] = () => ({ ok: true, items });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count, by_status: {} } });
const row = (id) => region("list").querySelector(`[data-action="select"][data-id="${id}"]`);
const pane = () => region("detail");
const press = (target) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? target : null) } });
go("history");
await H.advance(0);
await poll();
await H.advance(0);
"""


def test_an_instruction_can_be_dictated_into_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const box = field();
box.focus();
const kept = [];
const check = () => kept.push(field() === box && document.activeElement === box);
service = { state: "recording", mode: "dictation" }; await beat(); check();
service = { state: "idle", busy: true }; await beat(); check();
write(box, "Make it a short, friendly email"); // pasted
service = { state: "idle" }; count = 6; await beat(); check();
settings = { ...settings, options: { ...settings.options, max_dictation_minutes: 20 } };
await loadSettings(); await H.advance(0); check(); // changed in another window
const before = page();
await leave();
return { kept, text: field().value, again: field() !== box, changed: before !== page() };
""",
    )
    assert result == {
        "kept": [True] * 4,
        "text": "Make it a short, friendly email",
        # What waited is drawn once the field is left, with what was typed in it.
        "again": True,
        "changed": True,
    }


def test_a_form_sent_with_enter_shows_its_answer_with_the_cursor_where_it_was(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
write(field("tx-name"), "Email");
write(field(), "Make it an email");
updatePage();
const box = field();
box.focus();
box.setSelectionRange(4, 7);
// The form is sent from the field: what the service says is shown at once.
submitted = box;
S.txState = "That name is taken";
updatePage();
submitted = null;
const refused = { said: page().includes("That name is taken"), text: field().value,
  focused: document.activeElement === field(),
  at: [field().selectionStart, field().selectionEnd] };
// Saved: the form is empty again, though the field still shows what was typed.
submitted = field();
S.tx = { name: "", text: "", key: "", editing: "" };
updatePage();
submitted = null;
return { refused, saved: field().value, focused: document.activeElement === field() };
""",
    )
    assert result["refused"] == {
        "said": True,
        "text": "Make it an email",
        "focused": True,
        "at": [4, 7],
    }
    assert result["saved"] == "" and result["focused"]


def test_a_calendar_address_being_typed_survives_a_redraw(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
settings = { ...settings, calendar: { names: true, source: "ics", address: "" } };
await loadSettings(); await H.advance(0);
write(field("calendar-ics"), "/home/me/work.ics");
const unsaved = hasUnsavedWork();
service = { state: "recording", mode: "dictation" }; await beat();
const typed = field("calendar-ics").value;
H.routes["/api/options"] = () => ({ ok: false, error: "No such file" });
await setCalendar("calendar_ics", typed);
const refused = field("calendar-ics").value;
H.routes["/api/options"] = () => ({ ok: true, settings });
await setCalendar("calendar_ics", typed);
return { unsaved, typed, refused, saved: field("calendar-ics").value };
""",
    )
    assert result == {
        "unsaved": True,
        "typed": "/home/me/work.ics",
        "refused": "/home/me/work.ics",
        "saved": "",
    }


def test_opening_a_dictation_leaves_the_keyboard_on_its_row(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DICTATIONS
        + """
const CONTROL = /<(button|input|select|textarea|summary|a href)\\b[^>]*>|<span[^>]*tabindex="0"/g;
const stops = (html) => (html.match(CONTROL) || [])
  .filter((tag) => !tag.includes('tabindex="-1"') && !tag.includes("disabled")).length;
row(95).focus();
await press(row(95));
await H.advance(0);
const opened = { sel: S.sel, focused: document.activeElement === row(95) };
// Another dictation arrives: still on it, one row further down.
items = [item(101), ...items]; count = 41;
await poll(); await H.advance(0);
const later = document.activeElement === row(95);
const list = region("list").innerHTML;
const after = list.split('data-id="95"')[1];
const before = pane().innerHTML.split('data-action="copy"')[0];
return { opened, later, rows: (list.match(/data-action="select"/g) || []).length,
  toTheCopy: stops(after) + stops(before) + 1 };
""",
    )
    assert result["opened"] == {"sel": 95, "focused": True} and result["later"]
    # The list is one stop for Tab: the pane's Copy was 43 away.
    assert result["rows"] == 41 and result["toTheCopy"] <= 8


def test_the_arrow_keys_move_among_historys_rows(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DICTATIONS
        + """
const list = region("list");
const rows = items.map((one) => row(one.id));
list.querySelectorAll = () => rows;
const key = (name) => {
  const target = document.activeElement;
  let taken = false;
  target.closest = (sel) => (sel === '[data-action="select"]' ? target : null);
  onKey({ key: name, target, preventDefault: () => { taken = true; } });
  return [Number(document.activeElement.dataset.id), taken];
};
rows[0].focus();
const keys = ["ArrowDown", "ArrowDown", "ArrowUp", "End", "ArrowDown", "Home", "ArrowUp", "a"];
return { moves: keys.map(key), sel: S.sel };
""",
    )
    ids = [[99, True], [98, True], [99, True], [61, True], [61, True], [100, True], [100, True]]
    assert result == {"moves": [*ids, [100, False]], "sel": 100}


def test_a_word_being_fixed_stays_when_a_dictation_arrives(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DICTATIONS
        + """
S.editing = true;
updateHistory();
const box = pane().querySelector('[data-input="draft"]');
box.focus();
box.value = "Ship it on Tuesday";
onInput({ target: box });
items = [item(101), ...items]; count = 41;
await poll(); await H.advance(0);
return { same: pane().querySelector('[data-input="draft"]') === box,
  focused: document.activeElement === box, text: box.value };
""",
    )
    assert result == {"same": True, "focused": True, "text": "Ship it on Tuesday"}


def test_the_banner_is_said_once(tmp_path: Path) -> None:
    drawn = run_page(
        tmp_path,
        """
const service = { state: "idle", call_unrecorded: { app: "Zoom" } };
H.routes["/api/health"] = () => ({ ok: true, service, build: "b1" });
let drawn = 0;
const html = Object.getOwnPropertyDescriptor(H.El.prototype, "innerHTML");
Object.defineProperty(nodes.banner, "innerHTML", {
  get() { return html.get.call(this); },
  set(value) { drawn += 1; html.set.call(this, value); },
});
for (let i = 0; i < 15; i += 1) { await poll(); await H.advance(0); }
return drawn;
""",
    )
    assert drawn == 1  # a minute of a call; it was drawn 15 times


def test_a_recording_is_moved_through_with_the_keys_of_a_slider(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DICTATIONS
        + """
const html = pane().innerHTML;
Object.assign(nodes.player, { readyState: 1, duration: 125, currentTime: 0 });
S.playerFor = S.sel;
const target = { dataset: { action: "seek" } };
const at = {};
const keys = ["ArrowRight", "ArrowUp", "ArrowLeft", "PageUp", "End", "ArrowRight", "PageDown",
  "Home", "ArrowDown"];
for (const key of keys) {
  onKey({ key, target, preventDefault() {} });
  await H.advance(0);
  at[key] = [...(at[key] || []), nodes.player.currentTime];
}
return { at, slider: html.match(/<span class="w"[^>]*>/)[0],
  said: [placeInWords(65, 3725), placeInWords(0, 60), placeInWords(1, 0)] };
""",
    )
    assert result["at"] == {
        "ArrowRight": [5, 125],
        "ArrowUp": [10],
        "ArrowLeft": [5],
        "PageUp": [35],
        "End": [125],
        "PageDown": [95],
        "Home": [0],
        "ArrowDown": [0],
    }
    assert 'role="slider" tabindex="0"' in result["slider"]
    assert 'aria-valuetext="0 seconds of 2 minutes 5 seconds"' in result["slider"]
    assert result["said"] == [
        "1 minute 5 seconds of 1 hour 2 minutes 5 seconds",
        "0 seconds of 1 minute",
        "1 second",
    ]


def test_only_what_is_new_in_a_live_transcript_is_announced(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const line = (i, text = `line ${i}`) =>
  ({ speaker: i % 2 ? "you" : "them", start: i * 8, end: i * 8 + 7, text });
let segments = [line(0), line(1)];
H.routes["/api/live"] = () => ({ ok: true, active: true, mode: "meeting", elapsed: 9, segments,
  started_at: "2026-12-23T10:00:00+05:30", partial_segments: [], voices: {} });
go("live"); await H.advance(0);
const said = () => region("lp-said").textContent;
const next = async () => { await loadLive(); updatePage(); };
await next();
const out = { opened: said() };
segments = [...segments, line(2, "Ship on Tuesday")]; await next();
out.one = said();
await next();
out.same = said();
segments = [...segments, line(3, "Fine"), line(4, "Good")]; await next();
out.two = said();
let words = 0;
for (let i = 5; i < 80; i += 1) {
  segments = [...segments, line(i)];
  await next();
  words += said().split(" ").length;
}
out.words = words;
out.live = nodes.page.innerHTML.match(/<[^>]*data-region="lp-(lines|said)"[^>]*>/g);
return out;
""",
    )
    # What was said before the panel opened can be read there; it isn't read out.
    assert result["opened"] == ""
    assert result["one"] == result["same"] == "Them: Ship on Tuesday"
    assert result["two"] == "You: Fine Them: Good"
    assert result["words"] == 75 * 3  # each line once, with who said it
    lines, said = result["live"]
    assert "aria-live" not in lines and 'aria-live="polite"' in said


def test_an_error_stays_until_it_is_dismissed_or_replaced(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const attributes = {};
nodes.toast.setAttribute = (name, value) => { attributes[name] = value; };
const shown = () => !nodes.toast.hidden && nodes.toast.textContent;
window.webkit = undefined; // in a browser
showToast("Couldn’t save that", "error");
const said = { ...attributes };
await H.advance(60000);
const later = shown();
nodes.toast.listeners.click.forEach((callback) => callback({ target: { closest: () => ({}) } }));
const dismissed = shown();
showToast("Couldn’t save that", "error");
showToast("Saved");
const replaced = [shown(), attributes.role];
await H.advance(3000);
return { said, later, dismissed, replaced, gone: shown() };
""",
    )
    assert result == {
        "said": {"role": "alert", "aria-live": "assertive"},
        "later": "Couldn’t save that",
        "dismissed": False,
        "replaced": ["Saved", "status"],
        "gone": False,
    }


def test_a_click_reaches_its_button_before_what_waited_is_drawn(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const box = field();
box.focus();
write(box, "Make it an email");
service = { state: "recording", mode: "dictation" }; await beat();
pressedAt = Date.now(); // the button goes down, and the field loses the focus
await leave();
const down = field() === box;
pressedAt = 0; // and up
drawWaiting();
await H.advance(0);
return { down, up: field() === box, text: field().value };
""",
    )
    assert result == {"down": True, "up": False, "text": "Make it an email"}


def test_a_choice_the_service_refused_goes_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
H.routes["/api/options"] = () => ({ ok: false, error: "Not while recording" });
const drawn = page();
// The select shows the new choice, though the page's own HTML for it hasn't changed.
nodes.page.fields = [{ options: [{ defaultSelected: true }, {}], selectedIndex: 1 }];
let times = 0;
const html = Object.getOwnPropertyDescriptor(H.El.prototype, "innerHTML");
Object.defineProperty(nodes.page, "innerHTML", {
  get() { return html.get.call(this); },
  set(value) { times += 1; nodes.page.fields = []; html.set.call(this, value); },
});
await setValue("meeting_detection", "off");
const refused = times;
updatePage();
return { refused, again: times - refused, same: page() === drawn,
  said: H.posted.filter((one) => one.toast).at(-1).toast };
""",
        search="?shell=native",
    )
    assert result == {
        "refused": 1,
        "again": 0,
        "same": True,
        "said": {"text": "Not while recording", "tone": "error"},
    }


def test_a_narrow_window_keeps_the_place_and_the_keys_in_its_list(tmp_path: Path) -> None:
    """Back from a dictation, the list was at its top with the keyboard nowhere, Esc did nothing,
    and F and Backspace on a row did nothing without a word."""

    result = run_page(
        tmp_path,
        DICTATIONS
        + """
H.narrow = true;
updateHistory();
// The page the tests have finds one element at a time, by its data: the rows and the pane are:
const drawnRow = (id) => {
  const one = row(id);
  one.closest = (what) => (what.startsWith("[data-action") ? one : null);
  return one;
};
region("list").querySelectorAll = () => items.map((one) => drawnRow(one.id));
const inside = new H.El("div");
inside.className = "det";
const found = pane().querySelector.bind(pane());
pane().querySelector = (what) => (what === ".det" ? inside : found(what));
const at = () => document.activeElement?.dataset?.id || document.activeElement?.className || "";
const key = (key, target = document.activeElement) => {
  const event = { key, target, preventDefault() { this.defaultPrevented = true; } };
  itemKey(event);
  return Boolean(event.defaultPrevented);
};
const out = {};
goToRow(3);
out.row = [S.sel, S.reading];
nodes.scroller.scrollTop = 180;
showItem(S.sel);
out.opened = [S.reading, at(), nodes.scroller.scrollTop];
key("Escape");
out.back = [S.reading, at(), nodes.scroller.scrollTop];
goToRow(5);
key("f");
out.fixing = [S.reading, S.editing, S.sel];
stopEditing(shownItem());
key("Escape", document.body);
out.returnOpensIt = key("Enter", drawnRow(95)); // the row's own button does
// One already discarded: the question before it goes for good is asked where it can be seen.
S.hist.items.find((one) => one.id === 95).status = "cancelled";
goToRow(5);
key("Backspace");
await H.advance(0);
out.asked = [S.reading, S.deleting];
return out;
""",
    )
    assert result == {
        "row": [97, False],
        "opened": [True, "det", 0],
        "back": [False, "97", 180],
        "fixing": [True, True, 95],
        "returnOpensIt": False,
        "asked": [True, 95],
    }


def test_a_long_dictation_has_a_short_name_for_a_screen_reader(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DICTATIONS
        + """
const long = { ...item(7), text: "One more word ".repeat(90), app_name: "Slack" };
const name = (html) => (/ aria-label="([^"]*)"/.exec(html) || [])[1] || "";
const said = name(histRow(long, { selectable: true }));
return { short: name(histRow(item(8), { selectable: true })), begins: said.slice(0, 27),
  whole: said.length < 200, app: said.includes("Slack") };
""",
    )
    assert result == {
        "short": "",
        "begins": "One more word One more word",
        "whole": True,
        "app": True,
    }


def test_a_page_that_opens_has_the_keyboard_and_says_its_name(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const meeting = { id: 7, mode: "meeting", status: "saved", text: "hello", words: 1,
  duration_seconds: 60, created_at: new Date().toISOString(), metadata: { title: "Pilot" } };
H.routes["/api/history"] = () => ({ ok: true, items: [meeting] });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: meeting });
const at = () => (document.activeElement === nodes.page ? "page" : document.activeElement.tag);
const seen = [[at(), document.title]]; // as the window opens nobody has pressed anything
go("meetings");
await H.advance(0);
document.activeElement = document.body;
go("meeting-7");
await H.advance(0);
seen.push([at(), document.title]);
const button = new H.El("button"); // somebody who is in the sidebar stays there
button.focus();
go("insights");
await H.advance(0);
seen.push([at(), document.title]);
return seen;
""",
    )
    assert result == [
        ["body", "Talkies"],
        ["page", "Pilot, Talkies"],
        ["button", "Insights, Talkies"],
    ]


def test_escape_in_find_gives_the_keyboard_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const meeting = { id: 7, mode: "meeting", status: "saved", text: "hello", words: 1,
  duration_seconds: 60, created_at: new Date().toISOString(),
  metadata: { title: "Pilot", segments: [{ start: 0, end: 2, text: "hello", speaker: "you" }] } };
H.routes["/api/history"] = () => ({ ok: true, items: [meeting] });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: meeting });
go("meeting-7");
await H.advance(0);
const share = Object.assign(new H.El("button"), { isConnected: true });
share.focus();
openFind();
const inField = document.activeElement.dataset.input;
closeFind();
const back = document.activeElement === share;
document.activeElement = document.body;
openFind();
closeFind();
return [inField, back, document.activeElement === nodes.page];
""",
    )
    assert result == ["mt-find", True, True]


def test_an_error_that_is_closed_gives_the_keyboard_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const row = Object.assign(new H.El("button"), { isConnected: true });
showToast("It went wrong", "error");
const dismiss = nodes.toast.querySelector('[data-x="1"]') || new H.El("button");
nodes.toast.children.set("dismiss", dismiss);
beforeToast = row;
dismiss.focus();
closeToast();
return [nodes.toast.hidden, document.activeElement === row];
""",
    )
    assert result == [True, True]


def test_buttons_that_stand_in_every_row_say_which_row_they_are_for(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const day = { added: new Set([2]), open: new Set(), items: [] };
const names = (html) => [...html.matchAll(/aria-label="([^"]*)"/g)].map((found) => found[1]);
const marks = ["No source found"];
const part = (id, out) => ({ id, out, own: false, marks, html: `<b>${id}</b> ships` });
return [
  ...names(dayLine({ id: 1, text: "Ship the release" }, day)),
  ...names(dayLine({ id: 2, title: "Standup", text: "x" }, day)),
  ...names(shareMarks({ parts: [part("One", false), part("Two", true)] })),
];
""",
    )
    assert result == [
        "Add to the update: Ship the release",
        "Leave out of the update: Standup",
        "Leave out: One ships",
        "Put back: Two ships",
    ]
