"""When a to-do is due, in the window (due.js): what is due leads the list, and a day can be set."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

TODOS = """
const now = new Date("2026-12-22T10:00:00");
const item = (text, whose, more = {}) => ({ text, say: text.replace(/^You: /, ""), whose,
  group: whose, done: false, meeting_id: 9, title: "Sync", older: false,
  created_at: new Date().toISOString(), ...more });
const due = (day, when, says) => ({ due: { day, when, says } });
let todos = [
  item("Ana: send the draft", "others", due("2026-12-24", "today", "Due today")),
  item("You: call the venue", "you"),
  item("You: pay the bill", "you", due("2026-12-22", "late", "Was due Tuesday")),
  item("You: write to Bo", "you", due("2026-12-25", "later", "Due tomorrow")),
  item("You: send the numbers", "you", due("2026-12-24", "today", "Due today")),
  item("You: book the room", "you", { done: true })];
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: todos });
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [] });
const listed = () => [...region("todo-list").innerHTML
  .matchAll(/<h2>([^<]*)|class="say">([^<]*)/g)].map((m) => m[1] || m[2]);
go("todos");
await H.advance(0);
"""


def test_what_is_due_stands_before_everything_else(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        TODOS
        + """
const open = listed(), html = region("todo-list").innerHTML, head = region("todo-head").innerHTML;
showTodos({ done: true });
return { open, html, head, done: region("todo-list").innerHTML };
""",
    )
    assert result["open"] == [
        "Due now",
        "send the numbers",
        "pay the bill",
        "Ana: send the draft",
        "You said you would",
        "call the venue",
        "write to Bo",
    ]
    assert '<b class="due now">Was due Tuesday</b> · Sync' in result["html"]
    assert '<b class="due">Due tomorrow</b> · Sync' in result["html"]
    assert result["html"].count("due-b") == 6 - 1 and "sets the day" in result["html"]
    assert "what is due, then the newest" in result["head"]
    # A finished one has no day any more, and none to set.
    assert "due-b" not in result["done"] and "sets the day" not in result["done"]


def test_a_day_set_by_mistake_is_taken_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        TODOS
        + """
H.routes["/api/todos/due"] = ({ body: { day } }) => ({ ok: true,
  due: day ? { day, when: "today", says: "Due today" } : null });
openDue("9 You: call the venue");
await setDue("2026-12-24");
const set = listed();
await Promise.all([takeBack("undo"), H.advance(0)]);
const back = listed();
await Promise.all([takeBack("redo"), H.advance(0)]);
return { set, back, again: listed(), sent: H.sent("/api/todos/due").map((r) => r.body.day) };
""",
    )
    assert result["set"][:2] == ["Due now", "call the venue"] == result["again"][:2]
    assert result["back"].index("call the venue") > result["back"].index("You said you would")
    assert result["sent"] == ["2026-12-24", "", "2026-12-24"]


def test_a_day_is_set_and_taken_away_under_the_to_do(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        TODOS
        + """
H.routes["/api/todos/due"] = ({ body: { day } }) => ({ ok: true,
  due: day ? { day, when: "today", says: "Due today" } : null });
const key = "9 You: call the venue";
openDue(key);
const strip = region("todo-list").innerHTML;
await setDue("2026-12-24");
const set = listed(), closed = S.dueOpen;
openDue(key);
const again = region("todo-list").innerHTML;
await setDue("");
const none = listed();
H.routes["/api/todos/due"] = () => ({ ok: false, error: "Its write-up has changed since" });
openDue(key);
await setDue("2026-12-24");
return { strip, set, closed, again, none, stays: S.dueOpen === key, refused: listed(),
  toast: nodes.toast.textContent, sent: H.sent("/api/todos/due").map((r) => r.body),
  choices: dueChoices(now), friday: dueChoices(new Date("2026-12-25T10:00:00")) };
""",
    )
    assert 'data-form="todo-due"' in result["strip"] and "No day" not in result["strip"]
    assert result["closed"] == "" and result["set"][:4] == [
        "Due now",
        "call the venue",
        "send the numbers",
        "pay the bill",
    ]
    assert "No day" in result["again"] and 'aria-pressed="true">' in result["again"]
    assert result["none"].index("call the venue") > result["none"].index("You said you would")
    assert result["stays"] and result["refused"] == result["none"]
    assert "write-up has changed" in result["toast"]
    asked = {"meeting_id": 9, "text": "You: call the venue"}
    assert result["sent"] == [{**asked, "day": day} for day in ("2026-12-24", "", "2026-12-24")]
    assert result["choices"] == [
        ["2026-12-22", "Today"],
        ["2026-12-23", "Tomorrow"],
        ["2026-12-25", "Friday"],
        ["2026-12-28", "Monday"],
    ]
    assert result["friday"] == [
        ["2026-12-25", "Today"],
        ["2026-12-26", "Tomorrow"],
        ["2026-12-28", "Monday"],
        ["2027-01-01", "Friday"],
    ]


def test_the_calendar_stays_in_its_row_while_the_words_below_are_open(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        TODOS
        + """
const said = { speaker: "You", start: 5, end: 9 };
const places = [{ ...said, turns: [{ ...said, text: "I call." }] }];
S.proofs.set(9, { audio: true, basis: "",
  lines: [{ item: "You: call the venue", sure: true, places }] });
S.heard = { id: 9, n: 0 };
updateTodos();
const row = region("todo-list").innerHTML.split('<li class="mem')
  .find((one) => one.includes('class="proof"'));
return ["mem-w", "due-b", 'class="proof"'].map((part) => row.indexOf(part));
""",
    )
    assert -1 not in result and result == sorted(result)
