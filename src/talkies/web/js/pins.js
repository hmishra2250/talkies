"use strict";

// Keep only the current window's index. The saved pin references the original, so a correction
// follows it home and unpinning never changes the recording. Never put its label in preferences.
let pinsAsked = 0;
let pinsSaving = false;
let pinsExpanded = false;

function canPin(item) {
  const meta = item?.metadata;
  return Boolean(item && ["dictation", "note", "meeting"].includes(item.mode) &&
    ["saved", "pasted"].includes(item.status) && !meta?.private && !meta?.guard &&
    !(meta?.transform?.fallback && meta.transform.guard));
}

const isPinned = (id) => S.pins.some((pin) => pin.id === id);
const pinLabel = (item) => isPinned(item?.id) ? "Unpin from Home" : "Pin to Home";

function pinButton(item) {
  if (!canPin(item) || S.editing) return "";
  const label = pinLabel(item);
  const first = !S.pins.length;
  const hint = first ? "Pin to Home and show a preview there" : label;
  return `<button type="button" class="pin-toggle" data-action="pin-toggle" data-id="${item.id}" aria-pressed="${isPinned(item.id)}" aria-label="${hint}" title="${hint}">${svg("pin")}${first ? "<span>Pin to Home</span>" : ""}</button>`;
}

function homePins() {
  if (!S.pins.length) return "";
  const more = S.pins.length > 4 ? `<button type="button" class="link" data-action="pin-expand" aria-expanded="${pinsExpanded}">${pinsExpanded ? "Show fewer" : `Show all ${S.pins.length}`}</button>` : "";
  const rows = S.pins.slice(0, pinsExpanded ? undefined : 4).map((pin) => {
    const label = esc(pin.label);
    const kind = { dictation: "Dictation", meeting: "Meeting", note: "Voice note" }[pin.mode];
    const icon = { dictation: "kbd", meeting: "people", note: "note" }[pin.mode];
    return `<li><button type="button" class="pin-open" data-action="pin-open" data-id="${pin.id}" title="${label}">
      ${svg(icon)}<span><strong>${label}</strong><small>${kind} · ${esc(whenLong(pin.created_at))}</small></span></button>
      <button type="button" class="btn pin-copy" data-action="pin-copy" data-id="${pin.id}" title="Copy the full saved text" aria-label="Copy full text of ${label}">Copy</button>
      <button type="button" class="pin-remove" data-action="pin-remove" data-id="${pin.id}" aria-label="Unpin ${label} from Home" title="Unpin from Home">${svg("pin")}</button></li>`;
  });
  return `<div class="sh"><h2>Pinned</h2>${more}</div><ul class="grp pins">${rows.join("")}</ul>`;
}

// A Home poll or an older page must never undo a newer pin, unpin, edit or privacy change.
function takePins(asked, pins) {
  if (asked !== pinsAsked || pinsSaving || !Array.isArray(pins)) return;
  S.pins = pins;
  if (pins.length <= 4) pinsExpanded = false;
}

async function loadPins() {
  if (pinsSaving) return;
  const asked = ++pinsAsked;
  try {
    const { pins } = await getJson("/api/home/pins");
    takePins(asked, pins);
  } catch (error) {
    if (error.body?.auth) takePins(asked, []);
  }
}

function forgetPin(id) {
  pinsAsked++;
  S.pins = S.pins.filter((pin) => pin.id !== id);
}

function pinSourceChanged(before, item) {
  if (!canPin(item)) return forgetPin(item.id);
  if (!before || (before.text === item.text && before.metadata?.title === item.metadata?.title &&
      before.metadata?.calendar?.title === item.metadata?.calendar?.title)) return;
  // Drop stale preview text even if the service goes away before the next read.
  const pinned = isPinned(item.id);
  forgetPin(item.id);
  if (pinned) loadPins().then(() => {
    if (S.page === "home") paint("home-pins", homePins());
    else if (showsItem() && shownItem()?.id === item.id) updateHistory();
  });
}

async function setPin(id, pinned) {
  if (pinsSaving) return;
  pinsSaving = true;
  const asked = ++pinsAsked;
  const index = S.pins.findIndex((pin) => pin.id === id);
  const page = pageRevision;
  try {
    const result = await sendJson("/api/home/pin", "POST", { id, pinned });
    pinsSaving = false;
    if (asked !== pinsAsked) await loadPins();
    else takePins(asked, result.pins);
    if (page !== pageRevision) {
      if (S.page === "home") paint("home-pins", homePins());
      return;
    }
    if (S.page === "home") {
      paint("home-pins", homePins());
      const rows = region("home-pins")?.querySelectorAll('[data-action="pin-open"]') || [];
      (rows[Math.min(index, rows.length - 1)] || region("home-recent")?.querySelector("button"))?.focus();
    } else if (showsItem() && shownItem()?.id === id) {
      updateHistory();
      nodes.page.querySelector('.pin-toggle[data-action="pin-toggle"]')?.focus({ preventScroll: true });
    }
    if (isPinned(id) === pinned) showToast(pinned ? "Pinned to Home" : "Unpinned from Home");
  } catch (error) {
    if (error.body?.auth) S.pins = [];
    showToast(error.message, "error");
  } finally {
    pinsSaving = false;
  }
}

async function copyPin(id) {
  const pin = S.pins.find((entry) => entry.id === id);
  if (!pin) return;
  try {
    await sendJson("/api/panel/pins/copy", "POST", { id, created_at: pin.created_at, shown: pin.label });
    showToast("Full text copied");
  } catch (error) {
    showToast(error.message, "error");
    await loadPins();
    if (S.page === "home") paint("home-pins", homePins());
  }
}

async function openPin(id) {
  const pin = S.pins.find((entry) => entry.id === id);
  if (!pin) return;
  const page = pageRevision;
  try {
    const { item } = await getJson(`/api/transcripts/${id}`);
    if (page !== pageRevision || !isPinned(id)) return;
    if (!canPin(item) || item.id !== id || item.created_at !== pin.created_at) {
      forgetPin(id);
      throw new Error("This recording is no longer available on Home.");
    }
    replaceItem(item);
    await openItem(id, null, item);
  } catch (error) {
    await loadPins();
    if (S.page === "home") paint("home-pins", homePins());
    showToast(error.message, "error");
  }
}
