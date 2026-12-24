"""Notes put right where they stand, and My notes after the meeting (js/writeup-edit.js and
js/my-notes.js). What a corrected line does to what is read out of it: test_corrections.py."""

from __future__ import annotations

import json
from pathlib import Path

from test_web_app import run_page
from test_web_meeting import MEETING, TALK

NOTES = """**In short:** It went **well**.

**Action items**
- [ ] You: send it
- [x] Leo: test it"""

PAGE = (
    MEETING
    + TALK
    + f"let item = talk({{ summary: {json.dumps(NOTES)}, summary_model: 'gemma' }});"
    + r"""
let refuse = "";
const show = async (metadata = {}) => {
  item = talk({ ...item.metadata, ...metadata });
  await open(item);
};
const lines = () => item.metadata.summary.split("\n");
H.routes["/api/notes/line"] = ({ body }) => {
  if (refuse) return { ok: false, error: refuse };
  const all = lines();
  const mark = lines()[body.line].match(/^- \[.\] /)?.[0] || "";
  if (body.add) all.splice(body.line + 1, 0, "- [ ] " + body.text);
  else if (body.text.trim()) all[body.line] = mark + body.text;
  else all.splice(body.line, 1);
  const metadata = { ...item.metadata, summary: all.join("\n"), corrected: "now" };
  item = serve({ ...item, metadata });
  const line = body.add ? body.line + 1 : body.text.trim() ? body.line : null;
  return { ok: true, undo: "k1", line };
};
let keys = 0;
H.routes["/api/notes/mine"] = ({ body }) => {
  if (refuse && body.was !== undefined) return { ok: false, error: refuse };
  item = serve({ ...item, metadata: { ...item.metadata, notes: body.text } });
  keys += 1;
  return { ok: true, undo: `m${keys}` };
};
const box = (name = "line-words") => nodes.page.querySelector(`[data-input="${name}"]`);
const typed = (field, value) => { field.value = value;
  nodes.page.listeners.input.forEach((one) => one({ target: field })); };
const key = async (target, name, more = {}) => {
  let taken = false;
  lineKey({ key: name, target, preventDefault() { taken = true; }, ...more });
  await H.advance(0);
  await H.advance(0);
  return taken;
};
"""
)


def test_a_line_is_opened_with_its_words_and_saved_as_they_are_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
const name = html("mt-text").includes('aria-label="This line of the notes"');
const field = { value: box().value, name };
typed(box(), "You: send it to Bo");
await key(box(), "Enter");
return { field, sent: H.sent("/api/notes/line").map((one) => one.body), open: Boolean(box()),
  text: html("mt-text"), edit: html("mt-acts") };
""",
    )
    assert result["field"] == {"value": "You: send it", "name": True}
    assert result["sent"] == [
        {"id": 7, "line": 3, "was": "- [ ] You: send it", "text": "You: send it to Bo"}
    ]
    assert not result["open"] and "send it to Bo" in result["text"]
    assert 'data-action="line-edit"' in result["edit"]


def test_the_signs_of_markdown_are_not_in_the_field(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """return ["- [x] Leo: **test** it", "## Decisions", "**Action items:**", "1. one", "* a*b",
  "**In short:** it went **well**", "_quiet_", "", "- [ ] "].map(lineWords);""",
    )
    assert result == [
        "Leo: test it", "Decisions", "Action items", "one", "a*b", "In short: it went well",
        "quiet", "", "",
    ]  # fmt: skip


def test_escape_leaves_the_line_and_nothing_is_sent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
typed(box(), "Another");
const taken = await key(box(), "Escape");
openLine(shownItem(), 3);
const again = box().value;
await key(box(), "Enter"); // as it was: nothing to save
return { taken, again, open: Boolean(box()), sent: H.sent("/api/notes/line").length, page: S.page };
""",
    )
    assert result == {
        "taken": True, "again": "You: send it", "open": False, "sent": 0, "page": "meeting",
    }  # fmt: skip


def test_an_emptied_line_is_taken_out_and_a_new_one_goes_under_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 4);
typed(box(), "");
await key(box(), "Enter");
openLine(shownItem(), 3);
await key(box(), "Enter", { metaKey: true });
const fresh = box().value;
typed(box(), "Bo: ring them");
await key(box(), "Enter");
const sent = H.sent("/api/notes/line").map((one) => one.body.add);
return { fresh, summary: lines(), sent };
""",
    )
    assert result["fresh"] == ""
    assert result["summary"][2:] == [
        "**Action items**",
        "- [ ] You: send it",
        "- [ ] Bo: ring them",
    ]
    assert result["sent"][-1] is True and len(result["sent"]) == 2


def test_what_is_half_typed_is_there_on_coming_back_and_an_untouched_field_is_not(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
typed(box(), "You: send it to B");
const unsaved = hasUnsavedWork();
go("home");
await H.advance(0);
await open(item);
const back = box()?.value;
await key(box(), "Escape");
openLine(shownItem(), 3);
go("home");
await H.advance(0);
return { unsaved, back, kept: S.lineDrafts.size, sent: H.sent("/api/notes/line").length };
""",
    )
    assert result == {"unsaved": True, "back": "You: send it to B", "kept": 0, "sent": 0}


def test_a_refused_line_keeps_its_words_and_says_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
typed(box(), "You: send it now");
refuse = "The notes have changed";
await key(box(), "Enter");
const first = { value: box().value, toast: nodes.toast.textContent };
// Written up again by another window: the line is gone, and what was typed isn't.
item = serve(talk({ summary: "Something else" }));
await refreshWritten([7]);
return { first, lost: html("mt-text") };
""",
    )
    assert result["first"]["value"] == "You: send it now"
    assert "The notes have changed" in result["first"]["toast"]
    assert "You: send it now" in result["lost"] and "its line is gone" in result["lost"]


def test_writing_up_again_asks_first_where_lines_were_corrected(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
H.routes["/api/meeting/write-up"] = () => ({ ok: true, writing: true });
await show({ corrected: "2026-12-23T10:00:00" });
const ask = { action: "write-up", with: "local", id: "7" };
await press(ask);
const first = { sent: H.sent("/api/meeting/write-up").length, text: html("mt-text") };
await press({ action: "replace-keep" });
const kept = html("mt-text").includes("Write up again?");
await press(ask);
await press({ ...ask, sure: "1" });
return { asked: first, kept, sent: H.sent("/api/meeting/write-up").map((one) => one.body.replace) };
""",
    )
    assert result["asked"]["sent"] == 0 and "Write up again?" in result["asked"]["text"]
    assert not result["kept"] and result["sent"] == [True]


def test_my_notes_can_be_typed_after_a_meeting_in_which_nothing_was(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
await press({ action: "mt-tab", value: "mine" });
const first = box("my-notes").value;
typed(box("my-notes"), "ring");
typed(box("my-notes"), "ring Bo");
const early = H.sent("/api/notes/mine").length;
await H.advance(1000);
typed(box("my-notes"), "ring Bo today");
go("home"); // before the pause is over
await H.advance(0);
return { first, early, sent: H.sent("/api/notes/mine").map((one) => one.body), left: S.mine.size };
""",
    )
    assert result["first"] == "" and result["early"] == 0 and result["left"] == 0
    assert [(one["was"], one["text"], one["since"]) for one in result["sent"]] == [
        ("", "ring Bo", ""), ("ring Bo", "ring Bo today", "m1"),
    ]  # fmt: skip


def test_my_notes_changed_elsewhere_are_not_written_over_unasked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show({ notes: "ring Bo" });
await press({ action: "mt-tab", value: "mine" });
const read = Boolean(box("my-notes"));
openMine(shownItem());
refuse = "Your notes have changed";
typed(box("my-notes"), "ring Bo now");
await H.advance(1000);
const says = nodes.page.querySelector('[data-part="mine-said"]').innerHTML;
await H.advance(1000);
const tries = H.sent("/api/notes/mine").length;
await press({ action: "mine-anyway" });
await H.advance(0);
return { read, says, tries, saved: item.metadata.notes };
""",
    )
    assert not result["read"]  # read until it is pressed
    assert "Not saved: Your notes have changed" in result["says"]
    assert result["tries"] == 1 and result["saved"] == "ring Bo now"


def test_redo_of_my_notes_shows_them_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
H.routes["/api/undo"] = ({ body }) => {
  const back = body.key === "again";
  item = serve({ ...item, metadata: { ...item.metadata, notes: back ? "ring Bo" : "" } });
  return { ok: true, item: { ...item, undo: back ? "first" : "again" } };
};
await press({ action: "mt-tab", value: "mine" });
typed(box("my-notes"), "ring Bo");
document.activeElement = document.body;
await closeMine(7);
await H.advance(0);
const read = html("mt-text").includes("ring Bo");
await Promise.all([takeBack("undo"), H.advance(0)]);
const undone = [Boolean(box("my-notes")), item.metadata.notes];
await Promise.all([takeBack("redo"), H.advance(0)]);
await H.advance(0);
return { read, undone, service: item.metadata.notes, shows: html("mt-text").includes("ring Bo") };
""",
    )
    assert result["service"] == "ring Bo" and result["shows"]


def test_a_note_added_by_an_assistant_shows_where_the_empty_field_was(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
await press({ action: "mt-tab", value: "mine" });
item = serve({ ...item, metadata: { ...item.metadata, notes: "from Claude: ring Bo" } });
await refreshWritten([7]);
await H.advance(0);
return { field: box("my-notes")?.value, shows: html("mt-text").includes("ring Bo") };
""",
    )
    assert result["shows"]


def test_words_typed_while_a_line_is_being_saved(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
typed(box(), "send it to Ana");
const saving = saveLine(shownItem(), { focus: false });
if (box()) typed(box(), "send it to Ana by Friday");
await H.advance(0); await saving; await H.advance(0);
return { draft: S.lineDrafts.get(7)?.text, now: lines()[3] };
""",
    )
    assert "by Friday" in (result["draft"] or result["now"])


def test_a_line_that_could_not_be_saved_as_another_was_opened(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
openLine(shownItem(), 3);
typed(box(), "send it to Ana, a long and careful sentence");
refuse = "Talkies is writing this meeting up";
await saveLine(shownItem(), { focus: false }); // as onLineLeft does when another line is pressed
await H.advance(0);
const waits = [...S.lineDrafts.values()].map((one) => one.text);
openLine(shownItem(), 4); // the double click on it
return { waits, drafts: [...S.lineDrafts.values()].map((one) => one.text) };
""",
    )
    assert result["waits"] == result["drafts"] == ["send it to Ana, a long and careful sentence"]


def test_my_notes_are_saved_again_after_one_save_did_not_get_there(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await show();
await press({ action: "mt-tab", value: "mine" });
const works = H.routes["/api/notes/mine"];
H.routes["/api/notes/mine"] = () => { throw new TypeError("Failed to fetch"); }; // restarting
typed(box("my-notes"), "ring Bo");
await H.advance(1000);
H.routes["/api/notes/mine"] = works;
typed(box("my-notes"), "ring Bo, and ten more minutes of notes");
await H.advance(60000);
go("home");
await H.advance(1000);
return { service: item.metadata.notes || "", left: S.mine.size, says: S.mine.get(7)?.problem };
""",
    )
    assert "ten more minutes" in result["service"]
