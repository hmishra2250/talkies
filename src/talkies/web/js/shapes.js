"use strict";

/* One voice note, several shapes (shapes.py): as said, tidied, as a list, as a message, as a prompt
   for a coding agent. A row under the note's title, with the keys 1 to 5. A shape is written when it
   is first pressed and kept with the note, so it is there at once after that. What is shown is what
   Copy, Save as and Read aloud take. What was said is always first, and never changes. */

const SHAPES = [["said", "As said"], ["tidy", "Tidy"], ["list", "List"], ["message", "Message"], ["prompt", "Prompt for an agent"]];
const SHAPE_NAMES = Object.fromEntries(SHAPES);
const SHAPE_ONE = { tidy: "A tidy version", list: "A list", message: "A message", prompt: "A prompt for an agent" };
// What it is called while it is written, and once it is copied.
const SHAPE_WORDS = { tidy: "the tidy version", list: "the list", message: "the message", prompt: "the prompt" };

const shaping = {
  view: null, // { id, which }: the shape shown; none: as said
  who: null, // who writes one now (/api/shapes), and when that was asked
  asked: 0,
  busy: new Set(), // "id which" of those being written
  next: "", // the one to show when it is there, unless another was pressed meanwhile
  say: null, // { id, which, kind, why }: "agree" before it leaves, "held", "model" (none), "error"
  agreed: new Set(), // "id company": the notes whose words may go there
};

const canShape = (item) => item?.mode === "note" && item.status === "saved" && Boolean(item.text?.trim()) && !S.editing;
const shapeKept = (item, which) => item?.metadata?.shapes?.[which] || null;

// The shape of the item that is shown, "" for what was said.
function shapeShown(item) {
  if (!canShape(item) || shaping.view?.id !== item.id) return "";
  const { which } = shaping.view;
  return shapeKept(item, which) && !shapeKept(item, which).held ? which : "";
}

const shapeText = (item) => (shapeShown(item) ? shapeKept(item, shapeShown(item)).text : item?.text || "");
const shapeCopied = (which) => (SHAPE_WORDS[which] ? `${SHAPE_WORDS[which].replace(/^the ./, (start) => start.slice(4).toUpperCase())} copied` : "Copied");

/* ---------- who writes ---------- */

async function loadShaper({ fresh = false } = {}) {
  if (!fresh && Date.now() - shaping.asked < 20000) return shaping.who;
  shaping.asked = Date.now();
  try {
    const who = await getJson("/api/shapes");
    const changed = JSON.stringify(who) !== JSON.stringify(shaping.who);
    shaping.who = who;
    if (changed && onList()) updateHistory();
  } catch {
    shaping.who = null; // an older service, or none: the row stays, and says what went wrong when pressed
  }
  return shaping.who;
}

// Known to have nobody to write it: it is shown as not yet to be had, and pressed, says what is missing.
const cantShape = (item, which) => which !== "said" && Boolean(shaping.who) && !shaperThere(shaping.who) && !shaping.who.rules?.includes(which) && !shapeKept(item, which);
const shaperThere = (who) => Boolean(who && (who.by ? !who.cant : who.model));
const shaperName = (who) => who?.by || who?.model || "";

/* ---------- the row, and what it says ---------- */

function shapesRow(item) {
  if (!canShape(item)) return "";
  const shown = shapeShown(item) || "said";
  const tabs = SHAPES.map(([which, name], i) => {
    const busy = shaping.busy.has(`${item.id} ${which}`);
    const cant = cantShape(item, which);
    return `<button type="button" data-action="shape" data-shape="${which}" data-focus="shape-${which}" aria-pressed="${which === shown}"${busy ? ' aria-busy="true"' : ""}${cant ? ' class="cant"' : ""}>${name}${cant ? '<span class="sr-only">, needs a model</span>' : ""}<kbd aria-hidden="true">${i + 1}</kbd></button>`;
  }).join("");
  return `<div class="nsh"><div class="seg flat" role="group" aria-label="How the note is written">${tabs}</div>${shapeSays(item)}</div>`;
}

function shapeSays(item) {
  const button = (action, name, which, main = false) => `<button type="button" class="btn${main ? " pri" : ""}" data-action="${action}" data-shape="${which}">${esc(name)}</button>`;
  const writing = SHAPES.map(([which]) => which).find((which) => shaping.busy.has(`${item.id} ${which}`));
  if (writing) {
    const by = shaperThere(shaping.who) ? shaperName(shaping.who) : "Talkies";
    return `<p class="nsh-say" role="status"><span>${esc(by)} is writing ${SHAPE_WORDS[writing]}…</span>${button("shape-stop", "Stop", writing)}</p>`;
  }
  const say = shaping.say?.id === item.id ? shaping.say : null;
  if (say?.kind === "agree") {
    const { by, to } = shaping.who || {};
    return `<div class="nsh-card" role="alertdialog" aria-label="Before it is sent"><p><b>The words of this note go to ${esc(to)}.</b> ${esc(by)} writes ${SHAPE_WORDS[say.which]} there. Its sound stays on ${where()}.</p><div class="acts">${button("shape-agree", "Send it", say.which, true)}${button("shape-no", "Don’t send", say.which)}</div></div>`;
  }
  if (say?.kind === "held") {
    const one = shapeKept(item, say.which);
    if (!one?.held) return "";
    return `<div class="nsh-card"><p><b>Held back:</b> ${shapeFault(one.held)}. ${esc(one.model || "The model")} wrote:</p><div class="nsh-held">${markFault(shapeHtml(say.which, one.text), one.held)}</div><div class="acts">${button("shape-again", "Write it again", say.which)}${button("shape-use", "Use it anyway", say.which)}${button("shape-no", "Close", say.which)}</div></div>`;
  }
  if (say?.kind === "error") return `<p class="nsh-say" role="alert"><span>${esc(say.why)}.</span>${button("shape-again", "Try again", say.which)}</p>`;
  if (say?.kind !== "model" || !cantShape(item, say.which)) return "";
  // Nobody to write it: what is missing, and the way to it.
  const { by, cant } = shaping.who;
  const missing = `${SHAPE_ONE[say.which]} needs ${by ? `${by}: ${cant.charAt(0).toLowerCase()}${cant.slice(1)}` : `a model on ${where()}`}`;
  const way = by
    ? `<button type="button" class="btn" data-page-link="settings" data-setting="edit_provider">Choose in ${esc(pageLabel("settings"))}</button>`
    : '<button type="button" class="btn" data-action="shape-setup" data-focus="shape-setup">Set it up</button>';
  return `<div class="nsh-need" role="alert">${needLine(missing, way)}</div>`;
}

// The shape in place of what was said, with who wrote it from what.
function shapeCard(item, which) {
  const one = shapeKept(item, which);
  const who = shaping.who;
  const again = (name) => `<button type="button" class="link" data-action="shape-again" data-shape="${which}">${esc(name)}</button>`;
  const better = one.rules && shaperThere(who);
  const by = one.rules
    ? which === "list" ? "Your own sentences, one a line. No model was used." : "Your own words, in paragraphs. No model was used."
    : `Written by ${one.model || "a model"}${one.to ? `, at ${one.to}` : ` on ${where()}`}.${one.unchecked ? " Not checked against what you said, as you set it." : ""}`;
  const despite = one.despite ? ` You used it although ${shapeFault(one.despite)}.` : "";
  // Beside what is wrong with it where something is, else at the end.
  const stale = one.stale ? `<p class="why stale">Written before you changed the note. ${again("Write it again")}</p>` : "";
  const write = one.stale ? "" : better ? again(`Write it with ${shaperName(who)}`) : one.rules ? "" : again("Write it again");
  return `<div class="nsh-text">${stale}${shapeHtml(which, one.text)}<p class="why">${esc(by)}${despite} ${write}</p></div>`;
}

// "The edit added “30”" (edit_guard.py), of something that isn't an edit of the words said.
const shapeFault = (reason) => heldReason({ reason }).replace(/^the edit\b/, "it");

// What was added is marked where it stands.
function markFault(html, reason) {
  const added = String(reason).match(/\badded “(.+)”/)?.[1];
  return added ? html.replace(esc(added), (found) => `<mark class="at">${found}</mark>`) : html;
}

// Paragraphs and lists. Nothing else a model wrote is made into more than its words.
function shapeHtml(which, text) {
  const blocks = String(text).split(/\n{2,}/);
  return `<div class="txt nsh-${which}">${blocks.map((block) => {
    const html = [];
    let list = null;
    for (const line of block.split("\n")) {
      const point = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
      if (point) (list ||= []).push(`<li>${esc(point[1])}</li>`);
      else {
        if (list) html.push(`<ul>${list.join("")}</ul>`);
        list = null;
        if (line.trim()) html.push(`<p>${esc(line)}</p>`);
      }
    }
    if (list) html.push(`<ul>${list.join("")}</ul>`);
    return html.join("");
  }).join("")}</div>`;
}

/* ---------- pressing one ---------- */

async function showShape(item, which, { again = false, agreed = false } = {}) {
  shaping.say = null;
  shaping.next = "";
  const kept = shapeKept(item, which);
  if (which === "said" || (kept && !kept.held && !again)) {
    shaping.view = which === "said" ? null : { id: item.id, which };
    updateHistory();
    return;
  }
  const say = (kind, why = "") => {
    shaping.say = { id: item.id, which, kind, why };
    updateHistory();
  };
  if (kept?.held && !again) return say("held");
  const key = `${item.id} ${which}`;
  shaping.next = key;
  if (shaping.busy.has(key)) return;
  const who = await loadShaper({ fresh: true });
  if (shaping.next !== key) return; // something else was pressed while it was looked up
  if (who && !shaperThere(who) && !who.rules.includes(which)) return say("model");
  if (who?.to && !agreed && !shaping.agreed.has(`${item.id} ${who.to}`)) {
    if (item.metadata?.private) return say("error", `It is private, and ${who.by} would send it to ${who.to}`);
    return say("agree");
  }
  if (who?.to) shaping.agreed.add(`${item.id} ${who.to}`);
  shaping.busy.add(key);
  updateHistory();
  try {
    const answer = await sendJson(`/api/transcripts/${item.id}/shape`, "POST", { shape: which, shown: item.shown, again, ...(who?.to ? { sends_to: who.to } : {}) });
    replaceItem(answer.item);
    if (shaping.next === key) {
      if (answer.held) shaping.say = { id: item.id, which, kind: "held" };
      else shaping.view = { id: item.id, which };
    }
  } catch (error) {
    if (shaping.next === key) shaping.say = { id: item.id, which, kind: "error", why: error.message.replace(/\.$/, "") };
  } finally {
    shaping.busy.delete(key);
    if (showsItem()) updateHistory();
  }
}

const SHAPE_ACTIONS = {
  shape: (item, which) => showShape(item, which),
  "shape-again": (item, which) => showShape(item, which, { again: true }),
  "shape-agree": (item, which) => showShape(item, which, { again: Boolean(shapeKept(item, which)), agreed: true }),
  "shape-no": () => {
    shaping.say = null;
    updateHistory();
  },
  "shape-stop": async (item, which) => {
    shaping.next = "";
    await sendJson(`/api/transcripts/${item.id}/shape`, "POST", { shape: which, do: "stop" });
  },
  "shape-use": async (item, which) => {
    replaceItem((await sendJson(`/api/transcripts/${item.id}/shape`, "POST", { shape: which, do: "use" })).item);
    shaping.say = null;
    shaping.view = { id: item.id, which };
    updateHistory();
  },
  "shape-setup": () => openAnswerers({ local: true }),
};

async function shapeAction(action, target) {
  const item = shownItem();
  if (!item) return;
  try {
    await SHAPE_ACTIONS[action](item, target.dataset.shape);
  } catch (error) {
    showToast(error.message, "error");
  }
}

// 1 to 5, wherever the item's other keys work (item.js).
function shapeKey(item, key) {
  const which = /^[1-5]$/.test(key) && canShape(item) ? SHAPES[Number(key) - 1][0] : "";
  return which ? { action: "shape", shape: which } : null;
}
