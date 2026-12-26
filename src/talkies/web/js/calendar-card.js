"use strict";

/* The calendar's next meeting and its brief: earlier meetings with the same name or people,
   their decisions and open action items, built on this device from saved write-ups. */

function upcomingCard(upcoming) {
  const event = upcoming?.event;
  if (!event) return "";
  const start = new Date(event.start);
  const end = new Date(event.end);
  const now = Date.now();
  const when = start.getTime() <= now
    ? `Started at ${timeLabel(event.start)}`
    : `${timeLabel(event.start)}${Number.isNaN(end.getTime()) ? "" : `–${timeLabel(event.end)}`}`;
  const names = (event.attendees || []).map((person) => person.name).filter(Boolean);
  const who = names.length ? `, with ${names.slice(0, 4).join(", ")}${names.length > 4 ? ` and ${names.length - 4} more` : ""}` : "";
  const head = `<div class="sh"><h2>Up next: ${esc(event.title || "Meeting")}</h2><span class="aside">${esc(when)}</span></div>`;
  const brief = upcoming.brief ? briefBody(upcoming.brief) : "";
  return `${head}<div class="grp pad brief"><p class="dim" style="margin:0">From your calendar${esc(who)}.</p>${brief}</div>`;
}

function briefCard(brief, heading) {
  return `<div class="sh"><h2>${esc(heading)}</h2></div><div class="grp pad brief">${briefBody(brief)}</div>`;
}

function briefBody(brief) {
  const meetings = brief.meetings || [];
  if (!meetings.length) return `<p class="note" style="margin:8px 0 0">${esc(brief.headline || "No earlier meetings with this name or these people")}.</p>`;
  const list = (items) => `<ul>${items.map((item) => `<li>${esc(item.text)}</li>`).join("")}</ul>`;
  const parts = [`<p class="note" style="margin:8px 0 0">${esc(brief.headline)}.</p>`];
  if (brief.actions?.length) parts.push(`<div class="sect">Open action items</div>${list(brief.actions)}`);
  if (brief.decisions?.length) parts.push(`<div class="sect">Decisions</div>${list(brief.decisions)}`);
  parts.push(
    `<div class="sect">Earlier meetings</div>${meetings
      .map((meeting) => {
        const what = [meeting.why, meeting.written ? (meeting.stale ? "notes out of date" : "") : "no notes written up"].filter(Boolean).join(", ");
        return `<button type="button" class="row" data-action="open-item" data-id="${meeting.id}"><span><span class="say">${esc(meeting.title)}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(meeting.created_at))}</span></button>`;
      })
      .join("")}`,
  );
  return parts.join("");
}

// Notes typed on this page and not yet saved. They name the meeting they were typed for, so a
// window still showing an earlier meeting can't write its notes into the next one.
let notesDraft = null; // { meeting, text, began }: when its first unsaved letter was typed
let notesTimer = null;
let notesSavedAt = 0; // when this page last saved its notes (Date.now())

function typeMeetingNotes(text) {
  if (S.live) S.live.notes = text;
  notesDraft = { meeting: S.live?.started_at ?? null, text, began: notesDraft?.began ?? Date.now() };
  window.clearTimeout(notesTimer);
  notesTimer = window.setTimeout(saveMeetingNotes, 600);
}

// Saves the notes now if this page has typed any since the last save, and only then: an
// untouched notes box (a second window) must not replace what was typed elsewhere.
async function saveMeetingNotes() {
  window.clearTimeout(notesTimer);
  const draft = notesDraft;
  if (!draft) return;
  try {
    const body = { text: draft.text };
    const ago = Math.round((Date.now() - draft.began) / 100) / 10;
    if (ago) body.ago = ago; // seconds since it was begun: each line keeps when it was typed
    if (draft.meeting) body.started_at = draft.meeting;
    await sendJson("/api/meeting/notes", "POST", body);
  } catch (error) {
    showToast(error.message, "error");
  }
  notesSavedAt = Date.now();
  if (notesDraft === draft) notesDraft = null;
}

function meetingId(target) {
  return target.dataset.id ? { transcript_id: Number(target.dataset.id) } : {};
}

async function meetingCommand(path, body, done) {
  try {
    await sendJson(`/api/meeting/${path}`, "POST", body);
    if (done) showToast(done);
  } catch (error) {
    showToast(error.message, "error");
  }
  await loadLive();
  if (path === "stop") await loadMeetings();
  if (S.page === "meetings" || S.page === "live") updatePage();
}
