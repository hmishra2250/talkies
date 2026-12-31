"use strict";

/* ---------- toast and HTTP ---------- */

let toastTimer = null;
let connectionToastShown = false;
const CONNECTION_ERROR = "Talkies isn’t answering";

// Only a native host can confirm that the owner process exited. Leave the DOM in place
// for the unsaved-work check and for selecting/copying drafts, including in dialogs.
let backendStopped = false;
window.talkiesBackendStopped = () => {
  if (backendStopped) return;
  backendStopped = true;
  root.dataset.stopped = "1";
  healthAsked++; // an outstanding health response belongs to the old engine
  savedContentRevision++;
  S.offline = true;
  if (panelView && panelField()) panelSay("Talkies stopped. Copy your text before closing.");
  else if (lookView && lookPart("said")) lookPart("said").textContent = "Talkies stopped. Copy your text before closing.";
  else if (!nativeShell) renderBanner();
};
window.talkiesBackendRestored = () => {
  if (!backendStopped) return;
  backendStopped = false;
  delete root.dataset.stopped;
  // The host reauthenticates and reloads. Only a fresh health response can mark us ready.
};

function guardStoppedPage(event) {
  if (!backendStopped) return;
  event.stopImmediatePropagation();
  if (event.type === "keydown") {
    if (["Tab", "Home", "End", "PageUp", "PageDown"].includes(event.key) || event.key.startsWith("Arrow")) return;
    if ((event.metaKey || event.ctrlKey) && ["a", "c", "w", "q"].includes(event.key.toLowerCase())) return;
  }
  event.preventDefault();
}
for (const type of ["click", "keydown", "submit", "beforeinput", "drop", "cut", "paste", "cancel"]) {
  window.addEventListener(type, guardStoppedPage, true);
}

const TOAST_MS = 2400;
const TOAST_BUTTON_MS = 6000; // long enough to read what happened and reach for the button
const TOAST_BUTTONS = { undo: "Undo", redo: "Redo" };

// ``button``: "undo" or "redo", for what has just been done or taken back (undo.js).
function showToast(text, tone = "ok", button = "") {
  connectionToastShown = tone === "error" && text === CONNECTION_ERROR;
  const offer = button ? { button: TOAST_BUTTONS[button], command: button, keys: undoKeys(button) } : {};
  if (nativePost({ toast: { text, tone, ...offer, ...(button ? { above: footHeight() } : {}) } })) return; // the shell shows it
  window.clearTimeout(toastTimer);
  nodes.toast.hidden = false;
  nodes.toast.dataset.tone = tone;
  // An error stays until it is dismissed or another message takes its place, and is said at once.
  const failed = tone === "error";
  nodes.toast.setAttribute("role", failed ? "alert" : "status");
  nodes.toast.setAttribute("aria-live", failed ? "assertive" : "polite");
  nodes.toast.textContent = text;
  if (failed) nodes.toast.insertAdjacentHTML?.("beforeend", `<button type="button" aria-label="Dismiss" title="Dismiss">${svg("x")}</button>`);
  if (button) nodes.toast.insertAdjacentHTML?.("beforeend", `<button type="button" class="undo" data-action="${button}">${TOAST_BUTTONS[button]} <kbd aria-hidden="true">${undoKeys(button)}</kbd></button>`);
  nodes.toast.style.animation = "none";
  void nodes.toast.offsetWidth;
  nodes.toast.style.animation = "";
  if (!failed) toastTimer = window.setTimeout(endToast, button ? TOAST_BUTTON_MS : TOAST_MS);
}

// An unanswered request can recover while the native window remains open through a restart.
// Only that connection message becomes obsolete. A failed edit still needs its own dismissal.
function clearConnectionToast() {
  if (!connectionToastShown) return;
  connectionToastShown = false;
  if (nativePost({ connectionRestored: true })) return;
  if (nodes.toast.dataset.tone === "error" && nodes.toast.textContent === CONNECTION_ERROR) {
    window.clearTimeout(toastTimer);
    nodes.toast.hidden = true;
  }
}

// For who listens to the page instead of seeing it change: a button that says "Copied" for a moment
// is not read out by itself.
function tellReader(text) {
  if (nodes.told) nodes.told.textContent = text;
}

// How far from the window's foot a message has to stand to leave the item's buttons free, or the
// player's: 0 where there are none.
function footHeight() {
  const top = nodes.page.querySelector(".it-bar, .mt .listen")?.getBoundingClientRect().top;
  return top ? Math.round(window.innerHeight - top) : 0;
}

// It stays while the pointer or the keyboard is on it.
function endToast() {
  if (nodes.toast.matches?.(":hover, :focus-within")) toastTimer = window.setTimeout(endToast, 1000);
  else nodes.toast.hidden = true;
}

// Every request goes by here. Where nobody answers, that is said in the window's own words: the
// browser's differ from one to the next. Such an error has no ``body``, as nothing was refused, and
// what was asked can be asked again (undo.js, my-notes.js).
// ``within``: how long to wait, in milliseconds, where no answer is an answer too.
async function reach(path, options, within = 0) {
  // Timers and autosave can run independently of clicks. A browser tab has only the
  // health check to go by, so keep its retry path alive while blocking stale writes.
  const disconnectedTab = !nativeShell && !nativeMac && S.offline && !startingAgain();
  if (backendStopped || (disconnectedTab && options?.method && options.method !== "GET")) throw new Error(CONNECTION_ERROR);
  const late = within ? new AbortController() : null;
  const timer = late && window.setTimeout(() => late.abort(), within);
  try {
    return await fetch(path, late ? { ...options, signal: late.signal } : options);
  } catch {
    throw new Error(CONNECTION_ERROR);
  } finally {
    window.clearTimeout(timer);
  }
}

async function getJson(path, { within = 0 } = {}) {
  const revision = savedContentRevision;
  const answer = await readResponse(await reach(path, { headers: keyHeaders({ Accept: "application/json" }) }, within));
  // A read begun before removal can return its old snapshot after the current page was
  // cleared. Discard it, leaving the caller's normal retry/reload path in charge.
  const savedWords = /^\/api\/(?:transcripts(?:\/|\?|$)|history(?:\?|$)|proofs(?:\?|$)|home(?:\/|\?|$)|todos(?:\/|\?|$)|day(?:\/|\?|$)|year(?:\/|\?|$)|meetings\/folder(?:\?|$)|panel(?:\/|\?|$))/.test(path);
  if (savedWords && revision !== savedContentRevision) throw new Error("The meeting changed. Try again.");
  return answer;
}

// A picture the service has, or null: an <img> can't send the page's key.
async function getBlob(path) {
  const response = await reach(path, { headers: keyHeaders() });
  if (response.ok) clearConnectionToast();
  return response.ok && response.status !== 204 ? response.blob() : null;
}

async function sendJson(path, method, body, { within = 0 } = {}) {
  return readResponse(
    await reach(path, {
      method,
      headers: keyHeaders({ Accept: "application/json", "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    }, within),
  );
}

// A file's own bytes, as the browser reads them: never the whole of it in memory.
async function sendFile(path, file) {
  return readResponse(
    await reach(path, {
      method: "PUT",
      headers: keyHeaders({ Accept: "application/json", "Content-Type": "application/octet-stream" }),
      body: file,
    }),
  );
}

async function readResponse(response) {
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`Talkies returned an unexpected response (HTTP ${response.status})`);
  }
  if (response.status === 403 && payload.auth) keyRefused();
  if (!response.ok || payload.ok === false) {
    const error = new Error(payload.error || `HTTP ${response.status}`);
    error.body = payload; // what else the service said: which fields were wrong, say
    throw error;
  }
  clearConnectionToast();
  return payload;
}

/* The service refused this tab's key: Talkies restarted since the page loaded, with a new one.
   The window that hosts the page reads the new key and loads the page again, unless the page
   holds typing that isn't saved (the user can copy it first; the next refusal asks again).
   Asked at most every 15 seconds; a browser tab can only be opened again with `talkies dashboard`. */
function keyRefused() {
  if (hasUnsavedWork()) return;
  let last = 0;
  try {
    last = Number(window.sessionStorage.getItem("talkies.reload") || 0);
    if (Date.now() - last < 15000) return;
    window.sessionStorage.setItem("talkies.reload", String(Date.now()));
  } catch {
    return;
  }
  nativePost({ reload: true });
}
