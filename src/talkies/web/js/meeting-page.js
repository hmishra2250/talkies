"use strict";

function updateMeetings() {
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
    cap.textContent = live.active
      ? "Transcribed on this device as it happens."
      : `Talkies ${live.detected ? "noticed a call" : "watches for Zoom, Teams, Meet and other calls"}, and keeps the transcript on ${where()}.`;
  }
  if (acts) {
    const html = live.active
      ? `${pauseButton(Boolean(live.paused))}<button type="button" class="btn pri" data-action="mtg-stop">Stop and save</button>`
      : `<button type="button" class="btn pri" data-action="mtg-start">${live.detected ? `Record ${esc(live.detected)} call` : "Record a meeting"}</button>`;
    draw(acts, html);
  }
  if (live.active) {
    const title = region("mtg-title");
    if (title) draw(title, `${recordingDot(live.paused)}${esc(live.mode === "note" ? "Voice note" : meetingTitle(live))}`);
    const brief = region("mtg-brief");
    if (brief) draw(brief, live.brief ? briefCard(live.brief, "Before this meeting") : "");
    const clock = region("mtg-clock");
    if (clock) {
      const pending = Number(live.pending_seconds || 0);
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
    updateLiveSpeakers("mtg-speakers", live);
  } else {
    const idle = region("mtg-idle");
    if (idle) {
      draw(
        idle,
        (live.detected
          ? `<div class="sh"><h2>${esc(live.detected)} call in progress</h2></div><div class="grp pad"><p class="dim" style="margin:0">Record it to get a live transcript you can hand to Claude or ChatGPT mid-call.</p></div>`
          : "") + upcomingCard(live.upcoming) + calendarLine(),
      );
    }
  }
  const pastRegion = region("mtg-past");
  if (pastRegion) {
    const items = S.meetings || [];
    draw(pastRegion, items.length
      ? `${dayGroups(items, (item) => {
          const said = esc(item.status === "failed" ? recoveryTitle(item) : compact(item.text.slice(0, 400)) || "No speech");
          return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span>${meetingWords(item, said)}</span><span class="tm">${esc(timeLabel(item.created_at))}</span></button>`;
        })}${S.olderMeetings ? '<button type="button" class="btn older" data-action="mtg-older">Show older</button>' : ""}`
      : `<p class="note" style="margin:0">No meetings yet. ${mac() ? "Choose Record a Meeting in the menu bar, or press the button above." : "Run <code>talkies meeting</code>, or press the button above."}</p>`);
  }
  updateAskMeetings();
  updateChat();
  renderHeader();
}
