"""Calls by client in the window (web/js/clients.js): the Meetings page by folder, with what is
open and what was decided there, and ⌘K, which goes to a folder by its name."""

from __future__ import annotations

from pathlib import Path

from test_web_app import MEETING, run_page

FOLDERS = (
    MEETING
    + """
let folders = [
  { id: 1, name: "Acme", rule: "", count: 3, meetings: 2 },
  { id: 2, name: "Drafts", rule: "", count: 4, meetings: 0 },
];
H.routes["/api/folders"] = () => ({ ok: true, folders });
const filed = { folder_id: 1, folder: "Acme" };
H.routes["/api/history"] = ({ query }) => ({ ok: true,
  items: query.get("folder") ? [meeting(7, filed), meeting(5, filed)]
    : [meeting(9), meeting(7, filed)] });
const due = { day: "2026-12-24", when: "today", says: "Due today" };
const from = { whose: "you", done: false, meeting_id: 7, title: "Kickoff",
  created_at: new Date().toISOString() };
const page = { ok: true, id: 1,
  todos: [{ ...from, text: "You: ring Bo", say: "Ring Bo", due },
    { ...from, text: "Bo: the draft", say: "Bo: the draft", whose: "others" }],
  decisions: [{ ...from, text: "Start in May" }] };
H.routes["/api/meetings/folder"] = () => page;
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [] });
H.routes["/api/home/action"] = () => ({ ok: true, done: true });
const past = () => region("mtg-past").innerHTML;
const chips = new RegExp('data-action="mtg-in" data-id="(\\\\d+)"[^>]*aria-pressed="(\\\\w+)" '
  + 'tabindex="(-?\\\\d)">([^<]*)(?:<span>(\\\\d+))?', "g");
const row = () => [...past().matchAll(chips)].map((m) => m.slice(1).map((one) => one || ""));
const rows = () => [...past().matchAll(/class="row" data-action="open-item" data-id="(\\d+)"/g)]
  .map((m) => Number(m[1]));
go("meetings");
await H.advance(0);
"""
)


def test_the_meetings_page_shows_one_folder_and_what_is_open_in_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        FOLDERS
        + """
const all = { row: row(), rows: rows(), sums: past().includes("Still to do") };
await click({ action: "mtg-in", id: "1" });
await H.advance(0);
const { query } = H.requests.filter((r) => r.path === "/api/history").pop();
const asked = new URLSearchParams(query).get("folder");
const one = { row: row().map((r) => r.slice(1, 3)), rows: rows(), says: pageSubtitle(),
  todo: past().indexOf("Ring Bo") < past().indexOf("Start in May"),
  due: past().includes("Due today") };
await onChange({ target: { dataset: { input: "folder-tick", index: "0" }, checked: true } });
await H.advance(0);
const ticked = { sent: H.sent("/api/home/action").pop().body, shown: past().includes("1 open") };
go("home");
await H.advance(0);
go("meetings");
await H.advance(0);
const kept = row()[1][1];
// The folder is deleted elsewhere: all meetings are back, and nothing complains.
folders = [];
go("home");
await H.advance(0);
go("meetings");
await H.advance(0);
return { all, asked, one, ticked, kept, gone: { row: row(), rows: rows() } };
""",
    )
    assert result["all"] == {
        "row": [["0", "true", "0", "All", ""], ["1", "false", "-1", "Acme", "2"]],
        "rows": [9, 7],
        "sums": False,
    }
    assert result["asked"] == "1"
    assert result["one"] == {
        "row": [["false", "-1"], ["true", "0"]],
        "rows": [7, 5],
        "says": "2 meetings in Acme",
        "todo": True,
        "due": True,
    }
    assert result["ticked"] == {
        "sent": {"meeting_id": 7, "text": "You: ring Bo", "done": True},
        "shown": True,
    }
    assert result["kept"] == "true"
    assert result["gone"] == {"row": [], "rows": [9, 7]}


def test_a_folder_is_found_by_its_name_and_opens_where_its_things_are(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        FOLDERS
        + """
const [acme] = rowsNow("acme");
go("home");
await H.advance(0);
await acme.run();
await H.advance(0);
const meetings = { page: S.page, rows: rows() };
const [drafts] = rowsNow("draf");
const going = drafts.run();
await H.advance(0);
await going;
return { names: [acme, drafts].map((r) => [r.name, r.detail]), meetings,
  history: [S.page, S.hist.filter] };
""",
    )
    assert result == {
        "names": [["Acme", "Folder, 2 meetings"], ["Drafts", "Folder, 4 in History"]],
        "meetings": {"page": "meetings", "rows": [7, 5]},
        "history": ["history", "folder:2"],
    }
