"use strict";

/* Removing sensitive words starts with a preview bound to the saved meeting. The service checks
   that snapshot again before applying it. Editing the phrase or a failed request needs a fresh
   preview. There is no automatic retry of the destructive request. */

const redactSheet = document.querySelector("#redact");
let redacting = null;

function canRedact(item) {
  return item?.mode === "meeting" && item.status === "saved" && Boolean(item.text);
}

function redactionNotice(item) {
  const about = item.metadata || {};
  const files = about.redaction_left || [];
  if (!files.length && !about.redaction_cleanup_error && !about.redaction_chat_pending) return "";
  const interrupted = about.redaction_cleanup_error ? " Cleanup was interrupted. Some files may already be gone." : "";
  const review = files.length ? `<details><summary>Review files that may contain earlier words (${fmt(files.length)})</summary><p class="note">Check whether another meeting uses a shared file before deleting it.</p><ul>${files.map((path) => `<li>${esc(path)}</li>`).join("")}</ul></details>` : "";
  const chat = about.redaction_chat_pending ? '<p class="note">An earlier chat or assistant session may still contain these words. Retrying leaves any new chat intact.</p><button type="button" class="btn" data-action="redact-retry-chat">Try removing the old chat again</button>' : "";
  return `<div class="side-note" style="overflow-wrap:anywhere"><p class="note"><b>Check remaining copies after removing words.</b>${interrupted}</p>${review}${chat}</div>`;
}

async function retryRedactedChat(item, button) {
  if (!item?.metadata?.redaction_chat_pending || button.disabled) return;
  button.disabled = true;
  try {
    const result = await sendJson("/api/meeting/redact/retry-chat", "POST", { transcript_id: item.id }, { within: 30000 });
    const current = shownItem();
    if (current?.id !== item.id || current.metadata?.redacted !== item.metadata.redacted) return;
    if (result.kept?.length) {
      showToast(`The old chat may still be available in ${result.kept.join(" and ")}. Try again later.`, "error");
      return;
    }
    replaceEverywhere({ ...current, metadata: { ...current.metadata, redaction_chat_pending: false } });
    updateMeeting();
    showToast("Old chat cleanup complete");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function redactWorkWaits(id) {
  const mine = S.mine.get(id);
  return S.busy.has(id) || S.writing.includes(id) || S.drafts.has(id)
    || S.lineDrafts.has(id) || (mine && (mine.busy || mine.text !== mine.saved))
    || (S.chat.target?.transcript_id === id && S.chat.busy);
}

function openRedact(item) {
  if (!canRedact(item) || redactSheet.open) return;
  if (redactWorkWaits(item.id)) {
    showToast("Save your edits and wait for this meeting’s work to finish before removing words", "error");
    return;
  }
  closeMenu();
  redacting = { id: item.id, phrase: "", preview: null, busy: "", error: "", sure: false, request: 0, done: null, before: document.activeElement };
  redactSheet.innerHTML = `<div class="sh-top"><h2 id="redact-t">Remove sensitive words</h2><button type="button" class="icon-btn" data-redact="close" aria-label="Close">${svg("x")}</button></div>
    <div class="rd-body"><p class="note">Choose the exact words to replace everywhere in this meeting’s transcript. Capital letters must match. Preview the changes before removing anything.</p>
      <label class="sh-name rd-field"><span>Words to remove</span><input class="field" data-redact-phrase="phrase" maxlength="1000" autocomplete="off" spellcheck="false"></label>
      <div class="acts"><button type="button" class="btn" data-redact="preview">Preview changes</button></div>
      <div data-part="redact-preview"></div></div>
    <div class="sh-foot" data-part="redact-foot"></div>`;
  drawRedact();
  redactSheet.showModal();
  redactSheet.querySelector('[data-redact-phrase="phrase"]')?.focus();
}

function closeRedact() {
  if (redacting?.busy === "apply") return;
  const before = redacting?.before;
  redacting = null;
  redactSheet.close();
  redactSheet.innerHTML = "";
  giveBack(before);
}

function typeRedact(value) {
  if (!redacting || redacting.busy === "apply") return;
  Object.assign(redacting, { phrase: value, preview: null, sure: false, error: "", done: null, busy: "", request: redacting.request + 1 });
  drawRedact();
}

function redactFoot() {
  const x = redacting;
  const error = x.error ? `<p class="note err" role="alert">${esc(x.error)}</p>` : "";
  if (x.done) {
    const left = x.done.left?.length ? `<p class="note err">Some files remain. Check whether another meeting uses them before deleting anything.</p><ul>${x.done.left.map((path) => `<li>${esc(path)}</li>`).join("")}</ul>` : "";
    const kept = x.done.kept?.length ? `<p class="note">Local assistant sessions still present for ${x.done.kept.map(esc).join(", ")}. Remove them in the assistant.</p>` : "";
    const pages = x.done.pages?.said ? `<p class="note">${esc(x.done.pages.said)}</p>` : "";
    return `${error}<p class="note" role="status"><b>${esc(x.done.message || "The words were removed from this meeting.")}</b></p>${left}${kept}${pages}<p class="note">Check exported, published and provider copies separately.</p><div class="acts"><button type="button" class="btn pri" data-redact="close">Done</button></div>`;
  }
  const ready = x.preview?.token && x.preview.matches > 0;
  const sure = ready ? `<label class="sh-to"><input type="checkbox" class="check" data-redact-sure="sure"${x.sure ? " checked" : ""}${x.busy ? " disabled" : ""}><span>I understand the changes above, including deleting this meeting’s entire retained audio and clearing its title, speaker labels, typed notes, generated notes and chat. This cannot be undone.</span></label>` : "";
  return `${error}${sure}<div class="acts"><button type="button" class="btn del" data-redact="apply"${!ready || !x.sure || x.busy ? " disabled" : ""}>${x.busy === "apply" ? "Removing…" : "Remove permanently"}</button><button type="button" class="btn" data-redact="close"${x.busy === "apply" ? " disabled" : ""}>Cancel</button></div>`;
}

function drawRedact() {
  const x = redacting;
  if (!x) return;
  const view = x.preview;
  const contents = view ? `<p class="note" role="status"><b>${fmt(view.matches)} ${view.matches === 1 ? "match" : "matches"}</b>. Each matching phrase becomes [removed].</p>
      <div class="rd-text" role="region" aria-label="Transcript after removal" tabindex="0">${esc(view.text)}</div>
      <h3>What changes on this computer</h3><ul>${(view.effects || []).map((effect) => `<li>${esc(effect)}</li>`).join("")}</ul>
      ${view.files?.length ? `<details><summary>Local files to delete, ${fmt(view.files.length)}</summary><ul>${view.files.map((file) => `<li>${esc(file)}</li>`).join("")}</ul></details>` : ""}
      <p class="note"><b>Other copies need your attention.</b> ${esc(view.warning || "Exported files, provider copies and other backups can still contain the words.")}</p>
      ${view.pages?.said ? `<p class="note err">${esc(view.pages.said)}</p>` : ""}` : x.busy === "preview" ? '<p class="note" role="status">Checking the saved meeting…</p>' : "";
  draw(redactSheet.querySelector('[data-part="redact-preview"]'), contents, { now: true });
  draw(redactSheet.querySelector('[data-part="redact-foot"]'), redactFoot(), { now: true });
  const preview = redactSheet.querySelector('[data-redact="preview"]');
  if (preview) preview.disabled = Boolean(x.busy || x.done || !x.phrase.trim());
  const field = redactSheet.querySelector('[data-redact-phrase="phrase"]');
  if (field) field.disabled = Boolean(x.busy === "apply" || x.done);
  const close = redactSheet.querySelector('[data-redact="close"]');
  if (close) close.disabled = x.busy === "apply";
}

async function previewRedact() {
  const x = redacting;
  if (!x || x.busy || x.done || !x.phrase.trim()) return;
  Object.assign(x, { preview: null, sure: false, busy: "preview", error: "" });
  const request = ++x.request;
  drawRedact();
  try {
    const answer = await sendJson("/api/meeting/redact/preview", "POST", { id: x.id, phrase: x.phrase }, { within: 10000 });
    if (redacting !== x || request !== x.request) return;
    x.preview = answer;
  } catch (error) {
    if (redacting !== x || request !== x.request) return;
    x.error = error.message;
  }
  x.busy = "";
  drawRedact();
  tellReader(x.preview ? `${x.preview.matches} matches. Review the changes before confirming.` : x.error);
}

function forgetRedactedView(item) {
  const { id } = item;
  savedContentRevision += 1;
  forgetListeningPlace(id);
  forgetPin(id);
  cannot("Sensitive words were removed permanently, which cannot be undone");
  replaceEverywhere(item);
  S.drafts.delete(id);
  window.clearTimeout(S.mine.get(id)?.timer);
  S.mine.delete(id);
  S.lineDrafts.delete(id);
  S.proofs.delete(id);
  wordTimes.delete(id);
  if (listening.item?.id === id) Object.assign(listening, { item: null, lines: [], on: -1, word: -1 });
  S.peaks.delete(id);
  if (S.playerFor === id) {
    stopAudio();
    if (S.playerUrl) URL.revokeObjectURL(S.playerUrl);
    S.playerUrl = "";
    S.playerFor = null;
    nodes.player.removeAttribute("src");
    nodes.player.load?.();
  }
  if (S.chat.target?.transcript_id === id) {
    chatGen += 1;
    window.clearTimeout(chatTimer);
    S.chat = { ...CHAT_EMPTY };
  }
  askAnew();
  P.words.delete(id);
  if (S.at?.id === id) S.at = null;
  if (S.heard?.id === id) S.heard = null;
  if (S.passage?.id === id) S.passage = null;
  Object.assign(S, { compare: null, again: null, spoken: null, learned: null, replacing: null, recall: null, recent: null });
  S.todos.items = null;
  S.mtgIn = { ...S.mtgIn, items: null, page: null, older: null };
  S.day = { first: S.day.first, days: S.day.days, loaded: false, out: new Set(), added: new Set(), open: new Set() };
  S.year.data = null;
  S.insights.clear();
  staleLists();
  forgetFind();
  loadStats();
  updatePage();
}

async function applyRedact() {
  const x = redacting;
  if (!x || x.busy || !x.sure || !x.preview?.token || !(x.preview.matches > 0)) return;
  if (redactWorkWaits(x.id)) {
    x.error = "This meeting has work in progress. Finish it and preview the changes again.";
    x.preview = null;
    x.sure = false;
    drawRedact();
    return;
  }
  const body = { id: x.id, phrase: x.phrase, token: x.preview.token, confirm: true };
  Object.assign(x, { busy: "apply", error: "" });
  drawRedact();
  redactSheet.focus();
  try {
    x.done = await sendJson("/api/meeting/redact", "POST", body, { within: 30000 });
    forgetRedactedView(x.done.item);
    x.preview = null; // the preview itself contains the former transcript
    x.phrase = "";
    redactSheet.querySelector('[data-redact-phrase="phrase"]').value = "";
  } catch (error) {
    x.error = error.body ? error.message : `${error.message}. The result is uncertain. Check the meeting and preview again before taking further action.`;
    x.preview = null;
    x.sure = false;
    x.phrase = "";
    redactSheet.querySelector('[data-redact-phrase="phrase"]').value = "";
    // A cleanup failure can return a structured error after the transcript was
    // changed. Re-read once without sending a second destructive request.
    try {
      const { item } = await getJson(`/api/transcripts/${x.id}`, { within: 8000 });
      if (item?.id !== x.id) throw new Error("Meeting unavailable");
      const previous = shownItem();
      if (previous?.id !== x.id || previous.text !== item.text ||
          previous.metadata?.redacted !== item.metadata?.redacted) forgetRedactedView(item);
    } catch {
      // If we cannot verify the result, do not leave playable audio or old text
      // behind the dialog. A fresh load restores the actual saved version.
      forgetRedactedView({ id: x.id, mode: "meeting", status: "saved", text: "", metadata: {} });
      x.error += " The meeting could not be refreshed. Reopen it to check the result.";
    }
  }
  x.busy = "";
  if (redacting !== x) return;
  drawRedact();
  redactSheet.querySelector(`[data-redact="${x.done ? "close" : "preview"}"]`)?.focus();
}

redactSheet.addEventListener("click", (event) => {
  if (event.target === redactSheet) return closeRedact();
  const button = event.target.closest?.("[data-redact]");
  if (!button || button.disabled || !redacting) return;
  const action = button.dataset.redact;
  if (action === "close") closeRedact();
  else if (action === "preview") previewRedact();
  else if (action === "apply") applyRedact();
});
redactSheet.addEventListener("input", (event) => {
  if (event.target.dataset?.redactPhrase) typeRedact(event.target.value);
});
redactSheet.addEventListener("change", (event) => {
  if (!redacting || !event.target.dataset?.redactSure) return;
  redacting.sure = Boolean(event.target.checked);
  drawRedact();
});
redactSheet.addEventListener("cancel", (event) => {
  event.preventDefault();
  closeRedact();
});
redactSheet.addEventListener("keydown", (event) => {
  event.stopPropagation();
  if (event.key === "Escape") {
    event.preventDefault();
    closeRedact();
  } else if (event.key === "Enter" && event.target.dataset?.redactPhrase && !event.isComposing) {
    event.preventDefault();
    previewRedact();
  }
});
