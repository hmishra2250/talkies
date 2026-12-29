"use strict";

/* ---------- frame: sidebar, status, banner ---------- */

/* The native shells (window.swift on the Mac, gnome_window.py on Linux) host these pages with
   ?shell=native and draw the sidebar, the header and the gradient themselves. The page posts
   them everything they show:
     page, counts (formatted, only of what needs you), status {state, title, detail}, title, subtitle,
     back (a detail page, or What left this computer: the shell shows Back, which calls goBack()),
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

// A number only where something needs you: recordings that weren't written, and can be tried again.
// How many there are of everything asks nothing of anybody (each page says it under its title).
function navCounts() {
  const lost = Number(S.stats?.to_retry || 0);
  return lost ? { history: fmt(lost) } : {};
}

// The section lit in the sidebar: a meeting on its own page is one of Meetings.
const litPage = () => (S.page === "meeting" ? "meetings" : S.page);
const hasBack = () => Boolean(reading()) || S.page === "meeting" || OTHER_PAGES.includes(S.page);

function nativeSync() {
  nativePost({
    page: litPage(),
    counts: navCounts(),
    status: S.status || {},
    title: headerTitle(),
    subtitle: pageSubtitle(),
    back: hasBack(),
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
  // What can be done from anywhere, and its key, seen before it is needed.
  const find = `<button type="button" class="nav-find" data-action="palette" aria-haspopup="dialog">${svg("search")}<span>Find or do</span><kbd>${mac() ? "⌘K" : "Ctrl K"}</kbd></button>`;
  draw(nodes.nav, find + NAV.map(
    ([key, , icon, gap]) =>
      `<button type="button" class="nav-item${key === "settings" ? " end" : ""}${gap ? " gap" : ""}" data-page="${key}"${
        key === litPage() ? ' aria-current="page"' : ""
      }>${svg(icon)}<span>${esc(pageLabel(key))}</span>${
        counts[key] ? `<span class="count">${counts[key]}<span class="sr-only"> not written, to try again</span></span>` : ""
      }</button>`,
  ).join(""));
}

/* The toolbar (the header bar on GNOME): title, subtitle and the page's own controls. In the
   SwiftUI window these are native; the page describes them (toolSpec) and the window calls
   talkiesTool() when one is used. */

function reading() {
  return onList() && narrow() && S.reading ? S.hist.items.find((item) => item.id === S.sel) : null;
}

function headerTitle() {
  const item = reading();
  return item ? appName(item) : pageLabel(litPage());
}

function pageSubtitle() {
  const item = reading();
  if (item) return whenLong(item.created_at);
  if (S.page === "meeting") return titleAway && S.meeting?.item ? appName(S.meeting.item) : "";
  if (S.page === "home") return new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  if (S.page === "history") {
    const gone = goneCount();
    const kept = (S.count || 0) - gone;
    if (S.hist.filter === DISCARDED) return gone ? `${fmt(gone)} discarded` : "";
    return kept > 0 ? `${fmt(kept)} ${plural(kept, "transcript")}` : "";
  }
  if (S.page === "insights") {
    const data = S.insights.get(S.insightDays);
    return data ? `${dayMonth(data.since)} to ${dayMonth(data.until)}` : "";
  }
  if (S.page === "dictionary") {
    const n = wordCount();
    return S.settings ? `${fmt(n)} ${plural(n, "word")}` : "";
  }
  const kept = (items) => (items || []).filter((item) => item.status !== "cancelled").length;
  if (S.page === "notes") return notesCount();
  if (S.page === "meetings") {
    if (S.live?.active) return S.live.paused ? "Paused" : "Recording";
    const folder = folderShown();
    if (folder) return `${fmt(folder.meetings)} ${plural(folder.meetings, "meeting")} in ${folder.name}`;
    return kept(S.meetings) ? `${fmt(kept(S.meetings))} ${plural(kept(S.meetings), "meeting")}` : "";
  }
  return "";
}

const INSIGHT_RANGES = [[7, "Week"], [30, "Month"], [0, "All time"]];

const FAILED = "failed";
const isFailure = (filter) => filter === FAILED || filter === "status:failed" || filter === "failed:dictation" || filter.startsWith("recovery:");
// The pull-down has one entry for them all; which of them is a line of choices over the list.
const shownFilter = () => (isFailure(S.hist.filter) ? FAILED : S.hist.filter);

// Cancelled while talking (Esc), or thrown away since: both wait there to be brought back.
const goneCount = () => Number(S.stats?.by_status?.cancelled || 0);

function histFilters() {
  const waiting = S.hist.recoveryCounts?.all;
  return [
    ["all", "All"],
    ["dictation", "Dictations"],
    ["note", "Voice notes"],
    ["meeting", "Meetings"],
    [FAILED, waiting ? `Needs a look (${fmt(waiting)})` : "Needs a look"],
    // Then each folder, and what is in none: the toolbar's one pull-down, Mac and GNOME alike.
    ...S.folders.map((f) => [`folder:${f.id}`, `${f.name} (${fmt(f.count)})`]),
    ...(S.folders.length ? [["folder:none", "Not in a folder"]] : []),
    [DISCARDED, goneCount() ? `Discarded (${fmt(goneCount())})` : "Discarded"],
  ];
}

const FAILURE_KINDS = [
  [FAILED, "Can be tried again", "all"],
  ["recovery:signal", "Sound, but no text", "signal"],
  ["recovery:quiet", "Quiet or silent", "quiet"],
  ["recovery:error", "Stopped by an error", "error"],
  ["recovery:empty", "No audio"],
  ["failed:dictation", "Failed dictations"],
  ["status:failed", "All"],
];

function failureKinds() {
  if (!isFailure(S.hist.filter)) return "";
  const counts = S.hist.recoveryCounts;
  return `<div class="kinds" role="group" aria-label="What went wrong">${FAILURE_KINDS.filter(([key, , count]) => counts?.[count] !== 0 || key === FAILED || key === S.hist.filter).map(([key, label, count]) => `<button type="button" class="chip" data-action="hist-kind" data-value="${key}" aria-pressed="${key === S.hist.filter}">${label}${Number.isInteger(counts?.[count]) ? ` <span class="num">${fmt(counts[count])}</span>` : ""}</button>`).join("")}</div>`;
}

const HISTORY_PERIODS = [["all", "All dates"], ["today", "Today"], ["yesterday", "Yesterday"], ["week", "7 days"]];

function historyScope() {
  const period = S.hist.period || "all";
  const place = String(S.hist.place || "");
  const open = Boolean(S.hist.placeOpen);
  const active = period !== "all" || Boolean(place.trim());
  return `<div class="history-scope"><div class="kinds history-periods" role="group" aria-label="When it was recorded">${HISTORY_PERIODS.map(([value, label]) => `<button type="button" class="chip" data-action="hist-period" data-value="${value}" aria-pressed="${period === value}">${label}</button>`).join("")}<button type="button" class="chip history-place-toggle" data-action="hist-place-toggle" aria-pressed="${Boolean(place.trim())}" aria-expanded="${open}"${open ? ' aria-controls="history-place"' : ""} aria-label="${esc(place.trim() ? `App or folder: ${place}` : "Filter by app or folder")}" title="Filter by app or folder">${place.trim() ? `In ${esc(place)}` : "App or folder"}</button>${active ? '<button type="button" class="link history-scope-clear" data-action="hist-scope-clear">Clear filters</button>' : ""}</div>${open ? `<div class="history-place" id="history-place"><label for="history-place-input">App or folder</label><input class="field" type="search" id="history-place-input" data-input="hist-place" value="${esc(place)}" placeholder="e.g. Slack or a folder name" autocomplete="off" spellcheck="false"><p class="dim">Matches any part of the app or folder name.</p></div>` : ""}</div>`;
}

// What the list of the page is searched and narrowed with.
function listTools() {
  const search = { kind: "search", action: "hist-query", value: S.hist.query };
  return notesOnly()
    ? { ...search, placeholder: "Search your voice notes" }
    : { ...search, placeholder: "Search what you said", filter: { action: "hist-filter", options: histFilters(), value: shownFilter() }, button: { action: "file-choose", command: "file", label: "Transcribe a file…", icon: "file" } };
}

function toolSpec() {
  if (reading()) return null;
  if (S.page === "insights") return { kind: "range", action: "insight-range", options: INSIGHT_RANGES, value: S.insightDays };
  if (onList()) return listTools();
  if (S.page === "dictionary") return { kind: "search", action: "dict-query", placeholder: "Search dictionary", value: S.dictQuery };
  return null;
}

function searchTool(spec) {
  const placeholder = window.innerWidth < 440 ? "Search" : spec.placeholder; // whole, or shorter
  const input = `<span class="sr-only">Search</span><input type="search" data-input="${spec.action}" placeholder="${esc(placeholder)}" aria-label="${esc(spec.placeholder)}" autocomplete="off" spellcheck="false" value="${esc(spec.value)}">`;
  return mac() ? `<label class="gcap srch">${svg("search")}${input}</label>` : `<label class="search">${svg("search")}${input}</label>`;
}

function filterTool(filter) {
  const label = filter.options.find(([key]) => key === filter.value)?.[1] || filter.options[0][1];
  const select = `<select data-input="${filter.action}" aria-label="Show">${filter.options
    .map(([key, text]) => `<option value="${esc(key)}"${key === filter.value ? " selected" : ""}>${esc(text)}</option>`)
    .join("")}</select>`;
  return `<span class="${mac() ? "gcap" : "dd"}">${svg("filter")}<span>${esc(label)}</span>${svg("down", "", "chev")}${select}</span>`;
}

// What else the page does, last in the row: a quiet button, as what is chosen on the page has the accent.
function buttonTool({ action, label, icon }) {
  return `<button type="button" class="${mac() ? "gcap" : "btn"} tb-do" data-action="${action}" aria-label="${esc(label)}" title="${esc(label)}">${svg(icon)}<span>${esc(label)}</span></button>`;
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
    // The two lists are searched by the same field, each for its own words.
    if (!field || nodes.tools.dataset.page !== S.page) nodes.tools.innerHTML = `${searchTool(spec)}<span data-region="filter"></span>${spec.button ? buttonTool(spec.button) : ""}`;
    const slot = nodes.tools.querySelector('[data-region="filter"]');
    if (slot) draw(slot, spec.filter ? filterTool(spec.filter) : "");
  }
  nodes.tools.dataset.page = S.page;
}

function renderHeader() {
  const name = S.page === "meeting" && S.meeting?.item ? appName(S.meeting.item) : pageLabel(litPage());
  document.title = S.page === "home" ? "Talkies" : `${name}, Talkies`;
  nodes.page.setAttribute("aria-label", name);
  nodes.pageTitle.textContent = headerTitle();
  nodes.pageSub.textContent = pageSubtitle();
  nodes.pageSub.hidden = !nodes.pageSub.textContent;
  const item = reading();
  const to = S.page === "meeting" ? `Back to ${pageLabel(S.meeting?.from?.page || "meetings")}` : "Back";
  draw(nodes.toolbarLeft, hasBack()
    ? `<button type="button" class="icon-btn tb-back" data-action="reading-back" aria-label="${esc(to)}" title="${esc(to)}${S.page === "meeting" ? " (esc)" : ""}">${svg("back")}</button>`
    : `<button type="button" class="icon-btn tb-btn" data-action="side" aria-expanded="${Boolean(root.dataset.side)}" aria-label="Menu" title="Menu">${svg("side")}</button>`);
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
  } else if (action === "insight-range") {
    setRange(Number(value));
  }
}

async function setRange(days) {
  S.insightDays = days;
  renderHeader();
  updatePage();
  await load("insights");
}

async function setHistFilter(filter) {
  const list = S.hist;
  list.filter = filter;
  list.loaded = false;
  S.reading = false;
  renderHeader();
  updateHistory();
  await loadHistory({ reset: true });
  if (S.hist !== list || !onList()) return;
  updateHistory();
  // The keys shown under the recording are for a list that has the keyboard, not the filter.
  if (document.activeElement?.dataset?.input === "hist-filter") focusRow();
}

/* The background (Settings, Window): the gradient, a quieter one, or a flat colour. */
function applyBackground() {
  root.dataset.grad = gradient();
  nativeSync();
}

async function setBackground(select) {
  const before = S.settings?.background || "rich";
  const put = async (background) => {
    if (S.settings) S.settings.background = background;
    applyBackground();
    const response = await sendJson("/api/appearance", "POST", { background });
    S.settings = response.settings || S.settings;
    applyBackground();
  };
  const now = select.value;
  try {
    await put(now);
    if (now !== before) did({ said: "The background is changed", undone: "The background is as it was", back: () => put(before), again: () => put(now) }, { quiet: true });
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
  const blocker = setupBlocker();
  const check = settingUp() && pendingCheck();
  let state = "ready";
  let title = "Ready";
  let detail = `Hold ${talkKey()} to dictate`;
  const starting = startingAgain();
  if (starting && !starting.waits) {
    state = "busy";
    ({ title, detail } = starting);
  } else if (S.offline || service.ok === false) {
    state = "offline";
    title = "Not running";
    detail = service.error || "Talkies isn’t responding";
  } else if (service.state === "recording") {
    state = "recording";
    const long = service.mode === "note" || service.mode === "meeting";
    title = service.mode === "note" ? "Recording a voice note" : service.mode === "meeting" ? "Recording a meeting" : "Listening";
    detail = long ? "Stop to save it" : "Let go to paste";
    if (service.paused) {
      state = "busy"; // a grey dot, in the native windows too: the microphone is off
      title = service.mode === "note" ? "Voice note paused" : "Meeting paused";
      detail = "Nothing is being recorded";
    }
  } else if (service.busy && S.transcribing) {
    state = "busy";
    title = "Transcribing";
    detail = service.model || "";
  } else if (service.model_download?.state === "downloading" || service.model_download?.state === "loading") {
    state = "busy";
    title = service.model_download.state === "loading" ? "Loading the speech model" : "Downloading the speech model";
    detail = service.model_download.state === "loading" ? "Getting it ready" : `${service.model_download.percent || 0}%`;
  } else if (service.model_ready === false) {
    state = "busy"; // not green yet: nothing is transcribed without it
    const failed = modelState(service).loadFailed;
    title = failed ? "Couldn’t load the speech model" : "Almost ready";
    detail = failed ? "Try loading it again" : availableCachedModels(S.speech).length
      ? "Choose a speech model" : "Download the speech model";
  } else if (dictationAccess().length || service.needs_restart || S.setup?.talk_key?.needs_restart) {
    state = "busy"; // the key it would name isn't heard yet
    title = "Almost ready";
    detail = service.needs_restart || S.setup?.talk_key?.needs_restart ? "Talkies needs a restart" : mac() ? "Permissions still needed" : "Keyboard and pasting still needed";
  } else if (blocker === "key" || S.setup?.talk_key?.on === false) {
    state = "busy";
    title = S.setup.talk_key.on ? "Check your talk key" : "Talk key off";
    detail = S.setup.talk_key.on ? "Talkies can’t hear it yet" : "Use the menu to dictate";
  } else if (check) {
    state = "busy";
    title = "Setting up";
    detail = { model: "Check the speech model", access: "Review permissions", microphone: "Test the microphone", key: "Test the talk key", try: "Check a paste in another app" }[check];
  } else if (S.setup && !settingUp() && !stepDone("paste-verified")) {
    title = "Running";
  }
  S.status = { state, title, detail };
  nativeSync();
  nodes.sideFoot.dataset.state = state;
  // Read out when it changes, but not every percent of a download.
  // Ready is what it is nearly always: nothing is said then.
  nodes.sideFoot.hidden = state === "ready";
  const html = state === "ready" ? "" : `<b><i></i>${esc(title)}</b>${detail ? `<span>${esc(detail)}</span>` : ""}`;
  nodes.sideFoot.setAttribute("aria-live", detail.endsWith("%") ? "off" : "polite");
  if (S.footShown !== html) nodes.sideFoot.innerHTML = S.footShown = html;
  renderBanner();
}

// Required dictation access stays visible after setup, on every page.
function dictationAccess() {
  const keys = new Set(["accessibility", "input_monitoring", "microphone", "keyboards", "paste"]);
  const rows = new Map((S.setup?.access || []).filter((item) => keys.has(item.key)).map((item) => [item.key, item]));
  for (const [key, granted] of Object.entries(S.service?.permissions || {})) {
    if (keys.has(key) && granted === false) rows.set(key, { ...rows.get(key), key, state: "needed" });
  }
  if (S.setup?.talk_key?.on === false && S.setup.talk_key.paste === false) rows.delete("accessibility");
  return [...rows.values()].filter((item) => item.state !== "allowed" &&
    !(S.setup?.talk_key?.on === false && ["input_monitoring", "keyboards"].includes(item.key)));
}

function accessWarning(items) {
  const rows = items.map((item) => {
    const [label, reason, pane] = {
      accessibility: ["Accessibility", "Talkies can’t paste at your cursor.", "Privacy_Accessibility"],
      input_monitoring: ["Input Monitoring", "Talkies can’t hear the talk key.", "Privacy_ListenEvent"],
      microphone: ["Microphone", "Talkies can’t hear your voice.", "Privacy_Microphone"],
      keyboards: ["Keyboard", item.log_in_again ? "Log out and log in again to let Talkies hear the talk key. Ctrl+Super+Space still works." : "Allow keyboard access to use the talk key. Ctrl+Super+Space still works."],
      paste: ["Pasting", "Talkies can save your words, but pasting needs access."],
    }[item.key];
    const detail = item.detail || reason;
    const open = mac() && pane && !(item.key === "microphone" && item.state === "unasked") ? `<a class="link" href="${PRIVACY}${pane}" aria-label="Open ${label} settings">Open ${label}</a>` : "";
    return `<li><b>${label}</b><span>${esc(detail)}${item.key === "keyboards" && item.detail && !item.detail.includes("Ctrl+Super+Space") ? ` ${esc(reason)}` : ""}</span>${open}</li>`;
  }).join("");
  const help = mac()
    ? items.every(item => item.state === "unasked") ? "Set up your microphone before your first dictation." : "If a switch is already on after reinstalling, turn it off and on again."
    : "The talk key and pasting use separate desktop access.";
  return `<div class="access-blocker"><div class="access-heading"><strong>Dictation needs access</strong><p>${help}</p></div><ul>${rows}</ul><div class="access-actions"><button type="button" class="btn pri" data-action="setup-repair">Fix access</button><button type="button" class="btn" data-action="access-recheck"${accessChecking ? " disabled" : ""}>${accessChecking ? "Checking…" : "Check again"}</button></div></div>`;
}

let accessChecking = null;
async function refreshAccess({ report = false } = {}) {
  if (accessChecking) return accessChecking;
  accessChecking = Promise.all([loadHealth({ refreshSetup: false }), loadSetup()]);
  renderBanner();
  try {
    const [, checked] = await accessChecking;
    if (report && checked === false) showToast("Couldn’t recheck access. Try again.", "error");
  } finally {
    accessChecking = null;
    renderStatus();
    if (S.page === "home") updateHome();
  }
}

function renderBanner() {
  const service = S.service || {};
  const missing = dictationAccess();
  let html = "";
  let tone = "info";
  const starting = startingAgain();
  if (starting) {
    html = `<span>${starting.line}</span>`;
  } else if (S.offline) {
    tone = "error";
    html = `<span>Talkies isn’t responding. ${
      mac() ? `Open Talkies from Applications${hasCommand() ? ", or run <code>talkies restart</code>" : ""}` : "Run <code>talkies restart</code>"
    }.</span><button type="button" class="btn pri" data-action="reconnect">Try again</button>`;
  } else if ((service.needs_restart || S.setup?.talk_key?.needs_restart) && !region("setup")) {
    html = `<span>Restart Talkies to use keyboard access.</span>${restartButton(true)}`;
  } else if (missing.length && !region("setup")) {
    tone = "error";
    html = accessWarning(missing);
  } else if (service.call_unrecorded && S.page !== "meetings" && S.page !== "live") {
    // The offer on the pill hides itself; here it stays for as long as the call does. Those two
    // pages say it themselves.
    const { app, behind } = service.call_unrecorded;
    html = behind
      ? `<span>${esc(app)} call in progress, not recorded: end the paused ${behind === "note" ? "voice note" : "dictation"} first.</span>`
      : `<span>${esc(app)} call in progress, not recorded.</span><button type="button" class="btn pri" data-action="mtg-start">Record</button>`;
  } else if (service.troubles?.length) {
    // A settings file or a history that couldn't be read as Talkies started.
    // One at a time: OK shows the next.
    const [trouble] = service.troubles;
    tone = "error";
    html = `<span class="long">${esc(trouble.text)}</span><button type="button" class="btn" data-action="trouble-seen" data-short="${esc(trouble.short)}">OK</button>`;
  } else if (service.update?.waiting) {
    html = `<span>An update to Talkies is installed. ${UPDATE_WAITS}.</span>`;
  }
  nodes.banner.hidden = !html;
  nodes.banner.dataset.tone = tone;
  if (html) draw(nodes.banner, html); // said again, and its button replaced, only when it changes
}

const PERMISSION_LABELS = {
  accessibility: ["Accessibility", "Lets Talkies paste at your cursor"],
  input_monitoring: ["Input Monitoring", "Lets Talkies hear the talk key"],
  microphone: ["Microphone", "Lets Talkies hear you"],
};

/* The sidebar of a narrow window, which lies over the page: the keyboard goes into it, the page
   behind can't be reached until it is closed, and focus goes back to its button. */
function showSide(open, { back = true } = {}) {
  if (open === Boolean(root.dataset.side)) return;
  if (open) root.dataset.side = "open";
  else delete root.dataset.side;
  nodes.page.toggleAttribute?.("inert", open);
  const button = document.querySelector('[data-action="side"]');
  button?.setAttribute("aria-expanded", String(open));
  if (open) nodes.nav.querySelector?.('[aria-current="page"], button')?.focus();
  else if (back) button?.focus();
}
