"use strict";

/* A long dictation looked over before it is used: its blocks (blocks.py), each a thing that was
   said, to leave out, move, join, split and hear, down to one sentence of it; and what the speaker
   took back further on (second_thoughts.py), to leave out with one key. The words are the user's
   and stay as they are: the page sends the numbers of the sentences, never text. It is the
   window's sheet for History, and with ?look=1 the whole of the card over any app (macos_look.py),
   which it tells what to do by message (lookShell). */

const LOOK_LONG = 110; // words from which History offers it: about a minute of talking

const L = {
  view: null, // /api/look: { id, stamp, sentences, blocks, changes, way, into, there, play, copies, left }
  rows: [], // as they are to be pasted: { of: [sentences], gone: [those left out], out: all of it }
  at: 0,
  piece: null, // which of the lit block's sentences is lit, when one is
  both: [], // the changes of mind of which both are to stay
  before: [], // what ⌘Z goes back to
  warned: false, // told that something taken back is still in, since the last change
  said: "",
  usedOpen: 0, // the recording whose shorter version is unfolded in History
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

// Over them, once it has been looked over: the shorter version that was used, folded.
function lookUsed(item) {
  const used = item.metadata?.looked_over;
  if (!used?.text) return "";
  return `<details class="lk-used"${L.usedOpen === item.id ? " open" : ""}><summary data-action="look-used">You ${used.how === "pasted" ? "pasted" : "copied"} a shorter version, ${fmt(lookWords(used.text))} of ${fmt(item.words)} words</summary>
    <div class="txt">${esc(used.text)}</div><p class="why"><button type="button" class="link" data-action="look-copy">Copy the shorter version</button></p><div class="sect">The whole</div></details>`;
}

function lookShell(message) {
  const shell = window.webkit?.messageHandlers?.talkiesLook;
  if (!shell) return false;
  shell.postMessage(message);
  return true;
}

/* ---------- the blocks ---------- */

const lookWords = (text) => text.trim().split(/\s+/).filter(Boolean).length;
const lookStays = (row) => (row.out ? [] : row.of.filter((one) => !row.gone.includes(one)));
const lookKept = () => L.rows.filter((row) => lookStays(row).length);
const lookCount = (rows) => rows.reduce((sum, row) => lookStays(row).reduce((n, one) => n + lookWords(L.view.sentences[one].text), sum), 0);
const lookLit = () => (L.piece === null ? null : L.rows[L.at].of[L.piece]);

// One sentence, or a part of it: lit, left out, or one half of a change of mind.
function lookPiece(number, text) {
  if (!text) return "";
  const open = lookMinds().filter((one) => one.open);
  const marks = [
    number === lookLit() && "lk-lit",
    L.rows.some((row) => row.gone.includes(number)) && "lk-gone",
    open.some((one) => one.old.includes(number)) && "lk-took",
    open.some((one) => one.new.includes(number)) && "lk-now",
  ].filter(Boolean);
  return `<span class="lk-s${marks.length ? ` ${marks.join(" ")}` : ""}" data-s="${number}">${esc(text)}</span>`;
}

function lookRow(row, index) {
  const stays = lookStays(row);
  const of = (number) => L.view.sentences[number];
  const head = `<li role="option" id="look-${row.of[0]}" data-index="${index}" aria-selected="${index === L.at}"`;
  if (!stays.length) {
    const first = of(row.of[0]);
    const title = first.text.slice(0, first.title).replace(/[,;:.]$/, "");
    return `${head} class="out" aria-label="${esc(`Left out: ${title}`)}"><b class="lk-t">${esc(title)}${row.of.length > 1 || first.title < first.text.length ? "…" : ""}</b><span class="lk-out">Left out</span></li>`;
  }
  const lead = row.of.indexOf(stays[0]);
  const before = row.of.slice(0, lead).map((one) => lookPiece(one, of(one).text));
  // "Okay." alone says little: what comes after it is part of the title.
  const next = row.of[lead + 1];
  const two = lookWords(of(stays[0]).text) < 3 && stays.includes(next);
  const title = [lookPiece(stays[0], of(stays[0]).text.slice(0, of(stays[0]).title)), two ? lookPiece(next, of(next).text.slice(0, of(next).title)) : ""];
  const rest = [
    lookPiece(stays[0], of(stays[0]).text.slice(of(stays[0]).title).trim()),
    two ? lookPiece(next, of(next).text.slice(of(next).title).trim()) : "",
    ...row.of.slice(lead + (two ? 2 : 1)).map((one) => lookPiece(one, of(one).text)),
  ];
  const words = (parts) => parts.filter(Boolean).join(" ");
  return `${head}>${before.length ? `<p>${words(before)}</p>` : ""}<b class="lk-t">${words(title)}</b>${words(rest) ? `<p>${words(rest)}</p>` : ""}</li>`;
}

/* ---------- what was taken back ---------- */

// Each change of mind as it stands now. ``open``: what was taken back is still in, and the user
// hasn't said that both stay; or it is what is left of the two, or the last of them.
function lookMinds() {
  const order = L.rows.flatMap(lookStays);
  return L.view.changes.map((change, n) => {
    const old = change.old.filter((one) => order.includes(one));
    const now = change.new.filter((one) => order.includes(one));
    const alone = Boolean(old.length) && !now.length;
    const last = Boolean(old.length && now.length) && Math.max(...old.map((one) => order.indexOf(one))) > Math.max(...now.map((one) => order.indexOf(one)));
    return { ...change, n, still: old, alone, last, open: Boolean(old.length) && (alone || last || !L.both.includes(n)) };
  });
}

const lookSaid = (numbers) => numbers.map((one) => L.view.sentences[one].text).join(" ");

function lookMind() {
  const all = lookMinds();
  if (!all.length) return "";
  const open = all.filter((one) => one.open);
  if (!open.length) {
    // Where both stay it may have been none.
    const out = all.filter((one) => !one.still.length).length;
    if (!out) return "";
    const times = ["once", "twice"][out - 1] || `${fmt(out)} times`;
    return `<p class="lk-done">You changed your mind ${times}. What you took back is left out.</p>`;
  }
  const one = open[0];
  const head = one.alone
    ? "Only what you took back is still in"
    : one.last
      ? "What you took back now comes last"
      : `${one.sure ? "You changed your mind" : "Did you change your mind?"}${all.length > 1 ? `${one.sure ? "," : ""} ${one.n + 1} of ${all.length}` : ""}`;
  const quote = (name, numbers, mark, what) => `<dt>${name}</dt><dd><button type="button" class="lk-quote" data-look-do="mind" data-s="${numbers[0]}" title="Show it"><span class="lk-s ${mark}">${esc(lookSaid(numbers))}</span></button></dd>`;
  return `<div class="lk-change"><div class="lk-choose"><p>${head}</p><button type="button" class="btn" data-look-do="drop"><span>Leave out the first</span>${lookKey("d")}</button>${one.alone || one.last ? "" : `<button type="button" class="btn" data-look-do="both"><span>Keep both</span>${lookKey("k")}</button>`}</div>
    <dl>${quote("First", one.still, "lk-took")}${quote("Then", one.new, "lk-now")}</dl></div>`;
}

const lookKey = (key) => `<kbd aria-hidden="true">${esc({ up: "↑", down: "↓", left: "←", right: "→", altUp: mac() ? "⌥↑" : "Alt ↑", altDown: mac() ? "⌥↓" : "Alt ↓", undo: mac() ? "⌘Z" : "Ctrl Z" }[key] || keyName(key))}</kbd>`;

// What becomes of the words that are there already, before it happens.
function lookFate() {
  const { way, into, there, waits } = L.view;
  if (way === "replace") return `Replaces what is in ${into || "the app"}`;
  if (way === "paste") return waits ? "Nothing is pasted yet" : "";
  const app = there || into;
  return app ? `Only copied: the first one stays in ${app}` : "Only copied, to paste where you like";
}

function lookFoot() {
  const { way, into } = L.view;
  const row = L.rows[L.at];
  const out = !lookStays(row).length;
  const gone = L.piece === null ? out : row.gone.includes(lookLit());
  const playing = S.playing === L.view.id;
  const main = way === "copy" ? "Copy" : way === "replace" ? "Change it" : `Paste${into ? ` into ${into}` : ""}`;
  const button = (what, name, keys, { off = false, more = "", whole = "" } = {}) => `<button type="button" class="btn${more}" data-look-do="${what}"${off ? " disabled" : ""}${whole ? ` aria-label="${whole}" title="${whole}"` : ""}>${name ? `<span>${esc(name)}</span>` : ""}${lookKey(keys)}</button>`;
  const pair = (name, one, other) => `<span class="lk-pair" role="group" aria-label="${name}"><span class="lk-name" aria-hidden="true">${name}</span>${one}${other}</span>`;
  return `<div class="lk-tools">${[
    button("out", gone ? "Put back" : "Leave out", "x"),
    L.view.play ? button("play", playing ? "Stop" : "Play", " ", { off: out }) : "",
    button("split", "Split", "s", { off: out || row.of.length < 2 || L.piece === 0, whole: "Begin a new block with this sentence" }),
    button("join", "Join", "j", { off: !lookAbove(), whole: "Join to the block above" }),
    pair("Sentence", button("left", "", "left", { off: L.piece === null, whole: "The sentence before" }), button("right", "", "right", { off: out || L.piece === row.of.length - 1, whole: "The next sentence" })),
    pair("Move", button("up", "", "altUp", { off: L.at === 0, whole: "Move up" }), button("down", "", "altDown", { off: L.at === L.rows.length - 1, whole: "Move down" })),
  ].join("")}</div><div class="lk-end"><p>${esc(lookFate())}</p>${button("use", main, "Enter", { off: !lookKept().length || L.busy, more: " pri" })}</div>`;
}

// The block the lit one would join: the nearest above it that isn't left out.
function lookAbove() {
  if (!lookStays(L.rows[L.at]).length) return null;
  return L.rows.slice(0, L.at).findLast((row) => lookStays(row).length) || null;
}

function lookSum() {
  const kept = lookKept();
  const words = lookCount(kept);
  const all = L.view.sentences.reduce((sum, one) => sum + lookWords(one.text), 0);
  const copies = L.view.copies ? `, and ${L.view.copies === 1 ? "what you copied" : `the ${L.view.copies} things you copied`}` : "";
  return `${fmt(kept.length)} ${plural(kept.length, "block")}, ${words < all ? `${fmt(words)} of ${fmt(all)}` : fmt(words)} ${plural(all, "word")}${copies}`;
}

function paintLook({ follow = true } = {}) {
  const list = lookPart("list");
  const lit = lookLit();
  list.innerHTML = L.rows.map(lookRow).join("");
  list.setAttribute("aria-activedescendant", `look-${L.rows[L.at].of[0]}`);
  lookPart("sum").textContent = lookSum();
  const focused = lookHost.contains(document.activeElement) ? document.activeElement.dataset?.lookDo : "";
  lookPart("mind").innerHTML = lookMind();
  lookPart("foot").innerHTML = lookFoot();
  lookPart("said").textContent = L.said;
  lookPart("heard").textContent = lit === null ? "" : `${L.rows[L.at].gone.includes(lit) ? "Left out: " : ""}${L.view.sentences[lit].text}`;
  lookPart("undo").hidden = !L.before.length;
  if (focused) (lookHost.querySelector(`[data-look-do="${focused}"]:not(:disabled)`) || list).focus({ preventScroll: true });
  if (follow) (list.querySelector(".lk-lit") || list.querySelector('[aria-selected="true"]'))?.scrollIntoView?.({ block: "nearest" });
}

/* ---------- what is done with them ---------- */

const LOOK_DOES = {
  // The lit sentence, or the whole block; again, and it is back.
  out: () => {
    const one = lookLit();
    lookChange((row) => {
      if (one !== null) row.gone = row.gone.includes(one) ? row.gone.filter((other) => other !== one) : [...row.gone, one];
      else if (lookStays(row).length) row.out = true;
      else Object.assign(row, { out: false, gone: row.out && row.gone.length < row.of.length ? row.gone : [] });
      if (!lookStays(row).length) L.piece = null;
    });
  },
  join: () => {
    const above = lookAbove();
    if (!above) return;
    lookChange((row) => {
      const to = L.rows.find((one) => one.of[0] === above.of[0]);
      Object.assign(to, { of: [...to.of, ...row.of], gone: [...to.gone, ...row.gone] });
      L.rows = L.rows.filter((one) => one !== row);
      Object.assign(L, { at: L.rows.indexOf(to), piece: null });
    });
  },
  // A new block begins with the lit sentence; with none lit, the second is, to go on from there.
  split: () => {
    const row = L.rows[L.at];
    if (!lookStays(row).length || row.of.length < 2 || L.piece === 0) return;
    if (L.piece === null) {
      Object.assign(L, { piece: 1, said: "S again begins a block here. ← and → choose another sentence." });
      paintLook();
      return;
    }
    lookChange((one) => {
      const part = (of) => ({ of, gone: one.gone.filter((n) => of.includes(n)), out: false });
      L.rows.splice(L.at, 1, part(one.of.slice(0, L.piece)), part(one.of.slice(L.piece)));
      Object.assign(L, { at: L.at + 1, piece: null });
    });
  },
  left: () => lookStep(-1),
  right: () => lookStep(1),
  up: () => lookMove(-1),
  down: () => lookMove(1),
  undo: () => {
    const before = L.before.pop();
    if (!before) return;
    Object.assign(L, before, { warned: false, said: "" });
    paintLook();
    keepLook();
  },
  play: () => lookPlay(),
  use: () => lookUse(),
  leave: () => lookLeave(),
  mind: (button) => lookTo(Number(button.dataset.s)),
  // Exactly what was taken back, whatever block it is in; the rest of the block stays.
  drop: () => {
    const one = lookMinds().find((mind) => mind.open);
    if (!one) return;
    lookChange(() => {
      for (const row of L.rows) row.gone = [...new Set([...row.gone, ...one.still.filter((n) => row.of.includes(n))])];
      Object.assign(L, { at: L.rows.findIndex((row) => row.of.includes(one.still[0])), piece: null });
    });
  },
  both: () => {
    const one = lookMinds().find((mind) => mind.open);
    if (one && !one.alone && !one.last) lookChange(() => (L.both = [...L.both, one.n]));
  },
};

const lookState = () => ({ rows: L.rows, at: L.at, piece: L.piece, both: L.both });

function lookChange(change) {
  L.before.push(lookState());
  L.rows = L.rows.map((row) => ({ ...row }));
  Object.assign(L, { warned: false, said: "" });
  change(L.rows[L.at]);
  paintLook();
  keepLook();
}

// Talkies keeps the card as it stands, for Esc and for another dictation that begins meanwhile.
function keepLook() {
  const { id, stamp } = L.view;
  const rows = L.before.length ? L.rows : [];
  sendJson("/api/look/keep", "POST", { transcript_id: id, stamp, rows, both: L.both }).catch(() => {});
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

function lookGo(to, piece = null) {
  const at = Math.max(0, Math.min(L.rows.length - 1, to));
  if (at === L.at && piece === L.piece) return;
  Object.assign(L, { at, piece, said: "" });
  paintLook();
}

// → goes into the block, sentence by sentence; ← back, and out of it before the first.
function lookStep(by) {
  const row = L.rows[L.at];
  if (!lookStays(row).length) return;
  const to = L.piece === null ? (by > 0 ? 0 : -1) : L.piece + by;
  if (to >= row.of.length) return;
  lookGo(L.at, to < 0 ? null : to);
}

// To where a sentence stands, with it lit.
function lookTo(number) {
  const at = L.rows.findIndex((row) => row.of.includes(number));
  if (at < 0) return;
  lookGo(at, lookStays(L.rows[at]).length ? L.rows[at].of.indexOf(number) : null);
  lookPart("list").focus({ preventScroll: true });
}

async function lookPlay() {
  if (!L.view.play) return;
  if (S.playing === L.view.id) {
    stopAudio();
    paintLook({ follow: false });
    return;
  }
  const lit = lookLit();
  const said = (lit === null ? lookStays(L.rows[L.at]) : [lit]).map((one) => L.view.sentences[one]).filter((one) => one.start !== null);
  if (!said.length) return;
  const start = Math.min(...said.map((one) => one.start));
  const end = Math.max(...said.map((one) => one.end));
  await playPassage({ id: L.view.id, audio_path: true }, start, end);
  if (lookOpen()) paintLook({ follow: false });
}

async function lookUse() {
  const order = lookKept().map(lookStays);
  if (!order.length || L.busy) return;
  const open = lookMinds().filter((one) => one.open);
  if (open.length && !L.warned) {
    // Never sent by oversight: Return stops here once, and says why.
    lookTo(open[0].still[0]);
    Object.assign(L, { warned: true, said: `${open.length === 1 ? `Something you ${open[0].sure ? "" : "may have "}${open[0].sure ? "took" : "taken"} back is` : `${fmt(open.length)} things you took back are`} still in. D leaves it out. Return again ${L.view.way === "copy" ? "copies" : "pastes"} it as it is.` });
    paintLook();
    return;
  }
  const what = { transcript_id: L.view.id, stamp: L.view.stamp, order, ...(L.view.way === "copy" && !lookView ? { copy: true } : {}) };
  stopAudio();
  if (lookShell({ look: "paste", ...what })) return;
  L.busy = true;
  try {
    const answer = await sendJson("/api/look/paste", "POST", what);
    closeLook();
    showToast(answer.pasted ? "Pasted" : "Copied");
    replaceItem((await getJson(`/api/transcripts/${what.transcript_id}`)).item); // with what was used
    updateHistory();
  } catch (error) {
    if (!L.view) return; // used, and only History is behind
    L.said = error.message;
    paintLook({ follow: false });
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

const LOOK_KEYS = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", x: "out", Delete: "out", Backspace: "out", j: "join", s: "split", d: "drop", k: "both", " ": "play", Enter: "use", Escape: "leave" };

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
  else if (event.altKey && !["ArrowUp", "ArrowDown"].includes(key)) return;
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
    <p class="sr-only" data-look="heard" role="status"></p>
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
  const ends = [...view.blocks.slice(1), view.sentences.length];
  const rows = view.blocks.map((first, n) => ({ of: Array.from({ length: ends[n] - first }, (_, i) => first + i), gone: [], out: false }));
  Object.assign(L, { view, rows, at: 0, piece: null, both: [], before: [], warned: false, said: "", busy: false });
  if (view.left) {
    L.before.push(lookState());
    Object.assign(L, { rows: view.left.rows, both: view.left.both, said: "As you left it. Undo begins again." });
  }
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
  if (button && L.view) {
    LOOK_DOES[button.dataset.lookDo](button);
    lookKeepsKeys();
    return;
  }
  const piece = event.target.closest("[data-s]");
  const row = event.target.closest("[data-index]");
  // Words chosen with the pointer, to copy them, are left chosen.
  if (row && !String(window.getSelection?.() || "")) {
    const to = Number(row.dataset.index);
    // A click lights the block, and a second one the sentence under the pointer.
    lookGo(to, piece && to === L.at ? L.rows[to].of.indexOf(Number(piece.dataset.s)) : null);
    lookPart("list").focus({ preventScroll: true });
  }
  lookKeepsKeys();
});

// Safari and the Mac's own window give a button that is clicked no focus, and nothing keeps it on
// a click beside one: the keys would go to the page behind, or nowhere.
function lookKeepsKeys() {
  if (L.view && lookOpen() && !lookHost.contains(document.activeElement) && !String(window.getSelection?.() || "")) lookPart("list")?.focus({ preventScroll: true });
}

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
