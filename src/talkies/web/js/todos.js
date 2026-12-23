"use strict";

/* To-dos: every action item in the write-ups of the last month's meetings (meeting_recall.py),
   yours or everybody's, open or done, newest first. Opened from Home's "Still to do", which shows
   the first few; Back returns there. Ticked here as on Home, in the meeting's own write-up. */

async function loadTodos() {
  const before = S.todos;
  const { items, days } = await getJson("/api/todos");
  // One just ticked stays where it was, to be unticked, though the list was fetched again.
  const turned = new Set((before.items || []).filter((item) => item.turned).map(todoKey));
  for (const item of items) item.turned = turned.has(todoKey(item));
  S.todos = { ...S.todos, items, days };
}

const todoKey = (item) => `${item.meeting_id} ${item.text}`;

// "the last 30 days": the days the service read, never a word that only comes close.
const inDays = (days) => `the last ${fmt(days)} ${plural(days, "day")}`;

function saidIn(item) {
  const day = dayLabel(item.created_at).replace(/^(Today|Yesterday)$/, (word) => word.toLowerCase());
  return `${esc(item.title)}, ${esc(day)}`;
}

// A to-do with its box and its meeting, here and on Home. ``input``: which list the box is in.
function todoItem(item, index, input) {
  const done = Boolean(item.done);
  return `<li class="mem${done ? " done" : ""}"><input type="checkbox" class="check" data-input="${input}" data-index="${index}" data-focus="tick-${index}"${done ? " checked" : ""} aria-label="Done: ${esc(item.text)}"><button type="button" class="mem-b" ${meetingLink(item)}><span class="say">${esc(item.text)}</span><span class="app-n">${saidIn(item)}</span></button></li>`;
}

// Ticks it in its meeting's write-up; back as it was if that fails.
async function tickTodo(item, done) {
  if (!item) return;
  item.done = done;
  item.turned = true;
  updatePage();
  try {
    const response = await sendJson("/api/home/action", "POST", { meeting_id: item.meeting_id, text: item.text, done });
    S.hist.stale = true; // the meeting's write-up changed with it
    if (response.note_error) showToast(response.note_error, "error");
  } catch (error) {
    item.done = !done;
    updatePage();
    showToast(error.message, "error");
  }
}

// Which are shown. Each choice has a name of its own, so the one chosen keeps the focus.
function todoChoice(action, label, options, current) {
  const buttons = options.map(([value, text]) => `<button type="button" data-action="${action}" data-value="${value}" data-focus="${action}-${value}" aria-pressed="${value === current}">${text}</button>`);
  return `<span class="seg flat" role="group" aria-label="${label}">${buttons.join("")}</span>`;
}

function mountTodos() {
  nodes.page.innerHTML = '<div class="form"><div data-region="todo-head"></div><div data-region="todo-list"></div></div>';
}

function updateTodos() {
  const { items, days, mine, done } = S.todos;
  if (!items) {
    paint("todo-list", '<p class="empty">Loading…</p>');
    return;
  }
  const inList = (item, ofMine, isDone) => (!ofMine || item.whose === "you") && Boolean(item.done) === isDone;
  const count = (ofMine, isDone) => fmt(items.filter((item) => inList(item, ofMine, isDone)).length);
  const whose = todoChoice("todo-whose", "Whose", [["mine", `Mine (${count(true, done)})`], ["all", `Everybody’s (${count(false, done)})`]], mine ? "mine" : "all");
  const state = todoChoice("todo-state", "Open or done", [["open", `Open (${count(mine, false)})`], ["done", `Done (${count(mine, true)})`]], done ? "done" : "open");
  paint("todo-head", `<div class="aside-row todo-show">${whose}${state}</div><p class="note">From the write-ups of your meetings in ${inDays(days)}, newest first.</p>`);
  const rows = items
    .map((item, index) => (inList(item, mine, done) || (item.turned && inList(item, mine, !done)) ? todoItem(item, index, "todo-tick") : ""))
    .join("");
  const nobodys = mine ? items.filter((item) => !item.whose && Boolean(item.done) === done).length : 0;
  const without = nobodys ? `<p class="note">${fmt(nobodys)} more ${nobodys === 1 ? "doesn’t" : "don’t"} begin with whose ${nobodys === 1 ? "it is" : "they are"}, and ${nobodys === 1 ? "is" : "are"} under Everybody’s.</p>` : "";
  const none = `<div class="grp"><p class="empty">${done ? "Nothing ticked as done" : "Nothing left open"}${mine ? " that a write-up says is yours" : ""}.</p></div>`;
  paint("todo-list", `${rows ? `<div class="memory"><ul class="grp">${rows}</ul></div>` : none}${without}`);
}

// Another part of the list: what was ticked in the last one goes to where it now belongs.
function showTodos(change) {
  for (const item of S.todos.items || []) item.turned = false;
  S.todos = { ...S.todos, ...change };
  updatePage();
}
