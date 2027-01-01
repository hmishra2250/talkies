"use strict";

/* History: fix and reuse. And Voice notes, which is the same list and pane of the notes alone
   (notes.js): each page has its list, what it was searched for and the item chosen in it (S.lists),
   and S.hist and S.sel are those of the page that is open, or was last. */

const onList = () => Object.hasOwn(S.lists, S.page);
const notesOnly = () => S.hist === S.lists.notes;
const everyList = () => [...Object.values(S.lists).map((list) => list.items), S.meetings || []];

function useList(page) {
  const list = S.lists[page];
  if (!list || list === S.hist) return;
  S.hist.sel = S.sel;
  S.hist = list;
  S.sel = S.anchor = list.sel;
  S.multi.clear();
}

// Each is loaded afresh when it is next opened.
function staleLists() {
  for (const list of Object.values(S.lists)) list.stale = true;
}

// The items with a row to go to, in its order: not the discarded notes while they are folded away.
function inSight() {
  if (!notesOnly()) return S.hist.items;
  const { kept, gone } = keptAndGone(S.hist.items);
  return S.thrownOpen ? [...kept, ...gone] : kept;
}

function updateHistory() {
  if (S.page === "meeting") {
    updateMeeting(); // the item an action changed is on its own page
    return;
  }
  const list = region("list");
  const detail = region("detail");
  if (!list) return;
  const filterSlot = region("filter");
  if (filterSlot && S.page === "history") draw(filterSlot, filterTool(listTools().filter));
  renderTools();
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  const page = narrow() && S.reading && item;
  list.hidden = Boolean(page);
  detail.hidden = narrow() && !page;
  const notes = notesOnly();
  const above = (notes ? noteTop() : `<div data-region="files"></div>${failureKinds()}${discardedNote()}`) + historyScope();
  // The place field lives in the list. While it has focus draw() intentionally defers
  // replacing the parent, so update the matching rows independently of that field.
  const results = (html) => {
    if (!S.hist.placeOpen) return draw(list, above + html);
    draw(list, `${above}<div data-region="hist-results">${html}</div>`);
    if (document.activeElement?.dataset?.input === "hist-place") draw(region("hist-results"), html);
  };
  if (!S.hist.loaded) {
    results('<p class="empty">Loading…</p>');
    draw(detail, "", { now: true });
    return;
  }
  if (S.hist.error) {
    results(historyLoadError(S.hist.error, false));
    draw(detail, "", { now: true });
    return;
  }
  if (!S.hist.items.length) {
    results(nothingHere() + (notes ? noteFoot() : discardedEnd()));
    paintFiles();
    draw(detail, "", { now: true });
    return;
  }
  const { kept, gone } = notes ? keptAndGone(S.hist.items) : { kept: S.hist.items, gone: [] };
  const stop = (item || inSight()[0])?.id; // the row that Tab comes to
  // What a search found is one list, each row with its day: a heading for every one of them
  // would leave room for half as many.
  const found = Boolean(S.hist.query || S.hist.place?.trim());
  const oneDay = found && new Set(S.hist.items.map((entry) => isoDay(new Date(entry.created_at)))).size === 1; // then the time tells them apart
  const groups = [];
  for (const entry of kept) {
    const label = found ? "Found" : dayLabel(entry.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(entry);
  }
  const row = (entry) => histRow(entry, { selectable: true, stop: entry.id === stop, dated: found && (notes || !oneDay) });
  results(
    (found && S.hist.total ? `<p class="count" role="status">${fmt(S.hist.total)} ${plural(S.hist.total, "result")}${readAsDay()}${S.hist.forms ? " with other forms of what you typed" : ""}</p>` : "") +
    groups
      .map(
        ([label, items], i) =>
          `${found ? "" : `<div class="day">${esc(label)}${i || notes || S.hist.filter === DISCARDED ? "" : chooseFileButton()}</div>`}<div class="grp" role="listbox" aria-label="${esc(label)}">${items.map(row).join("")}</div>`,
      )
      .join("") +
    (S.hist.appendError ? historyLoadError(S.hist.appendError, true) : S.hist.hasMore ? '<button type="button" class="btn older" data-action="hist-more">Show older</button>' : notes ? "" : discardedEnd()) +
    (notes ? foldedAway(gone, row, { all: !S.hist.hasMore, role: ' role="listbox" aria-label="Discarded"' }) + noteFoot() : ""),
  );
  markRows();
  paintFiles();
  const landed = item && S.landing === item.id;
  if (landed && !page) landOnRow(item.id);
  updatePane();
  if (landed && page && !S.at) detail.querySelector(".det")?.focus({ preventScroll: true });
  if (landed) S.landing = null;
}

// A failed request leaves a persistent, keyboard-accessible way to try the same search again.
function historyLoadError(error, older) {
  const what = notesOnly() ? "voice notes" : "history";
  return `<div class="grp pad"><p class="note err" role="alert">Couldn’t load ${older ? "older " : ""}${what}. ${esc(error)}</p><div class="acts"><button type="button" class="btn" data-action="hist-retry"${S.hist.loading ? " disabled" : ""}>${S.hist.loading ? "Trying again…" : "Retry"}</button></div></div>`;
}

// Opened from Home or by a search: the keyboard is on its row, which is in view.
function landOnRow(id) {
  const rows = listRows();
  const at = rows.findIndex((row) => Number(row.dataset.id) === id);
  if (at < 0) return;
  rows[at].focus({ preventScroll: true });
  revealRow(rows[at], at);
}

// The item shown, beside the list or on its own page. ``flying``: a key is held down, or pressed
// again and again, and what has to be fetched waits for the row one stops at.
const REST_MS = 80;
let restTimer = null;

function updatePane({ flying = false } = {}) {
  const detail = region("detail");
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  const shownId = detail.dataset.shown;
  window.clearTimeout(restTimer);
  if (S.multi.size > 1) {
    draw(detail, bulkCard(), { now: shownId !== "" }); // "": it is there already, a folder's name perhaps being typed
    detail.dataset.shown = "";
    return;
  }
  const chatting = chatFocus();
  S.chatTarget = null;
  const same = String(item?.id) === shownId;
  const top = same ? detail.querySelector(".det")?.scrollTop : 0;
  const reading = same && document.activeElement?.matches?.(".at");
  draw(detail, item ? detailCard(item) : "", { now: !same });
  // A redraw of the same item leaves it scrolled to where it was being read.
  const pane = top ? detail.querySelector(".det") : null;
  if (pane) pane.scrollTop = top;
  detail.dataset.shown = String(item?.id ?? "");
  paintListening();
  if (item && S.playerFor === item.id) paintProgress({ moved: true }); // where it was left
  if (item) showMoment(detail, reading);
  if (flying) restTimer = window.setTimeout(() => fillPane(item), REST_MS);
  else fillPane(item, chatting);
}

// What the row doesn't hold: its chat, what the service can do with it, the shape of its sound.
function fillPane(item, chatting = null) {
  updateChat(chatting);
  loadAgain(item);
  if (canShape(item)) loadShaper();
  if (item?.metadata?.voices_status === "working") watchVoices(item.id);
  if (item && !longOne(item)) loadPeaks(item);
  if (item?.mode === "note") loadPages(item);
}

// A note kept from everybody or thrown away: the published pages that show it all the same, which a
// list doesn't say. A meeting has a page of its own, which asks.
async function loadPages(item) {
  if (item.pages !== undefined || !(item.metadata?.private || item.status === "cancelled")) return;
  item.pages = null; // asked once
  try {
    const { item: now } = await getJson(`/api/transcripts/${item.id}`);
    if (!now.pages) return;
    item.pages = now.pages;
    if (onList() && S.sel === item.id) updatePane();
  } catch {
    delete item.pages; // when it is next shown
  }
}

const ROW_NAME = 140; // characters of a dictation that a screen reader says for its row

/* Going from item to item. The words are in the row already, so they are shown at once: only the
   two rows that change are touched, and the pane. */
function showItem(id, { flying = false } = {}) {
  S.multi.clear();
  S.newFolder = null;
  S.titleEdit = null;
  S.send = null;
  S.crm = null;
  S.more = false;
  S.sel = id;
  S.at = null;
  showFound(S.hist.items.find((item) => item.id === id));
  S.anchor = id;
  leaveEditing();
  S.reading = narrow();
  S.backTo = "";
  stopAudio();
  if (S.reading) {
    S.listTop = nodes.scroller.scrollTop;
    nodes.scroller.scrollTop = 0;
    renderHeader();
    updateHistory(); // last, as it may scroll to where a search found the words
    if (!document.activeElement?.matches?.(".at")) focusItem();
    return;
  }
  markRows();
  updatePane({ flying });
}

// A row pressed. A meeting has a page of its own; Back returns to this row, chosen.
function chooseRow(id) {
  const item = S.hist.items.find((one) => one.id === id);
  if (item?.mode !== "meeting") return showItem(id);
  S.multi.clear();
  S.sel = S.anchor = id;
  showFound(item);
  openMeeting(item, S.at?.id === id ? S.at : null);
}

const listRows = () => [...region("list").querySelectorAll('[data-action="select"]')].filter((row) => !row.closest?.("details:not([open])"));

function markRows() {
  const rows = listRows();
  if (!rows.some((row) => Number(row.dataset.id) === S.sel)) return; // the first is the stop, as drawn
  for (const row of rows) {
    const id = Number(row.dataset.id);
    const chosen = String(S.multi.size ? S.multi.has(id) : id === S.sel);
    if (row.getAttribute("aria-selected") !== chosen) row.setAttribute("aria-selected", chosen);
    const stop = id === S.sel ? 0 : -1;
    if (row.tabIndex !== stop) row.tabIndex = stop;
  }
}

// The list is one stop for Tab, which goes on to the item shown beside it: the arrow keys (and J
// and K), Home and End go from row to row, showing each.
function moveKey(event) {
  const row = event.target.closest?.('[data-action="select"]');
  const rows = listRows();
  const at = rows.findIndex((one) => (row ? one === row : Number(one.dataset.id) === S.sel));
  const next = { ArrowDown: at + 1, j: at + 1, ArrowUp: at - 1, k: at - 1, Home: 0, End: rows.length - 1 }[event.key];
  if (next === undefined || !rows.length) return false;
  event.preventDefault();
  goToRow(next, rows);
  return true;
}

function rowKey(event) {
  const row = event.target.closest?.('[data-action="select"]');
  return Boolean(row) && !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey && moveKey(event);
}

function goToRow(wanted, rows = listRows()) {
  const at = Math.max(0, Math.min(rows.length - 1, wanted));
  const row = rows[at];
  if (!row) return false;
  const id = Number(row.dataset.id);
  if (narrow()) {
    S.sel = S.anchor = id;
    markRows();
  } else if (id !== S.sel || S.multi.size) showItem(id, { flying: true });
  row.focus({ preventScroll: true });
  revealRow(row, at);
  if (at >= rows.length - 8) loadOlder();
  return true;
}

// In view with a row's edge to spare, and under its day where it is the first.
function revealRow(row, at) {
  const list = region("list");
  if (narrow() || !list.getBoundingClientRect) {
    row.scrollIntoView?.({ block: "nearest" });
    return;
  }
  const box = list.getBoundingClientRect();
  const { top, bottom } = row.getBoundingClientRect();
  if (at === 0) list.scrollTop = 0;
  else if (top < box.top + 48) list.scrollTop -= box.top + 48 - top;
  else if (bottom > box.bottom - 48) list.scrollTop += bottom - (box.bottom - 48);
}

// Older ones come before one runs into the end of the list.
let olderAsked = false;
async function loadOlder() {
  if (!S.hist.hasMore || S.hist.appendError || S.hist.error || olderAsked) return;
  olderAsked = true;
  try {
    await loadHistory({ append: true });
    if (onList()) updateHistory();
  } finally {
    olderAsked = false;
  }
}

// A transcript with no times, with the words a citation quotes marked where they are; or several,
// one after the other, where a search found its words apart.
function markQuote(text, quotes) {
  let html = "";
  for (const quote of [quotes].flat()) {
    const found = quote && text.match(new RegExp(quote.split(/\s+/).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+")));
    if (!found) break;
    html += `${esc(text.slice(0, found.index))}<mark class="at">${esc(found[0])}</mark>`;
    text = text.slice(found.index + found[0].length);
  }
  return html + esc(text);
}

let noteMarked = null; // a line of the notes is marked by hand, not in the pane's HTML

// The line a citation opened the item at, brought into view once: later redraws leave the
// reader where they have scrolled to. ``reading``: it had the focus when the pane was redrawn.
function showMoment(detail, reading = false) {
  noteMarked?.classList.remove("at");
  noteMarked = null;
  if (!S.at || S.at.id !== shownItem()?.id) return;
  let spot = detail.querySelector("mark.at");
  if (!spot && S.at.kind === "notes") {
    spot = [...detail.querySelectorAll(".summary li, .summary p, .summary h4")].find((line) => compact(line.textContent).includes(compact(S.at.quote))) || null;
    spot?.classList.add("at");
    noteMarked = spot;
  }
  if (!spot || !(S.at.fresh || reading)) return;
  // Beside the list, a search's match leaves the focus where it is: in the search or on the row.
  if (!S.at.searched || narrow() || reading) {
    spot.tabIndex = -1; // focusable, so a screen reader reads on from it; not a stop for Tab
    spot.focus({ preventScroll: true });
  }
  if (S.at.fresh) spot.scrollIntoView({ block: "center" });
  S.at.fresh = false;
}

// While the list is searched, the item shown opens where the words were found (found.py). One
// already there stays as the reader has scrolled it.
function showFound(item) {
  if (!S.hist.query) {
    if (S.at?.searched) S.at = null;
    return;
  }
  const at = item?.found?.at;
  const key = at ? JSON.stringify([item.id, S.hist.query, at]) : "";
  if (key && S.at?.searched === key) return;
  S.at = at ? { ...at, id: item.id, fresh: true, searched: key } : null;
}

// The words around a search's match, the match marked.
// What is around the words found, then each of them and what follows it.
function markFound(passage) {
  return passage.map((part, i) => (i % 2 ? `<mark class="at">${esc(part)}</mark>` : esc(part))).join("");
}

// "pricing tuesday": what was said about pricing that Tuesday, when nobody said both words. When
// somebody did, that is what is listed, and the day is a press away.
function readAsDay() {
  const { day } = S.hist;
  if (!day) return "";
  if (day.used) return ` from ${esc(day.name)}`;
  return ` <button type="button" class="link" data-action="hist-day">Only from ${esc(day.name)}</button>`;
}

// A search that found nothing says which of its words is the rare one, and looks for the others.
function nothingHere() {
  const scoped = (S.hist.period || "all") !== "all" || Boolean(S.hist.place?.trim());
  if (notesOnly() && !S.hist.query && !scoped) return '<p class="lead">No voice notes yet. Record one, and it is here to read, copy or hand on.</p>';
  if (!S.hist.query && S.hist.filter === "all" && !scoped) return `<p class="lead">Nothing yet. Hold ${esc(talkKey())} and speak, and your words land here.</p>`;
  const held = (S.hist.query && S.hist.held) || [];
  if (!held.length) {
    const said = S.hist.query ? `Nothing has “${esc(S.hist.query)}”${S.hist.filter === "all" ? "" : " among these"}.` : scoped ? "Nothing matches these filters." : "Nothing of this kind.";
    return `<p class="lead">${said}</p><button type="button" class="btn show-all" data-action="hist-all">Show everything</button>`;
  }
  const several = held.length > 2 || held.some((part) => part.anywhere) ? "all of that" : "both words";
  const quoted = (word) => (/\s/.test(word) ? `"${word}"` : word);
  const rows = held.map(({ words, count, anywhere }) => {
    const query = words.map(quoted).join(" ");
    const said = `<b>${esc(words.join(" "))}</b>${anywhere ? " anywhere" : ""}`;
    return `<li>${count ? `<button type="button" class="link" data-action="hist-look" data-query="${esc(query)}">${said}</button>` : `<span>${said}</span>`}<span class="num">${count ? `${fmt(count)} ${plural(count, "result")}` : "nothing"}</span></li>`;
  });
  return `<p class="lead">Nothing has ${several}.</p><ul class="held">${rows.join("")}</ul>`;
}

// Each list remembers its own quick filters. External searches and exact-item links reset them.
function clearHistScope(list = S.hist) {
  Object.assign(list, { period: "all", place: "", placeOpen: false });
}

async function refreshHistScope() {
  const list = S.hist;
  list.loaded = false;
  S.reading = false;
  updateHistory();
  await loadHistory();
  if (S.hist === list && onList()) updateHistory();
}

async function setHistPeriod(period) {
  if (!HISTORY_PERIODS.some(([value]) => value === period)) return;
  S.hist.period = period;
  return refreshHistScope();
}

function toggleHistPlace() {
  S.hist.placeOpen = !S.hist.placeOpen;
  updateHistory();
  const selector = S.hist.placeOpen ? '[data-input="hist-place"]' : '[data-action="hist-place-toggle"]';
  region("list")?.querySelector(selector)?.focus({ preventScroll: true });
}

function setHistPlace(value) {
  S.hist.place = value;
  S.reading = false;
  searchHistory();
}

function resetHistScope() {
  clearHistScope();
  return refreshHistScope();
}

// Out of a search or a filter that found nothing.
function showEverything() {
  clearHistScope();
  S.hist.query = "";
  const field = document.querySelector('[data-input="hist-query"]');
  if (field) field.value = "";
  return setHistFilter(notesOnly() ? "note" : "all");
}

function lookFor(query) {
  S.hist.query = query;
  const field = document.querySelector('[data-input="hist-query"]');
  if (field) field.value = query;
  nativeSync();
  return searchHistory();
}

function histRow(item, { selectable = false, stop = false, dated = !selectable } = {}) {
  const failed = item.status === "failed";
  const text = failed ? recoveryTitle(item) : inLine(item.said || item.text) || "No speech";
  // A word the dictionary corrected is underlined here as in the pane.
  const diff = !failed && item.raw_text && !item.metadata?.source && !rewritten(item) ? fixesIn(item) : null;
  const begins = diff && diff.pairs.length ? diff.html : esc(text);
  // Searched, a row shows the words around the match instead of how the text begins: in the
  // line of its words, or in one of its own where that line says something else.
  const where = item.found?.where;
  const html = where === "words" && !failed ? markFound(item.found.passage) : begins;
  let line = "";
  if (where === "heard") line = `Heard “${markFound(item.found.passage)}”`;
  else if (where === "mine") line = `My notes: ${markFound(item.found.passage)}`;
  else if (where === "invited") line = `Invited: ${markFound(item.found.passage)}`;
  else if (where === "notes" || (where === "words" && failed)) line = markFound(item.found.passage);
  const length = item.duration_seconds ? ` · ${fmtSeconds(item.duration_seconds)}` : "";
  const app = `${appName(item)}${failed && item.audio_path ? " · sound kept" : ""}${failed && item.metadata?.recovery?.reason === "no_output" ? ` · ${recoverySignal(item)}` : ""}${item.status === "cancelled" && S.hist.filter !== DISCARDED ? ", discarded" : ""}${shadowDiffers(item) ? " · shadow differs" : ""}${item.mode === "command" && item.metadata?.guard ? " · not pasted" : ""}${length}`;
  const when = dated && dayLabel(item.created_at) !== "Today" ? shortWhen(item.created_at) : timeLabel(item.created_at);
  if (selectable && notesOnly()) return noteRow(item, { html, line, when, stop });
  const words = item.mode === "meeting" ? meetingWords(item, html, line) : `<span class="say">${html}</span><span class="app-n">${esc(app)}</span>${line ? `<span class="begins found">${line}</span>` : ""}`;
  // What a screen reader says of a long dictation is how it begins, as the row shows it.
  const name = item.mode === "meeting" || text.length <= ROW_NAME ? "" : ` aria-label="${esc([firstWords(text, ROW_NAME), app, when].join(", "))}"`;
  const attrs = selectable
    ? `data-action="select" data-id="${item.id}"${name} draggable="true" role="option" aria-selected="${S.multi.size ? S.multi.has(item.id) : item.id === S.sel}" tabindex="${stop ? 0 : -1}"`
    : `data-action="open-item" data-id="${item.id}"`;
  return `<button type="button" class="row it${where ? " hit" : ""}${failed || item.status === "cancelled" ? " dim" : ""}" ${attrs}>${itemIcon(item)}<span>${words}</span>${item.meeting_stamp ? "" : `<span class="tm">${esc(when)}</span>`}</button>`;
}

/* A meeting in a list, alike in History, on Home and under Past meetings. Its title comes first,
   as that is what one looks for, then how long it was and who took part, then how its notes or
   its words begin. One without a title begins with its words (``said``, already HTML).
   ``line``: where a search found it, if not in its words. */
function meetingWords(item, said, line = "") {
  const failed = item.status === "failed";
  const meta = item.metadata || {};
  // A call nobody named is "Zoom call": how it began is under that, and is no title.
  const title = String(meta.title || meta.calendar?.title || "").trim() || (failed ? "" : meetingTitle(item));
  const facts = [
    title ? "" : meetingTitle(item),
    title && failed ? recoveryTitle(item) : "",
    failed && item.audio_path ? "sound kept" : "",
    failed && meta.recovery?.reason === "no_output" ? recoverySignal(item) : "",
    item.status === "cancelled" ? "discarded" : "",
    item.duration_seconds ? fmtSeconds(item.duration_seconds) : "",
  ];
  const more = [
    item.folder ? `in ${item.folder}` : "",
    meta.private ? "private" : "",
    meta.summary ? "notes written" : "",
  ];
  const { where, passage } = item.found || {};
  const small = [...facts.map(esc), tookPart(meta.voices, where === "name" ? passage : null), ...more.map(esc)].filter(Boolean).join(", ");
  const words = title && !failed && where === "words" ? said : line;
  const begins = title && !failed ? esc(notesBegin(meta.summary)) || said : "";
  const third = words ? `<span class="begins found">${words}</span>` : begins ? `<span class="begins">${begins}</span>` : "";
  const subject = where === "title" ? markFound(passage) : title ? esc(title) : said;
  const name = item.meeting_stamp
    ? `<span class="mt-name"><span class="say">${subject}</span>${meetingTime(item)}</span>`
    : `<span class="say">${subject}</span>`;
  return `${name}<span class="app-n">${small}</span>${third}`;
}

// "with Priya, Ana and 2 more", as HTML: only once somebody has a name. ``found``: the name a
// search found, in three parts, which comes first.
function tookPart(voices, found = null) {
  const people = Object.values(voices || {});
  const names = [...new Set(people.map((one) => String(one?.name || "").trim()).filter(Boolean))];
  if (!names.length) return "";
  const looked = found?.join("");
  const first = names.includes(looked) ? [looked, ...names.filter((name) => name !== looked)] : names;
  const shown = first.slice(0, 3).map((name) => (name === looked ? markFound(found) : esc(name)));
  const more = names.length - shown.length + people.filter((one) => !one?.name).length;
  const said = more ? [...shown, `${fmt(more)} more`] : shown;
  return `with ${said.length > 1 ? `${said.slice(0, -1).join(", ")} and ${said.at(-1)}` : said[0]}`;
}

// The first line of a write-up that isn't a heading, without its marks.
function notesBegin(summary) {
  const line = String(summary || "").split("\n").map((one) => one.trim()).find((one) => one && !/^(#|\*\*[^*]+\*\*:?$|---)/.test(one));
  return compact(String(line || "").replace(/^([-*]|\d+\.)\s+(\[[ x]\]\s+)?/i, "").replace(/\*\*|__|`/g, ""));
}

// A paste can fail even when only part of the speech was captured or recognised. The saved
// words can be copied in either case, while missing speech keeps its warning and recording.
const deliveryFailed = (item) => item.status === "failed" && item.mode === "dictation" && Boolean(item.text?.trim()) && item.metadata?.delivery?.state === "failed";
const deliveryPartial = (item) => Boolean(item.metadata?.words_missing > 0 || item.metadata?.cut_short || (Array.isArray(item.metadata?.inputs_ended) && item.metadata.inputs_ended.length) || item.metadata?.audio_missing?.missing_seconds > 0 || (item.metadata?.recovery && typeof item.metadata.recovery === "object"));

function recoveryTitle(item) {
  if (deliveryFailed(item)) return "Not pasted";
  return ({
    empty_capture: "No audio captured",
    no_output: "No text returned",
    capture_error: "Recording interrupted",
    folder_gone: "Its folder went away while recording",
    interrupted: "Interrupted before it was written",
  })[item.metadata?.recovery?.reason] || "Not written";
}

const keptSound = (item) => (item.audio_path ? "Its sound is kept: listen to it, or try again." : "Its sound was not kept, so it can’t be tried again.");

function recoverySignal(item) {
  return ({ empty: "no audio frames", silent: "silent recording", quiet: "very quiet recording", present: "sound detected" })[item.metadata?.recovery?.signal] || "audio level unknown";
}

function recoveryGuidance(item) {
  const recovery = item.metadata?.recovery;
  if (!recovery) return "";
  let message = "";
  if (recovery.reason === "no_output" && recovery.raw_words > 0) {
    message = "Recognition returned words, but cleanup left no text. The original recording is available for review.";
  } else if (recovery.reason === "no_output") {
    message = ({
      present: "Sound was detected, but the model returned no text. Listen to what was recorded before you try again.",
      quiet: "The recording is very quiet. Listen before you try again, and check the selected microphone for future recordings.",
      silent: "The recording is silent. Listen to confirm, and check the selected microphone for future recordings.",
      unknown: "The model returned no text. Listen to what was recorded before you try again.",
    })[recovery.signal] || "The model returned no text. Listen to what was recorded before you try again.";
  } else if (recovery.reason === "folder_gone") {
    message = "What was said until then is on the disk that was taken out. Connect it, then try again.";
  } else if (recovery.reason === "capture_error") {
    message = "The recording stopped unexpectedly. Any saved audio may end before you finished speaking.";
  }
  return message ? `<p class="why">${esc(message)}</p>` : "";
}

function recoveryDetails(item) {
  const recovery = item.metadata?.recovery;
  const rows = [];
  if (item.metadata?.error) rows.push(`<p>${esc(item.metadata.error)}</p>`);
  if (recovery) {
    const seconds = [
      ["Saved audio", recovery.audio_seconds], ["Recording session", recovery.wall_seconds],
    ];
    for (const [label, value] of seconds) {
      if (Number.isFinite(value) && value >= 0) rows.push(`<p>${label} · ${esc(fmtSeconds(value))}</p>`);
    }
    for (const [label, value] of [["Peak", recovery.peak_dbfs], ["Average", recovery.rms_dbfs]]) {
      if (Number.isFinite(value)) rows.push(`<p>${label} · ${value.toFixed(1)} dBFS</p>`);
    }
    rows.push(`<p>Audio level · ${esc(recoverySignal(item))}. Sound level does not establish whether speech is present.</p>`);
  }
  return rows.length ? `<details class="why"><summary>${item.metadata?.error ? "Error details" : "Recording details"}</summary>${rows.join("")}</details>` : "";
}

function partialHistoryNote(item) {
  return item.metadata?.history_partial ? '<p class="why">Only part of this transcript could be recovered from damaged History. Check it before using it.</p>' : "";
}

function detailCard(item) {
  const failed = item.status === "failed";
  const titled = item.mode === "meeting" || item.mode === "note";
  const renaming = titled && S.titleEdit?.id === item.id;
  const head = renaming
    ? `<form class="askq title-form" data-form="title"><input class="field" name="title" data-input="title-text" maxlength="120" value="${esc(S.titleEdit.text)}" aria-label="Title" placeholder="${esc(appName({ ...item, metadata: {} }))}" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri">Save</button><button type="button" class="btn" data-action="title-cancel">Cancel</button></form>`
    : `<div class="dh">${itemIcon(item)}<b>${esc(appName(item))}${item.mode === "meeting" ? ` <button type="button" class="link" data-action="open-item" data-id="${item.id}">Open</button>` : titled ? ` <button type="button" class="link" data-action="title-edit">Rename</button>` : ""}</b><span>${esc(item.meeting_stamp || whenLong(item.created_at))}</span>${pinButton(item)}</div>`;
  const card = (html) => `<div class="it-card"><div class="det" tabindex="-1" data-focus="det">${head}${partialHistoryNote(item)}${html}</div>${itemBar(item)}</div>`;
  const discarded = item.status === "cancelled" ? `${S.hist.filter === DISCARDED ? "" : '<p class="why">Discarded: it no longer counts in your stats, and Ask and AI assistants leave it out. Restore brings it back.</p>'}${deleteCard(item)}` : "";
  const busy = S.busy.has(item.id);
  if (S.editing) {
    return card(`<textarea class="field" data-input="draft" aria-label="Transcript text">${esc(draftOf(item) ?? item.text)}</textarea>`);
  }
  if (deliveryFailed(item)) {
    const partial = deliveryPartial(item);
    return card(`<p class="why">The saved words weren’t confirmed in the other app. Copy them, then paste where you want.</p>${partial ? '<p class="why">This transcript may be incomplete.</p>' : ""}${recoveryGuidance(item)}${missingNote(item)}${inputsEnded(item)}${audioMissing(item)}${recoveryDetails(item)}<div class="txt">${esc(item.text)}</div>${replaceCard(item, "retry")}${discarded}${player(item)}${partial ? otherModelRow(item, busy) : ""}`);
  }
  if (failed) {
    return card(`<div class="txt">${esc(recoveryTitle(item))}.</div>
      ${recoveryGuidance(item)}
      <p class="why">${keptSound(item)}</p>
      ${recoveryDetails(item)}
      ${item.text ? `<div class="sect">Partial transcript</div><div class="txt">${esc(item.text)}</div><p class="why">This transcript may be incomplete.</p>` : ""}
      ${replaceCard(item, "retry")}${inputsEnded(item)}${audioMissing(item)}${discarded}${player(item)}${otherModelRow(item, busy)}`);
  }
  // Imported dictations: the other app's own formatting, not Talkies' dictionary, made the changes.
  // A rewrite by app changes far more than the dictionary does: no word-by-word comparison.
  const diff = item.raw_text && !item.metadata?.source && !rewritten(item) && !item.metadata?.spoken_edit ? fixesIn(item) : null;
  const body = diff && diff.pairs.length ? diff.html + esc(item.said ? item.text.slice(item.said.length) : "") : esc(item.text);
  let note = "";
  // The names of the project are listed by themselves (projectNote), with a way to refuse each.
  const names = projectWords(item);
  const words = diff ? diff.pairs.filter(([wrote]) => !names.some((pair) => wrote.includes(pair[1]))) : [];
  if (words.length) {
    const [wrote, heard] = words[0];
    const more = words.length > 1 ? `, and ${words.length - 1} more` : "";
    note = `<p class="why">${item.edited ? "You changed it to" : "Talkies wrote"} <b>${esc(wrote.replace(/[.,;:!?]+$/, ""))}</b> where it heard “${esc(heard.replace(/[.,;:!?]+$/, ""))}”${more}${item.edited ? "." : ", from your dictionary."}</p>`;
  }
  const long = item.mode === "meeting" || item.mode === "note";
  // Written up from a transcript corrected since: said here as in the Markdown note.
  // A private or discarded one is written up on this computer or not at all.
  const kept = Boolean(item.metadata?.private) || item.status === "cancelled";
  const rewrite = S.notesModel && !(S.notesModel.cloud && kept)
    ? ` · <button type="button" class="link" data-action="write-up" data-with="local" data-id="${item.id}"${S.writing.includes(item.id) ? " disabled" : ""}>Rewrite</button>`
    : "";
  const stale = item.summary_stale ? `<p class="why stale">${OUT_OF_DATE}${rewrite}</p>` : "";
  const summary = long && item.metadata?.summary
    ? `<div class="sect">Notes</div>${stale}${proofSummary(item)}<p class="why">Written up by ${esc(item.metadata.summary_model || "a local model")}${templateLabel(item.metadata.summary_template) ? ` with the ${esc(templateLabel(item.metadata.summary_template))} template` : ""}. <button type="button" class="link" data-action="copy-notes">Copy notes</button></p>`
    : "";
  const mine = long && String(item.metadata?.notes || "").trim()
    ? `<div class="sect">My notes</div><div class="summary">${typedNotes(item, markdown)}</div>`
    : "";
  if (item.metadata?.transform) note += rewriteNote(item, busy);
  note += modeNote(item);
  if (item.metadata?.spoken_edit) note += spokenEditNote(item, busy);
  note += earlierNote(item, busy);
  if (item.mode === "command" && item.metadata?.instruction) {
    note = `<p class="why">You said <b>“${esc(item.metadata.instruction)}”</b>${item.metadata.selection_chars ? ` to ${fmt(item.metadata.selection_chars)} selected characters` : ""}, and ${esc(item.metadata.model || "the local model")} wrote this.${item.metadata.guard ? ` It wasn’t pasted: ${heldReason(item.metadata.guard)}.` : uncheckedNote({ guessed: item.metadata.guessed, name: item.metadata.transform_name })}</p>`;
  }
  note += missingNote(item);
  // A meeting as said, line by line and by speaker, until the user writes its text anew (fixed_lines.py).
  const segments = item.mode === "meeting" && !item.text_only ? item.metadata?.segments || [] : [];
  const at = S.at?.id === item.id ? S.at : null;
  const shape = shapeShown(item);
  const text = shape
    ? shapeCard(item, shape)
    : segments.length
    ? `<div class="lines">${transcriptLines(segments, item.metadata?.voices, { at: at?.kind === "said" ? at : null, play: Boolean(item.audio_path) })}</div>`
    : `<div class="txt lit-in" data-said="${item.id}">${(at?.kind === "text" ? markQuote(item.text, at.quote) : body) || '<span class="dim">No speech</span>'}</div>`;
  if (segments.length) note = voicesNote(item) + speakersCard(item);
  if (shape) note = ""; // how what was said was made: it isn't shown
  const above = shape ? "" : `${summary}${mine}${summary || mine ? '<div class="sect">Transcript</div>' : ""}`;
  return card(`${shapesRow(item)}${fileNote(item)}${shape ? "" : lookUsed(item)}${above}${text}${shape ? "" : draftNote(item) + detailsLine(item) + lookLine(item)}${segments.length ? "" : pausesNote(item)}${inputsEnded(item)}${audioMissing(item)}${discarded}${callParts(item)}${note}${projectNote(item)}${learnedCard(item)}
    ${player(item)}${factsLine(item)}${item.metadata?.model_notice ? `<p class="why">${esc(item.metadata.model_notice)}.</p>` : ""}${compareCard(item)}${shadowCard(item)}
    ${long ? sendShown(item) : ""}
    ${long ? goFurther(item, kept) : ""}`);
}

// "10 words, 143 a minute, 4 s, Parakeet v3": what there is to know of how it was made.
function factsLine(item) {
  const seconds = item.duration_seconds;
  const pace = seconds && item.words ? Math.round((item.words / seconds) * 60) : 0;
  const model = item.metadata?.model || S.service?.model || S.settings?.model || "";
  const facts = [
    `${fmt(item.words)} ${plural(item.words, "word")}`,
    pace && pace < 400 ? `${pace} a minute` : "",
    seconds ? fmtSeconds(seconds) : "",
    model ? `<span title="${esc(model)}">${esc(modelName(model))}</span>` : "",
    item.folder ? `in ${esc(item.folder)}` : "",
    item.metadata?.private ? "private" : "",
  ];
  return `<p class="facts">${facts.filter(Boolean).map((fact) => `<span>${fact}</span>`).join(", ")}</p>`;
}

// A call that began just after another in the same app: Talkies joins the two by itself when
// something says they are one call (the same Meet room, the same event). Else only the user knows.
function callParts(item) {
  const follows = item.metadata?.follows;
  if (!follows?.id || item.status !== "saved") return "";
  const away = Math.max(1, Math.round((Date.parse(follows.began) - Date.parse(follows.ended)) / 1000));
  const gap = away < 90 ? `${away} ${plural(away, "second")}` : `${Math.round(away / 60)} minutes`;
  if (follows.same) return `<p class="why">The same call as the meeting before, ${gap} later. Talkies joins the two in a moment.</p>`;
  return `<div class="why call-parts">This call began ${gap} after the one before it ended. If it was the same call, make them one meeting. <button type="button" class="link" data-action="join-parts" data-id="${item.id}" data-first="${follows.id}"${S.busy.has(item.id) ? " disabled" : ""}>Join them</button></div>`;
}

// An input that ended while it recorded (a microphone unplugged mid-call), and what went on.
function inputsEnded(item) {
  const ended = item.metadata?.inputs_ended;
  if (!Array.isArray(ended) || !ended.length) return "";
  const meeting = item.mode === "meeting";
  const gone = new Set(ended.map((e) => e?.input));
  return ended.map((e) => {
    const at = timeLabel(e?.at);
    const when = at ? ` at ${at}` : "";
    if (e?.input === "call") {
      return `<p class="why">The other side of the call stopped recording${esc(when)}${gone.has("microphone") ? "." : "; your microphone kept recording."}</p>`;
    }
    return `<p class="why">Your microphone stopped${esc(when)}${meeting && !gone.has("call") ? "; the call kept recording." : "."}</p>`;
  }).join("");
}

// A dictation in which enough speech gave no words to say so (second_try.py, WORTH_SAYING), until
// the user edits its text. Transcribe again is below, with the recording (againRow).
function missingNote(item) {
  const seconds = item.metadata?.words_missing;
  if (item.mode !== "dictation" || item.edited) return "";
  if (!(seconds > 0)) return item.metadata?.cut_short ? '<p class="why">The recording stopped before it finished, so some words may be missing.</p>' : "";
  const about = seconds < 1.5 ? "About a second" : `About ${Math.round(seconds)} seconds`;
  const held = item.metadata.send_held ? " That is why Return was not pressed after “press enter”." : "";
  const why = `${about} of speech gave no words, so some may be missing.${held}`;
  return `<p class="why">${why}${item.audio_path ? "" : " There is no recording to transcribe again."}</p>`;
}

// Sound that never reached the file (shortfall.py): the words are those of the rest.
function audioMissing(item) {
  const m = item.metadata?.audio_missing;
  if (!m || !(m.missing_seconds > 0)) return "";
  return `<p class="why">About ${esc(fmtSeconds(m.missing_seconds))} of this recording’s ${esc(fmtSeconds(m.recorded_seconds))} was never captured, so some words may be missing.</p>`;
}

// The words that differ from what was heard. ``said``: the text without what was copied while
// talking, whose numbers in the sentence are no corrections either (while_talking.py).
function fixesIn(item) {
  if (item.metadata?.cues) return null; // under headings, in the list's order: other words than were heard
  const diff = wordDiff(item.raw_text, item.said || item.text);
  if (!diff || !item.said) return diff;
  const numbers = String.raw`(?:\[\d\][^\s<]*\s?)+`;
  return {
    ...diff,
    html: diff.html.replace(new RegExp(`<mark class="fix">(${numbers})</mark>`, "g"), "$1"),
    pairs: diff.pairs.filter(([wrote]) => !new RegExp(`^${numbers}$`).test(wrote)),
  };
}

// A dictation the local model rewrote for its app (not one pasted as spoken, or put back).
function rewritten(item) {
  const t = item.metadata?.transform;
  return Boolean(t && !t.fallback && !t.undone);
}

function rewriteNote(item, busy) {
  const t = item.metadata.transform;
  const app = esc(t.app || appName(item));
  const cloud = editor(S.settings || {});
  // A private one goes to no company (daemon.py refuses it), and to a model on this computer as ever.
  const again = cloud && item.metadata.private ? "" : `<button type="button" class="btn" data-action="xform-retry"${busy ? " disabled" : ""}${cloud ? ` title="Sends what you said to ${esc(cloud.company || cloud.name)}"` : ""}>Rewrite again${cloud ? ` with ${esc(cloud.name)}` : ""}</button>`;
  let what;
  let buttons = again;
  if (t.fallback && t.guard) return heldCard(item, busy, again);
  if (t.fallback) {
    what = `${item.metadata.retried ? "Not rewritten" : "Pasted as spoken"}: ${esc(t.fallback.charAt(0).toLowerCase() + t.fallback.slice(1))}.`;
  } else if (t.undone) {
    what = `${t.kind === "polish" ? "Polished" : t.name ? `Rewritten by ${esc(t.name)}` : `Rewritten for ${app}`}, then put back as you said it.`;
  } else {
    const how = t.kind === "polish" ? "polished this" : t.name ? `applied ${esc(t.name)} to this` : `rewrote this for ${app}`;
    what = `${esc(t.model || "The local model")} ${how}. You said “${esc(t.original)}”.${uncheckedNote(t)}`;
    buttons = `<button type="button" class="btn" data-action="xform-undo"${busy ? " disabled" : ""}>Use what you said</button>${again}`;
  }
  return `<p class="why">${what}</p><div class="acts" style="margin:0 0 12px">${buttons}</div>`;
}

// Why the edit check held a version back, as part of a sentence.
function heldReason(guard) {
  const reason = String(guard?.reason || "the edit didn’t hold up");
  return esc(reason.charAt(0).toLowerCase() + reason.slice(1));
}

// The model's version was held back (edit_guard.py) and the words as spoken were pasted: both are
// here, the words it added underlined and those it lost struck through, to use anyway.
function heldCard(item, busy, again) {
  const t = item.metadata.transform;
  const version = typeof t.proposed === "string" ? t.proposed : "";
  if (!version) return `<p class="why">Kept your words: ${heldReason(t.guard)}.</p><div class="acts" style="margin:0 0 12px">${again}</div>`;
  const diff = wordDiff(t.original || "", version, { removed: true });
  return `<div class="side-note"><p class="note"><b>Kept your words</b>: ${heldReason(t.guard)}. ${esc(t.model || "The local model")} wrote:</p>
    <div class="txt" style="margin:0">${diff ? diff.html : esc(version)}</div>
    <div class="acts" style="margin:0"><button type="button" class="btn" data-action="xform-use"${busy ? " disabled" : ""}>Use this version</button>${again}</div></div>`;
}

// Edited by voice after it was pasted ("change Tuesday to Wednesday"): what was said, and the
// text as first pasted, to put back here.
function spokenEditNote(item, busy) {
  const e = item.metadata.spoken_edit;
  const said = (e.edits || []).map((command) => `“${esc(command)}”`).join(", then ");
  if (e.undone) return `<p class="why">Edited by voice (${said}), then put back as you said it here.</p>`;
  const what = e.deleted
    ? `Deleted by voice (${said}).${item.status === "cancelled" && hasCommand() ? " <code>talkies undo</code> pastes it again." : ""}`
    : `Edited by voice: ${said}. You said “${esc(e.original)}”.`;
  const undo = !e.deleted && e.original !== item.text ? `<div class="acts" style="margin:0 0 12px"><button type="button" class="btn" data-action="edit-undo"${busy ? " disabled" : ""}>Use what you said</button></div>` : "";
  return `<p class="why">${what}</p>${undo}`;
}

/* Shadow cleanup (shadow.py): a second editor's version of a pasted dictation, written in the
   background to compare with what was pasted. Nothing here changes the dictation. */
function shadowOf(item) {
  const s = item.metadata?.shadow;
  return item.mode === "dictation" && s && typeof s === "object" ? s : null;
}

// A version that isn't what was pasted (not one that failed, or was cut short).
function shadowDiffers(item) {
  const s = shadowOf(item);
  return Boolean(s && !s.error && typeof s.text === "string" && s.same === false);
}

function shadowCard(item) {
  const s = shadowOf(item);
  if (!s) return "";
  const who = `<b>Shadow${s.model ? ` (${esc(s.model)})` : ""}</b>`;
  if (s.error || typeof s.text !== "string") {
    const error = String(s.error || "no answer");
    const why = error === "truncated" ? "its answer ran too long, so it wasn’t kept" : esc(error.charAt(0).toLowerCase() + error.slice(1));
    return `<p class="why">${who}: no version, ${why}.</p>`;
  }
  if (s.same) return `<p class="why">${who}: same as pasted.</p>`;
  // Words only added or only left out count too, as when comparing speech models.
  const diff = wordDiff(item.text || "", s.text, { removed: true });
  const held = s.guard ? `: Talkies would have kept your words, because ${heldReason(s.guard)}.` : "";
  return `<div class="side-note"><p class="note">${who}${held}</p><div class="txt" style="margin:0">${diff ? diff.html : esc(s.text)}</div><button type="button" class="btn" data-action="copy-shadow">${svg("copy")}Copy</button></div>`;
}

// A recording that wasn't written: a model that hears differently may get it.
function otherModelRow(item, busy) {
  if (!item.audio_path || item.status === "cancelled") return "";
  if (!S.models) {
    void loadModels(); // drawn again once they are known
    return "";
  }
  const bare = (name) => String(name || "").replace(/^whisper:/, "");
  const others = (S.models.installed || []).filter((name) => bare(name) !== bare(S.models.current));
  if (!others.length) {
    return `<p class="why">Another speech model may hear it: <button type="button" class="link" data-page-link="settings" data-setting="model">choose one in ${pageLabel("settings")}</button>, then try again.</p>`;
  }
  const options = others.map((name) => `<option value="${esc(name)}">${esc(modelName(name))}</option>`).join("");
  return `<div class="acts other-m"><label class="again-in">Or with <select class="field sel" data-input="other-model" aria-label="Another speech model">${options}</select></label><button type="button" class="btn" data-action="retry-other"${busy ? " disabled" : ""}>Try with it</button></div>`;
}

let modelsAsked = false;
async function loadModels() {
  if (S.models || modelsAsked) return;
  modelsAsked = true;
  try {
    S.models = await getJson("/api/models");
  } catch {
    S.models = { current: "", installed: [] };
  }
  modelsAsked = false;
  if (showsItem()) updateHistory();
}

/* Run the recording through another installed model, beside what was written */
function compareCard(item) {
  const c = S.compare;
  if (!c || c.id !== item.id) return "";
  // Any installed model but the one that transcribed it ("whisper:small.en" is "small.en").
  const bare = (m) => String(m || "").replace(/^whisper:/, "");
  const current = bare(item.metadata?.model || S.models?.current);
  const options = (S.models?.installed || []).filter((m) => bare(m) !== current);
  if (!S.models) return `<div class="side-note"><p class="note">Finding your models…</p></div>`;
  if (!options.length) {
    return `<div class="side-note"><p class="note">No other speech model is installed. Add one with <code>talkies download-model small.en</code>${commandFirst()}.</p><button type="button" class="btn" data-action="compare-close">Close</button></div>`;
  }
  const select = `<select class="field sel" data-input="compare-model" aria-label="Model to compare with">${options
    .map((m) => `<option value="${esc(m)}"${m === c.model ? " selected" : ""}>${esc(m)}</option>`)
    .join("")}</select>`;
  let result = "";
  if (c.error) result = `<p class="note">${esc(c.error)}</p>`;
  else if (c.text !== undefined && c.text !== null) {
    // Words only added or only left out count too: "Do not approve" against "Approve".
    const diff = c.text ? wordDiff(item.text || "", c.text, { removed: true }) : null;
    const same = diff && !diff.changed;
    result = `<p class="note">${esc(c.model)} took ${c.seconds.toFixed(1)} s${c.loaded ? ", with loading" : ""}${same ? ", and heard the same words" : ""}.</p>
      <div class="txt" style="margin:0">${c.text ? (diff ? diff.html : esc(c.text)) : '<span class="dim">No speech</span>'}</div>
      ${c.text && !same ? '<button type="button" class="btn pri" data-action="compare-use">Use this version</button>' : ""}${replaceCard(item, "compare-use")}`;
  }
  return `<div class="side-note"><p class="note">Transcribe this recording with another model, to compare. Nothing changes unless you choose it.</p>
    <div class="acts">${select}<button type="button" class="btn pri" data-action="compare-run"${c.busy ? " disabled" : ""}>${c.busy ? "Transcribing…" : "Transcribe"}</button><button type="button" class="btn" data-action="compare-close">Close</button></div>${result}</div>`;
}

async function runCompare(item) {
  const select = nodes.page.querySelector('[data-input="compare-model"]');
  const model = select ? select.value : S.compare.model;
  S.compare = { id: item.id, model, busy: true };
  updateHistory();
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/compare`, "POST", { model });
    S.compare = { id: item.id, model, busy: false, text: response.text, seconds: response.seconds, loaded: response.loaded };
  } catch (error) {
    S.compare = { id: item.id, model, busy: false, error: error.message };
  }
  updateHistory();
}

// A fix made where a dictation was pasted suggests the same entries (field_watch.py).
// Loaded again whenever the service's revision changes; a failed load keeps the last list and
// is tried again with the next status.
async function loadAppLearned(revision) {
  S.appLearnedLoading = true;
  try {
    const response = await getJson("/api/learned");
    S.appLearned = response.suggestions || [];
    S.appLearnedRefused = response.refused || 0;
    S.appLearnedRevision = revision;
  } catch {
    /* busy: the next status tries again */
  } finally {
    S.appLearnedLoading = false;
  }
  if (S.page === "dictionary") updateDictionary();
  if (showsItem()) updateHistory();
}

function suggestionText(pair) {
  return pair.heard === pair.written
    ? `Always spell it <b>${esc(pair.written)}</b>`
    : `When it hears “${esc(pair.heard)}”, write <b>${esc(pair.written)}</b>`;
}

// Where a corrected word may go: the lists of the mode it was dictated in first, so that a client's
// name isn't written into everybody else's dictations. Without any, the user's own dictionary.
const learnLists = (pair) => pair.lists || [""];

function learnAdd(pair, action, index) {
  const lists = learnLists(pair);
  const own = lists.length === 1 && !lists[0];
  return lists
    .map((name, n) => `<button type="button" class="btn${n ? "" : " pri"}" data-action="${action}" data-index="${index}" data-list="${esc(name)}">${own ? "Add" : name ? `Add to ${esc(name)}` : "Add to your dictionary"}</button>`)
    .join("");
}

// The question over the words offered: it names the dictionary when they all go to the same one.
function learnQuestion(pairs) {
  const lists = [...new Set(pairs.map((pair) => JSON.stringify(learnLists(pair))))].map((one) => JSON.parse(one));
  if (lists.length > 1 || lists[0].length > 1) return "Add to a dictionary, so it’s right next time?";
  return `Add to ${lists[0][0] ? esc(lists[0][0]) : "your dictionary"}, so it’s right next time?`;
}

const learnRow = (pair) => `learn-row${learnLists(pair).length > 1 ? " many" : ""}`;

// The suggestions from fixes made in apps (all of them, or one dictation's): Add, Not now (asked
// again when the same fix is made again) and Don't suggest again.
function appLearnedCard(transcriptId = null) {
  const shown = S.appLearned.map((pair, i) => [pair, i]).filter(([pair]) => transcriptId === null || pair.transcript_id === transcriptId);
  if (!shown.length) return "";
  const rows = shown
    .map(([pair, i]) => `<div class="${learnRow(pair)}"><span>${suggestionText(pair)}${pair.app ? `<span class="s">You fixed it in ${esc(pair.app)}</span>` : ""}</span><span class="acts" style="margin:0">${learnAdd(pair, "app-learn-add", i)}<button type="button" class="btn" data-action="app-learn-dismiss" data-index="${i}">Not now</button><button type="button" class="link" data-action="app-learn-never" data-index="${i}">Don’t suggest again</button></span></div>`)
    .join("");
  return `<div class="side-note"><p class="note">You fixed ${shown.length === 1 ? "a word" : "words"} where you dictated. ${learnQuestion(shown.map(([pair]) => pair))}</p>${rows}</div>`;
}

// On the Dictionary page, for a change of mind.
function appRefusedNote() {
  const count = S.appLearnedRefused;
  return count ? `<div class="side-note"><p class="note">You asked not to be offered ${fmt(count)} ${count === 1 ? "fix" : "fixes"} again. <button type="button" class="link" data-action="app-learn-again">Offer ${count === 1 ? "it" : "them"} again</button></p></div>` : "";
}

async function offerAppLearnedAgain() {
  try {
    const response = await sendJson("/api/learned/dismiss", "POST", { again: true });
    S.appLearned = response.suggestions || [];
    S.appLearnedRefused = response.refused || 0;
    showToast("Talkies will ask when you make the same fix again");
  } catch (error) {
    showToast(error.message, "error");
  }
  if (S.page === "dictionary") updateDictionary();
}

async function answerAppLearned(index, add, list = "", never = false) {
  const pair = S.appLearned[index];
  if (!pair) return;
  if (add && !(await updateReplacement(pair.heard, pair.written, list))) return;
  try {
    const response = await sendJson("/api/learned/dismiss", "POST", { heard: pair.heard, written: pair.written, lists: learnLists(pair), ...(never ? { never } : {}) });
    S.appLearned = response.suggestions || [];
    S.appLearnedRefused = response.refused || 0;
  } catch (error) {
    if (never) return showToast(error.message, "error"); // not said to be kept when it isn't
    S.appLearned = S.appLearned.filter((p) => p !== pair);
  }
  if (S.page === "dictionary") updateDictionary();
  if (showsItem()) updateHistory();
}

function learnedCard(item) {
  const fromApps = appLearnedCard(item.id);
  if (!S.learned || S.learned.id !== item.id || !S.learned.pairs.length) return fromApps;
  const rows = S.learned.pairs
    .map((p, i) => {
      const what = p.heard === p.written
        ? `Always spell it <b>${esc(p.written)}</b>`
        : `When it hears “${esc(p.heard)}”, write <b>${esc(p.written)}</b>`;
      return `<div class="${learnRow(p)}"><span>${what}</span><span class="acts" style="margin:0">${learnAdd(p, "learn-add", i)}</span></div>`;
    })
    .join("");
  return `<div class="side-note"><p class="note">${learnQuestion(S.learned.pairs)}</p>${rows}<button type="button" class="btn" data-action="learn-dismiss">Not now</button></div>${fromApps}`;
}

// Delete permanently, asked once more: Discard can be undone, this can't.
function deleteCard(item) {
  if (S.deleting !== item.id) return "";
  const what = [item.audio_path ? "its recording" : "", item.note_path ? "its Markdown note" : "", "anything else Talkies keeps with it"].filter(Boolean);
  const files = `${what.slice(0, -1).join(", ")}${what.length > 1 ? " and " : ""}${what[what.length - 1]}`;
  return `<div class="side-note" role="alertdialog" aria-label="Delete permanently"><p class="note"><b>Delete permanently?</b> This deletes it from History, with ${files}. It can’t be undone or restored.</p><div class="acts" style="margin:0"><button type="button" class="btn del" data-action="delete-confirm"${S.busy.has(item.id) ? " disabled" : ""}>Delete permanently</button><button type="button" class="btn" data-action="delete-cancel">Cancel</button></div></div>`;
}

function player(item) {
  if (!item.audio_path) return "";
  if (longOne(item)) return listenPlayer(item);
  const peaks = S.peaks.get(item.id);
  const bars = (peaks || Array.from({ length: 56 }, () => 0.18))
    .map((v) => `<i style="height:${Math.max(8, Math.round(v * 100))}%"></i>`)
    .join("");
  const playing = S.playing === item.id;
  const length = item.duration_seconds ? fmtDur(item.duration_seconds) : "";
  return `<div class="player wave" data-wave="${item.id}"><button type="button" class="play" data-action="play" aria-label="${playing ? "Pause" : "Play"}">${svg(playing ? "pause" : "play")}</button><span class="w" data-action="seek" role="slider" tabindex="0" aria-label="Place in the recording" aria-valuemin="0" aria-valuemax="${Math.round(item.duration_seconds || 0)}" aria-valuenow="0" aria-valuetext="${esc(placeInWords(0, item.duration_seconds))}">${bars}</span><span class="time" data-time>${length ? `0:00 of ${length}` : ""}</span></div>`;
}
