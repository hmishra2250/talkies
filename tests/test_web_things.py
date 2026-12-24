"""Your things: where everything is, all of it out as a folder, another computer's words in."""

from pathlib import Path

from test_web_app import run_page

START = """
const all = {
  ok: true,
  words: { bytes: 2_400_000, since: "2026-03-04T10:00:00+05:30",
    counts: { dictation: 812, note: 1, meeting: 6 } },
  sound: { bytes: 1_500_000_000, since: "2026-12-01T10:00:00+05:30", count: 24 },
  models: { bytes: 661_000_000, count: 2 },
  takeout: {
    items: 819, text: 5_000_000, sound: 1_500_000_000, sounds: 24, discarded: 2,
    private: { items: 3, text: 1_000_000, sound: 400_000_000 },
    places: [
      { path: "/Users/sam/Downloads", name: "Downloads", free: 50_000_000_000 },
      { path: "/Volumes/Stick", name: "Stick", free: 900_000_000 },
    ],
  },
  work: { state: "none" },
};
let work = { ok: true, state: "none" };
const asked = [];
const answer = (path, reply) => {
  H.routes[path] = ({ body }) => { asked.push([path, body]); return reply(body); };
};
H.routes["/api/things"] = () => ({ ...all, work });
H.routes["/api/things/out"] = ({ body }) => {
  if (body) {
    asked.push(["out", body]);
    work = { ok: true, state: "working", done: 0, of: 819, left: [], folder: "", error: "" };
  }
  return work;
};
answer("/api/things/out/stop", () => (work = { ...work, stopping: true }));
answer("/api/things/show", () => ({ ok: true }));
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
go("things");
await H.advance(0);
await H.advance(0);
const press = (action, dataset = {}) => {
  const target = { dataset: { action, ...dataset } };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? target : null) } });
};
const submit = (kind) => {
  const form = { dataset: { form: kind } };
  const closest = (sel) => (sel.includes(`[data-form="${kind}"]`) ? form : null);
  return onSubmit({ preventDefault() {}, target: { closest } });
};
const change = (name, more) => thingsChange({ dataset: { input: `things-${name}` }, ...more });
const html = (name) => region(`things-${name}`).innerHTML;
"""


def test_it_says_where_things_are_and_how_big(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
await press("things-show", { what: "sound" });
return { where: html("where"), asked, title: headerTitle() };
""",
    )
    where = result["where"]
    assert result["title"] == "Your things"
    assert "812 dictations, 1 voice note and 6 meetings, since" in where
    assert "24 recordings" in where and "1.5 GB" in where and "661 MB" in where
    assert result["asked"] == [["/api/things/show", {"what": "sound"}]]


def test_the_folder_is_told_before_and_followed_to_its_end(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
await press("things-out");
const first = html("out");
await change("private", { checked: true });
const more = html("out");
await change("place", { value: "/Volumes/Stick" });
const tight = html("out");
await change("sound", { checked: false });
const fits = html("out");
await submit("things-out");
work = { ...work, done: 410 };
await H.advance(500);
const half = html("out");
work = { ...work, state: "done", folder: "/Volumes/Stick/Talkies", left: ["2 discarded"] };
await H.advance(500);
const done = html("out");
const polls = H.requests.length;
await H.advance(5000);
return { first, more, tight, fits, half, done, asked,
  quiet: H.requests.filter((one) => one.path === "/api/things/out").length };
""",
    )
    assert "819 pages, about 1.5 GB" in result["first"]
    assert "isn’t protected" in result["first"] and "2 discarded recordings stay" in result["first"]
    assert "822 pages, about 1.9 GB" in result["more"]
    assert "isn’t room" in result["tight"] and "isn’t room" not in result["fits"]
    assert result["asked"] == [
        ["out", {"folder": "/Volumes/Stick", "sound": False, "private": True}]
    ]
    assert "Writing 410 of 819" in result["half"] and 'aria-valuenow="50"' in result["half"]
    assert "Saved in /Volumes/Stick/Talkies" in result["done"]
    assert "Not in it: 2 discarded." in result["done"]


def test_escape_stops_it_and_a_refusal_is_said_in_the_form(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const escape = () => {
  const event = { key: "Escape", target: { dataset: {}, closest: () => null },
    preventDefault() { this.prevented = true; } };
  onKey(event);
  return Boolean(event.prevented);
};
const before = escape();
await press("things-out");
const open = escape();
const closed = S.things.out;
await press("things-out");
const place = { dataset: { input: "things-place" }, closest: () => null };
const kept = H.routes["/api/things/out"];
H.routes["/api/things/out"] = () => ({ ok: false, error: "There is no folder at ~/Backups" });
await change("place", { value: "" });
S.things.out.folder = "~/Backups";
await submit("things-out");
const refused = html("out");
H.routes["/api/things/out"] = kept;
onKey({ key: "Enter", target: place, preventDefault() {} }); // as the button says
await H.advance(0);
const working = escape();
await H.advance(0);
return { before, open, closed, refused, working, asked, now: html("out") };
""",
    )
    assert result["before"] is False and result["open"] is True and result["closed"] is None
    assert "There is no folder at ~/Backups." in result["refused"]
    assert 'value="~/Backups"' in result["refused"]
    assert result["working"] is True
    assert [one[0] for one in result["asked"]] == ["out", "/api/things/out/stop"]
    assert "Stopping" in result["now"]


def test_another_computers_words_are_shown_first_and_only_the_ticked_come(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const items = [
  { id: "words:okta", group: "words", name: "Okta", there: "Okta" },
  { id: "words:tomash", group: "words", name: "tomash", there: "Tomasz", here: "Tomáš" },
  { id: "settings:spoken_code", group: "settings", name: "spoken_code", there: "on" },
];
answer("/api/things/look", () => ({ ok: true, items, same: 4, left: [] }));
answer("/api/things/bring", ({ ids }) => ({ ok: true, refused: [],
  done: items.filter((one) => ids.includes(one.id)) }));
const file = (text) => ({ text: async () => text });
await readBringFile(file("not JSON"));
const wrong = html("in");
await readBringFile(file(JSON.stringify({ words: ["Okta"], recordings: [{ text: "secret" }] })));
const shown = html("in");
await change("one", { checked: false, dataset: { input: "things-one", id: "words:okta" } });
await change("one", { checked: true, dataset: { input: "things-one", id: "words:tomash" } });
await submit("things-in");
return { wrong, shown, asked, came: html("in") };
""",
    )
    assert "can’t read that file" in result["wrong"]
    shown = result["shown"]
    assert shown.index("New here") < shown.index("Okta") < shown.index("Different here")
    assert "Here: Tomáš" in shown and "Bring in 2" in shown and "4 things are the same" in shown
    look, bring = result["asked"]
    # The recordings of "Everything.json" aren't even sent.
    assert look == ["/api/things/look", {"given": {"words": ["Okta"]}}]
    assert bring[1]["ids"] == ["settings:spoken_code", "words:tomash"]
    assert "2 things came in" in result["came"] and "Tomáš → Tomasz" in result["came"]


def test_it_says_that_icloud_may_have_the_folder_too(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const said = () => html("out").includes("If iCloud keeps your Desktop and Documents");
all.takeout.places.push({ path: "/Users/sam/Documents", name: "Documents", free: 50_000_000_000 });
await press("things-out");
const downloads = said();
change("place", { value: "/Users/sam/Documents" });
await H.advance(0);
return [downloads, said()];
""",
    )
    assert result == [False, True]
