"use strict";

function updateMeetings() {
  if (S.live?.active || S.live?.finishing) stopSoundCheck();
  if (meetingShape() !== S.mtgShape) {
    mountMeetings();
    return;
  }
  const asks = region("ask-panel");
  if (asks) asks.hidden = !S.meetings?.length;
  paintKeep(); // what to keep, asked before the first meeting (keep.js)
  const live = S.live || {};
  const cap = region("mtg-cap");
  const acts = region("mtg-acts");
  if (cap) {
    cap.textContent = live.finishing ? "Recording stopped. The transcript is being saved." : live.active
      ? "Transcribed on this device as it happens."
      : "Talkies doesn’t notify other participants. Tell them before recording and get any permission you need.";
  }
  if (acts) {
    const html = live.finishing ? "" : live.active
      ? `${pauseButton(Boolean(live.paused))}<button type="button" class="btn pri" data-action="mtg-stop">Stop and save</button>`
      : `<button type="button" class="btn pri" data-action="mtg-start">${live.detected ? `Record ${esc(live.detected)} call` : "Record a meeting"}</button>`;
    draw(acts, html);
  }
  if (live.active || live.finishing) {
    updateLiveTranscriptStatus("mtg", live);
    if (live.active) paint("mtg-assist", askPanel("Ask about this meeting"));
    const title = region("mtg-title");
    if (title) draw(title, `${live.finishing ? "" : recordingDot(live.paused)}${esc(live.mode === "note" ? "Voice note" : meetingTitle(live))}`);
    const brief = region("mtg-brief");
    if (brief) draw(brief, live.brief ? briefCard(live.brief, "Before this meeting") : "");
    const clock = region("mtg-clock");
    if (clock) {
      const pending = live.finishing ? 0 : Number(live.pending_seconds || 0);
      clock.textContent = `${live.paused ? "Paused at " : ""}${fmtDur(live.elapsed)}${pending >= 4 ? `, catching up ${Math.round(pending)} s` : ""}`;
    }
    const lines = region("mtg-lines");
    if (lines) {
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      updateLiveLines(lines, live);
      if (atEnd) lines.scrollTop = lines.scrollHeight;
    }
    // Notes added elsewhere (another window, an AI assistant) show up here, so the next edit
    // builds on them instead of saving over them. Not while this page has typed notes to save,
    // not under the cursor, and not until a moment after a save (an older poll can still land).
    const notesBox = nodes.page.querySelector('[data-input="mtg-notes"]');
    if (
      notesBox &&
      !notesDraft &&
      document.activeElement !== notesBox &&
      Date.now() - notesSavedAt > 3000 &&
      notesBox.value !== (live.notes || "")
    ) {
      notesBox.value = live.notes || "";
    }
    if (live.active) updateLiveSpeakers("mtg-speakers", live);
  } else {
    paintSoundCheck();
    const idle = region("mtg-idle");
    if (idle) {
      draw(
        idle,
        (live.detected
          ? `<div class="sh"><h2>${esc(live.detected)} call in progress</h2></div><div class="grp pad"><p class="dim" style="margin:0">Record the call to follow a live transcript on ${where()}.</p></div>`
          : "") + upcomingCard(live.upcoming) + calendarLine(),
      );
    }
  }
  updateMeetingAnalysis();
  const pastRegion = region("mtg-past");
  if (pastRegion) {
    draw(pastRegion, pastMeetings() /* by folder: clients.js */
      || (S.meetings ? "" : `<p class="note" style="margin:0">${notLoaded(S.mtgError)}</p>`)
      || `<p class="note" style="margin:0">No meetings yet. ${mac() ? "Choose Record a Meeting in the menu bar, or press the button above." : "Run <code>talkies meeting</code>, or press the button above."}</p>`);
  }
  updateAskMeetings();
  updateChat();
  renderHeader();
}
