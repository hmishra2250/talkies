"use strict";

/* ⌘Z: what you did in the window, taken back; ⇧⌘Z does it again. One list of steps for the whole
   window, the last twenty, and one message: what happened, with the button that takes it back.

   Whatever changes something calls did() once it is done:
     said    the message ("Moved it to Clients")
     undone  the message once it is taken back ("It is in no folder again")
     back    takes it back, and
     again   does it again: both throw what went wrong, and give back a sentence if something is
             left to say
     show    brings what it was done to into view, on the page it was done on
     item    the dictation, note or meeting it was done to (items: several), shown again after
   The steps are in this page's memory, so they go with the window. Nothing waits for them: what is
   deleted is deleted at once, and only what Talkies was told can be put back.

   What can't be taken back asks beforehand, and calls cannot() with why: the steps before it go too,
   so that ⌘Z then says so, and never takes back something older than what you just did. The same goes
   for the settings of who gets your words: ⌘Z must not turn sending on again (SENDING). */

const STEPS_KEPT = 20;
const TAKEN = { done: [], undone: [], why: "", busy: false };
const SENDING = "Undo leaves alone who gets your words. Change it where you did";

const undoKeys = (way) => (mac() ? (way === "redo" ? "⇧⌘Z" : "⌘Z") : way === "redo" ? "Ctrl+Shift+Z" : "Ctrl+Z");
const lastStep = (way) => (way === "redo" ? TAKEN.undone : TAKEN.done).at(-1);

// ``quiet``: what was done shows by itself (a switch), or is said where it was done.
function did(step, { quiet = false } = {}) {
  step.page ??= S.page; // the step itself is kept: what it says may change as it is taken back
  TAKEN.done = [...TAKEN.done, step].slice(-STEPS_KEPT);
  Object.assign(TAKEN, { undone: [], why: "" });
  if (!quiet) showToast(step.said, "ok", "undo");
}

function cannot(why) {
  Object.assign(TAKEN, { done: [], undone: [], why });
}

async function takeBack(way) {
  if (TAKEN.busy) return;
  const step = lastStep(way);
  if (!step) {
    showToast(way === "redo" ? "Nothing to redo" : TAKEN.why || "Nothing to undo");
    return;
  }
  if (S.editing || lineBox()) {
    showToast("Save or cancel the correction first");
    return;
  }
  TAKEN.busy = true;
  const [from, to] = way === "redo" ? [TAKEN.undone, TAKEN.done] : [TAKEN.done, TAKEN.undone];
  from.pop();
  try {
    const problem = await (way === "redo" ? step.again : step.back)();
    to.push(step);
    await showStep(step);
    if (problem) showToast(problem, "error");
    else showToast(way === "redo" ? step.said : step.undone, "ok", way === "redo" ? "undo" : "redo");
  } catch (error) {
    // Refused by the service, it can't be done any more; not reached, it can be tried again.
    if (!error.body) from.push(step);
    showToast(error.message, "error");
  } finally {
    TAKEN.busy = false;
  }
}

// For the Mac window's Edit menu: false where a field of the page has the cursor, whose own typing
// it is then to take back.
function undoFromMenu(way) {
  if (undoesTyping(document.activeElement)) return false;
  takeBack(way);
  return true;
}

// Where it was done, with the item chosen, so that what changed is in sight. Not over something
// being typed there.
async function showStep(step) {
  const ids = step.items || (step.item == null ? [] : [step.item]);
  if (step.page !== S.page && hasUnsavedWork()) return;
  if (ids.length && ["history", "notes", "meeting"].includes(step.page)) {
    if (S.page === "meeting" && S.meeting?.id === ids[0]) return updatePage();
    const here = onList() && S.page === step.page && (ids.length > 1 || S.hist.items.some((item) => item.id === ids[0]));
    if (!here) return openItem(ids[0]);
    const listed = ids.filter((id) => S.hist.items.some((item) => item.id === id));
    if (ids.length > 1) S.multi = new Set(listed.length > 1 ? listed : []);
    else if (S.sel !== ids[0]) showItem(ids[0]);
    updateHistory();
    // Never left on another row than the one the keys are for.
    const at = document.activeElement;
    if (at === document.body || at === nodes.page || at.dataset?.action === "select") focusRow();
    return undefined;
  }
  if (step.page === S.page) updatePage();
  else if (step.page !== "meeting") {
    go(step.page);
    await sleep(0); // the page is shown once its address has changed
  }
  if (!typesText(document.activeElement)) step.show?.();
  return undefined;
}

/* ---------- the changes, as they are taken back ---------- */

async function putStatus(id, status) {
  await changeStatus(id, status); // and nothing back: what a step answers is its problem
}

async function changeStatus(id, status) {
  const { item } = await sendJson(`/api/transcripts/${id}/status`, "POST", { status });
  replaceEverywhere(item);
  await settleList(item);
  S.insights.clear();
  loadStats(); // not waited for: the way back is there at once
  return item;
}

function replaceEverywhere(item) {
  replaceItem(item);
}

// A text replaced: the service kept the one before (taking_back.py), and each time gives the key
// to the one just taken away. True if there is one.
function didText(item, said, undone, options) {
  let key = item.undo;
  if (!key) return false;
  const swap = async () => {
    const { item: now } = await sendJson("/api/undo", "POST", { key });
    key = now.undo;
    Object.assign(S, { learned: null, again: null, spoken: null, replacing: null });
    replaceEverywhere(now);
    S.insights.clear();
    return now.note_error || "";
  };
  did({ item: item.id, said, undone, back: swap, again: swap }, options);
  return true;
}

// Files items where each belongs: { id: folder's number, or null }.
async function fileItems(places) {
  const byFolder = new Map();
  for (const [id, folder] of places) byFolder.set(folder, [...(byFolder.get(folder) || []), id]);
  for (const [folder, ids] of byFolder) {
    const response = await sendJson("/api/folders/move", "POST", { ids, folder_id: folder });
    S.folders = response.folders || S.folders;
    filedAs(ids, folder);
  }
  if (S.hist.filter.startsWith("folder:")) await loadHistory({ reset: true });
}

function filedAs(ids, folderId) {
  const name = S.folders.find((folder) => folder.id === folderId)?.name || null;
  const wanted = new Set(ids);
  for (const item of new Set([...everyList().flat(), ...(S.meeting?.item ? [S.meeting.item] : [])])) {
    if (wanted.has(item.id)) Object.assign(item, { folder_id: folderId, folder: name });
  }
}

const placesOf = (ids) => new Map(ids.map((id) => [id, knownItem(id)?.folder_id ?? null]));

async function sendFolder(body) {
  const response = await sendJson("/api/folders", "POST", body);
  S.folders = response.folders || S.folders;
  staleLists();
  return response;
}

// A folder that comes and goes with what was in it.
async function removeFolder(folder) {
  if (S.lists.history.filter === `folder:${folder.id}`) S.lists.history.filter = "all";
  const { held = [], moved = 0 } = await sendFolder({ action: "delete", id: folder.id });
  filedAs(held, null);
  return { held, moved };
}

async function bringFolder({ id, name, rule }, held) {
  await sendFolder({ action: "restore", id, name, rule: rule || "", move: held });
  filedAs(held, id);
}

// What turns one list of [key, value] into another: { set, remove }, whichever is not empty.
function listChange(from, to) {
  const before = new Map(from);
  const after = new Map(to);
  const set = Object.fromEntries([...after].filter(([key, value]) => before.get(key) !== value));
  const remove = [...before.keys()].filter((key) => !after.has(key));
  return { ...(Object.keys(set).length ? { set } : {}), ...(remove.length ? { remove } : {}) };
}

const wordsNow = () => dictionary().map((one) => [one.phrase, one.replacement]);
const snippetsNow = () => snippets().map((one) => [one.trigger, one.expansion]);

// The dictionary was ``before``: that change is a step. ``write``: the word, shown again after.
function didWords(before, { said, undone, write = "" }, options) {
  const after = wordsNow();
  const step = (from, to) => async () => {
    await changeWords(listChange(from, to));
    Object.assign(S.words, { said: "", fresh: [], open: null, ...(write ? { at: write } : {}) });
  };
  if (!Object.keys(listChange(after, before)).length) return;
  did({ said, undone, back: step(after, before), again: step(before, after), show: () => wordButton(write)?.focus() }, options);
}

function didSnippets(before, { said, undone }, options) {
  const after = snippetsNow();
  const step = (from, to) => async () => {
    const { set = {}, remove = [] } = listChange(from, to);
    // Out before in: a trigger that differs in its capitals alone is the same one to the service.
    for (const [trigger, expansion] of [...remove.map((trigger) => [trigger, null]), ...Object.entries(set)]) {
      const response = await sendJson("/api/snippets", "POST", { trigger, expansion });
      S.settings = response.settings || S.settings;
    }
    Object.assign(S.words, { snipSaid: "", snipOpen: null });
  };
  did({ said, undone, back: step(after, before), again: step(before, after) }, options);
}

/* Modes: what one change did to all of them, as an app given to one mode leaves the mode that had
   it, and another level starts from its own switches. */

const MODE_WHERE = ["key", "kinds", "apps", "sites", "dictionaries", "personal_dictionary"]; // all that can change in one that comes with Talkies
const MODE_KEPT = ["level", "instruction", "language", "writes", "cues", "speech_source", "local_model", ...MODE_WHERE];

function modeChange(now, then) {
  const same = (key) => JSON.stringify(now[key] ?? "") === JSON.stringify(then[key] ?? "");
  const fields = Object.fromEntries((then.built_in ? MODE_WHERE : MODE_KEPT).filter((key) => !same(key)).map((key) => [key, then[key] ?? null]));
  if (then.built_in) return fields;
  const [had, has] = [then.own || {}, now.own || {}];
  const switches = "level" in fields ? had : { ...Object.fromEntries(Object.keys(has).filter((key) => !(key in had)).map((key) => [key, null])), ...Object.fromEntries(Object.entries(had).filter(([key, on]) => has[key] !== on)) };
  return { ...fields, ...switches };
}

async function turnModes(from, to, renamed) {
  const send = async (body) => {
    S.modes = await sendJson("/api/modes", "POST", body);
  };
  const named = (view, name) => view.modes.find((mode) => mode.name === name);
  if (renamed) await send({ name: renamed.to, previous: renamed.from, fields: {} });
  for (const mode of from.modes) if (!renamed && !named(to, mode.name)) await send({ name: mode.name, fields: null });
  for (const mode of to.modes) {
    const now = named(from, renamed && mode.name === renamed.to ? renamed.from : mode.name);
    const fields = modeChange(now || {}, mode);
    if (!now) await send({ name: mode.name, fields, adding: true });
    else if (Object.keys(fields).length) await send({ name: mode.name, fields });
  }
  if (S.modes.default !== to.default) {
    await saveOption("default_mode", to.default);
    await loadModes();
  }
  Object.assign(S, { modeOpen: named(to, S.modeOpen) ? S.modeOpen : renamed && S.modeOpen === renamed.from ? renamed.to : "", modeDraft: {}, modeState: "" });
}

function didModes(before, { said, undone, was = "", name = "" }, options) {
  const after = S.modes;
  if (!before?.modes || !after?.modes) return;
  const renamed = was && was !== name;
  did({
    said,
    undone,
    back: () => turnModes(after, before, renamed ? { from: name, to: was } : null),
    again: () => turnModes(before, after, renamed ? { from: was, to: name } : null),
  }, options);
}

/* Client and project dictionaries (modes.js): one change to one list, from what it was to what it is,
   { name, entries } or null for none. The service is told what it should find, and leaves alone a list
   that another window has changed since. ``used``: the modes one is removed from, and where in each;
   ``draft``: what was typed in it and not saved. */

// Answers the file the list was shared in, if removing it ended that (shared_words.py).
async function turnWords(from, to, used = []) {
  let file = "";
  const send = async (body) => {
    const { unshared, ...modes } = await sendJson("/api/modes", "POST", body);
    S.modes = modes;
    file ||= unshared;
  };
  if (!to) await send({ dictionary: from.name, entries: null, was: from.entries });
  else if (!from) await send({ dictionary: to.name, entries: to.entries, adding: true });
  else await send({ dictionary: to.name, entries: to.entries, was: from.entries, ...(to.name === from.name ? {} : { previous: from.name }) });
  for (const { mode, at } of to ? used : []) {
    const lists = findMode(mode)?.dictionaries;
    if (lists && !lists.includes(to.name)) await send({ name: mode, fields: { dictionaries: [...lists.slice(0, at), to.name, ...lists.slice(at)] } });
  }
  Object.assign(S, { wordSet: to?.name || "", wordState: "", wordsOpen: true });
  return file;
}

function didWordSet(before, after, { said, undone, used, draft, file }) {
  // What comes back is the list alone: who gets its words is for the user to say again.
  const ended = (shared) => {
    if (!shared) return;
    const gone = `. ${shared} no longer gets its words`;
    const back = `, but ${shared} no longer gets its words: publish them again`;
    Object.assign(step, { said: said + (after ? back : gone), undone: undone + (after ? gone : back) });
  };
  const back = async () => {
    ended(await turnWords(after, before, used));
    if (draft) S.wordDrafts.set(before.name, draft);
  };
  const again = async () => {
    ended(await turnWords(before, after));
    if (draft) S.wordDrafts.delete(before.name);
  };
  const step = { said, undone, back, again };
  ended(file);
  did(step);
}

/* Settings: a switch or a choice. */

// The value a setting has now, wherever the service lists it.
function optionNow(key) {
  const { switches = {}, options = {} } = S.settings || {};
  if (key in switches) return Boolean(switches[key]);
  if (key in options) return options[key];
  if (S.settings && key in S.settings) return S.settings[key];
  return { default_mode: S.modes?.default, language: S.speech?.language, model: S.speech?.model, meeting_model: S.speech?.meeting_model, microphone: S.speech?.microphone }[key];
}

const settingName = (key) => SWITCHES.find((spec) => spec[0] === key)?.[1] || OPTIONS[key]?.[0] || "";

// Whether words leave this computer, and what an assistant gets or may change.
const OUTWARD = new Set(["never_send", "mcp_allow_changes", "mcp_ask_by_voice"]);

// ``also``: the settings that one changed with it, { key: what each was }, put back after it.
function didOption(key, was, value, { also = {}, ...options } = {}) {
  if (OUTWARD.has(key)) cannot(SENDING);
  if (OUTWARD.has(key) || was === undefined || was === value) return false;
  const put = (to, others = {}) => async () => {
    await saveOption(key, to);
    for (const [other, had] of Object.entries(others)) if (had !== undefined && optionNow(other) !== had) await saveOption(other, had);
    if (key === "default_mode") await loadModes();
  };
  const name = settingName(key);
  const now = (to) => (typeof to === "boolean" && name ? `“${name}” is ${to ? "on" : "off"}` : name ? `“${name}” is changed` : "Saved");
  did({ said: now(value), undone: typeof was === "boolean" && name ? now(was) : name ? `“${name}” is as it was` : "As it was", back: put(was, also), again: put(value) }, options);
  return true;
}

// Whatever else is saved by sending one thing or another.
function didSend(said, undone, path, was, now, take) {
  const send = (body) => async () => take(await sendJson(path, "POST", body));
  did({ said, undone, back: send(was), again: send(now) });
}

const takeSettings = (response) => {
  S.settings = response.settings || S.settings;
};
