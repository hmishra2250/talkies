"use strict";

/* ---------- actions ---------- */

// ``at``: the line to show it at (a citation's): { start, end, speaker, quote, kind }.
async function openItem(id, at = null, item = knownItem(id)) {
  if (!item) {
    try {
      item = (await getJson(`/api/transcripts/${id}`)).item;
    } catch (error) {
      showToast(error.message, "error");
    }
  }
  if (item?.mode === "meeting") {
    openMeeting(item, at);
    return;
  }
  // A voice note has a place of its own, among the others; whatever else was said is in History.
  const page = item?.mode === "note" ? "notes" : "history";
  const all = page === "notes" ? "note" : "all";
  useList(page);
  if (page === "notes" && item.status === "cancelled") S.thrownOpen = true;
  const shown = S.hist.filter === all && !S.hist.query && historySearch() === "" && S.hist.loaded && !S.hist.stale;
  clearHistScope();
  S.at = at && { ...at, id, fresh: true };
  S.sel = id;
  S.hist.filter = all;
  S.hist.query = "";
  if (item && (!shown || !S.hist.items.some((one) => one.id === id))) {
    await loadHistory({ reset: true });
    // History is fresh now: opening it must not load the first page again, which would drop
    // an older item added here and select the newest dictation in its place.
    S.hist.stale = false;
    if (!S.hist.items.some((one) => one.id === id)) S.hist.items.unshift(item);
  }
  S.sel = id;
  const opened = S.hist.items.find((item) => item.id === id);
  if (opened) wentToItem(opened);
  S.arriving = S.page === page ? "" : S.page;
  S.landing = id;
  go(page);
}

// Back, from a detail page in a narrow window: the shell's Back button and the page's own.
function goBack() {
  if (S.page === "left") {
    go(S.backTo || "settings");
    return true;
  }
  if (S.page === "help") {
    go(S.backTo || "home");
    return true;
  }
  if (S.page === "things") {
    go("settings");
    return true;
  }
  if (["todos", "day", "year"].includes(S.page)) {
    go("home");
    return true;
  }
  if (S.page === "meeting") {
    leaveMeeting();
    return true;
  }
  const item = reading();
  if (!item) return false;
  if (S.backTo) {
    go(S.backTo);
    return true;
  }
  S.reading = false;
  leaveEditing();
  updateHistory();
  renderHeader();
  nodes.scroller.scrollTop = S.listTop || 0; // the list as it was left, on the row it was left from
  focusRow();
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
      if (showsItem()) updateHistory();
    } catch {
      /* the next render tries again */
    }
  }, 3000);
}

function replaceItem(updated) {
  const old = knownItem(updated.id);
  if (!canResumeListening(updated) || (old && (old.text !== updated.text || listeningIdentity(old) !== listeningIdentity(updated)))) forgetListeningPlace(updated.id);
  refreshRecent(updated);
  pinSourceChanged(old, updated);
  if (S.meeting?.id === updated.id) S.meeting.item = updated;
  for (const list of everyList()) {
    const at = list.findIndex((item) => item.id === updated.id);
    if (at >= 0) list[at] = updated;
  }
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
  try {
    // The service puts the text on the system clipboard, which works in every shell.
    await sendJson(`/api/transcripts/${item.id}/paste`, "POST", what === "text" ? {} : { what });
    if (what === "text" && deliveryFailed(item)) await loadRecall();
    const copied = { notes: "Notes copied", mine: "Your notes copied", shadow: "Shadow version copied", looked: "Shorter version copied" }[what] || shapeCopied(what.replace("shape:", ""));
    showToast(`${copied}. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function saveEdit(item) {
  const draft = nodes.page.querySelector('[data-input="draft"]');
  const text = draft ? draft.value : item.text;
  if (!text.trim()) {
    showToast("A transcript can’t be empty", "error");
    return;
  }
  await withBusy(item, async () => {
    const shown = S.drafts.get(item.id)?.shown ?? item.shown;
    const response = await sendJson(`/api/transcripts/${item.id}`, "PATCH", { text, shown });
    replaceItem(response.item);
    const said = didText(response.item, "Saved", "The text is as it was before your correction", { quiet: Boolean(response.item.note_error) });
    // Words fixed by hand that the dictionary could get right next time.
    S.learned = response.learned?.length ? { id: item.id, pairs: response.learned } : null;
    stopEditing(item);
    S.insights.clear();
    // History has it; the Markdown note may not (a full disk, a read-only folder): say so.
    if (response.item.note_error) showToast(response.item.note_error, "error");
    else if (!said) showToast("Saved");
  });
  if (!S.editing) focusRow();
}

async function setStatus(item, status) {
  const was = item.status; // one that failed goes back to being tried again
  await withBusy(item, async () => {
    const { pages } = await changeStatus(item.id, status);
    const [said, undone] = status === "cancelled" ? [S.page === "history" ? "Discarded. It’s kept under Discarded until you delete it." : "Discarded. It no longer counts in your stats or in Ask.", "Restored"] : ["Restored", "Discarded again"];
    did({ item: item.id, said: `${said}${status === "cancelled" ? pagesSaid(pages) : ""}`, undone, back: () => putStatus(item.id, was), again: () => putStatus(item.id, status) });
    if (status === "cancelled" && S.page === "notes") passOver(item.id);
    // A call thrown away is out of sight: back to the list, which it has left.
    if (status === "cancelled" && S.page === "meeting" && S.meeting?.id === item.id) leaveMeeting();
  });
}

async function deleteItem(item) {
  await withBusy(item, async () => {
    if (item.status !== "cancelled") await putStatus(item.id, "cancelled"); // only what is discarded is deleted
    const response = await sendJson(`/api/transcripts/${item.id}/delete`, "POST", {});
    forgetListeningPlace(item.id);
    forgetPin(item.id);
    S.deleting = null;
    cannot("It was deleted permanently, which can’t be undone");
    const rows = inSight();
    const at = rows.findIndex((one) => one.id === item.id);
    if (S.sel === item.id) S.sel = (rows[at + 1] || rows[at - 1] || rows.find((one) => one.id !== item.id))?.id ?? null;
    S.hist.items = S.hist.items.filter((one) => one.id !== item.id);
    if (S.meeting?.id === item.id && S.page === "meeting") leaveMeeting();
    S.insights.clear();
    // Meetings and Voice notes list it too: they load afresh when next shown.
    S.meetings = null;
    staleLists();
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
    forgetPin(id);
    forgetListeningPlace(id);
    forgetListeningPlace(first);
    S.meetings = null;
    S.insights.clear();
    cannot("Two parts joined into one meeting can’t be taken apart");
    showToast("Joined with the part before it");
    S.busy.delete(id);
    staleLists(); // the list still has the two
    await openItem(first);
    await loadStats();
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    S.busy.delete(id);
    updatePage();
  }
}

async function retry(item, model = "", agreed = false) {
  if (corrected(item) && !agreed) {
    S.replacing = { id: item.id, action: "retry", model };
    updateHistory();
    return;
  }
  S.replacing = null;
  await withBusy(item, async () => {
    let response;
    try {
      response = await sendJson(`/api/transcripts/${item.id}/retry`, "POST", { shown: item.shown, ...(model ? { model } : {}), ...(agreed ? { replace_corrected: true } : {}) });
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
    staleLists();
    if (isFailure(S.hist.filter)) {
      await loadHistory();
    } else if (item.status === "failed" && S.hist.recoveryCounts) {
      // Keep the recovered transcript in view, including on older pages.
      try {
        const latest = await getJson("/api/history?limit=1&recovery=all");
        S.hist.recoveryCounts = latest.recovery_counts || null;
      } catch { S.hist.recoveryCounts = null; }
    }
    S.insights.clear();
    const words = response.item.words || 0;
    if (response.item.note_error) showToast(response.item.note_error, "error");
    else showToast(words ? `Transcribed ${words} ${plural(words, "word")}` : "No text returned. The recording is saved for retry.", words ? "ok" : "error");
    await loadStats();
  });
}

async function transformItem(item, action) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/transform`, "POST", { action });
    replaceItem(response.item);
    S.insights.clear();
    const t = response.item?.metadata?.transform;
    if (action === "retry" && t?.fallback && t.guard) return showToast("Kept your words again");
    const said = { retry: "Rewritten again", use: "Using the model’s version" }[action] || "Back as you said it";
    if (!didText(response.item, said, "The text is as it was")) showToast(said);
    return undefined;
  });
}

// A word Talkies suggested after a fix, taken: the Dictionary page says where it came from. Into
// the client's dictionary ``list``, or the user's own.
async function updateReplacement(phrase, replacement, list = "") {
  if (list) return addToList(list, phrase, replacement);
  const before = wordsNow();
  try {
    await changeWords({ set: { [phrase]: replacement }, source: "fix" });
    didWords(before, { said: `Added ${replacement} to your dictionary`, undone: `${replacement} is out of your dictionary`, write: replacement });
    updateDictionary();
    return true;
  } catch (error) {
    showToast(error.message, "error");
    return false;
  }
}

async function addToList(dictionary, phrase, replacement) {
  const add = { set: { [phrase]: replacement }, dictionary };
  try {
    const { was = {} } = await sendJson("/api/words", "POST", add);
    did({
      said: `Added ${replacement} to ${dictionary}`,
      undone: `${replacement} is out of ${dictionary}`,
      back: async () => { await sendJson("/api/words", "POST", { set: was, remove: [phrase], dictionary }); },
      again: async () => { await sendJson("/api/words", "POST", add); },
    });
    return true;
  } catch (error) {
    showToast(error.message, "error");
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
    S.capturedKey = capture.binding; // setup uses it at once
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
  const was = S.hotkey?.binding;
  try {
    await putTalkKey(binding);
    S.capture = "Saved";
    didTalkKey(was, binding);
    updateShortcuts();
  } catch (error) {
    S.capture = error.message;
    paintCapture();
  }
  button.disabled = false;
}

async function putTalkKey(binding) {
  const response = await sendJson("/api/hotkey", "PUT", { binding });
  S.hotkey = response.hotkey || S.hotkey;
  const talk = region("talk-key");
  if (talk) delete talk.dataset.sig;
  renderStatus();
}

function didTalkKey(was, binding) {
  const said = (key) => `Talk key set to ${describeBinding(key)}`;
  if (!was || was === binding) showToast(said(binding));
  else did({ said: said(binding), undone: said(was), back: () => putTalkKey(was), again: () => putTalkKey(binding) });
}
