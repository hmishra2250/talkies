"""Going through History in the window: the item shown at once from its row, the bar and its keys,
More, and the one filter for what went wrong."""

from __future__ import annotations

from pathlib import Path

from test_web_app import MEETING, run_page

WEB = Path(__file__).resolve().parent.parent / "src/talkies/web"

# A few rows, and a list whose rows can be found as a browser finds them.
ROWS = """
const item = (id, extra = {}) => ({ id, mode: "dictation", status: "pasted", text: `words ${id}`,
  words: 2, duration_seconds: 6, audio_path: "/a.wav", app_name: "Slack",
  created_at: new Date().toISOString(), metadata: {}, ...extra });
let items = [1, 2, 3, 4].map((id) => item(id));
H.routes["/api/history"] = () => ({ ok: true, items, has_more: false });
const asked = (part) => H.requests.filter((r) => r.path.includes(part)).length;
const list = () => nodes.page.querySelector('[data-region="list"]');
const pane = () => nodes.page.querySelector('[data-region="detail"]');
const event = (key, target = document.body, more = {}) => ({ key, target, taken: false,
  preventDefault() { this.taken = this.defaultPrevented = true; }, ...more });
const rows = () => S.hist.items.map((one) => {
  const row = list().querySelector(`[data-action="select"][data-id="${one.id}"]`);
  row.closest = (what) => (what.includes('[data-action="select"]') ? row : null);
  return row;
});
const press = (key, target = rows()[0], more = {}) => {
  list().fields = rows();
  const e = event(key, target, more);
  itemKey(e);
  return e.taken;
};
const show = async (...some) => {
  items = some;
  go("history");
  await H.advance(500);
};
"""


def test_the_keys_show_each_item_at_once_and_fetch_only_where_they_rest(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
await show(...items);
const before = asked("/peaks");
const seen = [];
for (const key of ["ArrowDown", "j", "ArrowDown", "k", "Home", "End"]) {
  const at = rows().find((row) => Number(row.dataset.id) === S.sel);
  press(key, at);
  // No waiting: the words are in the pane as the key's own work is done.
  seen.push([S.sel, pane().innerHTML.includes(`words ${S.sel}<`)]);
}
const flying = asked("/peaks") - before;
await H.advance(200);
return { seen, flying, rested: asked("/peaks") - before };
""",
    )
    assert result["seen"] == [[2, True], [3, True], [4, True], [3, True], [1, True], [4, True]]
    assert result["flying"] == 0
    assert result["rested"] <= 1


def test_the_items_keys_do_what_the_bar_says_and_nothing_while_typing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
await show(...items);
const bar = pane().innerHTML.match(/<div class="it-bar".*?<\\/div>/)[0];
H.routes["/api/transcripts/1/paste"] = () => ({ ok: true });
H.routes["/api/transcripts/1/discard"] = () => ({ ok: true });
const field = document.createElement("input");
const inert = ["Enter", " ", "f", "j", "Backspace", "m"].map((key) => press(key, field));
const chord = press("f", rows()[0], { metaKey: true });
const none = [S.editing, S.sel, asked("/paste"), asked("/discard")];
press("Enter");
await H.advance(0);
const copied = asked("/paste");
press("m");
const more = S.more;
press("Escape");
const closed = S.more;
press("f");
const editing = S.editing;
const typing = press("Backspace", document.body);
return { bar, inert, chord, none, copied, more, closed, editing, typing };
""",
    )
    names = ["Copy", "Fix a word", "Play", "Discard", "More"]
    assert [name for name in names if f"<span>{name}</span>" in result["bar"]] == names
    assert "disabled" not in result["bar"]
    assert result["inert"] == [False] * 6
    assert result["chord"] is False  # the browser's, or the system's
    assert result["none"] == [False, 1, 0, 0]
    assert result["copied"] == 1
    assert (result["more"], result["closed"]) == (True, False)
    assert result["editing"] is True
    assert result["typing"] is False


def test_the_bar_is_what_can_be_done_with_this_item(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
const commands = (extra) =>
  itemCommands(item(1, extra)).map((one) => `${one.key || ""}:${one.action}`);
return {
  failed: commands({ status: "failed", text: "" }),
  lost: commands({ status: "failed", text: "", audio_path: null }),
  discarded: commands({ status: "cancelled" }),
  written: commands({ mode: "meeting", metadata: { summary: "Notes" } }),
};
""",
    )
    assert result["failed"] == ["Enter:retry", " :play", "Backspace:discard"]
    assert result["lost"] == ["Backspace:discard"]
    assert result["discarded"] == ["Enter:copy", " :play", "r:restore", "Backspace:delete-ask"]
    assert result["written"][:2] == ["Enter:copy", ":copy-notes"]


def test_the_pane_has_the_words_then_the_sound_then_one_line_of_facts(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + ROWS
        + """
return { said: detailCard(item(1)), row: histRow(item(1), { selectable: true }),
  meeting: detailCard(meeting(2, { metadata: { title: "Board" } })) };
""",
    )
    said = result["said"]
    order = ["words 1", 'class="player', 'class="facts', 'class="it-bar"', 'class="it-more"']
    places = [said.index(part) for part in order]
    assert places == sorted(places)
    assert "<span>2 words</span>, <span>20 a minute</span>, <span>6 s</span>" in said
    assert "hidden>" in said[said.index('class="it-more"') :]  # folded, and all there
    for kept in ("compare-open", "Folder", "Make private"):
        assert kept in said[said.index('class="it-more"') :]
    for kept in ("save-as", "Make private"):
        assert kept in result["meeting"]
    assert 'draggable="true"' in result["row"]
    assert "Slack · 6 s" in result["row"]


def test_a_row_dragged_out_is_its_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
await show(...items);
const drag = (row) => {
  const given = {};
  const e = event("", row, { dataTransfer: { setData: (type, text) => { given[type] = text; } } });
  onRowDrag(e);
  return e.taken ? "nothing" : given;
};
const one = drag(rows()[1]);
S.multi = new Set([1, 3]);
const both = drag(rows()[2]);
const other = drag(rows()[3]);
S.hist.items[0].text = "";
S.multi.clear();
return { one, both, other, empty: drag(rows()[0]) };
""",
    )
    assert result["one"] == {"text/plain": "words 2"}
    assert result["both"] == {"text/plain": "words 1\n\nwords 3"}
    assert result["other"] == {"text/plain": "words 4"}
    assert result["empty"] == "nothing"


def test_an_apps_icon_or_its_letter_and_symbols_for_meetings_and_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
appIcons.set("Slack", "data:image/png;base64,AA");
appIcons.set("ghostty", "");
return { slack: itemIcon(item(1)), letter: itemIcon(item(1, { app_name: "ghostty" })),
  meeting: itemIcon(item(1, { mode: "meeting" })), note: itemIcon(item(1, { mode: "note" })),
  nowhere: itemIcon(item(1, { app_name: "" })) };
""",
    )
    assert '<img src="data:image/png;base64,AA" alt=""' in result["slack"]
    assert "<i>G</i>" in result["letter"]
    for symbol in ("meeting", "note", "nowhere"):
        assert 'class="ic sym"' in result[symbol] and "<svg" in result[symbol]


def test_what_was_found_is_one_list_with_its_dates(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
const old = { created_at: "2026-02-03T10:00:00+00:00" };
await show(item(1), item(2, old));
const days = list().innerHTML.split('class="day"').length - 1;
S.hist.query = "words";
S.hist.total = 2;
updateHistory();
return { days, found: list().innerHTML, day: shortWhen(old.created_at) };
""",
    )
    assert result["days"] == 2
    assert 'class="day"' not in result["found"]
    assert "2 results" in result["found"]
    assert f'<span class="tm">{result["day"]}</span>' in result["found"]


def test_what_went_wrong_is_one_filter_and_its_kinds_come_when_it_is_chosen(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [item(9, { status: "failed", text: "" })],
  recovery_counts: { all: 3, signal: 2, quiet: 0, error: 1 } });
go("history");
await H.advance(0);
const before = failureKinds();
await setHistFilter("failed");
const kinds = failureKinds();
await setHistFilter("recovery:signal");
return { before, kinds, one: failureKinds(), shown: shownFilter(),
  asked: H.requests.filter((r) => r.path === "/api/history").at(-1).query };
""",
    )
    assert result["before"] == ""
    assert 'data-value="failed" aria-pressed="true"' in result["kinds"]
    assert 'data-value="recovery:signal" aria-pressed="false"' in result["kinds"]
    assert "Quiet or silent" not in result["kinds"]  # there are none of these
    assert 'data-value="recovery:signal" aria-pressed="true"' in result["one"]
    assert result["shown"] == "failed"  # the pull-down stays on the one entry
    assert "recovery=signal" in result["asked"]


def test_the_row_shown_stays_marked_under_the_pointer_and_more_opens_without_moving() -> None:
    css = (WEB / "app.css").read_text()
    # The rule for the row under the pointer is the stronger one: it has to leave this one out.
    assert 'button.row.it:hover:not([aria-selected="true"])::before' in css
    assert "@media (prefers-reduced-motion: reduce) { .it-more.in { animation: none; } }" in css
    # The pane never fades in as one goes from item to item.
    assert not [
        line for line in css.splitlines() if line.startswith(".det {") and "animation" in line
    ]


def test_what_was_copied_while_talking_is_no_correction_of_the_dictionary(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ROWS
        + """
const said = "Why does [1] in Ghostty return null when [2] is set?";
const text = said
  + "\\n\\n[1] client.py, Code:\\ndef get(self):\\n    return None\\n\\n[2] Safari: On <b>";
await show(item(9, { text, said, raw_text: "Why does this in ghosty return null when this is set?",
  metadata: { copied: [{ app: "Code", name: "client.py" }, { app: "Safari", name: "" }] } }));
return { row: list().innerHTML, pane: pane().innerHTML };
""",
    )
    pane = result["pane"]
    # The numbers aren't underlined, the dictionary's word is, and the copies keep their lines.
    assert "Why does [1] in " in pane and " return null when [2] is set?" in pane
    assert '<mark class="fix">Ghostty</mark>' in pane
    assert "def get(self):\n    return None\n\n[2] Safari: On &lt;b&gt;" in pane
    assert "Talkies wrote <b>Ghostty</b> where it heard “ghosty”, from your dictionary" in pane
    assert "client.py" not in result["row"] and "[2] is set?" in result["row"]
