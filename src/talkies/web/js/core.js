"use strict";

/* Talkies window. Spec: docs/design-system/v2/index.html (draft 3). Every number on these pages is computed
   by the local service from this device's history (/api/insights); nothing is sent anywhere. */

let savedContentRevision = 0; // removing saved words invalidates reads already in flight

const POLL_MS = 4000;
const LIVE_POLL_MS = 500;
const DOWNLOAD_POLL_MS = 1000; // the speech model's download, while its progress bar shows
const TYPING_WPM = 40;

const nodes = {
  app: document.querySelector("#app"),
  nav: document.querySelector("#nav"),
  sideFoot: document.querySelector("#sideFoot"),
  menuButton: document.querySelector("#menuButton"),
  pageTitle: document.querySelector("#pageTitle"),
  pageSub: document.querySelector("#pageSub"),
  tools: document.querySelector("#tools"),
  sideToggle: document.querySelector("#sideToggle"),
  toolbarLeft: document.querySelector("#toolbarLeft"),
  banner: document.querySelector("#banner"),
  scroller: document.querySelector("#scroller"),
  page: document.querySelector("#page"),
  toast: document.querySelector("#toast"),
  told: document.querySelector("#told"),
  drop: document.querySelector("#drop"),
  filePick: document.querySelector("#filePick"),
  player: document.querySelector("#player"),
};

/* ---------- icons: line icons on a 24 grid, as the design system draws them ---------- */

const IC = {
  access: '<rect x="4.5" y="10" width="15" height="11" rx="3"/><path d="M7.5 10V7a4.5 4.5 0 0 1 9 0v3M12 14v3"/>',
  cursor: '<path d="M4 3.5 20.5 11l-7 2.5L11 20.5Z"/>',
  forward: '<path d="m10 6 6 6-6 6"/>',
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 2.8V6.5M16 2.8V6.5"/>',
  chart: '<path d="M5 20V11M10 20V5M15 20v-7M20 20V8"/>',
  book: '<path d="M3 5.5C5.5 4 8.5 4 12 6c3.5-2 6.5-2 9-.5V19c-2.5-1.5-5.5-1.5-9 .5-3.5-2-6.5-2-9-.5z"/><path d="M12 6v13.5"/>',
  note: '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M10 13v3M12.5 11v7M15 13v3"/>',
  people: '<circle cx="9" cy="8" r="3.2"/><path d="M3 19c.6-3.3 3-5 6-5s5.4 1.7 6 5"/><circle cx="17" cy="9" r="2.5"/><path d="M17 14c2.3 0 3.7 1.4 4.2 4"/>',
  kbd: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.01M9.5 10h.01M13 10h.01M16.5 10h.01M7 14h10"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
  sliders: '<path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.6"/><circle cx="8" cy="17" r="2.6"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  play: '<path d="M7 4.5v15l12-7.5z" fill="currentColor"/>',
  pause: '<path d="M7 4.5h3.2v15H7zM13.8 4.5H17v15h-3.2z" fill="currentColor" stroke="none"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8"/>',
  more: '<circle cx="6" cy="12" r="1.3" fill="currentColor"/><circle cx="12" cy="12" r="1.3" fill="currentColor"/><circle cx="18" cy="12" r="1.3" fill="currentColor"/>',
  side: '<rect x="3" y="4.5" width="18" height="15" rx="3"/><path d="M9 4.5v15"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  up: '<path d="m6 15 6-6 6 6"/>',
  back: '<path d="m15 6-6 6 6 6"/>',
  plus: '<path d="M12 5.5v13M5.5 12h13"/>',
  back5: '<path d="M7.2 6.1A8.2 8.2 0 1 0 12 4.5"/><path d="M12 1.6 8.7 4.5l3.3 2.9"/><path d="M14 9.7h-3l-.4 2.9c1.9-.8 3.7 0 3.5 1.8-.2 1.7-2.5 2.1-3.8.9" stroke-width="1.5"/>',
  on5: '<path d="M16.8 6.1A8.2 8.2 0 1 1 12 4.5"/><path d="m12 1.6 3.3 2.9L12 7.4"/><path d="M14 9.7h-3l-.4 2.9c1.9-.8 3.7 0 3.5 1.8-.2 1.7-2.5 2.1-3.8.9" stroke-width="1.5"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7"/>',
  mail: '<rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="m4.5 7.5 7.5 6 7.5-6"/>',
  share: '<path d="M12 15V4M7.5 8.5 12 4l4.5 4.5"/><path d="M5 13v6a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-6"/>',
};

function svg(name, style = "", cls = "") {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"${cls ? ` class="${cls}"` : ""}${style ? ` style="${style}"` : ""}>${IC[name] || ""}</svg>`;
}

/* ---------- platform ---------- */

/* The dashboard's key for this launch of Talkies: every /api/ request carries it (X-Talkies-Token),
   and the service refuses any request without it. The window (or `talkies dashboard`) passes it
   in the address's fragment, #t=<key> or #t=<key>&page=<page>, which is never sent to a server;
   the page keeps it for this tab only and takes it out of the address at once, so it is not left
   in the history or shown to anyone looking at the address. */
const KEY_ITEM = "talkies.key";
// Also on a later change of the fragment: a window giving the page a new key (Talkies restarted)
// loads the same address with only #t=… changed, which WebKit treats as a move within this
// page, not a new load. Taking the key only at load left the Linux window refused for good.
function takeKey() {
  const hash = window.location.hash.slice(1);
  if (!hash.startsWith("t=")) return false;
  const given = new URLSearchParams(hash);
  try {
    if (given.get("t")) window.sessionStorage.setItem(KEY_ITEM, given.get("t"));
  } catch {
    /* no storage: the requests are refused, and the page says why */
  }
  const page = given.get("page") || "";
  window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${page ? `#${page}` : ""}`);
  return true;
}
takeKey();

function keyHeaders(headers = {}) {
  let key = "";
  try {
    key = window.sessionStorage.getItem(KEY_ITEM) || "";
  } catch {
    key = "";
  }
  return key ? { ...headers, "X-Talkies-Token": key } : headers;
}

const params = new URLSearchParams(window.location.search);
// shell=native: the SwiftUI window (native/window.swift) draws the sidebar and toolbar itself;
// the page shows only its content and posts its state to the window (nativeSync).
const nativeShell = params.get("shell") === "native";
const nativeMac =
  nativeShell || params.get("shell") === "mac" || /Talkies(Mac|App)/.test(navigator.userAgent);
const looksMac = /mac/i.test(
  `${navigator.userAgentData?.platform || ""} ${navigator.platform || ""} ${navigator.userAgent}`,
);
const root = document.documentElement;
root.dataset.skin = params.get("skin") === "gnome" || params.get("skin") === "mac"
  ? params.get("skin")
  : nativeMac || looksMac ? "mac" : "gnome";
if (nativeMac) root.dataset.shell = nativeShell ? "native" : "mac";
// compact=1: the live panel (macos_live_panel.py), a small window over the call with glass
// under the page: the page alone, transparent, without the sidebar, toolbar or field.
const compactView = params.get("compact") === "1";
if (compactView) root.dataset.compact = "1";
// panel=1: the panel over any app (macos_panel.py): the palette alone, the whole of its window.
const panelView = params.get("panel") === "1";
if (panelView) root.dataset.panel = "1";
// look=1: a long dictation looked over before it is pasted (macos_look.py): look.js alone.
const lookView = params.get("look") === "1";
if (lookView) root.dataset.look = "1";

// Phone width: History shows the list alone, and a row opens its own page with Back.
const phone = typeof window.matchMedia === "function" ? window.matchMedia("(max-width: 719px)") : null;
const narrow = () => Boolean(phone?.matches);

const mac = () => root.dataset.skin === "mac";
const onWayland = () => S.hotkey?.session === "wayland";
const where = () => (mac() ? "this Mac" : "this computer");

// What you said, then what shapes it: two groups, told apart by the space between them ("gap").
const NAV = [
  ["home", "Home", "home"],
  ["history", "History", "clock"],
  ["notes", "Voice notes", "note"],
  ["meetings", "Meetings", "people"],
  ["insights", "Insights", "chart", "gap"],
  ["dictionary", "Dictionary", "book"],
  ["modes", "Modes", "sliders"],
  ["shortcuts", "Shortcuts", "kbd"],
  ["settings", "Settings", "gear"],
];
// A page by the name its skin gives it: every text that names the settings page says
// pageLabel("settings"), since it is Preferences in a GNOME window and Settings on a Mac.
const pageLabel = (key) =>
  key === "settings" && !mac() ? "Preferences" : key === "live" ? "Live" : key === "left" ? `What left ${where()}` : key === "todos" ? "To-dos" : key === "day" ? "Your day" : key === "year" ? "Your year" : key === "things" ? "Your things" : key === "help" ? "Help" : NAV.find((n) => n[0] === key)?.[1] || "Talkies";

// Pages with no place in the sidebar, opened from others and gone back from: to-dos, the day and
// the year from Home, what left this computer and your things from Settings, Help from wherever one was.
const OTHER_PAGES = ["left", "things", "todos", "day", "year", "help"];

// Days as the service names them, 2026-12-24.
const dayDate = (iso) => new Date(`${iso}T12:00:00`); // noon: the same day whatever the clocks do
const isoDay = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

function shiftDay(iso, by) {
  const date = dayDate(iso);
  date.setDate(date.getDate() + by);
  return isoDay(date);
}
