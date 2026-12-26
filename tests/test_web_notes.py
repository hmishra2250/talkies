"""The Voice notes page: the notes alone, listed and read as History lists and shows everything."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

# Notes and dictations, served as /api/history does, and rows found as a browser finds them.
NOTES = """
const item = (id, extra = {}) => ({ id, mode: "note", status: "saved", text: `words of ${id}`,
  words: 20, duration_seconds: 23, audio_path: "/a.wav",
  created_at: new Date(Date.now() - (100 - id) * 1000).toISOString(), metadata: {}, ...extra });
let items = [
  item(9, { mode: "dictation", status: "pasted", app_name: "Slack" }),
  item(5, { metadata: { title: "The search page" } }),
  item(4, { status: "cancelled" }),
  item(3),
  item(2, { duration_seconds: 95 }),
];
H.routes["/api/history"] = (r) => {
  const mode = r.query.get("mode");
  return { ok: true, items: items.filter((one) => !mode || one.mode === mode), has_more: false };
};
H.routes["/api/notes-model"] = () => ({ ok: true, model: null, templates: [] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, busy: false, model: null,
  consent: "", unavailable: "No model" });
for (const id of [2, 3, 4, 5, 9]) {
  H.routes[`/api/transcripts/${id}/status`] = (r) => {
    items = items.map((one) => (one.id === id ? { ...one, status: r.body.status } : one));
    return { ok: true, item: items.find((one) => one.id === id) };
  };
}
const list = () => nodes.page.querySelector('[data-region="list"]');
const pane = () => nodes.page.querySelector('[data-region="detail"]');
const row = (id) => {
  const one = list().querySelector(`[data-action="select"][data-id="${id}"]`);
  if (one) one.closest = (what) => (what.includes('[data-action="select"]') ? one : null);
  return one;
};
const press = async (key) => {
  list().fields = inSight().map((one) => row(one.id));
  itemKey({ key, target: row(S.sel), preventDefault() {} });
  await H.advance(300);
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const open = async (page) => { go(page); await H.advance(300); };
"""


def test_the_notes_are_listed_by_title_and_read_beside_the_list(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
const html = list().innerHTML;
const first = [S.page, S.sel, pane().innerHTML.includes("words of 5")];
await press("ArrowDown");
const next = [S.sel, pane().innerHTML.includes("words of 3")];
await press("f");
return { html, first, next, editing: S.editing, sub: pageSubtitle(), tools: toolSpec() };
""",
    )
    html = result["html"]
    assert result["first"] == ["notes", 5, True]
    assert result["next"] == [3, True] and result["editing"] is True  # past the discarded one
    # The title, then how it begins; one without a title begins with its words. No dictations.
    assert html.index("The search page") < html.index("words of 5")
    assert '<span class="say untitled">words of 3</span>' in html
    assert "words of 9" not in html and "Slack" not in html
    assert '<span class="len">23 s</span>' in html
    kept, folded = html.split("<details")
    assert "words of 4" not in kept and "Discarded, 1" in folded
    assert result["sub"] == "3 notes"
    assert "filter" not in result["tools"]


def test_each_of_the_two_lists_keeps_its_place_and_its_search(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("history");
S.hist.query = "from slack";
await open("notes");
await press("ArrowDown");
const notes = [S.hist.query, S.sel, S.hist.items.map((one) => one.id)];
await open("history");
const history = [S.hist.query, S.sel, S.hist.items.length];
await open("notes");
return { notes, history, back: S.sel };
""",
    )
    assert result["notes"] == ["", 3, [5, 4, 3, 2]]
    assert result["history"] == ["from slack", 9, 5]
    assert result["back"] == 3


def test_an_answer_that_comes_after_one_went_to_the_other_list_is_not_put_in_it(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
const all = H.routes["/api/history"];
let later;
H.routes["/api/history"] = () => new Promise((resolve) => { later = resolve; });
const asked = loadHistory({ reset: true });
await H.advance(0);
H.routes["/api/history"] = all;
await open("history");
later({ ok: true, items: [item(3)], has_more: false });
await asked;
return { shown: S.hist.items.length, notes: S.lists.notes.stale };
""",
    )
    assert result == {"shown": 5, "notes": True}


def test_a_note_opened_from_elsewhere_opens_among_the_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
go("home");
await H.advance(0);
H.routes["/api/transcripts/3"] = () => ({ ok: true, item: item(3) });
H.routes["/api/transcripts/4"] = () => ({ ok: true, item: items[2] });
H.routes["/api/transcripts/9"] = () => ({ ok: true, item: items[0] });
await openItem(3); await H.advance(300);
const note = [S.page, S.sel];
await openItem(9); await H.advance(300);
const said = [S.page, S.sel];
await openItem(4); await H.advance(300); // discarded: its row is in sight too
const folded = list().innerHTML.match(/<details[^>]*>/)[0];
return { note, said, gone: [S.page, S.sel, folded.includes("open")] };
""",
    )
    assert result["note"] == ["notes", 3]
    assert result["said"] == ["history", 9]
    assert result["gone"] == ["notes", 4, True]


def test_a_note_discarded_is_folded_away_and_the_next_one_is_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
await press("Backspace");
const kept = list().innerHTML.split("<details")[0];
const gone = [S.sel, kept.includes("The search page"), pageSubtitle()];
await takeBack("undo");
await H.advance(300);
return { gone, back: [S.page, S.sel, S.hist.items[0].status] };
""",
    )
    assert result["gone"] == [3, False, "2 notes"]
    assert result["back"] == ["notes", 5, "saved"]


def test_a_note_just_recorded_is_the_one_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
await press("ArrowDown");
H.routes["/api/note/stop"] = () => {
  items = [item(12, { text: "the new one" }), ...items];
  return { ok: true };
};
await click({ action: "note-stop" });
await H.advance(300);
return { sel: S.sel, read: pane().innerHTML.includes("the new one") };
""",
    )
    assert result == {"sel": 12, "read": True}


def test_a_short_note_keeps_write_up_and_chat_behind_one_line(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
const short = pane().innerHTML;
await click({ action: "further" });
const opened = pane().innerHTML;
await press("ArrowDown"); // the next one is as quiet as the first was
const next = pane().innerHTML;
await press("ArrowDown");
return { short, opened, next, long: pane().innerHTML };
""",
    )
    for html in (result["short"], result["next"]):
        assert "Write it up or chat about it" in html and 'aria-expanded="false"' in html
        assert 'data-action="write-up"' not in html and "Chat about it</div>" not in html
    assert 'data-action="write-up"' in result["opened"] and "Chat about it<" in result["opened"]
    assert 'data-action="further"' not in result["long"]
    assert 'data-action="write-up"' in result["long"] and "Chat about it<" in result["long"]


def test_with_more_to_load_the_page_doesnt_claim_to_know_how_many(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
H.routes["/api/history"] = (r) => ({ ok: true, items: items.slice(1), has_more: true,
  next_before_id: 2 });
await open("notes");
const some = [pageSubtitle(), list().innerHTML.includes(">Discarded<")];
S.hist.query = "page";
await loadHistory({ reset: true });
return { some, searched: pageSubtitle(), limit: H.requests.find((r) => r.path === "/api/history"
  && r.query.includes("mode=note")).query };
""",
    )
    assert result["some"] == ["3+ notes", True]
    assert result["searched"] == "3+ notes"  # all there are, not what was found
    assert "limit=100" in result["limit"]


def test_several_notes_are_discarded_here_and_history_hears_of_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
await open("notes");
S.lists.history.stale = false;
S.multi = new Set([5, 3]);
await discardAction("bulk-discard");
const folded = keptAndGone(S.hist.items).gone.map((one) => one.id);
const asked = H.requests.filter((r) => r.path === "/api/history" && r.query.includes("mode=note"));
const out = { folded, page: S.page, chosen: S.sel, stale: S.lists.history.stale,
  told: asked.some((r) => r.query.includes("discarded")),
  end: list().innerHTML.includes("gone-end") };
await takeBack("undo");
await H.settle();
return { ...out, back: keptAndGone(S.hist.items).kept.map((one) => one.id) };
""",
    )
    # They are folded under the rest, so the page asks for them too, and has no second way there.
    assert result["folded"] == [5, 4, 3] and result["page"] == "notes"
    assert result["chosen"] == 2 and result["stale"]
    assert not result["told"] and not result["end"]
    assert result["back"] == [5, 3, 2]


def test_escape_closes_an_open_menu_and_nothing_else(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const seen = [];
let open = true, focused = 0, stopped = 0;
const summary = { focus: () => (focused += 1) };
const menu = { removeAttribute: () => (open = false), querySelector: () => summary };
const event = { target: nodes.page, preventDefault() {}, stopPropagation: () => (stopped += 1) };
nodes.page.querySelector = (what) => (what === "details.more[open]" && open ? menu : null);
nodes.page.contains = () => true;
menuEscape({ ...event, key: "a" });
seen.push([open, focused, stopped]);
menuEscape({ ...event, key: "Escape" });
seen.push([open, focused, stopped]);
menuEscape({ ...event, key: "Escape" }); // the page's own again
seen.push([open, focused, stopped]);
return seen;
""",
    )
    assert result == [[True, 0, 0], [False, 1, 1], [False, 1, 1]]


def test_a_note_kept_back_names_the_pages_that_still_show_it_when_opened_again(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        NOTES
        + """
const pages = { said: "~/a.html still shows it.", do: "Delete the file." };
const priv = { metadata: { private: true } };
items = [item(5), item(4, { status: "cancelled" }), item(3, priv), item(2, priv)];
for (const id of [2, 3, 4, 5]) {
  H.routes[`/api/transcripts/${id}`] = () => {
    const one = items.find((each) => each.id === id);
    return { ok: true, item: { ...one, ...(id === 2 ? {} : { pages }) } };
  };
}
const says = () => pane().innerHTML.includes("~/a.html still shows it. Delete the file.");
const seen = {};
await open("notes");
S.thrownOpen = true;
for (const id of [5, 4, 3, 2]) {
  showItem(id);
  await H.advance(300);
  updateHistory();
  await H.advance(300);
  seen[id] = [says(), H.requests.filter((r) => r.path === `/api/transcripts/${id}`).length];
}
return seen;
""",
    )
    # One that may be read by assistants isn't asked about, the others once.
    assert result == {"5": [False, 0], "4": [True, 1], "3": [True, 1], "2": [False, 1]}
