"use strict";

/* A day as it was said (day.py): its meetings, notes and dictations down the page, and beside
   them an update to paste into a stand-up. No model writes it: its lines are the decisions made
   and the to-dos ticked that day, and what is still to do. Any line can be left out, and any
   dictation of the day added. */

async function loadDay() {
  if (!S.day.first) S.day = { ...S.day, first: shiftDay(isoDay(new Date()), -1), nearest: true };
  const { first, days } = S.day;
  const answer = await getJson(`/api/day?${new URLSearchParams({ ...(first ? { first } : {}), days: String(days) })}`);
  if (S.day.first !== first || S.day.days !== days) return; // another day was asked for since
  // Opened for yesterday, and nothing was said then: a Monday's stand-up is about Friday.
  const { nearest } = S.day;
  S.day = { ...S.day, ...answer, loaded: true, nearest: false };
  if (nearest && !answer.items.length && !answer.private && answer.before) {
    S.day.first = answer.before;
    await loadDay();
  }
}

// ``first``: a day as 2026-12-23; "" is yesterday, which is what a stand-up asks for.
async function openDay(first = "", days = 1) {
  const today = isoDay(new Date());
  S.day = { first: first || shiftDay(today, days === 1 ? -1 : -6), days, loaded: false, out: new Set(), added: new Set(), open: new Set() };
  if (S.page !== "day") go("day");
  else await turnDay();
}

async function turnDay() {
  try {
    await loadDay();
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
  renderHeader();
  nodes.scroller.scrollTop = 0;
}

function dayName({ first, days, today = isoDay(new Date()) } = S.day) {
  if (days > 1) return first === shiftDay(today, 1 - days) ? "The last 7 days" : "7 days";
  if (first === today) return "Today";
  if (first === shiftDay(today, -1)) return "Yesterday";
  return dayDate(first).toLocaleDateString(undefined, { weekday: "long" });
}

function dayWritten({ first, days } = S.day) {
  const long = (iso, extra) => dayDate(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", ...extra });
  return days > 1 ? `${long(first)} to ${long(shiftDay(first, days - 1))}` : long(first, { weekday: "long" });
}

const dayTime = (iso) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function mountDay() {
  nodes.page.innerHTML = '<div data-region="day-head"></div><div class="day-cols"><div data-region="day-items"></div><aside data-region="day-update" aria-label="Update to copy"></aside></div>';
}

function updateDay() {
  const day = S.day;
  if (!day.loaded) {
    paint("day-items", '<p class="empty">Loading…</p>');
    return;
  }
  const last = shiftDay(day.first, day.days - 1);
  const arrow = (to, name, label, key) => `<button type="button" class="icon-btn" data-action="day-go" data-first="${to || ""}" aria-label="${label}" title="${label} (${key})"${to ? "" : " disabled"}>${svg("back", "", name === "next" ? "flip" : "")}</button>`;
  const earlier = day.before && (day.days === 1 ? day.before : shiftDay(day.first, -day.days));
  const later = last < day.today && day.after && (day.days === 1 ? day.after : shiftDay(day.first, day.days));
  const spans = [[1, "Day"], [7, "7 days"]].map(([value, label]) => `<button type="button" data-action="day-span" data-value="${value}" data-focus="day-span-${value}" aria-pressed="${value === day.days}">${label}</button>`);
  paint("day-head", `<div class="day-head"><div><h2>${esc(dayName())}</h2><p>${esc(dayWritten())}${day.words ? `, ${fmt(day.words)} ${plural(day.words, "word")} dictated` : ""}</p></div><span class="day-go">${arrow(earlier, "back", "Earlier", "←")}${arrow(later, "next", "Later", "→")}</span><span class="seg flat" role="group" aria-label="How long">${spans.join("")}</span><button type="button" class="btn pri" data-action="day-copy" data-focus="day-copy"${dayText(day) ? "" : " disabled"}>Copy as an update${caps(["C"], true)}</button></div>`);
  paint("day-items", dayItems(day));
  paint("day-update", dayUpdate(day));
}

function dayItems(day) {
  if (!day.items.length) {
    return `<div class="grp"><p class="empty">Nothing was said ${day.days > 1 ? "in these days" : "on this day"}${day.private ? " that isn’t private" : ""}.</p></div>`;
  }
  const out = [];
  let shown = "";
  for (const item of day.items) {
    const on = isoDay(new Date(item.at));
    if (day.days > 1 && on !== shown) out.push(`${shown ? "</ol>" : ""}<h3 class="day-of">${esc(dayLabel(item.at))}</h3><ol class="day-list">`);
    else if (!shown) out.push('<ol class="day-list">');
    shown = on;
    const into = item.kind === "said" ? item.app : item.kind === "note" ? "Voice note" : "Meeting";
    out.push(`<li class="day-item" data-kind="${item.kind}"><span class="day-when">${into === item.app ? itemIcon({ mode: "dictation", app_name: item.app }) : itemIcon({ mode: item.kind === "note" ? "note" : "meeting" })}<time datetime="${esc(item.at)}">${esc(dayTime(item.at))}</time><span>${esc(into)}</span></span>${dayItem(item, day)}</li>`);
  }
  const hidden = day.private ? `<p class="note">${fmt(day.private)} private ${plural(day.private, "item")} left out.</p>` : "";
  return `${out.join("")}</ol>${hidden}`;
}

function dayItem(item, day) {
  if (item.kind === "meeting") {
    const facts = [item.minutes ? `${fmt(item.minutes)} min` : "", item.people.join(", "), item.stale && item.decisions.length ? "notes out of date" : ""].filter(Boolean).join(", ");
    const decided = item.decisions.length ? `<ul class="day-dec">${item.decisions.map((text) => `<li>${esc(text)}</li>`).join("")}</ul>` : "";
    return `<div class="day-what"><button type="button" class="day-open" data-action="open-item" data-id="${item.id}"><b>${esc(item.title)}</b>${facts ? `<span class="day-first">${esc(facts)}</span>` : ""}</button>${decided}</div>`;
  }
  if (item.kind === "note") {
    return `<div class="day-what">${dayLine(item, day)}</div>`;
  }
  const { lines } = item;
  if (lines.length === 1) return `<div class="day-what">${dayLine(lines[0], day)}</div>`;
  const key = String(lines[0].id);
  const open = day.open.has(key);
  const span = dayTime(item.at) === dayTime(item.until) ? "" : `, until ${dayTime(item.until)}`;
  const more = `<span class="day-more">${svg("down")}${fmt(lines.length)} dictations${esc(span)}</span>`;
  const fold = (inside) => `<button type="button" class="day-open" data-action="day-fold" data-key="${key}" data-focus="day-fold-${key}" aria-expanded="${open}">${inside}</button>`;
  if (!open) return `<div class="day-what">${fold(`<span class="say one">${esc(lines[0].text)}</span>${more}`)}</div>`;
  return `<div class="day-what">${fold(more)}<ul class="day-lines">${lines.map((line) => `<li>${dayLine(line, day)}</li>`).join("")}</ul></div>`;
}

function dayLine(line, day) {
  const added = day.added.has(line.id);
  const label = added ? "Leave out of the update" : "Add to the update";
  return `<div class="day-line"><button type="button" class="day-open" data-action="open-item" data-id="${line.id}">${line.title ? `<b>${esc(line.title)}</b>` : ""}<span class="say">${esc(line.text)}</span></button><button type="button" class="icon-btn day-add" data-action="day-add" data-id="${line.id}" data-focus="day-add-${line.id}" aria-pressed="${added}" aria-label="${label}: ${esc(compact(line.title || line.text).slice(0, 80))}" title="${label}">${svg(added ? "check" : "plus")}</button></div>`;
}

const dayKey = (line) => `${line.id} ${line.text}`;

function dayAdded(day) {
  const lines = day.items.flatMap((item) => (item.kind === "said" ? item.lines : item.kind === "note" ? [{ ...item, text: item.title || item.text }] : []));
  return lines.filter((line) => day.added.has(line.id)).map((line) => ({ text: line.text, from: "", id: line.id, said: true }));
}

function dayParts(day) {
  return [
    [dayName(day), [...day.update.did, ...dayAdded(day)]],
    ["Still to do", day.update.todo],
  ];
}

// The meeting a line is from, as Home and To-dos say it (saidIn).
const dayFrom = (line) => `${line.from}${line.from && line.stale ? ", notes out of date" : ""}`;

// As it is pasted: plain lines, a dash each, so that it reads in Slack, Markdown and an email.
function dayText(day) {
  return dayParts(day)
    .map(([title, lines]) => [title, lines.filter((line) => !day.out.has(dayKey(line)))])
    .filter(([, lines]) => lines.length)
    .map(([title, lines]) => `${title}\n${lines.map((line) => `- ${line.text.replace(/[.…]+$/, "")}${line.from ? ` (${dayFrom(line)})` : ""}`).join("\n")}`)
    .join("\n\n");
}

function dayUpdate(day) {
  const parts = dayParts(day).map(([title, lines]) => {
    const rows = lines.map((line, i) => {
      const on = !day.out.has(dayKey(line));
      const key = esc(dayKey(line));
      const from = line.from && line.from !== lines[i - 1]?.from ? `<li class="day-from">${esc(dayFrom(line))}</li>` : "";
      return `${from}<li><label class="${on ? "" : "off"}"><input type="checkbox" class="check" data-input="day-line" data-key="${key}" data-id="${line.said ? line.id : ""}" data-focus="day-line-${key}"${on ? " checked" : ""}><span>${esc(line.text)}${dueInLine(line)}</span></label></li>`;
    });
    return rows.length ? `<h4>${esc(title)}</h4><ul>${rows.join("")}</ul>` : "";
  }).join("");
  const more = day.update.more ? `<p class="note">${fmt(day.update.more)} older ${plural(day.update.more, "to-do")} ${day.update.more === 1 ? "is" : "are"} under <button type="button" class="link" data-page-link="todos">To-dos</button>.</p>` : "";
  const none = `<p class="note">${day.items.length ? "No meeting of the day has decisions written up. Add what you said with the plus beside it." : "There is nothing to say about it."}</p>`;
  return `<div class="grp pad day-up"><h3>Update</h3>${parts || none}${more}</div>`;
}

async function copyDay() {
  const text = dayText(S.day);
  if (!text) return;
  try {
    await sendJson("/api/day/copy", "POST", { text });
    showToast(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  } catch (error) {
    showToast(error.message, "error");
  }
}

// Keys on this page; true: it was one of them.
function dayKeys(event) {
  if (event.metaKey || event.ctrlKey || event.altKey) return false;
  const go = { ArrowLeft: "Earlier", ArrowRight: "Later" }[event.key];
  if (go) region("day-head")?.querySelector(`[aria-label="${go}"]:not([disabled])`)?.click();
  else if (event.key.toLowerCase() === "c") copyDay();
  else return false;
  return true;
}

// Wherever the focus is on the page: it says "Earlier (←)".
document.addEventListener("keydown", (event) => {
  if (S.page !== "day" || event.defaultPrevented || typesText(event.target)) return;
  if (dayKeys(event)) event.preventDefault();
});
