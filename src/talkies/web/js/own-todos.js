"use strict";

/* To-dos added by hand (own_todos.py): typed in To-dos (N) or in ⌘K, or made of a line of a
   meeting's transcript, whose moment is kept so that it can be heard. They stand among those of
   the write-ups; only they can be taken away, as nothing else has them. */

S.adding = false; // the row to type one in is open, in To-dos
S.lineTodo = null; // the line one is being made of: { id, para, text, start, end }

/* ---------- kept, taken away, put back ---------- */

async function sendOwn(path, body) {
  const answer = await sendJson(path, "POST", body);
  await ownChanged(answer.item?.meeting_id || answer.was?.meeting_id);
  return answer;
}

async function ownChanged(meeting) {
  const found = S.proofs.get(meeting);
  if (found) loadProofs([meeting], { again: true, basis: found.basis }); // its moment can be heard
  if (S.page === "todos") await loadTodos();
  else if (S.page === "home") await loadRecall();
  updatePage();
}

const putOwn = async (body) => (await sendOwn("/api/todos/own", body)).item;
const dropOwn = async (item) => (await sendOwn("/api/todos/own/remove", { own: item.own })).was;

// ``body``: { text }, with { meeting_id, start, end } where it was said.
async function keepOwn(body) {
  const item = await putOwn(body);
  const words = `“${firstWords(item.say, 48)}”`;
  let was = body;
  did({
    said: `Added to To-dos: ${words}`,
    undone: `Taken out of To-dos: ${words}`,
    back: async () => {
      was = await dropOwn(item);
    },
    again: async () => {
      Object.assign(item, await putOwn(was));
    },
  });
  return item;
}

function didRemove(item, was, words) {
  did({
    said: `Taken out of To-dos: ${words}`,
    undone: `Back in To-dos: ${words}`,
    back: async () => {
      Object.assign(item, await putOwn(was));
    },
    again: async () => {
      await dropOwn(item);
    },
  });
}

async function removeOwn(number) {
  const item = (S.todos.items || []).find((one) => one.own === number);
  if (!item) return;
  const row = [...nodes.page.querySelectorAll(".mem")].findIndex((one) => one.querySelector(`[data-own="${number}"]`));
  try {
    const was = await dropOwn(item);
    didRemove(item, was, `“${firstWords(item.say, 48)}”`);
    // On to the one that took its place, so that the keys go on from there.
    const rows = [...nodes.page.querySelectorAll(".mem")];
    (rows[Math.min(row, rows.length - 1)]?.querySelector(".check") || nodes.page.querySelector('[data-action="own-add"]'))?.focus();
  } catch (error) {
    showToast(error.message, "error");
  }
}

function ownRemove(item) {
  if (!item.own) return "";
  return `<button type="button" class="icon-btn own-x" data-action="own-remove" data-own="${item.own}" data-focus="own-x-${item.own}" aria-label="${esc(`Remove: ${item.text}`)}" title="Remove (${mac() ? "⌫" : "Backspace"})">${svg("x")}</button>`;
}

/* ---------- typed in To-dos ---------- */

const ownButton = () => `<button type="button" class="btn" data-action="own-add" data-focus="own-add" aria-expanded="${S.adding}">Add a to-do${caps(["N"], true)}</button>`;

function ownForm() {
  if (!S.adding) return "";
  return `<form class="own-add" data-form="own-todo" aria-label="Add a to-do"><input class="field" name="text" data-input="own-todo" maxlength="500" placeholder="Call the venue by Friday" aria-label="What there is to do" aria-describedby="own-how" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri">Add${caps(["↩"], true)}</button><button type="button" class="btn" data-action="own-close">Close${caps(["Escape"])}</button><p class="note" id="own-how">A day in it is the day it is due. Begin with a name for what you wait for: “Priya: the draft”.</p></form>`;
}

function openOwn() {
  if (S.todos.done) showTodos({ done: false });
  S.adding = true;
  updateTodos();
  nodes.page.querySelector('[data-input="own-todo"]')?.focus();
}

function closeOwn() {
  S.adding = false;
  updateTodos();
  nodes.page.querySelector('[data-action="own-add"]')?.focus();
}

// The field stays, emptied, for the next one.
async function addOwn(field) {
  const text = field.value.trim();
  field.focus();
  if (!text) return;
  field.value = "";
  try {
    await keepOwn({ text });
  } catch (error) {
    field.value ||= text;
    showToast(error.message, "error");
  }
}

const ownAsk = {
  hint: "What there is to do",
  does: (text) => `Add “${text}” to To-dos`,
  run: (text) => keepOwn({ text }).catch((error) => showToast(error.message, "error")),
};

/* ---------- made of a line that was said ---------- */

const OPENS = /^(?:(?:yeah|yes|yep|ok|okay|so|and|but|right|sure|well|great|then|no|alright|perfect|cool|thanks|um|uh)\b[,.]?\s+)+/i;
const ASKED = /^(?:can|could|will|would) you (?:please |just )?(.+)/i;
const PROMISED = /^(?:I['’]ll|I will|I['’]m going to|I am going to|I can|let me|we['’]ll|we will) (?:just |then |also )?(.+)/i;
const NOBODY = /^(?:mic|in the room|(?:overlapping voices|speaker unclear)(?: \((?:call|mic)\))?)?$/i;

// A paragraph as a to-do: its first sentence that promises or asks for something, else its longest,
// said as a thing to do, with the time of the lines it is in. What somebody else said they would
// do begins with their name; what they asked for is the user's.
function asTodo(lines, segments, who) {
  const line = segments[lines[0].n];
  const mine = line.speaker === "you" && !line.voice && !speakerAttribution(line); // not somebody beside them
  const whole = lines.map((line) => line.text).join(" ");
  const said = (whole.match(/[^.!?]+[.!?]*\s*/g) || [whole]).map((one) => ({ one, plain: one.trim().replace(OPENS, "").replace(/[\s.!?…]+$/, "") }));
  const longest = said.reduce((best, { plain }, i) => (plain.length > said[best].plain.length ? i : best), 0);
  const does = said.findIndex(({ plain }) => PROMISED.test(plain) || ASKED.test(plain));
  const at = does < 0 ? longest : does;
  const from = said.slice(0, at).reduce((sum, { one }) => sum + one.length, 0);
  const to = from + said[at].one.trimEnd().length;
  let base = 0;
  const its = lines.filter((line) => {
    const begins = base;
    base += line.text.length + 1;
    return begins < to && begins + line.text.length > from;
  });
  const { plain } = said[at];
  const promised = plain.match(PROMISED)?.[1];
  const name = /^(?:speaker|room) \d+$/i.test(who) ? who : who.split(" ")[0];
  let text = promised || plain.match(ASKED)?.[1] || plain;
  if (!promised && !mine && text !== plain && !NOBODY.test(who) && name !== "Them") text = text.replace(/\bme\b/, name);
  text = promised && !mine && !NOBODY.test(who) ? `${name}: ${text}` : text.charAt(0).toUpperCase() + text.slice(1);
  const [first, last] = [segments[(its[0] || lines[0]).n], segments[(its.at(-1) || lines[0]).n]];
  return { text, start: first.start, end: last.end };
}

// The transcript's lines have a stop of their own for the keys: one Tab, then the arrows.
function lineMore(index, who, time) {
  return `<button type="button" class="icon-btn ln-more" data-action="line-menu" data-of="${index}" data-focus="ln-more-${index}" tabindex="${index ? -1 : 0}" aria-haspopup="menu" aria-label="${esc(`${who}, ${time}: what to do with it`)}" title="To-do, play">${svg("more")}</button>`;
}

function lineForm(index) {
  const one = S.lineTodo;
  if (!one || one.para !== index || one.id !== shownItem()?.id) return "";
  return `<form class="ln-todo" data-form="line-todo" aria-label="Make it a to-do"><input class="field" name="text" data-input="line-todo" maxlength="500" value="${esc(one.text)}" aria-label="The to-do. The moment is kept with it" autocomplete="off" spellcheck="true"><button type="submit" class="btn">Add${caps(["↩"], true)}</button><button type="button" class="btn" data-action="line-todo-close">Cancel${caps(["Escape"])}</button></form>`;
}

// Where the keys and the pointer are: on a line's button, over it, else at what plays, else at
// the first line in view.
let lineOver = -1;
function lineHere() {
  const on = document.activeElement?.closest?.("[data-of]");
  if (on) return Number(on.dataset.of);
  if (lineOver >= 0 && drawn?.paras[lineOver]) return lineOver;
  const playing = S.playing === shownItem()?.id ? listening.lines?.[listening.on]?.index : undefined;
  const heard = drawn?.paras.findIndex((para) => para.lines.some((line) => line.n === playing)) ?? -1;
  if (heard >= 0) return heard;
  const all = [...nodes.page.querySelectorAll("[data-para]")];
  const view = scrollerOf(all[0])?.getBoundingClientRect();
  return view ? Math.max(0, all.findIndex((one) => one.getBoundingClientRect().bottom > view.top + 40)) : 0;
}

function openLineTodo(index) {
  const item = shownItem();
  const lines = drawn?.paras[index]?.lines;
  if (!lines) return;
  if (!twoColumns(item) && S.meeting.tab !== "words") showTab("words");
  const { segments, voices } = item.metadata;
  S.lineTodo = { id: item.id, para: index, ...asTodo(lines, segments, speakerLabel(segments[lines[0].n], voices)) };
  drawLines(item, segments);
  const field = nodes.page.querySelector('[data-input="line-todo"]');
  field?.focus({ preventScroll: true });
  field?.scrollIntoView?.({ block: "nearest" });
}

function lineTodoHere() {
  if (!twoColumns(shownItem()) && region("mt")?.dataset.tab !== "words") showTab("words");
  openLineTodo(lineHere());
}

function closeLineTodo() {
  const at = S.lineTodo?.para;
  S.lineTodo = null;
  if (S.page === "meeting" && shownItem()) drawLines(shownItem(), shownItem().metadata?.segments || []);
  focusLine(at);
}

function focusLine(index) {
  const stops = [...nodes.page.querySelectorAll(".ln-more")];
  const next = stops[index];
  if (!next) return;
  for (const stop of stops) stop.tabIndex = stop === next ? 0 : -1;
  next.focus();
}

async function addLineTodo(field) {
  const text = field.value.trim();
  const { id, start, end } = S.lineTodo || {};
  if (!text || !id) return;
  try {
    await keepOwn({ text, meeting_id: id, start, end });
    closeLineTodo();
  } catch (error) {
    showToast(error.message, "error");
  }
}

/* ---------- a line's menu ---------- */

let lineMenu = null; // { el, index } while it is open

function openLineMenu(index, x, y) {
  closeLineMenu();
  const item = shownItem();
  const el = document.createElement("div");
  el.className = "it-menu";
  el.setAttribute("role", "menu");
  el.setAttribute("aria-label", "This line");
  const entry = (what, name, key) => `<button type="button" role="menuitem" tabindex="-1" data-do="${what}"><span>${name}</span>${key ? `<kbd aria-hidden="true">${key}</kbd>` : ""}</button>`;
  el.innerHTML = entry("todo", "Make it a to-do", "T") + (item.audio_path ? entry("play", "Play from here", "") : "")
    + (canReviewPassage(item) ? entry("review", "Review passage…", "") : "");
  document.body.append(el);
  const { width, height } = el.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(x, window.innerWidth - width - 8))}px`;
  el.style.top = `${Math.max(8, y + height > window.innerHeight - 8 ? y - height - 28 : y)}px`;
  el.addEventListener("click", (event) => {
    const chosen = event.target.closest("button")?.dataset.do;
    if (chosen) lineDoes(chosen, index);
  });
  el.addEventListener("keydown", lineMenuKey);
  el.addEventListener("contextmenu", (event) => event.preventDefault());
  el.addEventListener("pointermove", (event) => event.target.closest("button")?.focus({ preventScroll: true }));
  lineMenu = { el, index };
  nodes.page.querySelector(`.ln-more[data-of="${index}"]`)?.setAttribute("aria-expanded", "true");
  el.querySelector("button")?.focus({ preventScroll: true });
}

function closeLineMenu({ back = false } = {}) {
  if (!lineMenu) return;
  const { el, index } = lineMenu;
  lineMenu = null;
  el.remove();
  nodes.page.querySelector(`.ln-more[data-of="${index}"]`)?.removeAttribute("aria-expanded");
  if (back) focusLine(index);
}

function lineDoes(what, index) {
  closeLineMenu({ back: true });
  if (what === "todo") openLineTodo(index);
  else if (what === "review") openMeetingReview(shownItem(), drawn.paras[index].lines.map((line) => line.n));
  else playFrom(shownItem(), shownItem().metadata.segments[drawn.paras[index].lines[0].n].start);
}

function lineMenuKey(event) {
  const entries = [...lineMenu.el.querySelectorAll("button")];
  const at = entries.indexOf(document.activeElement);
  const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[event.key];
  event.stopPropagation();
  if (event.key === "Enter" || event.key === " ") return; // the button's own
  event.preventDefault();
  if (next !== undefined) entries.at(next % entries.length).focus();
  else if (event.key.toLowerCase() === "t") lineDoes("todo", lineMenu.index);
  else if (event.key === "Escape" || event.key === "Tab") closeLineMenu({ back: true });
}

/* ---------- pressing ---------- */

Object.assign(PROOF_ACTIONS, {
  "own-add": () => (S.adding ? closeOwn() : openOwn()),
  "own-close": closeOwn,
  "agent-undo": (button) => tickTodo(S.todos.items?.[Number(button.dataset.index)], false),
  "own-remove": (button) => removeOwn(Number(button.dataset.own)),
  "line-menu": (button) => {
    const { left, bottom } = button.getBoundingClientRect();
    openLineMenu(Number(button.dataset.of), left - 180, bottom + 4);
  },
  "line-todo-close": closeLineTodo,
});

document.addEventListener("submit", (event) => {
  const form = event.target.closest?.('[data-form="own-todo"], [data-form="line-todo"]');
  if (!form) return;
  event.preventDefault();
  if (form.dataset.form === "own-todo") addOwn(form.elements.text);
  else addLineTodo(form.elements.text);
});

// What is typed stays when the transcript is drawn again around it.
document.addEventListener("input", (event) => {
  if (event.target.dataset?.input === "line-todo" && S.lineTodo) S.lineTodo.text = event.target.value;
});

nodes.page.addEventListener("pointerover", (event) => {
  const line = event.target.closest?.(".turn [data-para], .turn [data-of]");
  lineOver = line ? Number(line.dataset.para ?? line.dataset.of) : -1;
});
document.addEventListener("pointerdown", (event) => {
  if (lineMenu && !lineMenu.el.contains(event.target)) closeLineMenu();
}, true);

// A right-click on a line. With words chosen, the menu to copy them is the computer's own.
nodes.page.addEventListener("contextmenu", (event) => {
  const line = S.page === "meeting" && event.target.closest?.(".turn [data-para]");
  if (!line || String(window.getSelection?.() || "")) return;
  event.preventDefault();
  openLineMenu(Number(line.dataset.para), event.clientX, event.clientY);
});

// Before the page's own keys: Escape closes the row, the arrows go from line to line.
nodes.page.addEventListener("keydown", (event) => {
  const form = event.target.closest?.('[data-form="own-todo"], [data-form="line-todo"]');
  if (form && event.key === "Escape") {
    event.preventDefault();
    if (form.dataset.form === "own-todo") closeOwn();
    else closeLineTodo();
    return;
  }
  const on = event.target.closest?.(".ln-more");
  if (!on || event.metaKey || event.ctrlKey || event.altKey) return;
  const last = nodes.page.querySelectorAll(".ln-more").length - 1;
  const at = Number(on.dataset.of);
  const next = { ArrowDown: Math.min(last, at + 1), ArrowUp: Math.max(0, at - 1), Home: 0, End: last }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  focusLine(next);
});

// N in To-dos, and Backspace on one added by hand; T on a meeting's page.
function ownKey(event) {
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.repeat || typesText(event.target)) return;
  if (document.querySelector("dialog[open]") || SHEET.isOpen()) return;
  const key = event.key.toLowerCase();
  if (S.page === "todos" && key === "n") {
    event.preventDefault();
    openOwn();
  } else if (S.page === "todos" && ["backspace", "delete"].includes(key)) {
    const own = event.target.closest?.(".mem")?.querySelector("[data-own]");
    if (!own) return;
    event.preventDefault();
    removeOwn(Number(own.dataset.own));
  } else if (S.page === "meeting" && key === "t" && drawn?.paras.length && !S.editing) {
    event.preventDefault();
    lineTodoHere();
  }
}
document.addEventListener("keydown", ownKey);
