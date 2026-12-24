"use strict";

/* Folders: where an item is filed, chosen in its pane, or for several chosen in the list. */

function folderOptions(current) {
  // undefined: several items in different folders, so none of these is chosen ("Choose…" is).
  return `<option value=""${current === null ? " selected" : ""}>None</option>${S.folders
    .map((f) => `<option value="${f.id}"${f.id === current ? " selected" : ""}>${esc(f.name)}</option>`)
    .join("")}<option value="new">New folder…</option>`;
}

function newFolderForm(ids) {
  const nf = S.newFolder;
  if (!nf || nf.ids.join() !== ids.join()) return "";
  return `<form class="askq" data-form="new-folder"><input class="field" name="name" data-input="new-folder-name" maxlength="60" required value="${esc(nf.name)}" placeholder="Folder name" aria-label="New folder’s name" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri">Make and move</button><button type="button" class="btn" data-action="new-folder-cancel">Cancel</button></form>`;
}

function folderRow(ids, current) {
  const several = mac() ? "⌘-click" : "Ctrl-click";
  return `<div class="acts folder-row"><span class="note">Folder</span><select class="field sel" data-input="item-folder" aria-label="Folder" title="To file several at once, ${several} or Shift-click them in the list">${folderOptions(current ?? null)}</select></div>${newFolderForm(ids)}`;
}

function bulkCard() {
  const ids = [...S.multi];
  const chosen = S.hist.items.filter((item) => S.multi.has(item.id));
  const folders = new Set(chosen.map((item) => item.folder_id ?? null));
  const current = folders.size === 1 ? [...folders][0] : undefined;
  return `<div class="it-card"><div class="det"><div class="dh"><b>${fmt(ids.length)} selected</b><span><button type="button" class="link" data-action="multi-clear">Clear selection</button></span></div>
    <p class="why">${current === undefined ? "They’re in different folders." : current == null ? "None of them is in a folder." : `They’re in ${esc(S.folders.find((f) => f.id === current)?.name || "a folder")}.`} Choose a folder to move them all there.</p>
    <div class="acts folder-row"><span class="note">Move to</span><select class="field sel" data-input="bulk-folder" aria-label="Move to folder">${current === undefined ? '<option value="-" selected disabled>Choose…</option>' : ""}${folderOptions(current)}</select></div>${newFolderForm(ids)}${bulkWipe(ids)}</div>${bulkBar(chosen)}</div>`;
}

// Click with ⌘ (Ctrl) to add or take out one more; with Shift, everything from the one shown.
function selectMany(id, range) {
  if (!S.multi.size && S.sel != null) S.multi.add(S.sel);
  const from = S.anchor ?? S.sel;
  if (range && from != null) {
    const ids = inSight().map((item) => item.id);
    const [a, b] = [ids.indexOf(from), ids.indexOf(id)].sort((x, y) => x - y);
    if (a >= 0) ids.slice(a, b + 1).forEach((each) => S.multi.add(each));
  } else {
    if (S.multi.has(id)) S.multi.delete(id);
    else S.multi.add(id);
    S.anchor = id;
  }
  if (S.multi.size <= 1) {
    S.sel = S.multi.size ? [...S.multi][0] : id;
    S.multi.clear();
  }
  S.newFolder = null;
  S.wiping = null;
  leaveEditing();
  updateHistory();
}

async function moveToFolder(ids, folderId, name = "") {
  const before = placesOf(ids);
  const after = new Map(ids.map((id) => [id, folderId]));
  const goes = ids.some((id) => ["dictation", "command"].includes(knownItem(id)?.mode)) ? keptOutside() : "";
  try {
    await fileItems(after);
    const folder = S.folders.find((f) => f.id === folderId);
    const several = ids.length > 1;
    const what = several ? `${fmt(ids.length)} items` : "It";
    did({
      items: ids,
      said: folderId == null ? `${what} ${several ? "are" : "is"} in no folder now${goes && `, and kept${goes}`}` : `Moved ${several ? what : "it"} to ${folder?.name || name}`,
      undone: `Moved ${several ? what : "it"} back`,
      back: () => fileItems(before),
      again: () => fileItems(after),
    });
    S.multi.clear();
  } catch (error) {
    showToast(error.message, "error");
  }
  S.newFolder = null;
  if (showsItem()) updateHistory();
}

// "New folder…" was chosen: its name is typed at once. The menu took the mouse's release, so the
// page would wait for that before it draws the field.
function askFolderName(ids) {
  S.newFolder = { ids, name: "" };
  pressedAt = 0;
  updateHistory();
  nodes.page.querySelector('[data-input="new-folder-name"]')?.focus();
}

async function chooseFolder(select, ids) {
  if (select.value === "new") {
    askFolderName(ids);
    return;
  }
  if (select.value === "-") return;
  await moveToFolder(ids, select.value ? Number(select.value) : null);
}

async function makeFolder(name) {
  const ids = S.newFolder?.ids || [];
  const before = placesOf(ids);
  try {
    const { folder } = await sendFolder({ action: "create", name, move: ids });
    filedAs(ids, folder.id);
    S.newFolder = null;
    S.multi.clear();
    did({
      items: ids,
      said: `Made ${folder.name}${ids.length ? ` and moved ${ids.length > 1 ? `${fmt(ids.length)} items` : "it"} there` : ""}`,
      undone: `Removed ${folder.name}`,
      back: async () => {
        await fileItems(before);
        await removeFolder(folder);
      },
      again: async () => {
        await fileItems(new Map(ids.map((id) => [id, null])));
        await bringFolder(folder, ids);
      },
    });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

// A title, and the folder that goes with it: a rule may file a meeting by its name.
async function putTitle(id, title, folderId) {
  const { item } = await sendJson(`/api/transcripts/${id}/title`, "POST", { title });
  replaceEverywhere(item);
  if (folderId !== undefined && (item.folder_id ?? null) !== folderId) await fileItems(new Map([[id, folderId]]));
  return item;
}

async function saveTitle(id, title) {
  const known = knownItem(id);
  const before = { title: String(known?.metadata?.title || ""), folder: known?.folder_id ?? null };
  try {
    const item = await putTitle(id, title);
    const folder = item.folder_id ?? null;
    S.titleEdit = null;
    const filed = folder !== null && folder !== before.folder;
    if (filed) await loadFolders();
    did({
      item: id,
      said: filed ? `Renamed, and filed in ${item.folder} by its rule` : "Renamed",
      undone: before.title ? `It is called ${before.title} again` : "It has no name of its own again",
      back: () => putTitle(id, before.title, before.folder).then(() => ""),
      again: () => putTitle(id, title, folder).then(() => ""),
    });
  } catch (error) {
    if (S.titleEdit) S.titleEdit.saving = false; // the field stays, and can be saved again
    showToast(error.message, "error");
  }
  updatePage();
}

/* Settings, Folders: make, rename and delete them, and give one a rule that files meetings. */
function folderGroup() {
  const f = S.fold;
  const rows = S.folders
    .filter((folder) => folder.id !== f.editing)
    .map((folder) => {
      const what = `${fmt(folder.count)} ${plural(folder.count, "item")}${folder.rule ? `. Meetings whose title contains “${folder.rule}” go here` : ""}`;
      return `<div class="fr" data-row="folder-${folder.id}"><span><b>${esc(folder.name)}</b><span class="s">${esc(what)}</span></span><span class="acts" style="margin:0"><button type="button" class="btn" data-action="fold-edit" data-id="${folder.id}">Edit</button><button type="button" class="icon-btn" data-action="fold-delete" data-id="${folder.id}" aria-label="Delete ${esc(folder.name)}" title="Delete the folder; what’s in it stays in History">${svg("x")}</button></span></div>`;
    });
  if (f.open || f.editing != null) {
    rows.push(`<form class="addform stack" data-row="folder-new" data-form="folder">
      <label>Name<input class="field" name="name" data-input="fold-name" maxlength="60" required value="${esc(f.name)}" placeholder="Clients" autocomplete="off" spellcheck="true"></label>
      <label>File meetings here whose title contains (optional)<input class="field" name="rule" data-input="fold-rule" maxlength="100" value="${esc(f.rule)}" placeholder="Acme" autocomplete="off" spellcheck="false"></label>
      ${f.error ? `<p class="form-state err" role="status">${esc(f.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${f.editing != null ? "Save folder" : "Make folder"}</button><button type="button" class="btn" data-action="fold-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr" data-row="folder-new"><span><b>${S.folders.length ? "Another folder" : "No folders yet"}</b><span class="s">File dictations, notes and meetings from their pane in History</span></span><button type="button" class="btn" data-action="fold-new">New folder</button></div>`);
  }
  return ["Folders", rows, "A meeting is filed by a rule when it’s saved or renamed, unless you’ve filed it already. Deleting a folder keeps what’s in it, in no folder." + (keptOutside() && ` Dictations are then kept${keptOutside()}.`), true];
}

async function changeFolder(body) {
  const was = S.folders.find((folder) => folder.id === body.id);
  try {
    const { folder } = await sendFolder(body);
    S.fold = { open: false, editing: null, name: "", rule: "", error: "" };
    const put = ({ id, name, rule }) => sendFolder({ action: "update", id, name, rule: rule || "" }).then(() => "");
    if (was) did({ said: `Saved ${folder.name}`, undone: `${was.name} is as it was`, back: () => put(was), again: () => put(folder) });
    else did({ said: `Made ${folder.name}`, undone: `Removed ${folder.name}`, back: () => removeFolder(folder).then(() => ""), again: () => bringFolder(folder, []) });
  } catch (error) {
    S.fold.error = error.message;
  }
  updatePage();
}

async function deleteFolder(folder) {
  if (!folder) return;
  try {
    let { held, moved } = await removeFolder(folder);
    const items = !moved ? "" : moved === 1 ? "its item" : `its ${fmt(moved)} items`;
    did({
      said: `Deleted ${folder.name}${items ? `; ${items} ${moved === 1 ? "stays" : "stay"} in History${keptOutside() && `, dictations${keptOutside()}`}` : ""}`,
      undone: `${folder.name} is back${items ? `, with ${items}` : ""}`,
      back: () => bringFolder(folder, held),
      again: async () => {
        ({ held } = await removeFolder(folder));
      },
    });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}
