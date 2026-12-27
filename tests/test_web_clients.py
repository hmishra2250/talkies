"""Calls by client in the window (web/js/clients.js): the Meetings page by folder, with what is
open and what was decided there, and ⌘K, which goes to a folder by its name."""

from __future__ import annotations

from pathlib import Path

from test_web_app import ASK_MEETINGS, MEETING, run_page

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


def test_with_a_folder_chosen_the_question_is_asked_in_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        FOLDERS
        + ASK_MEETINGS
        + """
const title = () => region("ask-title").innerHTML;
const sent = () => H.sent("/api/meetings/ask").map((r) => r.body);
let hold = null; // the answer to a preview, kept back
H.routes["/api/meetings/ask"] = async ({ body }) => {
  if (hold) await hold;
  const within = body.folder ? { folder: "Acme" } : {};
  return { ok: true, model: { model: "Claude" }, consent: "", searched: 1, cited: [],
    citations: [], supported: true, invented: [], sources: [source("M1", 7)], ...within,
    answer: body.preview ? null : "In May.", preview: Boolean(body.preview) };
};
await loadNotesModel();
updateMeetings();
const all = { title: title(), who: answerText().includes("Only meetings in") };
await click({ action: "mtg-in", id: "1" });
await H.advance(0);
const one = { title: title(), who: answerText().includes("Only meetings in Acme are searched."),
  palette: askRow("When?").name };
await typeQuestion("When do we start?");
await submitQuestion();
await H.advance(0);
const asked = { sent: sent(), says: answerText().includes("from 1 meeting in Acme") };
// All of them again: that answer was Acme's, and the question is still in the box.
await click({ action: "mtg-in", id: "0" });
await H.advance(0);
const left = { title: title(), answer: answerText().includes("In May."),
  question: S.askMtg.question };
// Another folder chosen before the lines are found: nothing goes to the model.
let found;
hold = new Promise((resolve) => { found = resolve; });
const before = sent().length;
const asking = submitQuestion();
await H.advance(0);
await click({ action: "mtg-in", id: "1" });
found();
await asking;
await H.advance(0);
const changed = { sent: sent().slice(before), phase: S.askMtg.phase };
// From Home it is all of them, whichever was chosen here.
hold = null;
go("home");
await H.advance(0);
S.askMtg.question = "When?";
S.notesModel.cloud = false;
H.routes["/api/notes-model"] = () => ({ ok: true, templates: [], model: S.notesModel });
await askFromHome();
await H.advance(0);
const home = { folder: S.mtgIn.id, sent: sent().pop(), palette: askRow("When?").name };
return { all, one, asked, left, changed, home };
""",
    )
    assert result["all"] == {"title": "Ask about your meetings", "who": False}
    assert result["one"] == {
        "title": "Ask your meetings in Acme",
        "who": True,
        "palette": "Ask your meetings in Acme: “When?”",
    }
    question = {"question": "When do we start?", "folder": 1}
    assert result["asked"] == {"sent": [{**question, "preview": True}, question], "says": True}
    assert result["left"] == {
        "title": "Ask about your meetings",
        "answer": False,
        "question": "When do we start?",
    }
    assert result["changed"] == {
        "sent": [{"question": "When do we start?", "preview": True}],
        "phase": "",
    }
    assert result["home"] == {
        "folder": 0,
        "sent": {"question": "When?"},
        "palette": "Ask your meetings: “When?”",
    }


def test_folders_that_could_not_be_read_are_not_said_to_be_gone(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        FOLDERS
        + ASK_MEETINGS
        + """
await click({ action: "mtg-in", id: "1" });
await H.advance(0);
H.routes["/api/folders"] = () => { throw new TypeError("Failed to fetch"); };
go("home");
await H.advance(0);
go("meetings");
await H.advance(0);
return { row: row().map((r) => r[1]), title: askTitle(), asks: askIn() };
""",
    )
    assert result == {
        "row": ["false", "true"],
        "title": "Ask your meetings in Acme",
        "asks": {"folder": 1},
    }


def test_a_folder_that_could_not_be_loaded_says_so_and_comes_by_itself(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        FOLDERS
        + """
const answer = H.routes["/api/history"];
const locked = () => ({ ok: false, error: "History is busy" });
const within = (request) => (request.query.get("folder") ? locked() : answer(request));
H.routes["/api/history"] = within;
await click({ action: "mtg-in", id: "1" });
await H.advance(0);
const failed = { says: past().includes("Couldn’t load your meetings: History is busy"),
  waits: past().includes("Loading…") };
await poll();
await H.advance(0);
const still = past().includes("History is busy");
H.routes["/api/history"] = answer;
await poll();
await H.advance(0);
const back = rows();
// Opened by its name while no meeting can be read, of the folder or of all.
S.meetings = null;
go("home");
await H.advance(0);
H.routes["/api/history"] = locked;
await goFolder(folders[0]);
await H.advance(0);
const named = past().includes("History is busy");
H.routes["/api/history"] = answer;
await poll();
await H.advance(0);
return { failed, still, back, named, rows: rows() };
""",
    )
    assert result == {
        "failed": {"says": True, "waits": False},
        "still": True,
        "back": [7, 5],
        "named": True,
        "rows": [7, 5],
    }
