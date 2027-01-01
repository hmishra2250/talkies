"use strict";

/* Settings: a list of panes with a search over it, and one pane beside them (settings-find.js
   searches, and takes links to their row). A pane is a list of groups, [title, rows, note, whole];
   its first has no title when the pane's own name says it. Each row carries a name of its own that
   never changes (data-row; a setting's is its key), so a link, the palette and a search find it.
   "whole": a search that finds one of the group's rows shows them all, since their buttons open a
   form in it. */

const PANES = [
  ["general", "General", "gear"],
  ["speech", "Speech", "mic"],
  ["cleanup", "Cleanup", "tidy"],
  ["rewriting", "Rewriting", "pen"],
  ["keys", "Keys", "kbd"],
  ["meetings", "Meetings", "people"],
  ["connections", "Connections", "link"],
  ["privacy", "Privacy", "lock"],
  ["advanced", "Advanced", "chip"],
];
Object.assign(IC, {
  tidy: '<path d="M4 6.5h16M4 12h10M4 17.5h7"/><path d="m15.5 17 2 2 3.5-4"/>',
  pen: '<path d="M4 20l1-4.5L16 4.5a1.8 1.8 0 0 1 2.6 0l.9.9a1.8 1.8 0 0 1 0 2.6L8.5 19z"/><path d="m14 6.5 3.5 3.5"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3A4 4 0 0 0 13 5.3l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
  chip: '<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/><path d="M10 3.5v3M14 3.5v3M10 17.5v3M14 17.5v3M3.5 10h3M3.5 14h3M17.5 10h3M17.5 14h3"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11.3v5M12 8h.01"/>',
});

const PANE_KEY = "talkies.pane"; // the pane last open, so Settings opens where it was left
// query: what is searched for. land: the row a link asked for, until Settings has loaded.
// more: the rows whose "i" is open.
S.set = { pane: "general", query: "", land: "", more: new Set() };
try {
  const last = window.localStorage.getItem(PANE_KEY);
  if (PANES.some(([id]) => id === last)) S.set.pane = last;
} catch {
  /* no storage: it opens at General */
}

const paneName = (id) => PANES.find((pane) => pane[0] === id)?.[1] || "";

function openPane(id) {
  if (!PANES.some((pane) => pane[0] === id)) return;
  S.set.pane = id;
  S.set.query = "";
  try {
    window.localStorage.setItem(PANE_KEY, id);
  } catch {
    /* no storage */
  }
  if (S.page !== "settings") return;
  updatePage();
  nodes.scroller.scrollTop = 0;
}

/* What is in each pane. A switch says which group it belongs to itself (SWITCHES). */
const PANE_GROUPS = {
  general: (c) => [
    ["", [helpRow(), setupRow(), textSizeRow(), backgroundRow(c.settings), ...c.opt("your_name", "typing_wpm")]],
    S.update || "check_for_updates" in c.switches ? updatesGroup(c.switches) : null,
  ],
  speech: (c) => [
    // An older service has no pickers: the model as text, as before.
    ["", [...speechStatusRows(), ...(S.speech ? speechRows(S.speech, c.service, modelLoaded(c.service)) : S.speechError ? [] : [plainModelRow(c.settings, c.service)])]],
    ["While you speak", [...c.sw("dictate"), ...c.opt("finish_when_quiet", "other_sound", "max_dictation_minutes"), pillRow()]],
    ["Where your words go", landingRows(c.switches, c.options)],
  ],
  cleanup: (c) => {
    const level = cleanupSettings(c.settings);
    const shadow = shadowGroup(c.settings);
    return [
      level || ["", c.sw("cleanup")], // an older service: the switches themselves
      ["How it is written", c.sw("written")],
      ["What you can tell it", c.sw("say")],
      ["Names and fixes", c.sw("names")],
      ["When you dictate code", [...codingRows(), ...c.sw("code")]],
      shadow && ["A second opinion", shadow[1], shadow[2]],
    ];
  },
  rewriting: (c) => [editGroup(c.settings), styleGroup(c.settings), rewriteGroup(c.settings), transformsGroup(c.settings)],
  keys: (c) => [
    ["", [...talkKeyRows(c.service), ...c.sw("keys"), ...c.opt("correct_key", ...(mac() ? ["note_key", "panel_key", "pause_key", "agent_key", "talk_button"] : ["talk_button"])), ...commandKeyRow(c.options)]],
    readAloudGroup(c.options),
  ],
  meetings: (c) => [
    ["", [...c.opt("meeting_detection"), ...calendarDetectionNote(c.settings, c.options), ...c.opt("always_record"), ...c.sw("calls"), ...recentCallRows(c.settings)]],
    ["Dates and times", c.opt("meeting_timezone")],
    ...(mac() ? [["Call audio", soundAppRows(c.options)]] : []),
    ["Transcript", [...meetingModelRows(S.speech, c.service), ...c.sw("transcript")]],
    ["Who is speaking", voiceRows(c)],
    peopleGroup(),
    ["Finding answers", c.sw("finding")],
    notesGroup(c.settings),
    templateGroup(),
    folderGroup(),
  ],
  connections: (c) => [
    calendarGroup(c.settings),
    destinationGroup(),
    assistantGroup(c.sw("assistants")),
    terminalGroup(),
    recordingFoldersGroup(),
    moveGroup(),
  ],
  privacy: (c) => [
    ["", privacyRows(c.switches), privacyNote(c.settings)],
    ["Recordings", keptRows(c), `${keepNote(c.settings.retention)} Discarding moves an item to Discarded. Delete it there to remove it for good. Voice memory is a separate choice. ${settingButton("remember_voices", "Voice memory")}`],
    c.service.permissions ? ["Permissions", permissionRows(c.service.permissions)] : null,
    ["In History now", historyRows()],
  ],
  // How it records, and how the speech model runs, each only where this computer has a choice
  // (settings.choices).
  advanced: (c) => [
    ["Clipboard", [...c.sw("advanced"), ...c.opt("clipboard_restore_delay_ms")]],
    ["Recording", c.opt("recorder", "sample_rate", "channels"), "Used from the next recording."],
    [
      "Speech model",
      [...c.opt("dictation_text", "model_idle_timeout_seconds", "device", "compute_type", "cpu_threads", "beam_size"), ...c.sw("speech"), ...c.opt("initial_prompt")],
      "A change here may load the model again: between recordings, never during one.",
    ],
  ],
};

function paneGroups(id) {
  const settings = S.settings || {};
  const switches = settings.switches || {};
  const options = settings.options || {};
  const context = {
    settings,
    switches,
    options,
    service: S.service || {},
    sw: (group, except) => switchRows(switches, group, except),
    opt: (...keys) => optionRows(options, keys, settings.choices),
  };
  return PANE_GROUPS[id](context).filter((group) => group && (group[1].length || (!group[0] && group[2])));
}

function groupHtml([title, rows, note]) {
  return `${title ? `<div class="sh" data-region="group ${esc(title)}"><h2>${esc(title)}</h2></div>` : ""}${rows.length ? `<div class="grp">${rows.join("")}</div>` : ""}${note ? `<p class="note">${note}</p>` : ""}`;
}

// The panes drawn: one. (The tests that look at a setting, not at its place, draw them all.)
function panesShown() {
  return [S.set.pane];
}

function settingsNav() {
  const query = S.set.query.trim();
  return PANES.map(([id, name, icon]) => {
    const on = id === S.set.pane;
    return `<button type="button" class="set-item" data-action="set-pane" data-pane="${id}"${on && !query ? ' aria-current="page"' : ""} tabindex="${on ? 0 : -1}">${svg(icon)}<span>${name}</span></button>`;
  }).join("");
}

function settingsBody() {
  const query = S.set.query.trim();
  if (query) return foundHtml(query);
  return panesShown().map((id) => `<div class="set-t"><h2>${paneName(id)}</h2></div>${paneGroups(id).map(groupHtml).join("")}`).join("");
}

function settingsPage() {
  const pick = PANES.map(([id, name]) => `<option value="${id}"${id === S.set.pane ? " selected" : ""}>${name}</option>`).join("");
  return `<div class="set">
    <div class="set-side">
      <label class="set-find">${svg("search")}<input type="search" data-input="set-query" value="${esc(S.set.query)}" placeholder="Search" aria-label="Search ${pageLabel("settings").toLowerCase()}" autocomplete="off" spellcheck="false"><span class="set-key" aria-hidden="true">${caps(mac() ? ["⌘", "F"] : ["Ctrl", "F"], true)}</span><button type="button" class="icon-btn set-clear" data-action="set-clear" aria-label="Clear the search" title="Clear">${svg("x")}</button></label>
      <select class="pop set-pick" data-input="set-pick" aria-label="Pane">${pick}</select>
      <nav class="set-nav" data-region="set-nav" aria-label="${pageLabel("settings")}">${settingsNav()}</nav>
    </div>
    <div class="set-body" data-region="set-body">${settingsBody()}</div>
  </div>`;
}

/* A row: its name, title and what it does, with what is rarely needed behind an "i". */
function settingRow(id, title, detail, control, { more = "", tone = "", cls = "", html = "" } = {}) {
  const open = Boolean(more) && S.set.more.has(id);
  const info = more
    ? `<button type="button" class="more-i" data-action="set-more" data-id="${esc(id)}" aria-expanded="${open}" aria-label="More about ${esc(title)}" title="More">${svg("info")}</button>`
    : "";
  return `<div class="fr${more ? " has-i" : ""}${cls}" data-row="${esc(id)}"><span><b>${esc(title)}</b>${info}${detail ? `<span class="s${tone}">${esc(detail)}</span>` : ""}${open ? `<span class="s set-more">${esc(more)}</span>` : ""}${html}</span>${control}</div>`;
}

// A row written out by hand, given its name.
const named = (id, html) => html.replace(/^(\s*<(?:div|form)\b)/, `$1 data-row="${esc(id)}"`);

const toggle = (action, key, label, on) =>
  `<button type="button" class="sw" role="switch" aria-checked="${on}" data-action="${action}" data-key="${key}" aria-label="${esc(label)}"><span></span></button>`;

/* ---------- rows of no group of their own ---------- */

function helpRow() {
  return settingRow("help", "Help", "Looks for what is wrong when nothing appears, and answers what people ask first", '<button type="button" class="btn" data-page-link="help">Open</button>');
}

function setupRow() {
  return settingRow(
    "setup",
    "Go through setup again",
    "From the speech model to what to keep. Nothing changes until you change it",
    `<button type="button" class="btn" data-action="setup-open">Open</button>`,
  );
}

// Talkies' own windows zoom the page themselves and keep the size (View, Bigger Text).
function textSizeRow() {
  const [more, less] = mac() ? ["⌘ and +", "⌘ and −"] : ["Ctrl and +", "Ctrl and −"];
  if (!nativeShell) return settingRow("text_size", "Text size", `${more} makes everything in this window bigger, ${less} smaller`, "<span></span>");
  const button = (step, label, name) => `<button type="button" class="btn" data-action="set-size" data-step="${step}" aria-label="${name}">${label}</button>`;
  return settingRow("text_size", "Text size", `Everything in this window. ${more}, or ${less}, do the same from any page`, `<span class="acts">${button(-1, "Smaller", "Smaller text")}${button(1, "Bigger", "Bigger text")}</span>`);
}

function backgroundRow(settings) {
  const background = settings.background || "rich";
  const options = BACKGROUNDS.map(([value, name]) => `<option value="${value}"${background === value ? " selected" : ""}>${name}</option>`).join("");
  return settingRow(
    "background",
    "Background",
    `The colour behind the sidebar and pages. Light or dark follows ${where()}`,
    `<select class="pop" data-input="background" aria-label="Background">${options}</select>`,
    { more: "Reduce Transparency, among your system’s accessibility settings, turns the colour off." },
  );
}

function pillRow() {
  return settingRow(
    "pill_position",
    "Where the pill sits",
    "Drag it anywhere. Reset, or a double click on it, puts it back",
    `<button type="button" class="btn" data-action="pill-reset">Reset</button>`,
  );
}

// "mlx/gpu", "cuda/float16", "cpu/int8": what the model runs on, in words.
function runsOn(backend) {
  if (/mlx|metal|cuda|gpu/i.test(backend || "")) return " on the graphics chip";
  return /cpu/i.test(backend || "") ? " on the processor" : "";
}
const modelLoaded = (service) => (service.model_loaded ? `Ready${runsOn(service.backend)}` : "Loads when you first dictate");

function plainModelRow(settings, service) {
  const model = settings.model === "auto" && service.model ? `${service.model}, chosen automatically` : settings.model || service.model || "–";
  return settingRow("model", "Speech model", modelLoaded(service), `<span class="v">${esc(modelName(model))}</span>`);
}

function talkKeyRows(service) {
  const binding = S.hotkey?.binding || service.hold_key || (mac() ? "Fn" : "Control_R");
  const handsFree = mac() ? `${describeBinding(binding.split("+")[0])} + Space for hands-free` : "press twice for hands-free";
  return [
    settingRow("hold_key", "Talk key", `Hold to dictate; ${handsFree}`, `<span class="keys">${caps(binding)}</span>`),
    settingRow("shortcuts", "Every shortcut", "Change the talk key, or see the others", `<button type="button" class="link" data-page-link="shortcuts">Shortcuts</button>`),
  ];
}

// Labelling the speakers during the call is part of telling them apart: shown with it.
function voiceRows({ switches, sw, opt }) {
  if (!switches.separate_speakers) return sw("voices", { skip: new Set(["live_speakers"]) });
  return sw("voices").flatMap((row) => (row.includes('data-key="separate_speakers"') ? [row, ...opt("speaker_separation")] : [row]));
}

// Each kind of audio that is kept says for how long, under its own switch.
function keptRows({ switches, sw, opt }) {
  const ask = S.keep.ask?.body.setting === "dictation_text_retention_days" ? [`<div class="fr keep-fr">${keepConfirm()}</div>`] : [];
  const rows = sw("recordings").flatMap((row) => {
    const kind = row.match(/data-key="keep_(dictation|note|meeting)_audio"/)?.[1];
    return kind && switches[`keep_${kind}_audio`] ? [row, ...opt(`${kind}_audio_retention_days`)] : [row];
  });
  return rows.length ? [...keepRow(), ...opt("dictation_text_retention_days"), ...ask, ...rows] : rows;
}

function historyRows() {
  const row = (id, title, n) => settingRow(id, title, "", `<span class="v">${fmt(n)}</span>`);
  return [
    row("history_count", "Transcripts", S.count || 0),
    ...Object.entries(S.stats?.by_status || {})
      .sort((a, b) => b[1] - a[1])
      .map(([status, n]) => row(`history_${status}`, STATUS_LABELS[status] || status, n)),
  ];
}

function permissionRows(permissions) {
  return Object.entries(permissions).map(([key, granted]) => {
    const [label, why] = PERMISSION_LABELS[key] || [key, ""];
    return settingRow(`permission_${key}`, label, why, `<span class="v ${granted ? "ok" : "warn"}">${granted ? "Allowed" : "Needed"}</span>`);
  });
}
