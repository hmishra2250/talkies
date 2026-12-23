"use strict";

/* ---------- actions ---------- */

// ``at``: the line to show it at (a citation's): { start, end, speaker, quote, kind }.
async function openItem(id, at = null) {
  const shown = S.hist.filter === "all" && !S.hist.query && S.hist.loaded && !S.hist.stale;
  S.at = at && { ...at, id, fresh: true };
  S.sel = id;
  S.hist.filter = "all";
  S.hist.query = "";
  if (!shown || !S.hist.items.some((item) => item.id === id)) {
    try {
      const response = await getJson(`/api/transcripts/${id}`);
      await loadHistory({ reset: true });
      // History is fresh now: opening it must not load the first page again, which would drop
      // an older item added here and select the newest dictation in its place.
      S.hist.stale = false;
      if (!S.hist.items.some((item) => item.id === id)) S.hist.items.unshift(response.item);
    } catch (error) {
      showToast(error.message, "error");
    }
  }
  S.sel = id;
  S.arriving = S.page === "history" ? "" : S.page;
  go("history");
}

// Back, from a detail page in a narrow window: the shell's Back button and the page's own.
function goBack() {
  if (S.page === "left") {
    go(S.backTo || "settings");
    return true;
  }
  const item = reading();
  if (!item) return false;
  // Leaving would drop a correction not yet saved, and neither shell can show the page's
  // confirm(): it stays, with what was typed, until it is saved or cancelled.
  if (S.editing && S.draft?.id === item.id && S.draft.text !== item.text) {
    showToast("Save or cancel the correction first");
    return true;
  }
  if (S.backTo) {
    go(S.backTo);
    return true;
  }
  S.reading = false;
  S.editing = false;
  updateHistory();
  renderHeader();
  return true;
}

// A meeting's voices are told apart in the minute after it ends: show them when they are.
let voicesTimer = null;
function watchVoices(id) {
  if (voicesTimer) return;
  voicesTimer = setTimeout(async () => {
    voicesTimer = null;
    try {
      const response = await getJson(`/api/transcripts/${id}`);
      replaceItem(response.item);
      if (S.page === "history") updateHistory();
    } catch {
      /* the next render tries again */
    }
  }, 3000);
}

function replaceItem(updated) {
  const index = S.hist.items.findIndex((item) => item.id === updated.id);
  if (index >= 0) S.hist.items[index] = updated;
}

async function withBusy(item, work) {
  S.busy.add(item.id);
  updateHistory();
  try {
    await work();
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    S.busy.delete(item.id);
    updateHistory();
  }
}

async function copyItem(item, what = "text") {
  await withBusy(item, async () => {
    // The service puts the text on the system clipboard, which works in every shell.
    await sendJson(`/api/transcripts/${item.id}/paste`, "POST", what === "text" ? {} : { what });
    const copied = { notes: "Notes copied", shadow: "Shadow version copied" }[what] || "Copied";
    showToast(`${copied}. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  });
}

async function saveEdit(item) {
  const draft = nodes.page.querySelector('[data-input="draft"]');
  const text = draft ? draft.value : item.text;
  if (!text.trim()) {
    showToast("A transcript can’t be empty", "error");
    return;
  }
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}`, "PATCH", { text });
    replaceItem(response.item);
    // Words fixed by hand that the dictionary could get right next time.
    S.learned = response.learned?.length ? { id: item.id, pairs: response.learned } : null;
    S.editing = false;
    S.insights.clear();
    // History has it; the Markdown note may not (a full disk, a read-only folder): say so.
    if (response.item.note_error) showToast(response.item.note_error, "error");
    else showToast("Saved");
  });
}

async function setStatus(item, status) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/status`, "POST", { status });
    replaceItem(response.item);
    S.insights.clear();
    showToast(status === "cancelled" ? "Discarded. It no longer counts in your stats or in Ask." : "Restored");
    await loadStats();
  });
}

async function deleteItem(item) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/delete`, "POST", {});
    S.deleting = null;
    S.hist.items = S.hist.items.filter((candidate) => candidate.id !== item.id);
    if (S.sel === item.id) S.sel = S.hist.items[0]?.id ?? null;
    S.insights.clear();
    // Meetings and Voice notes list it too: they load afresh when next shown.
    S.meetings = null;
    S.notes = null;
    showToast(response.message || "Deleted permanently", response.left?.length ? "error" : "ok");
    await loadStats();
  });
}

// This meeting becomes the end of the one before it, whose title, notes and place it keeps.
async function joinParts(id, first) {
  if (S.busy.has(id)) return;
  S.busy.add(id);
  updatePage();
  try {
    await sendJson("/api/meeting/join", "POST", { transcript_id: id });
    S.meetings = null;
    S.insights.clear();
    showToast("Joined with the part before it");
    S.busy.delete(id);
    S.hist.stale = true; // the list still has the two
    await openItem(first);
    await loadStats();
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    S.busy.delete(id);
    updatePage();
  }
}

async function retry(item) {
  await withBusy(item, async () => {
    let response;
    try {
      response = await sendJson(`/api/transcripts/${item.id}/retry`, "POST", {});
    } catch (error) {
      try {
        const latest = await getJson(`/api/transcripts/${item.id}`);
        replaceItem(latest.item);
      } catch {
        // Keep the saved recording visible if the service is unavailable.
      }
      throw error;
    }
    replaceItem(response.item);
    S.hist.stale = true;
    if (S.hist.filter === "failed" || S.hist.filter.startsWith("recovery:") || S.hist.filter === "status:failed") {
      await loadHistory();
    } else if (item.status === "failed" && S.hist.recoveryCounts) {
      // Keep the recovered transcript in view, including on older pages.
      try {
        const latest = await getJson("/api/history?limit=1&recovery=all");
        S.hist.recoveryCounts = latest.recovery_counts || null;
      } catch { S.hist.recoveryCounts = null; }
    }
    for (const list of [S.meetings || [], S.notes || []]) {
      const at = list.findIndex((entry) => entry.id === item.id);
      if (at >= 0) list[at] = response.item;
    }
    S.insights.clear();
    const words = response.item.words || 0;
    if (response.item.note_error) showToast(response.item.note_error, "error");
    else showToast(words ? `Transcribed ${words} ${plural(words, "word")}` : "No text returned. The recording is saved for retry.", words ? "ok" : "error");
    await loadStats();
  });
}

// What replaces an item's text: "compare-use" (another model's) or "put-back" (the one from before
// it was transcribed again). A text the user corrected is replaced only once ``agreed``.
async function replaceText(item, action, agreed = false) {
  if (corrected(item) && !agreed) {
    S.replacing = { id: item.id, action };
    updateHistory();
    return;
  }
  S.replacing = null;
  const model = S.compare?.model;
  const body = agreed ? { replace_corrected: true } : {};
  await withBusy(item, async () => {
    const path = `/api/transcripts/${item.id}/${action === "put-back" ? "put-back" : "retry"}`;
    const response = await sendJson(path, "POST", action === "compare-use" ? { ...body, model } : body);
    replaceItem(response.item);
    S.insights.clear();
    if (action === "compare-use") S.compare = null;
    if (response.item.note_error) showToast(response.item.note_error, "error");
    else showToast(action === "compare-use" ? `Now using what ${model} heard` : "Put back");
  });
}

async function transformItem(item, action) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/transform`, "POST", { action });
    replaceItem(response.item);
    S.insights.clear();
    const t = response.item?.metadata?.transform;
    if (action === "retry" && t?.fallback && t.guard) showToast("Kept your words again");
    else showToast({ retry: "Rewritten again", use: "Using the model’s version" }[action] || "Back as you said it");
  });
}

async function updateReplacement(phrase, replacement) {
  const state = region("dict-state");
  try {
    const response = await sendJson("/api/replacements", "POST", { phrase, replacement });
    S.settings = response.settings || S.settings;
    if (state) state.textContent = replacement ? `Added ${replacement}` : "Removed";
    renderNav();
    updateDictionary();
    return true;
  } catch (error) {
    if (state) state.textContent = error.message;
    return false;
  }
}

async function startCapture(button) {
  button.disabled = true;
  S.capture = "Press the key you want to use";
  paintCapture();
  try {
    const response = await sendJson("/api/hotkey/capture", "POST", {});
    let capture = response.capture || response;
    for (let i = 0; i < 30 && !captureDone(capture); i += 1) {
      await sleep(700);
      capture = (await getJson("/api/hotkey/capture")).capture || {};
    }
    if (!captureDone(capture)) S.capture = "No key press detected. Try again.";
  } catch (error) {
    S.capture = `Can’t detect keys: ${error.message}`;
  }
  button.disabled = false;
  paintCapture();
}

function captureDone(capture) {
  if (capture.binding) {
    const input = nodes.page.querySelector('[data-input="binding"]');
    if (input) input.value = capture.binding;
    S.capture = `Detected ${describeBinding(capture.binding)}. Save to use it.`;
    return true;
  }
  if (capture.error || capture.supported === false || capture.state === "error") {
    S.capture = capture.error || capture.message || "Key detection isn’t supported in this session";
    return true;
  }
  if (capture.state === "timeout") {
    S.capture = "No key press detected. Try again.";
    return true;
  }
  return false;
}

async function saveKey(button) {
  const input = nodes.page.querySelector('[data-input="binding"]');
  const binding = input?.value.trim();
  if (!binding) {
    S.capture = "Choose a key first";
    paintCapture();
    return;
  }
  button.disabled = true;
  try {
    const response = await sendJson("/api/hotkey", "PUT", { binding });
    S.hotkey = response.hotkey || S.hotkey;
    S.capture = "Saved";
    showToast(`Talk key set to ${describeBinding(binding)}`);
    const talk = region("talk-key");
    if (talk) delete talk.dataset.sig;
    updateShortcuts();
    renderStatus();
  } catch (error) {
    S.capture = error.message;
    paintCapture();
  }
  button.disabled = false;
}
