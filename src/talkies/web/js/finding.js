"use strict";

/* What the palette (palette.js) finds on this page: the commands (commands.js), every row of
   Settings, what was said, and somebody to ask. And the sheet of keyboard shortcuts. */

/* ---------- what is used, and where one has been: kept on this computer, without a title ---------- */

const PALETTE_KEPT = "talkies.palette";
const PLACES = 8;
let kept = null; // { used: { id: [times, when last] }, places: [page or recording's id, newest first] }

function palKept() {
  if (kept) return kept;
  try {
    const read = JSON.parse(window.localStorage?.getItem(PALETTE_KEPT) || "{}");
    kept = { used: read.used || {}, places: Array.isArray(read.places) ? read.places : [] };
  } catch {
    kept = { used: {}, places: [] };
  }
  return kept;
}

function saveKept() {
  try {
    window.localStorage?.setItem(PALETTE_KEPT, JSON.stringify(kept));
  } catch {
    /* nowhere to keep it: it is known until the window closes */
  }
}

const DAY_MS = 86400000;

function usedCommand(id) {
  const { used } = palKept();
  used[id] = [Math.round(howUsed(id) * 100) / 100 + 1, Date.now()];
  const ids = Object.keys(used);
  if (ids.length > 200) delete used[ids.reduce((a, b) => (used[a][1] < used[b][1] ? a : b))];
  saveKept();
}

// How often and how lately at once: each use counts for half as much two weeks later.
function howUsed(id) {
  const [times, last] = palKept().used[id] || [0, 0];
  return times * 0.5 ** ((Date.now() - last) / (14 * DAY_MS));
}

const placeNames = new Map(); // recordings gone to, by id: what their row says. Never written down

function wentTo(place) {
  const k = palKept();
  k.places = [place, ...k.places.filter((one) => one !== place)].slice(0, PLACES);
  saveKept();
}

function wentToItem(item) {
  placeNames.set(item.id, item);
  wentTo(item.id);
}

// Those from before this window was opened, by their ids alone: what they are is asked for.
async function namePlaces() {
  const ids = palKept().places.filter((place) => typeof place === "number" && !placeNames.has(place));
  if (!ids.length) return;
  const { rows } = await getJson(`/api/find?ids=${ids.join(",")}`);
  for (const row of rows || []) placeNames.set(row.id, row);
  kept.places = kept.places.filter((place) => typeof place !== "number" || placeNames.has(place)); // deleted since
}

function placeRows(leave) {
  const pages = pageCommands();
  return palKept().places
    .filter((place) => place !== S.page && place !== openThing()?.id)
    .map((place) => {
      if (typeof place === "number") return placeNames.has(place) ? recordingRow(placeNames.get(place)) : null;
      const page = pages.find((one) => one.page === place);
      return page && commandRow(page);
    })
    .filter(Boolean)
    .slice(0, leave)
    .map((row) => ({ ...row, head: "Where you were" }));
}

/* ---------- settings: found in the rows as Settings draws them, never in a list kept by hand ---------- */

// Other names people have for a row, by the data attribute of its control.
const SETTING_ALSO = {
  "speech-microphone": ["mic", "input", "headset"], "speech-model": ["whisper", "parakeet", "engine", "cohere", "nano"], "speech-language": ["hindi"],
  "cleanup-level": ["filler words", "um and uh", "punctuation", "tidy", "verbal tics"], background: ["dark", "light", "appearance", "theme", "colour", "color"], remove_fillers: ["filler words"], sound_cues: ["beep", "chime"],
  paste: ["clipboard"], never_send: ["offline", "private", "privacy"], hold_hotkey: ["hotkey"], search_by_meaning: ["semantic"],
  meeting_detection: ["automatic", "zoom", "teams"], recorder: ["ffmpeg"], keep_dictation_audio: ["storage"], other_sound: ["music", "duck"],
};

function htmlText(html) {
  return String(html || "").replace(/<[^>]*>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
}

// The page's HTML, cut where a heading (.sh) or a row (.fr) begins: a row's title is its first
// <b>, what it says about itself its .s, its control known by data-key or data-input.
function drawnSettings(html) {
  const rows = [];
  let group = "";
  for (const piece of String(html || "").split(/(?=<[a-z]+ class="(?:sh|fr)[ "])/)) {
    if (/^<\w+ class="sh[ "]/.test(piece)) {
      group = htmlText(piece.match(/<h2[^>]*>([\s\S]*?)<\/h2>/)?.[1]) || group;
      continue;
    }
    if (!/^<\w+ class="fr[ "]/.test(piece)) continue;
    const name = htmlText(piece.match(/<b\b[^>]*>([\s\S]*?)<\/b>/)?.[1]);
    if (!name || rows.some((row) => row.name === name && row.group === group)) continue;
    rows.push({ name, group, about: htmlText(piece.match(/<span class="s[ "][^>]*>([\s\S]*?)<\/span>/)?.[1]), key: (piece.match(/data-key="([^"]+)"/) || piece.match(/data-input="([^"]+)"/))?.[1] || "" });
  }
  return rows;
}

// The key that a setting is about, beside its name: what it is set to is what was looked for.
function settingCaps(key) {
  const letter = { pause_key: S.hotkey?.pause_key, agent_key: S.hotkey?.agent_key, panel_key: S.hotkey?.panel_key }[key];
  if (key === "hold_key") return caps(S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R"));
  if (key === "command_key") return commandModeCaps();
  return mac() && letter ? caps(["⌃", "⌘", letter.toUpperCase()], true) : "";
}

function settingCommands() {
  // Settings in panes has all its rows by name, drawn or not, and lands on one by itself.
  if (typeof showSetting === "function") {
    return settingRows().filter((row) => row.id && row.title).map((row) => ({
      id: `setting ${row.id}`, name: row.title, group: row.paneName, about: row.detail, heading: row.group,
      also: [SETTING_WORDS[row.id] || "", row.group || ""], setting: true, caps: settingCaps(row.id), run: () => goSetting(row),
    }));
  }
  let html = "";
  try {
    html = settingsPage();
  } catch {
    return []; // not loaded yet
  }
  return drawnSettings(html).map((row) => ({ ...row, id: `setting ${row.key || row.name}`, also: SETTING_ALSO[row.key] || [], setting: true, run: () => goSetting(row) }));
}

// The panes themselves, as the guide and Help name them.
const paneCommands = () => PANES.map(([id, name, icon]) => ({
  id: `pane ${id}`, name, icon, also: [pageLabel("settings"), "settings"], detail: () => pageLabel("settings"),
  run: () => { openPane(id); go("settings"); },
}));

/* Settings, at this very row, tinted for a moment with its control in focus. What Settings still
   loads above it moves it: it is looked for again until that has settled, unless the reader has
   gone elsewhere. */
async function goSetting(row) {
  if (typeof showSetting === "function") return showSetting(row.id);
  const isIt = (el) => {
    const title = htmlText(el.querySelector("b")?.innerHTML);
    return row.name ? title === row.name : Boolean(el.querySelector(`[data-key="${row.key}"], [data-input="${row.key}"]`));
  };
  S.group = row.group || "";
  go("settings");
  let shown = null;
  const began = Date.now();
  while (Date.now() - began < 1500) {
    await sleep(50);
    if (S.page !== "settings") {
      if (Date.now() - began > 300) return;
      continue;
    }
    const all = [...nodes.page.querySelectorAll(".fr")].filter(isIt);
    const el = all.find((one) => settingGroup(one) === row.group) || all[0];
    if (!el || (el === shown && !S.group)) continue;
    if (el !== shown) {
      const fresh = !shown;
      shown = el;
      el.classList.add("found");
      if (fresh || document.activeElement === document.body) el.querySelector(CONTROLS)?.focus({ preventScroll: true });
    }
    el.scrollIntoView({ block: "center" });
  }
  window.setTimeout(() => shown?.classList.remove("found"), 400);
}

function settingGroup(el) {
  const heads = [...nodes.page.querySelectorAll(".sh h2")].filter((head) => head.compareDocumentPosition(el) & 4);
  return htmlText(heads.at(-1)?.innerHTML);
}

/* ---------- rows ---------- */

function commandRow(command, by = "") {
  return {
    id: command.id,
    icon: command.icon || (command.setting ? "gear" : "search"),
    name: commandName(command),
    detail: command.detail?.() || (command.setting ? `${pageLabel("settings")}, ${command.group}` : by),
    keys: command.caps || commandCaps(command),
    tone: command.tone,
    sweeps: command.sweeps,
    choices: command.choices,
    ask: command.ask,
    run: () => {
      usedCommand(command.id);
      return command.run();
    },
  };
}

// What fitsName the page, at most so many: the rest is a word away.
const HERE = 6;
function rowsHere() {
  const here = COMMANDS.filter((command) => command.here && can(command) && command.here());
  const some = here.length ? here : COMMANDS.filter((command) => ["dictate", "note", "meeting"].includes(command.id) && can(command));
  const thing = openThing();
  const head = isLive() || !thing ? "Do now" : `This ${thingName(thing)}`;
  // A recording that runs is what this is about, whatever the page shows.
  const first = isLive() ? some.filter((command) => command.group !== THIS) : some;
  return first.slice(0, thing && !isLive() ? HERE + 1 : HERE).map((command) => ({ ...commandRow(command), head }));
}

const SHOWN = 7;

// Words of the dictionary, by how they are written or what is heard: three at most.
function dictionaryRows(typed) {
  const wanted = typed.toLowerCase();
  if (wanted.length < 3) return [];
  return dictionary()
    .filter((entry) => entry.replacement.toLowerCase().startsWith(wanted) || entry.phrase.toLowerCase().startsWith(wanted))
    .slice(0, 3)
    .map((entry) => ({
      id: `word ${entry.phrase}`,
      icon: "book",
      name: entry.replacement,
      detail: entry.phrase === entry.replacement ? "In your dictionary" : `In your dictionary, for “${entry.phrase}”`,
      run: () => {
        S.dictQuery = entry.replacement;
        go("dictionary");
      },
    }));
}

// "heard -> meant" is a word to teach, as on the Dictionary page. Null while half of it is missing.
function teachRow(typed) {
  if (S.offline || !ARROW.test(typed) || !readWord(typed)) return null;
  return { id: "teach", icon: "book", name: wordSaid(typed), detail: "Adds it to your dictionary", run: () => addWord(typed) };
}

function rowsNow(typed) {
  if (!typed) return [...rowsHere(), ...placeRows(4)];
  const taught = teachRow(typed);
  if (taught) return [taught];
  const all = [];
  const add = (row, fit, kind, id) => all.push({ row, fit, kind, used: howUsed(id), order: all.length });
  for (const command of [...COMMANDS, ...helpCommands()]) {
    if (command.hidden || !can(command)) continue;
    const fit = fitsName(typed, { name: commandName(command), also: command.also });
    // "Copy" by itself doesn't say what, once it isn't under "This dictation".
    const by = fit?.by || (command.group === THIS ? `This ${thingName(openThing())}` : "");
    if (fit) add(commandRow(command, by), fit, command.rare ? 1.5 : 0, command.id);
    // "exact" finds the mode itself, not only the command that switches modes.
    if (!command.choices || !command.short) continue;
    for (const choice of command.choices()) {
      const good = fitsName(typed, { name: choice.name, also: [command.short, ...(command.also || [])], own: true });
      if (good && good.tier <= OTHER_NAME) add({ ...choice, id: `${command.id} ${choice.id}`, detail: command.short }, good, 0.5, choice.id);
    }
  }
  for (const folder of folderPlaces()) {
    const fit = fitsName(typed, { name: folder.name, own: true });
    if (fit) add(folder, fit, 0.4, folder.id);
  }
  for (const page of pageCommands()) {
    const fit = fitsName(typed, page);
    if (fit) add(commandRow(page, fit.by), fit, 1, page.id);
  }
  for (const [i, entry] of dictionaryRows(typed).entries()) add(entry, { tier: OTHER_NAME, at: i }, 1.8, entry.id);
  const commands = new Set(all.map((one) => one.row.name));
  for (const pane of paneCommands()) {
    const fit = fitsName(typed, pane);
    if (fit) add(commandRow(pane), fit, 1.9, pane.id);
  }
  for (const setting of settingCommands()) {
    if (commands.has(setting.name)) continue; // the command by that name does it from here
    const fit = fitsName(typed, setting);
    // "Voice" and "Speed" say little by themselves: found by the heading over them, they name it.
    const under = fit?.by && fit.by === setting.heading ? { ...setting, group: `${setting.group}, ${fit.by}` } : setting;
    if (fit) add(commandRow(under), fit, 2, setting.id);
  }
  // Return takes the first: it is no place for what throws things away, unless it is asked for by
  // how it begins ("dictate" is not "Discard everything I dictated today").
  const last = (one) => Number(Boolean(one.row.sweeps) && !foldName(one.row.name).startsWith(foldName(typed).split(" ")[0]));
  all.sort((a, b) => last(a) - last(b) || a.fit.tier - b.fit.tier || b.used - a.used || a.kind - b.kind || a.fit.at - b.fit.at || a.order - b.order);
  // What is only nearly it, or only spoken of, is for when nothing is called that.
  const named = all.filter((one) => one.fit.tier <= OTHER_NAME);
  const close = all.filter((one) => one.fit.tier === NEARLY);
  const loose = all.filter((one) => one.fit.tier === ABOUT_IT);
  if (named.length) return [...named, ...loose.slice(0, 2)].slice(0, SHOWN).map((one) => one.row);
  // Nothing has that name: a guess, which waits for what was said (palette.js). "rvn" for Record a
  // Voice Note is none: nobody says that.
  const short = (one) => one.fit.tier === NEARLY && !one.fit.at && typed.trim().length < 5;
  return (close.length ? close : loose).slice(0, 4).map((one) => ({ ...one.row, guess: !short(one) }));
}

const markWords = (passage) => ({ html: passage.map((words, i) => (i % 2 ? `<mark>${esc(words)}</mark>` : esc(words))).join("") });

// A dictation, a voice note or a meeting: as /api/find says it (finding.py).
function recordingRow(row) {
  const { where, passage } = row.found || {};
  const long = row.mode === "meeting" || row.mode === "note";
  const title = row.title || (row.mode === "meeting" ? meetingTitle(row) : "");
  const when = shortWhen(row.created_at);
  const said = where && where !== "title" ? markWords(passage) : row.begins;
  return {
    id: `item ${row.id}`,
    icon: row.mode === "meeting" ? "people" : row.mode === "note" ? "note" : "clock",
    name: title ? (where === "title" ? markWords(passage) : title) : said || "No speech",
    detail: title && where && where !== "title" ? said : "",
    aside: long || !row.app_name ? when : `${row.app_name}, ${when === "Yesterday" ? "yesterday" : when}`,
    ...(row.mode === "meeting" ? {} : { hint: { html: `${caps([mac() ? "⌘" : "Ctrl", "C"], true)} copies it` }, copies: row.id }),
    run: () => openItem(row.id),
  };
}

// What was said, on the clipboard without going to it. Words chosen in the field are the field's.
function copyFound(event, row) {
  const field = event.target;
  if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey || event.key.toLowerCase() !== "c") return false;
  if (!row?.copies || field.selectionStart !== field.selectionEnd) return false;
  PALETTE.close();
  copyItem({ id: row.copies });
  return true;
}

async function rowsLater(typed) {
  const found = await getJson(`/api/find?query=${encodeURIComponent(typed)}`);
  for (const row of [...found.titled, ...found.said]) placeNames.set(row.id, row);
  const { day } = found; // "pricing tuesday" can mean that Tuesday (finding.py, read_as_day)
  const from = day?.used ? ` from ${day.name}` : "";
  const rows = [
    ...found.titled.map((row) => ({ ...recordingRow(row), head: `Meetings and voice notes${from}` })),
    ...found.said.map((row) => ({ ...recordingRow(row), head: `Dictations${from}` })),
  ];
  if (day && !day.used) rows.push({ id: "day", icon: "clock", name: `Only from ${day.name}`, run: () => searchInHistory(day.typed) });
  if (found.total > rows.length) {
    rows.push({ id: "all", icon: "clock", name: `Show all ${fmt(found.total)} in History`, run: () => searchInHistory(typed) });
  }
  return { rows };
}

async function searchInHistory(typed) {
  useList("history");
  Object.assign(S.hist, { query: typed, filter: "all", loaded: false, stale: true });
  if (S.page === "history") renderHeader();
  go("history");
  await sleep(0);
  const field = document.querySelector('[data-input="hist-query"]');
  if (field) field.value = typed;
}

// Who would answer, and where the question goes, before it is asked.
function askRow(typed) {
  const model = S.notesModel;
  if (!model) return null;
  const within = S.page === "meetings" ? folderShown() : null;
  return {
    id: "ask",
    icon: "ask",
    name: `Ask your meetings${within ? ` in ${within.name}` : ""}: “${typed}”`,
    aside: model.cloud ? `Asks before sending to ${model.destination || model.model}` : `${model.model}, on ${where()}`,
    run: () => {
      S.askMtg.question = typed;
      return askFromHome(within?.id);
    },
  };
}

/* ---------- on this page ---------- */

let heldFocus = null; // what had the cursor when the palette or the sheet opened

function setAside() {
  const at = document.activeElement;
  const typing = typesText(at);
  heldFocus = { at, range: typing ? [at.selectionStart, at.selectionEnd] : null };
  root.dataset.aside = "1"; // the page steps back
  nodes.app.inert = true;
  nativePost({ aside: true });
}

function bringBack(taken = false) {
  delete root.dataset.aside;
  nodes.app.inert = false;
  nativePost({ aside: false, taken });
  const { at, range } = heldFocus || {};
  heldFocus = null;
  // The page may have been drawn again meanwhile: the same field, where it is now.
  const same = at?.isConnected === false ? sameControl(nodes.page, at) : at;
  if (!same || same === document.body) return;
  same.focus?.({ preventScroll: true });
  if (range && typeof range[0] === "number") same.setSelectionRange?.(...range);
}

function startFinding() {
  setAside();
  learn();
}

const PALETTE = makePalette(document.querySelector("#palette"), { now: rowsNow, later: rowsLater, last: askRow, opened: startFinding, closed: bringBack, key: copyFound });

// What the commands offer is learnt once: the microphones, the modes, the folders, who can answer.
let learnt = false;
async function learn() {
  const wants = [namePlaces().catch(() => {}), loadNotesModel()];
  if (!learnt) {
    learnt = true;
    if (!S.speech) wants.push(loadSpeech());
    if (!S.modes) wants.push(loadModes());
    if (!S.folders.length) wants.push(loadFolders());
    if (!S.destinations.length) wants.push(loadDestinations());
  }
  await Promise.allSettled(wants);
}

/* ---------- the sheet of keys (?) ---------- */

// What a list's keys do to the item one is on, as the list itself has them (item.js).
function listKeys() {
  if (typeof itemCommands !== "function") return [["Open", caps(["↩"], true)]];
  const any = { id: 0, mode: "dictation", status: "pasted", text: "words", audio_path: "a recording", metadata: {} };
  return itemCommands(any).filter((one) => one.key).map((one) => [one.name, caps([keyName(one.key)], true)]);
}

// The keys of the page one is on, as its own listeners have them.
function pageKeys() {
  const flat = (...keys) => caps(keys, true);
  const hear = ["Hear where a line was said, on it", flat("space")];
  const pages = {
    home: [
      ...(homeSaid().length ? [["Copy one of the last dictations", flat("1", "–", String(homeSaid().length))]] : []),
      ["Up and down in a list", flat("↑", "↓")],
      ["Hear where a to-do was said, on it", flat("P")],
    ],
    meeting: [
      ["Notes, transcript, my notes", flat("1", "2", "3")],
      ["Play or pause", flat("space")],
      ["Back or on a few seconds", flat("←", "→")],
      ["Find in this meeting", flat("/")],
      ["From line to line of the notes", flat("↑", "↓")],
      hear,
      ["Open the transcript there, on it", flat("O")],
      ["Make a line a to-do, on it", flat("T")],
      ...(canShare(openThing()) ? [["Share the notes", flat("S")]] : []),
    ],
    todos: [
      ["Up and down", flat("↑", "↓")],
      ["Tick it off, on its box", flat("space")],
      ["Add one", flat("N")],
      ["Set the day it is due", flat("D")],
      ["Hear where it was said", flat("P")],
      ["Remove one you added", flat(mac() ? "⌫" : "Backspace")],
      ["Copy the list", flat("C")],
    ],
    day: [["The day before, the day after", flat("←", "→")], ["Copy as an update", flat("C")]],
  };
  const item = onList() ? shownItem() : null;
  if (item && canShape(item)) pages[S.page] = [["As said, tidy, list, message, prompt", flat("1", "–", "5")]];
  return pages[S.page] || [];
}

// The keys of the table, in the order they are learnt, and those that only the service or one
// list listens for.
function sheetGroups() {
  const talk = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const all = allCommands().filter(can);
  const named = (id) => COMMANDS.find((command) => command.id === id);
  const anywhere = (...ids) => ids.map(named).filter((command) => command.anywhere()).map((command) => [commandName(command), command.anywhere()]);
  // One of a single letter is a page's own: pageKeys has it, where it works.
  const here = COMMANDS.filter((command) => usableKeys(command).some((key) => key.includes("+") || !/^[a-z]$/.test(key)));
  const service = (name, letter) => (mac() && letter ? [[name, caps(["⌃", "⌘", letter.toUpperCase()], true)]] : []);
  const first = ["palette", "find", "back"].map(named).filter((command) => here.includes(command));
  const row = (command) => [commandName(command), commandCaps(command)];
  const lists = onList(); // the pages with what these two are about
  return [
    ["On this page", pageKeys()],
    ["In any app", [
      ["Hold and talk, let go to write it", caps(talk)],
      ...anywhere("dictate", "note"),
      ...(mac() ? [["Cancel a dictation", caps(["Escape"])], ["Paste the last dictation", caps(["⌃", "⌘", "V"], true)]] : []),
      ...anywhere("correct", "command-mode", "panel", "copy-last"),
      ...service("Pause what is recording", S.hotkey?.pause_key),
      ...service("Go to a waiting agent", S.hotkey?.agent_key),
      ...anywhere("live-panel"),
      ...service("Paste the meeting so far", "m"),
    ]],
    ["In this window", [...first, ...here.filter((command) => !first.includes(command))].map(row)],
    ["Pages", all.filter((command) => command.page && usableKeys(command).length).map(row)],
    ["In a list", !lists ? [] : [["Up and down", caps(["↑", "↓"], true)], ...listKeys()]],
    ["While you fix a word", !lists ? [] : [["Save", caps([mac() ? "⌘" : "Ctrl", "↩"], true)], ["Leave it as it was", caps(["Escape"])]]],
  ].filter(([, rows]) => rows.length);
}

const SHEET = (() => {
  const host = document.querySelector("#keySheet");
  let open = false;
  const close = () => {
    if (!open) return;
    open = false;
    host.hidden = true;
    host.innerHTML = "";
    bringBack();
  };
  const show = () => {
    if (open) return close();
    open = true;
    setAside();
    host.hidden = false;
    host.innerHTML = `<div class="pal-out" data-part="out"></div><div class="keysheet" role="dialog" aria-modal="true" aria-labelledby="keysheet-t" tabindex="-1" data-part="sheet">
      <div class="ks-top"><h2 id="keysheet-t">Keyboard shortcuts</h2><button type="button" class="icon-btn" data-part="shut" aria-label="Close" title="Close">${svg("x")}</button></div>
      <div class="ks-cols">${sheetGroups().map(([title, rows]) => `<section><h3>${esc(title)}</h3><dl>${rows.map(([name, keys]) => `<div><dt>${esc(name)}</dt><dd class="keys">${keys}</dd></div>`).join("")}</dl></section>`).join("")}</div>
      <p class="note">${ownWindow ? "" : "In Talkies’ own window there are more: ⌘1 to ⌘8 for the pages, and ⌘F to search. "}Change the talk key under Shortcuts.</p></div>`;
    host.querySelector('[data-part="sheet"]')?.focus();
  };
  host.addEventListener("click", (event) => {
    if (event.target.closest('[data-part="out"], [data-part="shut"]')) close();
  });
  host.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" && event.key !== "?") return;
    event.preventDefault();
    event.stopPropagation();
    close();
  });
  return { show, close, isOpen: () => open };
})();
const openKeySheet = () => SHEET.show();

function listenForKeys() {
  if (compactView) return; // the live panel, over a call: its few buttons have no keys
  document.addEventListener("keydown", onWindowKey);
  window.addEventListener("hashchange", () => {
    if (PALETTE.isOpen()) PALETTE.close(true); // gone elsewhere from the window's own sidebar
    wentTo(S.page);
  });
}
