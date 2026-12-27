"""⌘Z in the window (web/js/undo.js): what was done is said with an Undo, and taken back in turn."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

HISTORY = """
const item = (id, extra = {}) => ({
  id, mode: "dictation", status: "pasted", text: `words ${id}`, words: 2, folder_id: null,
  created_at: new Date(Date.now() - id * 1000).toISOString(), metadata: {}, shown: `s${id}`,
  ...extra,
});
const meeting = { mode: "meeting", status: "saved", metadata: { title: "Pilot" } };
let items = [item(1), item(2), item(3, meeting)];
let folders = [{ id: 7, name: "Clients", rule: "", count: 0 }];
const calls = [];
const change = (id, fields) => {
  items = items.map((one) => (one.id === id ? { ...one, ...fields } : one));
  return items.find((one) => one.id === id);
};
H.routes["/api/history"] = () => ({ ok: true, items });
H.routes["/api/folders"] = ({ method, body }) => {
  if (method === "GET") return { ok: true, folders };
  calls.push(body);
  if (body.action === "delete") {
    const held = items.filter((one) => one.folder_id === body.id).map((one) => one.id);
    folders = folders.filter((one) => one.id !== body.id);
    held.forEach((id) => change(id, { folder_id: null }));
    return { ok: true, folders, moved: held.length, held };
  }
  const folder = { id: body.id ?? 8, name: body.name, rule: body.rule || "", count: 0 };
  folders = [...folders, folder];
  (body.move || []).forEach((id) => change(id, { folder_id: folder.id }));
  return { ok: true, folders, folder };
};
H.routes["/api/folders/move"] = ({ body }) => {
  calls.push(body);
  body.ids.forEach((id) => change(id, { folder_id: body.folder_id }));
  return { ok: true, folders };
};
for (const id of [1, 2, 3]) {
  H.routes[`/api/transcripts/${id}/status`] = ({ body }) => ({ ok: true, item: change(id, body) });
  H.routes[`/api/transcripts/${id}/delete`] = () => ({ ok: true });
  H.routes[`/api/transcripts/${id}`] = ({ method, body }) => {
    if (method === "GET") return { ok: true, item: items.find((one) => one.id === id) };
    return { ok: true, item: { ...change(id, { ...body, edited: true }), undo: "key-1" } };
  };
}
S.folders = folders;
go("history");
await H.advance(0);
const key = (name, more = {}) => {
  const event = { key: name, metaKey: true, preventDefault() { this.taken = true; }, ...more };
  onWindowKey(event);
  return Boolean(event.taken);
};
const undo = async () => { key("z"); await H.advance(0); return nodes.toast.textContent; };
const redo = async () => {
  key("z", { shiftKey: true });
  await H.advance(0);
  return nodes.toast.textContent;
};
const status = (id) => items.find((one) => one.id === id).status;
"""


def test_several_steps_are_taken_back_and_done_again_in_turn(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const seen = [];
await setStatus(knownItem(1), "cancelled");
seen.push(nodes.toast.textContent, status(1));
await moveToFolder([1, 2], 7);
seen.push(nodes.toast.textContent, items.map((one) => one.folder_id));
seen.push(await undo(), items.map((one) => one.folder_id));
seen.push(await undo(), status(1));
seen.push(await undo());
seen.push(await redo(), status(1), await redo(), items.map((one) => one.folder_id));
seen.push(await redo());
await undo();
await setStatus(knownItem(2), "cancelled"); // something new: what was taken back is not done again
seen.push(await redo());
return seen;
""",
    )
    assert result == [
        "Discarded. It’s kept under Discarded until you delete it.",
        "cancelled",
        "Moved 2 items to Clients",
        [7, 7, None],
        "Moved 2 items back",
        [None, None, None],
        "Restored",
        "pasted",  # as it was, not only "saved"
        "Nothing to undo",
        "Discarded. It’s kept under Discarded until you delete it.",
        "cancelled",
        "Moved 2 items to Clients",
        [7, 7, None],
        "Nothing to redo",
        "Nothing to redo",
    ]


def test_what_is_kept_back_or_thrown_away_names_the_pages_that_still_show_it(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const pages = { said: "~/Clients/<acme>.html still shows it.", do: "Delete the file." };
const row = change(3, { pages });
H.routes["/api/transcripts/3/status"] = ({ body }) =>
  ({ ok: true, item: change(3, { ...body, pages }) });
H.routes["/api/transcripts/3/delete"] = () => ({ ok: true, message: "Deleted", pages });
H.routes["/api/meeting/private"] = ({ body }) => ({ ok: true, ...(body.private ? { pages } : {}) });
const seen = [];
await setPrivate({ dataset: { id: "3", on: "" } });
seen.push(nodes.toast.textContent, await undo());
await setStatus(knownItem(3), "cancelled");
seen.push(nodes.toast.textContent);
S.wiping = { ids: [3] };
await wipe();
seen.push(nodes.toast.textContent);
return { seen, page: [sendShown(row), meetingSaid(row)], none: pagesShown(item(4)) };
""",
    )
    still = "~/Clients/<acme>.html still shows it."
    assert result["seen"] == [
        f"Private: kept away from AI assistants. {still}",
        "Can be shared with assistants again",
        f"Discarded. It’s kept under Discarded until you delete it. {still}",
        f"Deleted 1 permanently. {still}",
    ]
    for page in result["page"]:
        assert "~/Clients/&lt;acme&gt;.html still shows it. Delete the file." in page
        assert 'data-id="more-collection"' in page
    assert result["none"] == ""


def test_the_keys_are_a_fields_own_while_it_has_the_cursor(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
await setStatus(knownItem(1), "cancelled");
const field = new H.El("input");
field.type = "text";
document.activeElement = field;
const typed = [key("z"), key("z", { shiftKey: true }), undoFromMenu("undo"), status(1)];
document.activeElement = document.body;
const menu = undoFromMenu("undo");
await H.advance(0);
return { typed, menu, status: status(1) };
""",
    )
    assert result == {"typed": [False, False, False, "cancelled"], "menu": True, "status": "pasted"}


def test_a_corrected_text_goes_back_by_the_services_key(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const keys = [];
H.routes["/api/undo"] = ({ body }) => {
  keys.push(body.key);
  const back = keys.length % 2;
  const text = back ? "words 1" : "words one";
  const next = `key-${keys.length + 1}`;
  return { ok: true, item: { ...change(1, { text, edited: !back }), undo: next } };
};
const draft = { value: "words one" };
nodes.page.querySelector = (what) => (what === '[data-input="draft"]' ? draft : null);
await saveEdit(knownItem(1));
const saved = nodes.toast.textContent;
const back = [await undo(), knownItem(1).text, knownItem(1).edited];
const again = [await redo(), knownItem(1).text];
const error = "Its text has changed since, so it was left as it is";
H.routes["/api/undo"] = () => ({ ok: false, error });
const refused = [await undo(), nodes.toast.dataset.tone, await undo()];
return { saved, keys, back, again, refused };
""",
    )
    assert result == {
        "saved": "Saved",
        "keys": ["key-1", "key-2"],
        "back": ["The text is as it was before your correction", "words 1", False],
        "again": ["Saved", "words one"],
        "refused": [
            "Its text has changed since, so it was left as it is",
            "error",
            "Nothing to undo",
        ],
    }


def test_a_folder_comes_back_with_what_was_in_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
await moveToFolder([2], 7);
await deleteFolder(S.folders[0]);
const gone = [nodes.toast.textContent, folders.length, items[1].folder_id];
const back = [await undo(), folders[0].name, items[1].folder_id, calls.at(-1)];
const out = [await undo(), items[1].folder_id];
return { gone, back, out };
""",
    )
    assert result == {
        "gone": ["Deleted Clients; its item stays in History", 0, None],
        "back": [
            "Clients is back, with its item",
            "Clients",
            7,
            {"action": "restore", "id": 7, "name": "Clients", "rule": "", "move": [2]},
        ],
        "out": ["Moved it back", None],
    }


def test_after_a_final_deletion_nothing_older_is_taken_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
await setStatus(knownItem(2), "cancelled");
const last = knownItem(1);
await setStatus(last, "cancelled");
S.deleting = 1;
await deleteItem(last);
const steps = TAKEN.done.length;
return { steps, said: await undo(), other: status(2) };
""",
    )
    assert result == {
        "steps": 0,
        "said": "It was deleted permanently, which can’t be undone",
        "other": "cancelled",
    }


def test_a_ticked_to_do_goes_back_with_the_day_it_was_done(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const todo = {
  meeting_id: 3, text: "You: call Leo", say: "Call Leo", done: true, title: "Pilot",
  created_at: "2026-12-20T10:00:00+05:30",
};
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: [todo] });
const sent = [];
H.routes["/api/home/action"] = ({ body }) => {
  sent.push(body);
  return { ok: true, done: body.done, ...(body.done ? {} : { at: "2026-12-21T09:00:00+05:30" }) };
};
go("todos");
await H.advance(0);
await tickTodo(S.todos.items[0], false);
const open = nodes.toast.textContent;
await takeBack("undo");
return { open, sent, back: nodes.toast.textContent, done: S.todos.items[0].done };
""",
    )
    assert result["open"] == "Still to do: “Call Leo”"
    assert result["sent"][1] == {
        "meeting_id": 3,
        "text": "You: call Leo",
        "done": True,
        "at": "2026-12-21T09:00:00+05:30",
    }
    assert result["back"] == "Done: “Call Leo”" and result["done"] is True


def test_an_app_given_to_a_mode_goes_back_to_the_one_that_had_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const mode = (name, extra = {}) => ({
  name, built_in: false, level: "standard", instruction: "", language: "", writes: "", key: "",
  kinds: [], apps: [], switches: {}, base: {}, own: {}, ...extra,
});
const view = (modes) =>
  ({ ok: true, default: "Everyday", next: "", kinds: [], languages: [], modes });
const everyday = mode("Everyday", { built_in: true, apps: ["Slack"] });
const mine = mode("Notes", { own: { fillers: false } });
const sent = [];
S.modes = view([everyday, mine]);
H.routes["/api/modes"] = ({ body }) => {
  sent.push(body);
  return view([{ ...everyday, apps: [] }, { ...mine, level: "exact", own: {}, apps: ["Slack"] }]);
};
await changeMode({ name: "Notes", fields: { apps: ["Slack"], level: "exact" } });
const said = nodes.toast.textContent;
await takeBack("undo");
const back = sent.splice(1);
// One removed comes back with all it had.
S.modes = view([everyday, mine]);
H.routes["/api/modes"] = ({ body }) => { sent.push(body); return view([everyday]); };
await removeMode("Notes");
await takeBack("undo");
return { said, back, restored: sent.at(-1), toast: nodes.toast.textContent };
""",
    )
    assert result["said"] == "Changed Notes"
    assert result["back"] == [
        {"name": "Everyday", "fields": {"apps": ["Slack"]}},
        {"name": "Notes", "fields": {"level": "standard", "apps": [], "fillers": False}},
    ]
    assert result["restored"]["name"] == "Notes" and result["restored"]["adding"] is True
    assert result["restored"]["fields"]["fillers"] is False
    assert result["toast"] == "Notes is back"


def test_sending_stopped_in_settings_is_never_turned_on_by_undo(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
let switches = { never_send: false, sound_cues: true, mcp_ask_by_voice: true };
const sent = [];
H.routes["/api/settings"] = () => ({ ok: true, settings: { switches } });
H.routes["/api/options"] = ({ body }) => {
  sent.push(body);
  switches = { ...switches, [body.key]: body.value };
  return { ok: true, settings: { switches } };
};
await loadSettings();
const button = { dataset: {}, setAttribute() {}, getAttribute: () => "false" };
await setOption(button, "sound_cues", false);
await takeBack("undo");
const switched = sent.map((one) => one.value);
await setOption(button, "sound_cues", false);
await setOption(button, "never_send", true);
await setOption(button, "mcp_ask_by_voice", false);
const count = sent.length;
await takeBack("undo");
return { switched, more: sent.length - count, said: nodes.toast.textContent };
""",
    )
    assert result == {
        "switched": [False, True],
        "more": 0,
        "said": "Undo leaves alone who gets your words. Change it where you did",
    }


def test_a_cleanup_level_taken_back_brings_its_six_switches_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const six = ["remove_fillers", "backtrack", "context_awareness"];
let level = "custom";
let switches = { remove_fillers: true, backtrack: false, context_awareness: false };
const answer = () =>
  ({ ok: true, settings: { switches, cleanup_level: level, cleanup_switches: six } });
H.routes["/api/settings"] = answer;
H.routes["/api/options"] = ({ body }) => {
  if (body.key === "cleanup_level") {
    level = body.value; // as the service: a level turns its switches, Custom leaves them
    if (level !== "custom") switches = Object.fromEntries(six.map((key) => [key, true]));
  } else {
    switches = { ...switches, [body.key]: body.value };
    level = "custom";
  }
  return answer();
};
await loadSettings();
await setCleanupLevel("polished");
const tried = { level, ...switches };
await takeBack("undo");
const back = { level, ...switches };
await takeBack("redo");
return { tried, back, again: { level, ...switches } };
""",
    )
    on = {"remove_fillers": True, "backtrack": True, "context_awareness": True}
    assert result["tried"] == result["again"] == {"level": "polished", **on}
    assert result["back"] == {
        "level": "custom",
        "remove_fillers": True,
        "backtrack": False,
        "context_awareness": False,
    }


def test_a_language_taken_back_brings_the_models_it_changed_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const choice = (value, label) => ({ value, label, downloaded: true, speaks: true });
let speech = { language: "en", model: "whisper:small.en", meeting_model: "v2" };
H.routes["/api/speech"] = () => ({ ok: true, ...speech,
  languages: ["en", "hi"].map((value) => ({ value, label: value, ready: true })),
  models: [choice("qwen", "Qwen3-ASR"), choice("whisper:small.en", "Whisper small")],
  meeting_models: [choice("", "The same as dictation"), choice("v2", "Parakeet v2")] });
H.routes["/api/options"] = ({ body }) => {
  speech = { ...speech, [body.key]: body.value };
  if (body.value === "hi") Object.assign(speech, { model: "qwen", meeting_model: "" });
  return { ok: true, settings: {} };
};
await loadSpeech();
await saveSpeech("language", "hi");
const said = nodes.toast.textContent;
const tried = { ...speech };
await takeBack("undo");
return { said, tried, back: speech, now: nodes.toast.textContent };
""",
    )
    assert result["said"] == (
        "The speech model is now Qwen3-ASR. Meetings now use the same model as dictation"
    )
    assert result["tried"] == {"language": "hi", "model": "qwen", "meeting_model": ""}
    assert result["back"] == {"language": "en", "model": "whisper:small.en", "meeting_model": "v2"}
    assert result["now"] == "As it was"


def test_what_is_gone_for_good_asks_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const people = [{ name: "Priya", meetings: 2, seconds: 60 }];
H.routes["/api/people"] = () => ({ ok: true, people });
H.routes["/api/people/forget"] = () => ({ ok: true, people: [] });
H.routes["/api/destinations"] = () => ({ ok: true, destinations: [] });
go("settings");
await H.advance(0);
S.people = people;
const slack = { id: "d1", name: "Team", kind: "slack", kind_label: "Slack", where: "slack.com" };
S.destinations = [slack];
const press = (action, data = {}) => {
  const target = { dataset: { action, ...data } };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? target : null) } });
};
await press("forget-person", { name: "Priya" });
const voice = [peopleGroup()[1][0], H.sent("/api/people/forget").length];
await press("forget-person-yes", { name: "Priya" });
const forgotten = H.sent("/api/people/forget").length;
await press("dest-delete", { id: "d1" });
const place = [destinationGroup()[1][0], H.sent("/api/destinations").length];
await press("dest-remove", { id: "d1" });
return { voice, forgotten, place, removed: H.sent("/api/destinations").length };
""",
    )
    assert "can’t be undone" in result["voice"][0] and result["voice"][1] == 0
    assert result["forgotten"] == 1
    assert "can’t be undone" in result["place"][0] and result["place"][1] == 0
    assert result["removed"] == 1


def test_the_windows_own_message_gets_the_button_and_its_key(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
did({ said: "Renamed", undone: "", back: async () => {}, again: async () => {} });
return H.posted.at(-1).toast;
""",
        search="?shell=native",
    )
    assert result == {
        "text": "Renamed",
        "tone": "ok",
        "button": "Undo",
        "command": "undo",
        "keys": "⌘Z",
        "above": 0,
    }


def test_after_undo_the_keyboard_is_on_the_row_the_keys_are_for(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const row = (id) => region("list").querySelector(`[data-action="select"][data-id="${id}"]`);
const on = () => [Number(document.activeElement.dataset.id), S.sel];
showItem(1);
row(1).focus();
await setStatus(knownItem(1), "cancelled");
row(2).focus(); // where the list put it, as the first is gone
const gone = on();
await undo();
return { gone, back: on() };
""",
    )
    assert result == {"gone": [2, 2], "back": [1, 1]}
