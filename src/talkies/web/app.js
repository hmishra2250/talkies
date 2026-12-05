const TYPING_WPM = 40;
const POLL_MS = 4000;

const state = {
  items: [],
  query: "",
  status: "",
  hasMore: false,
  nextBeforeId: null,
  loadingMore: false,
  loaded: false,
  feedError: "",
  editingIds: new Set(),
  drafts: new Map(),
  messages: new Map(),
  fresh: new Set(),
  hotkeyCaptureTimer: null,
  stats: null,
  lastCount: null,
  service: null,
  hotkey: null,
  platform: detectPlatform(),
  offline: false,
  playingId: null,
  copiedId: null,
  pollTimer: null,
};

const nodes = {
  refreshButton: document.querySelector("#refreshButton"),
  serviceState: document.querySelector("#serviceState"),
  summary: document.querySelector("#summary"),
  transcriptCount: document.querySelector("#transcriptCount"),
  dictionaryCount: document.querySelector("#dictionaryCount"),
  searchInput: document.querySelector("#searchInput"),
  statusFilter: document.querySelector("#statusFilter"),
  historyList: document.querySelector("#historyList"),
  modelSetting: document.querySelector("#modelSetting"),
  engineSetting: document.querySelector("#engineSetting"),
  pasteSetting: document.querySelector("#pasteSetting"),
  audioSetting: document.querySelector("#audioSetting"),
  permissionsGroup: document.querySelector("#permissionsGroup"),
  permissions: document.querySelector("#permissions"),
  historyTotal: document.querySelector("#historyTotal"),
  hotkeyCurrent: document.querySelector("#hotkeyCurrent"),
  hotkeyBinding: document.querySelector("#hotkeyBinding"),
  hotkeyPreset: document.querySelector("#hotkeyPreset"),
  hotkeyState: document.querySelector("#hotkeyState"),
  clearHotkeyButton: document.querySelector("#clearHotkeyButton"),
  captureHotkeyButton: document.querySelector("#captureHotkeyButton"),
  saveHotkeyButton: document.querySelector("#saveHotkeyButton"),
  shortcutList: document.querySelector("#shortcutList"),
  holdHint: document.querySelector("#holdHint"),
  breakdown: document.querySelector("#breakdown"),
  dictionary: document.querySelector("#dictionary"),
  dictionaryForm: document.querySelector("#dictionaryForm"),
  dictionaryState: document.querySelector("#dictionaryState"),
  offlineBanner: document.querySelector("#offlineBanner"),
  retryConnection: document.querySelector("#retryConnection"),
  toast: document.querySelector("#toast"),
  main: document.querySelector("#main"),
};

const player = new Audio();
player.preload = "none";

const MODE_META = {
  dictation: { label: "Dictation", icon: "i-mic" },
  note: { label: "Note", icon: "i-note" },
  meeting: { label: "Meeting", icon: "i-people" },
};

const STATUS_LABELS = {
  pasted: "Pasted",
  saved: "Saved",
  cancelled: "Cancelled",
  failed: "Failed",
};

applyShell();
bindEvents();
route();
renderSkeleton();
refresh();
startPolling();

/* ---------- Setup ---------- */

function detectPlatform() {
  const hint = `${navigator.userAgentData?.platform || ""} ${navigator.platform || ""} ${navigator.userAgent}`;
  return /mac/i.test(hint) ? "mac" : "linux";
}

function applyShell() {
  const params = new URLSearchParams(window.location.search);
  const native = params.get("shell") === "mac" || /Talkies(Mac|App)/.test(navigator.userAgent);
  if (native) {
    document.documentElement.dataset.shell = "mac";
  }
  if (params.has("vibrancy")) {
    document.documentElement.dataset.vibrancy = "";
  }
}

function bindEvents() {
  window.addEventListener("hashchange", route);
  nodes.refreshButton?.addEventListener("click", () => refresh());
  nodes.retryConnection?.addEventListener("click", () => refresh());
  nodes.searchInput?.addEventListener(
    "input",
    debounce(() => {
      state.query = nodes.searchInput.value;
      refreshHistory({ reset: true });
    }, 180),
  );
  nodes.searchInput?.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && nodes.searchInput.value) {
      event.preventDefault();
      nodes.searchInput.value = "";
      state.query = "";
      refreshHistory({ reset: true });
    }
  });
  nodes.statusFilter?.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-status]");
    if (button) {
      setStatusFilter(button.dataset.status);
    }
  });
  nodes.statusFilter?.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) {
      return;
    }
    const buttons = [...nodes.statusFilter.querySelectorAll("button")];
    const index = buttons.findIndex((button) => button.dataset.status === state.status);
    const next = buttons[(index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length];
    event.preventDefault();
    setStatusFilter(next.dataset.status);
    next.focus();
  });
  nodes.historyList?.addEventListener("click", (event) => handleHistoryClick(event));
  nodes.historyList?.addEventListener("keydown", (event) => handleEditorKeys(event));
  nodes.clearHotkeyButton?.addEventListener("click", () => {
    nodes.hotkeyBinding.value = "";
    nodes.hotkeyState.textContent = "Cleared. Choose or detect a key, then save.";
  });
  nodes.hotkeyPreset?.addEventListener("change", () => {
    if (nodes.hotkeyPreset.value) {
      nodes.hotkeyBinding.value = nodes.hotkeyPreset.value;
      nodes.hotkeyState.textContent = "Ready to save";
    }
  });
  nodes.captureHotkeyButton?.addEventListener("click", () => startHotkeyCapture());
  nodes.saveHotkeyButton?.addEventListener("click", () => saveHotkey());
  nodes.dictionaryForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const phrase = nodes.dictionaryForm.elements.phrase.value.trim();
    const replacement = nodes.dictionaryForm.elements.replacement.value.trim();
    await updateReplacement(phrase, replacement);
  });
  nodes.dictionary?.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-phrase]");
    if (button) {
      updateReplacement(button.dataset.phrase, null);
    }
  });
  document.addEventListener("keydown", (event) => {
    const typing = event.target.closest?.("input, textarea, select, [contenteditable]");
    if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      window.location.hash = "#history";
      nodes.searchInput?.focus();
    }
    if (event.key === "f" && (event.metaKey || event.ctrlKey) && currentView() === "history") {
      event.preventDefault();
      nodes.searchInput?.focus();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      poll();
    }
  });
  player.addEventListener("timeupdate", updatePlayerProgress);
  player.addEventListener("ended", () => {
    state.playingId = null;
    renderHistory();
  });
  player.addEventListener("error", () => {
    if (state.playingId !== null) {
      state.messages.set(state.playingId, { text: "This recording can’t be played.", tone: "error" });
      state.playingId = null;
      renderHistory();
    }
  });
}

function currentView() {
  const view = window.location.hash.replace("#", "");
  return ["history", "dictionary", "shortcuts", "settings"].includes(view) ? view : "history";
}

function route(event) {
  const view = currentView();
  if (event) {
    document.documentElement.dataset.navigated = "";
  }
  for (const panel of document.querySelectorAll("[data-view-panel]")) {
    panel.hidden = panel.dataset.viewPanel !== view;
  }
  for (const link of document.querySelectorAll(".nav-item")) {
    if (link.dataset.view === view) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }
  nodes.main?.scrollTo({ top: 0 });
}

/* ---------- Data ---------- */

async function refresh() {
  await Promise.all([
    refreshHealth(),
    refreshStats(),
    refreshSettings(),
    refreshHotkey(),
    refreshHistory(),
  ]);
}

function startPolling() {
  window.clearInterval(state.pollTimer);
  state.pollTimer = window.setInterval(() => {
    if (!document.hidden) {
      poll();
    }
  }, POLL_MS);
}

async function poll() {
  const wasOffline = state.offline;
  await refreshHealth();
  if (state.offline) {
    return;
  }
  if (wasOffline) {
    await refresh();
    return;
  }
  const before = state.lastCount;
  await refreshStats();
  if (before !== null && state.lastCount !== before) {
    await checkForNew();
  }
}

async function refreshHealth() {
  try {
    const response = await getJson("/api/health");
    state.service = response.service || {};
    setOffline(false);
    renderService();
    renderPermissions();
  } catch (error) {
    setOffline(true, error.message);
  }
}

function setOffline(offline, detail = "") {
  state.offline = offline;
  nodes.offlineBanner.hidden = !offline;
  if (offline) {
    const detail = document.querySelector("#offlineDetail");
    if (detail) {
      detail.replaceChildren(
        ...(state.platform === "mac"
          ? ["Open Talkies from Applications, or run ", code("talkies restart"), " in Terminal."]
          : ["Run ", code("talkies restart"), " in a terminal, then try again."]),
      );
    }
    nodes.serviceState.dataset.state = "offline";
    nodes.serviceState.querySelector(".service-text").textContent = "Not running";
    if (detail) {
      nodes.offlineBanner.title = detail;
    }
  }
}

function renderService() {
  const service = state.service || {};
  const platform = service.permissions ? "mac" : "hold_key" in service ? "linux" : state.platform;
  if (platform !== state.platform) {
    state.platform = platform;
    renderShortcuts();
  }
  let status = service.ok === false ? "offline" : service.state || "ready";
  let text = "Ready";
  if (service.ok === false) {
    text = service.error || "Unavailable";
  } else if (service.busy && status !== "recording") {
    status = "busy";
    text = "Transcribing…";
  } else if (status === "recording") {
    text = `Recording ${MODE_META[service.mode]?.label.toLowerCase() || ""}`.trim();
  } else if (service.model) {
    text = `Ready, ${service.model}`;
  }
  nodes.serviceState.dataset.state = status;
  nodes.serviceState.querySelector(".service-text").textContent = text;
}

async function refreshStats() {
  try {
    const response = await getJson("/api/stats");
    state.stats = response.stats || {};
  } catch (error) {
    if (!state.stats) {
      nodes.summary.textContent = "";
    }
    return;
  }
  const stats = state.stats;
  state.lastCount = Number(stats.count || stats.items || 0);
  renderSummary();
  renderBreakdown(stats.by_status || {});
  renderFilterCounts(stats.by_status || {});
  nodes.transcriptCount.textContent = state.lastCount ? formatNumber(state.lastCount) : "";
}

function renderSummary() {
  const stats = state.stats || {};
  const today = Number(stats.words_today || 0);
  const week = Number(stats.words_week || 0);
  const wpm = Number(stats.words_per_minute || 0);
  const count = Number(stats.count || 0);
  nodes.summary.replaceChildren();
  nodes.summary.closest(".history-head").hidden = count === 0;
  if (count === 0) {
    return;
  }
  if (today > 0) {
    nodes.summary.append(
      strong(formatNumber(today), "wordsToday"),
      ` ${today === 1 ? "word" : "words"} today, `,
      strong(formatNumber(week), "wordsWeek"),
      " this week.",
    );
  } else {
    nodes.summary.append(
      "Nothing dictated yet today. ",
      strong(formatNumber(week), "wordsWeek"),
      ` ${week === 1 ? "word" : "words"} this week.`,
    );
  }
  const sub = document.createElement("span");
  sub.className = "summary-sub";
  if (wpm) {
    const factor = wpm / TYPING_WPM;
    sub.append(
      "You speak at ",
      strong(`${wpm} wpm`, "wpm"),
      factor >= 1.5
        ? `, about ${factor.toFixed(1)}× faster than typing.`
        : ".",
    );
    sub.title = "Measured only on recordings with a reliable duration. Typing is taken as 40 wpm.";
  } else {
    sub.append("Your speaking pace appears after a few timed dictations.");
  }
  nodes.summary.append(sub);
}

function renderFilterCounts(byStatus) {
  const total = Object.values(byStatus).reduce((sum, value) => sum + Number(value || 0), 0);
  for (const button of nodes.statusFilter.querySelectorAll("button")) {
    const key = button.dataset.status;
    const value = key ? Number(byStatus[key] || 0) : total;
    let count = button.querySelector(".count");
    if (!count) {
      count = document.createElement("span");
      count.className = "count";
      button.append(count);
    }
    count.textContent = value ? formatNumber(value) : "";
    button.hidden = Boolean(key) && !value && state.status !== key && (key === "failed" || key === "cancelled");
  }
}

function setStatusFilter(value) {
  state.status = value;
  for (const button of nodes.statusFilter.querySelectorAll("button")) {
    button.setAttribute("aria-checked", String(button.dataset.status === value));
    button.tabIndex = button.dataset.status === value ? 0 : -1;
  }
  refreshHistory({ reset: true });
}

async function refreshSettings() {
  try {
    const response = await getJson("/api/settings");
    const settings = response.settings || {};
    nodes.modelSetting.textContent = settings.model || "–";
    nodes.pasteSetting.textContent = valueLabel(settings.paste);
    nodes.audioSetting.textContent =
      settings.keep_dictation_audio === null || settings.keep_dictation_audio === undefined
        ? "–"
        : settings.keep_dictation_audio
          ? "Kept for review"
          : "Deleted after transcription";
    renderDictionary(settings.replacements || []);
  } catch (error) {
    nodes.dictionaryState.textContent = error.message;
  }
}

function renderPermissions() {
  const service = state.service || {};
  nodes.engineSetting.textContent = service.model_loaded
    ? `Loaded${service.backend ? `, ${service.backend}` : ""}`
    : "Loads on first use";
  const permissions = service.permissions;
  nodes.permissionsGroup.hidden = !permissions;
  if (!permissions) {
    return;
  }
  const labels = {
    accessibility: ["Accessibility", "Lets Talkies paste at your cursor"],
    input_monitoring: ["Input Monitoring", "Lets Talkies hear the talk key"],
  };
  nodes.permissions.replaceChildren();
  for (const [key, granted] of Object.entries(permissions)) {
    const [label, purpose] = labels[key] || [titleCase(key.replace(/_/g, " ")), ""];
    const row = document.createElement("div");
    row.className = "row";
    const dt = document.createElement("dt");
    dt.textContent = label;
    if (purpose) {
      dt.title = purpose;
    }
    const dd = document.createElement("dd");
    dd.append(
      icon(granted ? "i-check" : "i-alert", granted ? "ok" : "warn"),
      granted ? "Allowed" : "Needed. Open System Settings → Privacy & Security",
    );
    row.append(dt, dd);
    nodes.permissions.append(row);
  }
}

/* ---------- Hotkey ---------- */

async function refreshHotkey() {
  if (!nodes.hotkeyBinding) {
    return;
  }
  try {
    const response = await getJson("/api/hotkey");
    renderHotkey(response);
  } catch (error) {
    nodes.hotkeyCurrent.replaceChildren();
    nodes.hotkeyState.textContent = `Talk key unavailable: ${error.message}`;
    renderShortcuts();
  }
}

function renderHotkey(payload) {
  const info = payload.hotkey || payload;
  const binding = info.binding || "";
  const recommendation = info.recommendation || "";
  const reason = info.recommendation_reason || "";
  const presets = info.presets || (Array.isArray(info.available) ? info.available : []);
  state.hotkey = info;
  if (binding === "Fn" || presets.some((item) => item?.binding === "Fn")) {
    state.platform = "mac";
  } else if (state.service && !state.service.permissions && "hold_key" in state.service) {
    state.platform = "linux";
  }
  renderHotkeyPresets(presets);
  nodes.hotkeyCurrent.replaceChildren(keyCaps(binding || "", { size: "sm" }));
  if (!binding) {
    nodes.hotkeyCurrent.textContent = "Not set";
  }
  nodes.hotkeyBinding.value = binding;
  nodes.hotkeyState.textContent = info.available === false && reason
    ? reason
    : recommendation && recommendation !== binding
      ? `Suggested: ${recommendation}. ${reason}`.trim()
      : reason || "";
  renderShortcuts();
}

function renderHotkeyPresets(available) {
  if (!Array.isArray(available) || available.length === 0) {
    return;
  }
  const current = nodes.hotkeyPreset.value;
  const options = [new Option("Choose a key", "")];
  for (const item of available) {
    if (typeof item === "string") {
      options.push(new Option(item, item));
    } else if (item?.binding) {
      options.push(new Option(item.label || item.binding, item.binding));
    }
  }
  nodes.hotkeyPreset.replaceChildren(...options);
  if (current && options.some((option) => option.value === current)) {
    nodes.hotkeyPreset.value = current;
  }
}

async function startHotkeyCapture() {
  clearHotkeyCaptureTimer();
  nodes.captureHotkeyButton.disabled = true;
  nodes.hotkeyState.textContent = "Press the key you want to use";
  try {
    const response = await sendJson("/api/hotkey/capture", "POST", {});
    const capture = response.capture || response;
    if (capture.error || capture.supported === false) {
      throw new Error(capture.error || "Key detection isn’t supported in this session");
    }
    const done = renderHotkeyCapture(capture);
    if (done) {
      nodes.captureHotkeyButton.disabled = false;
    } else {
      state.hotkeyCaptureTimer = window.setInterval(pollHotkeyCapture, 700);
    }
  } catch (error) {
    nodes.hotkeyState.textContent = `Can’t detect keys: ${error.message}`;
    nodes.captureHotkeyButton.disabled = false;
  }
}

async function pollHotkeyCapture() {
  try {
    const response = await getJson("/api/hotkey/capture");
    const done = renderHotkeyCapture(response.capture || response);
    if (done) {
      clearHotkeyCaptureTimer();
      nodes.captureHotkeyButton.disabled = false;
    }
  } catch (error) {
    clearHotkeyCaptureTimer();
    nodes.hotkeyState.textContent = `Detection stopped: ${error.message}`;
    nodes.captureHotkeyButton.disabled = false;
  }
}

function renderHotkeyCapture(payload) {
  const status = payload.state || payload.status || "waiting";
  const binding = payload.binding || "";
  if (binding) {
    nodes.hotkeyBinding.value = binding;
    nodes.hotkeyState.textContent = `Detected ${describeBinding(binding)}. Save to use it.`;
    return true;
  }
  if (status === "error" || payload.supported === false) {
    nodes.hotkeyState.textContent =
      payload.error || payload.message || "Key detection isn’t supported in this session";
    return true;
  }
  if (status === "timeout") {
    nodes.hotkeyState.textContent = "No key press detected. Try again.";
    return true;
  }
  nodes.hotkeyState.textContent = payload.message || "Waiting for a key press";
  return false;
}

async function saveHotkey() {
  const binding = nodes.hotkeyBinding.value.trim();
  if (!binding) {
    nodes.hotkeyState.textContent = "Choose a key before saving";
    return;
  }
  nodes.saveHotkeyButton.disabled = true;
  nodes.hotkeyState.textContent = "Saving";
  try {
    const response = await sendJson("/api/hotkey", "PUT", { binding });
    renderHotkey(response);
    nodes.hotkeyPreset.value = "";
    nodes.hotkeyState.textContent = "Saved";
    showToast(`Talk key set to ${describeBinding(binding)}`);
  } catch (error) {
    nodes.hotkeyState.textContent = error.message;
  } finally {
    nodes.saveHotkeyButton.disabled = false;
  }
}

function clearHotkeyCaptureTimer() {
  if (state.hotkeyCaptureTimer) {
    window.clearInterval(state.hotkeyCaptureTimer);
    state.hotkeyCaptureTimer = null;
  }
}

/* ---------- Keys and shortcuts ---------- */

const MAC_KEYS = {
  Fn: "fn",
  Control_L: "⌃ control",
  Control_R: "right ⌃",
  Alt_L: "⌥ option",
  Alt_R: "right ⌥",
  Super_L: "⌘ command",
  Super_R: "right ⌘",
  Shift_L: "⇧ shift",
  Shift_R: "right ⇧",
  Caps_Lock: "⇪ caps lock",
  Escape: "esc",
  space: "space",
  Hyper_L: "hyper",
};

const LINUX_KEYS = {
  Control_L: "Ctrl",
  Control_R: "Right Ctrl",
  Alt_L: "Alt",
  Alt_R: "Right Alt",
  Super_L: "Super",
  Super_R: "Right Super",
  Shift_L: "Shift",
  Shift_R: "Right Shift",
  Caps_Lock: "Caps Lock",
  Hyper_L: "Hyper",
  Escape: "Esc",
  space: "Space",
};

function keyLabel(part) {
  const table = state.platform === "mac" ? MAC_KEYS : LINUX_KEYS;
  return table[part] || part.replace(/_/g, " ");
}

function describeBinding(binding) {
  return String(binding || "")
    .split("+")
    .filter(Boolean)
    .map(keyLabel)
    .join(" + ");
}

function keyCaps(binding, { size = "lg" } = {}) {
  const wrap = document.createElement("span");
  wrap.className = "keys";
  const parts = Array.isArray(binding) ? binding : String(binding || "").split("+").filter(Boolean);
  for (const part of parts) {
    const cap = document.createElement("kbd");
    cap.className = size === "lg" ? "cap cap-lg" : "cap";
    cap.textContent = Array.isArray(binding) ? part : keyLabel(part);
    wrap.append(cap);
  }
  return wrap;
}

function renderShortcuts() {
  const binding = state.hotkey?.binding || (state.platform === "mac" ? "Fn" : "Control_R");
  const holdName = describeBinding(binding);
  const mac = state.platform === "mac";
  const rows = [
    {
      keys: keyCaps(binding),
      hold: true,
      title: "Dictate",
      text: "Hold, speak, then let go. Your words are pasted at the cursor.",
    },
    mac
      ? {
          keys: keyCaps([keyLabel(binding.split("+")[0]), "space"]),
          title: "Hands-free",
          text: `Press space while holding ${holdName} to keep listening. Press ${holdName} again to finish.`,
        }
      : {
          keys: keyCaps(binding),
          double: true,
          title: "Hands-free",
          text: `Double-tap ${holdName} to keep listening. Press it again to finish.`,
        },
  ];
  if (mac) {
    rows.push(
      {
        keys: keyCaps(["esc"]),
        title: "Cancel",
        text: "Stops without pasting. The recording stays in History.",
      },
      {
        keys: keyCaps(["⌃", "⌘", "V"]),
        title: "Paste last transcript",
        text: "Pastes your most recent dictation again.",
      },
      {
        keys: keyCaps(["⌃", "⌘", "C"]),
        title: "Copy last transcript",
        text: "Puts your most recent dictation on the clipboard.",
      },
    );
  } else {
    rows.push({
      keys: keyCaps(["Cancel"]),
      title: "Cancel",
      text: "Use Cancel on the recording overlay. The recording stays in History.",
    });
  }
  nodes.shortcutList.replaceChildren(
    ...rows.map((row) => {
      const item = document.createElement("div");
      item.className = "shortcut";
      const keys = document.createElement("div");
      keys.className = "keys";
      keys.append(row.keys);
      if (row.hold || row.double) {
        const label = document.createElement("span");
        label.className = "hold-label";
        label.textContent = row.hold ? "hold" : "double-tap";
        keys.append(label);
      }
      const copy = document.createElement("div");
      const title = document.createElement("h3");
      title.textContent = row.title;
      const text = document.createElement("p");
      text.textContent = row.text;
      copy.append(title, text);
      item.append(keys, copy);
      return item;
    }),
  );
  nodes.holdHint.replaceChildren("Hold ", keyCaps(binding, { size: "sm" }), " to dictate");
  if (state.loaded && state.items.length === 0 && state.lastCount === 0) {
    renderHistory();
  }
}

/* ---------- History ---------- */

function renderSkeleton() {
  nodes.historyList.replaceChildren(
    ...[0, 1, 2].map(() => {
      const row = document.createElement("div");
      row.className = "skeleton-entry";
      row.innerHTML =
        '<span class="skeleton"></span><div><span class="skeleton"></span><span class="skeleton" style="width:70%"></span></div>';
      return row;
    }),
  );
}

async function refreshHistory({ reset = false, append = false } = {}) {
  if (reset) {
    state.items = [];
    state.hasMore = false;
    state.nextBeforeId = null;
    state.feedError = "";
    state.editingIds.clear();
    state.drafts.clear();
    state.messages.clear();
  }
  if (append && state.loadingMore) {
    return;
  }
  const params = historyParams();
  if (append && state.nextBeforeId) {
    params.set("before_id", String(state.nextBeforeId));
  }
  state.loadingMore = append;
  state.feedError = "";
  if (append) {
    renderHistory();
  }
  try {
    const response = await getJson(`/api/history?${params}`);
    const items = response.items || [];
    state.items = append ? [...state.items, ...items] : items;
    state.hasMore = Boolean(response.has_more);
    state.nextBeforeId = response.next_before_id || null;
  } catch (error) {
    state.feedError = error.message;
  } finally {
    state.loaded = true;
    state.loadingMore = false;
    nodes.historyList.setAttribute("aria-busy", "false");
    renderHistory();
  }
}

function historyParams() {
  const params = new URLSearchParams({ limit: "30" });
  if (state.query) {
    params.set("query", state.query);
  }
  if (state.status) {
    params.set("status", state.status);
  }
  return params;
}

async function checkForNew() {
  if (state.editingIds.size > 0) {
    return;
  }
  try {
    const params = historyParams();
    params.set("limit", "10");
    const response = await getJson(`/api/history?${params}`);
    const known = new Map(state.items.map((item) => [item.id, item]));
    const top = state.items.reduce((max, item) => Math.max(max, item.id), 0);
    const incoming = response.items || [];
    const fresh = incoming.filter((item) => item.id > top);
    for (const item of incoming) {
      if (known.has(item.id)) {
        Object.assign(known.get(item.id), item);
      }
    }
    for (const item of fresh) {
      state.fresh.add(item.id);
    }
    state.items = [...fresh, ...state.items];
    renderHistory();
    window.setTimeout(() => {
      for (const item of fresh) {
        state.fresh.delete(item.id);
      }
    }, 2800);
  } catch {
    // The next poll tries again.
  }
}

function renderHistory() {
  const list = nodes.historyList;
  const toolbar = document.querySelector(".toolbar");
  const firstRun = state.loaded && state.items.length === 0 && !state.query && !state.status && state.lastCount === 0 && !state.feedError;
  toolbar.hidden = firstRun;
  list.replaceChildren();
  if (firstRun) {
    list.append(renderOnboarding());
    return;
  }
  if (state.items.length === 0) {
    list.append(renderEmptyResult());
    return;
  }
  let currentDay = null;
  let group = null;
  for (const item of state.items) {
    const day = dayKey(item.created_at);
    if (day !== currentDay) {
      currentDay = day;
      group = document.createElement("section");
      group.className = "day";
      const label = document.createElement("h2");
      label.className = "day-label";
      label.textContent = dayLabel(item.created_at);
      group.setAttribute("aria-label", label.textContent);
      group.append(label);
      list.append(group);
    }
    group.append(renderTranscriptCard(item));
  }
  if (state.feedError) {
    const error = document.createElement("p");
    error.className = "feed-error";
    error.setAttribute("role", "alert");
    error.textContent = state.feedError;
    list.append(error);
  }
  if (state.hasMore) {
    const more = document.createElement("button");
    more.type = "button";
    more.className = "button load-more";
    more.dataset.action = "load-more";
    more.disabled = state.loadingMore;
    more.textContent = state.loadingMore ? "Loading…" : "Show older";
    list.append(more);
  }
}

function renderOnboarding() {
  const binding = state.hotkey?.binding || (state.platform === "mac" ? "Fn" : "Control_R");
  const keyName = describeBinding(binding);
  const wrap = document.createElement("div");
  wrap.className = "onboarding";
  const demo = document.createElement("div");
  demo.className = "demo";
  demo.setAttribute("aria-hidden", "true");
  const key = document.createElement("div");
  key.className = "demo-key";
  key.textContent = keyName;
  if (keyName.length > 6) {
    key.style.fontSize = "14px";
  }
  if (binding === "Fn") {
    key.append(icon("i-globe"));
  }
  const wave = document.createElement("div");
  wave.className = "demo-wave";
  wave.innerHTML = "<i></i><i></i><i></i><i></i><i></i><i></i><i></i>";
  demo.append(key, wave);
  const title = document.createElement("h2");
  title.textContent = `Hold ${keyName} and say something.`;
  const text = document.createElement("p");
  text.textContent =
    "Click into any text field first. Let go, and your words are typed where your cursor is. Everything you dictate appears here, so you can fix or reuse it.";
  const privacy = document.createElement("p");
  privacy.className = "privacy";
  privacy.append(icon("i-lock"), "Transcribed on this device. Nothing is uploaded.");
  const link = document.createElement("a");
  link.href = "#shortcuts";
  link.className = "button";
  link.textContent = "See all shortcuts";
  wrap.append(demo, title, text, link, privacy);
  return wrap;
}

function renderEmptyResult() {
  const empty = document.createElement("div");
  empty.className = "empty";
  if (state.feedError) {
    const title = document.createElement("strong");
    title.textContent = "History couldn’t be loaded.";
    const text = document.createElement("p");
    text.textContent = state.feedError;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "button";
    retry.textContent = "Try again";
    retry.addEventListener("click", () => refreshHistory({ reset: true }));
    empty.append(title, text, retry);
    return empty;
  }
  const title = document.createElement("strong");
  const filter = state.status ? STATUS_LABELS[state.status]?.toLowerCase() : "";
  title.textContent = state.query
    ? `Nothing ${filter ? `${filter} ` : ""}matches “${state.query}”.`
    : `No ${filter || ""} transcripts.`.replace("  ", " ");
  const text = document.createElement("p");
  text.textContent = state.query
    ? "Search looks through the text of every transcript. Try a shorter phrase."
    : "Choose All to see everything.";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "button";
  clear.textContent = "Show all transcripts";
  clear.addEventListener("click", () => {
    nodes.searchInput.value = "";
    state.query = "";
    setStatusFilter("");
  });
  empty.append(title, text, clear);
  return empty;
}

function renderTranscriptCard(item) {
  const card = document.createElement("article");
  card.className = "entry transcript-card";
  card.dataset.id = String(item.id);
  card.dataset.status = item.status;
  if (state.fresh.has(item.id)) {
    card.classList.add("is-fresh");
  }
  const editing = state.editingIds.has(item.id);

  const gutter = document.createElement("div");
  gutter.className = "entry-gutter";
  const time = document.createElement("time");
  time.dateTime = item.created_at;
  time.textContent = formatTime(item.created_at);
  time.title = formatDate(item.created_at);
  gutter.append(time);
  if (item.mode !== "dictation") {
    const meta = MODE_META[item.mode] || { label: titleCase(item.mode), icon: "i-note" };
    const mode = document.createElement("span");
    mode.className = "entry-mode";
    mode.append(icon(meta.icon), meta.label);
    gutter.append(mode);
  }

  const body = document.createElement("div");
  body.className = "entry-body transcript-body";
  if (editing) {
    const editor = document.createElement("div");
    editor.className = "editor";
    const label = document.createElement("label");
    label.className = "sr-only";
    label.htmlFor = `transcript-${item.id}`;
    label.textContent = "Transcript text";
    const textarea = document.createElement("textarea");
    textarea.id = `transcript-${item.id}`;
    textarea.className = "transcript-editor";
    textarea.spellcheck = true;
    textarea.value = state.drafts.get(item.id) ?? item.text ?? "";
    textarea.addEventListener("input", () => {
      state.drafts.set(item.id, textarea.value);
      autosizeTextarea(textarea);
    });
    editor.append(label, textarea);
    body.append(editor);
    queueMicrotask(() => {
      autosizeTextarea(textarea);
      if (document.activeElement?.closest(".transcript-card") === card || !document.activeElement || document.activeElement === document.body) {
        textarea.focus();
      }
    });
  } else if (compactText(item.text)) {
    const text = document.createElement("p");
    text.className = "entry-text transcript-text";
    text.textContent = item.text;
    body.append(text);
  } else if (item.status === "failed") {
    const error = document.createElement("p");
    error.className = "entry-error";
    let reason = String(item.metadata?.error || "Transcription failed").trim();
    if (!/[.!?]$/.test(reason)) {
      reason += ".";
    }
    if (item.audio_path && !/audio/i.test(reason)) {
      reason += " The audio was kept, so you can try again.";
    }
    error.append(icon("i-alert"), reason);
    body.append(error);
  } else {
    const empty = document.createElement("p");
    empty.className = "entry-text is-empty";
    empty.textContent = item.audio_path
      ? "No speech was detected. The audio is kept below."
      : "No speech was detected.";
    body.append(empty);
  }

  const foot = document.createElement("div");
  foot.className = "entry-foot";
  const tag = document.createElement("span");
  tag.className = `tag tag-${item.status}`;
  tag.textContent = STATUS_LABELS[item.status] || titleCase(item.status);
  const meta = document.createElement("span");
  meta.className = "entry-meta";
  const appName = item.app_name || item.metadata?.app_name;
  if (appName) {
    meta.append(span(`in ${appName}`));
  }
  if (item.words) {
    meta.append(span(wordLabel(item)));
  }
  if (item.duration_seconds) {
    meta.append(span(formatDuration(item.duration_seconds)));
  }
  foot.append(tag, meta);
  if (item.audio_path) {
    foot.append(renderPlayer(item));
  }
  foot.append(renderActions(item, editing));
  body.append(foot);

  const message = document.createElement("p");
  message.className = "entry-state";
  message.setAttribute("role", "status");
  message.setAttribute("aria-live", "polite");
  const note = state.messages.get(item.id);
  message.textContent = typeof note === "object" && note ? note.text : note || "";
  if (note?.tone) {
    message.dataset.tone = note.tone;
  }
  body.append(message);

  card.append(gutter, body);
  return card;
}

function renderActions(item, editing) {
  const actions = document.createElement("div");
  actions.className = "entry-actions transcript-actions";
  if (editing) {
    const hint = document.createElement("span");
    hint.className = "editor-hint";
    hint.textContent = state.platform === "mac" ? "⌘↩ to save" : "Ctrl+Enter to save";
    actions.append(
      hint,
      textButton("discard", "Discard"),
      textButton("edit", "Save", { primary: true }),
    );
    return actions;
  }
  if (item.status === "failed" && item.audio_path) {
    actions.append(textButton("retry", "Retry transcription", { primary: true, iconId: "i-retry" }));
  }
  if (compactText(item.text)) {
    const copied = state.copiedId === item.id;
    actions.append(
      iconButton("copy", copied ? "Copied" : "Copy to clipboard", copied ? "i-check" : "i-copy"),
    );
    actions.append(iconButton("edit", "Edit text", "i-pencil"));
  }
  actions.append(
    item.status === "cancelled"
      ? iconButton("status", "Restore", "i-undo")
      : iconButton("status", "Mark cancelled", "i-ban"),
  );
  return actions;
}

function renderPlayer(item) {
  const wrap = document.createElement("span");
  const active = state.playingId === item.id;
  wrap.className = active ? "player is-active" : "player";
  const button = iconButton("play", active ? "Pause recording" : "Play recording", active ? "i-pause" : "i-play");
  const track = document.createElement("span");
  track.className = "player-track";
  track.append(document.createElement("span"));
  wrap.append(button, track);
  return wrap;
}

function iconButton(action, label, iconId) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "icon-button";
  button.dataset.action = action;
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon(iconId));
  return button;
}

function textButton(action, label, { primary = false, iconId = null } = {}) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = primary ? "button button-primary" : "button";
  button.dataset.action = action;
  if (iconId) {
    button.append(icon(iconId));
  }
  button.append(label);
  return button;
}

async function handleHistoryClick(event) {
  const button = event.target.closest("button[data-action]");
  if (!button) {
    return;
  }
  if (button.dataset.action === "load-more") {
    await refreshHistory({ append: true });
    return;
  }
  const card = button.closest(".transcript-card");
  const item = state.items.find((candidate) => String(candidate.id) === card?.dataset.id);
  if (!item) {
    return;
  }
  const action = button.dataset.action;
  if (action === "retry") {
    await retrySelected(item);
  } else if (action === "copy") {
    await pasteSelected(item);
  } else if (action === "play") {
    togglePlayback(item);
  } else if (action === "status") {
    await setSelectedStatus(item, item.status === "cancelled" ? "saved" : "cancelled");
  } else if (action === "edit") {
    if (state.editingIds.has(item.id)) {
      const editor = card.querySelector(".transcript-editor");
      const text = editor?.value || "";
      state.drafts.set(item.id, text);
      await saveCorrection(item, text);
    } else {
      state.editingIds.add(item.id);
      state.drafts.set(item.id, item.text || "");
      state.messages.delete(item.id);
      renderHistory();
    }
  } else if (action === "discard") {
    discardEdit(item);
  }
}

function handleEditorKeys(event) {
  const editor = event.target.closest(".transcript-editor");
  if (!editor) {
    return;
  }
  const card = editor.closest(".transcript-card");
  const item = state.items.find((candidate) => String(candidate.id) === card?.dataset.id);
  if (!item) {
    return;
  }
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    state.drafts.set(item.id, editor.value);
    saveCorrection(item, editor.value);
  } else if (event.key === "Escape") {
    event.preventDefault();
    discardEdit(item);
  }
}

function discardEdit(item) {
  state.editingIds.delete(item.id);
  state.drafts.delete(item.id);
  state.messages.set(item.id, "Edit discarded");
  renderHistory();
  focusAction(item.id, "edit");
}

function focusAction(id, action) {
  nodes.historyList
    .querySelector(`.transcript-card[data-id="${id}"] button[data-action="${action}"]`)
    ?.focus();
}

function togglePlayback(item) {
  if (state.playingId === item.id) {
    player.pause();
    state.playingId = null;
  } else {
    player.pause();
    player.src = `/api/transcripts/${item.id}/audio`;
    state.playingId = item.id;
    player.play().catch(() => {
      state.messages.set(item.id, { text: "This recording can’t be played.", tone: "error" });
      state.playingId = null;
      renderHistory();
    });
  }
  renderHistory();
  focusAction(item.id, "play");
}

function updatePlayerProgress() {
  if (state.playingId === null || !player.duration) {
    return;
  }
  const track = nodes.historyList.querySelector(
    `.transcript-card[data-id="${state.playingId}"] .player-track`,
  );
  track?.style.setProperty("--progress", String(player.currentTime / player.duration));
}

function autosizeTextarea(editor) {
  editor.style.height = "auto";
  editor.style.height = `${Math.max(editor.scrollHeight + 2, 120)}px`;
}

/* ---------- Settings, breakdown, dictionary ---------- */

function renderBreakdown(statuses) {
  nodes.breakdown.replaceChildren();
  const entries = Object.entries(statuses);
  const total = entries.reduce((sum, [, count]) => sum + Number(count || 0), 0);
  nodes.historyTotal.textContent = total ? `${formatNumber(total)} in total` : "";
  if (entries.length === 0) {
    const row = document.createElement("div");
    row.className = "row breakdown-row";
    const dt = document.createElement("dt");
    dt.textContent = "Nothing recorded yet";
    row.append(dt, document.createElement("dd"));
    nodes.breakdown.append(row);
    return;
  }
  const order = ["pasted", "saved", "cancelled", "failed"];
  entries.sort(([a], [b]) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);
  for (const [status, count] of entries) {
    const row = document.createElement("div");
    row.className = "row breakdown-row";
    const label = document.createElement("dt");
    const tag = document.createElement("span");
    tag.className = `tag tag-${status}`;
    tag.textContent = STATUS_LABELS[status] || titleCase(status);
    label.append(tag);
    const value = document.createElement("dd");
    value.textContent = formatNumber(count);
    row.append(label, value);
    nodes.breakdown.append(row);
  }
}

function renderDictionary(replacements) {
  nodes.dictionary.replaceChildren();
  nodes.dictionaryCount.textContent = replacements.length ? String(replacements.length) : "";
  if (replacements.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty";
    const title = document.createElement("strong");
    title.textContent = "No replacements yet.";
    const text = document.createElement("p");
    text.textContent = "Add a name, acronym or term Talkies gets wrong, and it’s fixed in every future transcript.";
    empty.append(title, text);
    nodes.dictionary.append(empty);
    return;
  }
  for (const entry of replacements) {
    const row = document.createElement("div");
    row.className = "dictionary-row";
    row.setAttribute("role", "listitem");
    const phrase = document.createElement("span");
    phrase.className = "spoken";
    phrase.textContent = entry.phrase;
    const arrow = icon("i-arrow", "arrow");
    arrow.setAttribute("aria-label", "becomes");
    const replacement = document.createElement("span");
    replacement.className = "written";
    replacement.textContent = entry.replacement;
    const remove = iconButton("remove", `Remove ${entry.phrase}`, "i-x");
    remove.className = "icon-button remove-replacement";
    remove.dataset.phrase = entry.phrase;
    row.append(phrase, arrow, replacement, remove);
    nodes.dictionary.append(row);
  }
}

async function updateReplacement(phrase, replacement) {
  try {
    const response = await sendJson("/api/replacements", "POST", { phrase, replacement });
    renderDictionary(response.settings.replacements || []);
    nodes.dictionaryState.textContent =
      replacement === null ? `Removed “${phrase}”` : `Saved. “${phrase}” now becomes “${replacement}”.`;
    if (replacement !== null) {
      nodes.dictionaryForm.reset();
      nodes.dictionaryForm.elements.phrase.focus();
    }
  } catch (error) {
    nodes.dictionaryState.textContent = error.message;
  }
}

/* ---------- Transcript actions ---------- */

async function saveCorrection(item, text) {
  state.messages.set(item.id, "Saving");
  try {
    const response = await sendJson(`/api/transcripts/${item.id}`, "PATCH", {
      text,
    });
    state.editingIds.delete(item.id);
    state.drafts.delete(item.id);
    state.messages.set(response.item.id, "Saved");
    updateSelected(response.item);
    focusAction(item.id, "edit");
    await refreshStats();
  } catch (error) {
    state.messages.set(item.id, { text: error.message, tone: "error" });
    renderHistory();
  }
}

async function setSelectedStatus(item, status) {
  state.messages.set(item.id, status === "cancelled" ? "Marking cancelled" : "Restoring");
  renderHistory();
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/status`, "POST", {
      status,
    });
    state.messages.set(response.item.id, status === "cancelled" ? "Marked cancelled" : "Restored");
    updateSelected(response.item);
    focusAction(item.id, "status");
    await refreshStats();
  } catch (error) {
    state.messages.set(item.id, { text: error.message, tone: "error" });
    renderHistory();
  }
}

async function retrySelected(item) {
  state.messages.set(item.id, "Transcribing. Long recordings can take a minute.");
  renderHistory();
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/retry`, "POST", {});
    const words = response.item.words || 0;
    state.messages.set(
      response.item.id,
      words ? `Transcribed ${words} words. Use Copy to paste it.` : "No speech detected",
    );
    updateSelected(response.item);
    await refreshStats();
  } catch (error) {
    state.messages.set(item.id, { text: error.message, tone: "error" });
    renderHistory();
  }
}

async function pasteSelected(item) {
  state.messages.set(item.id, "Copying");
  renderHistory();
  try {
    await sendJson(`/api/transcripts/${item.id}/paste`, "POST", {});
    state.messages.set(item.id, "Copied. Paste in your app.");
    state.copiedId = item.id;
    renderHistory();
    focusAction(item.id, "copy");
    showToast(`Copied. Paste anywhere with ${state.platform === "mac" ? "⌘V" : "Ctrl+V"}.`);
    window.setTimeout(() => {
      if (state.copiedId === item.id) {
        state.copiedId = null;
        const button = nodes.historyList.querySelector(
          `.transcript-card[data-id="${item.id}"] button[data-action="copy"]`,
        );
        if (button) {
          button.replaceChildren(icon("i-copy"));
          button.title = "Copy to clipboard";
          button.setAttribute("aria-label", "Copy to clipboard");
        }
      }
    }, 1800);
  } catch (error) {
    state.messages.set(item.id, { text: error.message, tone: "error" });
    renderHistory();
  }
}

function updateSelected(item) {
  const index = state.items.findIndex((candidate) => candidate.id === item.id);
  if (index >= 0) {
    state.items[index] = item;
  }
  renderHistory();
}

/* ---------- Toast ---------- */

let toastTimer = null;

function showToast(text, tone = "ok") {
  window.clearTimeout(toastTimer);
  nodes.toast.hidden = false;
  nodes.toast.dataset.tone = tone;
  nodes.toast.replaceChildren(icon(tone === "ok" ? "i-check" : "i-alert"), text);
  // Restart the entrance animation for consecutive toasts.
  nodes.toast.style.animation = "none";
  void nodes.toast.offsetWidth;
  nodes.toast.style.animation = "";
  toastTimer = window.setTimeout(() => {
    nodes.toast.hidden = true;
  }, 2400);
}

/* ---------- HTTP ---------- */

async function getJson(path) {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  return readResponse(response);
}

async function sendJson(path, method, body) {
  const response = await fetch(path, {
    method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  return readResponse(response);
}

async function readResponse(response) {
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`Talkies returned an unexpected response (HTTP ${response.status})`);
  }
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `HTTP ${response.status}`);
  }
  return payload;
}

/* ---------- Helpers ---------- */

function icon(id, className = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", className ? `icon ${className}` : "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${id}`);
  svg.append(use);
  return svg;
}

function strong(text, id) {
  const node = document.createElement("strong");
  node.textContent = text;
  if (id) {
    node.id = id;
  }
  return node;
}

function code(text) {
  const node = document.createElement("code");
  node.textContent = text;
  return node;
}

function span(text) {
  const node = document.createElement("span");
  node.textContent = text;
  return node;
}

function debounce(callback, delay) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => callback(...args), delay);
  };
}

function compactText(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

function wordLabel(item) {
  const words = Number(item?.words || 0);
  return `${formatNumber(words)} ${words === 1 ? "word" : "words"}`;
}

function parseDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function dayKey(value) {
  const date = parseDate(value);
  return date ? date.toDateString() : "unknown";
}

function dayLabel(value) {
  const date = parseDate(value);
  if (!date) {
    return "Earlier";
  }
  const today = new Date();
  const start = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(today) - start(date)) / 86_400_000);
  if (days === 0) {
    return "Today";
  }
  if (days === 1) {
    return "Yesterday";
  }
  return date.toLocaleDateString([], {
    weekday: days < 7 ? "long" : "short",
    month: "long",
    day: "numeric",
    year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
  });
}

function formatTime(value) {
  const date = parseDate(value);
  if (!date) {
    return "–";
  }
  return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function formatDate(value) {
  const date = parseDate(value);
  if (!date) {
    return value || "–";
  }
  return date.toLocaleString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const minutes = Math.floor(total / 60);
  const rest = String(total % 60).padStart(2, "0");
  return `${minutes}:${rest}`;
}

function formatNumber(value) {
  return new Intl.NumberFormat().format(value);
}

function valueLabel(value) {
  if (value === true) {
    return "On";
  }
  if (value === false) {
    return "Off";
  }
  return "–";
}

function titleCase(value) {
  return String(value).replace(/(^|\s)\S/g, (letter) => letter.toUpperCase());
}
