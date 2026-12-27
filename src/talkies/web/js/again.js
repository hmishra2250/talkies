"use strict";

/* Transcribe again, in History (again.py): a dictation's or a voice note's recording heard anew, a
   dictation in the mode picked beside the button. Who would get the words is said before it is
   pressed. What replaces a text the user corrected is asked about here too, and the text from
   before can be put back. */

// The user's own work: corrected by hand, or edited by voice (earlier_text.corrected).
function corrected(item) {
  const e = item.metadata?.spoken_edit;
  return Boolean(item.edited || (e && !e.undone));
}

function canAgain(item) {
  return ["dictation", "note"].includes(item.mode) && Boolean(item.audio_path) && !["failed", "cancelled"].includes(item.status) && !item.metadata?.private;
}

// What the service offers for the item shown: asked for once it is shown, and again after a change.
async function loadAgain(item) {
  if (!item || !canAgain(item) || S.again?.id === item.id) return;
  const mine = { id: item.id, offered: false, modes: [], mode: "" };
  S.again = mine;
  try {
    const found = await getJson(`/api/transcripts/${item.id}/again`);
    if (S.again !== mine) return;
    const made = found.modes.find((mode) => mode.made_in);
    Object.assign(mine, { offered: found.offered, modes: found.modes, mode: made?.name || "" });
  } catch {
    return; // no button: the rest of the item is shown all the same
  }
  if (showsItem()) updateHistory();
}

function againRow(item, busy) {
  const a = S.again;
  if (a?.id !== item.id || !a.offered || !canAgain(item)) return "";
  const select = a.modes.length
    ? `<label class="again-in">in <select class="field sel" data-input="again-mode" aria-label="Mode to transcribe it again in"${busy ? " disabled" : ""}>${a.modes
      .map((mode) => `<option value="${esc(mode.name)}"${mode.name === a.mode ? " selected" : ""}>${esc(mode.name)}</option>`)
      .join("")}</select></label>`
    : "";
  return `<div class="acts again"><button type="button" class="btn" data-action="again"${busy ? " disabled" : ""}>${busy ? "Transcribing…" : "Transcribe again"}</button>${select}</div>${againNotice(a)}${replaceCard(item, "again")}${spokenCard(item, busy)}`;
}

// Who rewrites it in the mode picked, and where the words go.
function againNotice(a) {
  const rewrite = a.modes.find((mode) => mode.name === a.mode)?.rewrite;
  if (!rewrite) return "";
  const what = { mode: rewrite.name, transform: rewrite.name, polish: "Polished" }[rewrite.kind] || `Your rewrite for ${rewrite.name}`;
  let said;
  if (rewrite.cant) said = `${what} rewrites it with ${rewrite.by}, which can’t be done now: ${rewrite.cant.charAt(0).toLowerCase()}${rewrite.cant.slice(1)}. Nothing leaves this computer.`;
  else if (rewrite.to) said = `${what} rewrites it with ${rewrite.by}: your words go to ${rewrite.to}.`;
  else said = `${what} rewrites it with the model on this computer.`;
  return `<p class="why">${esc(said)}</p>`;
}

// The rewrite didn't come, and the text now is a model's: kept, unless the user wants their words.
function spokenCard(item, busy) {
  if (S.spoken?.id !== item.id) return "";
  return `<div class="side-note"><p class="note">${esc(S.spoken.why)}.</p><div class="acts" style="margin:0"><button type="button" class="btn" data-action="as-spoken"${busy ? " disabled" : ""}>Use the words as spoken</button><button type="button" class="btn" data-action="as-spoken-no">Keep the text</button></div></div>${replaceCard(item, "as-spoken")}`;
}

// Transcribed again: the text before is kept, and can be put back; then the new one is.
function earlierNote(item, busy) {
  const before = item.metadata?.before;
  if (!before || item.mode === "meeting" || item.metadata?.redacted || item.status === "cancelled") return "";
  const made = before.mode ? `, made in ${esc(before.mode)},` : "";
  const yours = before.corrected ? " with your corrections" : "";
  const said = before.newer
    ? "This is the text from before the recording was transcribed again."
    : `The recording was transcribed again. The text before${made} is kept${yours}.`;
  const versions = Array.isArray(before.versions) ? `<details class="earlier-versions"><summary>Earlier versions (${before.versions.length})</summary><p class="why">Kept locally with this recording. Restoring replaces the current text. Up to five versions are kept.</p>${before.versions.map((v, i) => `<p class="why"><span>${esc(v.saved_at ? new Date(v.saved_at).toLocaleString() : "Earlier text")} · ${esc(v.model || "Model not recorded")}${v.mode ? ` · ${esc(v.mode)}` : ""}${v.corrected ? " · Your corrections" : ""}</span> <button type="button" class="link" data-action="put-back-version" data-version="${esc(v.key)}"${busy ? " disabled" : ""}>Restore version ${i + 1}</button></p>`).join("")}</details>` : "";
  return `<p class="why">${said} <button type="button" class="link" data-action="put-back"${busy ? " disabled" : ""}>${before.newer ? "Use the new text" : "Put it back"}</button></p>${versions}${replaceCard(item, "put-back")}`;
}

// Asked in the page before a text the user corrected is replaced.
function replaceCard(item, action) {
  if (S.replacing?.id !== item.id || S.replacing.action !== action) return "";
  const kept = item.mode === "meeting" ? "Yours can’t be put back afterwards." : "Yours is kept, and you can put it back.";
  return `<div class="side-note" role="alertdialog" aria-label="Replace your text"><p class="note"><b>Replace the text you corrected?</b> ${kept}</p><div class="acts" style="margin:0"><button type="button" class="btn${item.mode === "meeting" ? " del" : ""}" data-action="replace-confirm"${S.busy.has(item.id) ? " disabled" : ""}>Replace it</button><button type="button" class="btn" data-action="replace-cancel">Cancel</button></div></div>`;
}

// What replaces an item's text: "again", "as-spoken", "compare-use" (another model's words) or
// "put-back" (the text before). One the user corrected is replaced only once ``agreed``.
async function replaceText(item, action, agreed = false, version = "") {
  if (action === "retry") return retry(item, S.replacing?.id === item.id ? S.replacing.model || "" : "", agreed);
  if (corrected(item) && !agreed) {
    S.replacing = { id: item.id, action, version };
    updateHistory();
    return;
  }
  S.replacing = null;
  const model = S.compare?.model;
  const picked = S.again?.id === item.id ? S.again : null;
  const mode = S.spoken?.id === item.id && action === "as-spoken" ? S.spoken.mode : picked?.mode;
  // What the page shows of it: if it has changed since, nothing is replaced.
  const body = { shown: item.shown, ...(agreed ? { replace_corrected: true } : {}) };
  if (action === "put-back" && version) body.version = version;
  if (action === "compare-use") body.model = model;
  else if (action !== "put-back" && mode) {
    body.mode = mode;
    if (action === "as-spoken") body.as_spoken = true;
    // The company named in the notice shown: the words go to no other.
    const to = picked?.modes.find((entry) => entry.name === mode)?.rewrite?.to;
    if (to && action === "again") body.sends_to = to;
  }
  S.spoken = null;
  await withBusy(item, async () => {
    let shown;
    try {
      shown = (await sendJson(`/api/transcripts/${item.id}/${action === "put-back" ? "put-back" : "retry"}`, "POST", body)).item;
    } finally {
      S.again = null; // the mode it is in now, and who edits text now: asked for afresh
    }
    replaceItem(shown);
    S.insights.clear();
    if (item.mode === "meeting") S.meetings = null;
    if (action === "compare-use") S.compare = null;
    if (shown.as_spoken) S.spoken = { id: item.id, mode, why: shown.unchanged, agreed };
    else {
      const [said, tone] = replacedToast(shown, action, model);
      // A meeting keeps no earlier text (earlier_text.py), and was asked about if it was corrected.
      if (item.mode === "meeting" && !shown.unchanged) cannot("A meeting that was transcribed again keeps no earlier text");
      if (!didText(shown, said, "The text is as it was", { quiet: tone === "error" }) || tone === "error") showToast(said, tone);
    }
  });
}

function replacedToast(item, action, model) {
  if (item.note_error) return [item.note_error, "error"];
  if (item.unchanged) return [item.unchanged];
  if (action === "put-back") return ["Put back"];
  if (action === "compare-use") return [`Now using what ${model} heard`];
  const words = `Transcribed ${item.words} ${plural(item.words, "word")}`;
  const missed = action === "again" && item.metadata?.transform?.fallback;
  return [missed ? `${words}. Not rewritten: ${missed.charAt(0).toLowerCase()}${missed.slice(1)}` : words];
}
