"use strict";

/* When a to-do is due: the day its own words say (due.py), or the one set here. What is due today
   or late leads To-dos and Home's "Still to do", and is what Home's big line counts. In To-dos a
   day is set or taken away in a strip under the to-do, opened with its calendar or D. */

S.dueOpen = ""; // the to-do whose strip is open (todoKey)
S.dueOther = false; // and in it the box for a day further off

const dueNow = (item) => ["today", "late"].includes(item.due?.when);

// "Due Friday · " before the meeting a to-do is from; a finished one has nothing to say.
const dueWord = (item) => (item.due && !item.done ? `<b class="due${dueNow(item) ? " now" : ""}">${esc(item.due.says)}</b> · ` : "");

// The same beside a line of a meeting's own write-up, or of a day's update. The wide space stays
// behind when the day doesn't fit on the line any more.
const dueInLine = (line) => (line.due ? `\u2002<span class="due-in">${esc(line.due.says)}</span>` : "");

// Those due now, as { item, index }: yours before what you wait for, today's first, then the
// latest that is late.
function dueFirst(shown) {
  return shown
    .filter(({ item }) => dueNow(item))
    .sort((a, b) => ((a.item.group ?? a.item.whose) !== "you") - ((b.item.group ?? b.item.whose) !== "you") || b.item.due.day.localeCompare(a.item.due.day));
}

/* ---------- setting it ---------- */

function dueButton(item) {
  if (item.done) return "";
  const open = S.dueOpen === todoKey(item);
  const label = item.due ? `${item.due.says}. Change the day` : "Set the day it is due";
  return `<button type="button" class="icon-btn due-b" data-action="due-open" data-key="${esc(todoKey(item))}" data-focus="due-${esc(todoKey(item))}" aria-expanded="${open}" aria-label="${esc(`${label}: ${item.text}`)}" title="${esc(label)} (D)">${svg("calendar")}</button>${open ? dueStrip(item) : ""}`;
}

// Today, tomorrow, and the end and the beginning of a week where those are other days.
function dueChoices(now = new Date()) {
  const today = isoDay(now);
  const next = (weekday) => shiftDay(today, (weekday - now.getDay() + 7) % 7 || 7);
  const days = [[today, "Today"], [shiftDay(today, 1), "Tomorrow"], [next(5), "Friday"], [next(1), "Monday"]];
  return days.filter(([day], i) => days.findIndex(([one]) => one === day) === i).sort((a, b) => a[0].localeCompare(b[0]));
}

// A day in words, "Sat, Jan 9": the strip says every day so, and the date box only takes one.
const dueDay = (day) => parseDay(day).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", ...(day.slice(0, 4) === isoDay(new Date()).slice(0, 4) ? {} : { year: "numeric" }) });

function dueStrip(item) {
  const set = item.due?.day || "";
  const days = dueChoices();
  if (set && !days.some(([day]) => day === set)) days.push([set, dueDay(set)]);
  const chips = days.map(([day, name]) => `<button type="button" class="chip" data-action="due-set" data-day="${day}" data-focus="due-day-${day}" aria-pressed="${day === set}">${name}</button>`);
  const other = S.dueOther
    ? `<span class="due-on"><input type="date" class="field" name="day" min="${isoDay(new Date())}" data-input="due-day" aria-label="Another day"><button type="submit" class="btn" disabled>Set</button></span>`
    : '<button type="button" class="chip" data-action="due-other" data-focus="due-other">Another day…</button>';
  const none = item.due ? '<button type="button" class="link" data-action="due-set" data-day="" data-focus="due-none">No day</button>' : "";
  return `<form class="due-set" data-form="todo-due" aria-label="When it is due">${chips.join("")}${other}${none}</form>`;
}

function otherDay() {
  S.dueOther = true;
  updatePage();
  nodes.page.querySelector(".due-set .field")?.focus();
}

// The day typed or picked, read back in words on the button that sets it.
function sayDay(field) {
  const button = field.form.querySelector('[type="submit"]');
  const past = Boolean(field.value) && field.value < isoDay(new Date()); // typed in another order than the box's, often
  button.disabled = !field.value || past;
  button.textContent = past ? `${dueDay(field.value)} has passed` : field.value ? `Set ${dueDay(field.value)}` : "Set";
}

const dueItem = () => (S.todos.items || []).find((item) => todoKey(item) === S.dueOpen);

function focusDue(name) {
  [...nodes.page.querySelectorAll("[data-focus]")].find((one) => one.dataset.focus === name)?.focus();
}

function openDue(key) {
  S.dueOpen = S.dueOpen === key ? "" : key;
  S.dueOther = false;
  updatePage();
  if (S.dueOpen) nodes.page.querySelector(".due-set .chip")?.focus();
  else focusDue(`due-${key}`);
}

function closeDue() {
  if (S.dueOpen) openDue(S.dueOpen);
}

// ``day``: 2026-12-31, or "" for none, whatever its words say. It is kept with the meeting.
async function putDue(item, day) {
  const { due } = await sendJson("/api/todos/due", "POST", { ...todoSent(item), day });
  item.due = due || undefined;
  staleLists();
  if (item.meeting_id) loadProofs([item.meeting_id], { again: true }); // its write-up says the day too
  // Undone from another page, or once the list was loaded again: that one shows it as well.
  for (const one of S.todos.items || []) if (todoKey(one) === todoKey(item)) one.due = item.due;
  if (S.page === "todos") updatePage();
}

async function setDue(day) {
  const item = dueItem();
  if (!item) return;
  const was = item.due?.day || "";
  try {
    await putDue(item, day);
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  closeDue();
  if (was === day) return;
  const says = (value) => (value ? `${item.due?.says || "Due"}: ${item.text}` : `No day for ${item.text}`);
  did({ said: says(day), undone: "The day is as it was", back: () => putDue(item, was), again: () => putDue(item, day) }, { quiet: true });
}

Object.assign(PROOF_ACTIONS, {
  "due-open": (button) => openDue(button.dataset.key),
  "due-other": otherDay,
  "due-set": (button) => setDue(button.dataset.day),
});

document.addEventListener("submit", (event) => {
  const form = event.target.closest?.('[data-form="todo-due"]');
  if (!form) return;
  event.preventDefault();
  const { value } = form.elements.day;
  if (value) setDue(value);
  else form.elements.day.focus();
});

// D on a to-do opens its days, Escape puts them away.
function dueKey(event) {
  if (S.page !== "todos" || event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
  if (event.key === "Escape" && S.dueOpen && event.target.closest?.(".mem")) {
    event.preventDefault();
    closeDue();
  } else if (event.key.toLowerCase() === "d" && !typesText(event.target)) {
    const button = event.target.closest?.(".mem")?.querySelector(".due-b");
    if (button) openDue(button.dataset.key);
  }
}
document.addEventListener("keydown", dueKey);

/* ---------- Home's big line ---------- */

// What is open, without what was ticked here since Home was last read.
function openTodos() {
  const { actions = [], due = {}, open_actions: all = 0 } = S.recall || {};
  const ticked = actions.filter((item) => item.done);
  const yours = ticked.filter((item) => item.whose === "you");
  const left = (when) => Number(due[when] || 0) - yours.filter((item) => item.due?.when === when).length;
  return { all: all - ticked.length, yours: yoursOpen() - yours.length, today: left("today"), late: left("late") };
}

// The most pressing first, and under it how many there are, so that every number says what it counts.
function waitingHead() {
  const { all, yours, today, late } = openTodos();
  const lost = Number(S.recall.to_retry?.count || 0);
  if (lost && onlyRecordingsWaiting()) return lostHead(S.recall.to_retry);
  const spelled = (count) => SPELLED[count] || fmt(count);
  const things = (count) => `${spelled(count)} ${plural(count, "thing")}`;
  let big = "Nothing waiting";
  if (today) big = `${things(today)} due today${late ? `, ${spelled(late).toLowerCase()} late` : ""}`;
  else if (late) big = `${things(late)} ${late === 1 ? "is" : "are"} late`;
  else if (yours) big = `${things(yours)} to do`;
  else if (lost) big = `${things(lost)} waiting`;
  // "You have 5 open to-dos, 9 with everybody’s."
  const own = yours > today + late && today + late ? `You have ${fmt(yours)} open ${plural(yours, "to-do")}` : "";
  const everybody = yours && all > yours ? `${fmt(all)} ${own ? "" : "are open "}with everybody’s` : "";
  const lead = own || everybody ? `${[own, everybody].filter(Boolean).join(", ")}.` : "";
  return `<h2 class="big">${big}</h2>${lead ? `<p class="lead">${lead}</p>` : ""}`;
}
