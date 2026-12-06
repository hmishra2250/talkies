"use strict";

/* Talkies window. Spec: docs/design-system/index.html. Every number on these pages is computed
   by the local service from this device's history (/api/insights); nothing is sent anywhere. */

const POLL_MS = 4000;
const LIVE_POLL_MS = 1500;
const TYPING_WPM = 40;

const nodes = {
  nav: document.querySelector("#nav"),
  sideFoot: document.querySelector("#sideFoot"),
  menuButton: document.querySelector("#menuButton"),
  pageTitle: document.querySelector("#pageTitle"),
  localBadge: document.querySelector("#localBadge"),
  banner: document.querySelector("#banner"),
  scroller: document.querySelector("#scroller"),
  page: document.querySelector("#page"),
  toast: document.querySelector("#toast"),
  player: document.querySelector("#player"),
};

/* ---------- icons (16 pt grid, from the design system) ---------- */

const IC = {
  mic: '<rect x="5.5" y="1.5" width="5" height="8" rx="2.5" fill="currentColor"/><path d="M3 7.5a5 5 0 0 0 10 0M8 12.5v2.5" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round"/>',
  check: '<path d="m3.5 8.4 3 3 6-6.5" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
  warn: '<path d="M8 1.8 15 14H1z" fill="currentColor"/><path d="M8 6v3.6M8 11.6v.2" stroke="var(--wb)" stroke-width="1.7" stroke-linecap="round"/>',
  home: '<path d="M8 1.6 1.5 7.2V14.5h4.6v-4.3h3.8v4.3h4.6V7.2z" fill="currentColor"/>',
  clock: '<circle cx="8" cy="8" r="6.3" stroke="currentColor" stroke-width="1.6" fill="none"/><path d="M8 4.3V8l2.6 1.7" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round"/>',
  book: '<path d="M2.5 2.5h4A1.5 1.5 0 0 1 8 4v10a1.5 1.5 0 0 0-1.5-1.5h-4zM13.5 2.5h-4A1.5 1.5 0 0 0 8 4v10a1.5 1.5 0 0 1 1.5-1.5h4z" stroke="currentColor" stroke-width="1.5" fill="none" stroke-linejoin="round"/>',
  kbd: '<rect x="1" y="3.5" width="14" height="9" rx="2" stroke="currentColor" stroke-width="1.5" fill="none"/><path d="M4 6.6h1m2.5 0h1m2.5 0h1M5 9.6h6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  note: '<path d="M3 1.8h6.5L13 5.3v8.9H3z" stroke="currentColor" stroke-width="1.5" fill="none" stroke-linejoin="round"/><path d="M6 8.5v2.5M8 7v5.5M10 8.8v1.6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  search: '<circle cx="7" cy="7" r="4.6" stroke="currentColor" stroke-width="1.8" fill="none"/><path d="m10.4 10.4 3.8 3.8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
  menu: '<path d="M2.5 4h11M2.5 8h11M2.5 12h11" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
  chart: '<path d="M2 14.2h12" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><rect x="3" y="8" width="2.4" height="5" rx="1" fill="currentColor"/><rect x="6.8" y="3.5" width="2.4" height="9.5" rx="1" fill="currentColor"/><rect x="10.6" y="6" width="2.4" height="7" rx="1" fill="currentColor"/>',
  play: '<path d="M5 3.2v9.6L12.6 8z" fill="currentColor"/>',
  pause: '<path d="M4.5 3h2.6v10H4.5zM8.9 3h2.6v10H8.9z" fill="currentColor"/>',
  gear: '<circle cx="8" cy="8" r="2.4" stroke="currentColor" stroke-width="1.6" fill="none"/><path d="M8 1.2v2.3m0 9v2.3M1.2 8h2.3m9 0h2.3M3.2 3.2l1.6 1.6m6.4 6.4 1.6 1.6m0-9.6-1.6 1.6M4.8 11.2l-1.6 1.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>',
  x: '<path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
  people: '<circle cx="5.5" cy="5" r="2.4" fill="currentColor"/><circle cx="11.2" cy="5.6" r="2" fill="currentColor" opacity=".7"/><path d="M1 13.8a4.5 4.5 0 0 1 9 0z" fill="currentColor"/><path d="M9.6 10a4 4 0 0 1 5.4 3.8h-4.2" fill="currentColor" opacity=".7"/>',
  copy: '<rect x="5" y="5" width="9" height="9" rx="2" stroke="currentColor" stroke-width="1.5" fill="none"/><path d="M11 3V2.8A1.8 1.8 0 0 0 9.2 1H3.8A1.8 1.8 0 0 0 2 2.8v5.4A1.8 1.8 0 0 0 3.8 10H4" stroke="currentColor" stroke-width="1.5" fill="none"/>',
};

function svg(name, style = "") {
  return `<svg viewBox="0 0 16 16" aria-hidden="true"${style ? ` style="${style}"` : ""}>${IC[name] || ""}</svg>`;
}

/* ---------- platform ---------- */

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
if (params.has("vibrancy")) root.dataset.vibrancy = params.get("vibrancy") || "1";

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
  key === "settings" && !mac() ? "Preferences" : NAV.find((n) => n[0] === key)?.[1] || "Talkies";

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
  hist: { items: [], filter: "all", query: "", hasMore: false, next: null, loaded: false, stale: false, error: "" },
  sel: null,
  editing: false,
  learned: null, // dictionary suggestions from the last edit: { id, pairs }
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
  askWith: "claude",
  notesModel: undefined, // the local model that writes up meetings: null when none is running
  templates: [],
  template: "general",
  writing: [],
  mtgShape: "",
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
  S.page = NAV.some((n) => n[0] === key) ? key : "home";
  S.editing = false;
  renderNav();
  nodes.pageTitle.textContent = pageLabel(S.page);
  document.title = S.page === "home" ? "Talkies" : `${pageLabel(S.page)} · Talkies`;
  nodes.scroller.scrollTop = 0;
  mountPage();
  load(S.page);
}

async function refreshAll() {
  await loadHealth();
  await Promise.all([loadStats(), loadSettings(), loadHotkey()]);
  load(S.page);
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
      await Promise.all([loadNotesModel(), stale ? loadHistory({ reset: true }) : null]);
    } else if (page === "notes") {
      if (!S.notes || fresh) await loadNotes();
    } else if (page === "meetings") {
      await Promise.all([loadLive(), loadNotesModel(), !S.meetings || fresh ? loadMeetings() : null]);
    } else if (page === "dictionary") {
      if (fresh) await loadSettings();
    }
  } catch (error) {
    if (!S.offline) showToast(error.message, "error");
  }
  if (S.page === page) updatePage();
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
  const sig = JSON.stringify([S.offline, S.service?.state, S.service?.busy, S.service?.permissions]);
  if (sig !== S.serviceSig) {
    S.serviceSig = sig;
    if (S.page === "home" || S.page === "settings") updatePage();
  }
}

// Work that lives only in this page and a reload would lose: a transcript being corrected,
// notes not yet saved, or a form filled in and not yet added (a snippet's expansion with the
// focus already on its button). Also asked by the native window before it quits.
function hasUnsavedWork() {
  if (S.editing || notesDraft) return true;
  const fields = nodes.page.querySelectorAll("form[data-form] input, form[data-form] textarea");
  return [...fields].some((field) => field.value !== field.defaultValue);
}

async function loadStats() {
  try {
    const response = await getJson("/api/stats");
    S.stats = response.stats || {};
    S.count = Number(S.stats.count || 0);
    renderNav();
  } catch {
    /* the health check reports the outage */
  }
}

async function loadSettings() {
  try {
    const response = await getJson("/api/settings");
    S.settings = response.settings || {};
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
  if (S.insights.has(days)) return S.insights.get(days);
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
  if (["dictation", "note", "meeting"].includes(S.hist.filter)) query.set("mode", S.hist.filter);
  if (S.hist.filter === "failed") query.set("status", "failed");
  return query;
}

async function loadHistory({ reset = false, append = false } = {}) {
  const query = historyQuery(append && S.hist.next ? { before_id: String(S.hist.next) } : {});
  try {
    const response = await getJson(`/api/history?${query}`);
    const items = response.items || [];
    S.hist.items = append ? [...S.hist.items, ...items] : items;
    S.hist.hasMore = Boolean(response.has_more);
    S.hist.next = response.next_before_id;
    S.hist.error = "";
  } catch (error) {
    S.hist.error = error.message;
    if (reset) S.hist.items = [];
  }
  S.hist.loaded = true;
  if (!S.hist.items.some((item) => item.id === S.sel)) {
    S.sel = S.hist.items[0]?.id ?? null;
    S.editing = false;
  }
}

async function loadLive() {
  try {
    S.live = await getJson("/api/live");
  } catch {
    S.live = null;
  }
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

function nativeSync() {
  const handler = window.webkit?.messageHandlers?.talkies;
  if (!nativeShell || !handler) return;
  const counts = {};
  if (S.count) counts.history = String(S.count);
  if (S.settings?.replacements?.length) counts.dictionary = String(S.settings.replacements.length);
  try {
    handler.postMessage({ page: S.page, counts, status: S.status || {} });
  } catch {
    /* the window is closing */
  }
}

function renderNav() {
  const counts = {
    history: S.count ? fmt(S.count) : "",
    dictionary: S.settings?.replacements?.length ? fmt(S.settings.replacements.length) : "",
  };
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

function talkKey() {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  return describeBinding(binding);
}

function renderStatus() {
  const service = S.service || {};
  let state = "ready";
  let title = "Ready";
  let detail = `Hold ${talkKey()} to talk`;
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
  } else if (service.model) {
    detail = `${detail} · ${service.model}`;
  }
  S.status = { state, title, detail };
  nativeSync();
  nodes.sideFoot.dataset.state = state;
  nodes.sideFoot.innerHTML = `<span class="dot"></span><span><b>${esc(title)}</b>${esc(detail)}</span>`;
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
    } <code>talkies restart</code>.</span><button type="button" class="btn sm pri" data-action="reconnect">Try Again</button>`;
  } else if (missing.length) {
    const names = missing.map(([key]) => PERMISSION_LABELS[key]?.[0] || key).join(" and ");
    html = `<span>Talkies needs ${esc(names)} to hear the talk key and paste.</span><a class="btn sm pri" href="x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility">Open Settings</a>`;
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
  if (S.page === "history") {
    nodes.page.innerHTML = `
      <div class="tb">
        <label class="search">${svg("search")}<span class="sr-only">Search</span><input type="search" data-input="hist-query" placeholder="Search what you said" autocomplete="off" spellcheck="false" value="${esc(S.hist.query)}"></label>
        <span class="acts" data-region="chips"></span>
      </div>
      <div class="hist2"><div data-region="list"></div><div data-region="detail"></div></div>`;
  } else if (S.page === "dictionary") {
    nodes.page.innerHTML = `
      <div class="pg-top"><div><div class="t1">Dictionary</div><div class="cap" data-region="dict-cap"></div></div></div>
      <form class="form" data-form="dict">
        <label>When it hears<input class="field" name="phrase" maxlength="100" placeholder="optional: cube control" autocomplete="off" spellcheck="false"></label>
        <label>Write<input class="field" name="replacement" maxlength="200" required placeholder="kubectl" autocomplete="off" spellcheck="false"></label>
        <button type="submit" class="btn pri" style="height:36px">Add Word</button>
      </form>
      <p class="form-state" data-region="dict-state" role="status"></p>
      <div class="tb"><label class="search">${svg("search")}<span class="sr-only">Search</span><input type="search" data-input="dict-query" placeholder="Search dictionary" autocomplete="off" spellcheck="false" value="${esc(S.dictQuery)}"></label></div>
      <div data-region="dict" style="margin-top:10px"></div>
      <p class="foot">${
        mac()
          ? "Coming from Wispr Flow? Run <code>talkies import-wispr</code> in Terminal to bring your dictionary over. "
          : ""
      }Fixing a transcript in History teaches you which words to add here.</p>
      <div class="grp-l">Snippets</div>
      <p class="cap">Say a phrase, and Talkies writes your saved text in its place: a link, an address, a sign-off.</p>
      <form class="form snip" data-form="snip">
        <label>When you say<input class="field" name="trigger" maxlength="60" required placeholder="my calendar link" autocomplete="off" spellcheck="false"></label>
        <label>Write<textarea class="field" name="expansion" maxlength="4000" required rows="1" placeholder="https://cal.com/you" spellcheck="false"></textarea></label>
        <button type="submit" class="btn pri" style="height:36px">Add Snippet</button>
      </form>
      <p class="form-state" data-region="snip-state" role="status"></p>
      <div data-region="snips"></div>`;
  } else if (S.page === "shortcuts") {
    nodes.page.innerHTML = `<div data-region="keys"></div><div data-region="talk-key"></div>`;
  } else if (S.page === "meetings") {
    mountMeetings();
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
}

function region(name) {
  return nodes.page.querySelector(`[data-region="${name}"]`);
}

/* Home: is this worth it? */

function homePage() {
  const data = S.insights.get(S.homeDays);
  if (!data) return `<div class="empty">Loading…</div>`;
  if (!data.first_day) return firstRunPage();
  const words = data.words;
  const wpm = data.wpm;
  // Only gains are called out: a slower week is not a loss to be reported (calm technology).
  const delta = wpm && data.previous_wpm ? wpm - data.previous_wpm : 0;
  const daily = data.daily.slice(-14);
  const range = S.homeDays === 7 ? "Last 7 days" : "Last 30 days";
  const today = new Date();
  return `
    <div class="pg-top">
      <div><div class="cap">${esc(today.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }))} · ${range.toLowerCase()}</div>
      <div class="t1">${fmt(words)} ${plural(words, "word")}, ${fmtMin(data.saved_minutes)} saved</div></div>
      ${seg("home-range", [[7, "Week"], [30, "Month"]], S.homeDays)}
    </div>
    <div class="kpis">
      ${kpi(wpm ? `${wpm} wpm` : "–", "Speaking pace", delta > 0 ? `+${delta}` : "")}
      ${kpi(wpm ? `${(wpm / TYPING_WPM).toFixed(1)}×` : "–", "Faster than typing")}
      ${kpi(fmt(data.dictations), plural(data.dictations, "Dictation"))}
      ${kpi(fmt(S.settings?.replacements?.length || 0), "Dictionary words")}
    </div>
    <div class="panel"><h2>Words per day <span class="cap">Last 14 days · this week solid</span></h2>
      ${vbars(daily.map((d) => d.words), (i) => shortDay(daily[i].date), 7, 13)}</div>
    <div class="two">
      ${setupPanel()}
      <div class="panel"><h2>Recent <button type="button" class="link" data-page-link="history">All history ›</button></h2>
        ${
          S.recent.length
            ? `<div class="rows">${S.recent.slice(0, 3).map((item) => histRow(item, { link: true })).join("")}</div>`
            : '<div class="empty">Nothing yet.</div>'
        }</div>
    </div>`;
}

function firstRunPage() {
  const live = S.service?.state === "recording";
  const key = talkKey();
  return `
    <div class="t1">Welcome to Talkies</div>
    <div class="cap">Speech becomes text on ${where()}. No account, no uploads.</div>
    <div class="panel try" style="margin-top:18px">
      <span class="keycap${live ? " lit" : ""}">${esc(key)}</span>
      <b>${live ? "Listening… let go to paste" : `Hold ${esc(key)}, say something, then let go`}</b>
      <p>Click into any text field first. What you say is pasted at the cursor, and every dictation shows up here with your stats.</p>
    </div>
    ${setupPanel()}`;
}

function setupPanel() {
  const service = S.service || {};
  const steps = [];
  if (service.permissions) {
    const ok = Object.values(service.permissions).every(Boolean);
    steps.push(["Allow Accessibility and Input Monitoring", ok, "settings"]);
  }
  steps.push(["Choose a talk key", Boolean(S.hotkey?.binding || service.hold_key), "shortcuts"]);
  steps.push(["Try your first dictation", Boolean(S.count), null]);
  steps.push(["Add a word Talkies gets wrong", Boolean(S.settings?.replacements?.length), "dictionary"]);
  const done = steps.filter((step) => step[1]).length;
  if (done === steps.length) return "";
  return `<div class="panel todo"><h2>Finish setting up <span class="cap">${done} of ${steps.length}</span></h2>
    <div class="prog"><i style="width:${(done / steps.length) * 100}%"></i></div>
    <div class="rows">${steps
      .map(
        ([text, ok, page]) =>
          `<div class="r"><span class="tick${ok ? " done" : ""}">${ok ? svg("check") : ""}</span><span class="tx">${esc(text)}</span>${
            !ok && page ? `<button type="button" class="link" data-page-link="${page}">Do it ›</button>` : ""
          }</div>`,
      )
      .join("")}</div></div>`;
}

/* Insights: for the curious */

function insightsPage() {
  const data = S.insights.get(S.insightDays);
  if (!data) return `<div class="empty">Loading…</div>`;
  const title =
    S.insightDays === 7 ? "this week" : S.insightDays === 30 ? "this month" : "since you started";
  const span = `${longDate(data.since)} – ${longDate(data.until)}`;
  const daily = data.daily;
  const pace = data.weekly.map((w) => w.wpm).filter((v) => v);
  const fixes = data.weekly.map((w) => w.fixed_pct).filter((v) => v !== null && v !== undefined);
  const apps = data.apps;
  const maxApp = Math.max(1, ...apps.map((a) => a.words));
  const maxHour = Math.max(1, ...data.hours.flat());
  const lastFix = fixes.length ? fixes[fixes.length - 1] : null;
  return `
    <div class="pg-top">
      <div><div class="cap">${esc(span)}</div><div class="t1">${fmt(data.words)} ${plural(data.words, "word")} ${title}</div></div>
      ${seg("insight-range", [[7, "Week"], [30, "Month"], [0, "All time"]], S.insightDays)}
    </div>
    <div class="kpis">
      ${kpi(fmtMin(data.saved_minutes), "Time saved")}
      ${kpi(data.wpm ? `${data.wpm} wpm` : "–", "Average pace")}
      ${kpi(fmt(data.dictations), plural(data.dictations, "Dictation"))}
      ${streakKpi(data.streak)}
      ${kpi(lastFix === null ? "–" : `${fmtPct(lastFix)}`, "Dictations you fixed", fixes.length > 1 ? `was ${fmtPct(fixes[0])}` : "")}
    </div>
    <div class="panel"><h2>Words per day <span class="cap">Last 30 days</span></h2>
      ${vbars(daily.map((d) => d.words), (i) => (parseDay(daily[i].date).getDay() === 1 ? dayMonth(daily[i].date) : ""), 0, daily.length - 1)}</div>
    <div class="two">
      <div class="panel"><h2>Speaking pace <span class="cap">${pace.length} ${plural(pace.length, "week")}</span></h2>
        ${pace.length > 1 ? spark(pace, `${pace[0]} wpm`, `${pace[pace.length - 1]} wpm`) : '<div class="empty">Shows up after two weeks of dictation.</div>'}</div>
      <div class="panel"><h2>Fixes needed <span class="cap">share of dictations you edited</span></h2>
        ${fixes.length > 1 ? spark(fixes, `${fmtPct(fixes[0])} then`, `${fmtPct(fixes[fixes.length - 1])} now`) : '<div class="empty">Shows up after two weeks of dictation.</div>'}</div>
    </div>
    <div class="two">
      <div class="panel hrows"><h2>Where you dictate</h2>
        ${
          apps.length
            ? apps
                .map(
                  (a) =>
                    `<div class="r"><span title="${esc(a.name)}">${esc(a.name)}</span><span><span class="bar" style="display:block;width:${(a.words / maxApp) * 100}%"></span></span><span class="v">${fmt(a.words)}</span></div>`,
                )
                .join("")
            : '<div class="empty">No dictations in this range.</div>'
        }</div>
      <div class="panel"><h2>When you talk <span class="cap">2-hour blocks</span></h2>
        <div class="hgrid">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
          .map(
            (day, di) =>
              `<span>${day}</span>${data.hours[di]
                .map((v, hi) => {
                  const pct = v ? Math.round((v / maxHour) * 86) + 10 : 4;
                  return `<i title="${day} ${hi * 2}:00–${hi * 2 + 2}:00 · ${fmt(v)} ${plural(v, "word")}" style="background:color-mix(in srgb,var(--wa) ${pct}%,var(--wc))"></i>`;
                })
                .join("")}`,
          )
          .join("")}<span></span>${Array.from({ length: 12 }, (_, i) => `<span>${i % 2 ? "" : i * 2}</span>`).join("")}</div></div>
    </div>
    <p class="foot">Calculated on ${where()} from your history. Time saved compares speaking with typing at ${data.typing_wpm || TYPING_WPM} wpm.</p>`;
}

/* History: fix and reuse */

function updateHistory() {
  const chips = region("chips");
  const list = region("list");
  const detail = region("detail");
  if (!chips) return;
  const byStatus = S.stats?.by_status || {};
  chips.innerHTML = [
    ["all", "All"],
    ["dictation", "Dictations"],
    ["note", "Voice notes"],
    ["meeting", "Meetings"],
    ["failed", "Didn’t catch", byStatus.failed],
  ]
    .map(
      ([key, label, n]) =>
        `<button type="button" class="chip" data-action="hist-filter" data-filter="${key}" aria-pressed="${S.hist.filter === key}">${label}${
          n ? ` <span class="n">${n}</span>` : ""
        }</button>`,
    )
    .join("");
  if (!S.hist.loaded) {
    list.innerHTML = '<div class="empty">Loading…</div>';
    detail.innerHTML = "";
    return;
  }
  if (S.hist.error) {
    list.innerHTML = `<div class="empty">Couldn’t load history: ${esc(S.hist.error)}</div>`;
    detail.innerHTML = "";
    return;
  }
  if (!S.hist.items.length) {
    list.innerHTML = `<div class="empty" style="margin-top:16px">${
      S.hist.query || S.hist.filter !== "all"
        ? "Nothing matches."
        : `Nothing yet. Hold ${esc(talkKey())} and speak, and your words land here.`
    }</div>`;
    detail.innerHTML = "";
    return;
  }
  const groups = [];
  for (const item of S.hist.items) {
    const label = dayLabel(item.created_at);
    if (!groups.length || groups[groups.length - 1][0] !== label) groups.push([label, []]);
    groups[groups.length - 1][1].push(item);
  }
  list.innerHTML =
    groups
      .map(
        ([label, items]) =>
          `<div class="grp-l">${esc(label)}</div><div class="rows" role="listbox" aria-label="${esc(label)}">${items
            .map((item) => histRow(item, { selectable: true }))
            .join("")}</div>`,
      )
      .join("") +
    (S.hist.hasMore
      ? '<div class="rows" style="margin-top:12px"><button type="button" class="r more-row" data-action="hist-more">Show older</button></div>'
      : "");
  const item = S.hist.items.find((candidate) => candidate.id === S.sel);
  detail.innerHTML = item ? detailCard(item) : "";
  if (item?.metadata?.voices_status === "working") watchVoices(item.id);
  if (item) loadPeaks(item);
}

function histRow(item, { selectable = false, link = false } = {}) {
  const failed = item.status === "failed";
  const text = failed ? "Didn’t catch that" : compact(item.text) || "No speech";
  const app = appName(item);
  const bits = [timeLabel(item.created_at), app];
  if (!selectable && dayLabel(item.created_at) !== "Today") bits.unshift(dayLabel(item.created_at));
  bits.push(failed ? "audio kept" : `${fmt(item.words)} ${plural(item.words, "word")}`);
  if (item.status === "cancelled") bits.push("cancelled");
  const attrs = selectable
    ? `data-action="select" data-id="${item.id}" role="option" aria-selected="${item.id === S.sel}"`
    : `data-action="open-item" data-id="${item.id}"`;
  return `<button type="button" class="r${failed || item.status === "cancelled" ? " dim" : ""}" ${attrs}>${tile(item)}<span class="tx"><q>${esc(text)}</q><small>${esc(bits.join(" · "))}</small></span></button>`;
}

function detailCard(item) {
  const failed = item.status === "failed";
  const head = `<div class="cap">${esc(dayLabel(item.created_at))} ${esc(timeLabel(item.created_at))} · ${esc(appName(item))}${
    item.status === "cancelled" ? " · cancelled" : ""
  }</div>`;
  const busy = S.busy.has(item.id);
  if (S.editing) {
    return `<div class="det">${head}
      <textarea data-input="draft" aria-label="Transcript text">${esc(item.text)}</textarea>
      <div class="acts"><button type="button" class="btn pri" data-action="edit-save"${busy ? " disabled" : ""}>Save</button><button type="button" class="btn" data-action="edit-cancel">Cancel</button><span class="cap">${mac() ? "⌘↩ to save, esc to cancel" : "Ctrl+Enter to save, Esc to cancel"}</span></div></div>`;
  }
  if (failed) {
    return `<div class="det">${head}<div class="txt dim">Didn’t catch that.</div>
      <p class="cap">${item.audio_path ? "The recording is kept, so you can transcribe it again or listen to what happened." : "The recording wasn’t kept."}</p>
      ${player(item)}
      <div class="acts">${item.audio_path ? `<button type="button" class="btn pri" data-action="retry"${busy ? " disabled" : ""}>${busy ? "Transcribing…" : "Transcribe Again"}</button>` : ""}${statusButton(item)}</div></div>`;
  }
  // Imported dictations: the other app's own formatting, not Talkies' dictionary, made the changes.
  const diff = item.raw_text && !item.metadata?.source ? wordDiff(item.raw_text, item.text) : null;
  const body = diff && diff.pairs.length ? diff.html : esc(item.text);
  let note = "";
  if (diff && diff.pairs.length) {
    const [wrote, heard] = diff.pairs[0];
    const more = diff.pairs.length > 1 ? ` and ${diff.pairs.length - 1} more` : "";
    note = `<div class="fixnote">${item.edited ? "You changed" : "Talkies wrote"} <b>${esc(wrote)}</b> where it heard “${esc(heard)}”${more}${item.edited ? "." : ", from your dictionary."}</div>`;
  }
  const seconds = item.duration_seconds;
  const pace = seconds && item.words ? Math.round((item.words / seconds) * 60) : null;
  const model = item.metadata?.model || S.service?.model || S.settings?.model || "–";
  const long = item.mode === "meeting" || item.mode === "note";
  const summary = long && item.metadata?.summary
    ? `<div class="summary"><div class="grp-l">Notes<span class="cap"> · ${esc(item.metadata.summary_model || "written up")}</span></div>${markdown(item.metadata.summary)}</div>`
    : "";
  if (item.mode === "command" && item.metadata?.instruction) {
    note = `<div class="fixnote">You said <b>“${esc(item.metadata.instruction)}”</b>${item.metadata.selection_chars ? ` to ${fmt(item.metadata.selection_chars)} selected characters` : ""}; ${esc(item.metadata.model || "the local model")} wrote this.</div>`;
  }
  // A meeting as said, line by line and by speaker, until the user edits its text.
  const segments = item.mode === "meeting" && !item.edited ? item.metadata?.segments || [] : [];
  const text = segments.length
    ? `<div class="lines">${transcriptLines(segments, item.metadata?.voices)}</div>`
    : `<div class="txt">${body || '<span class="cap">No speech</span>'}</div>`;
  if (segments.length) note = voicesNote(item) + speakersCard(item);
  return `<div class="det">${head}${summary}${long ? '<div class="grp-l">Transcript</div>' : ""}${text}${note}${learnedCard(item)}
    ${long ? `<div class="acts" style="margin-top:12px">${privateSwitch(Boolean(item.metadata?.private), item.id)}<span class="cap">${item.metadata?.private ? "Kept away from AI assistants" : "Can be shared with AI assistants"}</span></div>` : ""}
    ${long && (!item.metadata?.private || S.notesModel) ? writeUpRow(item.id, { privateOnly: Boolean(item.metadata?.private) }) : ""}
    ${player(item)}${compareCard(item)}
    <div class="meta"><span><b>${fmt(item.words)}</b>${plural(item.words, "Word")}</span><span><b>${pace && pace < 400 ? `${pace} wpm` : "–"}</b>Pace</span><span><b>${seconds ? fmtDur(seconds) : "–"}</b>Length</span><span><b title="${esc(model)}">${esc(model)}</b>Model</span></div>
    <div class="acts"><button type="button" class="btn pri" data-action="copy"${busy ? " disabled" : ""}>${svg("copy")}Copy</button><button type="button" class="btn" data-action="edit">Fix a Word</button>${item.audio_path ? '<button type="button" class="btn" data-action="compare-open">Compare Models</button>' : ""}${statusButton(item)}</div></div>`;
}

/* Run the recording through another installed model, beside what was written */
function compareCard(item) {
  const c = S.compare;
  if (!c || c.id !== item.id) return "";
  const current = item.metadata?.model || S.models?.current || "";
  const options = (S.models?.installed || []).filter((m) => m !== current && m !== S.models?.current);
  if (!S.models) return `<div class="learn"><div class="cap">Finding your models…</div></div>`;
  if (!options.length) {
    return `<div class="learn"><div class="cap">No other speech model is installed. Add one with <code>talkies download-model small.en</code>.</div><button type="button" class="btn sm" data-action="compare-close">Close</button></div>`;
  }
  const select = `<select class="field sel" data-input="compare-model" aria-label="Model to compare with">${options
    .map((m) => `<option value="${esc(m)}"${m === c.model ? " selected" : ""}>${esc(m)}</option>`)
    .join("")}</select>`;
  let result = "";
  if (c.error) result = `<div class="cap">${esc(c.error)}</div>`;
  else if (c.text !== undefined && c.text !== null) {
    // Words only added or only left out count too: "Do not approve" against "Approve".
    const diff = c.text ? wordDiff(item.text || "", c.text, { removed: true }) : null;
    const same = diff && !diff.changed;
    result = `<div class="cap">${esc(c.model)} · ${c.seconds.toFixed(1)} s${c.loaded ? " (with loading)" : ""}${same ? " · the same words" : ""}</div>
      <div class="txt">${c.text ? (diff ? diff.html : esc(c.text)) : '<span class="cap">No speech</span>'}</div>
      ${c.text && !same ? '<button type="button" class="btn sm pri" data-action="compare-use">Use This Version</button>' : ""}`;
  }
  return `<div class="learn"><div class="cap">Transcribe this recording with another model, to compare. Nothing changes unless you choose it.</div>
    <div class="writeup">${select}<button type="button" class="btn sm pri" data-action="compare-run"${c.busy ? " disabled" : ""}>${c.busy ? "Transcribing…" : "Transcribe"}</button><button type="button" class="btn sm" data-action="compare-close">Close</button></div>${result}</div>`;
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

function learnedCard(item) {
  if (!S.learned || S.learned.id !== item.id || !S.learned.pairs.length) return "";
  const rows = S.learned.pairs
    .map((p, i) => {
      const what = p.heard === p.written
        ? `Always spell it <b>${esc(p.written)}</b>`
        : `When it hears “${esc(p.heard)}”, write <b>${esc(p.written)}</b>`;
      return `<div class="learn-row"><span>${what}</span><button type="button" class="btn sm pri" data-action="learn-add" data-index="${i}">Add</button></div>`;
    })
    .join("");
  return `<div class="learn"><div class="cap">Add to your dictionary, so it’s right next time?</div>${rows}<button type="button" class="btn sm" data-action="learn-dismiss">Not now</button></div>`;
}

function statusButton(item) {
  return item.status === "cancelled"
    ? '<button type="button" class="btn" data-action="restore">Restore</button>'
    : '<button type="button" class="btn del" data-action="discard">Discard</button>';
}

function player(item) {
  if (!item.audio_path) return "";
  const peaks = S.peaks.get(item.id);
  const bars = (peaks || Array.from({ length: 56 }, () => 0.18))
    .map((v) => `<i style="height:${Math.max(6, Math.round(v * 100))}%"></i>`)
    .join("");
  const playing = S.playing === item.id;
  return `<div class="wave" data-wave="${item.id}"><button type="button" class="play" data-action="play" aria-label="${playing ? "Pause" : "Play"}">${svg(playing ? "pause" : "play")}</button><span class="w" data-action="seek">${bars}</span><span data-time>${item.duration_seconds ? fmtDur(item.duration_seconds) : ""}</span></div>`;
}

/* Write-ups: notes for a meeting from a local model, or handed to Claude or ChatGPT */

function writeUpRow(id, { live = false, privateOnly = false } = {}) {
  const templates = S.templates.length ? S.templates : [{ id: "general", label: "General" }];
  const select = `<select class="field sel" data-input="wu-template" aria-label="Kind of meeting">${templates
    .map((t) => `<option value="${esc(t.id)}"${t.id === S.template ? " selected" : ""}>${esc(t.label)}</option>`)
    .join("")}</select>`;
  const writing = id != null && S.writing.includes(id);
  const at = id != null ? ` data-id="${id}"` : "";
  const local = S.notesModel && !live
    ? `<button type="button" class="btn sm pri" data-action="write-up" data-with="local"${at}${writing ? " disabled" : ""} title="${esc(`${S.notesModel.model} via ${S.notesModel.server}`)}">${writing ? "Writing up…" : mac() ? "This Mac" : "This Computer"}</button>`
    : "";
  const handoff = privateOnly ? "" : [["claude", "Claude"], ["chatgpt", "ChatGPT"]]
    .map(([key, label]) => `<button type="button" class="btn sm" data-action="write-up" data-with="${key}"${at}>${label}</button>`)
    .join("");
  const hint = S.notesModel || privateOnly
    ? ""
    : live ? "" : `<p class="cap" style="margin:8px 0 0">To write notes without leaving ${where()}, run Ollama or LM Studio.</p>`;
  return `<div class="writeup"><span class="cap">Write up</span>${select}<span class="cap">notes with</span>${local}${handoff}</div>${hint}`;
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
  if (!S.notes) return '<div class="empty">Loading…</div>';
  const folder = S.notes.find((n) => n.note_path)?.note_path?.replace(/\/[^/]+$/, "");
  const how = mac()
    ? "Record one from the Talkies menu bar."
    : "Run <code>talkies note</code> to start one, and again to save it.";
  return `<div class="pg-top"><div><div class="t1">Voice notes</div><div class="cap">${
    folder ? `Saved as Markdown in ${esc(tidyPath(folder))}. ` : ""
  }${how}</div></div></div>
    ${
      S.notes.length
        ? `<div class="rows" style="margin-top:16px">${S.notes
            .map((item) => {
              const text = compact(item.text);
              const title = text.split(/(?<=[.!?])\s/)[0].split(/\s+/).slice(0, 8).join(" ");
              return `<button type="button" class="r" data-action="open-item" data-id="${item.id}">${tile(item)}<span class="tx"><b>${esc(title || "Untitled note")}</b><q style="font-size:15px">${esc(text)}</q><small>${esc(dayLabel(item.created_at))}, ${esc(timeLabel(item.created_at))} · ${item.duration_seconds ? fmtDur(item.duration_seconds) : "–"} · ${fmt(item.words)} ${plural(item.words, "word")}</small></span></button>`;
            })
            .join("")}</div>`
        : '<div class="empty" style="margin-top:16px">No voice notes yet.</div>'
    }`;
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
  return last && Date.now() - new Date(last.created_at).getTime() < RECENT_MEETING_MS ? "after" : "idle";
}

// The layout and the meeting it is drawn for: the Make Private button and the notes box belong to
// one meeting, so a different meeting (or its privacy changed elsewhere) draws them afresh.
function meetingShape() {
  const kind = meetingKind();
  if (kind === "live") return `live ${S.live.started_at} ${Boolean(S.live.private)}`;
  if (kind !== "after") return kind;
  const last = S.meetings[0];
  return `after ${last.id} ${Boolean(last.metadata?.private)}`;
}

function privateSwitch(on, id) {
  return `<button type="button" class="chip priv" data-action="private" data-on="${on ? "1" : ""}"${id != null ? ` data-id="${id}"` : ""} aria-pressed="${on}" title="Private meetings are never handed to Claude, ChatGPT or other assistants">${on ? "Private" : "Make Private"}</button>`;
}

function askPanel(title) {
  const live = S.live?.active;
  const last = S.meetings?.[0];
  const isPrivate = live ? S.live.private : Boolean(last?.metadata?.private);
  if (isPrivate) {
    return `<div class="panel"><h2>${title}${privateSwitch(true, live ? null : last?.id)}</h2>
      <p class="cap" style="margin:0">This meeting is private, so Talkies won’t hand it to Claude, ChatGPT or other assistants.${S.notesModel && !live ? " You can still write up notes on this computer." : ""}</p>
      ${!live && S.notesModel ? writeUpRow(last?.id ?? null, { privateOnly: true }) : ""}</div>`;
  }
  // After the meeting, Ask and Copy name the meeting shown, not "the newest recording".
  const which = !live && last ? ` data-id="${last.id}"` : "";
  const seg = [["claude", "Claude"], ["chatgpt", "ChatGPT"]]
    .map(([key, label]) => `<button type="button" data-action="ask-with" data-with="${key}" aria-pressed="${S.askWith === key}">${label}</button>`)
    .join("");
  return `<div class="panel"><h2>${title}<span class="acts">${privateSwitch(false, live ? null : last?.id)}<span class="seg" data-region="ask-with">${seg}</span></span></h2>
    <div class="ask">${ASK.map(([preset, label]) => `<button type="button" class="btn sm" data-action="mtg-ask" data-preset="${preset}"${which}>${label}</button>`).join("")}</div>
    ${writeUpRow(S.live?.active ? null : S.meetings?.[0]?.id ?? null, { live: Boolean(S.live?.active) })}
    <div class="acts" style="margin-top:10px"><button type="button" class="btn sm" data-action="mtg-copy"${which}>${svg("copy")} Copy transcript</button><span class="cap">${mac() ? "or ⌃⌘M pastes it" : "or Ctrl+Super+M pastes it"}</span></div>
    <p class="cap" style="margin:10px 0 0">Opens the assistant with the conversation so far. Nothing is sent until you press Return.</p></div>`;
}

function mountMeetings() {
  S.mtgShape = meetingShape();
  const shape = meetingKind();
  const focused = document.activeElement?.dataset?.input === "mtg-notes" ? document.activeElement : null;
  const top = `<div class="pg-top"><div><div class="t1">Meetings</div><div class="cap" data-region="mtg-cap"></div></div><span class="acts" data-region="mtg-acts"></span></div>`;
  const past = `<div class="grp-l">Past meetings</div><div data-region="mtg-past"></div>`;
  if (shape === "live") {
    nodes.page.innerHTML = `${top}
      <div class="mtg">
        <div class="panel mtg-tx"><h2><span data-region="mtg-title"></span><span class="cap" data-region="mtg-clock"></span></h2><div class="lines" data-region="mtg-lines"></div></div>
        <div class="mtg-side">${askPanel("Ask about this meeting")}
          <div class="panel"><h2>My notes</h2><textarea class="field notes" data-input="mtg-notes" maxlength="${NOTES_MAX_CHARS}" placeholder="Jot points as you go. They’re saved with the meeting and included when you ask." spellcheck="true"></textarea></div>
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
    nodes.page.innerHTML = `${top}<div data-region="mtg-idle" style="margin-top:14px"></div>${shape === "after" ? askPanel("Ask about the last meeting") : ""}${past}`;
  }
  updateMeetings();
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
  return seg.speaker === "you" ? "You" : seg.speaker === "them" ? "Them" : "";
}

function transcriptLines(segments, voices) {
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
      return `<div class="ln${turn.speaker ? ` ${turn.speaker}` : ""}${tint}"><span class="who">${esc(turn.who)}<small>${fmtDur(turn.start)}</small></span><p>${esc(turn.text)}</p></div>`;
    })
    .join("");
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
  const known = new Set((S.people || []).map((person) => person.name));
  for (const other of S.hist.items) {
    for (const value of Object.values(other.metadata?.voices || {})) if (value.name) known.add(value.name);
  }
  const busy = meta.voices_status === "working";
  const again = item.audio_path && !busy
    ? `<button type="button" class="btn sm" data-action="voices-again">Tell Apart Again</button>`
    : "";
  return `<div class="speakers"><div class="grp-l">Speakers<span class="cap"> · type a name; the same name twice makes them one person</span></div>
    ${rows
      .map((row) => {
        const label = row.key === "them" ? "Them" : speakerLabel({ speaker: row.key.split("-")[0], voice: row.key }, voices);
        const tint = row.key === "them" ? "" : ` ${voiceTint(row.key)}`;
        const talk = [row.seconds ? fmtDur(row.seconds) : "", lines[row.key] ? `${lines[row.key]} ${plural(lines[row.key], "line")}` : ""].filter(Boolean).join(" · ");
        const hint = row.named_by === "voice"
          ? `<span class="hint">Recognised by voice</span>`
          : row.suggestion && !row.name
            ? `<button type="button" class="btn sm hint" data-action="voice-accept" data-voice="${esc(row.key)}" data-name="${esc(row.suggestion.name)}" title="Sounds like ${esc(row.suggestion.name)} from earlier meetings">It’s ${esc(row.suggestion.name)}</button>`
            : "";
        return `<form class="vrow ln${tint}" data-form="voice" data-voice="${esc(row.key)}"><span class="who">${esc(label)}</span><span class="cap">${esc(talk)}</span><input class="field" name="name" data-input="voice-name" data-voice="${esc(row.key)}" value="${esc(row.name || "")}" placeholder="Name" list="voice-names" maxlength="60" aria-label="Name for ${esc(label)}" autocomplete="off">${hint}</form>`;
      })
      .join("")}
    <datalist id="voice-names">${[...known].sort().map((name) => `<option value="${esc(name)}">`).join("")}</datalist>
    ${again ? `<div class="acts">${again}</div>` : ""}</div>`;
}

async function nameVoice(item, voice, name) {
  const current = voice === "them" ? "" : item.metadata?.voices?.[voice]?.name || "";
  if (name.trim() === current.trim()) return;
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/voices`, "POST", { voice, name });
    if (response.item) replaceItem(response.item);
    if (response.merged_into) showToast(`${name}: one person now`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updateHistory();
}

function voicesNote(item) {
  const status = item.metadata?.voices_status;
  if (status === "working") return `<div class="fixnote">Telling the voices on the call apart…</div>`;
  if (status === "failed") return `<div class="fixnote">Couldn’t tell the voices apart: ${esc(item.metadata.voices_error || "unknown error")}</div>`;
  const voices = item.metadata?.voices || {};
  const keys = Object.keys(voices);
  if (keys.length < 2) return "";
  return `<div class="fixnote">${keys.length} voices on the call, told apart on this device.</div>`;
}

function updateMeetings() {
  if (meetingShape() !== S.mtgShape) {
    mountMeetings();
    return;
  }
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
      ? `<button type="button" class="btn pri" data-action="mtg-stop">Stop and Save</button>`
      : `<button type="button" class="btn pri" data-action="mtg-start">${live.detected ? `Record ${esc(live.detected)} Call` : "Record Meeting"}</button>`;
  }
  if (live.active) {
    const title = region("mtg-title");
    if (title) title.innerHTML = `<span class="live-dot"></span>${esc(live.app ? `${live.app} call` : live.mode === "note" ? "Voice note" : "Meeting")}`;
    const clock = region("mtg-clock");
    if (clock) {
      const pending = Number(live.pending_seconds || 0);
      clock.textContent = `${fmtDur(live.elapsed)}${pending >= 4 ? ` · catching up ${Math.round(pending)} s` : ""}`;
    }
    const lines = region("mtg-lines");
    if (lines) {
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      lines.innerHTML = live.segments?.length
        ? transcriptLines(live.segments)
        : `<div class="empty">Listening… the first lines appear about ten seconds in.</div>`;
      if (atEnd) lines.scrollTop = lines.scrollHeight;
    }
  } else {
    const idle = region("mtg-idle");
    if (idle) {
      idle.innerHTML = live.detected
        ? `<div class="panel"><h2>${esc(live.detected)} call in progress</h2><p class="cap" style="margin:0">Record it to get a live transcript you can hand to Claude or ChatGPT mid-call.</p></div>`
        : "";
    }
  }
  const pastRegion = region("mtg-past");
  if (pastRegion) {
    const items = S.meetings || [];
    pastRegion.innerHTML = items.length
      ? `<div class="rows">${items
          .map((item) => `<button type="button" class="r" data-action="open-item" data-id="${item.id}">${tile(item)}<span class="tx"><b>${esc(item.app_name ? `${item.app_name} call` : "Meeting")}</b><q style="font-size:15px">${esc(compact(item.text))}</q><small>${esc(dayLabel(item.created_at))}, ${esc(timeLabel(item.created_at))} · ${item.duration_seconds ? fmtDur(item.duration_seconds) : "–"} · ${fmt(item.words)} ${plural(item.words, "word")}${item.metadata?.private ? " · private" : ""}${item.metadata?.summary ? " · notes written" : ""}</small></span></button>`)
          .join("")}</div>`
      : `<div class="empty">No meetings yet. ${mac() ? "Choose Record Meeting in the menu bar, or press the button above." : "Run <code>talkies meeting</code>, or press the button above."}</div>`;
  }
}

// Notes typed on this page and not yet saved. They name the meeting they were typed for, so a
// window still showing an earlier meeting can't write its notes into the next one.
let notesDraft = null; // { meeting, text }
let notesTimer = null;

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
  if (S.page === "meetings") updateMeetings();
}

/* Dictionary */

function updateDictionary() {
  const list = region("dict");
  if (!list) return;
  const all = S.settings?.replacements || [];
  region("dict-cap").textContent = `Talkies spells these your way. ${fmt(all.length)} ${plural(all.length, "word")}.`;
  const q = S.dictQuery.trim().toLowerCase();
  const items = q
    ? all.filter((r) => `${r.phrase} ${r.replacement}`.toLowerCase().includes(q))
    : all;
  if (!items.length) {
    list.innerHTML = `<div class="empty">${all.length ? "Nothing matches." : "No words yet. Add a name or term Talkies gets wrong, and it’s spelled your way from then on."}</div>`;
    return;
  }
  list.innerHTML = `<div class="rows dict"><div class="r hdr"><span>Write</span><span>When it hears</span><span class="u">Used</span><span></span></div>${items
    .map(
      (r) =>
        `<div class="r"><span class="w">${esc(r.replacement)}</span><span class="h">${r.phrase === r.replacement ? "close spellings" : `“${esc(r.phrase)}”`}</span><span class="u">${fmt(r.used || 0)}×</span><button type="button" class="icon-btn" data-action="dict-remove" data-phrase="${esc(r.phrase)}" aria-label="Remove ${esc(r.replacement)}" title="Remove">${svg("x")}</button></div>`,
    )
    .join("")}</div>`;
}

function updateSnippets() {
  const list = region("snips");
  if (!list) return;
  const all = S.settings?.snippets || [];
  if (!all.length) {
    list.innerHTML = `<div class="empty">No snippets yet. Works in dictations and notes, not meetings.</div>`;
    return;
  }
  list.innerHTML = `<div class="rows dict snips"><div class="r hdr"><span>When you say</span><span>Talkies writes</span><span></span></div>${all
    .map(
      (s) =>
        `<div class="r"><span class="w">“${esc(s.trigger)}”</span><span class="h x">${esc(s.expansion)}</span><button type="button" class="icon-btn" data-action="snip-remove" data-trigger="${esc(s.trigger)}" aria-label="Remove ${esc(s.trigger)}" title="Remove">${svg("x")}</button></div>`,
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
  const rows = [["Hold to talk", "Speak while held; let go to paste", caps(binding), "hold"]];
  if (mac()) {
    rows.push(
      ["Hands-free", `Keeps listening until you press ${describeBinding(binding)} again`, caps([first, "space"]), ""],
      ["Cancel", "Stops without pasting; the recording stays in History", caps(["Escape"]), ""],
      ["Paste last transcript", "Into whatever app you’re in", caps(["⌃", "⌘", "V"], true), ""],
      ["Copy last transcript", "To the clipboard", caps(["⌃", "⌘", "C"], true), ""],
    );
  } else {
    rows.push(
      ["Hands-free", "Keeps listening until you press it again", caps(binding), "double-tap"],
      ["Cancel", "Use ✕ on the recording overlay; the recording stays in History", "", ""],
    );
  }
  keys.innerHTML = `<div class="pg-top"><div><div class="t1">Shortcuts</div><div class="cap">${
    mac()
      ? "The same keys as Wispr Flow. While Talkies holds fn, the emoji picker stays shut."
      : "Hold keys work on X11. On Wayland, set a shortcut in Settings → Keyboard that runs talkies toggle."
  }</div></div></div>
    <div class="rows" style="margin-top:16px">${rows
      .map(
        ([title, text, keyHtml, how]) =>
          `<div class="r"><span class="tx"><b>${esc(title)}</b><small>${esc(text)}</small></span>${
            keyHtml ? `<span class="keys">${keyHtml}${how ? `<span class="how">${how}</span>` : ""}</span>` : ""
          }</div>`,
      )
      .join("")}</div>`;
  const talk = region("talk-key");
  const sig = JSON.stringify([binding, S.hotkey?.presets?.length, S.hotkey?.available]);
  if (talk.dataset.sig === sig) {
    paintCapture();
    return;
  }
  talk.dataset.sig = sig;
  const presets = S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : []);
  talk.innerHTML = `<div class="grp-l">Talk key</div><div class="panel talk-key">
      <div class="cap">Current: <span class="keys">${caps(binding)}</span></div>
      <div class="line">
        ${
          presets.length
            ? `<select class="field" data-input="preset" aria-label="Choose a key"><option value="">Choose a key</option>${presets
                .map((p) => (typeof p === "string" ? [p, p] : [p.binding, p.label || p.binding]))
                .map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`)
                .join("")}</select>`
            : ""
        }
        <input class="field" data-input="binding" aria-label="Key binding" value="${esc(binding)}" autocomplete="off" spellcheck="false">
        <button type="button" class="btn" data-action="capture">Detect Key…</button>
        <button type="button" class="btn pri" data-action="save-key">Save</button>
      </div>
      <p class="form-state" data-region="key-state" role="status"></p>
    </div>`;
  paintCapture();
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
  const row = (label, value, tone = "") =>
    `<div class="r"><span class="tx">${esc(label)}</span><span class="v ${tone}">${value}</span></div>`;
  const yes = (v) => (v === null || v === undefined ? "–" : v ? "On" : "Off");
  const groups = [
    [
      "Transcription",
      [
        row(
          "Speech model",
          esc(
            settings.model === "auto" && service.model
              ? `${service.model} (auto)`
              : settings.model || service.model || "–",
          ),
        ),
        row("Engine", service.model_loaded ? `Loaded${service.backend ? `, ${esc(service.backend)}` : ""}` : "Loads on first use"),
      ],
    ],
  ];
  const switches = settings.switches || {};
  const toggles = SWITCHES.filter(([key]) => key in switches).map(([key, label, detail]) => {
    const on = Boolean(switches[key]);
    return `<div class="r sw-row"><span class="tx">${esc(label)}<span class="sub">${esc(detail)}</span></span><button type="button" class="sw" role="switch" aria-checked="${on}" data-action="option" data-key="${key}" aria-label="${esc(label)}"><span></span></button></div>`;
  });
  if (toggles.length) groups.push(["While you dictate", toggles]);
  const people = peopleGroup();
  if (people) groups.push(people);
  const styles = settings.styles || {};
  if (Object.keys(styles).length) {
    groups.push([
      "Style by app",
      STYLE_KINDS.map(([kind, label, detail]) => {
        const options = STYLE_CHOICES.map(
          ([value, name]) => `<option value="${value}"${styles[kind] === value ? " selected" : ""}>${name}</option>`,
        ).join("");
        return `<div class="r sw-row"><span class="tx">${esc(label)}<span class="sub">${esc(detail)}</span></span><select class="field sel" data-input="style" data-kind="${kind}" aria-label="Style in ${esc(label)}">${options}</select></div>`;
      }),
    ]);
  }
  if (service.permissions) {
    groups.push([
      "Permissions",
      Object.entries(service.permissions).map(([key, granted]) =>
        row(PERMISSION_LABELS[key]?.[0] || key, granted ? "Allowed" : "Needed", granted ? "ok" : "warn"),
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
  return `<div class="t1">${esc(pageLabel("settings"))}</div>
    ${groups.map(([title, rows]) => `<div class="grp-l">${title}</div><div class="rows set">${rows.join("")}</div>`).join("")}
    <p class="foot">Private by design: audio and text stay on ${where()}, and the model runs locally. Switches apply at once; change other settings in <code>~/.config/talkies/config.toml</code>, then run <code>talkies restart</code>.</p>`;
}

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
        `<div class="r sw-row"><span class="tx">${esc(person.name)}<span class="sub">${person.meetings} ${plural(person.meetings, "meeting")} · ${esc(fmtDur(person.seconds))} heard</span></span><button type="button" class="btn sm" data-action="forget-person" data-name="${esc(person.name)}">Forget Voice</button></div>`,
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

async function setStyle(select) {
  try {
    const response = await sendJson("/api/styles", "POST", { category: select.dataset.kind, style: select.value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
  }
}

const SWITCHES = [
  ["paste", "Paste into the active app", "Off: the text is only copied"],
  ["remove_fillers", "Remove um and uh", "Fillers are left out of the text"],
  ["remove_verbal_tics", "Remove verbal tics", "“You know”, “I mean”, filler “like” and words said twice"],
  ["backtrack", "Corrections", "“Scratch that” and “Tuesday, no, Wednesday” fix what you said"],
  ["press_enter_command", "“Press enter”", "Saying it at the end pastes, then presses Return"],
  ["spoken_lists", "Spoken lists", "“First… second…” and “bullet point” become lists"],
  ["spell_vocabulary", "Spell your words", "Dictionary words come out as you write them, even when misheard a little"],
  ["context_awareness", "Names on screen", "Names in the app you dictate into come out spelled as shown; read on this Mac, not kept"],
  ["mute_while_dictating", "Mute speakers", "Quiet while you dictate or record a note"],
  ["sound_cues", "Sound cues", "A short tone when recording starts and stops"],
  ["separate_speakers", "Tell speakers apart", "After a meeting, each person on the call gets their own label"],
  ["remember_voices", "Remember voices", "People you name are named by their voice in later meetings, on this device"],
  ["keep_dictation_audio", "Keep dictation audio", "So you can listen and retry from History"],
];

async function setOption(button) {
  const key = button.dataset.key;
  const value = button.getAttribute("aria-checked") !== "true";
  button.setAttribute("aria-checked", String(value));
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
  } catch (error) {
    button.setAttribute("aria-checked", String(!value));
    showToast(error.message, "error");
  }
}

const STATUS_LABELS = { pasted: "Pasted", saved: "Saved", cancelled: "Cancelled", failed: "Didn’t catch" };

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
    case "home-range":
      S.homeDays = Number(target.dataset.value);
      await load("home");
      break;
    case "insight-range":
      S.insightDays = Number(target.dataset.value);
      updatePage();
      await load("insights");
      break;
    case "write-up":
      await writeUp(target);
      break;
    case "private":
      await setPrivate(target);
      break;
    case "mtg-start":
      await meetingCommand("start", {});
      break;
    case "mtg-stop":
      // Save the last keystrokes before the meeting stops, not 600 ms after.
      await saveMeetingNotes();
      await meetingCommand("stop", {}, "Meeting saved");
      break;
    case "mtg-ask":
      await meetingCommand("ask", { assistant: S.askWith, preset: target.dataset.preset, ...meetingId(target) });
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
      S.sel = Number(target.dataset.id);
      S.editing = false;
      stopAudio();
      updateHistory();
      break;
    case "hist-filter":
      S.hist.filter = target.dataset.filter;
      S.hist.loaded = false;
      updateHistory();
      await loadHistory({ reset: true });
      updateHistory();
      break;
    case "hist-more":
      await loadHistory({ append: true });
      updateHistory();
      break;
    case "copy":
      if (item) await copyItem(item);
      break;
    case "edit":
      S.editing = true;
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
    case "learn-dismiss":
      S.learned = null;
      updateHistory();
      break;
    case "discard":
    case "restore":
      if (item) await setStatus(item, action === "discard" ? "cancelled" : "saved");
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
    case "forget-person":
      await forgetPerson(target.dataset.name);
      break;
    case "voice-accept":
      if (item) await nameVoice(item, target.dataset.voice, target.dataset.name);
      break;
    case "snip-remove":
      await updateSnippet(target.dataset.trigger, null);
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
    S.hist.query = event.target.value.trim();
    searchHistory();
  } else if (kind === "mtg-notes") {
    typeMeetingNotes(event.target.value);
  } else if (kind === "dict-query") {
    S.dictQuery = event.target.value;
    updateDictionary();
  }
}

function onChange(event) {
  if (event.target.dataset.input === "voice-name") {
    const item = S.hist.items.find((candidate) => candidate.id === S.sel);
    if (item) nameVoice(item, event.target.dataset.voice, event.target.value);
    return;
  }
  if (event.target.dataset.input === "style") {
    setStyle(event.target);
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
  const voiceForm = event.target.closest('[data-form="voice"]');
  if (voiceForm) {
    event.preventDefault();
    voiceForm.querySelector("input")?.blur(); // the change event saves it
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
  go("history");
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

async function copyItem(item) {
  await withBusy(item, async () => {
    // The service puts the text on the system clipboard, which works in every shell.
    await sendJson(`/api/transcripts/${item.id}/paste`, "POST", {});
    showToast(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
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
    showToast("Saved");
  });
}

async function setStatus(item, status) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/status`, "POST", { status });
    replaceItem(response.item);
    S.insights.clear();
    showToast(status === "cancelled" ? "Discarded. It no longer counts in your stats." : "Restored");
    await loadStats();
  });
}

async function retry(item) {
  await withBusy(item, async () => {
    const response = await sendJson(`/api/transcripts/${item.id}/retry`, "POST", {});
    replaceItem(response.item);
    S.insights.clear();
    const words = response.item.words || 0;
    showToast(words ? `Transcribed ${words} ${plural(words, "word")}` : "Still no speech in that recording", words ? "ok" : "error");
    await loadStats();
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

function togglePlay(item) {
  if (S.playing === item.id) {
    nodes.player.pause();
    S.playing = null;
  } else {
    if (!nodes.player.src.endsWith(audioUrl(item))) nodes.player.src = audioUrl(item);
    nodes.player.play().catch((error) => showToast(`Can’t play this recording: ${error.message}`, "error"));
    S.playing = item.id;
  }
  paintPlayer();
}

function seek(item, event, bar) {
  const rect = bar.getBoundingClientRect();
  const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  if (!nodes.player.src.endsWith(audioUrl(item))) nodes.player.src = audioUrl(item);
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
  if (time) time.textContent = `${fmtDur(nodes.player.currentTime)} / ${fmtDur(nodes.player.duration)}`;
}

async function loadPeaks(item) {
  if (!item.audio_path || S.peaks.has(item.id)) return;
  S.peaks.set(item.id, null);
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    const buffer = await (await fetch(audioUrl(item))).arrayBuffer();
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
      .map((v) => `<i style="height:${Math.max(6, Math.round(v * 100))}%"></i>`)
      .join("");
    paintProgress();
  }
}

/* ---------- building blocks ---------- */

function streakKpi(streak) {
  if (!streak) return "";
  const best = streak.longest > streak.current ? `best ${streak.longest}` : streak.current > 1 ? "your best" : "";
  return kpi(`${streak.current} ${plural(streak.current, "day")}`, "Day streak", best);
}

function kpi(value, label, extra = "") {
  return `<div class="kpi"><b>${esc(value)}</b>${esc(label)}${extra ? ` <em>${esc(extra)}</em>` : ""}</div>`;
}

function seg(action, options, current) {
  return `<span class="seg" role="group">${options
    .map(
      ([value, label]) =>
        `<button type="button" data-action="${action}" data-value="${value}" aria-pressed="${value === current}">${label}</button>`,
    )
    .join("")}</span>`;
}

function vbars(values, label, firstCurrent, nowIndex) {
  const top = Math.max(1, ...values);
  return `<div class="vbars">${values
    .map(
      (v, i) =>
        `<div class="${i >= firstCurrent ? "cur" : ""} ${i === nowIndex ? "now" : ""}" title="${fmt(v)} ${plural(v, "word")}"><u>${
          i === nowIndex && v ? fmt(v) : ""
        }</u><i style="height:${Math.max(2, (v / top) * 100)}px"></i><s>${esc(label(i))}</s></div>`,
    )
    .join("")}</div>`;
}

function spark(values, from, to) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const n = values.length;
  const points = values.map(
    (v, i) => `${((i / (n - 1)) * 100).toFixed(2)},${(36 - ((v - lo) / (hi - lo || 1)) * 32).toFixed(2)}`,
  );
  return `<div class="spk"><svg viewBox="0 0 100 40" preserveAspectRatio="none"><path d="M0,40 L${points.join(" L")} L100,40 Z" fill="var(--wa)" opacity=".12"/><path d="M${points.join(" L")}" fill="none" stroke="var(--wa)" stroke-width="2.5" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg></div><div class="spkl"><span>${esc(from)}</span><b>${esc(to)}</b></div>`;
}

const TILE_COLOURS = ["#2a7de1", "#4a154b", "#d93025", "#1d1d1f", "#e0a800", "#3584e4", "#e66100", "#26a269", "#9141ac"];

function tile(item) {
  if (item.mode === "note") return `<span class="tile" style="background:#0b6468">${svg("note")}</span>`;
  const name = item.app_name;
  if (!name) return `<span class="tile" style="background:#6b7a7d">${svg("mic")}</span>`;
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  return `<span class="tile" style="background:${TILE_COLOURS[hash % TILE_COLOURS.length]}">${esc([...name][0].toUpperCase())}</span>`;
}

function appName(item) {
  if (item.mode === "note") return "Voice note";
  if (item.mode === "meeting") return "Meeting";
  if (item.mode === "command") return item.app_name ? `Command in ${item.app_name}` : "Command";
  return item.app_name || "Dictation";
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
};
const LINUX_KEYS = {
  Control_L: "Ctrl", Control_R: "Right Ctrl", Alt_L: "Alt", Alt_R: "Right Alt", Super_L: "Super",
  Super_R: "Right Super", Shift_L: "Shift", Shift_R: "Right Shift", Caps_Lock: "Caps Lock",
  Hyper_L: "Hyper", Escape: "Esc", space: "Space",
};

function keyLabel(part) {
  const table = mac() ? MAC_KEYS : LINUX_KEYS;
  return table[part] || part.replace(/_/g, " ");
}

function describeBinding(binding) {
  return String(binding || "").split("+").filter(Boolean).map(keyLabel).join(" + ");
}

/* ---------- toast and HTTP ---------- */

let toastTimer = null;

function showToast(text, tone = "ok") {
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
  return readResponse(await fetch(path, { headers: { Accept: "application/json" } }));
}

async function sendJson(path, method, body) {
  return readResponse(
    await fetch(path, {
      method,
      headers: { Accept: "application/json", "Content-Type": "application/json" },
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
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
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
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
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
  nodes.localBadge.textContent = `Nothing leaves ${where()}`;
  nodes.menuButton.innerHTML = svg("menu");
  nodes.menuButton.addEventListener("click", () => go("settings"));
  nodes.nav.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page]");
    if (button) go(button.dataset.page);
  });
  nodes.page.addEventListener("click", onClick);
  nodes.page.addEventListener("input", onInput);
  nodes.page.addEventListener("submit", onSubmit);
  nodes.page.addEventListener("keydown", onKey);
  nodes.page.addEventListener("change", onChange);
  nodes.banner.addEventListener("click", onClick);
  window.addEventListener("hashchange", route);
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
  // The Meeting page follows the live transcript more closely than the rest of the window.
  window.setInterval(async () => {
    if (document.hidden || S.page !== "meetings" || S.offline) return;
    await loadLive();
    if (S.page === "meetings") updateMeetings();
  }, LIVE_POLL_MS);
}

boot();
