"use strict";

/* A long dictation looked over before it is used: its blocks (blocks.py), each a thing that was
   said, to leave out, move, join and hear. The words are the user's and stay as they are: the page
   sends the numbers of the blocks, never text. It is the window's sheet for History, and with
   ?look=1 the whole of the card over any app (macos_look.py), which it tells what to do by message
   (lookShell). */

const LOOK_LONG = 110; // words from which History offers it: about a minute of talking

const L = {
  view: null, // /api/look: { id, stamp, blocks, changes, way, into, play, copies }
  rows: [], // as they are to be pasted: { of: [numbers], out }
  at: 0,
  before: [], // what ⌘Z goes back to
  moved: false,
  asked: 0,
  back: null, // where the focus was
  busy: false,
};

const lookHost = document.querySelector("#look");
const lookPart = (name) => lookHost.querySelector(`[data-look="${name}"]`);
const lookOpen = () => !lookHost.hidden;
const canLook = (item) => ["dictation", "note"].includes(item.mode) && !["failed", "cancelled"].includes(item.status) && item.words >= LOOK_LONG;

// Under the words of a long one in History.
const lookLine = (item) => (canLook(item) ? `<p class="why"><button type="button" class="link" data-action="look-over">Look it over in blocks</button><kbd class="lk-k" aria-hidden="true">L</kbd></p>` : "");

function lookShell(message) {
  const shell = window.webkit?.messageHandlers?.talkiesLook;
  if (!shell) return false;
  shell.postMessage(message);
  return true;
}

/* ---------- the blocks ---------- */

const lookBlock = (number) => L.view.blocks[number];
const lookKept = () => L.rows.filter((row) => !row.out);
const lookCount = (rows) => rows.reduce((sum, row) => sum + row.of.reduce((n, one) => n + `${lookBlock(one).title} ${lookBlock(one).rest}`.trim().split(/\s+/).length, 0), 0);

// The key words of a block, each bold where it is said first.
function lookRest(block) {
  let html = "";
  let rest = block.rest;
  for (const key of block.keys) {
    const at = rest.search(new RegExp(`(?<![\\p{L}\\p{N}])${key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\p{N}])`, "u"));
    if (at < 0) continue;
    html += `${esc(rest.slice(0, at))}<b>${esc(key)}</b>`;
    rest = rest.slice(at + key.length);
  }
  return html + esc(rest);
}

function lookRow(row, index) {
  const first = lookBlock(row.of[0]);
  const parts = row.of.map((number, n) => {
    const block = lookBlock(number);
    const words = n ? `${esc(block.title)}${block.rest ? ` ${lookRest(block)}` : ""}` : lookRest(block);
    return words ? `<p>${words}</p>` : "";
  });
  const chosen = index === L.at;
  return `<li role="option" id="look-${row.of[0]}" data-index="${index}" aria-selected="${chosen}"${row.out ? ' class="out" aria-label="' + esc(`Left out: ${first.title}`) + '"' : ""}><b class="lk-t">${esc(row.out && first.rest ? `${first.title.replace(/[,;:.]$/, "")}…` : first.title)}</b>${row.out ? '<span class="lk-out">Left out</span>' : parts.join("")}</li>`;
}

function lookMind() {
  const { changes } = L.view;
  if (!changes.length) return "";
  const times = ["once", "twice"][changes.length - 1] || `${changes.length} times`;
  const each = changes.map((one, n) => `<button type="button" class="link" data-look-do="mind" data-n="${n}">“${esc(one.old)}”, then “${esc(one.new)}”</button>`);
  return `<p>You changed your mind ${times}: ${each.join("; ")}</p>`;
}

const lookKey = (key) => `<kbd aria-hidden="true">${esc({ up: "↑", down: "↓", altUp: mac() ? "⌥↑" : "Alt ↑", altDown: mac() ? "⌥↓" : "Alt ↓", undo: mac() ? "⌘Z" : "Ctrl Z" }[key] || keyName(key))}</kbd>`;

function lookFoot() {
  const { way, into } = L.view;
  const row = L.rows[L.at];
  const none = !lookKept().length;
  const playing = S.playing === L.view.id;
  const main = way === "copy" ? "Copy" : way === "replace" ? `Change it${into ? ` in ${into}` : ""}` : `Paste${into ? ` into ${into}` : ""}`;
  const button = (what, name, keys, off = false, more = "", whole = "") => `<button type="button" class="btn${more}" data-look-do="${what}"${off ? " disabled" : ""}${whole ? ` aria-label="${whole}" title="${whole}"` : ""}><span>${esc(name)}</span>${[].concat(keys).map(lookKey).join("")}</button>`;
  return [
    button("use", main, "Enter", none || L.busy, " pri"),
    button("out", row.out ? "Put back" : "Leave out", "x"),
    L.view.play ? button("play", playing ? "Stop" : "Play", " ", row.out) : "",
    button("join", "Join up", "j", !lookAbove(), "", "Join to the block above"),
    `<span class="lk-move" role="group" aria-label="Move">${button("up", "Move", "altUp", L.at === 0, "", "Move up")}${button("down", "", "altDown", L.at === L.rows.length - 1, "", "Move down").replace("<span></span>", "")}</span>`,
  ].join("");
}

// The block the lit one would join: the nearest above it that isn't left out.
function lookAbove() {
  if (L.rows[L.at].out) return null;
  return L.rows.slice(0, L.at).findLast((row) => !row.out) || null;
}

function lookSum() {
  const kept = lookKept();
  const words = `${fmt(lookCount(kept))} ${plural(lookCount(kept), "word")}`;
  const out = L.rows.length - kept.length;
  const copies = L.view.copies ? `, and ${L.view.copies === 1 ? "what you copied" : `the ${L.view.copies} things you copied`}` : "";
  return `${fmt(kept.length)} ${plural(kept.length, "block")}, ${words}${copies}${out ? `. ${fmt(out)} left out` : ""}`;
}

function paintLook({ follow = true } = {}) {
  lookPart("list").innerHTML = L.rows.map(lookRow).join("");
  lookPart("list").setAttribute("aria-activedescendant", `look-${L.rows[L.at].of[0]}`);
  lookPart("mind").innerHTML = lookMind();
  lookPart("sum").textContent = lookSum();
  const focused = lookHost.contains(document.activeElement) ? document.activeElement.dataset?.lookDo : "";
  lookPart("foot").innerHTML = lookFoot();
  lookPart("undo").hidden = !L.before.length;
  if (focused) (lookPart("foot").querySelector(`[data-look-do="${focused}"]:not(:disabled)`) || lookPart("list")).focus({ preventScroll: true });
  if (follow) lookPart("list").querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" });
}

/* ---------- what is done with them ---------- */

const LOOK_DOES = {
  out: () => lookChange((row) => (row.out = !row.out)),
  join: () => {
    const above = lookAbove();
    if (!above) return;
    lookChange((row) => {
      const to = L.rows.find((one) => one.of[0] === above.of[0]);
      to.of = [...to.of, ...row.of];
      L.rows = L.rows.filter((one) => one !== row);
      L.at = L.rows.indexOf(to);
    });
  },
  up: () => lookMove(-1),
  down: () => lookMove(1),
  undo: () => {
    const before = L.before.pop();
    if (!before) return;
    Object.assign(L, before);
    paintLook();
  },
  play: () => lookPlay(),
  use: () => lookUse(),
  leave: () => lookLeave(),
  mind: (button) => lookAtChange(Number(button.dataset.n)),
};

function lookChange(change) {
  L.before.push({ rows: L.rows, at: L.at });
  L.rows = L.rows.map((row) => ({ ...row }));
  change(L.rows[L.at]);
  paintLook();
}

function lookMove(by) {
  const to = L.at + by;
  if (to < 0 || to >= L.rows.length) return;
  lookChange((row) => {
    L.rows.splice(L.at, 1);
    L.rows.splice(to, 0, row);
    L.at = to;
  });
}

function lookGo(to) {
  const at = Math.max(0, Math.min(L.rows.length - 1, to));
  if (at === L.at) return;
  L.at = at;
  paintLook();
}

// To the block the new word stands in.
function lookAtChange(n) {
  const change = L.view.changes[n];
  const at = L.rows.findIndex((row) => row.of.includes(change.block));
  if (at < 0) return;
  L.at = at;
  paintLook();
  lookPart("list").focus({ preventScroll: true });
}

async function lookPlay() {
  if (!L.view.play) return;
  if (S.playing === L.view.id) {
    stopAudio();
    paintLook({ follow: false });
    return;
  }
  const row = L.rows[L.at];
  const blocks = row.of.map(lookBlock).filter((block) => block.start !== null);
  if (!blocks.length || row.out) return;
  const start = Math.min(...blocks.map((block) => block.start));
  const end = Math.max(...blocks.map((block) => block.end));
  await playPassage({ id: L.view.id, audio_path: true }, start, end);
  if (lookOpen()) paintLook({ follow: false });
}

async function lookUse() {
  const order = lookKept().map((row) => row.of);
  if (!order.length || L.busy) return;
  const what = { transcript_id: L.view.id, stamp: L.view.stamp, order, ...(L.view.way === "copy" && !lookView ? { copy: true } : {}) };
  stopAudio();
  if (lookShell({ look: "paste", ...what })) return;
  L.busy = true;
  try {
    const answer = await sendJson("/api/look/paste", "POST", what);
    closeLook();
    showToast(answer.pasted ? "Pasted" : "Copied");
  } catch (error) {
    lookPart("said").textContent = error.message;
  } finally {
    L.busy = false;
  }
}

async function lookLeave() {
  stopAudio();
  if (lookShell({ look: "leave" })) return;
  closeLook();
}

/* ---------- the keys ---------- */

const LOOK_KEYS = { ArrowUp: "up", ArrowDown: "down", x: "out", Delete: "out", Backspace: "out", j: "join", " ": "play", Enter: "use", Escape: "leave" };

function onLookKey(event) {
  if (!lookOpen()) return;
  event.stopPropagation(); // the page behind it has keys of its own
  if (event.key === "Escape") {
    event.preventDefault();
    lookLeave();
    return;
  }
  if (event.key === "Tab") return lookTab(event);
  if (!L.view) return;
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const mod = event.metaKey || event.ctrlKey;
  if (mod && key === "z" && !event.shiftKey) {
    event.preventDefault();
    LOOK_DOES.undo();
    return;
  }
  if (mod && key !== "Enter") return;
  // On a button, Return and space are the button's.
  if ((key === "Enter" || key === " ") && !mod && event.target.closest?.("button")) return;
  const steps = { ArrowUp: L.at - 1, ArrowDown: L.at + 1, Home: 0, End: L.rows.length - 1 };
  if (key in steps && !event.altKey) lookGo(steps[key]);
  else if (LOOK_KEYS[key]) LOOK_DOES[LOOK_KEYS[key]]();
  else return;
  event.preventDefault();
}

// Tab stays inside, as in every sheet.
function lookTab(event) {
  const stops = [...lookHost.querySelectorAll('[data-look="list"], button:not(:disabled)')];
  const at = stops.indexOf(document.activeElement);
  const next = event.shiftKey ? at - 1 : at + 1;
  if (at >= 0 && next >= 0 && next < stops.length) return;
  event.preventDefault();
  stops.at(event.shiftKey ? -1 : 0)?.focus();
}

/* ---------- opened and closed ---------- */

function lookShellHtml() {
  return `<div class="pal-out" data-look-do="leave"></div><div class="lk-box" role="dialog" aria-modal="true" aria-labelledby="look-title">
    <header class="lk-head" data-look="head"><h2 id="look-title">Look it over</h2><span data-look="sum"></span><button type="button" class="btn" data-look="undo" data-look-do="undo" hidden><span>Undo</span>${lookKey("undo")}</button><button type="button" class="btn" data-look-do="leave"><span>${L.view.waits ? "Don’t paste" : "Close"}</span>${lookKey("Escape")}</button></header>
    <ol class="lk-list" data-look="list" role="listbox" aria-label="What you said" tabindex="0"></ol>
    <div class="lk-mind" data-look="mind"></div>
    <p class="lk-said" data-look="said" role="status"></p>
    <footer class="lk-foot" data-look="foot"></footer>
  </div>`;
}

// From History (``copy``) it is only copied: the window itself is in front, not the app.
async function openLook(id, { copy = false } = {}) {
  L.asked += 1;
  const asked = L.asked;
  if (!lookOpen()) L.back = document.activeElement;
  let view;
  try {
    view = await getJson(`/api/look?id=${id}`);
  } catch (error) {
    if (lookView) lookShell({ look: "close" });
    else showToast(error.message, "error");
    return;
  }
  if (asked !== L.asked) return;
  if (copy) Object.assign(view, { way: "copy", waits: false });
  Object.assign(L, { view, rows: view.blocks.map((_block, n) => ({ of: [n], out: false })), at: 0, before: [], busy: false });
  lookHost.innerHTML = lookShellHtml();
  lookHost.hidden = false;
  if (!lookView) root.dataset.aside = "1";
  paintLook({ follow: false });
  lookPart("list").focus({ preventScroll: true });
  if (lookView) lookShell({ look: "size", height: Math.ceil(lookHeight()) });
}

// As tall as its words, so that the card has no empty end.
const lookHeight = () => ["head", "list", "mind", "said", "foot"].reduce((sum, part) => sum + lookPart(part).scrollHeight, 0);

function closeLook() {
  L.asked += 1;
  if (S.playing === L.view?.id) stopAudio();
  lookHost.hidden = true;
  lookHost.innerHTML = "";
  L.view = null;
  delete root.dataset.aside;
  if (L.back?.isConnected) L.back.focus({ preventScroll: true });
  L.back = null;
}

lookHost.addEventListener("keydown", onLookKey);
lookHost.addEventListener("click", (event) => {
  const button = event.target.closest("[data-look-do]");
  if (button && L.view) return void LOOK_DOES[button.dataset.lookDo](button);
  const row = event.target.closest("[data-index]");
  // Words chosen with the pointer, to copy them, are left chosen.
  if (row && !String(window.getSelection?.() || "")) {
    lookGo(Number(row.dataset.index));
    lookPart("list").focus({ preventScroll: true });
  }
});

// A block has been played to its end: its button says Play again.
nodes.player.addEventListener("pause", () => L.view && paintLook({ follow: false }));

// The card over any app: the menu bar app says which recording (macos_look.py), or its address does.
function bootLook() {
  nodes.player.addEventListener("ended", () => {
    S.playing = null;
    if (L.view) paintLook({ follow: false });
  });
  const first = Number(params.get("id"));
  if (first) openLook(first);
}
