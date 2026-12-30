"use strict";

/* A quick pass over details that are easy to mishear. The sheet is disposable. Correction uses
   the existing editor (including its undo and spelling suggestions). Copy checks the saved
   version again and uses the recording's own clipboard privacy rules. */

const checkSheet = document.querySelector("#check-details");
let checking = null;

function canCheckDetails(item) {
  return Boolean(item && ["dictation", "note", "meeting"].includes(item.mode) && ["pasted", "saved"].includes(item.status)
    && item.text?.trim() && !shapeShown(item) && !S.editing && !S.busy.has(item.id));
}

const canPreviewWritten = (item) => item.mode !== "meeting" && item.said === undefined && item.text.length <= 12000;

// A quiet prompt on short dictations. Longer text is scanned only on request from More.
function detailsLine(item) {
  if (item.mode !== "dictation" || !canCheckDetails(item) || item.text.length > 2000 || !checkDetails(item.text, 1).matches.length) return "";
  return '<p class="why"><button type="button" class="link" data-action="check-details" aria-haspopup="dialog">Check details…</button></p>';
}

// Seek only when the entire saved line still matches, in order. A copied number or a correction
// is not evidence that it occurs at any particular moment. Never guess from text length.
function detailTimes(item, matches) {
  const at = matches.map(() => null);
  if (!item.audio_path || item.text_only || !matches.length) return at;
  let first = 0;
  let cursor = 0;
  for (const line of item.metadata?.segments || []) {
    if (!line?.text || typeof line.text !== "string") continue;
    const from = item.text.indexOf(line.text, cursor);
    if (from < 0) break;
    cursor = from + line.text.length;
    while (first < matches.length && matches[first].start < cursor) {
      const span = matches[first];
      if (span.start >= from && span.end <= cursor && Number.isFinite(line.start) && line.start >= 0 && Number.isFinite(line.end) && line.end > line.start) {
        at[first] = [line.start, line.end];
      }
      first++;
    }
    if (first === matches.length) break;
  }
  return at;
}

function detailRow(view, match, i) {
  const { start, end, kind } = match;
  const { item, times } = view;
  const text = item.text;
  const value = text.slice(start, end);
  // Show a sentence when it fits. Clip longer context at word boundaries, outside the match.
  const from = Math.max(0, start - 60);
  const to = end + 60;
  let left = text.slice(from, start);
  let right = text.slice(end, to);
  const before = left.replace(/^[\s\S]*(?:[.!?]\s+|\n)\s*/, "");
  const after = right.match(/^[^\n]*?(?:[.!?](?=\s|$)|(?=\n))/)?.[0];
  if (before !== left) left = before;
  else if (from > 0) left = "…" + (/\s/.test(text[from - 1]) ? left : left.replace(/^\S*/, "")).trimStart();
  if (after !== undefined) right = after;
  else if (to < text.length) right = (/\s/.test(text[to]) ? right : right.replace(/\S*$/, "")).trimEnd() + "…";
  const action = (what, name) => `<button type="button" class="btn" data-check="${what}" data-index="${i}" aria-describedby="detail-${i}">${name}</button>`;
  const hear = times[i] ? action("hear", view.playing === i ? "Stop" : `Hear ${esc(clock(times[i][0]))}`) : "";
  const change = draftOf(item) === null ? action("fix", "Fix") : "";
  return `<li><div><span class="note">${esc(kind)}</span>
    <p dir="auto">${esc(left)}<mark id="detail-${i}">${esc(value)}</mark>${esc(right)}</p></div>
    <div class="acts">${hear}${change}${action("copy", "Copy")}</div></li>`;
}

function openCheck(item) {
  if (!canCheckDetails(item) || checkSheet.open) return;
  if (S.page === "meeting") closeMenu();
  else closeMore();
  const { matches, more } = checkDetails(item.text);
  checking = { item: { ...item }, matches, more, times: detailTimes(item, matches), before: document.activeElement, written: false, preview: null, reading: false, playing: null };
  drawCheck();
  checkSheet.showModal();
  checkSheet.querySelector('[data-check="close"]')?.focus();
}

function closeCheck() {
  if (!checking) return;
  stopCheckAudio();
  const before = checking.before;
  checking = null;
  checkSheet.close();
  checkSheet.innerHTML = "";
  giveBack(before);
}

function recognitionBeforeFormatting(item) {
  if (item.metadata?.source || typeof item.raw_text !== "string" || !item.raw_text.trim() || item.raw_text === item.text) return "";
  const limit = 12000;
  return `<details><summary>Recognition before formatting</summary>
    <p class="note">This transcript can also contain mistakes. Listen to the recording to check what was said.</p>
    <pre dir="auto">${esc(item.raw_text.slice(0, limit))}</pre>
    ${item.raw_text.length > limit ? '<p class="note">First 12,000 characters shown.</p>' : ""}</details>`;
}

const canHearChecked = (item) => Boolean(item.audio_path && !item.text_only);

function drawCheck(focus = "") {
  const view = checking;
  const { item, matches, more, written, preview, reading, error } = view;
  const options = canPreviewWritten(item) ? `<div class="seg flat" role="group" aria-label="Review">
    <button type="button" data-check="list" aria-pressed="${!written}">Details</button>
    <button type="button" data-check="written" aria-pressed="${written}">Code and numbers</button></div>` : "";
  const found = matches.length ? `${more ? "First " : ""}${fmt(matches.length)} ${plural(matches.length, "detail")} to check` : "No details picked out";
  const hint = written ? "Local formatting only. Your saved words stay as they are." : "Check important times, addresses, names and commands against the recording before using them.";
  const rows = written ? "" : matches.map((match, i) => detailRow(view, match, i)).join("");
  const list = `<h3>${found}</h3>${rows ? `<ol>${rows}</ol>` : '<p class="note">Look for names, addresses and numbers in the full text.</p>'}
    ${more ? '<p class="note">This is a partial list. Review the rest in the transcript.</p>' : ""}
    ${draftOf(item) !== null ? '<p class="note">Finish your pending correction to edit another detail.</p>' : ""}${recognitionBeforeFormatting(item)}`;
  const changed = preview && preview !== item.text;
  const result = preview ? `<h3>${changed ? "Written copy" : "No formatting changes"}</h3>
    <pre dir="auto">${esc(preview)}</pre>${changed ? `<details><summary>Original text</summary><pre dir="auto">${esc(item.text)}</pre></details>` : ""}` : "";
  const previewAction = written && preview ? '<button type="button" class="btn pri" data-check="copy-written">Copy text</button>' : "";
  const privateNote = item.metadata?.private && mac() ? " Copies stay on this Mac." : "";
  checkSheet.innerHTML = `<div class="sh-top"><h2 id="check-title">Check details</h2><button type="button" class="icon-btn" data-check="close" aria-label="Close">${svg("x")}</button></div>
    <div class="sh-opts">${options}<p class="note">${hint}${privateNote}</p>
    ${canHearChecked(item) ? `<button type="button" class="btn" data-check="recording">${view.playing === "recording" ? "Stop recording playback" : "Play recording"}</button>` : ""}</div>
    <div class="check-body" tabindex="0">${written ? result : list}</div>
    <div class="sh-foot"><div class="acts"><span class="note" role="status" data-part="check-status">${!written ? "" : reading ? "Preparing a local copy…" : esc(error || "")}</span>
    ${previewAction}<button type="button" class="btn" data-check="close">Done</button></div></div>`;
  if (focus === "body") checkSheet.querySelector(".check-body")?.focus();
  else if (focus) checkSheet.querySelector(`[data-check="${focus}"]`)?.focus();
}

function checkedItem() {
  const current = showsItem() && shownItem();
  const old = checking?.item;
  if (old && current?.id === old.id && current.shown === old.shown && current.text === old.text && current.raw_text === old.raw_text && current.audio_path === old.audio_path && current.text_only === old.text_only && canCheckDetails(current)) return current;
  closeCheck();
  showToast("This recording changed. Open it again to check the current text.", "error");
  return null;
}

async function previewWritten() {
  const view = checking;
  if (!view || !canPreviewWritten(view.item) || !checkedItem()) return;
  stopCheckAudio();
  view.written = true;
  if (view.preview || view.reading) return drawCheck("written");
  view.reading = true;
  view.error = "";
  drawCheck("written");
  try {
    const result = await getJson(`/api/transcripts/${view.item.id}/written`, { within: 10000 });
    if (result.shown !== view.item.shown) throw new Error("The transcript changed. Reopen it to see the current text.");
    view.preview = result.text;
  } catch (error) {
    view.error = error.message;
  }
  view.reading = false;
  if (checking === view && view.written && checkedItem()) {
    // The user may already have tabbed to Done while waiting for the local preview.
    const focus = document.activeElement;
    drawCheck(focus?.classList?.contains("check-body") ? "body" : focus?.dataset?.check || "written");
  }
}

function checkStatus(message) {
  const label = checkSheet.querySelector('[data-part="check-status"]');
  if (label) label.textContent = message;
}

async function copyChecked(index) {
  const view = checking;
  if (!view || view.busy || !checkedItem()) return;
  const { item, matches, written, preview } = view;
  if (written ? !preview : !matches[index]) return;
  const part = written ? { written: true } : { detail: item.text.slice(matches[index].start, matches[index].end) };
  view.busy = true;
  try {
    await sendJson("/api/check/copy", "POST", { transcript_id: item.id, shown: item.shown, ...part });
    if (checking === view && view.written === written) checkStatus(written ? "Text copied" : "Detail copied");
  } catch (error) {
    if (checking === view) checkStatus(error.message);
  } finally {
    view.busy = false;
  }
}

async function fixChecked(index) {
  const item = checkedItem();
  const match = checking?.matches[index];
  if (!item || !match || draftOf(item) !== null) return;
  closeCheck();
  await press("edit");
  const field = nodes.page.querySelector('[data-input="draft"]');
  if (shownItem()?.id !== item.id || !field || field.value !== item.text) return;
  field.focus();
  field.setSelectionRange(match.start, match.end);
}

function stopCheckAudio() {
  if (!checking || checking.playing === null) return;
  checking.playing = null;
  if (S.playing === checking.item.id) {
    stopAudio();
    paintPlayer();
  }
}

async function hearChecked(index, button) {
  const view = checking;
  const item = checkedItem();
  if (!item?.audio_path || !view?.times[index]) return;
  if (view.playing === index) {
    stopCheckAudio();
    button.textContent = `Hear ${clock(view.times[index][0])}`;
    return;
  }
  if (view.playing !== null) checkPaused();
  view.playing = index;
  button.textContent = "Stop";
  const [start, end] = view.times[index];
  await playPassage(item, start, end);
  if (checking === view && view.playing === index && S.playing !== item.id) {
    view.playing = null;
    button.textContent = `Hear ${clock(start)}`;
    checkStatus("Couldn’t play this recording.");
  }
}

async function hearCheckRecording(button) {
  const view = checking;
  const item = checkedItem();
  if (!view || !item || !canHearChecked(item)) return;
  if (view.playing === "recording") {
    stopCheckAudio();
    button.textContent = "Play recording";
    return;
  }
  if (view.playing !== null) checkPaused();
  view.playing = "recording";
  button.textContent = "Stop recording playback";
  await playFrom(item, 0);
  if (checking === view && view.playing === "recording" && S.playing !== item.id) {
    view.playing = null;
    button.textContent = "Play recording";
    checkStatus("Couldn’t play this recording.");
  }
}

function checkPaused() {
  if (!checking || checking.playing === null) return;
  const index = checking.playing;
  checking.playing = null;
  const whole = index === "recording";
  const button = checkSheet.querySelector(whole ? '[data-check="recording"]' : `[data-check="hear"][data-index="${index}"]`);
  if (button) button.textContent = whole ? "Play recording" : `Hear ${clock(checking.times[index][0])}`;
}

nodes.player.addEventListener("pause", () => {
  if (nodes.player.paused && S.playing === null) checkPaused();
});
checkSheet.addEventListener("cancel", (event) => {
  event.preventDefault();
  closeCheck();
});
checkSheet.addEventListener("keydown", (event) => event.stopPropagation());
checkSheet.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-check]");
  if (!checking || !button) return;
  const index = Number(button.dataset.index);
  switch (button.dataset.check) {
    case "close": closeCheck(); break;
    case "list": if (checking.written) { checking.written = false; drawCheck("list"); } break;
    case "written": previewWritten(); break;
    case "copy-written":
    case "copy": copyChecked(index); break;
    case "fix": fixChecked(index); break;
    case "hear": hearChecked(index, button); break;
    case "recording": hearCheckRecording(button); break;
  }
});
