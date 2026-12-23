"""What people who had never seen the window stumbled over: a narrow one, one without a mouse, and
one with nothing on the computer that can rewrite."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

SAID = """
const item = (id, text, more = {}) => ({ id, mode: "dictation", status: "pasted", text, words: 3,
  created_at: "2026-12-22T09:00:00+00:00", audio_path: "a.wav", metadata: {}, ...more });
const el = (dataset) => ({ dataset,
  closest: (what) => (what.includes("[data-action]") ? el(dataset) : null) });
"""


def test_a_day_typed_plainly_is_said_over_what_was_found(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
let day = { name: "Tuesday, December 22", typed: "pricing on:2026-12-22", used: true };
const items = [item(1, "The pricing page")];
H.routes["/api/history"] = () => ({ ok: true, items, total: 1, day });
S.hist.query = "pricing tuesday";
go("history"); await H.advance(0); await loadHistory({ reset: true }); updateHistory();
const used = region("list").innerHTML;
day = { ...day, used: false };
await loadHistory({ reset: true }); updateHistory();
const offered = region("list").innerHTML;
const pressed = onClick({ target: el({ action: "hist-day" }) });
await H.advance(0); await pressed;
return { used, offered, asked: S.hist.query };
""",
    )
    assert "1 result from Tuesday, December 22" in result["used"]
    assert "Only from Tuesday, December 22</button>" in result["offered"]
    assert result["asked"] == "pricing on:2026-12-22"


def test_return_in_the_search_copies_what_is_shown_not_an_older_answer(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [item(1, "The pricing page")], total: 1 });
go("history"); await H.advance(0);
S.hist.query = "pricing"; await loadHistory({ reset: true }); S.sel = 1; updateHistory();
const done = [];
doItem = (action) => done.push(action);
const target = { dataset: { input: "hist-query" }, matches: () => true, closest: () => null };
const press = () => itemKey({ key: "Enter", target, preventDefault() {} });
press();
S.hist.query = "pricing p"; // typed on, and not looked up yet
press();
return done;
""",
    )
    assert result == ["copy"]


def test_a_mode_that_rewrites_says_when_nothing_can(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.settings = { notes_provider: "local", options: {}, switches: {} };
S.notesModel = null;
const without = modeModelNote({ model: "rewrite" });
S.notesModel = { name: "Qwen" };
return { without, there: modeModelNote({ model: "rewrite" }), plain: modeModelNote({ model: "" }) };
""",
    )
    assert "needs a model, and none is running" in result["without"]
    assert 'data-action="answerers-open"' in result["without"]
    assert "Set it up" not in result["there"] and result["plain"] == ""


def test_a_word_is_added_from_the_palette_as_on_its_own_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const sent = [];
H.routes["/api/replacements"] = ({ body }) => {
  sent.push(body);
  return { ok: true, settings: S.settings };
};
S.settings = { replacements: [{ phrase: "cube control", replacement: "kubectl" }] };
await addWord("cube cuddle -> kubectl");
await addWord("Priya");
return { sent, says: [wordSaid("cube cuddle -> kubectl"), wordSaid("Priya")],
  found: dictionaryRows("kube").map((row) => row.name), heard: dictionaryRows("cube").length,
  short: dictionaryRows("ku").length };
""",
    )
    assert result["sent"] == [
        {"phrase": "cube cuddle", "replacement": "kubectl"},
        {"phrase": "Priya", "replacement": "Priya"},
    ]
    assert result["says"] == ["When it hears “cube cuddle”, write “kubectl”", "Add “Priya”"]
    assert result["found"] == ["kubectl"] and result["heard"] == 1 and result["short"] == 0


def test_a_recording_that_failed_can_be_tried_with_another_model(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const lost = item(4, "", { status: "failed", shown: "x" });
S.models = { current: "parakeet-v3", installed: ["parakeet-v3", "whisper:small.en"] };
const offered = otherModelRow(lost, false);
S.models = { current: "parakeet-v3", installed: ["parakeet-v3"] };
const alone = otherModelRow(lost, false);
const written = { ...lost, status: "pasted", text: "Here", words: 1 };
H.routes["/api/transcripts/4/retry"] = () => ({ ok: true, item: written });
await retry(lost, "whisper:small.en");
return { offered, alone, sent: H.sent("/api/transcripts/4/retry").map((r) => r.body) };
""",
    )
    assert 'value="whisper:small.en"' in result["offered"] and "Retry with it" in result["offered"]
    assert 'data-setting="model"' in result["alone"]
    assert result["sent"] == [{"shown": "x", "model": "whisper:small.en"}]


def test_opening_something_from_home_brings_the_keyboard_to_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const items = [item(1, "The newest"), item(2, "The one opened")];
H.routes["/api/history"] = () => ({ ok: true, items, total: 2 });
const landed = [];
landOnRow = (id) => landed.push(id);
go("home"); await H.advance(0);
await openItem(2); await H.advance(0); await loadHistory({ reset: true }); updateHistory();
updateHistory(); // drawn again later: the keyboard stays where it has gone since
return { landed, sel: S.sel, landing: S.landing };
""",
    )
    assert result == {"landed": [2], "sel": 2, "landing": None}


def test_what_was_discarded_is_folded_away_and_not_counted(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const thrown = { mode: "note", status: "cancelled" };
S.notes = [item(1, "Kept", { mode: "note" }), item(2, "Thrown", thrown)];
const row = (one) => `<i>${one.text}</i>`;
const html = dayGroups(S.notes, row);
S.page = "notes";
return { html, none: dayGroups([S.notes[0]], row) };
""",
    )
    kept, folded = result["html"].split("<details")
    assert "Kept" in kept and "Thrown" not in kept
    assert "Discarded, 1" in folded and "Thrown" in folded and "open" not in folded.split(">")[0]
    assert "<details" not in result["none"]


def test_a_meeting_is_deleted_in_one_step_that_asks(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SAID
        + """
const call = item(7, "Hello", { mode: "meeting" });
S.hist.items = [call];
const thrown = { ...call, status: "cancelled" };
H.routes["/api/transcripts/7/status"] = () => ({ ok: true, item: thrown });
H.routes["/api/transcripts/7/delete"] = () => ({ ok: true });
await deleteItem(call);
const sent = (what) => H.sent(`/api/transcripts/7/${what}`);
return [sent("status").map((r) => r.body), sent("delete").length];
""",
    )
    assert result == [[{"status": "cancelled"}], 1]


def test_who_would_get_the_transcript_is_said_or_nobody_is_offered(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.notesModel = null;
S.settings = { switches: {} };
const open = writeUpRow(1);
S.settings = { switches: { never_send: true } };
return { open, shut: writeUpRow(1) };
""",
    )
    assert "Gives Anthropic the whole transcript" in result["open"]
    assert "ChatGPT" not in result["shut"] and "Never send anything” is on" in result["shut"]


def test_a_pane_of_settings_has_an_address_of_its_own(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
window.location.hash = "#settings/keys";
route();
const keys = [S.page, S.set.pane];
window.location.hash = "#settings/nothing";
route();
return { keys, unknown: [S.page, S.set.pane] };
""",
    )
    assert result == {"keys": ["settings", "keys"], "unknown": ["settings", "keys"]}


def test_the_sheet_of_keys_begins_with_the_pages_own(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const named = ([group, rows]) => [group, rows.map(([name]) => name)];
const names = () => Object.fromEntries(sheetGroups().map(named));
S.page = "todos";
const todos = names();
S.page = "settings";
return { first: Object.keys(todos)[0], todos: todos["On this page"],
  everywhere: todos["In this window"], settings: Object.keys(names()) };
""",
    )
    assert result["first"] == "On this page"
    assert {"Set the day it is due", "Copy the list"} <= set(result["todos"])
    assert not {"Copy as an update", "Share the notes"} & set(result["everywhere"])
    assert "On this page" not in result["settings"] and "In a list" not in result["settings"]


def test_a_failed_recording_restored_can_be_tried_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const one = { id: 3, mode: "dictation", status: "cancelled", text: "", audio_path: "/a.wav",
  metadata: {}, created_at: "2026-12-23T10:00:00+00:00", words: 0 };
S.hist.items = [one, { ...one, id: 4, text: "hello" }];
S.page = "history";
for (const id of [3, 4]) {
  H.routes[`/api/transcripts/${id}/status`] = ({ body }) => (
    { ok: true, item: { ...one, id, ...body } });
  S.sel = id;
  await Promise.all([doItem("restore"), H.advance(0)]);
}
return [3, 4].map((id) => H.sent(`/api/transcripts/${id}/status`).map((r) => r.body.status));
""",
    )
    assert result == [["failed"], ["saved"]]
