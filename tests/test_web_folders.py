"""Folders in the window (web/js): History filters by folder, an item is filed from its
pane, several chosen with ⌘/Ctrl- and Shift-click are filed together, Settings makes and edits
folders, and a meeting is renamed."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

HISTORY = """
const item = (id, extra = {}) => ({ id, mode: "dictation", status: "pasted", text: `words ${id}`,
  words: 2, created_at: new Date(Date.now() - (10 - id) * 60000).toISOString(), metadata: {},
  folder_id: null, folder: null, ...extra });
let folders = [{ id: 1, name: "Work", rule: "", count: 0 }];
H.routes["/api/folders"] = ({ method, body }) => {
  if (method === "GET") return { ok: true, folders };
  if (body.action === "create") {
    if (body.name.toLowerCase() === "work")
      return { ok: false, error: "There is already a folder called Work" };
    const folder = { id: 2, name: body.name, rule: body.rule || "",
      count: (body.move || []).length };
    folders = [...folders, folder];
    return { ok: true, folders, folder, moved: folder.count };
  }
  if (body.action === "update") {
    folders = folders.map((f) =>
      (f.id === body.id ? { ...f, name: body.name, rule: body.rule } : f));
    return { ok: true, folders, folder: folders.find((f) => f.id === body.id) };
  }
  folders = folders.filter((f) => f.id !== body.id);
  return { ok: true, folders, moved: 3 };
};
H.routes["/api/folders/move"] = ({ body }) => ({ ok: true, moved: body.ids.length,
  folders: folders.map((f) => (f.id === body.folder_id ? { ...f, count: body.ids.length } : f)) });
H.routes["/api/history"] = ({ query }) => ({ ok: true,
  items: query.get("folder") === "1" ? [item(3, { folder_id: 1, folder: "Work" })]
    : [item(5), item(4), item(3), item(2)] });
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return this.form.values[name]; } };
const form = (name, values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === `[data-form="${name}"]` ? { values } : null) } });
const click = (dataset, keys = {}) => onClick({ ...keys,
  target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const change = (input, value) => onChange({ target: { dataset: { input }, value } });
const detail = () => nodes.page.querySelector('[data-region="detail"]').innerHTML;
const list = () => nodes.page.querySelector('[data-region="list"]').innerHTML;
go("history");
await H.advance(0);
"""


def test_history_filters_by_folder_and_files_an_item_from_its_pane(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const offered = histFilters().slice(-3);
const picker = detail().includes('data-input="item-folder"')
  && detail().includes('<option value="new">New folder…</option>');
await change("hist-filter", "folder:1");
await H.advance(0);
const asked = H.requests.filter((r) => r.path === "/api/history").pop().query;
const filtered = S.hist.items.map((i) => i.id);
await change("hist-filter", "all");
await H.advance(0);
await change("item-folder", "1");
await H.advance(0);
const shown = () => S.hist.items.find((i) => i.id === S.sel);
const filed = { sel: S.sel, folder: shown().folder, toast: nodes.toast.textContent,
  sent: H.sent("/api/folders/move").pop().body };
await change("item-folder", "new");
const naming = detail().includes('data-form="new-folder"');
const typed = document.activeElement.dataset.input;
onInput({ target: { dataset: { input: "new-folder-name" }, value: "Home" } });
const unsaved = hasUnsavedWork();
await form("new-folder", { name: "Home" });
await H.advance(0);
return { offered, picker, asked, filtered, filed, naming, typed, unsaved,
  made: H.sent("/api/folders").pop().body, now: shown().folder,
  toast: nodes.toast.textContent, closed: S.newFolder };
""",
    )
    assert result == {
        "offered": [
            ["folder:1", "Work (0)"],
            ["folder:none", "Not in a folder"],
            ["status:cancelled", "Discarded"],
        ],
        "picker": True,
        "asked": "limit=40&folder=1&discarded=no",
        "filtered": [3],
        # The item shown while filtered stays chosen when the filter goes.
        "filed": {
            "sel": 3,
            "folder": "Work",
            "toast": "Moved it to Work",
            "sent": {"ids": [3], "folder_id": 1},
        },
        "naming": True,
        "typed": "new-folder-name",
        "unsaved": True,
        "made": {"action": "create", "name": "Home", "move": [3]},
        "now": "Home",
        "toast": "Made Home and moved it there",
        "closed": None,
    }


def test_several_items_are_chosen_and_filed_together(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
await click({ action: "select", id: "4" }, { metaKey: true });
const two = [...S.multi].sort();
const pane = detail().includes("2 selected") && detail().includes('data-input="bulk-folder"');
const marked = (list().match(/aria-selected="true"/g) || []).length;
await click({ action: "select", id: "2" }, { shiftKey: true });
const range = [...S.multi].sort();
await click({ action: "select", id: "3" }, { ctrlKey: true });
const without = [...S.multi].sort();
await change("bulk-folder", "1");
await H.advance(0);
const sent = H.sent("/api/folders/move").pop().body;
const filed = S.hist.items.filter((i) => i.folder === "Work").map((i) => i.id).sort();
const after = { multi: S.multi.size, toast: nodes.toast.textContent };
await click({ action: "select", id: "4" }, { metaKey: true });
await click({ action: "select", id: "4" }, { metaKey: true });
return { two, pane, marked, range, without, sent: { ...sent, ids: [...sent.ids].sort() },
  filed, after, back: { multi: S.multi.size, sel: S.sel } };
""",
    )
    assert result == {
        "two": [4, 5],
        "pane": True,
        "marked": 2,
        "range": [2, 3, 4, 5],
        "without": [2, 4, 5],
        "sent": {"ids": [2, 4, 5], "folder_id": 1},
        "filed": [2, 4, 5],
        "after": {"multi": 0, "toast": "Moved 3 items to Work"},
        "back": {"multi": 0, "sel": 5},
    }


def test_settings_makes_edits_and_deletes_folders(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
go("settings");
await H.advance(0);
const page = () => nodes.page.innerHTML;
const listed = page().includes("<h2>Folders</h2>") && page().includes("<b>Work</b>");
await click({ action: "fold-new" });
const typed = document.activeElement.dataset.input;
document.activeElement = new H.El("button"); // the form is sent with it
await form("folder", { name: "work", rule: "" });
const refused = page().includes("There is already a folder called Work");
await form("folder", { name: "Clients", rule: "acme" });
const made = page().includes("Meetings whose title contains “acme” go here");
await click({ action: "fold-edit", id: "2" });
const filled = page().includes('value="Clients"') && page().includes('value="acme"');
await form("folder", { name: "Customers", rule: "" });
const saved = H.sent("/api/folders").pop().body;
await click({ action: "fold-delete", id: "1" });
return { listed, typed, refused, made, filled, saved, toast: nodes.toast.textContent,
  left: S.folders.map((f) => f.name) };
""",
    )
    assert result == {
        "listed": True,
        "typed": "fold-name",
        "refused": True,
        "made": True,
        "filled": True,
        "saved": {"action": "update", "id": 2, "name": "Customers", "rule": ""},
        "toast": "Deleted Work; its 3 items stay in History",
        "left": ["Customers"],
    }


def test_a_meeting_is_renamed_and_filed_by_its_rule(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const meeting = item(5, { mode: "meeting", app_name: "Zoom" });
S.hist.items = [meeting];
S.sel = 5;
updateHistory();
const before = detail().includes("<b>Zoom call <button");
await click({ action: "title-edit" });
const editing = detail().includes('data-form="title"');
H.routes["/api/transcripts/5/title"] = ({ body }) => ({ ok: true,
  item: { ...meeting, metadata: { title: body.title }, folder_id: 1, folder: "Work" } });
await form("title", { title: "Acme weekly" });
await H.advance(0);
return { before, editing, after: detail().includes("<b>Acme weekly <button"),
  toast: nodes.toast.textContent };
""",
    )
    assert result == {
        "before": True,
        "editing": True,
        "after": True,
        "toast": "Renamed, and filed in Work by its rule",
    }


def test_a_title_that_could_not_be_saved_can_be_saved_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
S.hist.items = [item(5, { mode: "meeting", app_name: "Zoom" })];
S.titleEdit = { id: 5, text: "Acme weekly", saving: true };
H.routes["/api/transcripts/5/title"] = () => { throw new Error("The disk is full"); };
await saveTitle(5, "Acme weekly");
return { text: S.titleEdit.text, saving: S.titleEdit.saving };
""",
    )
    assert result == {"text": "Acme weekly", "saving": False}


def test_shift_click_runs_from_the_last_item_clicked_and_mixed_folders_choose_nothing(
    tmp_path: Path,
) -> None:
    """Found in the headless visual check: Shift-click ran from the first item, the move menu
    for items in different folders showed None (so choosing None did nothing), and filtering
    down to one chosen item highlighted it while the pane showed another."""

    result = run_page(
        tmp_path,
        HISTORY
        + """
H.routes["/api/history"] = ({ query }) => ({ ok: true,
  items: query.get("folder") === "1" ? [item(3, { folder_id: 1, folder: "Work" })]
    : [item(5), item(4), item(3, { folder_id: 1, folder: "Work" }), item(2)] });
setHistFilter("all");
await H.advance(0);
await click({ action: "select", id: "5" });
await click({ action: "select", id: "3" }, { metaKey: true });
const menu = detail().match(/data-input="bulk-folder"[^>]*>(.*?)<\\/select>/)[1];
await click({ action: "select", id: "2" }, { shiftKey: true });
const range = [...S.multi].sort();
await change("bulk-folder", "");
await H.advance(0);
const out = H.sent("/api/folders/move").pop().body;
await click({ action: "select", id: "5" });
await click({ action: "select", id: "3" }, { metaKey: true });
setHistFilter("folder:1");
await H.advance(0);
return { menu, range, out: { ...out, ids: [...out.ids].sort() },
  narrowed: { multi: S.multi.size, sel: S.sel,
    marked: (list().match(/aria-selected="true"/g) || []).length } };
""",
    )
    assert result == {
        "menu": '<option value="-" selected disabled>Choose…</option><option value="">None</option>'
        '<option value="1">Work</option><option value="new">New folder…</option>',
        "range": [2, 3, 5],  # from 3, the item last ⌘-clicked: not 4
        "out": {"ids": [2, 3, 5], "folder_id": None},
        "narrowed": {"multi": 0, "sel": 3, "marked": 1},
    }
