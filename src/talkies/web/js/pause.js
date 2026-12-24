"use strict";

/* Pausing the meeting or voice note being recorded. Paused, nothing is captured: the service
   closes the microphone and the call's sound until Resume, and clocks show what was recorded. */

// Pause, or Resume while paused, beside Stop and save. ``small``: the live panel's, a glyph.
function pauseButton(paused, { small = false } = {}) {
  const label = paused ? "Resume" : "Pause";
  const why = paused ? "Go on recording" : "Stop listening until you resume";
  const content = small ? svg(paused ? "play" : "pause") : label;
  return `<button type="button" class="btn${small ? " icon" : ""}" data-action="${paused ? "rec-resume" : "rec-pause"}" title="${why}"${small ? ` aria-label="${label}"` : ""}${S.pausing ? " disabled" : ""}>${content}</button>`;
}

function recordingDot(paused) {
  return `<span class="live-dot${paused ? " off" : ""}"></span>`;
}

// As pauses.spoken_length: to the second under a minute, then to the minute.
function pauseLength(seconds) {
  const s = Math.max(1, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} ${plural(s, "second")}`;
  const minutes = Math.round(s / 60);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return [h ? `${h} ${plural(h, "hour")}` : "", m ? `${m} ${plural(m, "minute")}` : ""].filter(Boolean).join(" ");
}

// Between the lines of a transcript, where the recording was paused or the call dropped.
function pauseGap(line) {
  const what = line.after_pause_why === "call" ? "The call dropped" : "Paused";
  return `<p class="ln-gap"><span>${what} for ${esc(pauseLength(line.after_pause))}</span></p>`;
}

// A recording shown as one text has no lines for its pauses to stand between.
function pausesNote(item) {
  const all = item.metadata?.pauses;
  if (!Array.isArray(all) || !all.length) return "";
  const said = (gaps, start, end) => {
    if (!gaps.length) return "";
    const away = pauseLength(gaps.reduce((sum, gap) => sum + (Number(gap?.seconds) || 0), 0));
    const one = gaps.length === 1;
    return `${start} ${one ? "once" : `${gaps.length} times`}${end}, for ${esc(away)}${one ? "" : " in all"}.`;
  };
  const dropped = all.filter((gap) => gap?.why === "call");
  const paused = all.filter((gap) => gap?.why !== "call");
  const lines = [said(paused, "Paused", " while recording"), said(dropped, "The call dropped", "")];
  return `<p class="why">${lines.filter(Boolean).join(" ")} Nothing was captured then.</p>`;
}

async function pauseCommand(command) {
  S.pausing = true;
  updatePage();
  try {
    await sendJson(`/api/meeting/${command}`, "POST", {});
  } catch (error) {
    showToast(error.message, "error");
  }
  S.pausing = false;
  await loadHealth();
  if (S.page === "meetings" || S.page === "live") await loadLive();
  updatePage();
}
