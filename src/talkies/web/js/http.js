"use strict";

/* ---------- toast and HTTP ---------- */

let toastTimer = null;

function showToast(text, tone = "ok") {
  if (nativePost({ toast: { text, tone } })) return; // the shell shows it
  window.clearTimeout(toastTimer);
  nodes.toast.hidden = false;
  nodes.toast.dataset.tone = tone;
  nodes.toast.textContent = text;
  nodes.toast.style.animation = "none";
  void nodes.toast.offsetWidth;
  nodes.toast.style.animation = "";
  toastTimer = window.setTimeout(() => {
    nodes.toast.hidden = true;
  }, tone === "ok" ? 2400 : 4200);
}

async function getJson(path) {
  return readResponse(await fetch(path, { headers: keyHeaders({ Accept: "application/json" }) }));
}

async function sendJson(path, method, body) {
  return readResponse(
    await fetch(path, {
      method,
      headers: keyHeaders({ Accept: "application/json", "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    }),
  );
}

// A file's own bytes, as the browser reads them: never the whole of it in memory.
async function sendFile(path, file) {
  return readResponse(
    await fetch(path, {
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
