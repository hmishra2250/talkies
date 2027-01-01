"use strict";

/* To-dos: every action item in the write-ups of the last month's meetings (meeting_recall.py),
   by whose it is, open or done, newest first, the older open ones folded away. What is due today
   or late stands before all of them (due.js). Opened from Home's "Still to do", which shows the
   first few; Back returns there. Ticked here as on Home, in the meeting's own write-up. */

async function loadTodos() {
  const before = S.todos;
  const { items, days } = await getJson("/api/todos");
  // One just ticked stays where it was, to be unticked, though the list was fetched again.
  const turned = new Set((before.items || []).filter((item) => item.turned).map(todoKey));
  for (const item of items) item.turned = turned.has(todoKey(item));
  S.todos = { ...S.todos, items, days };
  loadProofs(items.map((item) => item.meeting_id).filter(Boolean), { again: true });
}

// Which one a request is about: one added by hand has a number, the others are found by their words.
const todoSent = (item) => (item.own ? { own: item.own } : { meeting_id: item.meeting_id, text: item.text });
const todoKey = (item) => (item.own ? `own ${item.own}` : `${item.meeting_id} ${item.text}`);

// "the last 30 days": the days the service read, never a word that only comes close.
const inDays = (days) => `the last ${fmt(days)} ${plural(days, "day")}`;

function saidIn(item) {
  const day = dayLabel(item.created_at).replace(/^(Today|Yesterday)$/, (word) => word.toLowerCase());
  return item.meeting_id ? `${esc(item.title)}, ${esc(day)}${item.private ? ", private" : ""}${item.stale ? ", notes out of date" : ""}` : `Added ${esc(/^[ty]o/.test(day) ? day : `on ${day}`)}`;
}

// Its words and its meeting, with where it was said: a to-do's or a decision's line. ``beside``: what
// stands at the row's end, before the card with the words, which has a row to itself.
function memLine(item, words, beside = "") {
  const { button, card } = proofParts(item);
  if (item.own && !item.meeting_id) return `<div class="mem-w"><div class="mem-b plain"><span class="say">${esc(words)}</span><span class="app-n">${dueWord(item)}${saidIn(item)}</span>${byAgent(item)}</div></div>${beside}`;
  return `<div class="mem-w${button ? " timed" : ""}"><button type="button" class="mem-b" data-focus="mem-${item.meeting_id}-${esc(item.text)}" ${meetingLink(item)}><span class="say">${esc(words)}</span><span class="app-n">${dueWord(item)}${saidIn(item)}</span>${byAgent(item)}</button>${button}</div>${beside}${card}`;
}

// What an assistant did with it (agent_todos.py): its name, and the note it left, as plain words.
function byAgent(item) {
  const ticked = item.done && item.done_by ? `Ticked by ${item.done_by}${item.done_note ? `: ${item.done_note}` : ""}` : "";
  const says = [item.added_by ? `Added by ${item.added_by}` : "", ticked].filter(Boolean);
  return says.length ? `<span class="app-n by-agent">${esc(says.join(". "))}</span>` : "";
}

// Ticked by an assistant in the last week: shown above the open ones too, to be looked at.
const AGENT_DAYS = 7;
const agentTicked = (item) => Boolean(item.done && item.done_by) && Date.now() - new Date(item.ticked || 0).getTime() < AGENT_DAYS * 864e5;
const agentUndo = (item, index) => `<button type="button" class="link by-undo" data-action="agent-undo" data-index="${index}" data-focus="agent-undo-${index}" aria-label="${esc(`Undo, still to do: ${item.say || item.text}`)}">Undo</button>`;

// A to-do with its box, here and on Home. ``input``: which list the box is in. ``words``: how it
// is said there, when not as in the write-up.
function todoItem(item, index, input, words = item.text) {
  const done = Boolean(item.done);
  return `<li class="mem${done ? " done" : ""}"><input type="checkbox" class="check" data-input="${input}" data-index="${index}" data-focus="tick-${index}"${done ? " checked" : ""} aria-label="Done: ${esc(words)}">${memLine(item, words, input === "todo-tick" ? (agentTicked(item) ? agentUndo(item, index) : "") + ownRemove(item) + dueButton(item) : "")}</li>`;
}

// Ticks it in its meeting's write-up; back as it was if that fails.
async function tickTodo(item, done) {
  if (!item) return;
  try {
    const { at, done_by, done_note, was, note_error: problem } = await putTick(item, done);
    const words = `“${firstWords(item.say || item.text, 48)}”`;
    if (was) { // it was there for an assistant's tick alone (own_todos.tick)
      didRemove(item, was, words);
      await ownChanged(item.meeting_id);
      return true;
    }
    const [said, undone] = done ? [`Done: ${words}`, `Still to do: ${words}`] : [`Still to do: ${words}`, `Done: ${words}`];
    const by = done_by ? { done_by, ...(done_note ? { done_note } : {}) } : {}; // whose tick this was
    const put = (to, when) => () => putTick(item, to, when, to && when ? by : {}).then((response) => response.note_error || "");
    did({ said, undone, back: put(!done, at), again: put(done) }, { quiet: Boolean(problem) });
    if (problem) showToast(problem, "error");
    return true;
  } catch (error) {
    showToast(error.message, "error");
    return false;
  }
}

// In both lists it may be in, which are fetched again now and then. ``at``: when it was done, for a
// tick that is put back, and ``by`` the assistant that did it.
async function putTick(item, done, at = "", by = {}) {
  const mark = (to) => {
    for (const one of new Set([item, ...(S.todos.items || []), ...(S.recall?.actions || []), ...(S.mtgIn.page?.todos || [])])) {
      if (todoKey(one) === todoKey(item)) Object.assign(one, { done: to, turned: true }, to ? { done_by: by.done_by, done_note: by.done_note } : {});
    }
    updatePage();
  };
  mark(done);
  try {
    const response = await sendJson("/api/home/action", "POST", { ...todoSent(item), done, ...(at ? { at } : {}), ...by });
    staleLists(); // the meeting's write-up changed with it
    if (S.page === "meeting" && S.meeting?.id === item.meeting_id) await refreshWritten([item.meeting_id]);
    return response;
  } catch (error) {
    mark(!done);
    throw error;
  }
}

// Which are shown. Each choice has a name of its own, so the one chosen keeps the focus.
function todoChoice(action, label, options, current) {
  const buttons = options.map(([value, text]) => `<button type="button" data-action="${action}" data-value="${value}" data-focus="${action}-${value}" aria-pressed="${value === current}">${text}</button>`);
  return `<span class="seg flat" role="group" aria-label="${label}">${buttons.join("")}</span>`;
}

function mountTodos() {
  S.dueOpen = "";
  S.dueOther = false;
  S.adding = false;
  nodes.page.innerHTML = '<div data-region="todo-head"></div><div data-region="todo-add"></div><div data-region="todo-list"></div><div data-region="todo-decided"></div>';
}

// Whose they are (window_proof.py): only a to-do whose write-up names somebody is one's own.
const TODO_GROUPS = [["you", "You said you would", ""], ["others", "You’re waiting for", ""], ["", "Everybody’s", "The write-up doesn’t say whose"]];

function updateTodos() {
  const { items, days, done } = S.todos;
  if (!items) {
    paint("todo-list", '<p class="empty">Loading…</p>');
    return;
  }
  const count = (isDone) => fmt(items.filter((item) => Boolean(item.done) === isDone).length);
  const state = todoChoice("todo-state", "Open or done", [["open", `Open (${count(false)})`], ["done", `Done (${count(true)})`]], done ? "done" : "open");
  const shown = items.map((item, index) => ({ item, index })).filter(({ item }) => Boolean(item.done) === done || item.turned);
  const now = done ? [] : dueFirst(shown);
  const agents = done ? [] : items.map((item, index) => ({ item, index })).filter(({ item }) => agentTicked(item) && !shown.some((one) => one.item === item));
  const copy = shown.length ? `<button type="button" class="btn${S.adding ? "" : " pri"}" data-action="todo-copy">Copy list${caps(["C"], true)}</button>` : "";
  paint("todo-head", `<div class="head todo-show">${state}<span class="acts">${ownButton()}${copy}</span></div><p class="note">From the write-ups of your meetings in ${inDays(days)}${items.some((item) => item.own) ? ", and what you added" : ""}${now.length ? ": what is due, then the newest" : ", newest first"}.</p>`);
  paint("todo-add", ownForm());
  const recent = shown.some(({ item }) => !item.older);
  const rows = (some) => some.map(({ item, index }) => todoItem(item, index, "todo-tick", item.say)).join("");
  const ticked = agents.length ? `<section class="todo-due"><div class="sh"><h2>Ticked by an assistant</h2><span class="aside">In the last week</span></div><ul class="grp">${rows(agents)}</ul></section>` : "";
  const due = now.length ? `<section class="todo-due"><div class="sh"><h2>Due now</h2></div><ul class="grp">${rows(now)}</ul></section>` : "";
  const groups = TODO_GROUPS.map(([group, title, why]) => {
    const own = shown.filter((one) => (one.item.group ?? one.item.whose) === group && !now.includes(one));
    if (!own.length) return "";
    const older = done ? [] : own.filter(({ item }) => item.older);
    const open = S.todos.unfolded[group] ?? !recent; // with nothing newer, there is nothing to fold them under
    const fold = older.length
      ? `<li class="mem-more"><button type="button" data-action="todo-older" data-group="${group}" data-focus="older-${group}" aria-expanded="${open}">${svg("down")}Older, still open<span>${fmt(older.length)}</span></button></li>`
      : "";
    return `<section><div class="sh"><h2>${title}</h2>${why ? `<span class="aside">${why}</span>` : ""}</div><ul class="grp">${rows(own.filter((one) => !older.includes(one)))}${fold}${open ? rows(older) : ""}</ul></section>`;
  }).filter(Boolean);
  const keys = shown.length
    ? `<p class="note todo-keys"><span>${caps(["↑", "↓"], true)} move</span><span>${caps(["space"])} ticks</span><span>${caps(["P"], true)} plays where it was said</span>${done ? "" : `<span>${caps(["D"], true)} sets the day</span>`}</p>`
    : "";
  const none = `<div class="grp"><p class="empty">${done ? "Nothing ticked as done." : `Nothing left open. ${caps(["N"], true)} adds a to-do of your own.`}</p></div>`;
  // Yours beside what you wait for; one group alone takes the width.
  paint("todo-list", due || ticked || groups.length ? `<div class="memory${groups.length > 1 ? " cols-2" : ""}">${due}${groups.join("")}${ticked}</div>${groups.length || due ? keys : none}` : none);
  paint("todo-decided", done ? "" : decidedLately());
}

// Another part of the list: what was ticked in the last one goes to where it now belongs.
function showTodos(change) {
  for (const item of S.todos.items || []) item.turned = false;
  S.todos = { ...S.todos, ...change };
  updatePage();
}

function foldTodos(group) {
  const open = S.todos.unfolded[group] ?? !(S.todos.items || []).some((item) => !item.older && !item.done);
  S.todos.unfolded = { ...S.todos.unfolded, [group]: !open };
  updatePage();
}

// The service puts it together and on the clipboard, which works in every shell.
async function copyTodos() {
  try {
    const { copied } = await sendJson("/api/todos/copy", "POST", { done: S.todos.done });
    const kept = (S.todos.items || []).filter((item) => item.private && Boolean(item.done) === S.todos.done).length;
    const without = kept ? `, without the ${kept === 1 ? "one" : fmt(kept)} from a private meeting` : "";
    showToast(`${fmt(copied)} ${plural(copied, "to-do")} copied${without}. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  } catch (error) {
    showToast(error.message, "error");
  }
}

// C copies the list from anywhere on the page, unless something is being typed.
function todoListKey(event) {
  if (S.page !== "todos" || event.key.toLowerCase() !== "c" || event.repeat) return;
  if (event.metaKey || event.ctrlKey || event.altKey || typesText(event.target)) return;
  if (nodes.page.querySelector('[data-action="todo-copy"]')) copyTodos();
}
