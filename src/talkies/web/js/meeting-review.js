"use strict";

/* Suggestions stay in this sheet. Only Apply changes a saved segment, through the
   server's snapshot check and existing reversible correction path. */
const meetingReviewSheet = document.querySelector("#meeting-review");
let passageReview = null;

function canReviewPassage(item) {
  return Boolean(item?.mode === "meeting" && item.status === "saved" && !item.text_only
    && !item.metadata?.redacted && item.metadata?.voices_status !== "working"
    && !S.editing && !S.busy.has(item.id) && draftOf(item) === null
    && item.metadata?.segments?.some((line) => line && typeof line.text === "string"
      && Number.isFinite(line.start) && Number.isFinite(line.end) && line.start >= 0 && line.end > line.start));
}

function passageSnapshot(item) {
  return JSON.stringify([item.shown, item.text, item.audio_path, item.text_only, item.metadata]);
}

function currentPassage(view = passageReview) {
  if (!view || passageReview !== view) return null;
  const item = showsItem() && shownItem();
  if (item?.id === view.item.id && canReviewPassage(item) && passageSnapshot(item) === view.snapshot) return item;
  closeMeetingReview();
  showToast("This meeting changed. Open the passage again to review its current words.", "error");
  return null;
}

async function openMeetingReview(item, indices) {
  if (!canReviewPassage(item) || meetingReviewSheet.open) return;
  const segments = item.metadata.segments;
  const lines = [...new Set(indices)].filter((n) => Number.isInteger(n) && segments[n]
    && Number.isFinite(segments[n].start) && Number.isFinite(segments[n].end) && segments[n].start >= 0 && segments[n].end > segments[n].start);
  if (!lines.length) return;
  closeMenu();
  closeMore();
  passageReview = { item, snapshot: passageSnapshot(item), lines, index: lines[0], before: document.activeElement,
    busy: "", options: null, text: "", model: "", voice: "", playing: false, request: 0, error: "", notice: "" };
  drawMeetingReview();
  meetingReviewSheet.showModal();
  meetingReviewSheet.querySelector('[data-review="close"]')?.focus();
  await loadPassageOptions();
}

function stopPassageReviewAudio(view = passageReview) {
  if (!view?.playing) return;
  view.playing = false;
  if (S.playing === view.item.id) { stopAudio(); paintPlayer(); }
}

function closeMeetingReview() {
  if (!passageReview || passageReview.busy === "apply") return;
  const view = passageReview;
  stopPassageReviewAudio(view);
  passageReview = null;
  meetingReviewSheet.close();
  meetingReviewSheet.innerHTML = "";
  giveBack(view.before);
}

async function passageRequest(view, body) {
  return sendJson(`/api/transcripts/${view.item.id}/meeting-review`, "POST",
    { shown: view.item.shown, index: view.index, ...body });
}

async function loadPassageOptions() {
  const view = passageReview;
  if (!currentPassage(view)) return;
  const request = ++view.request;
  view.busy = "options";
  view.options = null;
  view.error = "";
  drawMeetingReview();
  try {
    const options = await passageRequest(view, { do: "options" });
    if (passageReview !== view || view.request !== request || !currentPassage(view)) return;
    const line = view.item.metadata.segments[view.index];
    if (options.shown !== view.item.shown || options.index !== view.index || typeof options.review !== "string"
      || options.original !== line.text || options.start !== line.start || options.end !== line.end
      || (options.voice === "you" ? "" : options.voice || "") !== (line.voice || "")) throw new Error("The meeting changed. Reopen the passage to review it.");
    view.options = options;
    view.text = options.original;
    view.suggestedBy = "";
    view.offered = "";
    view.voice = options.voice || "";
    view.model = options.models.find((model) => model.available)?.value || "";
  } catch (error) {
    if (passageReview === view && view.request === request) view.error = error.message;
  } finally {
    if (passageReview === view && view.request === request) { view.busy = ""; drawMeetingReview(); }
  }
}

function passageChanged(view) {
  return view.options && (view.text.trim() !== view.options.original.trim() || view.voice !== (view.options.voice || ""));
}

function drawMeetingReview() {
  const view = passageReview;
  if (!view) return;
  const { options, busy } = view;
  const disabled = busy ? "disabled" : "";
  const line = view.item.metadata.segments[view.index];
  const select = view.lines.length > 1 ? `<label>Passage<select class="field" data-review-field="index" ${disabled}>${view.lines.map((n, i) => `<option value="${n}" ${n === view.index ? "selected" : ""}>${i + 1} · ${esc(clock(view.item.metadata.segments[n].start))} · ${esc(view.item.metadata.segments[n].text.slice(0, 65))}</option>`).join("")}</select></label>` : "";
  const models = options && view.item.audio_path ? `<label>Local suggestion<select class="field" data-review-field="model" ${disabled || !view.model ? "disabled" : ""}>${!view.model ? '<option value="" selected>No local suggestion available</option>' : ""}${options.models.map((model) => `<option value="${esc(model.value)}" ${model.value === view.model ? "selected" : ""} ${model.available ? "" : "disabled"}>${esc(model.label)}${model.available ? "" : " — unavailable"}</option>`).join("")}</select></label>
    <button type="button" class="btn" data-review="suggest" ${disabled || !view.model ? "disabled" : ""}>${busy === "suggest" ? "Recognizing…" : "Get suggestion"}</button>` : "";
  const voices = options?.voices?.length ? `<label>Speaker<select class="field" data-review-field="voice" ${disabled}>${!options.voice ? '<option value="">Keep current attribution</option>' : ""}${options.voices.map((voice) => `<option value="${esc(voice.value)}" ${view.voice === voice.value ? "selected" : ""}>${esc(voice.label)}</option>`).join("")}</select></label>` : "";
  const reasons = view.item.audio_path ? options?.models.filter((model) => !model.available && model.why).map((model) => `<p class="note">${esc(model.label)}: ${esc(model.why)}</p>`).join("") || "" : "";
  const status = view.error || (busy === "options" ? "Preparing this passage…" : busy === "apply" ? "Saving correction…" : view.notice);
  meetingReviewSheet.innerHTML = `<div class="sh-top"><h2 id="meeting-review-title">Review passage</h2><button type="button" class="icon-btn" data-review="close" aria-label="Close" ${busy === "apply" ? "disabled" : ""}>${svg("x")}</button></div>
    <div class="passage-body"><p class="note">Suggestions run on this computer. Check the words before applying. Your saved text changes only when you choose Apply correction.</p>
    <div class="passage-controls">${select}<span class="note">${esc(clock(line.start))}–${esc(clock(line.end))}</span>${view.item.audio_path ? `<button type="button" class="btn" data-review="listen">${view.playing ? "Stop playback" : "Listen to passage"}</button>` : '<span class="note">Recording not retained. You can still correct the text.</span>'}</div>
    ${options ? `<div class="passage-compare"><section><h3>Saved words</h3><p dir="auto">${esc(options.original)}</p></section><label><span>Correction to apply</span><textarea class="field" rows="6" maxlength="10000" dir="auto" data-review-field="text" ${disabled}>${esc(view.text)}</textarea></label></div>
    <div class="passage-controls">${models}${voices}</div>${reasons}
    ${options && view.voice !== (options.voice || "") ? '<p class="note">This changes one passage. Running speaker detection again keeps your choice for it.</p>' : ""}
    ${view.offered ? `<section class="passage-offer"><h3>New suggestion</h3><p dir="auto">${esc(view.offered)}</p><p class="note">Your current correction is kept above.</p><button type="button" class="btn" data-review="use-suggestion" ${disabled}>Replace correction with suggestion</button></section>` : ""}` : ""}
    <p class="note" role="${view.error ? "alert" : "status"}" data-part="passage-status">${view.suggestedBy ? `Suggestion from ${esc(view.suggestedBy)}. ` : ""}${esc(status)}</p></div>
    <div class="sh-foot"><div class="acts">${!options && !busy ? '<button type="button" class="btn" data-review="retry">Try again</button>' : ""}<button type="button" class="btn" data-review="close" ${busy === "apply" ? "disabled" : ""}>Cancel</button><button type="button" class="btn pri" data-review="apply" ${busy || !passageChanged(view) || !view.text.trim() ? "disabled" : ""}>Apply correction</button></div></div>`;
}

async function suggestPassage() {
  const view = passageReview;
  if (!view?.options || !view.item.audio_path || view.busy || !currentPassage(view) || !view.options.models.some((m) => m.value === view.model && m.available)) return;
  stopPassageReviewAudio(view);
  const request = ++view.request;
  view.busy = "suggest"; view.error = ""; view.notice = "";
  drawMeetingReview();
  try {
    const result = await passageRequest(view, { do: "suggest", review: view.options.review, model: view.model });
    if (passageReview !== view || view.request !== request || !currentPassage(view)) return;
    if (typeof result.text !== "string" || !result.text.trim()) throw new Error("No words recognized. Listen and correct this passage manually, or try again.");
    if (view.text !== view.options.original) view.offered = result.text;
    else { view.text = result.text; view.offered = ""; }
    view.suggestedBy = result.model || view.options.models.find((m) => m.value === view.model)?.label || "the selected model";
    view.notice = result.notice || "Suggestion ready. Listen and edit it before applying.";
  } catch (error) {
    if (passageReview === view && view.request === request) view.error = error.message;
  } finally {
    if (passageReview === view && view.request === request) { view.busy = ""; drawMeetingReview(); }
  }
}

async function applyPassageReview() {
  const view = passageReview;
  if (!view?.options || view.busy || !currentPassage(view) || !passageChanged(view) || !view.text.trim()) return;
  stopPassageReviewAudio(view);
  view.busy = "apply"; view.error = "";
  drawMeetingReview();
  try {
    const voice = view.voice !== (view.options.voice || "") ? { voice: view.voice } : {};
    const result = await passageRequest(view, { do: "apply", review: view.options.review, text: view.text, ...voice });
    if (passageReview !== view) return;
    if (result.item?.id !== view.item.id) throw new Error("The correction could not be confirmed. Reopen the meeting before trying again.");
    replaceEverywhere(result.item);
    const said = didText(result.item, "Passage corrected", "Passage correction undone", { quiet: Boolean(result.item.note_error) });
    S.insights.clear();
    view.busy = "";
    closeMeetingReview();
    updateHistory();
    if (result.item.note_error) showToast(result.item.note_error, "error");
    else if (!said) showToast("Passage corrected");
  } catch (error) {
    if (passageReview === view) { view.error = error.message; view.busy = ""; drawMeetingReview(); }
    else showToast("The passage was saved, but the screen could not refresh. Reopen this meeting.", "error");
  }
}

async function listenPassageReview() {
  const view = passageReview;
  const item = currentPassage(view);
  if (!item?.audio_path) return;
  if (view.playing) stopPassageReviewAudio(view);
  else {
    const line = item.metadata.segments[view.index];
    view.playing = true;
    await playPassage(item, line.start, line.end);
    if (passageReview !== view) return;
    if (S.playing !== item.id) { view.playing = false; view.error = "Couldn’t play this passage."; }
  }
  if (passageReview === view) drawMeetingReview();
}

meetingReviewSheet.addEventListener("cancel", (event) => { event.preventDefault(); closeMeetingReview(); });
meetingReviewSheet.addEventListener("keydown", (event) => event.stopPropagation());
meetingReviewSheet.addEventListener("click", (event) => {
  const action = event.target.closest?.("[data-review]")?.dataset.review;
  if (!passageReview) return;
  if (action === "close") closeMeetingReview();
  else if (action === "retry") loadPassageOptions();
  else if (action === "suggest") suggestPassage();
  else if (action === "apply") applyPassageReview();
  else if (action === "listen") listenPassageReview();
  else if (action === "use-suggestion" && !passageReview.busy && currentPassage()) {
    passageReview.text = passageReview.offered; passageReview.offered = ""; drawMeetingReview();
    meetingReviewSheet.querySelector('[data-review-field="text"]')?.focus();
  }
});
meetingReviewSheet.addEventListener("input", (event) => {
  const view = passageReview;
  if (!view || view.busy || event.target.dataset?.reviewField !== "text") return;
  view.text = event.target.value;
  const apply = meetingReviewSheet.querySelector('[data-review="apply"]');
  if (apply) apply.disabled = !view.text.trim() || !passageChanged(view);
});
meetingReviewSheet.addEventListener("change", (event) => {
  const view = passageReview;
  if (!view || view.busy || !currentPassage(view)) return;
  const field = event.target.dataset?.reviewField;
  if (field === "index" && view.lines.includes(Number(event.target.value))) {
    stopPassageReviewAudio(view);
    view.index = Number(event.target.value); view.notice = "";
    loadPassageOptions();
  } else if (field === "model" && view.options?.models.some((m) => m.value === event.target.value && m.available)) view.model = event.target.value;
  else if (field === "voice" && (event.target.value === (view.options?.voice || "") || view.options?.voices.some((v) => v.value === event.target.value))) { view.voice = event.target.value; drawMeetingReview(); }
});
nodes.player.addEventListener("pause", () => {
  if (passageReview?.playing && nodes.player.paused && S.playing === null) { passageReview.playing = false; drawMeetingReview(); }
});
