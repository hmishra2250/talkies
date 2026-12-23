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
  return `<div class="det"><div class="dh"><b>${fmt(ids.length)} selected</b><span><button type="button" class="link" data-action="multi-clear">Clear selection</button></span></div>
    <p class="why">${current === undefined ? "They’re in different folders." : current == null ? "None of them is in a folder." : `They’re in ${esc(S.folders.find((f) => f.id === current)?.name || "a folder")}.`} Choose a folder to move them all there.</p>
    <div class="acts folder-row"><span class="note">Move to</span><select class="field sel" data-input="bulk-folder" aria-label="Move to folder">${current === undefined ? '<option value="-" selected disabled>Choose…</option>' : ""}${folderOptions(current)}</select></div>${newFolderForm(ids)}</div>`;
}

// Click with ⌘ (Ctrl) to add or take out one more; with Shift, everything from the one shown.
function selectMany(id, range) {
  if (!S.multi.size && S.sel != null) S.multi.add(S.sel);
  const from = S.anchor ?? S.sel;
  if (range && from != null) {
    const ids = S.hist.items.map((item) => item.id);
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
  S.editing = false;
  updateHistory();
}

async function moveToFolder(ids, folderId, name = "") {
  try {
    const response = await sendJson("/api/folders/move", "POST", { ids, folder_id: folderId });
    S.folders = response.folders || S.folders;
    const folder = S.folders.find((f) => f.id === folderId);
    for (const item of new Set([...S.hist.items, ...(S.meetings || []), ...(S.meeting?.item ? [S.meeting.item] : [])])) {
      if (ids.includes(item.id)) {
        item.folder_id = folderId;
        item.folder = folder?.name || null;
      }
    }
    const what = ids.length > 1 ? `${fmt(ids.length)} items` : "It";
    showToast(folderId == null ? `${what} ${ids.length > 1 ? "are" : "is"} in no folder now` : `Moved ${ids.length > 1 ? what.toLowerCase() : "it"} to ${folder?.name || name}`);
    S.multi.clear();
    if (S.hist.filter.startsWith("folder:")) await loadHistory({ reset: true });
  } catch (error) {
    showToast(error.message, "error");
  }
  S.newFolder = null;
  if (showsItem()) updateHistory();
}

async function chooseFolder(select, ids) {
  if (select.value === "new") {
    S.newFolder = { ids, name: "" };
    updateHistory();
    return;
  }
  if (select.value === "-") return;
  await moveToFolder(ids, select.value ? Number(select.value) : null);
}

async function makeFolder(name) {
  const ids = S.newFolder?.ids || [];
  try {
    const response = await sendJson("/api/folders", "POST", { action: "create", name, move: ids });
    S.folders = response.folders || S.folders;
    for (const item of S.hist.items) {
      if (ids.includes(item.id)) {
        item.folder_id = response.folder.id;
        item.folder = response.folder.name;
      }
    }
    S.newFolder = null;
    S.multi.clear();
    showToast(`Made ${response.folder.name}${ids.length ? ` and moved ${ids.length > 1 ? `${fmt(ids.length)} items` : "it"} there` : ""}`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function saveTitle(id, title) {
  try {
    const response = await sendJson(`/api/transcripts/${id}/title`, "POST", { title });
    const before = knownItem(id)?.folder_id;
    replaceItem(response.item);
    for (const list of [S.meetings || [], S.notes || []]) {
      const at = list.findIndex((candidate) => candidate.id === id);
      if (at >= 0) list[at] = response.item;
    }
    S.titleEdit = null;
    if (response.item.folder_id != null && response.item.folder_id !== before) {
      await loadFolders();
      showToast(`Renamed, and filed in ${response.item.folder} by its rule`);
    } else showToast("Renamed");
  } catch (error) {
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
  return ["Folders", rows, "A meeting is filed by a rule when it’s saved or renamed, unless you’ve filed it already. Deleting a folder keeps what’s in it, in no folder.", true];
}

async function changeFolder(body, done) {
  try {
    const response = await sendJson("/api/folders", "POST", body);
    S.folders = response.folders || S.folders;
    S.fold = { open: false, editing: null, name: "", rule: "", error: "" };
    S.hist.stale = true;
    showToast(done(response));
  } catch (error) {
    if (body.action === "delete") showToast(error.message, "error");
    else S.fold.error = error.message;
  }
  updatePage();
}
