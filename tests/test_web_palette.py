"""The palette (⌘K), the window's keys and the sheet of keyboard shortcuts: web/js/palette.js,
commands.js and finding.js, run in node (see test_web_app.py)."""

from pathlib import Path

import pytest
from test_web_app import run_page

MAC = "?shell=native"

# What a person does: a key anywhere in the window, a letter in the palette's field. The palette
# hears its own keys first, as an event does on its way up to the document.
HANDS = """
const host = document.querySelector("#palette");
const key = (name, extra = {}) => {
  const event = {
    key: name, code: "", metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
    defaultPrevented: false, stopped: false, target: document.activeElement,
    preventDefault() { event.defaultPrevented = true; },
    stopPropagation() { event.stopped = true; },
    ...extra,
  };
  if (PALETTE.isOpen()) host.listeners.keydown.forEach((heard) => heard(event));
  if (!event.stopped) onWindowKey(event);
  return event.defaultPrevented;
};
const mod = (name, extra = {}) => key(name, { metaKey: true, ...extra });
const field = () => host.querySelector('[data-part="field"]');
const typed = (text) => {
  field().value = text;
  host.listeners.input.forEach((heard) => heard({}));
};
const ids = () => PALETTE.rows().map((row) => row.id);
const names = () => PALETTE.rows().map((row) => (row.name.html ?? row.name));
const nothing = { ok: true, titled: [], said: [], total: 0 };
const said = (id, extra = {}) => ({
  id, mode: "dictation", title: "", app_name: "Slack", created_at: "2026-12-20T10:00:00+05:30",
  begins: `words ${id}`, ...extra,
});
H.routes["/api/find"] = () => nothing;
H.routes["/api/modes"] = () => ({
  ok: true, default: "Everyday", next: null, modes: [{ name: "Everyday" }, { name: "Exact" }],
});
const speech = {
  ok: true, language: "auto", languages: [], microphone: "auto", microphones: ["Studio mic"],
  models: [], model: "auto",
};
H.routes["/api/speech"] = () => speech;
"""


def palette(tmp_path: Path, scenario: str, search: str = MAC) -> object:
    return run_page(tmp_path, HANDS + scenario, search=search)


def test_command_k_opens_the_palette_and_gives_the_cursor_back(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
go("history");
await H.advance(0);
const search = new H.El("input");
search.type = "text";
search.focus();
search.setSelectionRange(2, 4);
const seen = [];
const back = () => document.activeElement === search;
const look = () => seen.push([PALETTE.isOpen(), back(), nodes.app.inert]);
mod("k");
look();
key("Escape");
look();
search.setSelectionRange(0, 0);
mod("k");
mod("k");
look();
return seen;
""",
    )
    assert result == [[True, False, True], [False, True, False], [False, True, False]]


def test_other_names_find_a_command(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
S.hist.items = [{ id: 7, mode: "dictation", status: "pasted", text: "hello", metadata: {} }];
S.sel = 7;
go("history");
await H.advance(0);
S.hist.items = [{ id: 7, mode: "dictation", status: "pasted", text: "hello", metadata: {} }];
S.sel = 7;
S.settings = { replacements: [], snippets: [], background: "rich", switches: {} };
mod("k");
await H.advance(0);
const first = {};
const all = ["dark", "trash", "insights", "vocabulary", "rvn", "updats", "pric", "zzzz"];
for (const text of all) {
  typed(text);
  first[text] = ids()[0] || "";
}
typed("updats"); // nearly a name: under what was said, once that is known
await H.advance(1000);
first.later = ids()[0];
return first;
""",
    )
    assert result == {
        "dark": "background",
        "trash": "discard",
        "insights": "page insights",
        "vocabulary": "word",
        "rvn": "note",  # Record a Voice Note
        "updats": "",
        "later": "updates",
        "pric": "",  # on its way to "price": not taken for a slip in "privacy"
        "zzzz": "",
    }


def test_heard_and_meant_with_an_arrow_teach_a_word_at_once(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const sent = [];
H.routes["/api/replacements"] = ({ body }) => {
  sent.push(body);
  return { ok: true, settings: { ...S.settings, replacements: [body] } };
};
S.settings = { replacements: [], snippets: [], switches: {} };
S.notesModel = { model: "llama3.2" };
mod("k");
await H.advance(0);
typed("plim see ->"); // half of it: nothing to add yet
const half = ids();
typed("plim see -> Plimsy");
await H.advance(1000);
const [first, last] = [PALETTE.rows()[0].name, ids().at(-1)];
key("Enter");
await H.advance(0);
mod("k");
S.offline = true;
typed("plim see → Plimsy");
return { half, first, last, sent, words: S.settings.replacements, offline: ids()[0] };
""",
    )
    assert result["half"] == ["ask"]
    assert result["first"] == "When it hears “plim see”, write “Plimsy”"
    assert result["last"] == "ask"
    assert result["sent"] == [{"phrase": "plim see", "replacement": "Plimsy"}]
    assert result["words"] == result["sent"]
    assert result["offline"] != "teach"


def test_a_page_s_exact_name_comes_before_a_command_that_mentions_it(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
mod("k");
typed("history");
return ids()[0];
""",
    )
    assert result == "page history"


def test_what_is_used_more_comes_first_among_equals(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
mod("k");
typed("record");
const before = ids().slice(0, 2);
usedCommand("meeting");
typed("recor");
return { before, after: ids().slice(0, 2) };
""",
    )
    assert result == {"before": ["note", "meeting"], "after": ["meeting", "note"]}


def test_recordings_come_under_the_commands_and_move_none_of_them(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
H.routes["/api/find"] = () => ({ ...nothing, said: [said(3)], total: 1 });
mod("k");
typed("note");
const before = ids();
const lit = PALETTE.lit().id;
await H.advance(100);
return {
  above: JSON.stringify(ids().slice(0, before.length)) === JSON.stringify(before),
  last: ids().at(-1), same: PALETTE.lit().id === lit,
};
""",
    )
    assert result == {"above": True, "last": "item 3", "same": True}


def test_return_before_the_answer_waits_for_it(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const opened = [];
openItem = (id) => opened.push(id);
H.routes["/api/find"] = () => ({ ...nothing, said: [said(5), said(6)], total: 2 });
mod("k");
typed("qqxx");
key("Enter");
const early = [...opened];
await H.advance(100);
return { early, opened, open: PALETTE.isOpen() };
""",
    )
    assert result == {"early": [], "opened": [5], "open": False}


def test_an_answer_to_what_was_typed_before_is_dropped(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
let answerFirst;
const one = (id) => ({ ...nothing, said: [said(id)], total: 1 });
H.routes["/api/find"] = ({ query }) =>
  query.get("query") === "qqx"
    ? new Promise((done) => { answerFirst = () => done(one(1)); })
    : one(2);
mod("k");
typed("qqx");
await H.advance(100);
typed("qqxx");
await H.advance(100);
answerFirst();
await H.advance(100);
return ids();
""",
    )
    assert result == ["item 2"]


def test_a_row_chosen_while_the_answer_is_coming_stays_what_return_takes(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
H.routes["/api/find"] = ({ query }) =>
  ({ ...nothing, said: query.get("query") === "qqx" ? [said(1), said(2)] : [said(9)], total: 1 });
mod("k");
typed("qqx");
await H.advance(100);
typed("qqxx");
key("ArrowDown");
key("ArrowDown");
const chosen = PALETTE.lit().id;
await H.advance(100);
return [chosen, PALETTE.lit().id, ids()];
""",
    )
    assert result == ["item 2", "item 2", ["item 2", "item 9"]]


def test_the_words_found_are_marked_and_the_rest_is_escaped(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
H.routes["/api/find"] = () => ({
  ...nothing, total: 1,
  said: [said(3, { found: { where: "words", passage: ["a <b> ", "price", " & more"] } })],
});
mod("k");
typed("qqprice");
await H.advance(100);
return names();
""",
    )
    assert result == ["a &lt;b&gt; <mark>price</mark> &amp; more"]


def test_more_than_fits_leads_to_history_with_the_same_words(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
H.routes["/api/find"] = () => ({ ...nothing, said: [said(3)], total: 40 });
mod("k");
typed("qqprice");
await H.advance(100);
const row = PALETTE.rows().at(-1);
PALETTE.take(row);
await H.advance(300);
const asked = H.requests.filter((one) => one.path === "/api/history").at(-1);
return { name: row.name, page: S.page, asked: new URLSearchParams(asked.query).get("query") };
""",
    )
    assert result == {"name": "Show all 40 in History", "page": "history", "asked": "qqprice"}


def test_settings_are_found_in_the_rows_as_they_are_drawn(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
return drawnSettings(`<div class="sh" data-region="group Sound"><h2>Sound &amp; cues</h2></div>
  <div class="grp"><div class="fr"><span><b>Plays a sound</b>
  <span class="s">When it <i>starts</i></span></span>
  <button data-action="toggle" data-key="sound_cues"></button></div>
  <div class="fr wide"><span><b>Volume</b></span>
  <select data-input="volume"></select></div></div>`);
""",
    )
    assert result == [
        {
            "name": "Plays a sound",
            "group": "Sound & cues",
            "about": "When it starts",
            "key": "sound_cues",
        },
        {"name": "Volume", "group": "Sound & cues", "about": "", "key": "volume"},
    ]


def test_ask_is_the_last_row_only_when_a_model_can_answer(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
mod("k");
await H.advance(0);
S.notesModel = null;
typed("what did we decide");
await H.advance(100);
const without = ids();
S.notesModel = { model: "llama3.2" };
typed("what did we decide?");
await H.advance(100);
const local = PALETTE.rows().at(-1);
S.notesModel = { model: "big", cloud: true, destination: "OpenAI" };
typed("what did we decide");
const cloud = PALETTE.rows().at(-1).aside;
return { without, name: local.name, local: local.aside, cloud };
""",
    )
    assert result == {
        "without": [],
        "name": "Ask your meetings: “what did we decide?”",
        "local": "llama3.2, on this Mac",
        "cloud": "Asks before sending to OpenAI",
    }


def test_a_command_that_needs_to_know_which_asks_in_a_second_step(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
H.routes["/api/modes/next"] = () => ({ ok: true });
await loadModes();
mod("k");
typed("switch mode");
key("Enter");
const which = names();
key("Escape");
const back = PALETTE.isOpen();
typed("exact");
const direct = PALETTE.rows().find((row) => row.name === "Exact");
return { which, back, detail: direct?.detail };
""",
    )
    assert result == {
        "which": ["Everyday", "Exact"],
        "back": True,
        "detail": "Next dictation",
    }


@pytest.mark.parametrize(
    ("search", "pressed"),
    [
        (MAC, {"2": "history", ",": "settings", "3": "notes"}),
        # A browser's own: its tabs, its settings.
        ("", {"2": "home", ",": "home", "3": "home"}),
    ],
)
def test_the_window_s_keys_open_its_pages(
    tmp_path: Path, search: str, pressed: dict[str, str]
) -> None:
    result = palette(
        tmp_path,
        """
const pages = {};
for (const name of ["2", ",", "3"]) {
  go("home");
  await H.advance(0);
  mod(name);
  await H.advance(0);
  pages[name] = S.page;
}
return pages;
""",
        search=search,
    )
    assert result == pressed


def test_a_question_mark_in_a_field_is_only_typed(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const box = new H.El("input");
box.type = "text";
box.focus();
const inField = [key("?", { shiftKey: true }), SHEET.isOpen()];
document.activeElement = document.body;
return [...inField, key("?", { shiftKey: true }), SHEET.isOpen()];
""",
    )
    assert result == [False, False, True, True]


@pytest.mark.parametrize(("search", "shown"), [(MAC, True), ("", False)])
def test_the_sheet_names_only_keys_that_work_here(tmp_path: Path, search: str, shown: bool) -> None:
    result = palette(
        tmp_path,
        """
const groups = Object.fromEntries(sheetGroups());
const all = Object.values(groups).flat().map(([name]) => name);
const has = (name) => all.includes(name);
return [Boolean(groups.Pages), has("Transcribe a file"), has("Find a command or a recording")];
""",
        search=search,
    )
    assert result == [shown, shown, True]


def test_no_two_commands_share_a_key_or_a_name_in_the_table(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const twice = (list) => list.filter((one, at) => list.indexOf(one) !== at);
const all = allCommands();
return [twice(all.map((one) => one.id)), twice(all.flatMap((one) => one.keys || []))];
""",
    )
    assert result == [[], []]


def test_places_are_kept_by_their_ids_alone(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const store = new Map();
window.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
wentToItem(said(4, { mode: "meeting", title: "Redundancies", begins: "between us" }));
wentTo("modes");
mod("k");
return { rows: names().slice(-2), written: JSON.stringify([...store.values()]) };
""",
    )
    assert isinstance(result, dict)
    assert result["rows"] == ["Modes", "Redundancies"]
    assert "Redundancies" not in result["written"]
    assert "between us" not in result["written"]


def test_settings_in_panes_and_the_list_s_keys_are_taken_from_their_owners(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const shown = [];
globalThis.SETTING_WORDS = { background: "theme dark" };
globalThis.showSetting = (id) => shown.push(id);
globalThis.settingRows = () => [
  { id: "background", title: "Background", detail: "Behind the pages", paneName: "General" },
];
globalThis.keyName = (key) => key.toUpperCase();
globalThis.itemCommands = () => [{ action: "edit", name: "Fix a word", key: "f" }];
S.page = "history";
S.hist.items = [{ id: 7, mode: "dictation", status: "pasted", text: "hello", metadata: {} }];
S.sel = 7;
mod("k");
typed("theme");
const row = PALETTE.rows().find((one) => one.id === "setting background");
PALETTE.take(row);
mod("k");
typed("fix a word");
const inList = Object.fromEntries(sheetGroups())["In a list"].map(([name]) => name);
return { shown, detail: row.detail, keys: PALETTE.lit().keys, inList };
""",
    )
    assert isinstance(result, dict)
    assert result["shown"] == ["background"]
    assert result["detail"] == "Settings, General"
    assert ">F<" in result["keys"]
    assert result["inList"] == ["Up and down", "Fix a word"]


def test_what_was_said_is_copied_from_the_palette(tmp_path: Path) -> None:
    result = palette(
        tmp_path,
        """
const row = { id: 9, mode: "dictation", title: "", created_at: new Date().toISOString(),
  begins: "The retry runs three times", app_name: "Slack" };
H.routes["/api/find"] = () => ({ ok: true, titled: [], said: [row], total: 1 });
mod("k");
await H.advance(0);
typed("retry");
await H.advance(1000);
const event = (more) => ({ metaKey: true, key: "c",
  target: { selectionStart: 5, selectionEnd: 5 }, ...more });
const lit = { copies: 9 };
const chosen = copyFound(event({ target: { selectionStart: 0, selectionEnd: 5 } }), lit);
const other = copyFound(event({}), { id: "page home" });
const copied = copyFound(event({}), lit);
await H.advance(0);
return { chosen, other, copied, open: PALETTE.isOpen(),
  sent: H.requests.filter((r) => r.path.endsWith("/paste")).map((r) => r.path) };
""",
    )
    assert result == {
        "chosen": False,  # words chosen in the field are copied by the field
        "other": False,
        "copied": True,
        "open": False,
        "sent": ["/api/transcripts/9/paste"],
    }


def test_copy_a_snippet_without_speaking_or_storing_the_phrase(tmp_path: Path) -> None:
    got = palette(
        tmp_path,
        """
go("home");
await H.advance(0);
H.routes["/api/panel/snippets/copy"] = () => ({ok:true});
S.settings = {replacements: [], snippets: [], switches: {}};
const command = COMMANDS.find(c => c.id === "copy-snippet");
const empty = command.when();
S.settings.snippets = [
  {trigger:"my greeting", expansion:"Hi"},
  {trigger:"finish review", expansion:"    All good.\\n    <private>"}
];
mod("k");
typed("Copy a snippet");
const first = ids()[0];
key("Enter");
typed("finish");
const matches = names();
const choiceIds = ids();
key("Enter");
await H.advance(0);
return {empty, first, matches, choiceIds, calls:H.sent("/api/panel/snippets/copy").map(r=>r.body),
  kept:JSON.stringify(palKept()), page:S.page, open:PALETTE.isOpen()};
""",
    )
    assert got["empty"] is False and got["first"] == "copy-snippet"
    assert got["matches"] == ["finish review"]
    assert got["calls"] == [{"trigger": "finish review"}]
    assert got["page"] == "home" and not got["open"]
    for word in ("finish", "private"):
        assert word not in got["kept"] and word not in str(got["choiceIds"])
