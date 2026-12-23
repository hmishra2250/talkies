"use strict";

/* What stands before a row in History and over the item shown: the icon of the app the words went
   into (app_icons.py), a letter where there is none, and a symbol of their own for meetings and
   voice notes. */

const appIcons = new Map(); // app → its picture's address; null while it is asked for, "" for none

function itemIcon(item) {
  if (item.mode === "meeting") return `<span class="ic sym">${svg("people")}</span>`;
  if (item.mode === "note") return `<span class="ic sym">${svg("note")}</span>`;
  const app = appLabel(item.app_name);
  return app ? `<span class="ic" data-app="${esc(app)}">${appPicture(app)}</span>` : `<span class="ic sym">${svg("mic")}</span>`;
}

function appPicture(app) {
  const known = appIcons.get(app);
  if (known === undefined) loadIcon(app);
  // Decoded with the page: a row drawn again must not show an empty square first.
  if (known) return `<img src="${known}" alt="" decoding="sync" draggable="false">`;
  return `<i>${known === "" ? esc([...app][0].toUpperCase()) : ""}</i>`;
}

// As a data: address, which is what the page's policy lets a picture be shown from.
function asAddress(picture) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(picture);
  });
}

// Fetched like a recording, as an <img> can't send the dashboard's key.
async function loadIcon(app) {
  appIcons.set(app, null);
  let address = "";
  try {
    const response = await fetch(`/api/app-icon?name=${encodeURIComponent(app)}`, { headers: keyHeaders() });
    const picture = response.ok && response.status !== 204 ? await response.blob() : null;
    if (picture?.size) address = await asAddress(picture);
  } catch {
    /* its letter */
  }
  appIcons.set(app, address);
  for (const spot of (panelView ? document.querySelector("#panel") : nodes.page).querySelectorAll(".ic[data-app]")) if (spot.dataset.app === app) spot.innerHTML = appPicture(app);
}
