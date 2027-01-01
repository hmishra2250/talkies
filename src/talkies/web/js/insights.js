"use strict";

/* Insights: one thing worth doing, then what you said, where, and whether it was written. Every
   number opens what it counted, in History, by a search anybody could type there (looking.py).
   What can't be opened or acted on isn't shown. */

const RANGE_NAMES = { 7: "in the last 7 days", 30: "in the last 30 days", 0: "in saved history" };

function insightsPage() {
  const data = S.insights.get(S.insightDays);
  const range = mac() ? "" : `<div class="ins-range">${rangeTool(toolSpec())}</div>`;
  if (!data) {
    const error = S.insightErrors.get(S.insightDays);
    return `${range}${error ? `<div class="empty" role="alert"><p>Couldn’t load Insights. ${esc(error)}</p><button type="button" class="btn" data-action="insight-retry">Try again</button></div>` : `<p class="empty">Loading…</p>`}`;
  }
  const dateLabel = (day) => parseDay(day).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  const dates = data.since && data.until ? `<p class="note"><time datetime="${esc(data.since)}">${esc(dateLabel(data.since))}</time> to <time datetime="${esc(data.until)}">${esc(dateLabel(data.until))}</time></p>` : "";
  const offer = worthFixing();
  const fix = offer ? fixFirst(offer) : "";
  const meetings = meetingInsights(data);
  if (!data.words && !data.failed) {
    if (meetings) return `${range}${fix}${meetings}`;
    const never = !data.first_day;
    return `${range}${fix}<div class="ins-total"><h2 class="${offer ? "mid" : "big"}">${never ? "Nothing to count yet" : `Nothing dictated ${RANGE_NAMES[S.insightDays]}`}</h2><p class="lead">${
      never ? `How much you dictate, in which apps, and the names it gets wrong show here. Hold ${esc(talkKey())} in any text field and talk.` : "A longer time may have more."
    }</p>${dates}</div>`;
  }
  const total = `${numberLink(fmt(data.words), data.words, "", spanQuery(data), kindOf(data.notes))} ${plural(data.words, "word")} ${RANGE_NAMES[S.insightDays]}`;
  const tag = offer ? "mid" : "big";
  return `${range}${fix}
    <div class="ins-total"><h2 class="${tag}">${total}</h2><p class="lead">${esc(timeSentence(data))}</p>${savedDays(data)}${dates}</div>
    ${data.words ? wordsChart(data) : ""}
    <div class="two">
      <div><div class="sh"><h2>Where you dictate</h2></div>${appRows(data)}</div>
      <div><div class="sh"><h2>Recording outcomes</h2></div>${writtenRows(data)}${sinceRows()}</div>
    </div>
    ${data.words ? `<div class="grp ins-speed">${optionRows(S.settings?.options || {}, ["typing_wpm"]).join("")}</div>` : ""}
    <p class="note">Counted on ${where()} from your dictations and voice notes. These figures exclude meetings.${data.words ? ' <button type="button" class="link" data-page-link="year">Your year as a picture</button>' : ""}</p>
    ${meetings}`;
}

function meetingInsights(data) {
  const calls = data.meetings;
  if (!calls?.count) return "";
  return `<section class="grp pad" aria-label="Meeting notes">
    <h2>${fmt(calls.count)} ${plural(calls.count, "meeting")} ${RANGE_NAMES[S.insightDays]}</h2>
    <p class="lead">${fmt(calls.with_notes)} with notes · ${fmt(calls.without_notes)} without notes</p>
    <p class="note">Completed calls with a transcript. Private and discarded meetings are excluded.</p>
    <div class="acts"><button type="button" class="btn" data-page-link="meetings">Review meetings</button></div>
  </section>`;
}

/* ---------- opening what was counted ---------- */

// History, searched for ``query`` as if it had been typed there.
function openHistory(query, filter = "all") {
  useList("history");
  clearHistScope();
  Object.assign(S.hist, { query, filter, loaded: false });
  S.sel = null;
  S.reading = false;
  go("history");
}

// The range chosen, as a search: "after:" a day begins with the next one.
const spanQuery = (data) => (S.insightDays ? `after:${shiftDay(data.since, -1)}` : "");

// A bar's days, as a search.
function barQuery(bar) {
  if (bar.from === bar.to) return `on:${bar.from}`;
  if (barUnit() === "month") return `on:${bar.from.slice(0, 7)}`;
  return `after:${shiftDay(bar.from, -1)} before:${shiftDay(bar.to, 1)}`;
}

const appQuery = (name) => `in:${/[\s"]/.test(name) ? `"${name.replace(/"/g, "")}"` : name}`.toLowerCase();

// Only dictations are looked for where only they were counted: a meeting of that day wasn't.
const kindOf = (notes) => (notes ? "all" : "dictation");

function openAttrs(query, filter) {
  return `data-action="insight-open" data-query="${esc(query)}" data-filter="${esc(filter)}"`;
}

function numberLink(shown, value, what, query, filter) {
  if (!value) return shown;
  return `<button type="button" class="num" ${openAttrs(query, filter)} title="Show them in History">${shown}${what ? ` ${what}` : ""}</button>`;
}

async function insightAction(action, target) {
  if (action === "insight-open") openHistory(target.dataset.query, target.dataset.filter);
  else if (action === "insight-day") {
    const day = S.insights.get(S.insightDays)?.latest_day;
    if (day && target.dataset.day === day) await openDay(day);
  } else if (action === "insight-retry") await load("insights");
  else if (action === "insight-add") await addFixed(target);
  else if (action === "insight-refuse") await answerMisspelled({ do: "refuse", offered: target.dataset.name }, `“${target.dataset.name}” won’t be offered again`);
  else return false;
  return true;
}

/* ---------- the one thing worth doing ---------- */

// The first name that keeps coming out wrong whose right spelling is certain: from the user's own
// dictionary or fixes, or a tool everybody spells so. Guesses are left to the Dictionary page.
function worthFixing() {
  return (S.misspelled?.offers || []).find((offer) => offer.source !== "guess" && offer.forms.some((form) => !form.ordinary)) || null;
}

const FORMS_NAMED = 5;

function fixFirst(offer) {
  const forms = offer.forms.filter((form) => !form.ordinary);
  const times = sum(forms.map((form) => form.count));
  const heard = forms
    .slice(0, FORMS_NAMED)
    .map((form) => `<button type="button" class="heard-as" ${openAttrs(`"${form.written.replace(/"/g, "")}"`, "all")} title="Show them in History"><span>${esc(form.written)}</span><b>${fmt(form.count)}</b></button>`)
    .join("");
  const rest = (S.misspelled?.offers || []).length - 1;
  const more = rest > 0 ? `<button type="button" class="link" data-page-link="dictionary">${fmt(rest)} more in Dictionary</button>` : "";
  return `<section class="grp pad fix-first" aria-label="Worth putting right">
    <h2 class="big">It keeps getting ${esc(offer.name)} wrong</h2>
    <p class="lead">${times === 1 ? "Once" : `${fmt(times)} times`} it was written as:</p>
    <div class="heard-row">${heard}</div>
    <div class="acts"><button type="button" class="btn pri" data-action="insight-add" data-name="${esc(offer.name)}">${alwaysWrite(offer.name)}</button><button type="button" class="btn" data-action="insight-refuse" data-name="${esc(offer.name)}">Leave it</button>${more}</div>
  </section>`;
}

async function addFixed(target) {
  const offer = (S.misspelled?.offers || []).find((one) => one.name === target.dataset.name);
  if (!offer) return;
  target.disabled = true;
  const forms = offer.forms.filter((form) => !form.ordinary).map((form) => form.written);
  await answerMisspelled({ do: "add", offered: offer.name, name: offer.name, forms }, `From now on it is written ${offer.name}`);
}

// How the names put right have done since: the days after the one they were added on.
function sinceRows() {
  const added = S.misspelled?.added || [];
  if (!added.length) return "";
  const rows = added.slice(0, 4).map((one) => {
    const known = one.wrong + one.right > 0;
    const now = known ? `${fmt(one.before)} wrong before, ${fmt(one.wrong)} since` : `${fmt(one.before)} wrong before. Not said since`;
    return `<button type="button" class="row" ${openAttrs(`"${one.name.replace(/"/g, "")}" after:${one.day}`, "all")}><span><span class="say">${esc(one.name)}</span><span class="app-n">${now}</span></span><span class="tm">Added ${esc(dayMonth(one.day))}</span></button>`;
  });
  return `<div class="sh"><h2>Put right</h2></div><div class="grp">${rows.join("")}</div>`;
}

/* ---------- the sentence, the chart, the rows ---------- */

// The one computed figure, with the sum it comes from.
function timeSentence(data) {
  if (!data.words) return "";
  const typing = data.typing_wpm || TYPING_WPM;
  const spoken = Number(data.seconds || 0) / 60;
  if (!spoken) return "";
  const estimated = data.typing_minutes ?? (spoken + Number(data.saved_minutes || 0));
  return `You talked for ${fmtMin(spoken)}. Typing your dictations at ${typing} words a minute would have taken ${fmtMin(estimated)}.`;
}

function savedDays(data) {
  const days = Number(data.active_days || 0);
  const review = data.latest_day ? ` <button type="button" class="link" data-action="insight-day" data-day="${esc(data.latest_day)}">Review your latest day</button>` : "";
  const saved = days ? `<p class="note">Words saved on ${fmt(days)} ${plural(days, "day")}.${review}</p>` : "";
  const imports = data.imported ? ` ${fmt(data.imported)} imported ${plural(data.imported, "recording")} included.` : "";
  const privacy = data.private ? " Local totals include private recordings. Shared updates leave them out." : "";
  const estimate = Number(data.seconds) > 0 ? "Typing time is an estimate. Waiting and corrections aren’t measured." : "";
  return `${saved}${estimate || imports || privacy ? `<p class="note">${estimate}${imports}${privacy}</p>` : ""}`;
}

function barUnit() {
  const bars = S.insights.get(S.insightDays)?.bars || [];
  if (bars.every((bar) => bar.from === bar.to)) return "day";
  return bars.some((bar) => (parseDay(bar.to) - parseDay(bar.from)) / 86400000 > 7) ? "month" : "week";
}

function barName(bar, unit) {
  const day = (iso, options) => parseDay(iso).toLocaleDateString(undefined, options);
  if (unit === "day") return day(bar.from, { weekday: "short", day: "numeric", month: "short" });
  if (unit === "month") return day(bar.from, { month: "long", year: "numeric" });
  return `${dayMonth(bar.from)} to ${dayMonth(bar.to)}`;
}

function barSays(bar, unit) {
  const held = [bar.dictations ? `${fmt(bar.dictations)} ${plural(bar.dictations, "dictation")}` : "", bar.notes ? `${fmt(bar.notes)} voice ${plural(bar.notes, "note")}` : ""].filter(Boolean).join(" and ");
  return `${barName(bar, unit)}: ${bar.words ? `${fmt(bar.words)} ${plural(bar.words, "word")}${held ? ` in ${held}` : ""}` : "nothing said"}`;
}

// Round steps up past the tallest bar, four at most: 0, 200, 400, 600, 800.
function axisSteps(most) {
  const power = 10 ** Math.max(0, Math.floor(Math.log10(Math.max(1, most))) - 1);
  const step = [1, 2, 5, 10, 20, 25, 50].map((n) => n * power).find((n) => most / n <= 4);
  return Array.from({ length: Math.max(1, Math.ceil(most / step)) + 1 }, (_, i) => i * step);
}

// Words over the range chosen. Each bar is a button that opens those days; the arrow keys go from
// one to the next, and the line above says what the one pointed at or reached holds.
function wordsChart(data) {
  const bars = data.bars || [];
  if (!bars.length) return "";
  const unit = barUnit();
  const steps = axisSteps(Math.max(...bars.map((bar) => bar.words)));
  const top = steps.at(-1);
  const best = bars.reduce((most, bar) => (bar.words > most.words ? bar : most), bars[0]);
  const every = unit === "day" && bars.length > 7 ? 7 : bars.length > 13 ? Math.ceil(bars.length / 12) : 1;
  const at = Math.min(insightAt ?? bars.length - 1, bars.length - 1);
  const columns = bars
    .map((bar, i) => {
      const height = bar.words ? Math.max(1.5, (bar.words / top) * 100) : 0;
      return `<button type="button" class="ch-b" ${openAttrs(barQuery(bar), kindOf(bar.notes))} data-bar="${i}" data-focus="bar-${i}" data-says="${esc(barSays(bar, unit))}" aria-label="${esc(barSays(bar, unit))}" tabindex="${i === at ? 0 : -1}"${bar.words ? "" : ' aria-disabled="true"'}><i style="height:${height}%"></i></button>`;
    })
    .join("");
  const under = bars
    .map((bar, i) => {
      if (i % every) return "<span></span>";
      const named = unit === "month" ? parseDay(bar.from).toLocaleDateString(undefined, { month: "short" }) : unit === "day" && bars.length <= 7 ? parseDay(bar.from).toLocaleDateString(undefined, { weekday: "short", day: "numeric" }) : dayMonth(bar.from);
      return `<span>${esc(named)}</span>`;
    })
    .join("");
  const lines = steps.map((step) => `<span style="bottom:${(step / top) * 100}%"><b>${fmt(step)}</b></span>`).join("");
  const about = `Words per ${unit}, ${dayMonth(bars[0].from)} to ${dayMonth(bars.at(-1).to)}. Most: ${barSays(best, unit)}.`;
  return `<div class="sh"><h2>Words per ${unit}</h2><span class="aside" data-region="ch-says">${esc(CHART_HINT)}</span></div>
    <div class="grp ch" role="group" aria-label="${esc(about)}" style="--n:${bars.length}"><div class="ch-y" aria-hidden="true">${lines}</div><div class="ch-p">${columns}</div><div class="ch-x" aria-hidden="true">${under}</div></div>`;
}

const CHART_HINT = "Select a bar to see what you said";
let insightAt = null; // the bar the arrow keys are on

function sayBar(target) {
  const says = region("ch-says");
  if (says) says.textContent = target?.dataset?.says || CHART_HINT;
}

function chartKey(event) {
  const bar = event.target.closest?.("[data-bar]");
  if (!bar) return;
  const count = (S.insights.get(S.insightDays)?.bars || []).length;
  const now = Number(bar.dataset.bar);
  const next = { ArrowLeft: now - 1, ArrowRight: now + 1, Home: 0, End: count - 1 }[event.key];
  if (next === undefined || next < 0 || next >= count) return;
  event.preventDefault();
  insightAt = next;
  bar.tabIndex = -1;
  const other = nodes.page.querySelector(`[data-bar="${next}"]`);
  if (!other) return;
  other.tabIndex = 0;
  other.focus();
}
nodes.page.addEventListener("keydown", chartKey);
for (const type of ["mouseover", "focusin"]) nodes.page.addEventListener(type, (event) => S.page === "insights" && sayBar(event.target.closest?.("[data-bar]")));

function appRows(data) {
  const most = Math.max(1, ...data.apps.map((app) => app.words));
  const span = spanQuery(data);
  const rows = data.apps.map((app) => {
    const inner = `<span class="nm">${esc(app.name)}</span><span class="tr"><i style="width:${(app.words / most) * 100}%"></i></span><span class="v">${fmt(app.words)}</span>`;
    const says = `${app.name}: ${fmt(app.words)} ${plural(app.words, "word")}`;
    if (app.name === "Other apps") return `<div class="app-r">${inner}</div>`; // nothing says which: nothing to look for
    const [query, filter] = app.name === "Voice notes" ? [span, "note"] : [[appQuery(app.name), span].filter(Boolean).join(" "), "dictation"];
    return `<button type="button" class="app-r" ${openAttrs(query, filter)} aria-label="${esc(says)}">${inner}</button>`;
  });
  return `<div class="grp apps">${rows.join("") || '<p class="empty">No words written in this period.</p>'}</div>`;
}

function writtenRows(data) {
  const span = spanQuery(data);
  const row = (says, under, query, filter) =>
    `<button type="button" class="row" ${openAttrs(query, filter)}><span><span class="say">${says}</span>${under ? `<span class="app-n">${under}</span>` : ""}</span><span class="tm">Show</span></button>`;
  const rows = [];
  const all = data.dictations + (data.failed || 0);
  if (data.failed) {
    const complete = Number(data.delivery_failed || 0);
    const copied = Number(data.delivery_copied || 0);
    const delivery = complete ? `${fmt(complete)} ${complete === 1 ? "has" : "have"} text saved after a paste failure.${copied ? ` ${fmt(copied)} copied since.` : ""} ` : "";
    rows.push(row(`${fmt(data.failed)} of ${fmt(all)} dictations had a problem`, `${delivery}Open for saved text and recording recovery options`, span, "failed:dictation"));
  } else if (all) rows.push(row(all === 1 ? "The one dictation has text saved" : `All ${fmt(all)} dictations have text saved`, "Automatic pasting may depend on the receiving app", span, "dictation"));
  if (data.notes) rows.push(row(`${fmt(data.notes)} voice ${plural(data.notes, "note")}`, "", span, "note"));
  return `<div class="grp">${rows.join("") || '<p class="empty">Nothing was said in this time.</p>'}</div>`;
}
