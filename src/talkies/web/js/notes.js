"use strict";

/* Voice notes */

function notesPage() {
  if (!S.notes) return '<p class="empty">Loading…</p>';
  const folder = S.notes.find((n) => n.note_path)?.note_path?.replace(/\/[^/]+$/, "");
  const keys = noteKeys();
  const how = keys
    ? `Press <span class="keys">${caps(keys, !mac())}</span> anywhere to start one, and again to save it.${
        mac() ? "" : " In a terminal, <code>talkies note</code> does the same."
      }`
    : "Record one here or from the Talkies menu bar.";
  const foot = `<p class="note">${folder ? `Saved as Markdown in ${esc(tidyPath(folder))}. ` : ""}${how}</p>`;
  const service = S.service || {};
  const recording = service.state === "recording" && service.mode === "note";
  const saving = !recording && (S.noteAction === "stop" || (service.busy && S.noteRecording));
  // Something else records (a dictation, a meeting): one recording at a time.
  const other = service.state === "recording" && !recording;
  const lead = recording
    ? service.paused ? "Paused. Nothing is recorded until you resume." : "Recording a voice note. Stop to save it here."
    : saving
      ? "Saving your voice note."
      : `${S.notes.length ? "" : "No voice notes yet. "}A voice note is kept here, never pasted into the app in front.`;
  const acts = recording
    ? `<span class="clock">${recordingDot(service.paused)}<span data-region="note-clock">${fmtDur(noteElapsed())}</span></span>${pauseButton(Boolean(service.paused))}<button type="button" class="btn pri" data-action="note-stop">Stop and save</button>`
    : `<button type="button" class="btn pri" data-action="note-start"${saving || other || S.offline || S.noteAction ? " disabled" : ""}>${saving ? "Saving…" : "Record a voice note"}</button>`;
  const head = `<div class="head"><p class="lead">${esc(lead)}</p><span class="acts">${acts}</span></div>`;
  if (!S.notes.length) return `${head}${foot}`;
  return `${head}${dayGroups(S.notes, (item) => {
    const length = item.duration_seconds ? fmtSeconds(item.duration_seconds) : "";
    return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span><span class="say">${esc(compact(item.text) || "No speech")}</span><span class="app-n">${esc(`${fmt(item.words)} ${plural(item.words, "word")}${length ? `, ${length}` : ""}`)}</span></span><span class="tm">${esc(timeLabel(item.created_at))}</span></button>`;
  })}${foot}`;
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
// at the top of the list when the button comes back.
async function noteCommand(path) {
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
    await loadNotes();
  }
  if (S.page === "notes") {
    updatePage();
    renderHeader();
  }
}

// Items under a header per day, each day its own group, as in History.
// What was thrown away is out of the way: folded under the rest until it is restored, or deleted.
function dayGroups(items, row) {
  const thrown = items.filter((item) => item.status === "cancelled");
  const kept = thrown.length ? items.filter((item) => item.status !== "cancelled") : items;
  const fold = thrown.length
    ? `<details class="thrown"${S.thrownOpen ? " open" : ""}><summary data-action="thrown">Discarded, ${fmt(thrown.length)}</summary><div class="grp">${thrown.map(row).join("")}</div></details>`
    : "";
  return byDays(kept, row) + fold;
}

function byDays(items, row) {
  const groups = [];
  for (const item of items) {
    const label = dayLabel(item.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(item);
  }
  return groups.map(([label, list]) => `<div class="day">${esc(label)}</div><div class="grp">${list.map(row).join("")}</div>`).join("");
}
