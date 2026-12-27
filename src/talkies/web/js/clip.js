"use strict";

/* A clip: one part of a meeting cut out of its sound, with the words said in it and their subtitles
   (clips.py), for somebody who needs two minutes of the hour. A sheet of its own, which Share opens:
   the first and the last line are pressed in the transcript, or the times are typed; it can be heard
   before it is saved as a new folder. The meeting stays as it is. */

const clipSheet = document.querySelector("#clip");
const CLIP_ROUNDING = 0.02; // seconds, as clips.py has it
// from, to: seconds; begun: the line pressed first; waiting: the next press is its last line; about:
// what the service said of its sound; sure: a private one, copied all the same; noTime: what was
// typed for a time is none.
let clipping = null;

const canClip = (item) => item?.mode === "meeting" && item.status === "saved" && Boolean(item.audio_path) && !item.text_only && Boolean(item.metadata?.segments?.length);

function clipLines(item) {
  return item.metadata.segments
    .filter((line) => String(line.text || "").trim() && line.end > line.start)
    .map((line) => ({ start: Number(line.start), end: Number(line.end), text: line.text, who: speakerLabel(line, item.metadata.voices) }))
    .sort((a, b) => a.start - b.start);
}

async function openClip(item) {
  if (!canClip(item) || clipSheet.open) return;
  const mine = { id: item.id, lines: clipLines(item), on: 0, from: null, to: null, begun: null, waiting: false, about: null, place: "", folder: "", sure: false, hearing: false, busy: false, error: "", noTime: false, saved: null };
  clipping = mine;
  // Where the reader last listened is where they are likely to cut.
  const at = S.playerFor === item.id ? nodes.player.currentTime || 0 : 0;
  mine.on = Math.max(0, mine.lines.findIndex((line) => line.end > at));
  clipSheet.innerHTML = `<div class="sh-top"><h2 id="clip-t">Cut a clip</h2><button type="button" class="icon-btn" data-clip="close" aria-label="Close" title="Close (${mac() ? "esc" : "Esc"})">${svg("x")}</button></div>
    <div class="sh-opts">${clipTimes()}</div>
    <div class="cl-lines" data-part="clip-lines" role="listbox" aria-multiselectable="true" aria-label="Lines of the meeting. Space takes the first line, and then the last">${mine.lines.map(clipLine).join("")}</div>
    <div class="sh-foot" data-part="clip-foot"></div>`;
  drawClip();
  clipSheet.showModal();
  const line = clipLineAt(mine.on);
  line?.focus({ preventScroll: true });
  line?.scrollIntoView?.({ block: "center" });
  try {
    mine.about = await getJson(`/api/clip?id=${item.id}`);
    mine.place = mine.about.places[0]?.path || "";
  } catch (error) {
    mine.error = error.message;
  }
  if (clipping !== mine) return;
  endWithSound(); // a line may have been pressed while the answer was on its way
  drawClip();
}

function closeClip() {
  hushClip();
  clipping = null;
  clipSheet.close();
}

/* ---------- its lines and its times ---------- */

const clipLineAt = (index) => clipSheet.querySelector(`[data-clip="line"][data-id="${index}"]`);
const clipLine = (line, index) =>
  `<div class="cl-l" role="option" aria-selected="false" tabindex="${index === clipping.on ? 0 : -1}" data-clip="line" data-id="${index}"><span class="when">${clock(line.start)}</span><span>${line.who ? `<b>${esc(line.who)}</b> ` : ""}${esc(line.text)}</span></div>`;

// As clips.py has it: a line is written only when all of it is inside.
const inClip = (line) => clipping.from !== null && line.start >= clipping.from - CLIP_ROUNDING && Math.min(line.end, clipping.about?.seconds ?? line.end) <= clipping.to + CLIP_ROUNDING;
const cutByClip = (line) => !inClip(line) && line.end > clipping.from + CLIP_ROUNDING && line.start < clipping.to - CLIP_ROUNDING;

// "1:30.5", "1:02:05" or "90", in seconds; null when it is no time.
function clipSeconds(typed) {
  const parts = typed.trim().replace(",", ".").split(":");
  if (parts.length > 3 || !parts.every((part, i) => (i === parts.length - 1 ? /^\d+(\.\d+)?$/ : /^\d+$/).test(part))) return null;
  return parts.reduce((sum, part) => sum * 60 + Number(part), 0);
}

// Never inside what it stands for: the start is rounded down, and the end (``up``) up.
function clipTime(seconds, { up = false } = {}) {
  const tenths = up ? Math.ceil(seconds * 10 - 0.001) : Math.floor(seconds * 10 + 0.001);
  return `${clock(tenths / 10)}${tenths % 10 ? `.${tenths % 10}` : ""}`;
}

// All of the lines from one to another, whichever was pressed first.
function takeLines(one, other) {
  const some = clipping.lines.slice(Math.min(one, other), Math.max(one, other) + 1);
  clipping.from = Math.floor(Math.min(...some.map((line) => line.start)) * 100) / 100;
  clipping.to = Math.ceil(Math.max(...some.map((line) => line.end)) * 100) / 100;
  endWithSound();
}

// The last line can be timed to a moment after the sound ends.
function endWithSound() {
  const { to, begun, about } = clipping;
  if (about && begun !== null && to > about.seconds) clipping.to = about.seconds;
}

function pressClipLine(index, { on = false } = {}) {
  const x = clipping;
  const last = x.begun !== null && (on || x.waiting);
  if (!last) x.begun = index;
  takeLines(x.begun, index);
  Object.assign(x, { waiting: !last, error: "", noTime: false });
  changedClip(index);
}

function typedClipTime(which, typed) {
  const seconds = clipSeconds(typed);
  clipping.noTime = seconds === null;
  clipping.error = clipping.noTime ? "Write a time as 1:30, or as seconds" : "";
  if (!clipping.noTime) {
    clipping[which] = seconds;
    Object.assign(clipping, { begun: null, waiting: false });
    if (clipping.from === null) clipping.from = 0;
    if (clipping.to === null) clipping.to = Math.min(seconds + 60, clipping.about?.seconds ?? Infinity);
  }
  changedClip(null);
}

function changedClip(index) {
  hushClip();
  clipping.saved = null;
  if (!clipping.noTime) showClipTimes(); // what was typed and is no time stays, to be put right
  if (index !== null) {
    if (index !== clipping.on) clipLineAt(clipping.on)?.setAttribute("tabindex", "-1");
    clipping.on = index;
    clipLineAt(index)?.setAttribute("tabindex", "0");
  }
  drawClip();
  if (index === null) clipSheet.querySelector('.cl-l[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" });
}

/* ---------- drawn ---------- */

// What stands in the way of saving it, for the user; "" when nothing does.
function clipProblem() {
  const { from, to, about, lines } = clipping;
  if (from === null) return " ";
  if (to <= from) return "It has to end after it starts.";
  if (about && to > about.seconds + 0.01) return `The recording is ${clipTime(about.seconds)} long.`;
  return lines.some(inClip) ? "" : "No whole line is inside. Make it a little longer.";
}

// Drawn once, and changed where they stand: the next field may just be getting the cursor.
function clipTimes() {
  const field = (which, label) => `<label class="sh-name"><span>${label}</span><input class="field" data-clip-time="${which}" placeholder="0:00" inputmode="decimal" autocomplete="off" spellcheck="false"></label>`;
  return `<span class="cl-times">${field("from", "From")}${field("to", "to")}<span data-part="clip-hear"></span></span>`;
}

function clipHear() {
  const { from, to } = clipping;
  const on = clipping.hearing && S.playing === clipping.id;
  return `<button type="button" class="btn" data-clip="hear"${from === null || to <= from ? " disabled" : ""}>${svg(on ? "stop" : "play")}<span>${on ? "Stop" : "Hear it"}</span></button>`;
}

function showClipTimes() {
  for (const which of ["from", "to"]) {
    const field = clipSheet.querySelector(`[data-clip-time="${which}"]`);
    const value = clipping[which];
    if (field) field.value = value === null ? "" : clipTime(value, { up: which === "to" });
  }
}

function clipFoot() {
  const x = clipping;
  if (x.saved) {
    return `<p role="status"><b>Saved as “${esc(x.saved.name)}”.</b> Listen to it before you send it: the sound can hold words that the text leaves out.</p>
      <div class="acts"><button type="button" class="btn pri" data-clip="show" data-focus="clip-show">Show in ${finder()}</button><button type="button" class="btn" data-clip="close">Done</button></div>`;
  }
  const problem = clipProblem();
  const taken = x.from === null ? 0 : x.lines.filter(inClip).length;
  const says = x.from === null ? "Press the first line you want, then the last."
    : problem || `${fmt(taken)} ${plural(taken, "line")}, ${fmtSeconds(Math.max(1, Math.round(x.to - x.from)))}.${x.waiting ? " Press the last line to go on to it." : ""}${x.lines.some(cutByClip) ? " A line that is cut in half can be heard, but isn’t in the text." : ""}`;
  const places = x.about?.places || [];
  const place = places.find((one) => one.path === x.place);
  const tight = place && x.from !== null && place.free < x.about.spare + (x.to - x.from) * x.about.bytes_a_second;
  const where_ = !x.about ? "" : `<label class="sh-name">Save in<select class="pop" data-clip-place data-focus="clip-place">${places.map((one) => `<option value="${esc(one.path)}"${one.path === x.place ? " selected" : ""}>${esc(one.name)}</option>`).join("")}<option value=""${x.place ? "" : " selected"}>Another folder…</option></select></label>${x.place ? "" : `<label class="sh-name">Its path<input class="field cl-path" data-clip-folder data-focus="clip-folder" value="${esc(x.folder)}" placeholder="~/Documents/Clients" autocomplete="off" autocapitalize="off" spellcheck="false"></label>`}`;
  const sure = x.about?.private ? `<label class="sh-to"><input type="checkbox" class="check" data-clip-sure data-focus="clip-sure"${x.sure ? " checked" : ""}><span>This meeting is private. Make a copy that whoever has the folder can hear and read</span></label>` : "";
  const off = problem || x.noTime || !x.about || x.busy || tight || (x.about.private && !x.sure) || !(x.place || x.folder.trim()) ? " disabled" : "";
  return `<p class="note" role="status">${esc(says)}</p>${x.error ? `<p class="note err" role="alert">${esc(x.error.replace(/\.$/, ""))}.</p>` : ""}${tight ? '<p class="note err">There isn’t room for it there.</p>' : ""}${sure}
    <div class="acts">${where_}<button type="button" class="btn pri" data-clip="save" data-focus="clip-save"${off}>${x.busy ? "Saving…" : "Save the clip"}</button></div>
    <p class="note">A new folder with the sound, the text and the subtitles. It stays on ${where()}, and the meeting stays as it is.</p>`;
}

function drawClip() {
  if (!clipping) return;
  const part = (name) => clipSheet.querySelector(`[data-part="${name}"]`);
  draw(part("clip-hear"), clipHear(), { now: true });
  draw(part("clip-foot"), clipFoot(), { now: true });
  clipping.lines.forEach((line, index) => {
    const taken = String(inClip(line));
    const row = clipLineAt(index);
    if (row && row.getAttribute("aria-selected") !== taken) row.setAttribute("aria-selected", taken);
  });
}

/* ---------- heard, and saved ---------- */

function hushClip() {
  if (!clipping?.hearing) return;
  clipping.hearing = false;
  if (S.playing !== clipping.id) return;
  stopAudio();
  paintPlayer();
}

async function hearClip() {
  const item = knownItem(clipping.id);
  if (clipping.hearing && S.playing === clipping.id) hushClip();
  else if (item) {
    clipping.hearing = true;
    await playFrom(item, clipping.from, { until: clipping.to });
  }
  drawClip();
}

async function saveClip() {
  const x = clipping;
  if (x.busy || x.noTime || clipProblem()) return;
  Object.assign(x, { busy: true, error: "" });
  drawClip();
  clipSheet.focus(); // its button can't have the keys while it works
  try {
    x.saved = await sendJson("/api/clip", "POST", { id: x.id, start: x.from, end: Math.min(x.to, x.about.seconds), folder: x.place || x.folder, private: x.sure });
  } catch (error) {
    x.error = error.message;
  }
  x.busy = false;
  if (clipping !== x) {
    if (x.saved) showToast(`Saved as “${x.saved.name}”`);
    return;
  }
  drawClip();
  if (x.saved || document.activeElement === clipSheet) clipSheet.querySelector(`[data-clip="${x.saved ? "show" : "save"}"]`)?.focus();
}

async function showClip() {
  try {
    await sendJson("/api/clip/show", "POST", {});
  } catch (error) {
    showToast(error.message, "error");
  }
}

const CLIP_DOES = { close: () => closeClip(), hear: () => hearClip(), save: () => saveClip(), show: () => showClip() };

/* ---------- what is pressed and typed ---------- */

clipSheet.addEventListener("click", (event) => {
  if (event.target === clipSheet) return closeClip(); // beside the sheet
  const on = event.target.closest?.("[data-clip]");
  if (!on || on.disabled || !clipping) return undefined;
  if (on.dataset.clip !== "line") return CLIP_DOES[on.dataset.clip]();
  if (String(window.getSelection?.() || "") && !event.shiftKey) return undefined; // words being chosen
  on.focus?.({ preventScroll: true });
  return pressClipLine(Number(on.dataset.id), { on: event.shiftKey });
});

clipSheet.addEventListener("change", (event) => {
  const field = event.target;
  if (!clipping || !field.dataset) return;
  if (field.dataset.clipTime) typedClipTime(field.dataset.clipTime, field.value);
  else if ("clipPlace" in field.dataset) clipping.place = field.value;
  else if ("clipSure" in field.dataset) clipping.sure = field.checked;
  else return;
  drawClip();
  if ("clipPlace" in field.dataset && !field.value) clipSheet.querySelector("[data-clip-folder]")?.focus();
});

clipSheet.addEventListener("input", (event) => {
  if (!clipping || !("clipFolder" in (event.target.dataset || {}))) return;
  clipping.folder = event.target.value;
  const save = clipSheet.querySelector('[data-clip="save"]');
  if (save && !clipProblem()) save.disabled = !clipping.folder.trim() || (clipping.about.private && !clipping.sure);
});

function clipKey(event) {
  event.stopPropagation(); // the page's own keys are for the page under the sheet
  const on = event.target;
  if (event.isComposing || !clipping) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeClip();
    return;
  }
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === "Enter" && on.dataset?.clipTime) {
    event.preventDefault();
    typedClipTime(on.dataset.clipTime, on.value);
    return;
  }
  if (on.dataset?.clip !== "line") return;
  const at = Number(on.dataset.id);
  if (event.key === " " || event.key === "Enter") {
    event.preventDefault();
    if (!event.repeat) pressClipLine(at, { on: event.shiftKey });
    return;
  }
  const last = clipping.lines.length - 1;
  const next = { ArrowDown: at + 1, ArrowUp: at - 1, PageDown: at + 10, PageUp: at - 10, Home: 0, End: last }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  const to = Math.min(last, Math.max(0, next));
  if (event.shiftKey) {
    if (clipping.begun === null) clipping.begun = at;
    pressClipLine(to, { on: true });
  } else {
    on.setAttribute("tabindex", "-1");
    clipLineAt(to)?.setAttribute("tabindex", "0");
    clipping.on = to;
  }
  clipLineAt(to)?.focus();
}
clipSheet.addEventListener("keydown", clipKey);
clipSheet.addEventListener("close", () => {
  hushClip(); // closed by the system's own Escape
  clipping = null;
});
// It played to its end, or was stopped somewhere else.
nodes.player.addEventListener("pause", () => {
  if (!clipping?.hearing) return;
  clipping.hearing = false;
  drawClip();
});
