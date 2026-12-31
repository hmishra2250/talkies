"use strict";

/* The panel over any app (?panel=1, shown by macos_panel.py): what was said last, what is being
   recorded, what is next, and anything said before, pasted into the app underneath. It is the
   window's palette (palette.js) with rows of its own, and the commands are those of its table
   (commands.js) that make sense from outside the window.

   The service knows the app the panel was opened over (panel.py), and does the pasting: the page
   says which recording, never what text. What it wants of its window goes as a message
   (toShell); in a browser, where nothing is underneath, the service is asked directly and copies. */

const PANEL_POLL_MS = 2000;

const P = {
  view: null, // /api/panel: { service, items, into, refused, next }
  words: new Map(), // recordings shown whole, by id, for as long as the panel is up
  sheet: "", // "whole": the lit recording is shown whole; "answer": a question's answer
  byKey: false, // the lit row was chosen with the arrow keys: space shows it instead of typing
  asked: 0, // which question, which look: a late answer finds nobody waiting
  said: "",
  drawn: "",
  snippets: [], // spoken names only, kept for this explicitly opened second step
  snippetStep: false,
  copyingSnippet: false,
  pins: [], // safe labels only, after explicitly opening the pinned-item step
  pinStep: false,
  copyingPin: false,
};

function toShell(message) {
  const shell = window.webkit?.messageHandlers?.talkiesPanel;
  if (!shell) return false;
  shell.postMessage(message);
  return true;
}

const panelHost = document.querySelector("#panel");
const panelPart = (name) => panelHost.querySelector(`[data-panel="${name}"]`);
const panelField = () => panelHost.querySelector('[data-part="field"]');

/* ---------- rows ---------- */

const PRIVATE_NAMES = { dictation: "Private dictation", note: "Private voice note", meeting: "Private meeting" };

// A recording as History's search and the palette say it, with its app's icon. A private one says
// only that it is there, until it has been shown.
function panelRow(row, number = 0) {
  const base = recordingRow(row);
  const whole = P.words.get(row.id);
  const kept = row.private && !whole;
  const app = row.mode === "dictation" && row.app_name ? `<span class="sr-only">${esc(appLabel(row.app_name))}</span>` : "";
  return {
    ...base,
    recording: row,
    icon: { html: (kept ? `<span class="ic sym">${svg("lock")}</span>` : itemIcon(row)) + app },
    name: kept ? PRIVATE_NAMES[row.mode] || PRIVATE_NAMES.dictation : row.private ? compact(whole.text).slice(0, 200) : base.name,
    aside: shortWhen(row.created_at),
    keys: number ? caps([`⌘${number}`], true) : "",
    stays: true,
    run: () => panelTake(row),
  };
}

// The commands that make sense from here, by their names in the window's table, and what each asks
// of the service. Starting and ending are said by the pill, as when a key does it.
const PANEL_COMMANDS = {
  "note-stop": "/api/note/stop",
  "meeting-stop": "/api/meeting/stop",
  "dictation-stop": "/api/dictation/stop",
  pause: "/api/meeting/pause",
  resume: "/api/meeting/resume",
  dictate: "/api/dictation/start",
  note: "/api/note/start",
  meeting: "/api/meeting/start",
  "live-panel": "/api/live-panel",
};

function panelCommands() {
  const own = [
    { id: "copy-snippet", name: "Copy a snippet…", also: ["spoken phrase", "reuse", "signature"], icon: "copy", run: panelSnippets },
    { id: "copy-pin", name: "Copy a pinned item…", also: ["pins", "saved", "reuse"], icon: "copy", run: panelPins },
    { id: "copy-day", name: "Copy your last day as an update", also: ["stand-up", "standup", "yesterday", "today", "daily"], icon: "copy", run: panelCopyDay },
    { id: "open", name: "Open Talkies", also: ["window", "history", "settings", "home"], icon: "home", run: () => toShell({ panel: "open" }) },
  ];
  const table = COMMANDS.filter((command) => PANEL_COMMANDS[command.id] && can(command));
  return [...table.map((command) => ({ ...command, run: () => panelTell(PANEL_COMMANDS[command.id]) })), ...own];
}

function panelNow(typed) {
  P.snippetStep = false;
  P.pinStep = false;
  P.pins = [];
  if (!typed) return (P.view?.items || []).map((row, i) => panelRow(row, i + 1));
  return panelCommands()
    .map((command) => [command, fitsName(typed, { name: commandName(command), also: command.also })])
    .filter(([, fit]) => fit)
    .sort(([, a], [, b]) => a.tier - b.tier || a.at - b.at)
    .slice(0, 4)
    .map(([command]) => ({ id: command.id, icon: command.icon, name: commandName(command), keys: command.anywhere?.() || "", stays: true, run: command.run }));
}

async function panelLater(typed) {
  const found = await getJson(`/api/panel/find?query=${encodeURIComponent(typed)}`);
  return {
    rows: [
      ...found.said.map((row) => ({ ...panelRow(row), head: "Dictations" })),
      ...found.titled.map((row) => ({ ...panelRow(row), head: "Meetings and voice notes" })),
    ],
  };
}

function panelLast(typed) {
  const row = askRow(typed);
  return row && { ...row, stays: true, run: () => panelAsk(typed) };
}

/* ---------- what is done with a row ---------- */

// Paste, except a meeting: an hour of talk is opened, not dropped into a chat box.
function panelTake(row, what = "text") {
  if (row.mode === "meeting") return panelOpen(row.id);
  return panelPaste({ id: row.id, what });
}

async function panelPaste({ id, what }) {
  if (toShell({ panel: "paste", id, what })) return;
  await panelAnswered({ transcript_id: id, what });
}

async function panelCopy(which) {
  if (await panelAnswered({ ...which, copy: true })) panelLeave(700);
}

async function panelAnswered(body) {
  try {
    const answer = await sendJson("/api/panel/paste", "POST", body);
    panelSay(answer.pasted ? `Pasted${P.view?.into ? ` into ${P.view.into}` : ""}` : answer.why ? `Copied. ${answer.why}` : "Copied");
    return true;
  } catch (error) {
    panelSay(error.message);
    return false;
  }
}

function panelOpen(id) {
  if (!toShell({ panel: "open", id })) panelSay("This opens it in the window");
}

// The panel goes first: what a command starts is for the app underneath.
async function panelTell(path) {
  const left = toShell({ panel: "close" });
  try {
    await sendJson(path, "POST", {});
    if (!left) await loadPanel();
  } catch (error) {
    if (!left) panelSay(error.message);
  }
}

async function panelCopyDay() {
  try {
    S.day = { ...S.day, first: "", days: 1 };
    await loadDay();
    const text = dayText(S.day);
    if (!text) return panelSay("There is nothing to say about that day");
    await sendJson("/api/day/copy", "POST", { text });
    panelSay(`Copied the update of ${dayLabel(`${S.day.first}T12:00:00`).replace(/^(Today|Yesterday)$/, (word) => word.toLowerCase())}`);
    panelLeave(1200);
  } catch (error) {
    panelSay(error.message);
  }
}

async function panelSnippets() {
  const asked = ++P.asked;
  const query = panelField()?.value;
  panelSay("Looking for your snippet phrases…");
  try {
    const answer = await getJson("/api/panel/snippets");
    if (asked !== P.asked || query !== panelField()?.value || !PANEL.isOpen()) return;
    P.snippets = answer.triggers || [];
    P.said = "";
    P.snippetStep = true;
    PANEL.open({ name: "Copy a snippet", choices: () => P.snippets.map((trigger, i) => ({
      id: `snippet-${i}`, name: trigger, icon: "copy", snippet: true, stays: true,
      run: () => panelCopySnippet(trigger),
    })) });
    panelStrip();
    if (!P.snippets.length) panelSay("No snippets yet. Add one in Talkies’ Dictionary.");
  } catch (error) {
    if (asked === P.asked && query === panelField()?.value) panelSay(error.message);
  }
}

async function panelCopySnippet(trigger) {
  if (P.copyingSnippet) return;
  P.copyingSnippet = true;
  const asked = ++P.asked;
  const query = panelField()?.value;
  try {
    await sendJson("/api/panel/snippets/copy", "POST", { trigger });
    if (asked !== P.asked || query !== panelField()?.value || !P.snippetStep) return;
    panelSay("Copied. Paste with ⌘V.");
    panelLeave(700, () => P.snippetStep && query === panelField()?.value);
  } catch (error) {
    if (asked === P.asked && query === panelField()?.value && P.snippetStep) panelSay(error.message);
  } finally {
    P.copyingSnippet = false;
  }
}

async function panelPins() {
  const asked = ++P.asked;
  const query = panelField()?.value;
  panelSay("Looking for your pinned items…");
  try {
    const answer = await getJson("/api/home/pins");
    if (asked !== P.asked || query !== panelField()?.value || !PANEL.isOpen()) return;
    P.pins = answer.pins || [];
    P.said = "";
    P.snippetStep = false;
    P.pinStep = true;
    PANEL.open({ name: "Copy a pinned item", choices: () => P.pins.map((pin) => ({
      id: `pin-${pin.id}`, name: pin.label, icon: "copy", pin: true, stays: true,
      detail: "Copies the complete current saved text",
      run: () => panelCopyPin(pin),
    })) });
    panelStrip();
    if (!P.pins.length) panelSay("No pinned items yet. Pin a recording in Talkies’ History.");
  } catch (error) {
    if (asked === P.asked && query === panelField()?.value && PANEL.isOpen()) panelSay(error.message);
  }
}

async function panelCopyPin(pin) {
  if (P.copyingPin || !P.pinStep || !PANEL.isOpen() || !P.pins.includes(pin)) return;
  P.copyingPin = true;
  const asked = ++P.asked;
  const query = panelField()?.value;
  const still = () => asked === P.asked && query === panelField()?.value && P.pinStep && PANEL.isOpen();
  try {
    await sendJson("/api/panel/pins/copy", "POST", { id: pin.id, created_at: pin.created_at, shown: pin.label });
    if (!still()) return;
    panelSay("Copied the complete saved text. Paste with ⌘V.");
    panelLeave(1200, still);
  } catch (error) {
    if (still()) panelSay(error.message);
  } finally {
    P.copyingPin = false;
  }
}

// Long enough to read what was done.
function panelLeave(after, still = () => true) {
  const now = P.asked;
  window.setTimeout(() => {
    if (now === P.asked && still()) toShell({ panel: "close" });
  }, after);
}

function panelSay(text) {
  P.said = text;
  panelFoot();
}

/* ---------- the whole of a recording ---------- */

async function panelShow(row) {
  P.sheet = "whole";
  if (!P.words.has(row.id)) {
    const now = P.asked;
    try {
      const { item } = await getJson(`/api/transcripts/${row.id}`);
      if (now !== P.asked) return;
      P.words.set(row.id, item);
    } catch (error) {
      P.sheet = "";
      return panelSay(error.message);
    }
    // A private one says its words in the list too, now that it was asked to.
    if (row.private) PANEL.redraw();
  }
  panelSheet();
}

function wholeHtml(item) {
  const heard = item.raw_text && compact(item.raw_text) !== compact(item.text) ? item.raw_text : "";
  const words = Number(item.words) || 0;
  const facts = [
    item.mode === "dictation" ? appLabel(item.app_name) : appName(item),
    item.meeting_stamp || whenLong(item.created_at),
    words ? `${fmt(words)} ${plural(words, "word")}` : "",
    item.duration_seconds ? fmtSeconds(item.duration_seconds) : "",
    item.metadata?.dictation_mode ? `${item.metadata.dictation_mode} mode` : "",
    item.edited ? "corrected by you" : "",
    item.metadata?.private ? "private" : "",
  ].filter(Boolean);
  return `<p class="pp-facts">${facts.map(esc).join(", ")}</p><div class="pp-words">${esc(item.text)}</div>${heard ? `<h3>As it was heard</h3><div class="pp-words heard">${esc(heard)}</div>` : ""}`;
}

/* ---------- a question about the meetings ---------- */

async function panelAsk(question, agreed = false) {
  P.asked += 1;
  const now = P.asked;
  P.sheet = "answer";
  P.said = "";
  const set = (state) => {
    if (now !== P.asked) return false;
    S.askMtg = { ...S.askMtg, ...state };
    panelSheet();
    return true;
  };
  try {
    if (!agreed) {
      set({ question, phase: "searching", result: null, error: "" });
      const found = await sendJson("/api/meetings/ask", "POST", { panel: true, question, preview: true });
      const done = found.no_match || found.missing || found.todos;
      if (!set({ phase: done ? "done" : S.notesModel?.cloud ? "agree" : "asking", result: found }) || done || S.notesModel?.cloud) return;
    } else set({ phase: "asking" });
    set({ phase: "done", result: await sendJson("/api/meetings/ask", "POST", { panel: true, question }) });
  } catch (error) {
    set({ phase: "error", error: error.message });
  }
}

const hasAnswer = () => P.sheet === "answer" && S.askMtg.phase === "done" && Boolean(S.askMtg.result?.answer);

function answerHtml() {
  const { phase, result, error } = S.askMtg; // the question stands in the field
  const name = result?.model?.model || S.notesModel?.model || "the model";
  const note = (text, kind = "") => `<p class="note${kind}">${text}</p>`;
  const count = result?.sources?.length || 0;
  const body = {
    searching: () => note("Searching your meetings…"),
    agree: () => note(`${esc(result.consent || `Lines from ${count} ${plural(count, "meeting")} would be sent to ${S.notesModel.destination || name}.`)} Press ${mac() ? "↩" : "Enter"} to ask.`) + askSources(byRank(result.sources)),
    asking: () => note(`Asking ${esc(name)} about ${count} ${plural(count, "meeting")}…`) + askSources(byRank(result.sources)),
    done: () => (result.no_match ? note(esc(result.message)) : askDone(result, name)),
    error: () => note(esc(error), " err"),
  }[phase];
  return body ? body() : "";
}

/* ---------- drawn around the list ---------- */

// Over the list, in place of it: a recording shown whole, or an answer.
function panelSheet() {
  const sheet = panelPart("sheet");
  if (!sheet) return;
  const item = P.sheet === "whole" ? P.words.get(PANEL.lit()?.recording?.id) : null;
  const html = item ? wholeHtml(item) : P.sheet === "answer" ? answerHtml() : "";
  if (sheet.shown !== html) {
    sheet.innerHTML = sheet.shown = html;
    sheet.scrollTop = 0;
  }
  sheet.hidden = !html;
  panelFoot();
}

function panelBack() {
  P.asked += 1;
  P.sheet = "";
  P.said = "";
  panelSheet();
}

function sinceWhen(value) {
  return value ? ` since ${timeLabel(value)}` : "";
}

function untilText(start) {
  const minutes = Math.round((new Date(start) - Date.now()) / 60000);
  if (minutes > 0) return `in ${minutes} min`;
  return minutes === 0 ? "now" : `started ${-minutes} min ago`;
}

const panelButton = (action, name, key, main = false) => `<button type="button" class="btn${main ? " pri" : ""}" data-panel-do="${action}" tabindex="-1"><span>${esc(name)}</span><kbd aria-hidden="true">${esc(key)}</kbd></button>`;

// What is happening, and what is next. Nothing at all is said of a quiet hour.
function panelStrip() {
  const strip = panelPart("strip");
  if (!strip || !P.view) return;
  const { service = {}, next, refused } = P.view;
  const lines = [];
  if (S.offline) lines.push(`<div class="pp-line"><span>Talkies isn’t answering. It may be starting again.</span></div>`);
  else if (service.state === "recording") {
    const what = { meeting: "a meeting", note: "a voice note", dictation: "a dictation" }[service.mode] || "";
    const about = service.paused ? `Paused at ${fmtDur(service.recorded || 0)}. ${service.mode === "note" ? "Voice note" : "Meeting"}${sinceWhen(service.started_at)}` : `Recording ${what}${sinceWhen(service.started_at)}`;
    lines.push(`<div class="pp-line"><i class="pp-dot${service.paused ? " off" : ""}"></i><span>${esc(about)}</span>${panelButton("stop", "Stop", "⌘.")}</div>`);
  }
  if (next && !S.offline && !P.snippetStep && !P.pinStep) {
    lines.push(`<div class="pp-line">${svg("people")}<span><b>${esc(next.title || "Your next meeting")}</b> ${esc(untilText(next.start))}</span>${next.link ? panelButton("join", "Join and record", "⌘J") : ""}</div>`);
  }
  if (refused) lines.push(`<div class="pp-line">${svg("lock")}<span>What’s typed there is hidden, as a password is. Nothing is pasted, only copied.</span></div>`);
  const html = lines.join("");
  if (strip.shown !== html) strip.innerHTML = strip.shown = html;
  strip.hidden = !html;
}

// What Return and the other keys do now, each of them a button too.
function panelFoot() {
  const foot = panelPart("foot");
  if (!foot) return;
  const row = PANEL.lit();
  const thing = row?.recording;
  const buttons = [];
  const paste = P.view?.refused ? "Copy" : P.view?.into ? `Paste into ${P.view.into}` : "Paste";
  if (P.sheet === "answer") {
    if (hasAnswer()) buttons.push(["take", paste, "↩", true], ["copy", "Copy", "⌘↩"]);
    else if (S.askMtg.phase === "agree") buttons.push(["take", "Ask", "↩", true]);
    buttons.push(["back", "Back", "esc"]);
  } else if (P.snippetStep) {
    if (row?.snippet) buttons.push(["take", "Copy", "↩", true]);
    buttons.push(["back", "Back", "esc"]);
  } else if (P.pinStep) {
    if (row?.pin) buttons.push(["take", "Copy full text", "↩", true]);
    buttons.push(["back", "Back", "esc"]);
  } else if (thing) {
    const long = thing.mode === "meeting";
    buttons.push(["take", long ? "Open in Talkies" : paste, "↩", true], ["copy", "Copy", "⌘↩"]);
    if (thing.mode === "dictation") buttons.push(["heard", "As heard", "⌥↩"]);
    buttons.push(P.sheet ? ["back", "Back", "space"] : ["show", "Show", "space"]);
    if (!long) buttons.push(["open", "Open", "⌘O"]);
  } else if (row) buttons.push(["take", row.id === "ask" ? "Ask" : "Run", "↩", true]);
  const html = P.said ? `<p role="status">${esc(P.said)}</p>` : buttons.map((one) => panelButton(...one)).join("");
  if (foot.shown !== html) foot.innerHTML = foot.shown = html;
}

/* ---------- the keys ---------- */

function panelDo(action, row = PANEL.lit()) {
  if ((P.snippetStep || P.pinStep) && action === "back") {
    P.asked++;
    P.snippets = [];
    P.pins = [];
    P.said = "";
    PANEL.open();
    panelStrip();
    return;
  }
  const thing = row?.recording;
  if (action === "stop") {
    const { service = {} } = P.view || {};
    const mode = { note: "note", dictation: "dictation" }[service.mode] || "meeting";
    if (service.state === "recording") panelTell(`/api/${mode}/stop`);
  } else if (action === "join") {
    if (!P.snippetStep && !P.pinStep && P.view?.next?.link) panelJoin(P.view.next.start);
  } else if (action === "back") panelBack();
  else if (P.sheet === "answer") {
    if (S.askMtg.phase === "agree" && action === "take") panelAsk(S.askMtg.question, true);
    else if (hasAnswer() && action === "take") {
      if (!toShell({ panel: "paste", what: "answer" })) panelAnswered({ what: "answer" });
    } else if (hasAnswer() && action === "copy") panelCopy({ what: "answer" });
  } else if (P.pinStep && (action === "take" || action === "copy")) {
    if (row?.pin) PANEL.take(row);
  } else if (action === "take") PANEL.take(row);
  else if (!thing) return;
  else if (action === "copy") panelCopy({ transcript_id: thing.id });
  else if (action === "heard" && thing.mode !== "meeting") panelTake(thing, "heard");
  else if (action === "show") panelShow(thing);
  else if (action === "open") panelOpen(thing.id);
}
const panelStop = () => panelDo("stop"); // ⌘. as the panel's window hears it

async function panelJoin(start) {
  const left = toShell({ panel: "close" });
  try {
    await sendJson("/api/panel/join", "POST", { start });
  } catch (error) {
    if (!left) panelSay(error.message);
  }
}

// Whether the cursor is at the end of what is typed, where → has nowhere to go.
function atTheEnd(field) {
  return field.selectionStart === field.selectionEnd && field.selectionEnd === field.value.length;
}

function panelKey(event, row) {
  const mod = mac() ? event.metaKey : event.ctrlKey;
  const { key } = event;
  const field = panelField();
  P.said = "";
  if (P.snippetStep || P.pinStep) {
    if (key === "Escape" || (["ArrowLeft", "Backspace"].includes(key) && !field.value)) {
      panelDo("back");
      return true;
    }
    if (mod && /^[1-9]$/.test(key)) return true; // never paste a recent dictation from this step
    if (key === "Enter") {
      if (!event.repeat && (P.pinStep ? row?.pin : row?.snippet)) PANEL.take(row);
      return true;
    }
  }
  const run = (action) => {
    if (!event.repeat) panelDo(action, row);
    return true;
  };
  if (mod && !event.altKey) {
    if (/^[1-9]$/.test(key)) {
      const chosen = field.value.trim() ? null : P.view?.items?.[Number(key) - 1];
      if (chosen && !event.repeat) panelTake(chosen);
      return true;
    }
    const action = { Enter: "copy", o: "open", ".": "stop", j: "join" }[key];
    return action ? run(action) : false;
  }
  if (key === "Enter") return run(event.altKey ? "heard" : "take");
  if (event.altKey || event.ctrlKey || event.shiftKey) return false;
  if (P.sheet) {
    if (key === "Escape" || key === "ArrowLeft") return run("back");
    if (key === " " && P.sheet === "whole") return run("back");
    const by = { PageDown: 1, PageUp: -1, ...(P.sheet === "answer" ? { ArrowDown: 0.25, ArrowUp: -0.25 } : {}) }[key];
    if (by) {
      const sheet = panelPart("sheet");
      sheet.scrollTop += by * sheet.clientHeight * 0.9;
      return true;
    }
    if (key === "ArrowRight") return true;
  } else if (row?.recording) {
    if (key === " " && (!field.value || P.byKey)) return run("show");
    if (key === "ArrowRight" && atTheEnd(field)) return run("show");
  }
  if (key === "ArrowDown" || key === "ArrowUp") P.byKey = true;
  return false;
}

// Another row is lit, by hand or by what was typed.
function panelLit(row) {
  if (P.sheet === "whole") {
    if (row?.recording && !row.recording.private && !P.words.has(row.recording.id)) panelShow(row.recording);
    else if (!P.words.has(row?.recording?.id)) P.sheet = ""; // a private one isn't shown in passing
  }
  panelSheet();
}

/* ---------- there and gone ---------- */

const PANEL = panelView
  ? makePalette(panelHost, {
    now: panelNow,
    later: panelLater,
    last: panelLast,
    hint: "Find anything you’ve said",
    above: '<div class="pp-strip" data-panel="strip" hidden></div>',
    below: '<div class="pp-sheet" data-panel="sheet" tabindex="-1" hidden></div><div class="pp-foot" data-panel="foot"></div>',
    key: panelKey,
    lit: panelLit,
    opened: () => {},
    closed: () => {
      toShell({ panel: "close" });
      window.setTimeout(panelClosed, 0);
    },
  })
  : null;

// What it shows before anything is typed. Asked for as it opens and while it is up; what is on
// the screen stays there until the answer is another.
async function loadPanel() {
  try {
    const view = await getJson("/api/panel");
    S.offline = false;
    S.service = view.service;
    P.view = view;
  } catch {
    S.offline = true;
    P.view = P.view || {};
  }
  panelStrip();
  const drawn = JSON.stringify([P.view.items, P.view.into, P.view.refused]);
  if (drawn === P.drawn) return;
  P.drawn = drawn;
  PANEL.redraw();
}

// It is on the screen now (macos_panel.py), with yesterday's rows for the moment this takes.
function panelOpened() {
  panelField()?.focus();
  loadPanel();
  loadNotesModel({ fresh: !S.notesModel });
}

// It has gone, and with it what was typed, shown and answered.
function panelClosed() {
  P.asked += 1;
  Object.assign(P, { sheet: "", byKey: false, said: "", snippets: [], snippetStep: false, pins: [], pinStep: false });
  P.words.clear();
  S.askMtg = { question: "", phase: "", result: null, error: "" };
  PANEL.open();
  panelStrip();
}

function bootPanel() {
  panelHost.addEventListener("input", () => {
    P.byKey = false;
    P.said = "";
    if (P.sheet) panelBack();
  }, true);
  panelHost.addEventListener("click", (event) => {
    const action = event.target.closest("[data-panel-do]")?.dataset.panelDo;
    if (action) panelDo(action);
    // A line an answer rests on: its meeting, in the window.
    const link = event.target.closest('[data-panel="sheet"] [data-action]');
    if (link) panelOpen(link.dataset.action === "cite-open" ? askLine(link.dataset.ref)?.id : Number(link.dataset.id));
  });
  window.addEventListener("hashchange", () => takeKey() && loadPanel());
  PANEL.open();
  panelOpened();
  window.setInterval(() => {
    if (!document.hidden) loadPanel();
  }, PANEL_POLL_MS);
}
