"use strict";

/* Talkies window. Spec: docs/design-system/v2/index.html (draft 3). Every number on these pages is computed
   by the local service from this device's history (/api/insights); nothing is sent anywhere. */

const POLL_MS = 4000;
const LIVE_POLL_MS = 500;
const DOWNLOAD_POLL_MS = 1000; // the speech model's download, while its progress bar shows
const TYPING_WPM = 40;

const nodes = {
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
  player: document.querySelector("#player"),
};

/* ---------- icons: line icons on a 24 grid, as the design system draws them ---------- */

const IC = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  chart: '<path d="M5 20V11M10 20V5M15 20v-7M20 20V8"/>',
  book: '<path d="M3 5.5C5.5 4 8.5 4 12 6c3.5-2 6.5-2 9-.5V19c-2.5-1.5-5.5-1.5-9 .5-3.5-2-6.5-2-9-.5z"/><path d="M12 6v13.5"/>',
  note: '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M10 13v3M12.5 11v7M15 13v3"/>',
  people: '<circle cx="9" cy="8" r="3.2"/><path d="M3 19c.6-3.3 3-5 6-5s5.4 1.7 6 5"/><circle cx="17" cy="9" r="2.5"/><path d="M17 14c2.3 0 3.7 1.4 4.2 4"/>',
  kbd: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.01M9.5 10h.01M13 10h.01M16.5 10h.01M7 14h10"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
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
  back: '<path d="m15 6-6 6 6 6"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7"/>',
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

// Phone width: History shows the list alone, and a row opens its own page with Back.
const phone = typeof window.matchMedia === "function" ? window.matchMedia("(max-width: 639px)") : null;
const narrow = () => Boolean(phone?.matches);

const mac = () => root.dataset.skin === "mac";
const where = () => (mac() ? "this Mac" : "this computer");

const NAV = [
  ["home", "Home", "home"],
  ["history", "History", "clock"],
  ["insights", "Insights", "chart"],
  ["dictionary", "Dictionary", "book"],
  ["notes", "Voice notes", "note"],
  ["meetings", "Meetings", "people"],
  ["shortcuts", "Shortcuts", "kbd"],
  ["settings", "Settings", "gear"],
];
const pageLabel = (key) =>
  key === "settings" && !mac() ? "Preferences" : key === "live" ? "Live" : NAV.find((n) => n[0] === key)?.[1] || "Talkies";

/* ---------- state ---------- */

const S = {
  page: "home",
  service: null,
  offline: false,
  stats: null,
  count: null,
  settings: null,
  people: null,
  build: "", // the window files' fingerprint this page was loaded with
  hotkey: null,
  insights: new Map(),
  homeDays: 7,
  insightDays: 30,
  recent: [],
  hist: { items: [], filter: "all", query: "", recoveryCounts: null, hasMore: false, next: null, loaded: false, stale: false, error: "" },
  sel: null,
  multi: new Set(), // History items chosen with ⌘/Ctrl-click or Shift-click, to file together
  anchor: null, // the item last clicked or ⌘-clicked: where a Shift-click range starts, as in Finder
  folders: [], // { id, name, rule, count } (/api/folders)
  // Settings' folder form: open for a new one, or editing one (its id), with what is typed.
  fold: { open: false, editing: null, name: "", rule: "", error: "" },
  newFolder: null, // { ids, name }: "New folder…" chosen for these items, its name being typed
  destinations: [], // send-to destinations, without their secrets (/api/destinations)
  // Settings' destination form: open for a new one, or editing one (its id), with what is typed.
  dest: { open: false, editing: "", kind: "webhook", name: "", url: "", token: "", parent_kind: "page", parent_id: "", title_property: "Name", error: "", fields: {} },
  // The Send to panel of the item shown: where, which parts, what would go, and how it went.
  send: null, // { id, destination, parts: [], preview, loading, busy, error }
  titleEdit: null, // { id, text }: a meeting or note being renamed
  editing: false,
  draft: null, // { id, text }: the correction being typed, kept across redraws of its textarea
  learned: null, // dictionary suggestions from the last edit: { id, pairs }
  // Suggestions from fixes made where dictations were pasted (/api/learned), and how many the
  // service said it had when they were fetched.
  appLearned: [],
  appLearnedRevision: null, // the service's learned_revision the list was loaded at
  appLearnedLoading: false,
  models: null, // { current, installed } speech models, loaded when first comparing
  compare: null, // { id, model, busy, text, seconds, error }
  busy: new Set(),
  notes: null,
  dictQuery: "",
  peaks: new Map(),
  playing: null,
  capture: null,
  serviceSig: "",
  live: null,
  meetings: null,
  // Ask about your meetings: the question typed, and where asking it has got to ("" until asked,
  // "searching", "asking", "done", "error"), with the service's answer or refusal.
  askMtg: { question: "", phase: "", result: null, error: "" },
  askWith: "claude",
  // A meeting's chat: the one on screen (chatPanel), its thread, and what is being asked.
  chat: { key: "", target: null, loaded: false, thread: null, busy: false, model: null, consent: "", history_note: "", unavailable: "", private: false, draft: "", since: 0, pendingConsent: null, confirmClear: false, error: "" },
  chatTarget: null, // { transcript_id } or { started_at }: the meeting whose chat the page shows
  notesModel: undefined, // the model that writes up meetings: null when none is running
  notesPending: null, // a cloud provider chosen in Settings, waiting for the user to confirm
  templates: [], // write-up templates: built in, then the user's own (/api/templates)
  template: "general",
  // Settings' template form: open for a new one, or editing one of the user's (its id), with
  // what is typed kept across redraws, and the service's complaints by field.
  tpl: { open: false, editing: "", name: "", instructions: "", sections: "", error: "", fields: {} },
  writing: [],
  mtgShape: "",
  reading: false, // at phone width: History shows the selected item's page instead of the list
  arriving: "", // the page an item was opened from, on the way to History
  backTo: "", // where Back goes from an item opened that way
  toolsSig: "",
  modelAsked: false, // the Download button was pressed and the service hasn't answered yet
  speech: null, // Settings' language, speech model and microphone choices (/api/speech)
  speechPending: null, // { key, value }: a choice that needs a download, waiting for a click
  // Rewrite by app: the app chosen and the instruction typed, kept across redraws of Settings;
  // editing names the app whose saved instruction is being changed.
  xform: { app: "", text: "", editing: "" },
  editPending: null, // a CLI chosen to edit text, waiting for the user to confirm what it sends
  shadowPending: null, // a CLI chosen for the shadow cleanup, waiting for the same
  // Transforms: the form's name, instruction and shortcut, kept across redraws; editing names
  // the transform being changed; txState says how detecting its shortcut went.
  tx: { name: "", text: "", key: "", editing: "" },
  txState: "",
  deleting: null, // the discarded item whose Delete permanently waits for its confirm
  optDraft: {}, // Settings' text fields (the notes model's address, ...) as typed, before saving
};

function go(page) {
  if (window.location.hash !== `#${page}`) {
    window.location.hash = page;
  } else {
    route();
  }
}

function route() {
  const key = window.location.hash.slice(1);
  // "live", the live panel's page, has no place in the sidebar.
  S.page = NAV.some((n) => n[0] === key) || key === "live" ? key : "home";
  S.editing = false;
  // An item opened from another page (Home's Recent, a meeting) opens as its own page when the
  // window is narrow; Back returns to where it was opened.
  S.reading = Boolean(S.arriving) && S.page === "history" && narrow();
  S.backTo = S.reading ? S.arriving : "";
  S.arriving = "";
  delete root.dataset.side;
  renderNav();
  document.title = S.page === "home" ? "Talkies" : `${pageLabel(S.page)}, Talkies`;
  nodes.scroller.scrollTop = 0;
  mountPage();
  renderHeader();
  load(S.page);
}

async function refreshAll() {
  await loadHealth();
  await Promise.all([loadStats(), loadSettings(), loadHotkey()]);
  load(S.page);
}

// What the pages keep once fetched, forgotten so each loads afresh when next shown.
function forgetLoaded() {
  S.insights.clear();
  S.notes = null;
  S.hist.stale = true;
  S.meetings = null;
  S.notesModel = undefined;
}

async function poll() {
  const wasOffline = S.offline;
  await loadHealth();
  if (S.offline) return;
  if (wasOffline) {
    await refreshAll();
    return;
  }
  const before = S.count;
  await loadStats();
  if (before !== null && S.count !== before) {
    S.insights.clear();
    S.notes = null;
    // Every list is out of date, not just this page's: History and Meetings load afresh
    // when next opened (History kept showing the morning's dictations under Home's new ones).
    S.hist.stale = true;
    S.meetings = null;
    await load(S.page, { fresh: true });
  }
}

async function load(page, { fresh = false } = {}) {
  try {
    if (page === "home") {
      await Promise.all([loadInsights(S.homeDays), loadRecent()]);
    } else if (page === "insights") {
      await loadInsights(S.insightDays);
    } else if (page === "history") {
      const stale = !S.hist.loaded || fresh || S.hist.stale;
      S.hist.stale = false;
      await Promise.all([loadNotesModel(), loadFolders(), loadDestinations(), stale ? loadHistory({ reset: true }) : null]);
    } else if (page === "notes") {
      if (!S.notes || fresh) await loadNotes();
    } else if (page === "meetings") {
      await Promise.all([loadLive(), loadNotesModel(), !S.meetings || fresh ? loadMeetings() : null]);
    } else if (page === "live") {
      await Promise.all([loadLive(), !S.meetings || fresh ? loadMeetings() : null]);
    } else if (page === "dictionary") {
      if (fresh) await loadSettings();
    } else if (page === "settings") {
      // Listed afresh each time Settings opens: a microphone plugged in since shows up, and a
      // setting changed elsewhere (the menu bar, another window, the CLI) shows as it is now.
      await Promise.all([loadSettings(), loadSpeech(), loadTemplates(), loadFolders(), loadDestinations(), S.settings?.calendar?.names ? loadCalendar() : null]);
    }
  } catch (error) {
    if (!S.offline) showToast(error.message, "error");
  }
  if (S.page === page) {
    updatePage();
    renderHeader();
  }
}

/* ---------- data ---------- */

async function loadHealth() {
  try {
    const response = await getJson("/api/health");
    S.service = response.service || {};
    S.offline = false;
    // Talkies was updated while this window stayed open: load the new page, unless the user
    // is typing (they'll get it on the next check after they stop).
    if (response.build) {
      if (!S.build) S.build = response.build;
      else if (response.build !== S.build && !hasUnsavedWork() && !document.activeElement?.matches?.("input, textarea, select")) {
        window.location.reload();
        return;
      }
    }
  } catch {
    S.offline = true;
  }
  renderStatus();
  const writing = S.service?.writing_up || [];
  const finished = S.writing.filter((id) => !writing.includes(id));
  const started = writing.some((id) => !S.writing.includes(id));
  S.writing = writing;
  if (finished.length || started) refreshWritten(finished);
  // Whether the recording that is being saved now was a note, for the Voice notes page.
  if (S.service?.state === "recording") S.noteRecording = S.service.mode === "note";
  else if (!S.service?.busy) S.noteRecording = false;
  const learnedRevision = S.service?.learned_revision ?? S.service?.learned ?? 0;
  if (learnedRevision !== S.appLearnedRevision && !S.appLearnedLoading) loadAppLearned(learnedRevision);
  const download = S.service?.model_download;
  const sig = JSON.stringify([
    S.offline, S.service?.state, S.service?.mode, S.service?.busy, S.service?.permissions, S.service?.screen_recording,
    S.service?.model_ready, S.service?.model_upgrade, download?.state, download?.done, download?.error,
  ]);
  if (sig !== S.serviceSig) {
    S.serviceSig = sig;
    if (S.page === "home" || S.page === "settings" || S.page === "notes") updatePage();
    // A download finished, or a recording ended and the choice made during it now applies.
    if (S.page === "settings" && S.speech) loadSpeech();
  }
}

// Work that lives only in this page and a reload would lose: a transcript being corrected,
// notes not yet saved, or a form filled in and not yet added (a snippet's expansion with the
// focus already on its button). Also asked by the native window before it quits.
function hasUnsavedWork() {
  if (S.editing || notesDraft) return true;
  if (S.xform.text.trim() && S.xform.text.trim() !== savedInstruction(S.xform.app)) return true;
  if (S.tx.text.trim() && S.tx.text.trim() !== savedTransform(S.tx.editing)?.instruction) return true;
  if (S.tpl.open && (S.tpl.name.trim() || S.tpl.instructions.trim() || S.tpl.sections.trim())) return true;
  if (S.tpl.editing) return true;
  if ((S.fold.open || S.fold.editing != null) && S.fold.name.trim()) return true;
  if (S.newFolder?.name.trim() || S.titleEdit) return true;
  if ((S.dest.open || S.dest.editing) && (S.dest.name.trim() || S.dest.url || S.dest.token)) return true;
  // A question about past meetings is not work: asking it again costs nothing.
  const fields = nodes.page.querySelectorAll('form[data-form]:not([data-form="ask-meetings"]):not([data-form="chat"]) input, form[data-form] textarea');
  return [...fields].some((field) => field.value !== field.defaultValue);
}

async function loadStats() {
  try {
    const response = await getJson("/api/stats");
    S.stats = response.stats || {};
    S.count = Number(S.stats.count || 0);
    renderNav();
    renderHeader();
  } catch {
    /* the health check reports the outage */
  }
}

async function loadSettings() {
  try {
    const response = await getJson("/api/settings");
    const typing = S.settings?.options?.typing_wpm;
    S.settings = response.settings || {};
    // The typing speed changed elsewhere (another window, config.toml): time saved is recounted.
    if (typing !== undefined && S.settings.options?.typing_wpm !== typing) S.insights.clear();
    applyBackground();
    renderNav();
    if (S.page === "dictionary" || S.page === "settings" || S.page === "home") updatePage();
  } catch {
    /* shown as empty */
  }
  loadPeople();
}

async function loadHotkey() {
  try {
    const response = await getJson("/api/hotkey");
    S.hotkey = response.hotkey || {};
    if (S.page === "shortcuts" || S.page === "home") updatePage();
  } catch {
    S.hotkey = null;
  }
}

async function loadInsights(days) {
  const kept = S.insights.get(days);
  const typing = S.settings?.options?.typing_wpm;
  // Kept unless counted at another typing speed than the one set now.
  if (kept && (typing === undefined || kept.typing_wpm === undefined || kept.typing_wpm === typing)) return kept;
  const response = await getJson(`/api/insights?days=${days}`);
  S.insights.set(days, response.insights);
  return response.insights;
}

async function loadRecent() {
  const response = await getJson("/api/history?limit=4");
  S.recent = response.items || [];
}

function historyQuery(extra = {}) {
  const query = new URLSearchParams({ limit: "40", ...extra });
  if (S.hist.query) query.set("query", S.hist.query);
  if (S.hist.filter.startsWith("folder:")) query.set("folder", S.hist.filter.slice(7));
  if (["dictation", "note", "meeting"].includes(S.hist.filter)) query.set("mode", S.hist.filter);
  if (S.hist.filter === "failed") query.set("recovery", "all");
  if (S.hist.filter.startsWith("recovery:")) query.set("recovery", S.hist.filter.slice(9));
  if (S.hist.filter === "status:failed") query.set("status", "failed");
  return query;
}

async function loadHistory({ reset = false, append = false } = {}) {
  // The last item's id and date: the next page starts after it, by date, even once it's deleted.
  const query = historyQuery(append && S.hist.next ? { before_id: String(S.hist.next), ...(S.hist.nextAt ? { before_at: S.hist.nextAt } : {}) } : {});
  try {
    const response = await getJson(`/api/history?${query}`);
    const items = response.items || [];
    S.hist.items = append ? [...S.hist.items, ...items] : items;
    S.hist.hasMore = Boolean(response.has_more);
    S.hist.next = response.next_before_id;
    S.hist.nextAt = response.next_before_at || "";
    S.hist.recoveryCounts = response.recovery_counts || null;
    S.hist.error = "";
  } catch (error) {
    S.hist.error = error.message;
    if (reset) S.hist.items = [];
  }
  S.hist.loaded = true;
  if (!append) {
    // Items chosen for a move that the filter or search now hides are no longer chosen: a
    // move files only what is shown.
    const shown = new Set(S.hist.items.map((item) => item.id));
    for (const id of [...S.multi]) if (!shown.has(id)) S.multi.delete(id);
    if (S.newFolder?.ids.some((id) => !shown.has(id))) S.newFolder = null;
    if (S.multi.size === 1) S.sel = [...S.multi][0]; // one left: it is the item shown
    if (S.multi.size <= 1) S.multi.clear();
  }
  if (!S.hist.items.some((item) => item.id === S.sel)) {
    S.sel = S.hist.items[0]?.id ?? null;
    S.editing = false;
  }
}

async function loadFolders() {
  try {
    const response = await getJson("/api/folders");
    S.folders = response.folders || [];
  } catch {
    S.folders = []; /* an older service: no folders */
  }
  // A folder chosen as History's filter and deleted since (elsewhere): show everything.
  if (S.hist.filter.startsWith("folder:") && S.hist.filter !== "folder:none" && !S.folders.some((f) => `folder:${f.id}` === S.hist.filter)) {
    S.hist.filter = "all";
    S.hist.stale = true;
  }
}

let liveRequest = null;
function loadLive() {
  // The general refresh and live timer share one request: a slow response cannot overlap a
  // newer one and put an earlier draft back on screen.
  if (!liveRequest) {
    liveRequest = getJson("/api/live")
      .then((live) => { S.live = live; })
      .catch(() => { S.live = null; })
      .finally(() => { liveRequest = null; });
  }
  return liveRequest;
}

async function loadMeetings() {
  const response = await getJson("/api/history?mode=meeting&limit=30");
  S.meetings = response.items || [];
}

async function loadNotesModel({ fresh = false } = {}) {
  if (S.notesModel !== undefined && !fresh) return;
  try {
    const response = await getJson("/api/notes-model");
    S.notesModel = response.model || null;
    S.templates = response.templates || [];
  } catch {
    S.notesModel = null;
  }
}

async function refreshWritten(ids) {
  for (const id of ids) {
    try {
      const { item } = await getJson(`/api/transcripts/${id}`);
      for (const list of [S.hist.items, S.meetings || [], S.notes || []]) {
        const at = list.findIndex((candidate) => candidate.id === id);
        if (at >= 0) list[at] = item;
      }
    } catch {
      /* it was deleted meanwhile */
    }
  }
  if (S.page === "history" || S.page === "meetings") updatePage();
}

async function loadNotes() {
  const response = await getJson("/api/history?mode=note&limit=100");
  S.notes = response.items || [];
}

/* ---------- frame: sidebar, status, banner ---------- */

/* The native shells (window.swift on the Mac, gnome_window.py on Linux) host these pages with
   ?shell=native and draw the sidebar, the header and the gradient themselves. The page posts
   them everything they show:
     page, counts (formatted, "1,900"), status {state, title, detail}, title, subtitle,
     back (a detail page: the shell shows Back, which calls goBack()),
     tools (controls for the shell's toolbar, Mac only: GNOME keeps them in the page),
     gradient ("rich" | "subtle" | "off");
   and, on their own, {toast: {text, tone}} in place of the page's toast. */
function nativeHandler() {
  return nativeShell ? window.webkit?.messageHandlers?.talkies || null : null;
}

function nativePost(message) {
  const handler = nativeHandler();
  if (!handler) return false;
  try {
    handler.postMessage(message);
    return true;
  } catch {
    return false; // the window is closing
  }
}

function navCounts() {
  const counts = {};
  const byMode = S.stats?.by_mode || {};
  if (S.count) counts.history = fmt(S.count);
  if (S.settings?.replacements?.length) counts.dictionary = fmt(S.settings.replacements.length);
  if (byMode.note) counts.notes = fmt(byMode.note);
  if (byMode.meeting) counts.meetings = fmt(byMode.meeting);
  return counts;
}

function nativeSync() {
  nativePost({
    page: S.page,
    counts: navCounts(),
    status: S.status || {},
    title: headerTitle(),
    subtitle: pageSubtitle(),
    back: Boolean(reading()),
    tools: (mac() && toolSpec()) || {},
    gradient: gradient(),
  });
}

function gradient() {
  const value = S.settings?.background;
  return ["rich", "subtle", "off"].includes(value) ? value : "rich";
}

function renderNav() {
  const counts = navCounts();
  nativeSync();
  nodes.nav.innerHTML = NAV.map(
    ([key, , icon]) =>
      `<button type="button" class="nav-item${key === "settings" ? " end" : ""}" data-page="${key}"${
        key === S.page ? ' aria-current="page"' : ""
      }>${svg(icon)}<span>${esc(pageLabel(key))}</span>${
        counts[key] ? `<span class="count">${counts[key]}</span>` : ""
      }</button>`,
  ).join("");
}

/* The toolbar (the header bar on GNOME): title, subtitle and the page's own controls. In the
   SwiftUI window these are native; the page describes them (toolSpec) and the window calls
   talkiesTool() when one is used. */

function reading() {
  return S.page === "history" && narrow() && S.reading ? S.hist.items.find((item) => item.id === S.sel) : null;
}

function headerTitle() {
  const item = reading();
  return item ? appName(item) : pageLabel(S.page);
}

function pageSubtitle() {
  const item = reading();
  if (item) return whenLong(item.created_at);
  if (S.page === "home") return new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  if (S.page === "history") return S.count ? `${fmt(S.count)} ${plural(S.count, "transcript")}` : "";
  if (S.page === "insights") {
    const data = S.insights.get(S.insightDays);
    return data ? `${longDate(data.since)} to ${longDate(data.until)}` : "";
  }
  if (S.page === "dictionary") {
    const n = S.settings?.replacements?.length || 0;
    return S.settings ? `${fmt(n)} ${plural(n, "word")}` : "";
  }
  if (S.page === "notes") return S.notes?.length ? `${fmt(S.notes.length)} ${plural(S.notes.length, "note")}` : "";
  if (S.page === "meetings") {
    if (S.live?.active) return "Recording";
    return S.meetings?.length ? `${fmt(S.meetings.length)} ${plural(S.meetings.length, "meeting")}` : "";
  }
  return "";
}

const HOME_RANGES = [[7, "Week"], [30, "Month"]];
const INSIGHT_RANGES = [[7, "Week"], [30, "Month"], [0, "All time"]];

function histFilters() {
  const counts = S.hist.recoveryCounts;
  const countLabel = (label, key) => Number.isInteger(counts?.[key]) ? `${label} (${fmt(counts[key])})` : label;
  return [
    ["all", "All"],
    ["dictation", "Dictations"],
    ["note", "Voice notes"],
    ["meeting", "Meetings"],
    ["failed", countLabel("Needs retry", "all")],
    ["recovery:signal", countLabel("Sound recorded, no text", "signal")],
    ["recovery:quiet", countLabel("Quiet or silent, no text", "quiet")],
    ["recovery:error", countLabel("Recording or processing error", "error")],
    ["recovery:empty", "No audio captured"],
    ["status:failed", "All failures"],
    // Then each folder, and what is in none: the toolbar's one pull-down, Mac and GNOME alike.
    ...S.folders.map((f) => [`folder:${f.id}`, `${f.name} (${fmt(f.count)})`]),
    ...(S.folders.length ? [["folder:none", "Not in a folder"]] : []),
  ];
}

function toolSpec() {
  if (reading()) return null;
  if (S.page === "home") return { kind: "range", action: "home-range", options: HOME_RANGES, value: S.homeDays };
  if (S.page === "insights") return { kind: "range", action: "insight-range", options: INSIGHT_RANGES, value: S.insightDays };
  if (S.page === "history") {
    return {
      kind: "search",
      action: "hist-query",
      placeholder: "Search what you said",
      value: S.hist.query,
      filter: { action: "hist-filter", options: histFilters(), value: S.hist.filter },
    };
  }
  if (S.page === "dictionary") return { kind: "search", action: "dict-query", placeholder: "Search dictionary", value: S.dictQuery };
  return null;
}

function searchTool(spec) {
  const input = `<span class="sr-only">Search</span><input type="search" data-input="${spec.action}" placeholder="${esc(spec.placeholder)}" autocomplete="off" spellcheck="false" value="${esc(spec.value)}">`;
  return mac() ? `<label class="gcap srch">${svg("search")}${input}</label>` : `<label class="search">${svg("search")}${input}</label>`;
}

function filterTool(filter) {
  const label = filter.options.find(([key]) => key === filter.value)?.[1] || filter.options[0][1];
  const select = `<select data-input="${filter.action}" aria-label="Show">${filter.options
    .map(([key, text]) => `<option value="${esc(key)}"${key === filter.value ? " selected" : ""}>${esc(text)}</option>`)
    .join("")}</select>`;
  return `<span class="${mac() ? "gcap" : "dd"}">${svg("filter")}<span>${esc(label)}</span>${svg("down", "", "chev")}${select}</span>`;
}

function rangeTool(spec) {
  return seg(spec.action, spec.options, spec.value);
}

// The Mac toolbar's controls, when the page draws the toolbar (in a browser). The search field
// is kept while its page is shown, so typing never loses focus.
function renderTools() {
  if (!mac() || nativeShell) return;
  const spec = toolSpec();
  const sig = JSON.stringify([S.page, spec?.kind, spec?.action, spec?.filter, spec?.kind === "range" ? spec.value : null]);
  if (sig === S.toolsSig) return;
  S.toolsSig = sig;
  if (!spec) nodes.tools.innerHTML = "";
  else if (spec.kind === "range") nodes.tools.innerHTML = rangeTool(spec);
  else {
    const field = nodes.tools.querySelector(`[data-input="${spec.action}"]`);
    if (!field) nodes.tools.innerHTML = `${searchTool(spec)}<span data-region="filter"></span>`;
    const slot = nodes.tools.querySelector('[data-region="filter"]');
    if (slot) slot.innerHTML = spec.filter ? filterTool(spec.filter) : "";
  }
}

function renderHeader() {
  nodes.pageTitle.textContent = headerTitle();
  nodes.pageSub.textContent = pageSubtitle();
  nodes.pageSub.hidden = !nodes.pageSub.textContent;
  const item = reading();
  nodes.toolbarLeft.innerHTML = item
    ? `<button type="button" class="icon-btn" data-action="reading-back" aria-label="Back" title="Back">${svg("back")}</button>`
    : `<button type="button" class="icon-btn tb-btn" data-action="side" aria-label="Show Sidebar" title="Show Sidebar">${svg("side")}</button>`;
  renderTools();
  nativeSync();
}

// Called by the SwiftUI window when one of its toolbar controls is used.
function talkiesTool(action, value) {
  if (action === "hist-query") {
    S.hist.query = String(value || "").trim();
    searchHistory();
  } else if (action === "dict-query") {
    S.dictQuery = String(value || "");
    updateDictionary();
  } else if (action === "hist-filter") {
    setHistFilter(String(value));
  } else if (action === "home-range" || action === "insight-range") {
    setRange(action, Number(value));
  }
}

async function setRange(action, days) {
  if (action === "home-range") {
    S.homeDays = days;
    renderHeader();
    await load("home");
  } else {
    S.insightDays = days;
    renderHeader();
    updatePage();
    await load("insights");
  }
}

async function setHistFilter(filter) {
  S.hist.filter = filter;
  S.hist.loaded = false;
  S.reading = false;
  renderHeader();
  updateHistory();
  await loadHistory({ reset: true });
  updateHistory();
}

/* The background (Settings, Window): the gradient, a quieter one, or a flat colour. */
function applyBackground() {
  root.dataset.grad = gradient();
  nativeSync();
}

async function setBackground(select) {
  const before = S.settings?.background || "rich";
  if (S.settings) S.settings.background = select.value;
  applyBackground();
  try {
    const response = await sendJson("/api/appearance", "POST", { background: select.value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    if (S.settings) S.settings.background = before;
    select.value = before;
    showToast(error.message, "error");
  }
  applyBackground();
}

function talkKey() {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  return describeBinding(binding);
}

function renderStatus() {
  const service = S.service || {};
  let state = "ready";
  let title = "Ready";
  let detail = `Hold ${talkKey()} to dictate`;
  if (S.offline || service.ok === false) {
    state = "offline";
    title = "Not running";
    detail = service.error || "Talkies isn’t responding";
  } else if (service.state === "recording") {
    state = "recording";
    const long = service.mode === "note" || service.mode === "meeting";
    title = service.mode === "note" ? "Recording a voice note" : service.mode === "meeting" ? "Recording a meeting" : "Listening";
    detail = long ? "Stop to save it" : "Let go to paste";
  } else if (service.busy) {
    state = "busy";
    title = "Transcribing";
    detail = service.model || "";
  } else if (service.model_download?.state === "downloading" || service.model_download?.state === "loading") {
    state = "busy";
    title = "Downloading the speech model";
    detail = service.model_download.state === "loading" ? "Getting it ready" : `${service.model_download.percent || 0}%`;
  } else if (service.model_ready === false) {
    title = "Almost ready";
    detail = "Download the speech model";
  }
  S.status = { state, title, detail };
  nativeSync();
  nodes.sideFoot.dataset.state = state;
  nodes.sideFoot.innerHTML = `<b><i></i>${esc(title)}</b>${detail ? `<span>${esc(detail)}</span>` : ""}`;
  renderBanner();
}

function renderBanner() {
  const service = S.service || {};
  const missing = Object.entries(service.permissions || {}).filter(([, granted]) => !granted);
  let html = "";
  let tone = "info";
  if (S.offline) {
    tone = "error";
    html = `<span>Talkies isn’t responding. ${
      mac() ? "Open Talkies from Applications, or run" : "Run"
    } <code>talkies restart</code>.</span><button type="button" class="btn pri" data-action="reconnect">Try again</button>`;
  } else if (missing.length) {
    const names = missing.map(([key]) => PERMISSION_LABELS[key]?.[0] || key).join(" and ");
    html = `<span>Talkies needs ${esc(names)} to hear the talk key and paste.</span><a class="btn pri" href="x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility">Open Settings</a>`;
  }
  nodes.banner.hidden = !html;
  nodes.banner.dataset.tone = tone;
  if (html) nodes.banner.innerHTML = html;
}

const PERMISSION_LABELS = {
  accessibility: ["Accessibility", "Lets Talkies paste at your cursor"],
  input_monitoring: ["Input Monitoring", "Lets Talkies hear the talk key"],
  microphone: ["Microphone", "Lets Talkies hear you"],
};

/* ---------- pages ---------- */

function mountPage() {
  // Pages with inputs keep a fixed skeleton so typing never loses focus; the rest redraw whole.
  const split = S.page === "history";
  if (split) {
    nodes.scroller.dataset.fill = "1";
    nodes.page.dataset.layout = "split";
  } else {
    delete nodes.scroller.dataset.fill;
    delete nodes.page.dataset.layout;
  }
  if (S.page === "history") {
    const lists = '<div class="list" data-region="list"></div><div class="reading" data-region="detail"></div>';
    // GNOME keeps search and the filter in the page, above the list and the pane.
    nodes.page.innerHTML = mac()
      ? lists
      : `<div class="tools-row">${searchTool(toolSpec())}<span data-region="filter"></span></div><div class="cols">${lists}</div>`;
  } else if (S.page === "dictionary") {
    nodes.page.innerHTML = `
      ${mac() ? "" : `<div class="tools-row">${searchTool(toolSpec())}</div>`}
      <div data-region="app-learned"></div>
      <div class="sh"><h2>Add a word</h2></div>
      <form class="grp addform" data-form="dict">
        <label>When it hears<input class="field" name="phrase" maxlength="100" placeholder="cube control (optional)" autocomplete="off" spellcheck="false"></label>
        <label>Write<input class="field" name="replacement" maxlength="200" required placeholder="kubectl" autocomplete="off" spellcheck="false"></label>
        <button type="submit" class="btn pri">Add word</button>
      </form>
      <p class="form-state" data-region="dict-state" role="status"></p>
      <div class="sh"><h2>Your words</h2><span class="aside" data-region="dict-cap"></span></div>
      <div data-region="dict"></div>
      <p class="note">Talkies spells these your way. Fixing a dictation in History, or where you dictated it, suggests words to add here.${
        mac() ? " Coming from Wispr Flow? Run <code>talkies import-wispr</code> in Terminal to bring your dictionary over." : ""
      }</p>
      <div class="sh"><h2>Snippets</h2></div>
      <form class="grp addform" data-form="snip">
        <label>When you say<input class="field" name="trigger" maxlength="60" required placeholder="my calendar link" autocomplete="off" spellcheck="false"></label>
        <label>Write<textarea class="field" name="expansion" maxlength="4000" required rows="1" placeholder="https://cal.com/you" spellcheck="false"></textarea></label>
        <button type="submit" class="btn pri">Add snippet</button>
      </form>
      <p class="form-state" data-region="snip-state" role="status"></p>
      <div data-region="snips"></div>
      <p class="note">Say a phrase, and Talkies writes your saved text in its place: a link, an address, a sign-off. In dictations and notes, not meetings.</p>`;
  } else if (S.page === "shortcuts") {
    nodes.page.innerHTML = `<div class="form"><div data-region="keys"></div><div data-region="talk-key"></div></div>`;
  } else if (S.page === "meetings") {
    mountMeetings();
    return;
  } else if (S.page === "live") {
    mountLive();
    return;
  } else {
    nodes.page.innerHTML = "";
  }
  updatePage();
}

function updatePage() {
  const page = S.page;
  if (page === "home") nodes.page.innerHTML = homePage();
  else if (page === "insights") nodes.page.innerHTML = insightsPage();
  else if (page === "notes") nodes.page.innerHTML = notesPage();
  else if (page === "settings") nodes.page.innerHTML = settingsPage();
  else if (page === "history") updateHistory();
  else if (page === "dictionary") {
    updateDictionary();
    updateSnippets();
  }
  else if (page === "shortcuts") updateShortcuts();
  else if (page === "meetings") updateMeetings();
  else if (page === "live") updateLive();
}

function region(name) {
  return nodes.page.querySelector(`[data-region="${name}"]`);
}

/* Home: is this worth it? */

function homePage() {
  const data = S.insights.get(S.homeDays);
  if (!data) return `<p class="empty">Loading…</p>`;
  if (!data.first_day) return firstRunPage();
  const week = S.homeDays === 7;
  const words = data.words;
  const daily = data.daily;
  const shown = week ? daily.slice(-14) : daily.slice(-30);
  const lead = week
    ? compareLead(words, sum(daily.slice(-14, -7).map((d) => d.words)), data.first_day)
    : `${fmt(data.dictations)} ${plural(data.dictations, "dictation")} since ${longDate(data.since)}.`;
  const legend = week
    ? `<span class="legend"><span><i style="background:var(--barThen)"></i>Last week</span><span><i style="background:var(--barNow)"></i>This week</span></span>`
    : "";
  return `
    <div class="head"><div><h2 class="big">${fmt(words)} ${plural(words, "word")} ${week ? "this week" : "this month"}</h2>
      <p class="lead">${esc(lead)}</p></div>${mac() ? "" : rangeTool(toolSpec())}</div>
    ${modelMissing() ? setupPanel() : ""}
    <div class="sh"><h2>Words per day</h2>${legend}</div>
    ${chart(shown, week ? 7 : 0)}
    <div class="sh"><h2>Recent</h2><button type="button" class="link" data-page-link="history">Show all</button></div>
    ${
      S.recent.length
        ? `<div class="grp">${S.recent.slice(0, 3).map((item) => histRow(item, { link: true })).join("")}</div>`
        : '<div class="grp"><p class="empty">Nothing yet.</p></div>'
    }
    ${modelMissing() ? "" : setupPanel()}`;
}

// The sentence under the weekly total: the comparison that explains it. Only gains are called
// out; a quieter week is stated, not scored.
function compareLead(now, before, firstDay) {
  const started = parseDay(firstDay);
  if (Date.now() - started.getTime() < 7 * 86400000) return "Your first week with Talkies.";
  if (!before) return "Nothing the week before.";
  const last = `last week’s ${fmt(before)} ${plural(before, "word")}`;
  const ratio = now / before;
  const spelled = ["", "", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
  if (ratio >= 2.5) {
    const n = Math.round(ratio);
    return `About ${spelled[n] || fmt(n)} times ${last}.`;
  }
  if (ratio >= 2.05) return `More than twice ${last}.`;
  if (ratio >= 1.95) return `Twice ${last}.`;
  if (ratio >= 1.75) return `Nearly twice ${last}.`;
  if (ratio >= 1.1) return `${Math.round((ratio - 1) * 100)}% more than ${last}.`;
  if (ratio > 0.9) return `About the same as ${last}.`;
  return `Last week, ${fmt(before)} ${plural(before, "word")}.`;
}

function sum(values) {
  return values.reduce((a, b) => a + b, 0);
}

// Words per day as bars: the week before in grey, this week in aqua; the peak is labelled, and
// every day's value is in the chart's label for screen readers, zeros included.
function chart(days, firstCurrent) {
  const values = days.map((d) => d.words);
  const top = Math.max(0, ...values);
  const peak = top ? values.indexOf(top) : -1;
  const month = days.length > 14;
  const label = `Words per day: ${days
    .map((d, i) => `${parseDay(d.date).toLocaleDateString(undefined, { day: "numeric", month: "long" })}: ${fmt(values[i])}`)
    .join(", ")}`;
  const bars = values
    .map(
      (v, i) =>
        `<i class="${i >= firstCurrent ? "wk" : ""}${i === peak ? " top" : ""}" data-v="${fmt(v)}" style="height:${
          v ? Math.max(2, (v / top) * 100) : 0
        }%" title="${esc(
          parseDay(days[i].date).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }),
        )}: ${fmt(v)} ${plural(v, "word")}"></i>`,
    )
    .join("");
  const labels = days
    .map((d, i) => {
      const date = parseDay(d.date);
      if (!month) return `<span>${esc(shortDay(d.date))}<b>${date.getDate()}</b></span>`;
      // A month reads like a calendar: every day's date, and the month's name where the
      // chart starts and where a new month begins; weekends a shade quieter.
      const monthName = i === 0 || date.getDate() === 1 ? date.toLocaleDateString(undefined, { month: "short" }) : "";
      const weekend = date.getDay() === 0 || date.getDay() === 6;
      return `<span class="${weekend ? "we" : ""}">${monthName ? esc(monthName) : "&nbsp;"}<b>${date.getDate()}</b></span>`;
    })
    .join("");
  return `<div class="grp chart${month ? " month" : ""}" style="--n:${days.length}" role="img" aria-label="${esc(label)}"><div class="bars" aria-hidden="true">${bars}</div><div class="days" aria-hidden="true">${labels}</div></div>`;
}

function firstRunPage() {
  const live = S.service?.state === "recording";
  const key = talkKey();
  const noteChord = noteKeys();
  const notes = noteChord ? caps(noteChord, !mac()) : "";
  const first = modelMissing() ? setupPanel() : "";
  return `
    <h2 class="big">Welcome to Talkies</h2>
    <p class="lead">Speech becomes text on ${where()}. No account, and nothing is uploaded.</p>
    ${first}
    <div class="sh"><h2>Try it</h2></div>
    <div class="grp try">
      <span class="keycap${live ? " lit" : ""}">${esc(key)}</span>
      <b>${live ? "Listening. Let go to paste." : `Hold ${esc(key)}, say something, then let go`}</b>
      <p>Click into any text field first. What you say is pasted at the cursor, and every dictation shows up here.</p>
      ${notes ? `<p>For a voice note that is kept and never pasted, press <span class="keys">${notes}</span>.</p>` : ""}
    </div>
    ${first ? "" : setupPanel()}`;
}

// The service has said its speech model isn't downloaded (an older service says nothing).
function modelMissing() {
  return S.service?.model_ready === false && !S.offline;
}

function setupPanel() {
  const service = S.service || {};
  const steps = [];
  // First: nothing is transcribed until the speech model is on this computer. A better default
  // (Parakeet v3 where v2 or Whisper stands in) is offered the same way; dictation works meanwhile.
  const fetching = ["downloading", "loading"].includes(service.model_download?.state);
  const modelDone = Boolean(service.model_ready) && !service.model_upgrade && !fetching;
  if (service.model_ready !== undefined && !S.offline) steps.push(["model", modelDone, null]);
  if (service.permissions) {
    const ok = Object.values(service.permissions).every(Boolean);
    steps.push(["Allow Accessibility and Input Monitoring", ok, "settings"]);
  }
  steps.push(["Choose a talk key", Boolean(S.hotkey?.binding || service.hold_key), "shortcuts"]);
  steps.push(["Try your first dictation", Boolean(S.count), null]);
  steps.push(["Add a word Talkies gets wrong", Boolean(S.settings?.replacements?.length), "dictionary"]);
  const done = steps.filter((step) => step[1]).length;
  if (done === steps.length) return "";
  return `<div class="sh"><h2>Finish setting up</h2><span class="aside">${done} of ${steps.length} done</span></div>
    <div class="grp todo">${steps
      .map(
        ([text, ok, page]) =>
          text === "model" ? modelStep(service, ok) : `<div class="row"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span><span>${esc(text)}</span>${
            !ok && page ? `<button type="button" class="link" data-page-link="${page}">${page === "settings" ? `Open ${pageLabel("settings")}` : page === "shortcuts" ? "Choose" : "Add one"}</button>` : "<span></span>"
          }</div>`,
      )
      .join("")}</div>`;
}

// The speech model's step: its size and a Download button; then a progress bar in megabytes
// and percent; an error with Retry when the download failed.
function modelStep(service, ok) {
  // A download of the model for meetings is shown under Settings, Meetings, not here.
  const download = service.model_download_for === "meetings" ? {} : service.model_download || {};
  const name = modelName(download.model || service.model_needed);
  const size = sizeLabel(download.total || service.model_size);
  const better = Boolean(service.model_ready && service.model_upgrade);
  let detail = better
    ? `${name}${size ? `, ${size}` : ""}: fewer mistakes than ${modelName(service.model)}, which you dictate with until it’s here.`
    : `${name}${size ? `, ${size}` : ""}. It stays on ${where()}, and transcribing never needs the internet.`;
  let extra = "";
  let action = "<span></span>";
  if (ok) {
    detail = `${name} is on ${where()}.`;
  } else if (download.state === "downloading") {
    const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
    const total = download.total ? ` of ${fmt(megabytes(download.total))} MB` : " MB";
    detail = `${fmt(megabytes(download.done))}${total}, ${percent}%`;
    extra = `<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span>`;
  } else if (download.state === "loading") {
    detail = "Downloaded. Getting it ready…";
    extra = '<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="100"><i style="width:100%"></i></span>';
  } else if (download.state === "failed") {
    detail = `Couldn’t download it. ${String(download.error || "Something went wrong").replace(/\.$/, "")}.`;
    action = '<button type="button" class="btn pri" data-action="model-download">Retry</button>';
  } else {
    action = `<button type="button" class="btn pri" data-action="model-download"${S.modelAsked ? " disabled" : ""}>Download</button>`;
  }
  const tone = download.state === "failed" && !ok ? " err" : "";
  return `<div class="row model-step" data-region="model-step"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span><span class="step"><span>${better ? "Download the better speech model" : "Download the speech model"}</span><span class="s${tone}" aria-live="polite">${esc(detail)}</span>${extra}</span>${action}</div>`;
}

function megabytes(bytes) {
  return Math.round((Number(bytes) || 0) / 1e6);
}

// Bytes as Finder and Files show them: "2.5 GB", "661 MB".
function sizeLabel(bytes) {
  const value = Number(bytes) || 0;
  if (!value) return "";
  return value >= 1e9 ? `${(value / 1e9).toFixed(1)} GB` : `${fmt(megabytes(value))} MB`;
}

async function downloadModel(body = {}) {
  S.modelAsked = true;
  updatePage();
  try {
    const response = await sendJson("/api/model/download", "POST", body);
    S.service = { ...(S.service || {}), ...response };
    // Another download holds the line: one at a time.
    if (response.started === false && ["downloading", "loading"].includes(response.model_download?.state)) {
      showToast(`${modelName(response.model_download.model)} is downloading. Try again once it’s done`);
    }
  } catch (error) {
    showToast(error.message, "error");
  }
  S.modelAsked = false;
  await loadHealth();
  if (S.page === "home") updatePage();
}

/* Insights: for the curious */

function insightsPage() {
  const data = S.insights.get(S.insightDays);
  if (!data) return `<p class="empty">Loading…</p>`;
  const title =
    S.insightDays === 7 ? "this week" : S.insightDays === 30 ? "this month" : "since you started";
  const daily = data.daily;
  const pace = data.weekly.map((w) => w.wpm).filter((v) => v);
  const fixes = data.weekly.map((w) => w.fixed_pct).filter((v) => v !== null && v !== undefined);
  const apps = data.apps;
  const maxApp = Math.max(1, ...apps.map((a) => a.words));
  const maxHour = Math.max(1, ...data.hours.flat());
  const lastFix = fixes.length ? fixes[fixes.length - 1] : null;
  const typing = data.typing_wpm || TYPING_WPM;
  // Time saved: each dictation typed at the user's typing speed against the time it took to say.
  const lead = data.wpm
    ? `Dictating at ${data.wpm} wpm saved about ${fmtMin(data.saved_minutes)} over typing at ${typing} wpm.`
    : `Time saved shows here once you’ve dictated, against typing at ${typing} wpm.`;
  const streak = data.streak;
  const numbers = [
    [plural(data.dictations, "Dictation"), fmt(data.dictations), ""],
    ["Average pace", data.wpm ? `${data.wpm} wpm` : "–", data.previous_wpm && data.wpm > data.previous_wpm ? `Up from ${data.previous_wpm} wpm` : ""],
    ["Time saved", fmtMin(data.saved_minutes), `Each dictation against typing it at ${typing} wpm`],
    streak ? ["Day streak", `${streak.current} ${plural(streak.current, "day")}`, streak.longest > streak.current ? `Your best is ${streak.longest}` : ""] : null,
    ["Dictations you fixed", lastFix === null ? "–" : fmtPct(lastFix), fixes.length > 1 ? `Was ${fmtPct(fixes[0])}` : ""],
  ].filter(Boolean);
  return `
    <div class="head"><div><h2 class="big">${fmt(data.words)} ${plural(data.words, "word")} ${title}</h2>
      <p class="lead">${esc(lead)}</p></div>${mac() ? "" : rangeTool(toolSpec())}</div>
    <div class="sh"><h2>Words per day</h2><span class="aside">Last 30 days</span></div>
    ${chart(daily, 0)}
    <div class="two">
      <div><div class="sh"><h2>Speaking pace</h2><span class="aside">${pace.length} ${plural(pace.length, "week")}</span></div><div class="grp pad">
        ${pace.length > 1 ? spark(pace, `${pace[0]} wpm`, `${pace[pace.length - 1]} wpm`) : '<p class="dim">Shows up after two weeks of dictation.</p>'}</div></div>
      <div><div class="sh"><h2>Fixes needed</h2><span class="aside">Dictations you edited</span></div><div class="grp pad">
        ${fixes.length > 1 ? spark(fixes, `${fmtPct(fixes[0])} then`, `${fmtPct(fixes[fixes.length - 1])} now`) : '<p class="dim">Shows up after two weeks of dictation.</p>'}</div></div>
    </div>
    <div class="two">
      <div><div class="sh"><h2>Where you dictate</h2></div><div class="grp pad hrows">
        ${
          apps.length
            ? apps
                .map(
                  (a) =>
                    `<div class="r"><span title="${esc(a.name)}">${esc(a.name)}</span><span><span class="bar" style="width:${(a.words / maxApp) * 100}%"></span></span><span class="v">${fmt(a.words)}</span></div>`,
                )
                .join("")
            : '<p class="dim">No dictations in this range.</p>'
        }</div></div>
      <div><div class="sh"><h2>When you talk</h2><span class="aside">Two-hour blocks</span></div><div class="grp pad">
        <div class="hgrid">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
          .map(
            (day, di) =>
              `<span>${day}</span>${data.hours[di]
                .map((v, hi) => {
                  const pct = v ? Math.round((v / maxHour) * 86) + 10 : 4;
                  return `<i title="${day} ${hi * 2}:00 to ${hi * 2 + 2}:00: ${fmt(v)} ${plural(v, "word")}" style="background:color-mix(in srgb,var(--barNow) ${pct}%,var(--grp))"></i>`;
                })
                .join("")}`,
          )
          .join("")}<span></span>${Array.from({ length: 12 }, (_, i) => `<span>${i % 2 ? "" : i * 2}</span>`).join("")}</div></div></div>
    </div>
    <div class="sh"><h2>In numbers</h2></div>
    <div class="grp">${numbers
      .map(([label, value, detail]) => `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><span class="v">${esc(value)}</span></div>`)
      .join("")}${optionRows(S.settings?.options || {}, ["typing_wpm"]).join("")}</div>
    <p class="note">Calculated on ${where()} from your history.</p>`;
}

/* History: fix and reuse */

function updateHistory() {
  const list = region("list");
  const detail = region("detail");
  if (!list) return;
  const filterSlot = region("filter");
  if (filterSlot) filterSlot.innerHTML = filterTool(toolSpec()?.filter || { action: "hist-filter", options: histFilters(), value: S.hist.filter });
  renderTools();
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  const page = narrow() && S.reading && item;
  list.hidden = Boolean(page);
  detail.hidden = narrow() && !page;
  if (!S.hist.loaded) {
    list.innerHTML = '<p class="empty">Loading…</p>';
    detail.innerHTML = "";
    return;
  }
  if (S.hist.error) {
    list.innerHTML = `<p class="empty">Couldn’t load history: ${esc(S.hist.error)}</p>`;
    detail.innerHTML = "";
    return;
  }
  if (!S.hist.items.length) {
    list.innerHTML = `<p class="lead">${
      S.hist.query || S.hist.filter !== "all"
        ? "Nothing matches."
        : `Nothing yet. Hold ${esc(talkKey())} and speak, and your words land here.`
    }</p>`;
    detail.innerHTML = "";
    return;
  }
  const groups = [];
  for (const entry of S.hist.items) {
    const label = dayLabel(entry.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(entry);
  }
  list.innerHTML =
    groups
      .map(
        ([label, items]) =>
          `<div class="day">${esc(label)}</div><div class="grp" role="listbox" aria-label="${esc(label)}">${items
            .map((entry) => histRow(entry, { selectable: true }))
            .join("")}</div>`,
      )
      .join("") +
    (S.hist.hasMore ? '<button type="button" class="btn older" data-action="hist-more">Show older</button>' : "");
  const shownId = detail.dataset.shown;
  if (S.multi.size > 1) {
    detail.innerHTML = bulkCard();
    detail.dataset.shown = "";
    return;
  }
  const chatting = chatFocus();
  S.chatTarget = null;
  detail.innerHTML = item ? detailCard(item) : "";
  updateChat(chatting);
  // The pane fades in when it shows another item, not on every redraw of the same one.
  if (String(item?.id) === shownId) detail.querySelector?.(".det")?.style.setProperty("animation", "none");
  detail.dataset.shown = String(item?.id ?? "");
  if (item?.metadata?.voices_status === "working") watchVoices(item.id);
  if (item) loadPeaks(item);
}

function histRow(item, { selectable = false, link = false } = {}) {
  const failed = item.status === "failed";
  const text = failed ? recoveryTitle(item) : compact(item.text) || "No speech";
  // A word the dictionary corrected is underlined here as in the pane.
  const diff = !failed && item.raw_text && !item.metadata?.source && !rewritten(item) ? wordDiff(compact(item.raw_text), compact(item.text)) : null;
  const html = diff && diff.pairs.length ? diff.html : esc(text);
  const app = `${appName(item)}${failed && item.audio_path ? " · recording saved" : ""}${failed && item.metadata?.recovery?.reason === "no_output" ? ` · ${recoverySignal(item)}` : ""}${item.status === "cancelled" ? ", discarded" : ""}${shadowDiffers(item) ? " · shadow differs" : ""}`;
  const when = !selectable && dayLabel(item.created_at) !== "Today" ? shortWhen(item.created_at) : timeLabel(item.created_at);
  const attrs = selectable
    ? `data-action="select" data-id="${item.id}" role="option" aria-selected="${S.multi.size ? S.multi.has(item.id) : item.id === S.sel}"`
    : `data-action="open-item" data-id="${item.id}"`;
  return `<button type="button" class="row${failed || item.status === "cancelled" ? " dim" : ""}" ${attrs}><span><span class="say">${html}</span><span class="app-n">${esc(app)}</span></span><span class="tm">${esc(when)}</span></button>`;
}

function recoveryTitle(item) {
  return ({
    empty_capture: "No audio captured",
    no_output: "No text returned",
    capture_error: "Recording interrupted",
    transcription_error: "Transcription failed",
    processing_error: "Processing failed",
    interrupted: "Transcription interrupted",
  })[item.metadata?.recovery?.reason] || "Transcription failed";
}

function recoverySignal(item) {
  return ({ empty: "no audio frames", silent: "silent recording", quiet: "very quiet recording", present: "sound detected" })[item.metadata?.recovery?.signal] || "audio level unknown";
}

function recoveryGuidance(item) {
  const recovery = item.metadata?.recovery;
  if (!recovery) return "";
  let message = "";
  if (recovery.reason === "no_output" && recovery.raw_words > 0) {
    message = "Recognition returned words, but cleanup left no text. The original recording is available for review.";
  } else if (recovery.reason === "no_output") {
    message = ({
      present: "Sound was detected, but the model returned no text. Listen to check what was recorded before retrying.",
      quiet: "The recording is very quiet. Listen before retrying, and check the selected microphone for future recordings.",
      silent: "The recording is silent. Listen to confirm, and check the selected microphone for future recordings.",
      unknown: "The model returned no text. Listen to check what was recorded before retrying.",
    })[recovery.signal] || "The model returned no text. Listen to check what was recorded before retrying.";
  } else if (recovery.reason === "capture_error") {
    message = "The recording stopped unexpectedly. Any saved audio may end before you finished speaking.";
  }
  return message ? `<p class="why">${esc(message)}</p>` : "";
}

function recoveryDetails(item) {
  const recovery = item.metadata?.recovery;
  const rows = [];
  if (item.metadata?.error) rows.push(`<p>${esc(item.metadata.error)}</p>`);
  if (recovery) {
    const seconds = [
      ["Saved audio", recovery.audio_seconds], ["Recording session", recovery.wall_seconds],
    ];
    for (const [label, value] of seconds) {
      if (Number.isFinite(value) && value >= 0) rows.push(`<p>${label} · ${esc(fmtSeconds(value))}</p>`);
    }
    for (const [label, value] of [["Peak", recovery.peak_dbfs], ["Average", recovery.rms_dbfs]]) {
      if (Number.isFinite(value)) rows.push(`<p>${label} · ${value.toFixed(1)} dBFS</p>`);
    }
    rows.push(`<p>Audio level · ${esc(recoverySignal(item))}. Sound level does not establish whether speech is present.</p>`);
  }
  return rows.length ? `<details class="why"><summary>${item.metadata?.error ? "Error details" : "Recording details"}</summary>${rows.join("")}</details>` : "";
}

function detailCard(item) {
  const failed = item.status === "failed";
  const titled = item.mode === "meeting" || item.mode === "note";
  const renaming = titled && S.titleEdit?.id === item.id;
  const head = renaming
    ? `<form class="askq title-form" data-form="title"><input class="field" name="title" data-input="title-text" maxlength="120" value="${esc(S.titleEdit.text)}" aria-label="Title" placeholder="${esc(appName({ ...item, metadata: {} }))}" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri">Save</button><button type="button" class="btn" data-action="title-cancel">Cancel</button></form>`
    : `<div class="dh"><b>${esc(appName(item))}${titled ? ` <button type="button" class="link" data-action="title-edit">Rename</button>` : ""}</b><span>${esc(whenLong(item.created_at))}</span></div>`;
  const discarded = item.status === "cancelled" ? `<p class="why">Discarded: it no longer counts in your stats, and Ask and AI assistants leave it out. Restore brings it back.</p>${deleteCard(item)}` : "";
  const busy = S.busy.has(item.id);
  if (S.editing) {
    return `<div class="det">${head}
      <textarea class="field" data-input="draft" aria-label="Transcript text">${esc(S.draft?.id === item.id ? S.draft.text : item.text)}</textarea>
      <div class="acts"><button type="button" class="btn pri" data-action="edit-save"${busy ? " disabled" : ""}>Save</button><button type="button" class="btn" data-action="edit-cancel">Cancel</button><span class="note" style="margin:0">${mac() ? "⌘↩ saves, esc cancels" : "Ctrl+Enter saves, Esc cancels"}</span></div></div>`;
  }
  if (failed) {
    return `<div class="det">${head}<div class="txt">${esc(recoveryTitle(item))}.</div>
      ${recoveryGuidance(item)}
      <p class="why">${item.audio_path ? "The recording is saved. You can listen now or retry transcription later." : "No recording is available to retry."}</p>
      ${recoveryDetails(item)}
      ${item.text ? `<div class="sect">Partial transcript</div><div class="txt">${esc(item.text)}</div><p class="why">This transcript may be incomplete.</p>` : ""}
      ${inputsEnded(item)}${discarded}${player(item)}
      <div class="acts" style="margin-top:16px">${item.audio_path ? `<button type="button" class="btn pri" data-action="retry"${busy ? " disabled" : ""}>${busy ? "Transcribing…" : "Retry transcription"}</button>` : ""}${statusButton(item)}</div>${folderRow([item.id], item.folder_id)}</div>`;
  }
  // Imported dictations: the other app's own formatting, not Talkies' dictionary, made the changes.
  // A rewrite by app changes far more than the dictionary does: no word-by-word comparison.
  const diff = item.raw_text && !item.metadata?.source && !rewritten(item) && !item.metadata?.spoken_edit ? wordDiff(item.raw_text, item.text) : null;
  const body = diff && diff.pairs.length ? diff.html : esc(item.text);
  let note = "";
  if (diff && diff.pairs.length) {
    const [wrote, heard] = diff.pairs[0];
    const more = diff.pairs.length > 1 ? `, and ${diff.pairs.length - 1} more` : "";
    note = `<p class="why">${item.edited ? "You changed it to" : "Talkies wrote"} <b>${esc(wrote)}</b> where it heard “${esc(heard)}”${more}${item.edited ? "." : ", from your dictionary."}</p>`;
  }
  const seconds = item.duration_seconds;
  const pace = seconds && item.words ? Math.round((item.words / seconds) * 60) : null;
  const model = item.metadata?.model || S.service?.model || S.settings?.model || "–";
  const long = item.mode === "meeting" || item.mode === "note";
  // Written up from a transcript corrected since: said here as in the Markdown note.
  const rewrite = S.notesModel && !(S.notesModel.cloud && item.metadata?.private)
    ? ` · <button type="button" class="link" data-action="write-up" data-with="local" data-id="${item.id}"${S.writing.includes(item.id) ? " disabled" : ""}>Rewrite</button>`
    : "";
  const stale = item.summary_stale ? `<p class="why stale">Summary written before the transcript was corrected${rewrite}</p>` : "";
  const summary = long && item.metadata?.summary
    ? `<div class="sect">Notes</div>${stale}<div class="summary">${markdown(item.metadata.summary)}</div><p class="why">Written up by ${esc(item.metadata.summary_model || "a local model")}${templateLabel(item.metadata.summary_template) ? ` with the ${esc(templateLabel(item.metadata.summary_template))} template` : ""}. <button type="button" class="link" data-action="copy-notes">Copy notes</button></p>`
    : "";
  if (item.metadata?.transform) note += rewriteNote(item, busy);
  if (item.metadata?.spoken_edit) note += spokenEditNote(item, busy);
  if (item.mode === "command" && item.metadata?.instruction) {
    note = `<p class="why">You said <b>“${esc(item.metadata.instruction)}”</b>${item.metadata.selection_chars ? ` to ${fmt(item.metadata.selection_chars)} selected characters` : ""}, and ${esc(item.metadata.model || "the local model")} wrote this.</p>`;
  }
  // A meeting as said, line by line and by speaker, until the user edits its text.
  const segments = item.mode === "meeting" && !item.edited ? item.metadata?.segments || [] : [];
  const text = segments.length
    ? `<div class="lines">${transcriptLines(segments, item.metadata?.voices)}</div>`
    : `<div class="txt">${body || '<span class="dim">No speech</span>'}</div>`;
  if (segments.length) note = voicesNote(item) + speakersCard(item);
  const menu = [
    item.audio_path ? '<button type="button" role="menuitem" data-action="compare-open">Compare models…</button>' : "",
    item.status === "cancelled"
      ? '<button type="button" role="menuitem" data-action="restore">Restore</button><button type="button" role="menuitem" class="del" data-action="delete-ask">Delete permanently…</button>'
      : '<button type="button" role="menuitem" class="del" data-action="discard">Discard</button>',
  ].join("");
  return `<div class="det">${head}${summary}${long && summary ? '<div class="sect">Transcript</div>' : ""}${text}${inputsEnded(item)}${discarded}${note}${shadowCard(item)}${learnedCard(item)}
    ${long ? `<div class="acts" style="margin:0 0 4px">${privateSwitch(Boolean(item.metadata?.private), item.id)}<span class="note" style="margin:0">${item.metadata?.private ? "Kept away from AI assistants" : "Can be shared with AI assistants"}</span></div>` : ""}
    ${long && (!item.metadata?.private || localNotes()) ? writeUpRow(item.id, { privateOnly: Boolean(item.metadata?.private) }) : ""}
    ${long ? sendRow(item) : ""}
    ${long && !["failed", "cancelled"].includes(item.status) && item.text ? chatPanel({ transcript_id: item.id }) : ""}
    ${long ? '<div style="height:16px"></div>' : ""}${player(item)}${compareCard(item)}
    ${folderRow([item.id], item.folder_id)}
    ${item.metadata?.model_notice ? `<p class="why">${esc(item.metadata.model_notice)}.</p>` : ""}
    <dl class="facts"><div><dt>Words</dt><dd>${fmt(item.words)}</dd></div><div><dt>Pace</dt><dd>${pace && pace < 400 ? `${pace} wpm` : "–"}</dd></div><div><dt>Length</dt><dd>${seconds ? fmtSeconds(seconds) : "–"}</dd></div><div><dt>Model</dt><dd class="model" title="${esc(model)}">${esc(modelName(model)).replace(/\S+/g, (word) => `<span>${word}</span>`)}</dd></div></dl>
    <div class="acts"><button type="button" class="btn pri" data-action="copy"${busy ? " disabled" : ""}>${svg("copy")}Copy</button><button type="button" class="btn" data-action="edit">Fix a word</button>
      <details class="more"><summary class="btn icon" aria-label="More" title="More">${svg("more")}</summary><div class="menu-pop" role="menu">${menu}</div></details></div></div>`;
}

// An input that ended while it recorded (a microphone unplugged mid-call), and what went on.
function inputsEnded(item) {
  const ended = item.metadata?.inputs_ended;
  if (!Array.isArray(ended) || !ended.length) return "";
  const meeting = item.mode === "meeting";
  const gone = new Set(ended.map((e) => e?.input));
  return ended.map((e) => {
    const at = timeLabel(e?.at);
    const when = at ? ` at ${at}` : "";
    if (e?.input === "call") {
      return `<p class="why">The other side of the call stopped recording${esc(when)}${gone.has("microphone") ? "." : "; your microphone kept recording."}</p>`;
    }
    return `<p class="why">Your microphone stopped${esc(when)}${meeting && !gone.has("call") ? "; the call kept recording." : "."}</p>`;
  }).join("");
}

// A dictation the local model rewrote for its app (not one pasted as spoken, or put back).
function rewritten(item) {
  const t = item.metadata?.transform;
  return Boolean(t && !t.fallback && !t.undone);
}

function rewriteNote(item, busy) {
  const t = item.metadata.transform;
  const app = esc(t.app || appName(item));
  const cloud = editor(S.settings || {});
  const again = `<button type="button" class="btn" data-action="xform-retry"${busy ? " disabled" : ""}${cloud ? ` title="Sends what you said to ${esc(cloud.company || cloud.name)}"` : ""}>Rewrite again${cloud ? ` with ${esc(cloud.name)}` : ""}</button>`;
  let what;
  let buttons = again;
  if (t.fallback) {
    what = `Pasted as spoken: ${esc(t.fallback.charAt(0).toLowerCase() + t.fallback.slice(1))}.`;
  } else if (t.undone) {
    what = `${t.kind === "polish" ? "Polished" : t.kind === "transform" ? `Rewritten by ${esc(t.name)}` : `Rewritten for ${app}`}, then put back as you said it.`;
  } else {
    const how = t.kind === "polish" ? "polished this" : t.kind === "transform" ? `applied ${esc(t.name)} to this` : `rewrote this for ${app}`;
    what = `${esc(t.model || "The local model")} ${how}. You said “${esc(t.original)}”.`;
    buttons = `<button type="button" class="btn" data-action="xform-undo"${busy ? " disabled" : ""}>Use what you said</button>${again}`;
  }
  return `<p class="why">${what}</p><div class="acts" style="margin:0 0 12px">${buttons}</div>`;
}

// Edited by voice after it was pasted ("change Tuesday to Wednesday"): what was said, and the
// text as first pasted, to put back here.
function spokenEditNote(item, busy) {
  const e = item.metadata.spoken_edit;
  const said = (e.edits || []).map((command) => `“${esc(command)}”`).join(", then ");
  if (e.undone) return `<p class="why">Edited by voice (${said}), then put back as you said it here.</p>`;
  const what = e.deleted
    ? `Deleted by voice (${said}).${item.status === "cancelled" ? " <code>talkies undo</code> pastes it again." : ""}`
    : `Edited by voice: ${said}. You said “${esc(e.original)}”.`;
  const undo = !e.deleted && e.original !== item.text ? `<div class="acts" style="margin:0 0 12px"><button type="button" class="btn" data-action="edit-undo"${busy ? " disabled" : ""}>Use what you said</button></div>` : "";
  return `<p class="why">${what}</p>${undo}`;
}

/* Shadow cleanup (shadow.py): a second editor's version of a pasted dictation, written in the
   background to compare with what was pasted. Nothing here changes the dictation. */
function shadowOf(item) {
  const s = item.metadata?.shadow;
  return item.mode === "dictation" && s && typeof s === "object" ? s : null;
}

// A version that isn't what was pasted (not one that failed, or was cut short).
function shadowDiffers(item) {
  const s = shadowOf(item);
  return Boolean(s && !s.error && typeof s.text === "string" && s.same === false);
}

function shadowCard(item) {
  const s = shadowOf(item);
  if (!s) return "";
  const who = `<b>Shadow${s.model ? ` (${esc(s.model)})` : ""}</b>`;
  if (s.error || typeof s.text !== "string") {
    const error = String(s.error || "no answer");
    const why = error === "truncated" ? "its answer ran too long, so it wasn’t kept" : esc(error.charAt(0).toLowerCase() + error.slice(1));
    return `<p class="why">${who}: no version, ${why}.</p>`;
  }
  if (s.same) return `<p class="why">${who}: same as pasted.</p>`;
  // Words only added or only left out count too, as when comparing speech models.
  const diff = wordDiff(item.text || "", s.text, { removed: true });
  return `<div class="side-note"><p class="note">${who}</p><div class="txt" style="margin:0">${diff ? diff.html : esc(s.text)}</div><button type="button" class="btn" data-action="copy-shadow">${svg("copy")}Copy</button></div>`;
}

/* Run the recording through another installed model, beside what was written */
function compareCard(item) {
  const c = S.compare;
  if (!c || c.id !== item.id) return "";
  // Any installed model but the one that transcribed it ("whisper:small.en" is "small.en").
  const bare = (m) => String(m || "").replace(/^whisper:/, "");
  const current = bare(item.metadata?.model || S.models?.current);
  const options = (S.models?.installed || []).filter((m) => bare(m) !== current);
  if (!S.models) return `<div class="side-note"><p class="note">Finding your models…</p></div>`;
  if (!options.length) {
    return `<div class="side-note"><p class="note">No other speech model is installed. Add one with <code>talkies download-model small.en</code>.</p><button type="button" class="btn" data-action="compare-close">Close</button></div>`;
  }
  const select = `<select class="field sel" data-input="compare-model" aria-label="Model to compare with">${options
    .map((m) => `<option value="${esc(m)}"${m === c.model ? " selected" : ""}>${esc(m)}</option>`)
    .join("")}</select>`;
  let result = "";
  if (c.error) result = `<p class="note">${esc(c.error)}</p>`;
  else if (c.text !== undefined && c.text !== null) {
    // Words only added or only left out count too: "Do not approve" against "Approve".
    const diff = c.text ? wordDiff(item.text || "", c.text, { removed: true }) : null;
    const same = diff && !diff.changed;
    result = `<p class="note">${esc(c.model)} took ${c.seconds.toFixed(1)} s${c.loaded ? ", with loading" : ""}${same ? ", and heard the same words" : ""}.</p>
      <div class="txt" style="margin:0">${c.text ? (diff ? diff.html : esc(c.text)) : '<span class="dim">No speech</span>'}</div>
      ${c.text && !same ? '<button type="button" class="btn pri" data-action="compare-use">Use this version</button>' : ""}`;
  }
  return `<div class="side-note"><p class="note">Transcribe this recording with another model, to compare. Nothing changes unless you choose it.</p>
    <div class="acts">${select}<button type="button" class="btn pri" data-action="compare-run"${c.busy ? " disabled" : ""}>${c.busy ? "Transcribing…" : "Transcribe"}</button><button type="button" class="btn" data-action="compare-close">Close</button></div>${result}</div>`;
}

async function runCompare(item) {
  const select = nodes.page.querySelector('[data-input="compare-model"]');
  const model = select ? select.value : S.compare.model;
  S.compare = { id: item.id, model, busy: true };
  updateHistory();
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/compare`, "POST", { model });
    S.compare = { id: item.id, model, busy: false, text: response.text, seconds: response.seconds, loaded: response.loaded };
  } catch (error) {
    S.compare = { id: item.id, model, busy: false, error: error.message };
  }
  updateHistory();
}

// A fix made where a dictation was pasted suggests the same entries (field_watch.py).
// Loaded again whenever the service's revision changes; a failed load keeps the last list and
// is tried again with the next status.
async function loadAppLearned(revision) {
  S.appLearnedLoading = true;
  try {
    const response = await getJson("/api/learned");
    S.appLearned = response.suggestions || [];
    S.appLearnedRevision = revision;
  } catch {
    /* busy: the next status tries again */
  } finally {
    S.appLearnedLoading = false;
  }
  if (S.page === "dictionary") updateDictionary();
  if (S.page === "history") updateHistory();
}

function suggestionText(pair) {
  return pair.heard === pair.written
    ? `Always spell it <b>${esc(pair.written)}</b>`
    : `When it hears “${esc(pair.heard)}”, write <b>${esc(pair.written)}</b>`;
}

// The suggestions from fixes made in apps (all of them, or one dictation's), with Add and Not now.
function appLearnedCard(transcriptId = null) {
  const shown = S.appLearned.map((pair, i) => [pair, i]).filter(([pair]) => transcriptId === null || pair.transcript_id === transcriptId);
  if (!shown.length) return "";
  const rows = shown
    .map(([pair, i]) => `<div class="learn-row"><span>${suggestionText(pair)}${pair.app ? `<span class="s">You fixed it in ${esc(pair.app)}</span>` : ""}</span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="app-learn-add" data-index="${i}">Add</button><button type="button" class="btn" data-action="app-learn-dismiss" data-index="${i}">Not now</button></span></div>`)
    .join("");
  return `<div class="side-note"><p class="note">You fixed ${shown.length === 1 ? "a word" : "words"} where you dictated. Add to your dictionary, so it’s right next time?</p>${rows}</div>`;
}

async function answerAppLearned(index, add) {
  const pair = S.appLearned[index];
  if (!pair) return;
  if (add && !(await updateReplacement(pair.heard, pair.written))) return;
  try {
    const response = await sendJson("/api/learned/dismiss", "POST", { heard: pair.heard, written: pair.written });
    S.appLearned = response.suggestions || [];
  } catch {
    S.appLearned = S.appLearned.filter((p) => p !== pair);
  }
  if (add) showToast(`Added ${pair.written} to your dictionary`);
  if (S.page === "dictionary") updateDictionary();
  if (S.page === "history") updateHistory();
}

function learnedCard(item) {
  const fromApps = appLearnedCard(item.id);
  if (!S.learned || S.learned.id !== item.id || !S.learned.pairs.length) return fromApps;
  const rows = S.learned.pairs
    .map((p, i) => {
      const what = p.heard === p.written
        ? `Always spell it <b>${esc(p.written)}</b>`
        : `When it hears “${esc(p.heard)}”, write <b>${esc(p.written)}</b>`;
      return `<div class="learn-row"><span>${what}</span><button type="button" class="btn pri" data-action="learn-add" data-index="${i}">Add</button></div>`;
    })
    .join("");
  return `<div class="side-note"><p class="note">Add to your dictionary, so it’s right next time?</p>${rows}<button type="button" class="btn" data-action="learn-dismiss">Not now</button></div>${fromApps}`;
}

function statusButton(item) {
  return item.status === "cancelled"
    ? '<button type="button" class="btn" data-action="restore">Restore</button><button type="button" class="btn del" data-action="delete-ask">Delete permanently…</button>'
    : '<button type="button" class="btn del" data-action="discard">Discard</button>';
}

// Delete permanently, asked once more: Discard can be undone, this can't.
function deleteCard(item) {
  if (S.deleting !== item.id) return "";
  const what = [item.audio_path ? "its recording" : "", item.note_path ? "its Markdown note" : "", "anything else Talkies keeps with it"].filter(Boolean);
  const files = `${what.slice(0, -1).join(", ")}${what.length > 1 ? " and " : ""}${what[what.length - 1]}`;
  return `<div class="side-note" role="alertdialog" aria-label="Delete permanently"><p class="note"><b>Delete permanently?</b> This deletes it from History, with ${files}. It can’t be undone or restored.</p><div class="acts" style="margin:0"><button type="button" class="btn del" data-action="delete-confirm"${S.busy.has(item.id) ? " disabled" : ""}>Delete permanently</button><button type="button" class="btn" data-action="delete-cancel">Cancel</button></div></div>`;
}

function player(item) {
  if (!item.audio_path) return "";
  const peaks = S.peaks.get(item.id);
  const bars = (peaks || Array.from({ length: 56 }, () => 0.18))
    .map((v) => `<i style="height:${Math.max(8, Math.round(v * 100))}%"></i>`)
    .join("");
  const playing = S.playing === item.id;
  const length = item.duration_seconds ? fmtDur(item.duration_seconds) : "";
  return `<div class="player wave" data-wave="${item.id}"><button type="button" class="play" data-action="play" aria-label="${playing ? "Pause" : "Play"}">${svg(playing ? "pause" : "play")}</button><span class="w" data-action="seek">${bars}</span><span class="time" data-time>${length ? `0:00 of ${length}` : ""}</span></div>`;
}

/* Send to other tools: a webhook (Zapier, Make, n8n), Slack or Notion, set up in Settings.
   Nothing goes until the user presses Send, after seeing exactly what will go; or by itself
   after a write-up, for a destination they set to. Private meetings never go. */

async function loadDestinations() {
  try {
    const response = await getJson("/api/destinations");
    S.destinations = response.destinations || [];
  } catch {
    S.destinations = []; /* an older service */
  }
}

const SEND_PARTS = [["notes", "Notes"], ["transcript", "Transcript"]];

function sendRecords(item) {
  const sends = item.metadata?.sends || {};
  return Object.entries(sends)
    .map(([id, record]) => {
      const dest = S.destinations.find((d) => d.id === id);
      const name = esc(dest?.name || record.name || "a destination");
      const when = esc(timeLabel(record.at));
      if (record.ok) return `<p class="why">${record.auto ? "Sent by itself" : "Sent"} to <b>${name}</b> at ${when}.</p>`;
      const retry = dest ? ` <button type="button" class="link" data-action="send-retry" data-dest="${esc(id)}" data-parts="${esc((record.parts || []).join(","))}">Retry</button>` : "";
      return `<p class="why err">Couldn’t send to <b>${name}</b> at ${when}: ${esc(record.error || "it failed")}.${retry}</p>`;
    })
    .join("");
}

function sendRow(item) {
  // Private stops what hasn't gone; a copy already sent stays where it was sent.
  // Any attempt, not only the latest success: a failed retry may follow a copy that arrived.
  const sentBefore = Object.keys(item.metadata?.sends || {}).length > 0;
  if (item.metadata?.private) return `<p class="why">Private: Talkies doesn’t send it anywhere.${sentBefore ? " Anything sent before stays where it was sent: Talkies can’t take it back." : ""}</p>${sendRecords(item)}`;
  const panel = S.send?.id === item.id ? sendPanel(item) : "";
  const button = S.destinations.length
    ? `<button type="button" class="btn" data-action="send-open"${panel ? " disabled" : ""}>${svg("share")}Send to…</button>`
    : `<button type="button" class="link" data-page-link="settings">Set up Send to in ${esc(pageLabel("settings"))}</button>`;
  return `<div class="acts send-row">${button}</div>${sendRecords(item)}${panel}`;
}

function sendPanel(item) {
  const x = S.send;
  const dest = S.destinations.find((d) => d.id === x.destination) || S.destinations[0];
  const options = S.destinations.map((d) => `<option value="${esc(d.id)}"${d.id === dest?.id ? " selected" : ""}>${esc(d.name)} (${esc(d.kind_label)})</option>`).join("");
  const parts = SEND_PARTS.map(([key, label]) => `<button type="button" class="chip" data-action="send-part" data-part="${key}" aria-pressed="${x.parts.includes(key)}">${label}</button>`).join("");
  let shown = '<p class="note">Choose what to send.</p>';
  if (x.loading) shown = '<p class="note">Putting it together…</p>';
  else if (x.problem) shown = `<p class="note">${esc(x.problem)}</p>`;
  else if (x.preview) {
    const p = x.preview;
    const headers = Object.entries(p.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
    const later = (p.follow_on || []).map((r) => `<pre>${esc(`${r.method} ${r.address}\n${headers}\n\n${r.body}`)}</pre>`).join("");
    shown = `<details class="preview" open><summary>Exactly what will be sent</summary><pre>${esc(`${p.method} ${p.address}\n${headers}\n\n${p.body}`)}</pre>${p.more ? `<p class="note">${esc(p.more)}</p>` : ""}${later}</details>`;
  }
  const error = x.error ? `<p class="why err" role="alert">Couldn’t send: ${esc(x.error)}</p>` : "";
  const ready = x.preview && !x.loading && !x.busy;
  return `<div class="side-note send"><div class="acts"><span class="note">Send</span><span class="acts">${parts}</span><span class="note">to</span><select class="field sel" data-input="send-dest" aria-label="Send to">${options}</select></div>
    ${shown}${error}
    <p class="note">Once sent, Talkies can’t take it back. Making it private or deleting it stops only what hasn’t gone yet.</p>
    <div class="acts"><button type="button" class="btn pri" data-action="send-go"${ready ? "" : " disabled"}>${x.busy ? "Sending…" : x.error ? "Retry" : `Send to ${esc(dest?.name || "")}`}</button><button type="button" class="btn" data-action="send-close">Cancel</button></div></div>`;
}

async function sendPreview() {
  const x = S.send;
  if (!x) return;
  x.preview = null;
  x.problem = "";
  x.error = "";
  if (!x.parts.length) {
    updateHistory();
    return;
  }
  x.loading = true;
  updateHistory();
  const asked = JSON.stringify([x.destination, x.parts]);
  try {
    const response = await sendJson(`/api/transcripts/${x.id}/send`, "POST", { destination: x.destination, parts: x.parts, preview: true });
    if (S.send === x && asked === JSON.stringify([x.destination, x.parts])) x.preview = response.preview;
  } catch (error) {
    if (S.send === x) x.problem = error.message;
  }
  if (S.send === x) x.loading = false;
  if (S.page === "history") updateHistory();
}

async function sendNow(id) {
  const x = S.send?.id === id ? S.send : null;
  if (!x?.preview) return;
  x.busy = true;
  x.error = "";
  updateHistory();
  try {
    // The preview's fingerprint: what was shown is what goes, or nothing does.
    const response = await sendJson(`/api/transcripts/${id}/send`, "POST", { destination: x.destination, parts: x.parts, fingerprint: x.preview.fingerprint });
    if (response.item) replaceItem(response.item);
    if (S.send === x) S.send = null;
    showToast(response.message || "Sent");
  } catch (error) {
    x.busy = false;
    if (error.body?.changed) {
      await sendPreview();
      x.problem = "";
      x.error = "";
      showToast(error.message, "error");
    } else x.error = error.message;
    // The pane says how it went: read the item again for the failure it kept.
    try {
      replaceItem((await getJson(`/api/transcripts/${id}`)).item);
    } catch {
      /* deleted meanwhile */
    }
  }
  if (S.page === "history") updateHistory();
}

function openSend(item, destination = "", parts = null) {
  const hasNotes = Boolean(item.metadata?.summary || item.metadata?.notes);
  const known = S.destinations.some((d) => d.id === destination);
  S.send = { id: item.id, destination: known ? destination : S.destinations[0]?.id || "", parts: parts?.length ? parts : hasNotes ? ["notes"] : ["transcript"], preview: null, loading: false, busy: false, error: "", problem: "" };
  sendPreview();
}

/* Settings: the destinations, each with what it sends by itself after a write-up. */
const DEST_KINDS = [
  ["webhook", "Webhook (Zapier, Make, n8n)"],
  ["slack", "Slack"],
  ["notion", "Notion"],
];
const DEST_AUTO = [
  ["", "Only when you press Send"],
  ["notes", "The notes, after each write-up"],
  ["notes,transcript", "Notes and transcript, after each write-up"],
];
const DEST_HELP = {
  webhook: "Talkies posts JSON to this address: the title, date, length and folder, with the notes and transcript you choose. Zapier’s Catch Hook, Make’s custom webhook and n8n’s Webhook node take it.",
  slack: "In Slack, add an incoming webhook for the channel (Apps, Incoming WebHooks), and paste its address here. Talkies posts one message.",
  notion: "Make an internal integration at notion.so/my-integrations, connect it to the page (its ••• menu, Connections), and paste the integration’s key and the page’s link. Talkies adds a page under it. For a database with several data sources, choose A data source and paste that source’s id.",
};

function destinationGroup() {
  const d = S.dest;
  const rows = S.destinations
    .filter((dest) => dest.id !== d.editing)
    .map((dest) => {
      const auto = dest.auto_send ? dest.auto_parts.join(",") : "";
      const select = `<select class="pop" data-input="dest-auto" data-id="${esc(dest.id)}" aria-label="When ${esc(dest.name)} gets meetings">${DEST_AUTO.map(([value, label]) => `<option value="${value}"${value === auto ? " selected" : ""}>${label}</option>`).join("")}</select>`;
      return `<div class="fr"><span><b>${esc(dest.name)} <span class="tag">${esc(dest.kind_label)}</span></b><span class="s">Sends to ${esc(dest.where)}</span></span><span class="acts" style="margin:0">${select}<button type="button" class="btn" data-action="dest-edit" data-id="${esc(dest.id)}">Edit</button><button type="button" class="icon-btn" data-action="dest-delete" data-id="${esc(dest.id)}" aria-label="Remove ${esc(dest.name)}" title="Remove">${svg("x")}</button></span></div>`;
    });
  if (d.open || d.editing) {
    const err = (key) => (d.fields?.[key] ? `<span class="s err">${esc(d.fields[key])}</span>` : "");
    const kept = d.editing ? "Saved. Paste a new one to change it" : "";
    const kind = d.editing
      ? ""
      : `<label>Send to${err("kind")}<select class="pop" name="kind" data-input="dest-kind" aria-label="Kind">${DEST_KINDS.map(([value, label]) => `<option value="${value}"${value === d.kind ? " selected" : ""}>${label}</option>`).join("")}</select></label>`;
    const fields = d.kind === "notion"
      ? `<label>Integration key${err("token")}<input class="field" type="password" name="token" data-input="dest-token" maxlength="300" value="${esc(d.token)}" placeholder="${esc(kept || "ntn_…")}" autocomplete="off" spellcheck="false"></label>
        <label>Add pages under${err("parent")}<select class="pop" name="parent_kind" data-input="dest-parent-kind" aria-label="Add pages under"><option value="page"${d.parent_kind !== "database" ? " selected" : ""}>A page</option><option value="database"${d.parent_kind === "database" ? " selected" : ""}>A database</option><option value="data_source"${d.parent_kind === "data_source" ? " selected" : ""}>A data source of a database</option></select></label>
        <label>Its link or id<input class="field" name="parent_id" data-input="dest-parent-id" maxlength="400" value="${esc(d.parent_id)}" placeholder="${esc(kept ? "Saved. Paste another to change it" : "https://www.notion.so/…")}" autocomplete="off" spellcheck="false"></label>
        ${d.parent_kind !== "page" ? `<label>The database’s title column<input class="field" name="title_property" data-input="dest-title-property" maxlength="100" value="${esc(d.title_property)}" placeholder="Name" autocomplete="off" spellcheck="false"></label>` : ""}`
      : `<label>Address${err("url")}<input class="field" type="password" name="url" data-input="dest-url" maxlength="2000" value="${esc(d.url)}" placeholder="${esc(kept || (d.kind === "slack" ? "https://hooks.slack.com/services/…" : "https://hooks.zapier.com/…"))}" autocomplete="off" spellcheck="false"></label>`;
    rows.push(`<form class="addform stack" data-form="dest">${kind}
      <label>Name${err("name")}<input class="field" name="name" data-input="dest-name" maxlength="40" required value="${esc(d.name)}" placeholder="${d.kind === "slack" ? "Team channel" : d.kind === "notion" ? "Meeting notes" : "Zapier"}" autocomplete="off" spellcheck="true"></label>
      ${fields}
      <p class="note">${esc(DEST_HELP[d.kind])}</p>
      ${d.error && !Object.keys(d.fields || {}).length ? `<p class="form-state err" role="status">${esc(d.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${d.editing ? "Save" : "Add"}</button><button type="button" class="btn" data-action="dest-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr"><span><b>${S.destinations.length ? "Another destination" : "No destinations yet"}</b><span class="s">A webhook for Zapier, Make or n8n, a Slack channel, or a Notion page</span></span><button type="button" class="btn" data-action="dest-new">Add destination</button></div>`);
  }
  return ["Send to other tools", rows, `Nothing is sent until you press Send on a meeting or voice note, or choose above to send after each write-up. Private meetings are never sent. Addresses and keys are kept in <code>~/.config/talkies/destinations.json</code>, which only you can read.`];
}

function destDraft(dest) {
  return { open: !dest, editing: dest?.id || "", kind: dest?.kind || "webhook", name: dest?.name || "", url: "", token: "", parent_kind: dest?.parent_kind || "page", parent_id: "", title_property: dest?.title_property || "Name", error: "", fields: {} };
}

async function changeDestination(body, done) {
  try {
    const response = await sendJson("/api/destinations", "POST", body);
    S.destinations = response.destinations || S.destinations;
    if (body.action === "save") S.dest = { ...destDraft(null), open: false };
    showToast(done(response.destination));
  } catch (error) {
    if (body.action === "save") {
      S.dest.error = error.message;
      S.dest.fields = error.body?.fields || {};
    } else showToast(error.message, "error");
  }
  updatePage();
}

/* Folders: where an item is filed, chosen in its pane, or for several chosen in the list. */

function folderOptions(current) {
  // undefined: several items in different folders, so none of these is chosen ("Choose…" is).
  return `<option value=""${current === null ? " selected" : ""}>None</option>${S.folders
    .map((f) => `<option value="${f.id}"${f.id === current ? " selected" : ""}>${esc(f.name)}</option>`)
    .join("")}<option value="new">New folder…</option>`;
}

function newFolderForm(ids) {
  const nf = S.newFolder;
  if (!nf || nf.ids.join() !== ids.join()) return "";
  return `<form class="askq" data-form="new-folder"><input class="field" name="name" data-input="new-folder-name" maxlength="60" required value="${esc(nf.name)}" placeholder="Folder name" aria-label="New folder’s name" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri">Make and move</button><button type="button" class="btn" data-action="new-folder-cancel">Cancel</button></form>`;
}

function folderRow(ids, current) {
  const several = mac() ? "⌘-click" : "Ctrl-click";
  return `<div class="acts folder-row"><span class="note">Folder</span><select class="field sel" data-input="item-folder" aria-label="Folder" title="To file several at once, ${several} or Shift-click them in the list">${folderOptions(current ?? null)}</select></div>${newFolderForm(ids)}`;
}

function bulkCard() {
  const ids = [...S.multi];
  const chosen = S.hist.items.filter((item) => S.multi.has(item.id));
  const folders = new Set(chosen.map((item) => item.folder_id ?? null));
  const current = folders.size === 1 ? [...folders][0] : undefined;
  return `<div class="det"><div class="dh"><b>${fmt(ids.length)} selected</b><span><button type="button" class="link" data-action="multi-clear">Clear selection</button></span></div>
    <p class="why">${current === undefined ? "They’re in different folders." : current == null ? "None of them is in a folder." : `They’re in ${esc(S.folders.find((f) => f.id === current)?.name || "a folder")}.`} Choose a folder to move them all there.</p>
    <div class="acts folder-row"><span class="note">Move to</span><select class="field sel" data-input="bulk-folder" aria-label="Move to folder">${current === undefined ? '<option value="-" selected disabled>Choose…</option>' : ""}${folderOptions(current)}</select></div>${newFolderForm(ids)}</div>`;
}

// Click with ⌘ (Ctrl) to add or take out one more; with Shift, everything from the one shown.
function selectMany(id, range) {
  if (!S.multi.size && S.sel != null) S.multi.add(S.sel);
  const from = S.anchor ?? S.sel;
  if (range && from != null) {
    const ids = S.hist.items.map((item) => item.id);
    const [a, b] = [ids.indexOf(from), ids.indexOf(id)].sort((x, y) => x - y);
    if (a >= 0) ids.slice(a, b + 1).forEach((each) => S.multi.add(each));
  } else {
    if (S.multi.has(id)) S.multi.delete(id);
    else S.multi.add(id);
    S.anchor = id;
  }
  if (S.multi.size <= 1) {
    S.sel = S.multi.size ? [...S.multi][0] : id;
    S.multi.clear();
  }
  S.newFolder = null;
  S.editing = false;
  updateHistory();
}

async function moveToFolder(ids, folderId, name = "") {
  try {
    const response = await sendJson("/api/folders/move", "POST", { ids, folder_id: folderId });
    S.folders = response.folders || S.folders;
    const folder = S.folders.find((f) => f.id === folderId);
    for (const item of S.hist.items) {
      if (ids.includes(item.id)) {
        item.folder_id = folderId;
        item.folder = folder?.name || null;
      }
    }
    const what = ids.length > 1 ? `${fmt(ids.length)} items` : "It";
    showToast(folderId == null ? `${what} ${ids.length > 1 ? "are" : "is"} in no folder now` : `Moved ${ids.length > 1 ? what.toLowerCase() : "it"} to ${folder?.name || name}`);
    S.multi.clear();
    if (S.hist.filter.startsWith("folder:")) await loadHistory({ reset: true });
  } catch (error) {
    showToast(error.message, "error");
  }
  S.newFolder = null;
  if (S.page === "history") updateHistory();
}

async function chooseFolder(select, ids) {
  if (select.value === "new") {
    S.newFolder = { ids, name: "" };
    updateHistory();
    return;
  }
  if (select.value === "-") return;
  await moveToFolder(ids, select.value ? Number(select.value) : null);
}

async function makeFolder(name) {
  const ids = S.newFolder?.ids || [];
  try {
    const response = await sendJson("/api/folders", "POST", { action: "create", name, move: ids });
    S.folders = response.folders || S.folders;
    for (const item of S.hist.items) {
      if (ids.includes(item.id)) {
        item.folder_id = response.folder.id;
        item.folder = response.folder.name;
      }
    }
    S.newFolder = null;
    S.multi.clear();
    showToast(`Made ${response.folder.name}${ids.length ? ` and moved ${ids.length > 1 ? `${fmt(ids.length)} items` : "it"} there` : ""}`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function saveTitle(id, title) {
  try {
    const response = await sendJson(`/api/transcripts/${id}/title`, "POST", { title });
    const before = S.hist.items.find((item) => item.id === id)?.folder_id;
    replaceItem(response.item);
    for (const list of [S.meetings || [], S.notes || []]) {
      const at = list.findIndex((candidate) => candidate.id === id);
      if (at >= 0) list[at] = response.item;
    }
    S.titleEdit = null;
    if (response.item.folder_id != null && response.item.folder_id !== before) {
      await loadFolders();
      showToast(`Renamed, and filed in ${response.item.folder} by its rule`);
    } else showToast("Renamed");
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* Settings, Folders: make, rename and delete them, and give one a rule that files meetings. */
function folderGroup() {
  const f = S.fold;
  const rows = S.folders
    .filter((folder) => folder.id !== f.editing)
    .map((folder) => {
      const what = `${fmt(folder.count)} ${plural(folder.count, "item")}${folder.rule ? `. Meetings whose title contains “${folder.rule}” go here` : ""}`;
      return `<div class="fr"><span><b>${esc(folder.name)}</b><span class="s">${esc(what)}</span></span><span class="acts" style="margin:0"><button type="button" class="btn" data-action="fold-edit" data-id="${folder.id}">Edit</button><button type="button" class="icon-btn" data-action="fold-delete" data-id="${folder.id}" aria-label="Delete ${esc(folder.name)}" title="Delete the folder; what’s in it stays in History">${svg("x")}</button></span></div>`;
    });
  if (f.open || f.editing != null) {
    rows.push(`<form class="addform stack" data-form="folder">
      <label>Name<input class="field" name="name" data-input="fold-name" maxlength="60" required value="${esc(f.name)}" placeholder="Clients" autocomplete="off" spellcheck="true"></label>
      <label>File meetings here whose title contains (optional)<input class="field" name="rule" data-input="fold-rule" maxlength="100" value="${esc(f.rule)}" placeholder="Acme" autocomplete="off" spellcheck="false"></label>
      ${f.error ? `<p class="form-state err" role="status">${esc(f.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${f.editing != null ? "Save folder" : "Make folder"}</button><button type="button" class="btn" data-action="fold-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr"><span><b>${S.folders.length ? "Another folder" : "No folders yet"}</b><span class="s">File dictations, notes and meetings from their pane in History</span></span><button type="button" class="btn" data-action="fold-new">New folder</button></div>`);
  }
  return ["Folders", rows, "A meeting is filed by a rule when it’s saved or renamed, unless you’ve filed it already. Deleting a folder keeps what’s in it, in no folder."];
}

async function changeFolder(body, done) {
  try {
    const response = await sendJson("/api/folders", "POST", body);
    S.folders = response.folders || S.folders;
    S.fold = { open: false, editing: null, name: "", rule: "", error: "" };
    S.hist.stale = true;
    showToast(done(response));
  } catch (error) {
    if (body.action === "delete") showToast(error.message, "error");
    else S.fold.error = error.message;
  }
  updatePage();
}

/* Write-ups: notes for a meeting from a local model, or handed to Claude or ChatGPT */

function writeUpRow(id, { live = false, privateOnly = false } = {}) {
  const templates = S.templates.length ? S.templates : [{ id: "general", label: "General" }];
  const option = (t) => `<option value="${esc(t.id)}"${t.id === S.template ? " selected" : ""}>${esc(t.label)}</option>`;
  const own = templates.filter((t) => t.builtin === false);
  const select = `<select class="field sel" data-input="wu-template" aria-label="Kind of meeting">${templates
    .filter((t) => t.builtin !== false)
    .map(option)
    .join("")}${own.length ? `<optgroup label="Your templates">${own.map(option).join("")}</optgroup>` : ""}</select>`;
  const writing = id != null && S.writing.includes(id);
  const at = id != null ? ` data-id="${id}"` : "";
  // The model that writes them here: on this computer, or a subscription CLI (never for a
  // private meeting, which the service refuses to send anyway).
  const cloud = Boolean(S.notesModel?.cloud);
  const named = cloud ? S.notesModel.server : mac() ? "This Mac" : "This computer";
  const title = cloud ? `${S.notesModel.model} via ${S.notesModel.server}: sends the transcript to ${S.notesModel.destination}` : `${S.notesModel?.model} via ${S.notesModel?.server}`;
  const local = S.notesModel && !live && !(cloud && privateOnly)
    ? `<button type="button" class="btn pri" data-action="write-up" data-with="local"${at}${writing ? " disabled" : ""} title="${esc(title)}">${writing ? "Writing up…" : esc(named)}</button>`
    : "";
  const handoff = privateOnly ? "" : [["claude", "Claude"], ["chatgpt", "ChatGPT"]]
    .map(([key, label]) => `<button type="button" class="btn" data-action="write-up" data-with="${key}"${at}>${label}</button>`)
    .join("");
  const hint = S.notesModel || privateOnly
    ? ""
    : live ? "" : `<p class="note" style="margin:8px 0 0">To write notes without leaving ${where()}, run Ollama or LM Studio.</p>`;
  return `<div class="writeup"><span class="note">Write up</span>${select}<span class="note">notes with</span>${local}${handoff}</div>${hint}`;
}

/* Notes can be written up without the meeting leaving this computer. */
function localNotes() {
  return Boolean(S.notesModel && !S.notesModel.cloud);
}

/* A little Markdown, for write-ups: headings, bold, bullets and checklists. Escaped first. */
function markdown(text) {
  const inline = (line) => esc(line).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const out = [];
  let list = false;
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trimEnd().replace(/^_(.+)_$/, "$1");
    const item = line.match(/^\s*[-*] (?:\[( |x|X)\] )?(.*)$/);
    if (item) {
      if (!list) out.push("<ul>");
      list = true;
      const box = item[1] === undefined ? "" : `<span class="box${item[1] === " " ? "" : " on"}"></span>`;
      out.push(`<li${box ? ' class="todo"' : ""}>${box}${inline(item[2])}</li>`);
      continue;
    }
    if (list) out.push("</ul>");
    list = false;
    const heading = line.match(/^#{1,6} (.*)$/);
    if (heading) out.push(`<h4>${inline(heading[1])}</h4>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push("</ul>");
  return out.join("");
}

async function setPrivate(target) {
  const body = { private: !target.dataset.on };
  if (target.dataset.id) body.transcript_id = Number(target.dataset.id);
  // The meeting being recorded, as this page knows it: the service refuses if another has
  // started since. Notes still being typed are saved first, as the page redraws below.
  else if (S.live?.started_at) body.started_at = S.live.started_at;
  await saveMeetingNotes();
  try {
    await sendJson("/api/meeting/private", "POST", body);
    showToast(body.private ? "Private: kept away from AI assistants" : "Can be shared with assistants again");
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  if (body.transcript_id) await refreshWritten([body.transcript_id]);
  if (S.page === "meetings") {
    await Promise.all([loadLive(), loadMeetings()]);
    mountMeetings();
  }
}

async function writeUp(target) {
  const body = { template: S.template };
  if (target.dataset.id) body.transcript_id = Number(target.dataset.id);
  if (target.dataset.with !== "local") body.assistant = target.dataset.with;
  try {
    const response = await sendJson("/api/meeting/write-up", "POST", body);
    if (response.writing) {
      S.writing = [...new Set([...S.writing, response.transcript_id])];
      showToast(`Writing up notes with ${response.model.model}. They appear here when ready.`);
      updatePage();
    }
  } catch (error) {
    showToast(error.message, "error");
  }
}

/* Voice notes */

function notesPage() {
  if (!S.notes) return '<p class="empty">Loading…</p>';
  const folder = S.notes.find((n) => n.note_path)?.note_path?.replace(/\/[^/]+$/, "");
  const keys = noteKeys();
  const how = keys
    ? `Press <span class="keys">${caps(keys, !mac())}</span> anywhere to start one, and again to save it.${
        mac() ? "" : " In a terminal, <code>talkies note</code> does the same."
      }`
    : "Record one here or from the Talkies menu bar.";
  const foot = `<p class="note">${folder ? `Saved as Markdown in ${esc(tidyPath(folder))}. ` : ""}${how}</p>`;
  const service = S.service || {};
  const recording = service.state === "recording" && service.mode === "note";
  const saving = !recording && (S.noteAction === "stop" || (service.busy && S.noteRecording));
  // Something else records (a dictation, a meeting): one recording at a time.
  const other = service.state === "recording" && !recording;
  const lead = recording
    ? "Recording a voice note. Stop to save it here."
    : saving
      ? "Saving your voice note."
      : `${S.notes.length ? "" : "No voice notes yet. "}A voice note is kept here, never pasted into the app in front.`;
  const acts = recording
    ? `<span class="clock"><span class="live-dot"></span><span data-region="note-clock">${fmtDur(noteElapsed())}</span></span><button type="button" class="btn pri" data-action="note-stop">Stop and save</button>`
    : `<button type="button" class="btn pri" data-action="note-start"${saving || other || S.offline || S.noteAction ? " disabled" : ""}>${saving ? "Saving…" : "Record a voice note"}</button>`;
  const head = `<div class="head"><p class="lead">${esc(lead)}</p><span class="acts">${acts}</span></div>`;
  if (!S.notes.length) return `${head}${foot}`;
  return `${head}${dayGroups(S.notes, (item) => {
    const length = item.duration_seconds ? fmtSeconds(item.duration_seconds) : "";
    return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span><span class="say">${esc(compact(item.text) || "No speech")}</span><span class="app-n">${esc(`${fmt(item.words)} ${plural(item.words, "word")}${length ? `, ${length}` : ""}`)}</span></span><span class="tm">${esc(timeLabel(item.created_at))}</span></button>`;
  })}${foot}`;
}

// The keys that start a voice note and save it: the talk key and N on a Mac (behavior.note_key,
// "" turns them off), the desktop shortcut that talkies install sets up on Linux.
function noteKeys() {
  if (!mac()) return ["Ctrl", "Super", "N"];
  const key = S.hotkey?.note_key ?? S.service?.note_key ?? "n";
  if (!key) return null;
  const binding = S.hotkey?.binding || S.service?.hold_key || "Fn";
  return [...binding.split("+"), key];
}

function noteElapsed() {
  const started = Date.parse(S.service?.started_at || "");
  return Number.isNaN(started) ? 0 : (Date.now() - started) / 1000;
}

// The recording note's clock counts every second, between the health checks.
function paintNoteClock() {
  const clock = region("note-clock");
  if (clock) clock.textContent = fmtDur(noteElapsed());
}

// Record a voice note and Stop and save. Stopping waits for the transcript, so the saved note is
// at the top of the list when the button comes back.
async function noteCommand(path) {
  S.noteAction = path;
  updatePage();
  try {
    await sendJson(`/api/note/${path}`, "POST", {});
    if (path === "stop") showToast("Note saved");
  } catch (error) {
    showToast(error.message, "error");
  }
  S.noteAction = "";
  await loadHealth();
  if (path === "stop") {
    await loadStats();
    await loadNotes();
  }
  if (S.page === "notes") {
    updatePage();
    renderHeader();
  }
}

// Items under a header per day, each day its own group, as in History.
function dayGroups(items, row) {
  const groups = [];
  for (const item of items) {
    const label = dayLabel(item.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(item);
  }
  return groups.map(([label, list]) => `<div class="day">${esc(label)}</div><div class="grp">${list.map(row).join("")}</div>`).join("");
}

/* Meetings: the live transcript, the user's notes, and Ask Claude/ChatGPT */

const ASK = [
  ["catch_up", "Catch me up"],
  ["reply", "Suggest a reply"],
  ["explain", "Explain terms"],
  ["decisions", "Decisions & actions"],
  ["follow_up", "Draft follow-up"],
];
const RECENT_MEETING_MS = 3 * 3600 * 1000;
// As MEETING_NOTES_CHARS in daemon.py, which refuses longer notes rather than cut them.
const NOTES_MAX_CHARS = 100000;

function meetingKind() {
  if (S.live?.active) return "live";
  const last = S.meetings?.[0];
  if (last?.status === "failed") return "failed";
  return last && Date.now() - new Date(last.created_at).getTime() < RECENT_MEETING_MS ? "after" : "idle";
}

// The layout and the meeting it is drawn for: the Make Private button and the notes box belong to
// one meeting, so a different meeting (or its privacy changed elsewhere) draws them afresh.
function meetingShape() {
  const kind = meetingKind();
  if (kind === "live") return `live ${S.live.started_at} ${Boolean(S.live.private)}`;
  if (kind === "failed") return `failed ${S.meetings[0].id}`;
  if (kind !== "after") return kind;
  const last = S.meetings[0];
  return `after ${last.id} ${Boolean(last.metadata?.private)}`;
}

function privateSwitch(on, id) {
  return `<button type="button" class="chip priv" data-action="private" data-on="${on ? "1" : ""}"${id != null ? ` data-id="${id}"` : ""} aria-pressed="${on}" title="Private meetings are never handed to Claude, ChatGPT or other assistants">${on ? "Private" : "Make private"}</button>`;
}

function askPanel(title) {
  const live = S.live?.active;
  const last = S.meetings?.[0];
  const isPrivate = live ? S.live.private : Boolean(last?.metadata?.private);
  if (isPrivate) {
    return `<div class="sh"><h2>${title}</h2></div><div class="grp pad"><div class="panel-h"><span class="note" style="margin:0">This meeting is private, so Talkies won’t hand it to Claude, ChatGPT or other assistants.${localNotes() && !live ? " You can still write up notes on this computer." : ""}</span>${privateSwitch(true, live ? null : last?.id)}</div>
      ${!live && localNotes() ? writeUpRow(last?.id ?? null, { privateOnly: true }) : ""}</div>`;
  }
  // After the meeting, Ask and Copy name the meeting shown, not "the newest recording".
  const which = !live && last ? ` data-id="${last.id}"` : "";
  const seg = [["claude", "Claude"], ["chatgpt", "ChatGPT"]]
    .map(([key, label]) => `<button type="button" data-action="ask-with" data-with="${key}" aria-pressed="${S.askWith === key}">${label}</button>`)
    .join("");
  return `<div class="sh"><h2>${title}</h2></div><div class="grp pad"><div class="panel-h"><span class="seg flat" data-region="ask-with">${seg}</span>${privateSwitch(false, live ? null : last?.id)}</div>
    <div class="ask">${ASK.map(([preset, label]) => `<button type="button" class="btn" data-action="mtg-ask" data-preset="${preset}"${which}>${label}</button>`).join("")}</div>
    ${writeUpRow(S.live?.active ? null : S.meetings?.[0]?.id ?? null, { live: Boolean(S.live?.active) })}
    <div class="acts" style="margin-top:12px"><button type="button" class="btn" data-action="mtg-copy"${which}>${svg("copy")}Copy transcript</button><span class="note" style="margin:0">${mac() ? "or ⌃⌘M pastes it" : "or Ctrl+Super+M pastes it"}</span></div>
    <p class="note">Opens the assistant with the conversation so far. Nothing is sent until you press Return.</p></div>`;
}

function mountMeetings() {
  S.mtgShape = meetingShape();
  S.chatTarget = null;
  const chatting = chatFocus();
  const shape = meetingKind();
  const focused = document.activeElement?.dataset?.input === "mtg-notes" ? document.activeElement : null;
  const asking = document.activeElement?.dataset?.input === "ask-meetings" ? document.activeElement : null;
  const top = `<div class="head"><p class="lead" data-region="mtg-cap"></p><span class="acts" data-region="mtg-acts"></span></div>${askMeetingsPanel()}`;
  const past = `<div class="sh"><h2>Past meetings</h2></div><div data-region="mtg-past"></div>`;
  if (shape === "live") {
    nodes.page.innerHTML = `${top}
      <div class="mtg">
        <div><div class="sh"><h2 data-region="mtg-title"></h2><span class="aside" data-region="mtg-clock"></span></div><div class="grp pad"><div class="live-audio-warning" role="status" data-region="live-audio-warning" hidden></div><div class="lines" data-region="mtg-lines"></div></div></div>
        <div><div data-region="mtg-brief"></div><div data-region="mtg-speakers"></div>${askPanel("Ask about this meeting")}${chatPanel({ started_at: S.live.started_at }, "Chat about this meeting")}
          <div class="sh"><h2>My notes</h2></div><textarea class="field notes" data-input="mtg-notes" maxlength="${NOTES_MAX_CHARS}" placeholder="Jot points as you go. They’re saved with the meeting and included when you ask." spellcheck="true"></textarea>
        </div>
      </div>${past}`;
    const box = nodes.page.querySelector('[data-input="mtg-notes"]');
    if (box) {
      // What this page typed and the service doesn't have yet wins over the service's copy.
      box.value = notesDraft?.meeting === S.live.started_at ? notesDraft.text : S.live?.notes || "";
      if (focused) {
        box.focus();
        box.setSelectionRange(focused.selectionStart, focused.selectionEnd);
      }
    }
  } else {
    const last = S.meetings?.[0];
    nodes.page.innerHTML = `${top}<div data-region="mtg-idle"></div>${shape === "failed" ? `<div class="grp pad"><h2>Last meeting needs transcription</h2><p>${last.audio_path ? "The recording is saved. Open it to listen or retry transcription." : "No recording is available to retry."}</p><button type="button" class="btn pri" data-action="open-item" data-id="${last.id}">${last.audio_path ? "Listen or retry" : "View error"}</button></div>` : ""}${shape === "after" ? askPanel("Ask about the last meeting") + chatPanel({ transcript_id: last.id }, "Chat about the last meeting") : ""}${past}`;
  }
  // The question being typed survives the page being drawn again (a meeting starting, say).
  const question = nodes.page.querySelector('[data-input="ask-meetings"]');
  if (question) {
    question.value = S.askMtg.question;
    if (asking) {
      question.focus();
      question.setSelectionRange(asking.selectionStart, asking.selectionEnd);
    }
  }
  updateMeetings();
  updateChat(chatting);
}

/* Ask about your meetings: a question answered from past meetings by the model that writes up
   notes, citing the meetings it used. Private meetings are never searched. */

function askMeetingsPanel() {
  // Hidden until there is a past meeting to ask about (updateMeetings).
  return `<div data-region="ask-panel" hidden><div class="sh"><h2>Ask about your meetings</h2></div><div class="grp pad">
    <form class="askq" data-form="ask-meetings"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="What did we decide about the launch date?" aria-label="Ask about your meetings" autocomplete="off" spellcheck="true"><span data-region="ask-go"></span></form>
    <div data-region="ask-answer" aria-live="polite"></div></div></div>`;
}

// Who answers, as the page knows before asking: the model on this computer, a subscription CLI
// (where the excerpts go, as Settings said when it was chosen), or nobody yet.
function askWho() {
  const model = S.notesModel;
  if (!model) {
    return `To ask about your meetings, run Ollama or LM Studio on ${where()}, or choose Claude Code or Codex for meeting notes in ${pageLabel("settings")}.`;
  }
  if (model.cloud) {
    return `Answered by ${model.model}. Excerpts from the matching meetings are sent to ${model.destination} (${model.model}) when you ask. Private meetings are never searched.`;
  }
  return `Answered by ${model.model} on ${where()}. Private meetings are never searched.`;
}

function askSources(sources) {
  return `<div class="grp srcs">${sources
    .map((source) => {
      const what = [meetingTitle(source), source.duration_seconds ? fmtSeconds(source.duration_seconds) : ""].filter(Boolean).join(", ");
      return `<button type="button" class="row" data-action="open-item" data-id="${source.id}"><span><span class="say"><b class="ref">${esc(source.ref)}</b>${esc(source.text || "No speech")}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(source.created_at))}</span></button>`;
    })
    .join("")}</div>`;
}

// The answer, with each [M1] a button that opens the meeting it names. A reference to a meeting
// it wasn't given stays as text.
function askAnswer(result) {
  const byRef = new Map((result.sources || []).map((source) => [source.ref, source]));
  return markdown(result.answer).replace(/\[(M\d+)\]/g, (whole, ref) => {
    const source = byRef.get(ref);
    if (!source) return whole;
    return `<button type="button" class="cite" data-action="open-item" data-id="${source.id}" title="Open the meeting from ${esc(shortWhen(source.created_at))}">${ref}</button>`;
  });
}

function updateAskMeetings() {
  const go = region("ask-go");
  const out = region("ask-answer");
  const { phase, result, error } = S.askMtg;
  const busy = phase === "searching" || phase === "asking";
  if (go) go.innerHTML = `<button type="submit" class="btn pri"${busy ? " disabled" : ""}>${busy ? "Asking…" : "Ask"}</button>`;
  if (!out) return;
  const name = result?.model?.model || S.notesModel?.model || "the model";
  if (phase === "searching") {
    out.innerHTML = `<p class="note">Searching your meetings…</p>`;
  } else if (phase === "asking") {
    const count = result.sources.length;
    out.innerHTML = `<p class="note">Asking ${esc(name)} about ${count} ${plural(count, "meeting")}…${result.consent ? ` ${esc(result.consent)}` : ""}</p>${askSources(result.sources)}`;
  } else if (phase === "error") {
    out.innerHTML = `<p class="note err">${esc(error)}</p>`;
  } else if (phase === "done" && result?.no_match) {
    out.innerHTML = `<p class="note">${esc(result.message)}</p>`;
  } else if (phase === "done" && result) {
    const count = result.sources.length;
    out.innerHTML = `<div class="summary answer">${askAnswer(result)}</div><p class="note">Answered by ${esc(name)} from ${count} ${plural(count, "meeting")}.</p>${askSources(result.sources)}`;
  } else {
    out.innerHTML = `<p class="note">${esc(askWho())}</p>`;
  }
}

async function askMeetings() {
  const question = S.askMtg.question.trim();
  if (!question || S.askMtg.phase === "searching" || S.askMtg.phase === "asking") return;
  const set = (state) => {
    S.askMtg = { ...S.askMtg, ...state };
    if (S.page === "meetings") updateAskMeetings();
  };
  set({ phase: "searching", result: null, error: "" });
  try {
    // First which meetings, and who they go to, shown while the model answers.
    const found = await sendJson("/api/meetings/ask", "POST", { question, preview: true });
    if (found.no_match) {
      set({ phase: "done", result: found });
      return;
    }
    set({ phase: "asking", result: found });
    set({ phase: "done", result: await sendJson("/api/meetings/ask", "POST", { question }) });
  } catch (error) {
    set({ phase: "error", error: error.message });
  }
}

/* A meeting's chat: questions about one meeting, live or saved, answered by the model that
   writes up notes (Claude Code or Codex keep a session of it; a private meeting only ever goes
   to the model on this computer). One chat is on screen at a time: the Meetings page's, or the
   one of the meeting open in History. */

const CHAT_EMPTY = { key: "", target: null, loaded: false, loadedAt: 0, thread: null, busy: false, model: null, consent: "", consentFor: "", history_note: "", unavailable: "", private: false, draft: "", since: 0, pendingConsent: null, confirmClear: false, error: "" };
let chatTimer = null;
// Bumped when the chat on screen is cleared or replaced: an answer to a question asked before
// then is not drawn into what is there now.
let chatGen = 0;

function chatKey(target) {
  return target?.transcript_id != null ? `id:${target.transcript_id}` : target?.started_at ? `live:${target.started_at}` : "";
}

// The chat's place on a page; what fills it is drawn by updateChat once the page is.
function chatPanel(target, heading) {
  S.chatTarget = target;
  const box = `<div class="chat" data-region="chat" aria-live="polite"></div>`;
  return heading ? `<div class="sh"><h2>${heading}</h2></div><div class="grp pad">${box}</div>` : `<div class="sect">Chat about it</div>${box}`;
}

// The question being typed, and whether it had the cursor, before the page is drawn again.
function chatFocus() {
  const box = document.activeElement?.dataset?.input === "chat-q" ? document.activeElement : null;
  return box ? { start: box.selectionStart, end: box.selectionEnd } : null;
}

function chatWho() {
  const c = S.chat;
  if (c.unavailable) return c.unavailable;
  const model = c.model;
  if (!model) return "";
  if (model.cloud) return `Answered by ${model.server || model.model}. The transcript, your notes and your questions go to ${model.destination}.${c.history_note ? ` ${c.history_note}` : ""}`;
  return `Answered by ${model.model} on ${where()}${c.private ? ": this meeting is private, so it doesn’t leave" : ""}.`;
}

function chatMessage(message, index) {
  if (message.role === "you") return `<div class="msg you${message.failed ? " dim" : ""}"><span>${esc(message.text)}</span></div>`;
  if (message.role === "event") return `<p class="note msg-ev${message.error ? " err" : ""}">${esc(message.text)}</p>`;
  const meta = [message.by, message.seconds != null ? `${Math.round(message.seconds)} s` : ""].filter(Boolean).join(", ");
  return `<div class="msg bot"><div class="summary answer">${markdown(message.text)}</div><p class="note msg-meta">${esc(meta)}${meta ? " " : ""}<button type="button" class="link" data-action="chat-copy" data-index="${index}">Copy</button></p></div>`;
}

function chatWaited() {
  return `Thinking… ${Math.max(0, Math.round((Date.now() - S.chat.since) / 1000))} s`;
}

function chatHtml() {
  const c = S.chat;
  if (!c.loaded) return `<p class="note" style="margin:0">Loading the chat…</p>`;
  const who = chatWho();
  const messages = c.thread?.messages || [];
  const log = messages.map(chatMessage).join("");
  const parts = [`<div class="chat-log" data-region="chat-log">${log}</div>`];
  if (c.busy) parts.push(`<div class="chat-wait"><span class="note" style="margin:0" data-region="chat-wait">${chatWaited()}</span><button type="button" class="btn" data-action="chat-cancel">Cancel</button></div>`);
  if (c.error) parts.push(`<p class="note err">${esc(c.error)}</p>`);
  if (c.pendingConsent) {
    parts.push(`<div class="chat-consent"><p class="note" style="margin:0"><b>${esc(c.consent)}</b></p><div class="acts" style="margin:8px 0 0"><button type="button" class="btn pri" data-action="chat-consent">Send</button><button type="button" class="btn" data-action="chat-consent-cancel">Cancel</button></div></div>`);
  }
  if (!c.unavailable) {
    const off = c.busy || c.pendingConsent ? " disabled" : "";
    parts.push(`<div class="ask chat-starters">${ASK.map(([preset, label]) => `<button type="button" class="chip" data-action="chat-ask" data-preset="${preset}"${off}>${label}</button>`).join("")}</div>`);
    parts.push(`<form class="askq" data-form="chat"><input class="field" name="question" data-input="chat-q" maxlength="2000" placeholder="Ask about this meeting" aria-label="Ask about this meeting" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri"${off}>Send</button></form>`);
  }
  const clear = messages.length
    ? c.confirmClear
      ? `<span class="acts" style="margin:0"><span class="note" style="margin:0">Delete this chat${c.model?.cloud ? `, and ${esc(c.model.server)}’s copy of it` : ""}?</span><button type="button" class="btn" data-action="chat-clear-yes">Delete</button><button type="button" class="btn" data-action="chat-clear-no">Keep</button></span>`
      : `<button type="button" class="link" data-action="chat-clear">Clear chat</button>`
    : "";
  if (who || clear) parts.push(`<div class="chat-foot"><span class="note" style="margin:0">${esc(who)}</span>${clear}</div>`);
  return parts.join("");
}

// Draws the chat when it changed (not on every poll: the question being typed keeps its cursor),
// and loads it when the page now shows another meeting's.
function updateChat(focus = null) {
  const box = region("chat");
  if (!box || !S.chatTarget) return;
  const key = chatKey(S.chatTarget);
  if (S.chat.key !== key) {
    window.clearTimeout(chatTimer);
    chatGen += 1;
    // The meeting being recorded was saved: the same chat, so what was typed (or waits for
    // consent) stays.
    const saved = S.chat.key.startsWith("live:") && key.startsWith("id:");
    const kept = saved ? { draft: S.chat.draft, pendingConsent: S.chat.pendingConsent, consent: S.chat.consent, consentFor: S.chat.consentFor } : {};
    S.chat = { ...CHAT_EMPTY, ...kept, key, target: S.chatTarget };
    loadChat();
  } else if (S.chat.loaded && !S.chat.busy && Date.now() - S.chat.loadedAt > (S.chat.unavailable || S.chat.private ? 5000 : 15000)) {
    loadChat(); // made private (or not) elsewhere, or a local model started: who answers now
  }
  const html = chatHtml();
  const same = box.dataset.html === html && box.dataset.key === key;
  if (same && !focus) return;
  const typing = focus || chatFocus();
  if (!same) {
    box.innerHTML = html;
    box.dataset.html = html;
    box.dataset.key = key;
  }
  const input = box.querySelector('[data-input="chat-q"]');
  if (input) {
    if (!same) input.value = S.chat.draft;
    if (typing && document.activeElement !== input) {
      input.focus();
      input.setSelectionRange(typing.start, typing.end);
    }
  }
  if (same) return;
  const log = box.querySelector('[data-region="chat-log"]');
  if (log) log.scrollTop = log.scrollHeight;
}

function chatCount() {
  window.clearTimeout(chatTimer);
  if (!S.chat.busy) return;
  const wait = region("chat-wait");
  if (wait) wait.textContent = chatWaited();
  chatTimer = window.setTimeout(chatCount, 1000);
}

async function loadChat() {
  const key = S.chat.key;
  const gen = chatGen;
  S.chat.loadedAt = Date.now();
  try {
    const shown = await getJson(`/api/meeting/chat?${new URLSearchParams(S.chat.target)}`);
    if (S.chat.key !== key || chatGen !== gen) return;
    const pending = [...(shown.thread?.messages || [])].reverse().find((message) => message.pending);
    const asking = S.chat.asking;
    Object.assign(S.chat, {
      loaded: true,
      thread: asking ? S.chat.thread : shown.thread,
      busy: asking || shown.busy,
      model: shown.model,
      consent: shown.consent || "",
      consentFor: shown.consent ? shown.provider || "" : S.chat.consentFor,
      history_note: shown.history_note || "",
      unavailable: shown.unavailable || "",
      private: Boolean(shown.private),
    });
    // Asked in another window, or before this one was opened: follow it until it is answered.
    if (shown.busy && !asking) {
      S.chat.since = pending ? new Date(pending.at).getTime() : Date.now();
      chatCount();
      window.setTimeout(() => S.chat.key === key && !S.chat.asking && loadChat(), 2000);
    }
  } catch (error) {
    if (S.chat.key !== key || chatGen !== gen) return;
    Object.assign(S.chat, { loaded: true, unavailable: error.message });
  }
  updateChat();
}

// ``consent``: the CLI the user just agreed to send it to (the service checks it is the one
// that answers).
async function askChat({ question = "", preset = "", consent = "" } = {}) {
  const c = S.chat;
  if (c.busy || !c.target) return;
  const key = c.key;
  const gen = chatGen;
  const current = () => S.chat.key === key && chatGen === gen;
  const typed = question.trim();
  if (!typed && !preset) return;
  const shown = preset ? ASK.find(([id]) => id === preset)?.[1] || preset : typed;
  const messages = [...(c.thread?.messages || []), { role: "you", text: shown, pending: true }];
  Object.assign(c, { busy: true, asking: true, since: Date.now(), error: "", pendingConsent: null, confirmClear: false, thread: { ...(c.thread || {}), messages } });
  if (typed) c.draft = "";
  updateChat();
  chatCount();
  try {
    const answer = await sendJson("/api/meeting/chat/ask", "POST", { ...c.target, question: typed, ...(preset ? { preset } : {}), ...(consent ? { consent } : {}) });
    if (!current()) return;
    if (answer.needs_consent) {
      // The first chat with this CLI: what it sends, and where it keeps it, before anything goes.
      messages.pop();
      Object.assign(S.chat, { consent: answer.consent, consentFor: answer.provider || "", pendingConsent: { question: typed, preset }, draft: typed || S.chat.draft });
    } else {
      Object.assign(S.chat, { thread: answer.thread, consent: "" });
    }
  } catch (error) {
    if (!current()) return;
    S.chat.asking = false;
    S.chat.busy = false;
    await loadChat(); // the thread says what went wrong, with the question
    if (!S.chat.thread?.messages?.some((message) => message.error)) S.chat.error = error.message;
  } finally {
    if (current()) {
      S.chat.asking = false;
      S.chat.busy = false;
      chatCount();
      updateChat();
    }
  }
}

async function chatCommand(path, body = {}) {
  try {
    return await sendJson(`/api/meeting/chat/${path}`, "POST", { ...S.chat.target, ...body });
  } catch (error) {
    showToast(error.message, "error");
    return null;
  }
}

async function clearChat() {
  const key = S.chat.key;
  const done = await chatCommand("clear");
  if (!done || S.chat.key !== key) return;
  chatGen += 1; // a question stopped by the clear doesn't bring the chat back
  Object.assign(S.chat, { thread: null, confirmClear: false, busy: false, asking: false });
  showToast(done.kept?.length ? `Chat cleared. ${done.kept.join(" and ")} still has a copy` : "Chat cleared", done.kept?.length ? "error" : "ok");
  updateChat();
}

async function copyChat(index) {
  const done = await chatCommand("copy", { index });
  if (done) showToast(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
}

function voiceTint(key) {
  // Six tints; people in the room start half way round, apart from those on the call.
  const number = Number(key.split("-").pop()) - 1 + (key.startsWith("room-") ? 3 : 0);
  return `v${number % 6}`;
}

function speakerLabel(seg, voices) {
  const voice = seg.voice;
  if (voice && voices) {
    const name = (voices[voice]?.name || "").trim();
    if (name) return name;
    if (voice.startsWith("room-")) {
      const room = Object.keys(voices).filter((key) => key.startsWith("room-")).length;
      return room > 1 ? `Room ${voice.split("-").pop()}` : "In the room";
    }
    const side = `${seg.speaker}-`;
    if (Object.keys(voices).filter((key) => key.startsWith(side)).length > 1) return `Speaker ${voice.split("-").pop()}`;
  }
  if (seg.speaker === "mic") return "Mic";
  return seg.speaker === "you" ? "You" : seg.speaker === "them" ? "Them" : "";
}

// ``copy``: the live panel's lines, each with a Copy button that shows on hover or a click.
function transcriptLines(segments, voices, { copy = false } = {}) {
  const turns = [];
  for (const seg of segments || []) {
    const who = speakerLabel(seg, voices);
    const last = turns[turns.length - 1];
    if (last && last.who === who && seg.start - last.end <= 20 && last.text.length < 600) {
      last.text += ` ${seg.text}`;
      last.end = seg.end;
    } else {
      turns.push({ ...seg, who });
    }
  }
  return turns
    .map((turn) => {
      const tint = turn.voice ? ` ${voiceTint(turn.voice)}` : "";
      const button = copy
        ? `<button type="button" class="ln-copy" data-action="lp-copy-line" data-start="${turn.start}" data-end="${turn.end}" title="Copy this line" aria-label="Copy this line">${svg("copy")}</button>`
        : "";
      return `<div class="ln${turn.speaker ? ` ${turn.speaker}` : ""}${tint}"${copy ? ' tabindex="-1"' : ""}><span class="who">${esc(turn.who)}<small>${fmtDur(turn.start)}</small>${button}</span><p>${esc(turn.text)}</p></div>`;
    })
    .join("");
}

// Drafts are display-only. They never join the finalized segments used by Copy, chat or
// saved history, and their source side is shown without assigning a speaker's identity.
function partialLines(live) {
  return (live.partial_segments || [])
    .filter((seg) => seg.text?.trim() && !(live.segments || []).some((final) =>
      final.speaker === seg.speaker && Number(final.end) >= Number(seg.end)))
    .map((seg) => {
      const side = ["you", "them", "mic"].includes(seg.speaker) ? seg.speaker : "";
      const who = speakerLabel({ speaker: side }, {});
      return `<div class="ln provisional${side ? ` ${side}` : ""}"><span class="who">${esc(who)}<small>Draft</small></span><p>${esc(seg.text)}</p></div>`;
    })
    .join("");
}

function updateLiveLines(lines, live, { copy = false } = {}) {
  const warning = region("live-audio-warning");
  if (warning) {
    const message = live.call_lost
      ? "Call audio disconnected. Check your output device."
      : live.remote_silent ? "Only mic audio. If others are speaking, check your call output." : "";
    if (warning.textContent !== message) warning.textContent = message;
    warning.hidden = !message;
  }
  const finalHtml = transcriptLines(live.segments, live.voices, { copy });
  const draftHtml = partialLines(live);
  const waiting = !finalHtml && !draftHtml ? `<p class="dim">Listening. Words appear while you speak.</p>` : "";
  // Keep finalized lines and selections intact while draft words change in the same place.
  if (lines.dataset.finalHtml !== finalHtml || lines.dataset.waiting !== waiting) {
    lines.innerHTML = finalHtml + waiting + '<div class="live-partials" data-region="live-partials" aria-label="Provisional captions"></div>';
    lines.dataset.finalHtml = finalHtml;
    lines.dataset.waiting = waiting;
    lines.dataset.draftHtml = "";
  }
  if (lines.dataset.draftHtml !== draftHtml) {
    lines.querySelector('[data-region="live-partials"]').innerHTML = draftHtml;
    lines.dataset.draftHtml = draftHtml;
  }
}

// Name the voices in a meeting: everywhere it is shown, and two named alike become one.
function speakersCard(item) {
  if (item.mode !== "meeting" || item.edited) return "";
  const meta = item.metadata || {};
  const voices = meta.voices || {};
  const segments = meta.segments || [];
  const lines = {};
  for (const seg of segments) {
    const key = seg.voice || seg.speaker;
    if (key) lines[key] = (lines[key] || 0) + 1;
  }
  const rows = Object.entries(voices).map(([key, value]) => ({ key, ...value }));
  if (!rows.length && lines.them) rows.push({ key: "them", name: null, seconds: null });
  if (!rows.length) return "";
  const invitation = invitedNames(meta.calendar, voices);
  const hints = meta.voice_hints; // name_cues.suggest, kept with the meeting
  const known = new Set((S.people || []).map((person) => person.name));
  for (const other of S.hist.items) {
    for (const value of Object.values(other.metadata?.voices || {})) if (value.name) known.add(value.name);
  }
  for (const name of invitation.invited) known.delete(name); // listed first, below
  const names = [...invitation.invited, ...[...known].sort()];
  const busy = meta.voices_status === "working";
  const again = item.audio_path && !busy
    ? `<button type="button" class="btn" data-action="voices-again">Tell apart again</button>`
    : "";
  return `<div class="speakers"><div class="sect">Speakers</div>
    ${rows
      .map((row) => {
        const label = row.key === "them" ? "Them" : speakerLabel({ speaker: row.key.split("-")[0], voice: row.key }, voices);
        const tint = row.key === "them" ? "" : ` ${voiceTint(row.key)}`;
        const talk = [row.seconds ? fmtDur(row.seconds) : "", lines[row.key] ? `${lines[row.key]} ${plural(lines[row.key], "line")}` : ""].filter(Boolean).join(", ");
        const offer = voiceOffer(row.key, row, hints, invitation);
        const hint = row.named_by === "voice"
          ? `<span class="hint">Recognised by voice</span>`
          : offer ? offerButton("voice-accept", row.key, offer) : "";
        const list = voiceNames("voice-names", row.key, hints, names);
        return `<form class="vrow ln${tint}" data-form="voice" data-voice="${esc(row.key)}"><span class="who">${esc(label)}</span><span class="note" style="margin:0">${esc(talk)}</span><input class="field" name="name" data-input="voice-name" data-voice="${esc(row.key)}" value="${esc(row.name || "")}" placeholder="Name" list="${list.id}" maxlength="60" aria-label="Name for ${esc(label)}" autocomplete="off">${hint}${list.html}</form>`;
      })
      .join("")}
    <datalist id="voice-names">${names.map((name) => `<option value="${esc(name)}">`).join("")}</datalist>
    <p class="note" style="margin:0">Type a name; the same name twice makes them one person.${invitation.invited.length ? ` Invited: ${esc(invitation.invited.join(", "))}.` : ""}</p>
    ${again ? `<div class="acts">${again}</div>` : ""}</div>`;
}

// Names from the meeting's calendar invitation to offer (calendars.attendee_suggestions):
// those no voice has yet, and, with one unnamed voice and one person left, that voice's.
function invitedNames(calendar, voices) {
  const taken = new Set(Object.values(voices || {}).map((value) => String(value.name || "").toLowerCase()));
  const invited = [];
  for (const person of calendar?.attendees || []) {
    const name = String(person.name || "").split(/\s+/).filter(Boolean).join(" ").slice(0, 60);
    if (name && !taken.has(name.toLowerCase()) && !invited.includes(name)) invited.push(name);
  }
  let open = Object.entries(voices || {})
    .filter(([key, value]) => !value.name && !value.suggestion && !key.startsWith("room-"))
    .map(([key]) => key);
  if (!Object.keys(voices || {}).length) open = ["them"];
  const byVoice = open.length === 1 && invited.length === 1 ? { [open[0]]: invited[0] } : {};
  return { invited, byVoice };
}

// The name to offer a voice with one click, and why (name_cues.suggest: said in the meeting,
// a remembered voice, or the one person invited left). Meetings saved without those: a
// remembered voice's suggestion, or the one person invited left.
function voiceOffer(key, value, hints, invitation) {
  if (value.name || value.named_by === "voice") return null;
  if (hints) return hints[key]?.offer || null;
  if (value.suggestion) return { name: value.suggestion.name, why: "sounds like them from earlier meetings" };
  if (invitation.byVoice[key]) return { name: invitation.byVoice[key], why: "the one person invited who isn’t named yet" };
  return null;
}

// "It’s Meera", and why next to it ("introduced themselves").
function offerButton(action, key, offer, startedAt = null) {
  const why = offer.why.charAt(0).toUpperCase() + offer.why.slice(1);
  const meeting = startedAt ? ` data-started-at="${esc(startedAt)}"` : "";
  return `<span class="offer"><button type="button" class="btn hint" data-action="${action}" data-voice="${esc(key)}" data-name="${esc(offer.name)}"${meeting} title="${esc(why)}">It’s ${esc(offer.name)}</button><small>${esc(offer.why)}</small></span>`;
}

// The names a voice's field offers: the likeliest for that voice first (name_cues.suggest),
// then everyone else; the shared list when there is nothing to put first.
function voiceNames(shared, key, hints, names) {
  const first = hints?.[key]?.names || [];
  if (!first.length) return { id: shared, html: "" };
  const id = `${shared}-${key}`;
  const all = [...first, ...names.filter((name) => !first.includes(name))];
  return { id, html: `<datalist id="${esc(id)}">${all.map((name) => `<option value="${esc(name)}">`).join("")}</datalist>` };
}

async function nameVoice(item, voice, name) {
  const current = voice === "them" ? "" : item.metadata?.voices?.[voice]?.name || "";
  if (name.trim() === current.trim()) return;
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/voices`, "POST", { voice, name });
    if (response.item) replaceItem(response.item);
    if (response.note_error) showToast(response.note_error, "error");
    else if (response.merged_into) showToast(`${name}: one person now`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updateHistory();
}

function voicesNote(item) {
  const status = item.metadata?.voices_status;
  if (status === "working") return `<p class="why">${esc(tellingApart(item.metadata))}</p>`;
  if (status === "failed") return `<p class="why">Couldn’t tell the voices apart: ${esc(item.metadata.voices_error || "unknown error")}</p>`;
  const voices = item.metadata?.voices || {};
  const keys = Object.keys(voices);
  if (keys.length < 2) return "";
  return `<p class="why">${keys.length} voices on the call, told apart on this device.</p>`;
}

// "Telling 5 voices apart… 40%": how many the call had live, and how far the separation after
// the meeting has got (diarize.run_channels), while it replaces the live labels.
function tellingApart(meta) {
  const live = Object.entries(meta?.voices || {}).filter(([key, value]) => key.startsWith("them-") && value.live).length;
  const done = Number(meta?.voices_progress);
  const share = done > 0 ? ` ${Math.round(done * 100)}%` : "";
  return `${live > 1 ? `Telling ${live} voices apart` : "Telling the voices on the call apart"}…${share}`;
}

// The call's voices while it records (live_speakers.py): a name can carry into the saved
// meeting on a clear voice match. Available as soon as one remote voice has an actual id.
function liveSpeakersCard(live, { compact = false } = {}) {
  const voices = Object.entries(live.voices || {}).filter(([key]) => key.startsWith("them-"));
  if (!voices.length) return "";
  const invitation = invitedNames(live.calendar, live.voices);
  const hints = live.voice_hints; // name_cues.suggest, from what has been said so far
  const names = [...invitation.invited, ...(S.people || []).map((person) => person.name).filter((name) => !invitation.invited.includes(name))];
  const rows = voices
    .map(([key, value]) => {
      const label = speakerLabel({ speaker: "them", voice: key }, live.voices);
      const talk = value.seconds ? fmtDur(value.seconds) : "";
      const offer = voiceOffer(key, value, hints, invitation);
      const hint = value.named_by === "voice"
        ? `<span class="hint">Recognised by voice</span>`
        : offer ? offerButton("live-voice-accept", key, offer, live.started_at) : "";
      const list = voiceNames("live-voice-names", key, hints, names);
      return `<form class="vrow ln ${voiceTint(key)}" data-form="live-voice" data-voice="${esc(key)}"><span class="who">${esc(label)}</span>${compact ? "" : `<span class="note" style="margin:0">${esc(talk)}</span>`}<input class="field" name="name" data-input="live-voice-name" data-voice="${esc(key)}" data-started-at="${esc(live.started_at)}" value="${esc(value.name || "")}" placeholder="Name" list="${list.id}" maxlength="60" aria-label="Name for ${esc(label)}" autocomplete="off">${hint}${list.html}</form>`;
    })
    .join("");
  return `${compact ? "" : '<div class="sh"><h2>Speakers</h2></div>'}<div class="${compact ? "" : "grp pad "}speakers">${rows}
    <datalist id="live-voice-names">${names.map((name) => `<option value="${esc(name)}">`).join("")}</datalist>
    <p class="note" style="margin:0">Speakers are checked again when the meeting ends. A name carries into the saved meeting only when the voice match is clear.</p></div>`;
}

function updateLiveSpeakers(id, live, options = {}) {
  const speakers = region(id);
  if (!speakers) return;
  // Keep a typed name and its cursor through fast caption refreshes.
  if (document.activeElement?.dataset?.input === "live-voice-name") return;
  const html = liveSpeakersCard(live, options);
  if (speakers.dataset.html !== html) {
    speakers.innerHTML = html;
    speakers.dataset.html = html;
  }
}

async function nameLiveVoice(voice, name, startedAt = S.live?.started_at) {
  // Inputs and suggestions name their original meeting, including a late blur after the
  // panel has already switched to another meeting with the same voice id.
  if (!S.live?.active || S.live.started_at !== startedAt || !S.live.voices?.[voice]) return;
  const current = S.live?.voices?.[voice]?.name || "";
  if (name.trim() === current.trim()) return;
  try {
    await sendJson("/api/meeting/voices", "POST", { voice, name, started_at: startedAt });
    // Only on the meeting it was typed for: another may have started while this was sent.
    if (S.live?.started_at === startedAt && S.live?.voices?.[voice]) S.live.voices[voice] = { ...S.live.voices[voice], name: name.trim() || null, suggestion: undefined, named_by: undefined };
  } catch (error) {
    showToast(error.message, "error");
  }
  if (S.page === "meetings" || S.page === "live") updatePage();
}

function updateMeetings() {
  if (meetingShape() !== S.mtgShape) {
    mountMeetings();
    return;
  }
  const asks = region("ask-panel");
  if (asks) asks.hidden = !S.meetings?.length;
  const live = S.live || {};
  const cap = region("mtg-cap");
  const acts = region("mtg-acts");
  if (cap) {
    cap.textContent = live.active
      ? "Transcribed on this device as it happens."
      : `Talkies ${live.detected ? "noticed a call" : "watches for Zoom, Teams, Meet and other calls"}, and keeps the transcript on ${where()}.`;
  }
  if (acts) {
    acts.innerHTML = live.active
      ? `<button type="button" class="btn pri" data-action="mtg-stop">Stop and save</button>`
      : `<button type="button" class="btn pri" data-action="mtg-start">${live.detected ? `Record ${esc(live.detected)} call` : "Record meeting"}</button>`;
  }
  if (live.active) {
    const title = region("mtg-title");
    if (title) title.innerHTML = `<span class="live-dot"></span>${esc(live.mode === "note" ? "Voice note" : meetingTitle(live))}`;
    const brief = region("mtg-brief");
    if (brief) brief.innerHTML = live.brief ? briefCard(live.brief, "Before this meeting") : "";
    const clock = region("mtg-clock");
    if (clock) {
      const pending = Number(live.pending_seconds || 0);
      clock.textContent = `${fmtDur(live.elapsed)}${pending >= 4 ? `, catching up ${Math.round(pending)} s` : ""}`;
    }
    const lines = region("mtg-lines");
    if (lines) {
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      updateLiveLines(lines, live);
      if (atEnd) lines.scrollTop = lines.scrollHeight;
    }
    // Notes added elsewhere (another window, an AI assistant) show up here, so the next edit
    // builds on them instead of saving over them. Not while this page has typed notes to save,
    // not under the cursor, and not until a moment after a save (an older poll can still land).
    const notesBox = nodes.page.querySelector('[data-input="mtg-notes"]');
    if (
      notesBox &&
      !notesDraft &&
      document.activeElement !== notesBox &&
      Date.now() - notesSavedAt > 3000 &&
      notesBox.value !== (live.notes || "")
    ) {
      notesBox.value = live.notes || "";
    }
    updateLiveSpeakers("mtg-speakers", live);
  } else {
    const idle = region("mtg-idle");
    if (idle) {
      idle.innerHTML =
        (live.detected
          ? `<div class="sh"><h2>${esc(live.detected)} call in progress</h2></div><div class="grp pad"><p class="dim" style="margin:0">Record it to get a live transcript you can hand to Claude or ChatGPT mid-call.</p></div>`
          : "") + upcomingCard(live.upcoming);
    }
  }
  const pastRegion = region("mtg-past");
  if (pastRegion) {
    const items = S.meetings || [];
    pastRegion.innerHTML = items.length
      ? `<div class="grp">${items
          .map((item) => {
            const what = [meetingTitle(item), item.folder ? `in ${item.folder}` : "", item.duration_seconds ? fmtSeconds(item.duration_seconds) : "", item.metadata?.private ? "private" : "", item.metadata?.summary ? "notes written" : "", item.status === "failed" && item.audio_path ? "recording saved" : ""].filter(Boolean).join(", ");
            return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span><span class="say">${esc(item.status === "failed" ? recoveryTitle(item) : compact(item.text) || "No speech")}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(item.created_at))}</span></button>`;
          })
          .join("")}</div>`
      : `<p class="note" style="margin:0">No meetings yet. ${mac() ? "Choose Record Meeting in the menu bar, or press the button above." : "Run <code>talkies meeting</code>, or press the button above."}</p>`;
  }
  updateAskMeetings();
  updateChat();
  renderHeader();
}

/* The live panel (page "live"; ?compact=1 in the Mac's floating panel, macos_live_panel.py):
   while a meeting records, its live transcript with the speakers' names, following the newest
   line until scrolled up to read and again once back at the end, and the meeting's chat under
   it. Between meetings: Not recording, Start, and the last meeting's chat. The Meeting page's
   own pieces (transcriptLines, chatPanel): the same chat thread, answered by the same model
   under the same rules (a private meeting only ever goes to the model on this computer). */

let liveDrawn = ""; // the layout the panel was drawn for, as S.mtgShape is the Meeting page's
// Whether the transcript follows its newest line: until it is scrolled up, and again once it is
// scrolled back to the end. Kept apart from the scroll position, which a growing chat changes,
// with where the page itself last put it (livePinned), so its own scrolling isn't taken for the
// user's when the lines grow before the browser reports it (the font loading, say).
let liveFollow = true;
let livePinned = -1;

function followLive() {
  const lines = region("lp-lines");
  if (!lines || !liveFollow) return;
  lines.scrollTop = lines.scrollHeight;
  livePinned = lines.scrollTop;
}

// Claude Code, Codex and other assistants can follow the meeting themselves, through Talkies'
// MCP server (mcp.py, live_meeting): said once, quietly.
const LIVE_MCP = `<p class="note lp-mcp">Ask Claude Code or Codex about this meeting: Talkies’ MCP server gives them the live transcript (<code>talkies mcp</code>).</p>`;

// The live panel's Copy: the meeting so far, its last minutes, or one line, as plain text with
// the speakers' names. The service puts it on the clipboard (a private meeting's on this Mac
// alone), and names the meeting it was asked for, so a newer one is never copied instead.
async function copyLive(body) {
  try {
    await sendJson("/api/meeting/transcript/copy", "POST", { ...body, started_at: S.live?.started_at });
    showToast("Copied");
  } catch (error) {
    showToast(error.message, "error");
  }
}

function liveShape() {
  return S.live?.active ? `live ${S.live.started_at}` : `idle ${S.meetings?.[0]?.id ?? ""}`;
}

function mountLive() {
  const chatting = chatFocus();
  liveDrawn = liveShape();
  S.chatTarget = null;
  const last = S.meetings?.[0];
  if (S.live?.active) {
    nodes.page.innerHTML = `<div class="lp">
      <div class="lp-head"><span class="live-dot"></span><b data-region="lp-title"></b><span class="aside" data-region="lp-clock"></span>
        <span class="seg flat lp-copy" role="group" aria-label="Copy the transcript"><button type="button" data-action="lp-copy" title="Copy the meeting so far">${svg("copy")}All</button><button type="button" data-action="lp-copy" data-minutes="5" title="Copy the last 5 minutes">Last 5 min</button></span></div>
      <div class="live-audio-warning" role="status" data-region="live-audio-warning" hidden></div>
      <div class="lines lp-lines" data-region="lp-lines" aria-live="polite"></div>
      <details class="lp-speakers" data-region="lp-speakers" hidden><summary>Speakers</summary><div data-region="lp-speaker-fields"></div></details>
      <div class="lp-chat">${chatPanel({ started_at: S.live.started_at })}</div>${LIVE_MCP}</div>`;
  } else {
    const about = last ? `<p class="note lp-last">Last meeting: ${esc([appName(last), shortWhen(last.created_at)].filter(Boolean).join(", "))}</p>` : "";
    nodes.page.innerHTML = `<div class="lp">
      <div class="lp-head"><b>Not recording</b><button type="button" class="btn pri" data-action="mtg-start">Start meeting</button></div>
      ${last ? `${about}<div class="lp-chat grow">${chatPanel({ transcript_id: last.id })}</div>` : ""}${LIVE_MCP}</div>`;
  }
  liveFollow = true;
  const lines = region("lp-lines");
  if (lines) {
    lines.addEventListener("scroll", () => {
      if (lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40) liveFollow = true;
      else if (lines.scrollTop !== livePinned) liveFollow = false;
    });
    // The chat under it grows (an answer, the box loading), and the transcript gets shorter:
    // its newest line stays in view.
    if (typeof ResizeObserver === "function") new ResizeObserver(followLive).observe(lines);
  }
  updateLive();
  updateChat(chatting);
}

function updateLive() {
  if (liveShape() !== liveDrawn) {
    mountLive();
    return;
  }
  const live = S.live || {};
  if (live.active) {
    const title = region("lp-title");
    if (title) title.textContent = live.mode === "note" ? "Voice note" : meetingTitle(live);
    const clock = region("lp-clock");
    if (clock) clock.textContent = fmtDur(live.elapsed);
    const lines = region("lp-lines");
    if (lines) {
      updateLiveLines(lines, live, { copy: true });
    }
    const speakers = region("lp-speakers");
    if (speakers) speakers.hidden = !Object.keys(live.voices || {}).some((key) => key.startsWith("them-"));
    updateLiveSpeakers("lp-speaker-fields", live, { compact: true });
  }
  updateChat();
  followLive();
}

/* The calendar's next meeting and its brief: earlier meetings with the same name or people,
   their decisions and open action items, built on this device from saved write-ups. */

function upcomingCard(upcoming) {
  const event = upcoming?.event;
  if (!event) return "";
  const start = new Date(event.start);
  const end = new Date(event.end);
  const now = Date.now();
  const when = start.getTime() <= now
    ? `Started at ${timeLabel(event.start)}`
    : `${timeLabel(event.start)}${Number.isNaN(end.getTime()) ? "" : `–${timeLabel(event.end)}`}`;
  const names = (event.attendees || []).map((person) => person.name).filter(Boolean);
  const who = names.length ? `, with ${names.slice(0, 4).join(", ")}${names.length > 4 ? ` and ${names.length - 4} more` : ""}` : "";
  const head = `<div class="sh"><h2>Up next: ${esc(event.title || "Meeting")}</h2><span class="aside">${esc(when)}</span></div>`;
  const brief = upcoming.brief ? briefBody(upcoming.brief) : "";
  return `${head}<div class="grp pad brief"><p class="dim" style="margin:0">From your calendar${esc(who)}.</p>${brief}</div>`;
}

function briefCard(brief, heading) {
  return `<div class="sh"><h2>${esc(heading)}</h2></div><div class="grp pad brief">${briefBody(brief)}</div>`;
}

function briefBody(brief) {
  const meetings = brief.meetings || [];
  if (!meetings.length) return `<p class="note" style="margin:8px 0 0">${esc(brief.headline || "No earlier meetings with this name or these people")}.</p>`;
  const list = (items) => `<ul>${items.map((item) => `<li>${esc(item.text)}</li>`).join("")}</ul>`;
  const parts = [`<p class="note" style="margin:8px 0 0">${esc(brief.headline)}.</p>`];
  if (brief.actions?.length) parts.push(`<div class="sect">Open action items</div>${list(brief.actions)}`);
  if (brief.decisions?.length) parts.push(`<div class="sect">Decisions</div>${list(brief.decisions)}`);
  parts.push(
    `<div class="sect">Earlier meetings</div>${meetings
      .map((meeting) => {
        const what = [meeting.why, meeting.written ? "" : "no notes written up"].filter(Boolean).join(", ");
        return `<button type="button" class="row" data-action="open-item" data-id="${meeting.id}"><span><span class="say">${esc(meeting.title)}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(meeting.created_at))}</span></button>`;
      })
      .join("")}`,
  );
  return parts.join("");
}

// Notes typed on this page and not yet saved. They name the meeting they were typed for, so a
// window still showing an earlier meeting can't write its notes into the next one.
let notesDraft = null; // { meeting, text }
let notesTimer = null;
let notesSavedAt = 0; // when this page last saved its notes (Date.now())

function typeMeetingNotes(text) {
  if (S.live) S.live.notes = text;
  notesDraft = { meeting: S.live?.started_at ?? null, text };
  window.clearTimeout(notesTimer);
  notesTimer = window.setTimeout(saveMeetingNotes, 600);
}

// Saves the notes now if this page has typed any since the last save, and only then: an
// untouched notes box (a second window) must not replace what was typed elsewhere.
async function saveMeetingNotes() {
  window.clearTimeout(notesTimer);
  const draft = notesDraft;
  if (!draft) return;
  try {
    const body = { text: draft.text };
    if (draft.meeting) body.started_at = draft.meeting;
    await sendJson("/api/meeting/notes", "POST", body);
  } catch (error) {
    showToast(error.message, "error");
  }
  notesSavedAt = Date.now();
  if (notesDraft === draft) notesDraft = null;
}

function meetingId(target) {
  return target.dataset.id ? { transcript_id: Number(target.dataset.id) } : {};
}

async function meetingCommand(path, body, done) {
  try {
    await sendJson(`/api/meeting/${path}`, "POST", body);
    if (done) showToast(done);
  } catch (error) {
    showToast(error.message, "error");
  }
  await loadLive();
  if (path === "stop") await loadMeetings();
  if (S.page === "meetings" || S.page === "live") updatePage();
}

/* Dictionary */

function updateDictionary() {
  const list = region("dict");
  if (!list) return;
  const suggested = region("app-learned");
  if (suggested) suggested.innerHTML = appLearnedCard();
  const all = S.settings?.replacements || [];
  region("dict-cap").textContent = all.length ? `${fmt(all.length)} ${plural(all.length, "word")}` : "";
  const q = S.dictQuery.trim().toLowerCase();
  const items = q
    ? all.filter((r) => `${r.phrase} ${r.replacement}`.toLowerCase().includes(q))
    : all;
  if (!items.length) {
    list.innerHTML = `<div class="grp"><p class="empty">${all.length ? "Nothing matches." : "No words yet. Add a name or term Talkies gets wrong, and it’s spelled your way from then on."}</p></div>`;
    return;
  }
  list.innerHTML = `<div class="grp dict"><div class="row hdr"><span>Write</span><span>When it hears</span><span class="u">Used</span><span></span></div>${items
    .map(
      (r) =>
        `<div class="row"><span class="w">${esc(r.replacement)}</span><span class="h">${r.phrase === r.replacement ? "Close spellings" : `“${esc(r.phrase)}”`}</span><span class="u">${fmt(r.used || 0)}×</span><button type="button" class="icon-btn" data-action="dict-remove" data-phrase="${esc(r.phrase)}" aria-label="Remove ${esc(r.replacement)}" title="Remove">${svg("x")}</button></div>`,
    )
    .join("")}</div>`;
}

function updateSnippets() {
  const list = region("snips");
  if (!list) return;
  const all = S.settings?.snippets || [];
  if (!all.length) {
    list.innerHTML = "";
    return;
  }
  list.innerHTML = `<div class="grp dict snips"><div class="row hdr"><span>When you say</span><span>Talkies writes</span><span></span></div>${all
    .map(
      (s) =>
        `<div class="row"><span class="w">“${esc(s.trigger)}”</span><span class="h x">${esc(s.expansion)}</span><button type="button" class="icon-btn" data-action="snip-remove" data-trigger="${esc(s.trigger)}" aria-label="Remove ${esc(s.trigger)}" title="Remove">${svg("x")}</button></div>`,
    )
    .join("")}</div>`;
}

async function updateSnippet(trigger, expansion) {
  const state = region("snip-state");
  try {
    const response = await sendJson("/api/snippets", "POST", { trigger, expansion });
    S.settings = response.settings || S.settings;
    if (state) state.textContent = expansion ? `Saying “${trigger}” now writes it` : "Removed";
    updateSnippets();
    return true;
  } catch (error) {
    if (state) state.textContent = error.message;
    return false;
  }
}

/* Shortcuts */

function updateShortcuts() {
  const keys = region("keys");
  if (!keys) return;
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const first = binding.split("+")[0];
  const rows = [["Hold to dictate", "Speak while held; let go to paste", caps(binding), ""]];
  if (mac()) {
    rows.push(
      ["Hands-free", `Keeps listening until you press ${describeBinding(binding)} again`, caps([first, "space"]), ""],
      ["Cancel", "Stops without pasting; the recording stays in History", caps(["Escape"]), ""],
      ...(noteKeys() ? [["Voice note", `Kept in Voice notes, never pasted; ${describeBinding(binding)} saves it`, caps(noteKeys()), ""]] : []),
      ["Paste last transcript", "Into whatever app you’re in", caps(["⌃", "⌘", "V"], true), ""],
      ["Copy last transcript", "To the clipboard", caps(["⌃", "⌘", "C"], true), ""],
      ["Live panel", "Shows or hides the live transcript and the meeting’s chat over the call", caps(["⌃", "⌘", "L"], true), ""],
    );
  } else {
    rows.push(
      ["Hands-free", "Keeps listening until you press it again", caps(binding), "twice"],
      ["Cancel", "Use ✕ on the recording overlay; the recording stays in History", "", ""],
      ["Voice note", "Kept in Voice notes, never pasted; press it again to save it", caps(noteKeys(), true), ""],
    );
  }
  for (const t of S.settings?.named_transforms || []) {
    if (t.key) rows.push([t.name, "With text selected: rewrites it. Held: listens, then rewrites what you said", caps(t.key), ""]);
  }
  keys.innerHTML = `<div class="sh"><h2>Keys</h2></div>
    <div class="grp">${rows
      .map(
        ([title, text, keyHtml, how]) =>
          `<div class="fr"><span><b>${esc(title)}</b><span class="s">${esc(text)}</span></span>${
            keyHtml ? `<span class="keys">${keyHtml}${how ? `<span class="how">${how}</span>` : ""}</span>` : "<span></span>"
          }</div>`,
      )
      .join("")}</div>
    <p class="note">${
      mac()
        ? "The same keys as Wispr Flow. While Talkies holds fn, the emoji picker stays shut."
        : "On Wayland, hold keys need you in the <code>input</code> group (<code>sudo usermod -aG input $USER</code>, then log in again). Until then, the shortcut that runs <code>talkies toggle</code> starts and stops instead."
    }</p>${spokenEdits()}`;
  const talk = region("talk-key");
  const sig = JSON.stringify([binding, S.hotkey?.presets?.length, S.hotkey?.available]);
  if (talk.dataset.sig === sig) {
    paintCapture();
    return;
  }
  talk.dataset.sig = sig;
  const presets = S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : []);
  talk.innerHTML = `<div class="sh"><h2>Talk key</h2></div><div class="grp">
      <div class="fr"><span><b>Current key</b></span><span class="keys">${caps(binding)}</span></div>
      <div class="talk-key">
        ${
          presets.length
            ? `<select class="field" data-input="preset" aria-label="Choose a key"><option value="">Choose a key</option>${presets
                .map((p) => (typeof p === "string" ? [p, p] : [p.binding, p.label || p.binding]))
                .map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`)
                .join("")}</select>`
            : ""
        }
        <input class="field" data-input="binding" aria-label="Key binding" value="${esc(binding)}" autocomplete="off" spellcheck="false">
        <button type="button" class="btn" data-action="capture">Detect key…</button>
        <button type="button" class="btn pri" data-action="save-key">Save</button>
      </div></div>
      <p class="form-state" data-region="key-state" role="status"></p>`;
  paintCapture();
}

// Said as a dictation of its own, each edits the dictation just pasted (edits.py).
const SPOKEN_EDITS = [
  ["“Change Tuesday to Wednesday”", "Or “replace … with …”: those words, wherever they are in it"],
  ["“Delete that”", "Or “scratch that”: takes it out"],
  ["“Undo that”", "Takes back the last edit, or else the paste"],
  ["“Delete the last word”", "Or “the last sentence”"],
  ["“Capitalize that”", "Or “all caps that”, “lowercase that”"],
  ["“Make that a list”", "Or “a numbered list”: an item for each sentence, or each part between commas"],
];

function spokenEdits() {
  const on = S.settings?.switches?.spoken_edits;
  if (on === undefined) return ""; // an older service has no spoken edits
  const rows = SPOKEN_EDITS.map(([said, what]) => `<div class="fr"><span><b>${esc(said)}</b><span class="s">${esc(what)}</span></span><span></span></div>`).join("");
  const state = on
    ? "On."
    : `Off: turn on “Edits your last dictation” in <button type="button" class="link" data-page-link="settings">${pageLabel("settings")}</button>.`;
  return `<div class="sh"><h2>Spoken edits</h2></div><div class="grp">${rows}</div>
    <p class="note">${state} Say one on its own, within 2 minutes of a dictation and into the same app; “that” or “this” alike, in English. Talkies first checks that what it pasted is still just before the cursor, and never edits in a terminal; if it can’t, your words go in as you said them.</p>`;
}

function paintCapture() {
  const state = region("key-state");
  if (!state) return;
  const info = S.hotkey || {};
  state.textContent =
    S.capture ||
    (info.available === false && info.recommendation_reason
      ? info.recommendation_reason
      : info.recommendation && info.recommendation !== info.binding
        ? `Suggested: ${info.recommendation}. ${info.recommendation_reason || ""}`.trim()
        : "");
}

/* Settings */

function settingsPage() {
  const settings = S.settings || {};
  const service = S.service || {};
  const byStatus = S.stats?.by_status || {};
  const row = (label, value, tone = "", detail = "") =>
    `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><span class="v ${tone}">${value}</span></div>`;
  const model = settings.model === "auto" && service.model ? `${service.model}, chosen automatically` : settings.model || service.model || "–";
  const loaded = service.model_loaded ? `Loaded${service.backend ? ` on ${service.backend}` : ""}` : "Loads when you first dictate";
  const groups = [
    // An older service has no pickers: the model as text, as before.
    ["Transcription", S.speech ? speechRows(S.speech, service, loaded) : [row("Speech model", esc(modelName(model)), "", loaded)]],
  ];
  const switches = settings.switches || {};
  const options = settings.options || {};
  const cleanupGroup = cleanupSettings(settings);
  if (cleanupGroup) groups.push(cleanupGroup);
  const shadowing = shadowGroup(settings);
  if (shadowing) groups.push(shadowing);
  // With a cleanup level, its switches are under Cleanup (shown when it is Custom).
  const underCleanup = new Set(cleanupGroup ? settings.cleanup_switches || [] : []);
  const dictating = [...switchRows(switches, "dictate", { skip: underCleanup }), ...optionRows(options, ["max_dictation_minutes", "typing_wpm"])];
  if (dictating.length) groups.push(["While you dictate", dictating]);
  const styles = settings.styles || {};
  if (Object.keys(styles).length) {
    groups.push([
      "Style by app",
      STYLE_KINDS.map(([kind, label, detail]) => {
        const options = STYLE_CHOICES.map(
          ([value, name]) => `<option value="${value}"${styles[kind] === value ? " selected" : ""}>${name}</option>`,
        ).join("");
        return `<div class="fr"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><select class="pop" data-input="style" data-kind="${kind}" aria-label="Style in ${esc(label)}">${options}</select></div>`;
      }),
    ]);
  }
  const rewrites = rewriteGroup(settings);
  if (rewrites) groups.push(rewrites);
  const transforms = transformsGroup(settings);
  if (transforms) groups.push(transforms);
  const editing = editGroup(settings);
  if (editing) groups.push(editing);
  const binding = S.hotkey?.binding || service.hold_key || (mac() ? "Fn" : "Control_R");
  groups.push([
    "Keys",
    [
      `<div class="fr"><span><b>Dictate</b><span class="s">${
        mac() ? `Hold to dictate; ${esc(describeBinding(binding.split("+")[0]))} + Space for hands-free` : "Hold to dictate; press twice for hands-free"
      }</span></span><span class="keys">${caps(binding)}</span></div>`,
      `<div class="fr"><span><b>Every shortcut</b><span class="s">Change the talk key, or see the others</span></span><button type="button" class="link" data-page-link="shortcuts">Shortcuts</button></div>`,
    ],
  ]);
  const keys = groups[groups.length - 1][1];
  keys.push(...switchRows(switches, "keys"), ...optionRows(options, mac() ? ["note_key"] : []));
  const recordings = [...switchRows(switches, "recordings")];
  if (switches.keep_dictation_audio) recordings.splice(1, 0, ...optionRows(options, ["dictation_audio_retention_days"]));
  if (recordings.length) groups.push(["Recordings", recordings, "Failed recordings are kept in History for retry even when normal audio retention is off. Discard or delete them when you no longer need them."]);
  // Labelling the speakers during the call is part of telling them apart: shown with it.
  const meetings = [...meetingModelRows(S.speech, service), ...optionRows(options, ["meeting_detection"]), ...calendarDetectionNote(settings, options), ...switchRows(switches, "meetings", { skip: switches.separate_speakers ? null : new Set(["live_speakers"]) })];
  if (switches.separate_speakers) {
    const at = meetings.findIndex((row) => row.includes('data-key="separate_speakers"'));
    meetings.splice(at + 1, 0, ...optionRows(options, ["speaker_separation"]));
  }
  if (meetings.length) groups.push(["Meetings", meetings]);
  const notes = notesGroup(settings);
  if (notes) groups.push(notes);
  const tpls = templateGroup();
  if (tpls) groups.push(tpls);
  groups.push(folderGroup());
  groups.push(destinationGroup());
  const calendar = calendarGroup(settings);
  if (calendar) groups.push(calendar);
  groups.push([
    "Pill",
    [
      `<div class="fr"><span><b>Position</b><span class="s">Drag the pill to move it. Reset, or double-click the pill, puts it back in its own place.</span></span><button type="button" class="btn" data-action="pill-reset">Reset</button></div>`,
    ],
  ]);
  const background = settings.background || "rich";
  groups.push([
    "Window",
    [
      `<div class="fr"><span><b>Background</b><span class="s">The colour behind the sidebar and pages. Reduce Transparency turns it off.</span></span><select class="pop" data-input="background" aria-label="Background">${BACKGROUNDS.map(
        ([value, name]) => `<option value="${value}"${background === value ? " selected" : ""}>${name}</option>`,
      ).join("")}</select></div>`,
    ],
  ]);
  const people = peopleGroup();
  if (people) groups.push(people);
  // Then how it records (from the next recording) and how the speech model runs (reloaded
  // between recordings), each only where this computer has a choice (settings.choices).
  const advanced = [
    ...switchRows(switches, "advanced"),
    ...optionRows(options, ["clipboard_restore_delay_ms", "model_idle_timeout_seconds", "recorder", "sample_rate", "channels", "device", "compute_type", "cpu_threads", "beam_size"], settings.choices),
    ...switchRows(switches, "speech"),
    ...optionRows(options, ["initial_prompt"]),
  ];
  if (advanced.length) groups.push(["Advanced", advanced, "Recording settings apply from the next recording, and speech model settings reload the model between recordings, never during one."]);
  if (service.permissions) {
    groups.push([
      "Permissions",
      Object.entries(service.permissions).map(([key, granted]) =>
        row(PERMISSION_LABELS[key]?.[0] || key, granted ? "Allowed" : "Needed", granted ? "ok" : "warn", PERMISSION_LABELS[key]?.[1] || ""),
      ),
    ]);
  }
  groups.push([
    "History",
    [
      row("Transcripts", fmt(S.count || 0)),
      ...Object.entries(byStatus)
        .sort((a, b) => b[1] - a[1])
        .map(([status, n]) => row(STATUS_LABELS[status] || status, fmt(n))),
    ],
  ]);
  return `<div class="form">
    ${groups.map(([title, rows, note]) => `<div class="sh"><h2>${title}</h2></div><div class="grp">${rows.join("")}</div>${note ? `<p class="note">${note}</p>` : ""}`).join("")}
    <p class="note">${privacyNote(settings)} Changes here apply at once, or at the next recording where Settings says so: a recording under way keeps the recorder, sample rate and speech model it started with.</p></div>`;
}

/* Transcription: the language, the speech model and the microphone. A choice whose model isn't
   downloaded says so and waits for a click, which saves it and starts the download; the service
   uses the new model between recordings, without a restart. */
function speechRows(speech, service, loaded) {
  const pick = (input, label, choices, current) =>
    `<select class="pop" data-input="${input}" aria-label="${esc(label)}">${choices
      .map((choice) => `<option value="${esc(choice.value)}"${choice.value === current ? " selected" : ""}${choice.disabled ? " disabled" : ""}>${esc(choice.text)}</option>`)
      .join("")}</select>`;
  const pending = S.speechPending;
  const languages = speech.languages || [];
  const language = pending?.key === "language" ? pending.value : speech.language;
  const languageName = languages.find((choice) => choice.value === speech.language)?.label || speech.language;
  const languageChoices = languages.map((choice) => ({
    value: choice.value,
    text: choice.uses ? `${choice.label} (${choice.uses})` : choice.ready ? choice.label : `${choice.label} (needs ${choice.needs})`,
  }));
  const languageDetail =
    speech.language === "auto"
      ? /^qwen3-asr/i.test(speech.in_use || speech.model || "") // the model at work, if one is
        ? "Qwen3-ASR hears which language you speak"
        : !speech.in_use || /^(auto|parakeet)/i.test(speech.in_use)
          ? "Parakeet v3 hears which of its 25 languages you speak"
          : "Whisper hears which language you speak"
      : speech.language
        ? "The language you dictate in"
        : "Whisper hears which language you speak";
  const models = speech.models || [];
  const model = pending?.key === "model" ? pending.value : speech.model;
  // A model's note ("Hindi + English, Hinglish"), "suggested" for the language, and whether it
  // still needs downloading, in one parenthesis.
  const modelText = (choice) => {
    if (!choice.speaks) return `${choice.label} (${speech.language === "auto" ? "English only" : `not for ${languageName}`})`;
    const parts = [choice.note, choice.suggested ? "suggested" : "", choice.downloaded ? "" : `not downloaded${choice.size ? `, ${sizeLabel(choice.size)}` : ""}`].filter(Boolean);
    return parts.length ? `${choice.label} (${parts.join("; ")})` : choice.label;
  };
  const modelChoices = models.map((choice) => ({
    value: choice.value,
    disabled: !choice.speaks && choice.value !== speech.model,
    text: modelText(choice),
  }));
  const chosenModel = models.find((choice) => choice.value === speech.model);
  const microphones = speech.microphones || [];
  const auto = speech.automatic;
  const micChoices = microphones.map((choice) => ({
    value: choice.value,
    text: choice.value === "auto" && auto ? `Automatic (${auto.label})` : MIC_KINDS[choice.kind] ? `${choice.label} (${MIC_KINDS[choice.kind]})` : choice.label,
  }));
  const microphone = speech.microphone_missing ? "default" : speech.microphone;
  const micDetail = speech.microphone_missing
    ? `${speech.microphone} isn’t connected. Talkies uses the system default until it is.`
    : speech.microphone === "auto" && auto
      ? `Using ${auto.label}: ${auto.reason}`
      : "Used from the next recording, whenever it’s connected";
  const fr = (label, detail, control, tone = "") =>
    `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s${tone}">${esc(detail)}</span>` : ""}</span>${control}</div>`;
  const rows = [
    fr("Language", languageDetail, pick("speech-language", "Language", languageChoices, language)),
    fr("Speech model", chosenModel ? `${chosenModel.description}. ${loaded}` : loaded, pick("speech-model", "Speech model", modelChoices, model)),
  ];
  // A choice for meetings waits under Meetings (meetingModelRows), not here.
  const waiting = pending && pending.key !== "meeting_model" && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  if (service.model_download_for !== "meetings" && (download.state === "downloading" || download.state === "loading" || (download.state === "failed" && !service.model_ready))) {
    rows.push(speechDownloadRow(download));
  }
  if (speech.pending && service.state === "recording") rows.push(fr("Applies when this recording ends", "", "<span></span>"));
  rows.push(fr("Microphone", micDetail, pick("speech-microphone", "Microphone", micChoices, microphone), speech.microphone_missing ? " warn" : ""));
  return rows;
}

/* "Record it if it’s in my calendar" needs the calendar: without it every call is only offered, and
   the row under the choice says so, as Screen Recording's does under its switch. */
function calendarDetectionNote(settings, options) {
  if (options.meeting_detection !== "calendar" || !settings.calendar) return [];
  const state = S.calendar?.state;
  const text = !settings.calendar.names
    ? "Turn on Names meetings from your calendar, under Calendar below. Until then, every call is offered."
    : state && state !== "ok" && state !== "off"
      ? "Talkies can’t read your calendar now, so every call is offered."
      : "";
  return text ? [`<div class="fr"><span><b>Calendar</b><span class="s warn">${esc(text)}</span></span></div>`] : [];
}

/* Settings, Meetings: "Transcribe meetings with", the same model as dictation or another one
   (a Whisper on the GPU for quick dictation, Parakeet for meetings, say). Applies from the next
   meeting; one not downloaded waits for a click, as the Speech model picker's does. */
function meetingModelRows(speech, service) {
  const choices = speech?.meeting_models;
  if (!choices) return []; // an older service: meetings use dictation's model
  const pending = S.speechPending?.key === "meeting_model" ? S.speechPending : null;
  const current = pending ? pending.value : speech.meeting_model || "";
  const dictating = modelName(speech.in_use || service.model);
  const languageName = (speech.languages || []).find((choice) => choice.value === speech.language)?.label || speech.language;
  const options = choices
    .map((choice) => {
      const text = choice.value === ""
        ? `Same as dictation${dictating ? ` (${dictating})` : ""}`
        : !choice.speaks
          ? `${choice.label} (${speech.language === "auto" ? "English only" : `not for ${languageName}`})`
          : choice.downloaded
            ? choice.label
            : `${choice.label} (not downloaded${choice.size ? `, ${sizeLabel(choice.size)}` : ""})`;
      const off = !choice.speaks && choice.value !== speech.meeting_model ? " disabled" : "";
      return `<option value="${esc(choice.value)}"${choice.value === current ? " selected" : ""}${off}>${esc(text)}</option>`;
    })
    .join("");
  const chosen = choices.find((choice) => choice.value === (speech.meeting_model || ""));
  const notice = speech.meeting_notice;
  const detail = notice
    ? `${notice}, so meetings use ${dictating || "the dictation model"}.`
    : chosen && chosen.value
      ? `${chosen.description}. While a meeting records, when it’s saved and when it’s transcribed again. Applies from the next meeting`
      : "While a meeting records, when it’s saved and when it’s transcribed again. Voice notes use the dictation model";
  const rows = [
    `<div class="fr"><span><b>Transcribe meetings with</b><span class="s${notice ? " warn" : ""}">${esc(detail)}</span></span><select class="pop" data-input="meeting-model" aria-label="Transcribe meetings with">${options}</select></div>`,
  ];
  const waiting = pending && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  const fetching = service.model_download_for === "meetings" && download.model === speech.meeting_needed && ["downloading", "loading", "failed"].includes(download.state);
  if (fetching) {
    rows.push(speechDownloadRow(download, "meeting-model-download"));
  } else if (!waiting && notice && chosen?.value && chosen.speaks && chosen.runs !== false && !chosen.downloaded) {
    rows.push(
      `<div class="fr"><span><b>Download ${esc(chosen.label)}</b><span class="s">${chosen.size ? `${esc(sizeLabel(chosen.size))}. ` : ""}Meetings use it once it’s here</span></span><button type="button" class="btn pri" data-action="meeting-model-download">Download</button></div>`,
    );
  }
  return rows;
}

// Microphones Automatic never picks, said so in the list (audio.rank_microphones).
const MIC_KINDS = { virtual: "virtual", phone: "iPhone, only when chosen", unplugged: "not plugged in", bluetooth: "Bluetooth" };

// What a choice still needs, in a sentence; "" when it can be used now.
function speechNeeds(speech, { key, value }) {
  if (key === "language") {
    const choice = (speech.languages || []).find((item) => item.value === value);
    if (!choice || choice.ready) return "";
    const size = sizeLabel(choice.size);
    return `${choice.label} needs ${choice.needs}, which isn’t downloaded yet${size ? ` (${size})` : ""}.`;
  }
  if (key === "model" || key === "meeting_model") {
    const choice = (speech[key === "model" ? "models" : "meeting_models"] || []).find((item) => item.value === value);
    if (!choice || choice.downloaded) return "";
    const size = sizeLabel(choice.size);
    return `${choice.label} isn’t downloaded yet${size ? ` (${size})` : ""}.`;
  }
  return "";
}

function speechDownloadRow(download, retry = "model-download") {
  const name = modelName(download.model);
  if (download.state === "failed") {
    const why = String(download.error || "Something went wrong").replace(/\.$/, "");
    return `<div class="fr"><span><b>Couldn’t download ${esc(name)}</b><span class="s err">${esc(why)}.</span></span><button type="button" class="btn pri" data-action="${retry}">Retry</button></div>`;
  }
  const percent = download.state === "loading" ? 100 : Math.max(0, Math.min(100, Number(download.percent) || 0));
  const detail =
    download.state === "loading"
      ? "Downloaded. Getting it ready…"
      : `${fmt(megabytes(download.done))}${download.total ? ` of ${fmt(megabytes(download.total))} MB` : " MB"}, ${percent}%`;
  return `<div class="fr"><span><b>Downloading ${esc(name)}</b><span class="s" aria-live="polite">${esc(detail)}</span><span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span></span><span></span></div>`;
}

async function loadSpeech() {
  try {
    S.speech = await getJson("/api/speech");
  } catch {
    S.speech = null; /* an older service: the model as text */
  }
  if (S.page === "settings") updatePage();
}

function chooseSpeech(key, value) {
  if (!S.speech) return;
  // A choice whose model isn't here changes nothing until the download is asked for.
  if (key !== "microphone" && speechNeeds(S.speech, { key, value })) {
    S.speechPending = { key, value };
    updatePage();
    return;
  }
  saveSpeech(key, value);
}

async function saveSpeech(key, value, { download = false } = {}) {
  S.speechPending = null;
  const before = S.speech?.model;
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    if (download) await downloadModel(key === "meeting_model" ? { for: "meetings" } : {});
    await loadSpeech();
    const now = (S.speech?.models || []).find((choice) => choice.value === S.speech?.model);
    if (key === "language" && S.speech?.model !== before && now) showToast(`The speech model is now ${now.label}`);
    else if (key === "meeting_model") showToast(response.settings?.pending ? "Saved. It applies at the next meeting" : "Saved");
    else if (!download) showToast(S.service?.state === "recording" ? "Used from the next recording" : "Saved");
  } catch (error) {
    showToast(error.message, "error");
    await loadSpeech();
  }
}

/* "Write meeting notes with": a model on this computer, or a subscription CLI that is installed
   (Claude Code, Codex). Choosing a CLI says where meetings will go and waits for one click. */
function notesGroup(settings) {
  const choices = settings.notes_providers || [];
  const values = settings.options || {};
  const provider = settings.notes_provider || "local";
  // The model on this computer, or the subscription's model: typed, saved when the field is left.
  const models = provider === "local" ? optionRows(values, ["notes_model_url", "notes_model"]) : optionRows(values, ["notes_provider_model"]);
  if (choices.length < 2 && provider === "local") return models.length ? ["Meeting notes", models] : null;
  const current = S.notesPending || settings.notes_provider || "local";
  const options = choices
    .map((choice) => {
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${choice.installed === false ? " (not installed)" : ""}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    `<div class="fr"><span><b>Write meeting notes with</b><span class="s">Private meetings are only ever written up on ${where()}</span></span><select class="pop" data-input="notes-provider" aria-label="Write meeting notes with">${options}</select></div>`,
  ];
  const pending = S.notesPending && choices.find((choice) => choice.id === S.notesPending);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent || "Meeting transcripts leave this computer when you write up notes.")}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="notes-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="notes-provider-cancel">Cancel</button></span></div>`,
    );
  } else {
    const chosen = choices.find((choice) => choice.id === settings.notes_provider && choice.consent);
    if (chosen) rows.push(`<div class="fr"><span><span class="s">${esc(chosen.consent)}</span></span></div>`);
  }
  return ["Meeting notes", [...rows, ...models]];
}

async function chooseNotesProvider(value) {
  // Anything but this computer sends meetings away: nothing changes until the user confirms.
  if (value !== "local") {
    S.notesPending = value;
    updatePage();
    return;
  }
  await saveNotesProvider(value);
}

async function saveNotesProvider(value) {
  S.notesPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "notes_provider", value });
    S.settings = response.settings || S.settings;
    await loadNotesModel({ fresh: true });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* Write-up templates: the five built in, which can be duplicated, and the user's own: a name,
   what the notes should cover, and optionally their sections. Offered wherever a write-up is
   asked for (the meeting page, History, talkies write-up --template, MCP). */
async function loadTemplates() {
  try {
    const response = await getJson("/api/templates");
    S.templates = response.templates || [];
  } catch {
    /* an older service: the templates the notes model listed */
  }
}

function templateLabel(id) {
  return S.templates.find((t) => t.id === id)?.label || "";
}

/* A template's instructions in a line: without the Markdown marks and the "Write up … in
   Markdown:" opening every built-in shares, cut at a word with an ellipsis. */
function templateSummary(text, limit = 140) {
  let line = compact(text).replace(/\*\*/g, "").replace(/^Write up [^:]{0,80}? in Markdown:\s*/i, "");
  line = line.charAt(0).toUpperCase() + line.slice(1);
  if (line.length <= limit) return line;
  const cut = line.slice(0, limit);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), limit - 20)).replace(/[\s,;:.]+$/, "")}…`;
}

function templateGroup() {
  if (!S.templates.length) return null;
  const t = S.tpl;
  const rows = S.templates
    .filter((tpl) => tpl.id !== t.editing)
    .map((tpl) => {
      const what = tpl.sections?.length ? `Sections: ${tpl.sections.join(", ")}` : templateSummary(tpl.instructions);
      const dup = `<button type="button" class="btn" data-action="tpl-duplicate" data-id="${esc(tpl.id)}">Duplicate</button>`;
      const own = tpl.builtin
        ? ""
        : `<button type="button" class="btn" data-action="tpl-edit" data-id="${esc(tpl.id)}">Edit</button>`;
      const remove = tpl.builtin
        ? ""
        : `<button type="button" class="icon-btn" data-action="tpl-delete" data-id="${esc(tpl.id)}" aria-label="Delete ${esc(tpl.label)}" title="Delete">${svg("x")}</button>`;
      return `<div class="fr"><span><b>${esc(tpl.label)}${tpl.builtin ? "" : ' <span class="tag">Yours</span>'}</b><span class="s">${esc(what)}</span></span><span class="acts" style="margin:0">${own}${dup}${remove}</span></div>`;
    });
  if (t.open || t.editing) {
    const err = (key) => (t.fields?.[key] ? `<span class="s err">${esc(t.fields[key])}</span>` : "");
    rows.push(`<form class="addform stack" data-form="tpl">
      <label>Name${err("name")}<input class="field" name="name" data-input="tpl-name" maxlength="60" required value="${esc(t.name)}" placeholder="Sales discovery" autocomplete="off" spellcheck="true"></label>
      <label>What the notes should cover${err("instructions")}<textarea class="field" name="instructions" data-input="tpl-instructions" maxlength="4000" rows="4" placeholder="This is a first call with a customer. Note their budget, timeline and who decides, and quote any numbers exactly." spellcheck="true">${esc(t.instructions)}</textarea></label>
      <label>Sections, one per line (optional)${err("sections")}<textarea class="field" name="sections" data-input="tpl-sections" rows="4" placeholder="Summary&#10;Budget and timeline&#10;Who decides&#10;Next steps" spellcheck="true">${esc(t.sections)}</textarea></label>
      ${t.error && !Object.keys(t.fields || {}).length ? `<p class="form-state err" role="status">${esc(t.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${t.editing ? "Save template" : "Add template"}</button><button type="button" class="btn" data-action="tpl-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr"><span><b>Your own template</b><span class="s">A name, what the notes should cover, and their sections</span></span><button type="button" class="btn" data-action="tpl-new">New template</button></div>`);
  }
  return ["Write-up templates", rows, "Templates say what a write-up covers and how it’s laid out. Built-in ones can’t be changed; duplicate one to start from it."];
}

function templateDraft(tpl) {
  return {
    open: !tpl,
    editing: tpl?.id || "",
    name: tpl?.label || "",
    instructions: tpl?.instructions || "",
    sections: (tpl?.sections || []).join("\n"),
    error: "",
    fields: {},
  };
}

async function changeTemplate(body, done) {
  try {
    const response = await sendJson("/api/templates", "POST", body);
    S.templates = response.templates || S.templates;
    S.tpl = templateDraft(null);
    S.tpl.open = false;
    if (body.action === "duplicate" && response.template) {
      // Straight on to changing the copy: that's why it was made.
      S.tpl = templateDraft(response.template);
    }
    showToast(done(response.template));
  } catch (error) {
    if (body.action === "save") {
      S.tpl.error = error.message;
      S.tpl.fields = error.body?.fields || {};
    } else {
      showToast(error.message, "error");
    }
  }
  updatePage();
}

/* Calendar: off by default. Names meetings after the event under way and offers who was invited
   as speaker names; the brief and the reminders need it. Read on this device; an address is
   fetched by Talkies. */
function calendarGroup(settings) {
  const calendar = settings.calendar;
  if (!calendar) return null; // an older service
  const status = S.calendar || {};
  const sw = (key, on, label, detail) =>
    `<div class="fr"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><button type="button" class="sw" role="switch" aria-checked="${on}" data-action="calendar-option" data-key="${key}" aria-label="${esc(label)}"><span></span></button></div>`;
  const system = mac() ? "Calendar on this Mac" : "GNOME Calendar";
  const rows = [
    sw("calendar_names", calendar.names, "Names meetings from your calendar", `Reads the event under way when a meeting starts: its name and who’s invited. Read on ${where()}; nothing is sent anywhere.`),
  ];
  // The source can be chosen before the switch is on, so choosing an address never shows
  // macOS's Calendar prompt first.
  {
    const sources = [
      ["system", mac() ? "Calendar (its accounts on this Mac)" : "GNOME Calendar (its accounts)"],
      ["ics", "A calendar address (iCal)"],
    ];
    rows.push(
      `<div class="fr"><span><b>Calendar</b><span class="s">${calendar.source === "ics" ? "Talkies fetches this address itself, at most every 15 minutes, and keeps a copy here" : mac() ? "macOS asks once for access to your calendars" : "The calendars shown in GNOME Calendar"}</span></span><select class="pop" data-input="calendar-source" aria-label="Calendar">${sources
        .map(([value, label]) => `<option value="${value}"${calendar.source === value ? " selected" : ""}>${esc(label)}</option>`)
        .join("")}</select></div>`,
    );
    if (calendar.source === "ics") {
      rows.push(
        `<form class="fr calform" data-form="calendar-ics"><span><b>Address</b><span class="s">${calendar.address ? `Using ${esc(calendar.address)}. ` : ""}An https:// address, or the full path of an .ics file. A private address (Google Calendar’s “secret address in iCal format”) lets anyone who has it read the calendar: it stays in Talkies’ settings on ${where()}.</span></span><span class="acts"><input class="field" name="address" data-input="calendar-ics" placeholder="https://…/basic.ics" aria-label="Calendar address" autocomplete="off" spellcheck="false"><button type="submit" class="btn">Save</button>${calendar.address ? `<button type="button" class="btn" data-action="calendar-remove">Remove</button>` : ""}</span></form>`,
      );
    }
  }
  if (calendar.names) {
    rows.push(calendarState(status, system));
    rows.push(sw("meeting_brief", calendar.brief, "Briefs you before meetings", "Earlier meetings with the same name or people, with their decisions and open action items, from write-ups on this device. Five minutes before, and on the Meetings page."));
    if ("reminder" in calendar) {
      rows.push(sw("meeting_reminder", calendar.reminder, "Reminds you as meetings start", "A minute before a meeting with a call link, Join opens the call and records it. As a meeting in person starts, Talkies offers to record it. Nothing records without a click."));
    }
  }
  return ["Calendar", rows];
}

function calendarState(status, system) {
  const line = (text, action = "") => `<div class="fr"><span><span class="s">${esc(text)}</span></span>${action}</div>`;
  if (!status.state || status.state === "off") return line("Checking the calendar…");
  if (status.state === "ok") {
    const next = status.next ? ` Next: ${status.next.title}, ${timeLabel(status.next.start)}.` : "";
    const stale = status.refresh_error ? ` ${status.refresh_error}: using the copy from ${status.fetched_at ? whenLong(status.fetched_at) : "earlier"}.` : "";
    return line(`Reading ${status.source === "ics" ? "your calendar address" : system}: ${status.events} ${plural(status.events, "event")} today.${next}${stale}`);
  }
  if (status.state === "permission") {
    return line(status.message || "Talkies needs access to your calendars", `<button type="button" class="btn" data-action="calendar-allow">Allow access</button>`);
  }
  return line(status.message || "The calendar couldn’t be read");
}

async function loadCalendar() {
  try {
    S.calendar = await getJson("/api/calendar");
  } catch {
    S.calendar = null; /* an older service */
  }
  if (S.page === "settings") updatePage();
}

async function setCalendar(key, value) {
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
    updatePage();
    return false;
  }
  updatePage();
  await loadCalendar();
  return true;
}

async function allowCalendar() {
  try {
    await sendJson("/api/calendar/allow", "POST", {});
    showToast("macOS asks for access to your calendars");
  } catch (error) {
    showToast(error.message, "error");
  }
  // The prompt stays up until answered: look again in a moment.
  window.setTimeout(loadCalendar, 4000);
}

const BACKGROUNDS = [
  ["rich", "Rich"],
  ["subtle", "Subtle"],
  ["off", "Off"],
];

async function loadPeople() {
  try {
    const response = await getJson("/api/people");
    S.people = response.people || [];
    if (S.page === "settings") updatePage();
  } catch {
    S.people = null; /* an older service: no list */
  }
}

function peopleGroup() {
  if (!S.people?.length) return null;
  return [
    "People known by voice",
    S.people.map(
      (person) =>
        `<div class="fr"><span><b>${esc(person.name)}</b><span class="s">${person.meetings} ${plural(person.meetings, "meeting")}, ${esc(fmtSeconds(person.seconds))} heard</span></span><button type="button" class="btn" data-action="forget-person" data-name="${esc(person.name)}">Forget voice</button></div>`,
    ),
  ];
}

async function forgetPerson(name) {
  try {
    const response = await sendJson("/api/people/forget", "POST", { name });
    S.people = response.people || [];
    showToast(`Forgot ${name}’s voice; meetings keep the name`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

const STYLE_KINDS = [
  ["messages", "Messages", "Slack, WhatsApp, Messages, Discord, Teams"],
  ["email", "Email", "Mail, Outlook, Spark, Superhuman, Thunderbird"],
  ["code", "Code", "Terminals and editors"],
  ["other", "Everything else", "Browsers, documents and other apps"],
];
const STYLE_CHOICES = [
  ["as-said", "As said"],
  ["formal", "Formal"],
  ["casual", "Casual: no final full stop"],
  ["lowercase", "lowercase, no final full stop"],
];

/* Rewrite by app: an instruction a model on this computer applies to what you dictate into one
   app, before it is pasted. Apps come from History: the ones you have dictated into. */
function savedInstruction(app) {
  const key = String(app || "").toLowerCase();
  return (S.settings?.transforms || []).find((t) => t.app.toLowerCase() === key)?.instruction || "";
}

function rewriteGroup(settings) {
  if (!Array.isArray(settings.transforms)) return null; // an older service
  const saved = settings.transforms;
  const taken = new Set(saved.map((t) => t.app.toLowerCase()));
  const x = S.xform;
  const apps = (settings.apps || []).filter((app) => !taken.has(app.toLowerCase()) || app.toLowerCase() === x.editing.toLowerCase());
  if (x.editing && !apps.some((app) => app.toLowerCase() === x.editing.toLowerCase())) apps.unshift(x.editing);
  const chosen = apps.find((app) => app.toLowerCase() === x.app.toLowerCase()) || apps[0] || "";
  const rows = saved.map((t) =>
    t.app.toLowerCase() === x.editing.toLowerCase()
      ? ""
      : `<div class="fr"><span><b>${esc(t.app)}</b><span class="s">${esc(t.instruction)}</span></span><span class="acts" style="margin:0"><button type="button" class="btn" data-action="xform-edit" data-app="${esc(t.app)}">Edit</button><button type="button" class="icon-btn" data-action="xform-remove" data-app="${esc(t.app)}" aria-label="Stop rewriting for ${esc(t.app)}" title="Remove">${svg("x")}</button></span></div>`,
  );
  if (apps.length) {
    const options = apps.map((app) => `<option value="${esc(app)}"${app === chosen ? " selected" : ""}>${esc(app)}</option>`).join("");
    const picker = x.editing
      ? `<input class="field" name="app" value="${esc(x.editing)}" readonly aria-label="App">`
      : `<select class="pop" name="app" data-input="xform-app" aria-label="App">${options}</select>`;
    rows.push(`<form class="addform xform" data-form="xform">
      <label>${x.editing ? "App" : "For dictations into"}${picker}</label>
      <label>Rewrite them to<textarea class="field" name="instruction" data-input="xform-text" maxlength="500" required rows="2" placeholder="Turn this into a short, friendly message" spellcheck="true">${esc(x.text)}</textarea></label>
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${x.editing ? "Save" : "Add"}</button>${x.editing ? '<button type="button" class="btn" data-action="xform-cancel">Cancel</button>' : ""}</span>
    </form>`);
  } else if (!saved.length) {
    rows.push(`<div class="fr"><span><b>No apps yet</b><span class="s">Dictate into an app, and you can choose it here.</span></span><span></span></div>`);
  }
  const cloud = editor(settings);
  rows.push(...optionRows(settings.options || {}, [cloud ? "cloud_edit_timeout_seconds" : "transform_timeout_seconds"]));
  const timeout = cloud ? settings.options?.cloud_edit_timeout_seconds ?? settings.cloud_edit_timeout : settings.options?.transform_timeout_seconds ?? settings.transform_timeout;
  const seconds = Number(timeout) || (cloud ? 30 : 4);
  const who = cloud ? `${cloud.name} (${cloud.company})` : `A model on ${where()} (Ollama or LM Studio)`;
  const note = `${who} rewrites what you dictate into these apps before it’s pasted. If ${cloud ? "it doesn’t answer" : "none is running, or it takes over"}${cloud ? ` within ${fmt(seconds)} seconds` : ` ${fmt(seconds)} ${plural(seconds, "second")}`}, or you press Cancel, your words go in as you said them.`;
  return ["Rewrite by app", rows, note];
}

async function saveRewrite(app, instruction) {
  try {
    const response = await sendJson("/api/transforms", "POST", { app, instruction });
    S.settings = response.settings || S.settings;
    S.xform = { app: "", text: "", editing: "" };
    showToast(instruction ? `Dictations into ${app} are rewritten` : `Dictations into ${app} go in as said`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

// What the Settings page's last line says leaves the computer: nothing, unless a CLI was chosen.
function privacyNote(settings) {
  const sent = [];
  const cloud = editor(settings);
  if (cloud) sent.push(`the text you ask to edit goes to ${esc(cloud.company || cloud.name)}`);
  const notes = settings.notes_provider || "local";
  if (notes !== "local") {
    const company = notes === "claude-cli" ? "Anthropic" : notes === "codex-cli" ? "OpenAI" : notes;
    sent.push(`meetings you write up or ask about go to ${esc(company)}`);
  }
  const shadow = settings.shadow_provider;
  if (shadow === "claude" || shadow === "codex") {
    sent.push(`each dictation goes to ${shadow === "claude" ? "Anthropic" : "OpenAI"} for the shadow cleanup`);
  }
  if (!sent.length) return `Audio and text stay on ${where()} unless you send them somewhere, and the speech model runs locally.`;
  return `Audio stays on ${where()}, and the speech model runs locally; ${sent.join(", and ")}, as chosen above. Other text stays here unless you send it somewhere.`;
}

/* Cleanup: one level for the cleanup switches (cleanup.py). None, Light and Standard are sets of
   those switches; Polished also has the model under Edit text with smooth each dictation;
   Custom shows the switches themselves. */
const CLEANUP_LEVELS = [
  ["none", "None", "Your words as transcribed. Spoken punctuation and your dictionary still apply."],
  ["light", "Light", "Leaves out “um” and “uh”, and spells your words and names your way"],
  ["standard", "Standard", "Light, and leaves out verbal tics, keeps the words you correct to, and writes spoken lists as lists"],
  ["polished", "Polished", "Standard, then the model under Edit text with smooths each dictation"],
  ["custom", "Custom", "Choose each part below"],
];

function cleanupSettings(settings) {
  const level = settings.cleanup_level;
  if (!level) return null; // an older service: the switches, as before
  const options = CLEANUP_LEVELS.map(([value, name]) => `<option value="${value}"${value === level ? " selected" : ""}>${name}</option>`).join("");
  const detail = CLEANUP_LEVELS.find(([value]) => value === level)?.[2] || "";
  const rows = [
    `<div class="fr"><span><b>Cleanup</b><span class="s">${esc(detail)}</span></span><select class="pop" data-input="cleanup-level" aria-label="Cleanup">${options}</select></div>`,
  ];
  if (level === "custom") rows.push(...switchRows(settings.switches || {}, null, { only: new Set(settings.cleanup_switches || []) }));
  let note = "";
  if (level === "polished") {
    const cloud = editor(settings);
    note = cloud
      ? `Each dictation is sent to ${esc(cloud.company)} through ${esc(cloud.name)} to be edited, which takes a few seconds. If it fails, or you press Cancel, it goes in with the Standard cleanup.`
      : `A model on ${where()} (Ollama or LM Studio) edits each dictation before it’s pasted. If none is running, it goes in with the Standard cleanup.`;
  }
  return ["Cleanup", rows, note];
}

/* Shadow cleanup (shadow.py): a second editor cleans up each pasted dictation in the background,
   and History shows its version under yours, to compare. What's pasted never changes. Claude
   Code and Codex send every dictation away: choosing one says so and waits for a click, as Edit
   text with does. */
const SHADOW_MODEL = {
  editor: ["Editor file", "The editor’s .gguf file, which llama-server runs on this computer", "/path/to/editor.gguf"],
  local: ["Model", "Empty uses the server’s first model", "llama3.2"],
  claude: ["Model", "Empty uses the CLI’s default", "sonnet"],
  codex: ["Model", "Empty uses the CLI’s default", ""],
};

function shadowGroup(settings) {
  const choices = settings.shadow_providers;
  if (!Array.isArray(choices)) return null; // an older service
  const saved = settings.shadow_provider || "";
  const current = S.shadowPending || saved;
  const options = choices
    .map((choice) => {
      const missing = choice.installed === false ? (choice.id === "editor" ? " (needs llama-server)" : " (not installed)") : "";
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${missing}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    `<div class="fr"><span><b>Shadow cleanup</b><span class="s">Compare a second cleanup in the background: it never changes what’s pasted</span></span><select class="pop" data-input="shadow-provider" aria-label="Shadow cleanup">${options}</select></div>`,
  ];
  const pending = S.shadowPending && choices.find((choice) => choice.id === S.shadowPending);
  const chosen = choices.find((choice) => choice.id === saved);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="shadow-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="shadow-provider-cancel">Cancel</button></span></div>`,
    );
  } else if (saved && SHADOW_MODEL[saved]) {
    if (chosen?.consent) rows.push(`<div class="fr"><span><span class="s">${esc(chosen.consent)}</span></span></div>`);
    const [label, detail, placeholder] = SHADOW_MODEL[saved];
    const value = settings.options?.shadow_model || "";
    const typed = "shadow_model" in S.optDraft ? S.optDraft.shadow_model : value;
    rows.push(
      `<div class="fr"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><input class="field" data-input="option-text" data-key="shadow_model" value="${esc(typed)}" placeholder="${esc(placeholder)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off"></div>`,
    );
  }
  const counts = settings.shadow;
  if (counts && (saved || counts.compared)) {
    rows.push(`<div class="fr"><span><span class="s">This week: ${fmt(counts.compared || 0)} compared, ${fmt(counts.different || 0)} different</span></span></div>`);
  }
  const never = "Private dictations and meetings never have one.";
  const note = !saved
    ? ""
    : saved === "editor"
      ? `Experimental. Stays on ${where()}: llama-server starts with the first dictation and stops after 10 idle minutes. ${never}`
      : saved === "local"
        ? `Stays on ${where()}. ${never}`
        : `Each dictation you paste also goes to ${esc(chosen?.company || chosen?.name || saved)}. ${never}`;
  return ["Shadow cleanup", rows, note];
}

async function chooseShadowProvider(value) {
  // Claude Code or Codex sends every dictation away: nothing changes until the user confirms.
  if (value === "claude" || value === "codex") {
    S.shadowPending = value;
    updatePage();
    return;
  }
  await saveShadowProvider(value);
}

async function saveShadowProvider(value) {
  S.shadowPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "shadow_provider", value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setCleanupLevel(value) {
  try {
    const response = await sendJson("/api/options", "POST", { key: "cleanup_level", value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* "Edit text with": the model that edits text (Command Mode, transforms, Rewrite by app,
   Polished): this computer's, or a subscription CLI that is installed. Choosing a CLI says
   exactly what it sends, and to whom, and waits for one click. */
function editor(settings) {
  const id = settings.edit_provider || "local";
  if (id === "local") return null;
  return (settings.edit_providers || []).find((choice) => choice.id === id) || { id, name: id, company: "" };
}

function editGroup(settings) {
  const choices = settings.edit_providers;
  if (!Array.isArray(choices)) return null; // an older service
  const current = S.editPending || settings.edit_provider || "local";
  const options = choices
    .map((choice) => {
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${choice.installed === false ? " (not installed)" : ""}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    `<div class="fr"><span><b>Edit text with</b><span class="s">Command Mode, transforms, Rewrite by app and Polished cleanup</span></span><select class="pop" data-input="edit-provider" aria-label="Edit text with">${options}</select></div>`,
  ];
  const pending = S.editPending && choices.find((choice) => choice.id === S.editPending);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="edit-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="edit-provider-cancel">Cancel</button></span></div>`,
    );
  } else {
    const chosen = choices.find((choice) => choice.id === settings.edit_provider && choice.consent);
    if (chosen) rows.push(`<div class="fr"><span><span class="s">${esc(chosen.consent)}</span></span></div>`, ...optionRows(settings.options || {}, ["edit_provider_model"]));
  }
  const note =
    (settings.edit_provider || "local") === "local"
      ? `The text never leaves ${where()}. ${choices.length > 1 ? "Claude Code or Codex can edit instead, on the plan you already pay for: they send the text to Anthropic or OpenAI, and take a few seconds each time." : "Claude Code or Codex, once installed, can edit instead."}`
      : "Each edit takes a few seconds. The pill shows it working; press Cancel on it to stop.";
  return ["AI editing", rows, note];
}

async function chooseEditProvider(value) {
  // Anything but this computer sends text away: nothing changes until the user confirms.
  if (value !== "local") {
    S.editPending = value;
    updatePage();
    return;
  }
  await saveEditProvider(value);
}

async function saveEditProvider(value) {
  S.editPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "edit_provider", value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* Transforms: an instruction by name, with an optional shortcut. A tap with text selected
   rewrites it; held, Talkies listens, then rewrites what you said. */
function savedTransform(name) {
  const key = String(name || "").toLowerCase();
  return key ? (S.settings?.named_transforms || []).find((t) => t.name.toLowerCase() === key) : undefined;
}

function transformsGroup(settings) {
  const saved = settings.named_transforms;
  if (!Array.isArray(saved)) return null; // an older service
  const t = S.tx;
  const editing = t.editing.toLowerCase();
  const rows = saved
    .filter((x) => x.name.toLowerCase() !== editing)
    .map(
      (x) =>
        `<div class="fr"><span><b>${esc(x.name)}</b><span class="s">${esc(x.instruction)}</span></span><span class="acts" style="margin:0">${x.key ? `<span class="keys">${caps(x.key)}</span>` : ""}<button type="button" class="btn" data-action="tx-edit" data-name="${esc(x.name)}">Edit</button><button type="button" class="icon-btn" data-action="tx-remove" data-name="${esc(x.name)}" aria-label="Remove ${esc(x.name)}" title="Remove">${svg("x")}</button></span></div>`,
    );
  rows.push(`<form class="addform xform txform" data-form="tx">
      <label>Name<input class="field" name="name" data-input="tx-name" maxlength="40" required placeholder="Translate to Spanish" value="${esc(t.name)}" autocomplete="off"></label>
      <label>Shortcut (optional)<span class="keyrow"><input class="field" name="key" data-input="tx-key" value="${esc(t.key)}" placeholder="Control+Alt+S" autocomplete="off" spellcheck="false" aria-label="Shortcut"><button type="button" class="btn" data-action="tx-capture">Detect keys…</button></span></label>
      <label class="wide">Instruction<textarea class="field" name="instruction" data-input="tx-text" maxlength="500" required rows="2" placeholder="Translate this into Spanish" spellcheck="true">${esc(t.text)}</textarea></label>
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${t.editing ? "Save" : "Add"}</button>${t.editing ? '<button type="button" class="btn" data-action="tx-cancel">Cancel</button>' : ""}</span>
    </form><p class="form-state" data-region="tx-state" role="status">${esc(S.txState)}</p>`);
  const keys = mac()
    ? "Talkies keeps a shortcut’s keys from the app in front."
    : "On Linux the app in front also sees a shortcut’s keys: choose one it doesn’t use, such as Ctrl+Alt and a letter. Shortcuts work on X11.";
  const note = `Select text in any app and press a transform’s shortcut to rewrite it, or hold the shortcut and speak to dictate, then rewrite. ${keys} Transforms are also in the ${mac() ? "menu bar" : "top-bar menu"}, and <code>talkies transform NAME</code> runs one.`;
  return ["Transforms", rows, note];
}

async function saveTransform(name, instruction, key) {
  const previous = S.tx.editing;
  try {
    const body = instruction === null ? { name, instruction } : { name, instruction, key, previous, adding: !previous };
    const response = await sendJson("/api/named-transforms", "POST", body);
    S.settings = response.settings || S.settings;
    S.tx = { name: "", text: "", key: "", editing: "" };
    S.txState = "";
    showToast(instruction === null ? `Removed ${name}` : previous ? `Saved ${name}` : `Added ${name}`);
  } catch (error) {
    S.txState = error.message;
    if (instruction === null) showToast(error.message, "error");
  }
  updatePage();
}

async function captureTransformKey(button) {
  button.disabled = true;
  S.txState = "Press the shortcut you want to use";
  paintTxState();
  try {
    const response = await sendJson("/api/hotkey/capture", "POST", {});
    let capture = response.capture || response;
    for (let i = 0; i < 30 && !capture.binding && !["timeout", "error"].includes(capture.state) && !capture.error; i += 1) {
      await sleep(700);
      capture = (await getJson("/api/hotkey/capture")).capture || {};
    }
    if (capture.binding) {
      S.tx.key = capture.binding;
      S.txState = `Detected ${describeBinding(capture.binding)}. ${S.tx.editing ? "Save" : "Add"} to use it.`;
      const input = nodes.page.querySelector('[data-input="tx-key"]');
      if (input) input.value = capture.binding;
    } else {
      S.txState = capture.error || "No key press detected. Try again.";
    }
  } catch (error) {
    S.txState = `Can’t detect keys: ${error.message}`;
  }
  button.disabled = false;
  paintTxState();
}

function paintTxState() {
  const state = region("tx-state");
  if (state) state.textContent = S.txState;
}

async function setStyle(select) {
  try {
    const response = await sendJson("/api/styles", "POST", { category: select.dataset.kind, style: select.value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
  }
}

// Each switch says what happens when it is on, in the group Settings shows it in.
const SWITCHES = [
  ["paste", "Pastes into the app you’re using", "When off, copies to the clipboard instead", "dictate"],
  ["remove_fillers", "Leaves out “um” and “uh”", "", "dictate"],
  ["remove_verbal_tics", "Leaves out verbal tics", "“You know”, “I mean”, filler “like” and words said twice", "dictate"],
  ["backtrack", "Keeps the words you correct to", "“Tuesday, no, Wednesday” keeps Wednesday; “scratch that” takes back the last words", "dictate"],
  ["press_enter_command", "Presses Return when you say “press enter”", "At the end of a dictation, after pasting", "dictate"],
  ["spoken_edits", "Edits your last dictation when you say so", "Say only “change … to …”, “replace … with …”, “delete that”, “undo that”, “delete the last word” or “sentence”, “capitalize that” or “make that a list”, within 2 minutes, in the same app", "dictate"],
  ["spoken_lists", "Writes spoken lists as lists", "“First… second…” and “bullet point”", "dictate"],
  ["spoken_commands", "Writes spoken punctuation as marks", "“Comma”, “full stop”, “question mark” and “new line”", "dictate"],
  ["spell_vocabulary", "Spells your dictionary words your way", "Even when they’re misheard a little", "dictate"],
  ["context_awareness", "Spells names as they appear on screen", "Reads the window you’re dictating into; nothing is stored", "dictate"],
  ["screen_ocr", "Reads the screen when an app shows no text", "For names in apps Accessibility can’t read. Needs Screen Recording; the picture is read on this Mac and never kept", "dictate"],
  ["learn_from_edits", "Learns from your fixes", "Fix a dictation where you dictated it, and Talkies offers to add the word to your dictionary; only the dictation is compared", "dictate"],
  ["mute_while_dictating", "Mutes the speakers while you dictate", "And while you record a voice note", "dictate"],
  ["sound_cues", "Plays a tone when recording starts and stops", "", "dictate"],
  ["live_words", "Shows words as you speak", "In the pill while you hold the key; what’s pasted is the final transcription", "dictate"],
  ["hold_hotkey", "Listens for the talk key", "When off, only the shortcuts start a dictation", "keys"],
  ["keep_dictation_audio", "Keeps dictation audio", "So you can listen, and transcribe again, from History", "recordings"],
  ["keep_note_audio", "Keeps voice note audio", "Beside the note’s text, to listen to again", "recordings"],
  ["keep_meeting_audio", "Keeps meeting audio", "To listen to again, and to tell voices apart once more", "recordings"],
  ["live_transcription", "Transcribes meetings and notes as they record", "So they’re ready moments after you stop", "recordings"],
  ["separate_speakers", "Tells the people on a call apart", "After a meeting, each voice gets its own label", "meetings"],
  ["live_speakers", "Labels the speakers during the call", "Speaker 1, 2… in the live transcript, on one core at most and about 0.7 GB of memory; told apart again after the meeting", "meetings"],
  ["remember_voices", "Remembers the voices you name", "Names them in later meetings; voiceprints stay on this device", "meetings"],
  ["stop_with_call", "Stops recording when the call ends", "When Talkies sees a Zoom, Teams or Meet call end, the meeting recording stops and is saved", "meetings"],
  ["open_live_panel", "Opens the live panel when a meeting starts", "The live transcript and the meeting’s chat in a small window, kept above the others where the desktop allows it. Show Live Panel in the top bar’s menu opens it any time", "meetings"],
  ["separate_channels", "Transcribes your mic and the call separately", "In meetings: keeps more of two people talking at once, and takes about 1.6× the processing time", "meetings"],
  ["restore_clipboard", "Puts back what was on the clipboard", "After pasting a dictation", "advanced"],
  ["mcp_allow_changes", "Lets AI assistants rename speakers and add notes", "Through Talkies’ MCP server (talkies mcp), in Claude Code, Codex and others. Never in private or discarded meetings. When off, assistants can only read", "advanced"],
  ["vad_filter", "Skips silence before Whisper transcribes", "Whisper makes up fewer words in long pauses. Parakeet finds the speech itself", "speech"],
  ["offline", "Never goes online to transcribe", "When off, a speech model that isn’t downloaded may be fetched as it loads. Download works either way", "speech"],
];

// Mac only: Linux reads windows through AT-SPI and has no OCR (linux_context.py).
const MAC_SWITCHES = new Set(["screen_ocr"]);
// On the Mac one listener hears the talk key and the Control+Command shortcuts alike.
const MAC_DETAILS = {
  hold_hotkey: "When off, the Control+Command shortcuts are off too: start from the menu bar or the pill",
  open_live_panel: "The live transcript and the meeting’s chat in a small window over the call. Show Live Panel in the menu bar, or ⌃⌘L, opens it any time",
};

// A group's switches; ``skip`` leaves some out (the cleanup switches, under Cleanup), and
// ``only`` draws just those, whatever their group (Cleanup's Custom).
function switchRows(switches, group, { skip = null, only = null } = {}) {
  const wanted = ([key, , , where]) => (only ? only.has(key) : where === group && !skip?.has(key));
  return SWITCHES.filter((spec) => wanted(spec) && spec[0] in switches && (mac() || !MAC_SWITCHES.has(spec[0]))).flatMap(([key, label, detail]) => {
    if (mac() && MAC_DETAILS[key]) detail = MAC_DETAILS[key];
    const on = Boolean(switches[key]);
    const row = `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><button type="button" class="sw" role="switch" aria-checked="${on}" data-action="option" data-key="${key}" aria-label="${esc(label)}"><span></span></button></div>`;
    const screen = key === "screen_ocr" && on ? S.service?.screen_recording : null;
    if (!screen || screen === "unknown") return [row];
    // Without Screen Recording there is simply no screen reading: say so, and where to allow it.
    return [
      row,
      screen === "authorized"
        ? `<div class="fr"><span><b>Screen Recording</b><span class="s">Talkies may read the window you dictate into</span></span><span class="v ok">Allowed</span></div>`
        : `<div class="fr"><span><b>Screen Recording</b><span class="s warn">Needed to read the screen. Allow Talkies in System Settings, then quit and reopen it.</span></span><a class="btn" href="x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture">Open Settings</a></div>`,
    ];
  });
}

const minutes = (n) => (n >= 60 && n % 60 === 0 ? `${n / 60} ${plural(n / 60, "hour")}` : `${n} ${plural(n, "minute")}`);
// Settings with a value (config.CHOICES, NUMBERS, TEXTS): [label, detail, choices or a text
// field's placeholder]. A number's choices are [value, name]; one set by hand is added to them.
const OPTIONS = {
  typing_wpm: ["Your typing speed", "Time saved compares each dictation with typing it at this speed", [[20, "20 wpm"], [30, "30 wpm"], [40, "40 wpm, about average"], [50, "50 wpm"], [60, "60 wpm"], [80, "80 wpm"], [100, "100 wpm"]]],
  max_dictation_minutes: ["Stops a dictation after", "A stuck key can’t record for ever", [[5, "5 minutes"], [10, "10 minutes"], [20, "20 minutes"], [30, "30 minutes"], [60, "1 hour"], [0, "No limit"]]],
  note_key: ["Voice note key", "Held with the talk key, records a voice note", [["", "None"], ..."abcdefghijklmnopqrstuvwxyz".split("").map((k) => [k, k.toUpperCase()])]],
  dictation_audio_retention_days: ["Keeps it for", "Older dictation audio is deleted; the text stays", [[1, "1 day"], [7, "1 week"], [14, "2 weeks"], [30, "1 month"], [90, "3 months"], [365, "1 year"], [0, "Always"]]],
  meeting_detection: ["When a call starts", "Zoom, Teams, FaceTime, Meet and other calls using the microphone", [["notify", "Offer to record it"], ["calendar", "Record it if it’s in my calendar"], ["zoom_meet", "Record Zoom and Google Meet, ask for others"], ["auto", "Record all detected calls"], ["off", "Do nothing"]]],
  speaker_separation: ["How voices are told apart", "Automatic uses Nemotron once it’s downloaded", [["auto", "Automatic"], ["nemotron", "Nemotron"], ["classic", "Classic (pyannote)"]]],
  transform_timeout_seconds: ["Waits for the rewrite", "Then pastes what you said as it is", [[2, "2 seconds"], [4, "4 seconds"], [6, "6 seconds"], [10, "10 seconds"], [20, "20 seconds"]]],
  cloud_edit_timeout_seconds: ["Waits for the rewrite", "Claude Code or Codex; then pastes what you said as it is", [[10, "10 seconds"], [20, "20 seconds"], [30, "30 seconds"], [60, "1 minute"], [120, "2 minutes"]]],
  edit_provider_model: ["Model", "Empty uses the CLI’s default", "sonnet"],
  // Drawn by shadowGroup, with SHADOW_MODEL's words for the provider chosen.
  shadow_model: ["Model", "The shadow cleanup’s model, or the editor’s .gguf file", ""],
  notes_model_url: ["Model server", "Empty finds Ollama, LM Studio or llama-server by itself", "http://127.0.0.1:11434/v1"],
  notes_model: ["Model", "Empty uses the server’s first model", "llama3.2"],
  notes_provider_model: ["Model", "Empty uses the subscription’s default", "sonnet"],
  clipboard_restore_delay_ms: ["Restores the clipboard after", "Longer if a slow app pastes what was there before", [[150, "0.15 seconds"], [350, "0.35 seconds"], [750, "0.75 seconds"], [1500, "1.5 seconds"]]],
  model_idle_timeout_seconds: ["Releases the speech model after", "Its memory is freed when idle; the next dictation waits for it to load", [[300, minutes(5)], [1800, minutes(30)], [7200, minutes(120)], [0, "Never"]]],
  recorder: ["Records with", "Automatic uses the ffmpeg program where there is one, else the recorder built into Talkies. Applies at the next recording", [["auto", "Automatic"], ["ffmpeg", "ffmpeg program"], ["pyav", "Built-in recorder (PyAV)"]]],
  sample_rate: ["Sample rate", "The speech models hear 16 kHz; other rates turn off live transcription. Applies at the next recording", [[16000, "16 kHz"], [22050, "22.05 kHz"], [32000, "32 kHz"], [44100, "44.1 kHz"], [48000, "48 kHz"]]],
  channels: ["Microphone channels", "Meetings always record two, you and the call. Applies at the next recording", [[1, "Mono"], [2, "Stereo"]]],
  device: ["Runs Whisper on", "Automatic uses the NVIDIA GPU. Reloads the speech model between recordings", [["auto", "Automatic"], ["cpu", "CPU"], ["cuda", "NVIDIA GPU (CUDA)"]]],
  compute_type: ["Whisper precision", "Lower is faster and uses less memory. Reloads the speech model between recordings", [["auto", "Automatic"], ["int8", "8-bit (int8)"], ["int8_float16", "8-bit, 16-bit maths (int8_float16)"], ["float16", "16-bit (float16)"], ["float32", "32-bit (float32)"]]],
  cpu_threads: ["CPU threads", "For Parakeet and Whisper. Automatic leaves two cores free. Reloads the speech model between recordings", [[0, "Automatic"], [2, "2"], [4, "4"], [6, "6"], [8, "8"], [12, "12"], [16, "16"]]],
  beam_size: ["Whisper search width", "Wider is a little more careful and slower. Parakeet doesn’t use it. Reloads the speech model between recordings", [[1, "1 (fastest)"], [2, "2"], [3, "3"], [5, "5 (most careful)"]]],
  initial_prompt: ["Whisper prompt", "Words Whisper should expect. Parakeet takes no prompt; words after “Glossary:” are also spelled your way. Reloads the speech model between recordings", "Glossary: Talkies, Kubernetes."],
};
// On a Mac, Parakeet runs on the GPU with MLX: the CPU threads are Whisper's alone.
const MAC_OPTION_DETAILS = { cpu_threads: "For Whisper; Parakeet runs on the GPU. Automatic leaves two cores free. Reloads the speech model between recordings" };

// ``offered``: the values this computer has for some (settings.choices). A setting with only
// one is left out, unless what is chosen isn't one of them (a config from another computer):
// then it shows, so another can be picked.
function optionRows(options, keys, offered = {}) {
  const here = (key) => offered?.[key] || null;
  return keys
    .filter((key) => key in options && OPTIONS[key] && !(here(key) && here(key).length < 2 && here(key).includes(options[key])))
    .map((key) => {
      let [label, detail, choices] = OPTIONS[key];
      if (mac() && MAC_OPTION_DETAILS[key]) detail = MAC_OPTION_DETAILS[key];
      if (here(key) && Array.isArray(choices)) choices = choices.filter(([v]) => here(key).includes(v));
      const value = options[key];
      let control;
      if (Array.isArray(choices)) {
        const named = OPTIONS[key][2].find?.(([v]) => String(v) === String(value))?.[1];
        const extra = here(key) && named ? `${named} (not on this computer)` : typeof value === "number" ? `${fmt(value)} (set by hand)` : String(value);
        const list = choices.some(([v]) => String(v) === String(value)) ? choices : [...choices, [value, extra]];
        control = `<select class="pop" data-input="option" data-key="${key}" data-number="${typeof value === "number"}" aria-label="${esc(label)}">${list
          .map(([v, name]) => `<option value="${esc(String(v))}"${String(v) === String(value) ? " selected" : ""}>${esc(name)}</option>`)
          .join("")}</select>`;
      } else {
        const typed = key in S.optDraft ? S.optDraft[key] : value || "";
        control = `<input class="field" data-input="option-text" data-key="${key}" value="${esc(typed)}" placeholder="${esc(choices)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off">`;
      }
      return `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span>${control}</div>`;
    });
}

async function setValue(key, value) {
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    delete S.optDraft[key];
    if (key === "notes_model_url" || key === "notes_model" || key === "notes_provider_model") await loadNotesModel({ fresh: true });
    if (key === "typing_wpm") {
      S.insights.clear(); // time saved is counted again at the new speed
      await load(S.page);
    }
    showToast(response.settings?.pending ? "Saved. It applies once this recording ends" : "Saved");
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setOption(button) {
  const key = button.dataset.key;
  const value = button.getAttribute("aria-checked") !== "true";
  button.setAttribute("aria-checked", String(value));
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    // These show or hide a setting of their own.
    if (key === "keep_dictation_audio" || key === "separate_speakers") updatePage();
    if (key === "screen_ocr" && value) setTimeout(loadHealth, 1500); // macOS has asked by then
    if (response.settings?.pending) showToast("Saved. It applies once this recording ends");
  } catch (error) {
    button.setAttribute("aria-checked", String(!value));
    showToast(error.message, "error");
  }
}

const STATUS_LABELS = { pasted: "Pasted", saved: "Saved", cancelled: "Cancelled", failed: "Transcription failed" };

/* ---------- events ---------- */

async function onClick(event) {
  const link = event.target.closest("[data-page-link]");
  if (link) {
    go(link.dataset.pageLink);
    return;
  }
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const action = target.dataset.action;
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  switch (action) {
    case "reconnect":
      await refreshAll();
      break;
    case "model-download":
      await downloadModel();
      break;
    case "meeting-model-download":
      await downloadModel({ for: "meetings" });
      await loadSpeech();
      break;
    case "pill-reset":
      try {
        await sendJson("/api/pill/reset", "POST", {});
        showToast("The pill is back in its place");
      } catch (error) {
        showToast(error.message, "error");
      }
      break;
    case "side":
      if (root.dataset.side) delete root.dataset.side;
      else root.dataset.side = "open";
      break;
    case "reading-back":
      goBack();
      break;
    case "home-range":
    case "insight-range":
      await setRange(action, Number(target.dataset.value));
      break;
    case "write-up":
      await writeUp(target);
      break;
    case "private":
      await setPrivate(target);
      if (S.chat.key) await loadChat(); // who may answer its chat changed
      break;
    case "mtg-start":
      await meetingCommand("start", {});
      break;
    case "lp-copy":
      await copyLive(target.dataset.minutes ? { minutes: Number(target.dataset.minutes) } : {});
      break;
    case "lp-copy-line":
      await copyLive({ start: Number(target.dataset.start), end: Number(target.dataset.end) });
      break;
    case "note-start":
      await noteCommand("start");
      break;
    case "note-stop":
      await noteCommand("stop");
      break;
    case "mtg-stop":
      // Save the last keystrokes before the meeting stops, not 600 ms after.
      await saveMeetingNotes();
      await meetingCommand("stop", {}, "Meeting saved");
      break;
    case "mtg-ask":
      await meetingCommand("ask", { assistant: S.askWith, preset: target.dataset.preset, ...meetingId(target) });
      break;
    case "chat-ask":
      await askChat({ preset: target.dataset.preset });
      break;
    case "chat-cancel":
      await chatCommand("cancel");
      break;
    case "chat-consent": {
      const asked = S.chat.pendingConsent;
      if (asked) await askChat({ ...asked, consent: S.chat.consentFor });
      break;
    }
    case "chat-consent-cancel":
      S.chat.pendingConsent = null;
      updateChat();
      break;
    case "chat-clear":
      S.chat.confirmClear = true;
      updateChat();
      break;
    case "chat-clear-no":
      S.chat.confirmClear = false;
      updateChat();
      break;
    case "chat-clear-yes":
      await clearChat();
      break;
    case "chat-copy":
      await copyChat(Number(target.dataset.index));
      break;
    case "mtg-copy":
      await meetingCommand("copy", meetingId(target), "Transcript copied");
      break;
    case "ask-with":
      S.askWith = target.dataset.with;
      nodes.page.querySelectorAll('[data-action="ask-with"]').forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.with === S.askWith)));
      break;
    case "open-item":
      await openItem(Number(target.dataset.id));
      break;
    case "select":
      if ((event.metaKey || event.ctrlKey || event.shiftKey) && !narrow()) {
        selectMany(Number(target.dataset.id), event.shiftKey);
        break;
      }
      S.multi.clear();
      S.newFolder = null;
      S.titleEdit = null;
      S.send = null;
      S.sel = Number(target.dataset.id);
      S.anchor = S.sel;
      S.editing = false;
      S.reading = narrow();
      S.backTo = "";
      stopAudio();
      updateHistory();
      if (S.reading) {
        nodes.scroller.scrollTop = 0;
        renderHeader();
      }
      break;
    case "hist-more":
      await loadHistory({ append: true });
      updateHistory();
      break;
    case "copy":
      if (item) await copyItem(item);
      break;
    case "copy-notes":
      if (item) await copyItem(item, "notes");
      break;
    case "copy-shadow":
      if (item) await copyItem(item, "shadow");
      break;
    case "edit":
      S.editing = true;
      S.draft = null;
      updateHistory();
      region("detail")?.querySelector("textarea")?.focus();
      break;
    case "edit-cancel":
      S.editing = false;
      updateHistory();
      break;
    case "edit-save":
      if (item) await saveEdit(item);
      break;
    case "learn-add": {
      const pair = S.learned?.pairs[Number(target.dataset.index)];
      if (pair && (await updateReplacement(pair.heard, pair.written))) {
        S.learned.pairs = S.learned.pairs.filter((p) => p !== pair);
        showToast(`Added ${pair.written} to your dictionary`);
      }
      updateHistory();
      break;
    }
    case "compare-open":
      if (!item) break;
      S.compare = { id: item.id, model: null, busy: false };
      updateHistory();
      if (!S.models) {
        try {
          S.models = await getJson("/api/models");
        } catch (error) {
          S.compare.error = error.message;
          S.models = { current: "", installed: [] };
        }
        updateHistory();
      }
      break;
    case "voices-again":
      if (item) {
        try {
          await sendJson(`/api/transcripts/${item.id}/voices`, "POST", { again: true });
          item.metadata = { ...(item.metadata || {}), voices_status: "working" };
        } catch (error) {
          showToast(error.message, "error");
        }
        updateHistory();
      }
      break;
    case "compare-run":
      if (item && S.compare && !S.compare.busy) await runCompare(item);
      break;
    case "compare-close":
      S.compare = null;
      updateHistory();
      break;
    case "compare-use":
      if (item && S.compare?.model) {
        const model = S.compare.model;
        await withBusy(item, async () => {
          const response = await sendJson(`/api/transcripts/${item.id}/retry`, "POST", { model });
          replaceItem(response.item);
          S.compare = null;
          S.insights.clear();
          showToast(`Now using what ${model} heard`);
        });
      }
      break;
    case "app-learn-add":
    case "app-learn-dismiss":
      await answerAppLearned(Number(target.dataset.index), action === "app-learn-add");
      break;
    case "learn-dismiss":
      S.learned = null;
      updateHistory();
      break;
    case "discard":
    case "restore":
      S.deleting = null;
      if (item) await setStatus(item, action === "discard" ? "cancelled" : "saved");
      break;
    case "delete-ask":
      if (item) S.deleting = item.id;
      target.closest("details")?.removeAttribute("open");
      updateHistory();
      break;
    case "delete-cancel":
      S.deleting = null;
      updateHistory();
      break;
    case "delete-confirm":
      if (item && S.deleting === item.id) await deleteItem(item);
      break;
    case "retry":
      if (item) await retry(item);
      break;
    case "play":
      if (item) togglePlay(item);
      break;
    case "seek":
      if (item) seek(item, event, target);
      break;
    case "dict-remove":
      await updateReplacement(target.dataset.phrase, null);
      break;
    case "option":
      await setOption(target);
      break;
    case "calendar-option":
      await setCalendar(target.dataset.key, target.getAttribute("aria-checked") !== "true");
      break;
    case "calendar-allow":
      await allowCalendar();
      break;
    case "calendar-remove":
      await setCalendar("calendar_ics", ""); // the service deletes its copy too
      break;
    case "speech-confirm":
      if (S.speechPending) await saveSpeech(S.speechPending.key, S.speechPending.value, { download: true });
      break;
    case "speech-cancel":
      S.speechPending = null;
      updatePage();
      break;
    case "notes-provider-confirm":
      if (S.notesPending) await saveNotesProvider(S.notesPending);
      break;
    case "notes-provider-cancel":
      S.notesPending = null;
      updatePage();
      break;
    case "edit-provider-confirm":
      if (S.editPending) await saveEditProvider(S.editPending);
      break;
    case "edit-provider-cancel":
      S.editPending = null;
      updatePage();
      break;
    case "shadow-provider-confirm":
      if (S.shadowPending) await saveShadowProvider(S.shadowPending);
      break;
    case "shadow-provider-cancel":
      S.shadowPending = null;
      updatePage();
      break;
    case "tx-edit": {
      const saved = savedTransform(target.dataset.name);
      if (saved) S.tx = { name: saved.name, text: saved.instruction, key: saved.key || "", editing: saved.name };
      S.txState = "";
      updatePage();
      break;
    }
    case "tx-cancel":
      S.tx = { name: "", text: "", key: "", editing: "" };
      S.txState = "";
      updatePage();
      break;
    case "tx-remove":
      S.tx = { name: "", text: "", key: "", editing: "" };
      await saveTransform(target.dataset.name, null, "");
      break;
    case "tx-capture":
      await captureTransformKey(target);
      break;
    case "forget-person":
      await forgetPerson(target.dataset.name);
      break;
    case "voice-accept":
      if (item) await nameVoice(item, target.dataset.voice, target.dataset.name);
      break;
    case "live-voice-accept":
      await nameLiveVoice(target.dataset.voice, target.dataset.name, target.dataset.startedAt);
      break;
    case "snip-remove":
      await updateSnippet(target.dataset.trigger, null);
      break;
    case "send-open":
      if (item) openSend(item);
      break;
    case "send-close":
      S.send = null;
      updateHistory();
      break;
    case "send-part":
      if (S.send) {
        const part = target.dataset.part;
        S.send.parts = S.send.parts.includes(part) ? S.send.parts.filter((p) => p !== part) : SEND_PARTS.map(([key]) => key).filter((key) => key === part || S.send.parts.includes(key));
        await sendPreview();
      }
      break;
    case "send-go":
      if (item && S.send?.preview) await sendNow(item.id);
      break;
    case "send-retry":
      // Opens Send with what failed, showing what will go again before it goes.
      if (item) openSend(item, target.dataset.dest, String(target.dataset.parts || "").split(",").filter(Boolean));
      break;
    case "dest-new":
      S.dest = destDraft(null);
      updatePage();
      break;
    case "dest-edit":
      S.dest = destDraft(S.destinations.find((d) => d.id === target.dataset.id));
      updatePage();
      break;
    case "dest-cancel":
      S.dest = { ...destDraft(null), open: false };
      updatePage();
      break;
    case "dest-delete": {
      const name = S.destinations.find((d) => d.id === target.dataset.id)?.name || "it";
      await changeDestination({ action: "delete", id: target.dataset.id }, () => `Removed ${name}`);
      break;
    }
    case "multi-clear":
      S.multi.clear();
      S.newFolder = null;
      updateHistory();
      break;
    case "new-folder-cancel":
      S.newFolder = null;
      updateHistory();
      break;
    case "title-edit":
      if (item) S.titleEdit = { id: item.id, text: String(item.metadata?.title || "") };
      updateHistory();
      break;
    case "title-cancel":
      S.titleEdit = null;
      updateHistory();
      break;
    case "fold-new":
      S.fold = { open: true, editing: null, name: "", rule: "", error: "" };
      updatePage();
      break;
    case "fold-edit": {
      const folder = S.folders.find((f) => f.id === Number(target.dataset.id));
      if (folder) S.fold = { open: false, editing: folder.id, name: folder.name, rule: folder.rule || "", error: "" };
      updatePage();
      break;
    }
    case "fold-cancel":
      S.fold = { open: false, editing: null, name: "", rule: "", error: "" };
      updatePage();
      break;
    case "fold-delete": {
      const folder = S.folders.find((f) => f.id === Number(target.dataset.id));
      if (S.hist.filter === `folder:${target.dataset.id}`) S.hist.filter = "all";
      await changeFolder({ action: "delete", id: Number(target.dataset.id) }, (r) => `Deleted ${folder?.name || "the folder"}${r.moved ? `; its ${fmt(r.moved)} ${plural(r.moved, "item")} stay in History` : ""}`);
      break;
    }
    case "tpl-new":
      S.tpl = templateDraft(null);
      updatePage();
      break;
    case "tpl-edit":
      S.tpl = templateDraft(S.templates.find((t) => t.id === target.dataset.id));
      updatePage();
      break;
    case "tpl-cancel":
      S.tpl = { ...templateDraft(null), open: false };
      updatePage();
      break;
    case "tpl-duplicate":
      await changeTemplate({ action: "duplicate", id: target.dataset.id }, (made) => `Made ${made?.label || "a copy"}: change it below`);
      break;
    case "tpl-delete": {
      const label = templateLabel(target.dataset.id);
      await changeTemplate({ action: "delete", id: target.dataset.id }, () => `Deleted ${label}`);
      if (S.template === target.dataset.id) S.template = "general";
      break;
    }
    case "xform-edit":
      S.xform = { app: target.dataset.app, text: savedInstruction(target.dataset.app), editing: target.dataset.app };
      updatePage();
      break;
    case "xform-cancel":
      S.xform = { app: "", text: "", editing: "" };
      updatePage();
      break;
    case "xform-remove":
      await saveRewrite(target.dataset.app, null);
      break;
    case "edit-undo":
      if (item) await transformItem(item, "undo_edit");
      break;
    case "xform-undo":
    case "xform-retry":
      if (item) await transformItem(item, action === "xform-undo" ? "undo" : "retry");
      break;
    case "capture":
      await startCapture(target);
      break;
    case "save-key":
      await saveKey(target);
      break;
    default:
      break;
  }
}

const searchHistory = debounce(async () => {
  await loadHistory({ reset: true });
  updateHistory();
}, 220);

function onInput(event) {
  const kind = event.target.dataset.input;
  if (kind === "hist-query") {
    S.reading = false;
    S.hist.query = event.target.value.trim();
    searchHistory();
  } else if (kind === "mtg-notes") {
    typeMeetingNotes(event.target.value);
  } else if (kind === "ask-meetings") {
    S.askMtg.question = event.target.value;
  } else if (kind === "chat-q") {
    S.chat.draft = event.target.value;
  } else if (kind === "xform-text") {
    S.xform.text = event.target.value;
  } else if (kind === "tx-name") {
    S.tx.name = event.target.value;
  } else if (kind === "tx-text") {
    S.tx.text = event.target.value;
  } else if (kind === "tx-key") {
    S.tx.key = event.target.value;
  } else if (kind?.startsWith("dest-") && kind !== "dest-auto" && kind !== "dest-kind" && kind !== "dest-parent-kind") {
    const key = { "dest-name": "name", "dest-url": "url", "dest-token": "token", "dest-parent-id": "parent_id", "dest-title-property": "title_property" }[kind];
    if (key) S.dest[key] = event.target.value;
  } else if (kind === "fold-name" || kind === "fold-rule") {
    S.fold[kind.slice(5)] = event.target.value;
  } else if (kind === "new-folder-name") {
    if (S.newFolder) S.newFolder.name = event.target.value;
  } else if (kind === "title-text") {
    if (S.titleEdit) S.titleEdit.text = event.target.value;
  } else if (kind === "tpl-name" || kind === "tpl-instructions" || kind === "tpl-sections") {
    S.tpl[kind.slice(4)] = event.target.value;
  } else if (kind === "option-text") {
    S.optDraft[event.target.dataset.key] = event.target.value;
  } else if (kind === "dict-query") {
    S.dictQuery = event.target.value;
    updateDictionary();
  } else if (kind === "draft") {
    // Redraws (crossing the phone width, a failed save) rebuild the textarea from this.
    S.draft = { id: S.sel, text: event.target.value };
  }
}

function onChange(event) {
  if (event.target.dataset.input === "hist-filter") {
    setHistFilter(event.target.value);
    return;
  }
  if (event.target.dataset.input === "background") {
    setBackground(event.target);
    return;
  }
  if (event.target.dataset.input === "notes-provider") {
    chooseNotesProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "edit-provider") {
    chooseEditProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "shadow-provider") {
    chooseShadowProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "cleanup-level") {
    setCleanupLevel(event.target.value);
    return;
  }
  if (event.target.dataset.input === "calendar-source") {
    setCalendar("calendar_source", event.target.value);
    return;
  }
  if (event.target.dataset.input === "option") {
    const { key, number } = event.target.dataset;
    setValue(key, number === "true" ? Number(event.target.value) : event.target.value);
    return;
  }
  if (event.target.dataset.input === "option-text") {
    setValue(event.target.dataset.key, event.target.value.trim());
    return;
  }
  const speechKey = { "speech-language": "language", "speech-model": "model", "speech-microphone": "microphone", "meeting-model": "meeting_model" }[event.target.dataset.input];
  if (speechKey) {
    chooseSpeech(speechKey, event.target.value);
    return;
  }
  if (event.target.dataset.input === "voice-name") {
    const item = S.hist.items.find((candidate) => candidate.id === S.sel);
    if (item) nameVoice(item, event.target.dataset.voice, event.target.value);
    return;
  }
  if (event.target.dataset.input === "live-voice-name") {
    nameLiveVoice(event.target.dataset.voice, event.target.value, event.target.dataset.startedAt);
    return;
  }
  if (event.target.dataset.input === "style") {
    setStyle(event.target);
    return;
  }
  if (event.target.dataset.input === "send-dest" && S.send) {
    S.send.destination = event.target.value;
    sendPreview();
    return;
  }
  if (event.target.dataset.input === "dest-kind" || event.target.dataset.input === "dest-parent-kind") {
    S.dest[event.target.dataset.input === "dest-kind" ? "kind" : "parent_kind"] = event.target.value;
    S.dest.fields = {};
    updatePage();
    return;
  }
  if (event.target.dataset.input === "dest-auto") {
    const value = event.target.value;
    const name = S.destinations.find((d) => d.id === event.target.dataset.id)?.name || "It";
    changeDestination({ action: "auto", id: event.target.dataset.id, on: Boolean(value), parts: value ? value.split(",") : undefined }, () =>
      value ? `${name} gets ${value === "notes" ? "the notes" : "the notes and transcript"} after each write-up` : `${name} gets meetings only when you press Send`,
    );
    return;
  }
  if (event.target.dataset.input === "item-folder" && S.sel != null) {
    chooseFolder(event.target, [S.sel]);
    return;
  }
  if (event.target.dataset.input === "bulk-folder") {
    chooseFolder(event.target, [...S.multi]);
    return;
  }
  if (event.target.dataset.input === "xform-app") {
    S.xform.app = event.target.value;
    return;
  }
  if (event.target.dataset.input === "wu-template") {
    S.template = event.target.value;
    nodes.page.querySelectorAll('[data-input="wu-template"]').forEach((select) => {
      select.value = S.template;
    });
    return;
  }
  if (event.target.dataset.input === "preset" && event.target.value) {
    const input = nodes.page.querySelector('[data-input="binding"]');
    if (input) input.value = event.target.value;
  }
}

async function onSubmit(event) {
  if (event.target.closest('[data-form="ask-meetings"]')) {
    event.preventDefault();
    await askMeetings();
    return;
  }
  if (event.target.closest('[data-form="chat"]')) {
    event.preventDefault();
    await askChat({ question: S.chat.draft });
    return;
  }
  const voiceForm = event.target.closest('[data-form="voice"], [data-form="live-voice"]');
  if (voiceForm) {
    event.preventDefault();
    voiceForm.querySelector("input")?.blur(); // the change event saves it
    return;
  }
  const destForm = event.target.closest('[data-form="dest"]');
  if (destForm) {
    event.preventDefault();
    const data = new FormData(destForm);
    const body = { action: "save", kind: S.dest.kind, name: String(data.get("name") || "") };
    for (const key of ["url", "token", "parent_id", "title_property", "parent_kind"]) {
      const value = data.get(key);
      if (value !== null && value !== undefined) body[key] = String(value);
    }
    if (S.dest.editing) body.id = S.dest.editing;
    // Editing, a field left blank keeps what is saved (the page never has the secret).
    if (S.dest.editing && !body.parent_id) delete body.parent_id;
    await changeDestination(body, (made) => (S.dest.editing ? `Saved ${made.name}` : `Added ${made.name}: send a meeting there from its pane in History`));
    return;
  }
  const folderForm = event.target.closest('[data-form="folder"]');
  if (folderForm) {
    event.preventDefault();
    const data = new FormData(folderForm);
    const body = { name: String(data.get("name") || ""), rule: String(data.get("rule") || "") };
    if (S.fold.editing != null) {
      await changeFolder({ action: "update", id: S.fold.editing, ...body }, (r) => `Saved ${r.folder.name}`);
    } else {
      await changeFolder({ action: "create", ...body }, (r) => `Made ${r.folder.name}`);
    }
    return;
  }
  const newFolder = event.target.closest('[data-form="new-folder"]');
  if (newFolder) {
    event.preventDefault();
    const name = String(new FormData(newFolder).get("name") || "").trim();
    if (name) await makeFolder(name);
    return;
  }
  const titleForm = event.target.closest('[data-form="title"]');
  if (titleForm) {
    event.preventDefault();
    if (S.titleEdit) await saveTitle(S.titleEdit.id, String(new FormData(titleForm).get("title") || ""));
    return;
  }
  const tplForm = event.target.closest('[data-form="tpl"]');
  if (tplForm) {
    event.preventDefault();
    const data = new FormData(tplForm);
    const body = {
      action: "save",
      name: String(data.get("name") || ""),
      instructions: String(data.get("instructions") || ""),
      sections: String(data.get("sections") || "").split("\n"),
    };
    if (S.tpl.editing) body.id = S.tpl.editing;
    await changeTemplate(body, (made) => (S.tpl.editing ? `Saved ${made.label}` : `Added ${made.label}: choose it when you write up a meeting`));
    return;
  }
  const rewrite = event.target.closest('[data-form="xform"]');
  if (rewrite) {
    event.preventDefault();
    const data = new FormData(rewrite);
    const app = String(data.get("app") || "").trim();
    const instruction = String(data.get("instruction") || "").trim();
    if (app && instruction) await saveRewrite(app, instruction);
    return;
  }
  const tx = event.target.closest('[data-form="tx"]');
  if (tx) {
    event.preventDefault();
    const data = new FormData(tx);
    const name = String(data.get("name") || "").trim();
    const instruction = String(data.get("instruction") || "").trim();
    if (name && instruction) await saveTransform(name, instruction, String(data.get("key") || "").trim());
    return;
  }
  const calendarForm = event.target.closest('[data-form="calendar-ics"]');
  if (calendarForm) {
    event.preventDefault();
    const address = String(new FormData(calendarForm).get("address") || "").trim();
    if (address && (await setCalendar("calendar_ics", address))) calendarForm.reset();
    return;
  }
  const snip = event.target.closest('[data-form="snip"]');
  if (snip) {
    event.preventDefault();
    const data = new FormData(snip);
    const trigger = String(data.get("trigger") || "").trim();
    const expansion = String(data.get("expansion") || "").replace(/^\n+|\s+$/g, "");
    if (trigger && expansion && (await updateSnippet(trigger, expansion))) snip.reset();
    return;
  }
  const form = event.target.closest('[data-form="dict"]');
  if (!form) return;
  event.preventDefault();
  const data = new FormData(form);
  const replacement = String(data.get("replacement") || "").trim();
  // A word on its own is vocabulary: spelled this way when the transcript nearly has it.
  const phrase = String(data.get("phrase") || "").trim() || replacement;
  if (!replacement) return;
  if (await updateReplacement(phrase, replacement)) form.reset();
}

function onKey(event) {
  if (event.target.dataset.input !== "draft") return;
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    if (item) saveEdit(item);
  } else if (event.key === "Escape") {
    event.preventDefault();
    S.editing = false;
    updateHistory();
  }
}

/* ---------- actions ---------- */

async function openItem(id) {
  const shown = S.hist.filter === "all" && !S.hist.query && S.hist.loaded && !S.hist.stale;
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

async function transformItem(item, action) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/transform`, "POST", { action });
    replaceItem(response.item);
    S.insights.clear();
    showToast(action === "retry" ? "Rewritten again" : "Back as you said it");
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

/* ---------- audio ---------- */

function audioUrl(item) {
  return `/api/transcripts/${item.id}/audio`;
}

/* A recording is fetched with the dashboard's key like any other request and played from memory:
   an <audio> element can't send a header, and a key in its address would be one more place for
   it to leak (the service sends the whole file in either case). One recording at a time. */
async function fetchAudio(item) {
  const response = await fetch(audioUrl(item), { headers: keyHeaders() });
  if (!response.ok) await readResponse(response); // throws the service's reason
  return response.blob();
}

async function loadPlayer(item) {
  if (S.playerFor === item.id) return;
  const blob = await fetchAudio(item);
  if (S.playerFor === item.id) return; // a second click loaded it meanwhile
  if (S.playerUrl) URL.revokeObjectURL(S.playerUrl);
  S.playerUrl = URL.createObjectURL(blob);
  S.playerFor = item.id;
  nodes.player.src = S.playerUrl;
}

async function togglePlay(item) {
  if (S.playing === item.id) {
    nodes.player.pause();
    S.playing = null;
    paintPlayer();
    return;
  }
  S.playing = item.id;
  paintPlayer();
  try {
    await loadPlayer(item);
    if (S.playing === item.id) await nodes.player.play();
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    if (S.playing === item.id) S.playing = null;
    paintPlayer();
  }
}

async function seek(item, event, bar) {
  const rect = bar.getBoundingClientRect();
  const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  try {
    await loadPlayer(item);
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    return;
  }
  const apply = () => {
    if (Number.isFinite(nodes.player.duration)) nodes.player.currentTime = fraction * nodes.player.duration;
    paintProgress();
  };
  if (nodes.player.readyState >= 1) apply();
  else nodes.player.addEventListener("loadedmetadata", apply, { once: true });
}

function stopAudio() {
  if (S.playing !== null) nodes.player.pause();
  S.playing = null;
}

function paintPlayer() {
  const button = nodes.page.querySelector('.wave [data-action="play"]');
  if (!button) return;
  const playing = S.playing !== null && Number(button.closest(".wave").dataset.wave) === S.playing;
  button.innerHTML = svg(playing ? "pause" : "play");
  button.setAttribute("aria-label", playing ? "Pause" : "Play");
}

function paintProgress() {
  const wave = nodes.page.querySelector(".wave");
  if (!wave || !Number.isFinite(nodes.player.duration)) return;
  const fraction = nodes.player.currentTime / nodes.player.duration;
  const bars = wave.querySelectorAll(".w i");
  bars.forEach((bar, i) => bar.classList.toggle("p", i / bars.length < fraction));
  const time = wave.querySelector("[data-time]");
  if (time) time.textContent = `${fmtDur(nodes.player.currentTime)} of ${fmtDur(nodes.player.duration)}`;
}

async function loadPeaks(item) {
  if (!item.audio_path || S.peaks.has(item.id)) return;
  S.peaks.set(item.id, null);
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    const buffer = await (await fetchAudio(item)).arrayBuffer();
    const context = new Context();
    const audio = await context.decodeAudioData(buffer);
    context.close?.();
    const data = audio.getChannelData(0);
    const bins = 56;
    const size = Math.max(1, Math.floor(data.length / bins));
    const peaks = [];
    for (let b = 0; b < bins; b += 1) {
      let sum = 0;
      for (let i = b * size; i < Math.min(data.length, (b + 1) * size); i += 1) sum += data[i] * data[i];
      peaks.push(Math.sqrt(sum / size));
    }
    const top = Math.max(...peaks) || 1;
    S.peaks.set(item.id, peaks.map((v) => Math.min(1, v / top)));
  } catch {
    S.peaks.set(item.id, Array.from({ length: 56 }, () => 0.18));
  }
  const wave = nodes.page.querySelector(`.wave[data-wave="${item.id}"] .w`);
  if (wave) {
    wave.innerHTML = S.peaks
      .get(item.id)
      .map((v) => `<i style="height:${Math.max(8, Math.round(v * 100))}%"></i>`)
      .join("");
    paintProgress();
  }
}

/* ---------- building blocks ---------- */

function seg(action, options, current) {
  return `<span class="seg" role="group">${options
    .map(
      ([value, label]) =>
        `<button type="button" data-action="${action}" data-value="${value}" aria-pressed="${value === current}">${label}</button>`,
    )
    .join("")}</span>`;
}

function spark(values, from, to) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const n = values.length;
  const points = values.map(
    (v, i) => `${((i / (n - 1)) * 100).toFixed(2)},${(36 - ((v - lo) / (hi - lo || 1)) * 32).toFixed(2)}`,
  );
  return `<div class="spk"><svg viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><path d="M${points.join(" L")}" fill="none" stroke="var(--barNow)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg></div><div class="spkl"><span>${esc(from)}</span><b>${esc(to)}</b></div>`;
}

// A meeting's name: its calendar event's, else the call app's ("Zoom call"), else "Meeting".
function meetingTitle(item, fallback = "Meeting") {
  const title = (item?.metadata?.calendar?.title || item?.calendar?.title || "").trim();
  if (title) return title;
  const app = item?.app_name || item?.app; // a saved meeting, or the live one
  return app ? `${app} call` : fallback;
}

function appName(item) {
  const title = String(item.metadata?.title || item.metadata?.calendar?.title || "").trim();
  if (item.mode === "note") return title || "Voice note";
  if (item.mode === "meeting") return title || (item.app_name ? `${item.app_name} call` : "Meeting");
  if (item.mode === "command") return item.app_name ? `Command in ${appLabel(item.app_name)}` : "Command";
  return appLabel(item.app_name) || "Dictation";
}

/* Talkies' own windows report their app id (dev.talkies.Window) as the window class. */
function appLabel(name) {
  return name && name.startsWith("dev.talkies") ? "Talkies" : name;
}

function caps(binding, literal = false) {
  const parts = Array.isArray(binding) ? binding : String(binding || "").split("+").filter(Boolean);
  return parts.map((part) => `<kbd>${esc(literal ? part : keyLabel(part))}</kbd>`).join("");
}

/* Word-level diff of what was heard against what was written; highlights the changed words.
   pairs holds the replaced words (for the dictionary); changed is true for any difference,
   additions and removals alone included. With removed, left-out words show struck through. */
function wordDiff(raw, text, { removed: showRemoved = false } = {}) {
  const a = raw.split(/\s+/).filter(Boolean);
  const b = text.split(/\s+/).filter(Boolean);
  if (!a.length || !b.length || a.length * b.length > 200000) return null;
  const norm = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const n = a.length;
  const m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = norm(a[i]) === norm(b[j]) ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out = [];
  const pairs = [];
  let changed = false;
  let removed = [];
  let added = [];
  const flush = () => {
    if (added.length || removed.length) changed = true;
    if (showRemoved && removed.length) out.push(`<del class="fix">${esc(removed.join(" "))}</del>`);
    if (added.length) out.push(`<mark class="fix">${esc(added.join(" "))}</mark>`);
    if (added.length && removed.length) pairs.push([added.join(" "), removed.join(" ")]);
    removed = [];
    added = [];
  };
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && norm(a[i]) === norm(b[j])) {
      flush();
      out.push(esc(b[j]));
      i += 1;
      j += 1;
    } else if (j < m && (i >= n || dp[i][j + 1] >= dp[i + 1][j])) {
      added.push(b[j]);
      j += 1;
    } else {
      removed.push(a[i]);
      i += 1;
    }
  }
  flush();
  return { html: out.join(" "), pairs, changed };
}

/* ---------- keys ---------- */

const MAC_KEYS = {
  Fn: "fn", Control_L: "⌃ control", Control_R: "right ⌃", Alt_L: "⌥ option", Alt_R: "right ⌥",
  Super_L: "⌘ command", Super_R: "right ⌘", Shift_L: "⇧ shift", Shift_R: "right ⇧",
  Caps_Lock: "⇪ caps lock", Escape: "esc", space: "space", Hyper_L: "hyper",
  Control: "⌃", Alt: "⌥", Shift: "⇧", Super: "⌘",
};
const LINUX_KEYS = {
  Control_L: "Ctrl", Control_R: "Right Ctrl", Alt_L: "Alt", Alt_R: "Right Alt", Super_L: "Super",
  Super_R: "Right Super", Shift_L: "Shift", Shift_R: "Right Shift", Caps_Lock: "Caps Lock",
  Hyper_L: "Hyper", Escape: "Esc", space: "Space",
  Control: "Ctrl", Alt: "Alt", Shift: "Shift", Super: "Super",
};

function keyLabel(part) {
  const table = mac() ? MAC_KEYS : LINUX_KEYS;
  if (/^[a-z]$/.test(part)) return part.toUpperCase(); // as on the keycap
  return table[part] || part.replace(/^XF86/, "").replace(/_/g, " ");
}

/* The Copilot key on Linux laptops arrives as Super + Shift + a spare XF86 keysym (most
   often XF86TouchpadOff, sometimes F23); it is one key, so it is named as one. */
const COPILOT_PARTS = new Set(["XF86TouchpadOff", "F23", "XF86Copilot", "XF86Assistant"]);

function describeBinding(binding) {
  const parts = String(binding || "").split("+").filter(Boolean);
  const last = parts[parts.length - 1];
  const rest = parts.slice(0, -1).map((part) => part.replace(/_[LR]$/, ""));
  if (COPILOT_PARTS.has(last) && rest.every((part) => part === "Super" || part === "Shift")) {
    return "the Copilot key";
  }
  return parts.map(keyLabel).join(" + ");
}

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

/* ---------- formatting ---------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function fmt(n) {
  return Number(n || 0).toLocaleString();
}

function fmtPct(v) {
  return `${Number(v).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
}

function plural(n, word) {
  return Number(n) === 1 ? word : `${word}s`;
}

function fmtMin(minutes) {
  const m = Math.round(Number(minutes) || 0);
  if (m >= 60) return `${Math.floor(m / 60)} h ${m % 60} min`;
  return `${m} min`;
}

function fmtDur(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function compact(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

function tidyPath(path) {
  return path.replace(/^\/(Users|home)\/[^/]+/, "~");
}

function parseDay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function shortDay(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { weekday: "narrow" });
}

function dayMonth(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function longDate(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { day: "numeric", month: "long" });
}

function dayLabel(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Earlier";
  const start = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(new Date()) - start(date)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return date.toLocaleDateString(undefined, { weekday: "long" });
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }) });
}

function timeLabel(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

// "Today at 21:12", "Yesterday at 16:29", "Monday at 9:02": the reading pane's time.
function whenLong(value) {
  const time = timeLabel(value);
  return time ? `${dayLabel(value)} at ${time}` : dayLabel(value);
}

// A row's time column outside History's day groups: the time today, else the day.
function shortWhen(value) {
  const label = dayLabel(value);
  if (label === "Today") return timeLabel(value);
  if (label === "Yesterday") return label;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return label;
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

// Lengths in the reading pane: "7 s", "2 min 4 s", "1 h 12 min".
function fmtSeconds(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

// A model's short name for the pane: "parakeet-tdt-0.6b-v3" reads as "Parakeet v3".
function modelName(model) {
  const value = String(model || "");
  if (/^qwen3-asr/i.test(value)) return "Qwen3-ASR";
  if (/^parakeet/i.test(value)) {
    const version = value.match(/-v(\d+)$/i);
    return version ? `Parakeet v${version[1]}` : "Parakeet";
  }
  if (/whisper|small|medium|large|base|tiny/i.test(value)) return `Whisper ${value.replace(/^whisper:/i, "")}`;
  return value;
}

function debounce(callback, delay) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => callback(...args), delay);
  };
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

/* ---------- boot (last, so every table above is initialised) ---------- */

function boot() {
  nodes.menuButton.innerHTML = svg("menu");
  nodes.menuButton.addEventListener("click", () => go("settings"));
  nodes.nav.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page]");
    if (button) go(button.dataset.page);
  });
  for (const bar of [nodes.tools, nodes.toolbarLeft]) {
    bar.addEventListener("click", onClick);
    bar.addEventListener("input", onInput);
    bar.addEventListener("change", onChange);
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && root.dataset.side) delete root.dataset.side;
  });
  // Crossing the phone width changes History between the split and the list with its pages.
  phone?.addEventListener?.("change", () => {
    if (S.page !== "history") return;
    if (!narrow()) S.reading = false;
    updateHistory();
    renderHeader();
  });
  nodes.page.addEventListener("click", onClick);
  nodes.page.addEventListener("input", onInput);
  nodes.page.addEventListener("submit", onSubmit);
  nodes.page.addEventListener("keydown", onKey);
  nodes.page.addEventListener("change", onChange);
  nodes.banner.addEventListener("click", onClick);
  window.addEventListener("hashchange", () => {
    if (takeKey()) {
      // A new key: everything the old one was refused is asked for again. A refusal still
      // marks History loaded (showing it) and the notes model as none, so those are forgotten.
      forgetLoaded();
      route();
      refreshAll();
      return;
    }
    route();
  });
  nodes.player.addEventListener("timeupdate", paintProgress);
  nodes.player.addEventListener("ended", () => {
    S.playing = null;
    paintPlayer();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) poll();
  });

  renderNav();
  route();
  refreshAll();
  window.setInterval(() => {
    if (!document.hidden) poll();
  }, POLL_MS);
  window.setInterval(() => {
    if (!document.hidden && S.page === "notes") paintNoteClock();
  }, 1000);
  // The speech model's progress bar moves every second, not every four.
  window.setInterval(() => {
    const state = S.service?.model_download?.state;
    if (!document.hidden && (state === "downloading" || state === "loading")) loadHealth();
  }, DOWNLOAD_POLL_MS);
  // The Meeting page (and the live panel) follows the live transcript more closely than the
  // rest of the window.
  window.setInterval(async () => {
    if (document.hidden || (S.page !== "meetings" && S.page !== "live") || S.offline) return;
    await loadLive();
    if (S.page === "meetings" || S.page === "live") updatePage();
  }, LIVE_POLL_MS);
}

boot();
