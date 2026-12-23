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
      : `<button type="button" class="btn pri" data-action="mtg-start">${live.detected ? `Record ${esc(live.detected)} call` : "Record meeting"}</button>`;
    if (acts.dataset.html !== html) acts.innerHTML = acts.dataset.html = html; // a poll keeps the focus
  }
  if (live.active) {
    const title = region("mtg-title");
    if (title) title.innerHTML = `${recordingDot(live.paused)}${esc(live.mode === "note" ? "Voice note" : meetingTitle(live))}`;
    const brief = region("mtg-brief");
    if (brief) brief.innerHTML = live.brief ? briefCard(live.brief, "Before this meeting") : "";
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
      idle.innerHTML =
        (live.detected
          ? `<div class="sh"><h2>${esc(live.detected)} call in progress</h2></div><div class="grp pad"><p class="dim" style="margin:0">Record it to get a live transcript you can hand to Claude or ChatGPT mid-call.</p></div>`
          : "") + upcomingCard(live.upcoming);
    }
  }
  const pastRegion = region("mtg-past");
  if (pastRegion) {
    const items = S.meetings || [];
    pastRegion.innerHTML = items.length
      ? `<div class="grp">${items
          .map((item) => {
            const what = [meetingTitle(item), item.folder ? `in ${item.folder}` : "", item.duration_seconds ? fmtSeconds(item.duration_seconds) : "", item.metadata?.private ? "private" : "", item.metadata?.summary ? "notes written" : "", item.status === "failed" && item.audio_path ? "recording saved" : ""].filter(Boolean).join(", ");
            return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span><span class="say">${esc(item.status === "failed" ? recoveryTitle(item) : compact(item.text) || "No speech")}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(item.created_at))}</span></button>`;
          })
          .join("")}</div>`
      : `<p class="note" style="margin:0">No meetings yet. ${mac() ? "Choose Record Meeting in the menu bar, or press the button above." : "Run <code>talkies meeting</code>, or press the button above."}</p>`;
  }
  updateAskMeetings();
  updateChat();
  renderHeader();
}
