"use strict";

/* What can be done with the item shown beside the list, said once: the bar at the foot of its pane, the
   menu on a row and the keys all come from here. What is needed rarely is in More, a sheet over
   the bar. */

// As the keyboard in front of the user has them printed.
const KEY_NAMES = {
  mac: { Enter: "↩", " ": "space", Backspace: "⌫", Escape: "esc", "mod+Enter": "⌘↩" },
  gnome: { Enter: "Enter", " ": "Space", Backspace: "Del", Escape: "Esc", "mod+Enter": "Ctrl+Enter" },
};
const keyName = (key) => (mac() ? KEY_NAMES.mac : KEY_NAMES.gnome)[key] || key.toUpperCase();

function itemCommands(item) {
  const failed = item.status === "failed" && !deliveryFailed(item);
  const busy = S.busy.has(item.id);
  const canPlay = Boolean(item.audio_path);
  return [
    !failed && { action: "copy", name: "Copy", key: "Enter", main: true, icon: "copy", busy },
    (failed || (deliveryFailed(item) && deliveryPartial(item))) && canPlay && { action: "retry", name: busy ? "Transcribing…" : "Try again", key: failed ? "Enter" : "", main: failed, busy },
    !failed && Boolean(item.metadata?.summary) && { action: "copy-notes", name: "Copy notes", menu: true },
    canCheckDetails(item) && { action: "check-details", name: "Check details…", menu: true },
    canPin(item) && { action: "pin-toggle", name: pinLabel(item), menu: true, busy },
    canSnippet(item) && { action: "save-as-snippet", name: "Save as snippet…", menu: true },
    canShare(item) && { action: "share-open", name: "Share…", key: "s", menu: true },
    canRead(item) && { action: "read-out", name: "Read aloud", menu: true },
    !failed && !isGone(item) && { action: "edit", name: "Fix a word", key: "f" },
    canLook(item) && { action: "look-over", name: "Look it over", key: "l", menu: true },
    canPlay && { action: "play", name: S.playing === item.id ? "Pause" : "Play", key: " " },
    item.status === "cancelled" ? { action: "restore", name: "Restore", key: "r" } : null,
    item.status === "cancelled" ? { action: "delete-ask", name: "Delete…", key: "Backspace", last: true } : { action: "discard", name: "Discard", key: "Backspace", last: true },
  ].filter(Boolean);
}

function barButton({ action, name, key, main, icon, busy }) {
  return `<button type="button" class="btn${main ? " pri" : ""}" data-action="${action}"${busy ? " disabled" : ""}>${icon ? svg(icon) : ""}<span>${esc(name)}</span>${key ? `<kbd aria-hidden="true">${esc(keyName(key))}</kbd>` : ""}</button>`;
}

function itemBar(item) {
  if (S.editing) {
    const busy = S.busy.has(item.id);
    return `<div class="it-bar">${barButton({ action: "edit-save", name: "Save", key: "mod+Enter", main: true, busy })}${barButton({ action: "edit-cancel", name: "Cancel", key: "Escape" })}</div>`;
  }
  const open = moreOpen(item);
  return `<div class="it-bar" role="group" aria-label="What to do with it">${itemCommands(item).filter((one) => !one.menu).map(barButton).join("")}<button type="button" class="btn end" data-action="item-more" aria-expanded="${open}"><span>More</span><kbd aria-hidden="true">M</kbd></button></div>${moreSheet(item, open)}`;
}

/* ---------- More ---------- */

// Also open while something in it waits for an answer.
const moreOpen = (item) => Boolean(S.more || S.newFolder || S.spoken?.id === item.id || (S.replacing?.id === item.id && S.replacing.action === "again"));

function moreSheet(item, open) {
  const busy = S.busy.has(item.id);
  const long = ["meeting", "note"].includes(item.mode);
  const kept = Boolean(item.metadata?.private) || item.status === "cancelled";
  const row = (label, html) => (html ? `<div class="more-row"><span class="note">${label}</span><div>${html}</div></div>` : "");
  const failed = item.status === "failed";
  const rows = [
    row("Text", canCheckDetails(item) || canSnippet(item) ? `<div class="acts">${canCheckDetails(item) ? '<button type="button" class="btn" data-action="check-details" aria-haspopup="dialog">Check details…</button>' : ""}${canSnippet(item) ? '<button type="button" class="btn" data-action="save-as-snippet">Save as snippet…</button>' : ""}</div>` : ""),
    row("Recording", failed ? "" : `${againRow(item, busy)}${item.audio_path ? '<div class="acts"><button type="button" class="btn" data-action="compare-open">Compare models…</button></div>' : ""}`),
    folderRow([item.id], item.folder_id),
    failed || !long || !item.text ? "" : row("Save as", `<div class="acts">${saveFormats(item).map(([format, label]) => `<button type="button" class="btn" data-action="save-as" data-format="${format}">${label}</button>`).join("")}</div>`),
    failed ? "" : row("Sharing", `<div class="acts">${privateSwitch(Boolean(item.metadata?.private), item.id)}<span class="note">${kept ? "Kept away from AI assistants" : "Can be shared with AI assistants"}</span></div>${long ? sendButton(item) : ""}`),
    item.status === "cancelled" ? row("Discarded", '<div class="acts"><button type="button" class="btn del" data-action="delete-ask">Delete permanently…</button></div>') : "",
  ];
  return `<div class="it-more" data-region="item-more" role="group" aria-label="More"${open ? "" : " hidden"}>${rows.join("")}</div>`;
}

// Opened and closed in place: what is being read stays as it is.
function showMore(open) {
  S.more = open;
  if (!open) {
    S.newFolder = null;
    S.spoken = null;
    if (S.replacing?.action === "again") S.replacing = null;
  }
  const sheet = region("item-more");
  if (!sheet) return;
  sheet.hidden = !open;
  sheet.classList?.toggle("in", open); // it rises once, not each time it is drawn
  const button = region("detail").querySelector('[data-action="item-more"]');
  button?.setAttribute("aria-expanded", String(open));
  if (open) sheet.querySelector("button, select")?.focus({ preventScroll: true });
}

function closeMore() {
  const item = S.hist.items.find((one) => one.id === S.sel);
  if (!item || !moreOpen(item)) return false;
  const inside = region("item-more")?.contains(document.activeElement);
  showMore(false);
  if (inside) focusRow();
  return true;
}

/* ---------- the menu on a row ---------- */

let itemMenu = null; // the menu while it is open

function openItemMenu(x, y) {
  closeItemMenu();
  const item = S.hist.items.find((one) => one.id === S.sel);
  if (!item) return;
  const entry = ({ action, name, key, busy, folder }) =>
    `<button type="button" role="menuitem" tabindex="-1" data-action="${action}"${folder === undefined ? "" : ` data-folder="${folder ?? ""}"`}${busy ? " disabled" : ""}><span>${esc(name)}</span>${key ? `<kbd aria-hidden="true">${esc(keyName(key))}</kbd>` : ""}</button>`;
  let groups;
  if (S.multi.size > 1) {
    groups = [S.folders.map((f) => ({ action: "menu-folder", name: `Move to ${f.name}`, folder: f.id })), [{ action: "menu-folder", name: "Take out of its folder", folder: null }], bulkCommands(chosenItems()), [{ action: "multi-clear", name: "Clear selection", key: "Escape" }]];
  } else {
    const all = itemCommands(item);
    const again = S.again?.id === item.id && S.again.offered && canAgain(item);
    groups = [
      all.filter((one) => !one.last),
      [again && { action: "item-more", name: "Transcribe again…" }, { action: "item-more", name: "Folder and more…", key: "m" }].filter(Boolean),
      all.filter((one) => one.last),
    ];
  }
  itemMenu = document.createElement("div");
  itemMenu.className = "it-menu";
  itemMenu.setAttribute("role", "menu");
  itemMenu.setAttribute("aria-label", S.multi.size > 1 ? `${fmt(S.multi.size)} selected` : appName(item));
  itemMenu.innerHTML = groups.filter((group) => group.length).map((group) => group.map(entry).join("")).join('<hr role="separator">');
  document.body.append(itemMenu);
  const { width, height } = itemMenu.getBoundingClientRect();
  itemMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - width - 8))}px`;
  itemMenu.style.top = `${Math.max(8, y + height > window.innerHeight - 8 ? y - height : y)}px`;
  itemMenu.addEventListener("click", onMenuClick);
  itemMenu.addEventListener("keydown", onMenuKey);
  itemMenu.addEventListener("contextmenu", (event) => event.preventDefault());
  // The pointer and the arrow keys move the same highlight, as in a system menu.
  itemMenu.addEventListener("pointermove", (event) => event.target.closest("button")?.focus({ preventScroll: true }));
  itemMenu.querySelector("button")?.focus({ preventScroll: true });
}

function closeItemMenu({ back = false } = {}) {
  if (!itemMenu) return;
  itemMenu.remove();
  itemMenu = null;
  if (back) focusRow();
}

async function onMenuClick(event) {
  const chosen = event.target.closest("button");
  if (!chosen) return;
  closeItemMenu({ back: true });
  if (chosen.dataset.action === "menu-folder") await moveToFolder([...S.multi], chosen.dataset.folder ? Number(chosen.dataset.folder) : null);
  else await doItem(chosen.dataset.action);
}

function onMenuKey(event) {
  const entries = [...itemMenu.querySelectorAll("button:not(:disabled)")];
  const at = entries.indexOf(document.activeElement);
  const next = { ArrowDown: at + 1, ArrowUp: at < 0 ? -1 : at - 1, Home: 0, End: -1 }[event.key];
  event.stopPropagation();
  if (event.key === "Enter" || event.key === " ") return; // the button's own
  event.preventDefault();
  if (next !== undefined) entries.at(next % entries.length)?.focus();
  else if (event.key === "Escape" || event.key === "Tab") closeItemMenu({ back: true });
}

// A right-click, or the menu key: on the row under it, which is shown as if clicked.
function onItemMenu(event) {
  const row = event.target.closest?.('[data-action="select"]');
  if (!row || narrow()) return;
  event.preventDefault();
  const id = Number(row.dataset.id);
  if (!S.multi.has(id) && id !== S.sel) showItem(id);
  const box = row.getBoundingClientRect();
  const byKey = event.type === "keydown" || (!event.clientX && !event.clientY);
  openItemMenu(byKey ? box.left + 44 : event.clientX, byKey ? box.bottom - 2 : event.clientY);
}

/* ---------- the keys ---------- */

// As pressing its button does.
function doItem(action, data = {}) {
  const button = { dataset: { action, ...data }, closest: (what) => (what === "[data-action]" ? button : null) };
  return onClick({ target: button });
}

function focusRow() {
  if (reading()) return focusItem();
  region("list")?.querySelector(`[data-action="select"][data-id="${S.sel}"]`)?.focus({ preventScroll: true });
}

// In a narrow window the item is a page of its own: opened, the keys and a screen reader are in it.
function focusItem() {
  region("detail")?.querySelector(".det")?.focus({ preventScroll: true });
}

// The keys of the item shown, wherever on its page the focus is but in a field. Those that press a
// button by themselves (Return, space) are the item's only where no other button has the focus.
function itemKey(event) {
  // What is over the list has the keys: Backspace there must not discard what is behind it.
  if (event.defaultPrevented || !onList() || itemMenu || SHEET.isOpen() || lookOpen()) return false;
  const at = event.target;
  if (event.key === "ContextMenu" || (event.key === "F10" && event.shiftKey)) {
    onItemMenu(event);
    return true;
  }
  if (event.metaKey || event.ctrlKey || event.altKey) return false;
  const take = () => {
    event.preventDefault();
    return true;
  };
  if (event.key === "Escape" && closeMore()) return take();
  if (at.dataset?.input === "hist-query" && event.key === "ArrowDown") return goToRow(0) && take();
  // Return in the search does what the recording beside the list says it does, once what is listed
  // is what was typed.
  if (at.dataset?.input === "hist-query" && event.key === "Enter" && !event.isComposing) {
    const found = !narrow() && S.hist.query && S.hist.shownFor === S.hist.query && S.multi.size < 2 && S.hist.items.find((one) => one.id === S.sel);
    const main = found && itemCommands(found).find((one) => one.key === "Enter");
    if (!main) return false;
    if (!event.repeat && !main.busy) doItem(main.action);
    return take();
  }
  if (at.matches?.("input, textarea, select") || at.isContentEditable || S.editing) return false;
  if (S.multi.size > 1) {
    const key = event.key === "Delete" || (event.key === "Backspace" && mac()) ? "Backspace" : event.key;
    const act = key === "Escape" ? (S.wiping ? "wipe-cancel" : "multi-clear") : key.length > 1 && key !== "Backspace" ? "" : bulkCommands(chosenItems()).find((one) => one.key === key)?.action;
    if (act) {
      if (!event.repeat) doItem(act);
      return take();
    }
  }
  if (event.key === "Escape" && reading()) return goBack() && take();
  const row = Boolean(at.closest?.('[data-action="select"]'));
  const free = row || !at.closest?.('button, a, summary, [role="slider"]');
  if (free && moveKey(event)) return true;
  const item = S.hist.items.find((one) => one.id === S.sel);
  // A narrow window's list has no item beside it: the keys are for the row they are pressed on, and
  // Return and the space bar open it.
  const alone = narrow() && !S.reading;
  if (!item || S.multi.size > 1 || (alone && (!row || event.key === "Enter" || event.key === " "))) return false;
  let key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  if (key === "Delete") key = "Backspace"; // both of a Mac's, and a PC's own
  else if (key === "Backspace" && !mac()) return false;
  const command = shapeKey(item, key) || (key === "m" ? { action: "item-more" } : itemCommands(item).find((one) => one.key === key));
  if (!command || (!free && key.length > 1) || (!free && key === " ")) return false;
  if (alone && !event.repeat && (command.shape || ["edit", "item-more", "delete-ask"].includes(command.action))) showItem(item.id); // where it is done
  if (!event.repeat && !command.busy) doItem(command.action, command.shape ? { shape: command.shape } : {});
  return take();
}

/* ---------- dragging a row out ---------- */

// Its words, as plain text, for whatever app they are dropped on; of all the rows chosen together.
function onRowDrag(event) {
  const row = event.target.closest?.('[data-action="select"]');
  if (!row || !event.dataTransfer) return;
  const id = Number(row.dataset.id);
  const several = S.multi.size > 1 && S.multi.has(id);
  const texts = S.hist.items.filter((item) => (several ? S.multi.has(item.id) : item.id === id)).map((item) => shapeText(item)).filter((text) => text?.trim());
  if (!texts.length) {
    event.preventDefault();
    return;
  }
  event.dataTransfer.setData("text/plain", texts.join("\n\n"));
  event.dataTransfer.effectAllowed = "copy";
}

function listenForItems() {
  document.addEventListener("keydown", itemKey);
  document.addEventListener("contextmenu", onItemMenu);
  document.addEventListener("dragstart", onRowDrag);
  document.addEventListener("pointerdown", (event) => {
    if (itemMenu && !itemMenu.contains(event.target)) closeItemMenu();
    if (!event.target.closest?.('[data-region="item-more"], [data-action="item-more"]')) closeMore();
  });
  document.addEventListener("scroll", () => closeItemMenu(), true);
  window.addEventListener("resize", () => closeItemMenu());
  window.addEventListener("blur", () => closeItemMenu());
  // The bar's Play says what pressing it does next.
  for (const type of ["play", "pause", "ended"]) nodes.player.addEventListener(type, paintPlayButton);
}

function paintPlayButton() {
  const name = region("detail")?.querySelector('.it-bar [data-action="play"] span');
  if (name) name.textContent = S.playing === S.sel ? "Pause" : "Play";
}
