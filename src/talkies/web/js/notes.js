"use strict";

/* Voice notes: the notes alone, listed and read as in History (history.js), with the button that
   records one over them. */

// Over the list: the button, or the note being recorded.
function noteTop() {
  const service = S.service || {};
  const recording = service.state === "recording" && service.mode === "note";
  const saving = !recording && (S.noteAction === "stop" || (service.busy && S.noteRecording));
  if (recording) {
    const paused = Boolean(service.paused);
    return `<div class="nt-top rec"><span class="clock">${recordingDot(paused)}<span data-region="note-clock">${fmtDur(noteElapsed())}</span></span>${pauseButton(paused)}<button type="button" class="btn pri" data-action="note-stop">Stop and save</button><p class="note" role="status">${paused ? "Paused. Nothing is recorded until you resume." : "Recording a voice note. Stop to save it here."}</p></div>`;
  }
  // Something else records (a dictation, a meeting): one recording at a time.
  const off = saving || service.state === "recording" || S.offline || S.noteAction;
  const keys = noteKeys();
  const how = saving ? "Saving your voice note." : keys ? `or <span class="keys">${caps(keys, !mac())}</span> in any app` : "or from the Talkies menu bar";
  return `<div class="nt-top"><button type="button" class="btn pri" data-action="note-start"${off ? " disabled" : ""}>${saving ? "Saving…" : "Record a voice note"}</button>${how ? `<p class="note"${saving ? ' role="status"' : ""}>${how}</p>` : ""}</div>`;
}

function noteFoot() {
  const folder = S.hist.items.find((n) => n.note_path)?.note_path?.replace(/\/[^/]+$/, "");
  const said = [
    "A voice note is kept here, never pasted into the app in front.",
    folder ? `Saved as Markdown in ${esc(tidyPath(folder))}.` : "",
    noteKeys() && !mac() ? "In a terminal, <code>talkies note</code> starts one too." : "",
  ];
  return `<p class="note nt-foot">${said.filter(Boolean).join(" ")}</p>`;
}

// Its title, then how it begins; without one, how it begins. When it was and how long, beside.
// ``html``: its words, or those a search found; ``line``: where else the search found something.
function noteRow(item, { html, line, when, stop }) {
  const meta = item.metadata || {};
  const failed = item.status === "failed";
  const { where, passage } = item.found || {};
  const title = String(meta.title || "").trim();
  const said = line || html;
  const facts = [title && failed ? recoveryTitle(item) : "", failed && item.audio_path ? "sound kept" : "", item.folder ? `in ${item.folder}` : "", meta.private ? "private" : "", meta.summary ? "notes written" : ""].filter(Boolean).join(", ");
  const words = title
    ? `<span class="say">${where === "title" ? markFound(passage) : esc(title)}</span>${failed ? "" : `<span class="begins found">${said}</span>`}`
    : `<span class="say untitled">${html}</span>${line ? `<span class="begins found">${line}</span>` : ""}`;
  const length = item.duration_seconds ? `<span class="len">${fmtSeconds(item.duration_seconds)}</span>` : "";
  return `<button type="button" class="row it nt${where ? " hit" : ""}${failed || item.status === "cancelled" ? " dim" : ""}" data-action="select" data-id="${item.id}" draggable="true" role="option" aria-selected="${S.multi.size ? S.multi.has(item.id) : item.id === S.sel}" tabindex="${stop ? 0 : -1}"><span>${words}${facts ? `<span class="app-n">${esc(facts.charAt(0).toUpperCase() + facts.slice(1))}</span>` : ""}</span><span class="tm">${esc(when)}${length}</span></button>`;
}

// Under the page's name: all there are, also while a search shows a few. With more to load, how
// many that is isn't known.
let notesKnown = "";
function notesCount() {
  if (S.hist.query) return notesKnown;
  const { length } = keptAndGone(S.hist.items).kept;
  notesKnown = length ? `${fmt(length)}${S.hist.hasMore ? "+" : ""} ${plural(length, "note")}` : "";
  return notesKnown;
}

// Discarded, a note goes under the rest: the one after it is shown, with the keyboard on it.
function passOver(id) {
  if (S.sel !== id) return;
  const at = S.hist.items.findIndex((item) => item.id === id);
  const kept = (item) => item.status !== "cancelled";
  const next = S.hist.items.slice(at + 1).find(kept) || S.hist.items.slice(0, at).findLast(kept);
  S.sel = S.anchor = next?.id ?? null;
  S.reading = false; // narrow: back at the list, not at another one's page
  S.landing = S.sel;
  renderHeader();
}

/* What a note can become with somebody's help. A thought of a few seconds seldom needs notes written
   up or a chat about it: they are behind one line, until they are asked for. */

const SHORT = 60; // seconds

function goFurther(item, kept) {
  const seconds = item.duration_seconds ?? (item.words || 0) / 2.5;
  const quiet = item.mode === "note" && seconds < SHORT && !item.metadata?.summary && !S.writing.includes(item.id);
  const writes = !kept || localNotes() || (nobodyAnswers() && item.status !== "cancelled");
  const chats = item.status !== "cancelled" && Boolean(item.text);
  if (!writes && !chats) return "";
  const open = !quiet || S.further === item.id;
  const line = quiet
    ? `<p class="further"><button type="button" class="link" data-action="further" data-focus="further" aria-expanded="${open}">${[writes ? "Write it up" : "", chats ? "chat about it" : ""].filter(Boolean).join(" or ").replace(/^c/, "C")}${svg("down")}</button></p>`
    : "";
  return `${line}${open && writes ? writeUpRow(item.id, { privateOnly: kept }) : ""}${open && chats ? chatPanel({ transcript_id: item.id }) : ""}`;
}

// The keys that start a voice note and save it: the talk key and N on a Mac (behavior.note_key,
// "" turns them off), the desktop shortcut that talkies install sets up on Linux.
function noteKeys() {
  if (!mac()) return ["Ctrl", "Super", "N"];
  const key = S.hotkey?.note_key ?? S.service?.note_key ?? "n";
  if (!key) return null;
  const binding = S.hotkey?.binding || S.service?.hold_key || "Fn";
  return [...binding.split("+"), key];
}

function noteElapsed() {
  const service = S.service || {};
  if (service.paused) return service.recorded || 0;
  const started = Date.parse(service.started_at || "");
  return Number.isNaN(started) ? 0 : (Date.now() - started) / 1000 - (service.away || 0);
}

// The recording note's clock counts every second, between the health checks.
function paintNoteClock() {
  const clock = region("note-clock");
  if (clock) clock.textContent = fmtDur(noteElapsed());
}

// Record a voice note and Stop and save. Stopping waits for the transcript, so the saved note is
// at the top of the list, and shown, when the button comes back.
async function noteCommand(path) {
  const before = new Set(S.lists.notes.items.map((item) => item.id));
  S.noteAction = path;
  updatePage();
  try {
    await sendJson(`/api/note/${path}`, "POST", {});
    if (path === "stop") showToast("Note saved");
  } catch (error) {
    showToast(error.message, "error");
  }
  S.noteAction = "";
  await loadHealth();
  if (path === "stop") {
    await loadStats();
    staleLists();
    if (S.page === "notes") await showNewest(before);
  }
  if (S.page === "notes") {
    updatePage();
    renderHeader();
  }
}

// ``before``: the notes there were.
async function showNewest(before) {
  await loadHistory({ reset: true });
  S.hist.stale = false;
  const [first] = inSight();
  if (!first || before.has(first.id) || S.editing || S.multi.size) return; // none came, or they are at work on another
  S.sel = S.anchor = S.landing = first.id;
}

// Items under a header per day, each day its own group, as in History.
// What was thrown away is out of the way: folded under the rest until it is restored, or deleted.
function dayGroups(items, row) {
  const { kept, gone } = keptAndGone(items);
  return byDays(kept, row) + foldedAway(gone, row);
}

const keptAndGone = (items) => ({ kept: items.filter((item) => item.status !== "cancelled"), gone: items.filter((item) => item.status === "cancelled") });

// ``all``: these are all there are, so their number is said.
function foldedAway(gone, row, { all = true, role = "" } = {}) {
  if (!gone.length) return "";
  return `<details class="thrown"${S.thrownOpen ? " open" : ""}><summary data-action="thrown">Discarded${all ? `, ${fmt(gone.length)}` : ""}</summary><div class="grp"${role}>${gone.map(row).join("")}</div></details>`;
}

function byDays(items, row) {
  const groups = [];
  for (const item of items) {
    const label = item.meeting_day && item.meeting_today
      ? dayLabel(parseDay(item.meeting_day), parseDay(item.meeting_today))
      : dayLabel(item.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(item);
  }
  return groups.map(([label, list]) => `<div class="day">${esc(label)}</div><div class="grp">${list.map(row).join("")}</div>`).join("");
}
