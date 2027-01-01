"""To-dos added by hand in the window (web/js/own-todos.js): typed in To-dos, or made of a line of
a meeting's transcript, and taken away or put back."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page
from test_web_meeting import MEETING, TALK

OWN = """
let own = [];
let number = 0;
H.routes["/api/todos/own"] = ({ body }) => {
  number += 1;
  const item = { own: number, text: body.text, say: body.text, whose: "you", group: "you",
    done: false, older: false, meeting_id: body.meeting_id || 0,
    title: body.meeting_id ? "Kickoff" : "", created_at: new Date().toISOString() };
  own = [item, ...own];
  return { ok: true, item };
};
H.routes["/api/todos/own/remove"] = ({ body }) => {
  const gone = own.find((one) => one.own === body.own);
  own = own.filter((one) => one !== gone);
  return { ok: true, was: { text: gone.text, added_at: "2026-12-01T10:00:00+00:00" } };
};
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: own });
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [] });
H.routes["/api/home/action"] = () => ({ ok: true, done: true });
const said = () => [...region("todo-list").innerHTML.matchAll(/class="say">([^<]*)/g)]
  .map((m) => m[1]);
const step = async (way) => { await Promise.all([takeBack(way), H.advance(0)]); };
"""


def test_a_to_do_is_typed_ticked_taken_away_and_put_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OWN
        + """
go("todos");
await H.advance(0);
const empty = region("todo-list").innerHTML;
openOwn();
const field = nodes.page.querySelector('[data-input="own-todo"]');
const typing = document.activeElement === field;
field.value = "  Call the venue ";
await addOwn(field);
const added = { said: said(), left: field.value, still: S.adding, toast: nodes.toast.textContent,
  at: region("todo-list").innerHTML.includes("Added today"),
  opens: region("todo-list").innerHTML.includes('data-action="open-item"') };
await step("undo");
const undone = said();
await step("redo");
const again = { said: said(), sent: H.sent("/api/todos/own").pop().body };
await tickTodo(S.todos.items[0], true);
const ticked = H.sent("/api/home/action").pop().body;
await removeOwn(own[0].own);
const removed = said();
await step("undo");
return { empty, typing, added, undone, again, ticked, removed, back: said() };
""",
    )
    assert "adds a to-do of your own" in result["empty"] and result["typing"]
    assert result["added"] == {
        "said": ["Call the venue"],
        "left": "",
        "still": True,
        "toast": result["added"]["toast"],
        "at": True,
        "opens": False,
    }
    assert "Added to To-dos: “Call the venue”" in result["added"]["toast"]
    assert result["undone"] == [] == result["removed"]
    # Put back, it is as it was: when it was added is kept.
    assert result["again"]["said"] == ["Call the venue"] == result["back"]
    assert result["again"]["sent"]["added_at"] == "2026-12-01T10:00:00+00:00"
    assert result["ticked"] == {"own": 2, "done": True}


def test_a_line_said_becomes_a_thing_to_do(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const made = (text, who = "Priya Raman", speaker = "them") => asTodo(
  [{ n: 0, text }], [{ start: 3, end: 8, speaker, text }], who).text;
const long = [{ start: 0, end: 4, speaker: "you", text: "Lovely. That is all I had." },
  { start: 5, end: 9, speaker: "you", text: "OK, I'll find the five people." },
  { start: 9, end: 12, speaker: "you", text: "Thanks." }];
const promised = (about, text = "I'll send the contract tomorrow.") => asTodo([{ n: 0, text }],
  [{ start: 3, end: 8, text, ...about }],
  speakerLabel(about, { "room-1": { name: "Asha Rao" } })).text;
return {
  mine: made("Yes, so I'll find the five people. I still have a list.", "You", "you"),
  theirs: made("I will send the draft on Friday."),
  asked: made("Could you please send me the numbers?"),
  unnamed: made("I'll find them.", "Speaker 3"),
  other: made("Right. The export drops every attachment."),
  room: promised({ speaker: "you", voice: "room-1" }),
  roomAsked: promised({ speaker: "you", voice: "room-1" }, "Could you send me the numbers?"),
  unclear: ["you", "mic", "them"].flatMap((speaker) => ["overlap", "uncertain"]
    .map((attribution) => promised({ speaker, attribution }))),
  moment: asTodo(long.map((line, n) => ({ n, text: line.text })), long, "You"),
};
""",
    )
    assert result == {
        "mine": "Find the five people",
        "theirs": "Priya: send the draft on Friday",
        "asked": "Send Priya the numbers",
        "unnamed": "Speaker 3: find them",
        "other": "The export drops every attachment",
        "room": "Asha: send the contract tomorrow",
        "roomAsked": "Send Asha the numbers",
        "unclear": ["Send the contract tomorrow"] * 6,
        "moment": {"text": "Find the five people", "start": 5, "end": 9},
    }


def test_a_line_of_the_transcript_is_made_a_to_do_with_its_moment(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + OWN
        + """
await open(talk());
const lines = () => region("mt-lines").innerHTML;
const more = /data-action="line-menu" data-of="(\\d+)"[^>]*tabindex="(-?\\d)"/g;
const buttons = [...lines().matchAll(more)].map((m) => [m[1], m[2]]);
openLineTodo(1);
const field = nodes.page.querySelector('[data-input="line-todo"]');
const form = { value: field.value, focus: document.activeElement === field };
field.value = "Show Ines the screens";
await addLineTodo(field);
const sent = H.sent("/api/todos/own").pop().body;
return { buttons, form, sent, closed: !lines().includes("line-todo") };
""",
    )
    assert [one for one in result["buttons"] if one[1] == "0"] == [["0", "0"]]
    assert result["form"] == {"value": "Lovely", "focus": True}
    assert result["sent"] == {
        "text": "Show Ines the screens", "meeting_id": 7, "start": 8, "end": 10,
    }  # fmt: skip
    assert result["closed"]


def test_copying_says_what_it_leaves_out_of_a_private_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OWN
        + """
own = [{ own: 1, text: "Ring Bo", say: "Ring Bo", whose: "you", group: "you", done: false,
         older: false, meeting_id: 0, title: "", created_at: new Date().toISOString() },
       { own: 2, text: "Find them", say: "Find them", whose: "you", group: "you", done: false,
         older: false, meeting_id: 7, title: "Kickoff", private: true,
         created_at: new Date().toISOString() }];
H.routes["/api/todos/copy"] = () => ({ ok: true, copied: 1 });
go("todos");
await H.advance(0);
const press = async () => {
  todoListKey({ key: "c", target: nodes.page });
  await H.advance(0);
  return nodes.toast.textContent;
};
const one = await press();
own = own.slice(0, 1);
await loadTodos();
return { one, none: await press() };
""",
    )
    assert "1 to-do copied, without the one from a private meeting." in result["one"]
    assert "1 to-do copied." in result["none"] and "private" not in result["none"]


def test_undoing_a_tick_that_made_the_to_do_takes_it_out(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const now = new Date().toISOString();
const line = { own: 3, text: "I'll call Bo.", say: "I'll call Bo.", whose: "you", group: "you",
  done: true, done_by: "Claude Code", ticked: now, older: false, meeting_id: 4, title: "Kickoff",
  created_at: now };
const was = { own: 3, text: line.text, meeting_id: 4, done_at: now, added_at: now,
  done_by: "Claude Code" };
let there = true;
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: there ? [{ ...line }] : [] });
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [] });
H.routes["/api/home/action"] = () => { there = false; return { ok: true, done: false, was }; };
H.routes["/api/todos/own"] = () => { there = true; return { ok: true, item: { ...line } }; };
H.routes["/api/todos/own/remove"] = () => { there = false; return { ok: true, was }; };
go("todos");
await H.advance(0);
await PROOF_ACTIONS["agent-undo"]({ dataset: { index: "0" } });
const undone = region("todo-list").innerHTML;
await Promise.all([takeBack("undo"), H.advance(0)]);
const back = region("todo-list").innerHTML;
await Promise.all([takeBack("redo"), H.advance(0)]);
return { undone, back, again: region("todo-list").innerHTML,
  put: H.sent("/api/todos/own").map((one) => one.body),
  taken: H.sent("/api/todos/own/remove").map((one) => one.body) };
""",
    )
    assert "call Bo" not in result["undone"] and "call Bo" not in result["again"]
    assert "Ticked by Claude Code" in result["back"]
    assert result["put"][0]["done_by"] == "Claude Code" and result["taken"] == [{"own": 3}]


def test_what_an_assistant_ticked_says_so_and_is_undone(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const mine = { text: "You: renew the lease", say: "Renew the lease", whose: "you", group: "you",
  done: true, done_by: "Claude Code", done_note: "https://example.com/<b>7", older: false,
  ticked: new Date().toISOString(), meeting_id: 4, title: "Kickoff",
  created_at: new Date().toISOString() };
const old = { ...mine, text: "You: old", say: "Old", ticked: "2026-01-01T10:00:00+00:00" };
const given = { ...mine, own: 3, text: "Call Bo", say: "Call Bo", done: false, done_by: undefined,
  added_by: "Codex" };
const copies = () => [mine, old, given].map((one) => ({ ...one }));
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: copies() });
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [] });
H.routes["/api/home/action"] = ({ body }) => {
  mine.done = body.done;
  return { ok: true, done: body.done, ...(body.done ? {} : { at: "2026-12-31T10:00:00+00:00",
    done_by: "Claude Code", done_note: "https://example.com/<b>7" }) };
};
go("todos");
await H.advance(0);
const list = region("todo-list").innerHTML;
await PROOF_ACTIONS["agent-undo"]({ dataset: { index: "0" } });
const undone = region("todo-list").innerHTML;
await Promise.all([takeBack("undo"), H.advance(0)]);
return { list, undone, sent: H.sent("/api/home/action").map((one) => one.body),
  back: region("todo-list").innerHTML };
""",
    )
    assert "Ticked by an assistant" in result["list"] and ">Old<" not in result["list"]
    assert "Ticked by Claude Code: https://example.com/&lt;b&gt;7" in result["list"]
    assert "Added by Codex" in result["list"]
    assert "Ticked by an assistant" not in result["undone"]
    assert "Renew the lease" in result["undone"]
    first, second = result["sent"]
    assert first["done"] is False and "done_by" not in first
    assert second["done"] and second["done_by"] == "Claude Code" and second["at"]
    assert "Ticked by Claude Code" in result["back"]
