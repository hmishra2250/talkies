"use strict";

/* Settings, Move from another app: which apps are here (by folder name, asked for only when the
   button is pressed), what one of them has, a switch for each kind, and taking it out again. */

S.move = { apps: null, busy: "", found: null, on: {}, undoing: "", error: "", done: "" };

const MOVE_ONE = { words: "word", replacements: "replacement", snippets: "snippet", styles: "style", modes: "mode", apps: "app", dictations: "dictation", notes: "file", meetings: "meeting", audio: "recording" };
const MOVE_WHAT = {
  words: "Spelled your way",
  styles: "How dictations read in an app. They’re listed under Style by app",
  dictations: "In History and Insights, at the time you said them",
  notes: "In Voice notes, with the file’s name",
  meetings: "With speakers, notes and summaries. An assistant you’ve connected can read them, like any meeting",
  audio: "Copied into Talkies, which can take a while",
};

const moveCount = (kind, n) => `${fmt(n)} ${plural(n, MOVE_ONE[kind] || kind)}`;
const moveCounts = (counts) => Object.keys(MOVE_ONE).filter((kind) => counts?.[kind]).map((kind) => moveCount(kind, counts[kind])).join(", ");
const moveWorkedOn = (counts) => moveCounts(counts).replace(/, ([^,]*)$/, " and $1");
const moveSize = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${fmt(Math.max(1, Math.round(bytes / 1e6)))} MB`);

function moveGroup() {
  const m = S.move;
  const names = mac() ? "Superwhisper, VoiceInk, MacWhisper, Handy, Aqua Voice or Wispr Flow" : "Handy"; // the others are Mac apps
  let rows;
  if (!m.apps) {
    rows = [
      `<div class="fr"><span><b>Words, replacements and past transcripts</b><span class="s">From ${names}. Looks for their folders by name and opens nothing until you choose</span></span><button type="button" class="btn" data-action="move-look"${m.busy ? " disabled" : ""}>${m.busy ? "Looking…" : "Look for apps"}</button></div>`,
    ];
  } else {
    const shown = m.apps.filter((app) => app.found || app.imported || moveWorkedOn(app.worked_on));
    rows = shown.flatMap((app) => (m.found?.app === app.key ? movePreviewRows(m) : m.undoing === app.key ? [moveUndoRow(app, m)] : [moveAppRow(app, m)]));
    if (!shown.length) rows.push(`<div class="fr"><span><b>None of them is on this computer</b><span class="s">Talkies looked for ${names}</span></span><button type="button" class="btn" data-action="move-look">Look again</button></div>`);
  }
  const fileRow = `<div class="fr"><span><b>Dictionary from a file</b><span class="s">CSV, JSON, Hex words (.hexwords) or one word per line. Preview before importing. Existing entries keep their current spelling</span></span><input type="file" accept=".csv,.json,.hexwords,.txt" data-input="move-file" aria-label="Dictionary file" hidden><button type="button" class="btn" data-action="move-pick"${m.busy ? " disabled" : ""}>Choose file…</button></div>`;
  if (m.found?.app === "file" && !m.apps?.some(app => app.key === "file")) rows.push(...movePreviewRows(m));
  rows.push(fileRow);
  const state = m.error ? `<p class="form-state err" role="alert">${esc(m.error)}</p>` : m.done ? `<p class="form-state" role="status">${esc(m.done)}</p>` : "";
  if (state) rows.push(`<div class="move-state">${state}</div>`);
  rows[0] = named("move-from", rows[0]);
  return ["Move from another app", rows, `Nothing is changed in the other app, and importing sends nothing anywhere. For an app’s folder from another computer, run <code>talkies import --help</code> in a terminal${commandFirst()}.`, true];
}

function moveAppRow(app, m) {
  const busy = m.busy === app.key;
  const counting = m.busy === `count ${app.key}`;
  const at = app.imported ? new Date(app.imported.at) : null;
  const when = at && !Number.isNaN(at.getTime()) ? `Imported ${at.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}` : app.imported ? "Imported" : "";
  // What Remove left, because the user has worked on it: deleted only when they ask for that.
  const left = app.imported ? "" : moveWorkedOn(app.worked_on);
  const here = [app.found ? when || "Found on this computer" : `${when ? `${when}. ` : ""}No longer on this computer`, left ? `Still in History: ${left} you’ve worked on` : ""].filter(Boolean).join(". ");
  const look = app.found ? `<button type="button" class="btn" data-action="move-preview" data-app="${esc(app.key)}"${m.busy ? " disabled" : ""}>${busy ? "Reading…" : app.imported ? "Look for more" : "See what it has"}</button>` : "";
  const undo = app.imported ? `<button type="button" class="btn" data-action="move-undo" data-app="${esc(app.key)}"${m.busy ? " disabled" : ""}>${counting ? "Checking…" : "Remove…"}</button>` : left ? `<button type="button" class="btn" data-action="move-undo" data-app="${esc(app.key)}"${m.busy ? " disabled" : ""}>${counting ? "Checking…" : "Delete those…"}</button>` : "";
  return `<div class="fr"><span><b>${esc(app.name)}</b><span class="s">${esc(here)}</span></span><span class="acts" style="margin:0">${look}${undo}</span></div>`;
}

/* Remove takes out what is as it was imported. What the user has worked on since stays, and
   deleting that is a question of its own, asked once the rest has gone. */
function moveUndoRow(app, m) {
  const busy = m.busy === app.key;
  const name = esc(app.name);
  const mine = moveWorkedOn(app.worked_on);
  if (app.key === "file") return `<div class="fr" role="alertdialog" aria-label="Remove imported dictionaries?"><span><b>Remove entries from all imported dictionary files?</b><span class="s">This covers every dictionary file you have imported. Entries you changed since stay. Your original files are untouched</span></span><span class="acts"><button type="button" class="btn del" data-action="move-undo-yes" data-app="file"${busy ? " disabled" : ""}>${busy ? "Removing…" : "Remove imported entries"}</button><button type="button" class="btn" data-action="move-cancel"${busy ? " disabled" : ""}>Cancel</button></span></div>`;
  const [title, about, verb, doing] = app.imported
    ? [`Remove what came from ${name}?`, `Its words and transcripts leave Talkies.${mine ? ` What you’ve worked on since stays in History: ${mine}.` : ""} Dictionary entries you’ve changed since stay too, and ${name} isn’t touched`, "Remove", "Removing…"]
    : [`Delete ${mine} you’ve worked on?`, `From ${name}, with your corrections, titles, notes and write-ups. This can’t be undone`, "Delete", "Deleting…"];
  return `<div class="fr" role="alertdialog" aria-label="${title}"><span><b>${title}</b><span class="s">${about}</span></span><span class="acts" style="margin:0"><button type="button" class="btn del" data-action="move-undo-yes" data-app="${esc(app.key)}"${app.imported ? "" : ' data-worked="1"'}${busy ? " disabled" : ""}>${busy ? doing : verb}</button><button type="button" class="btn" data-action="move-cancel"${busy ? " disabled" : ""}>Cancel</button></span></div>`;
}

function movePreviewRows(m) {
  const found = m.found;
  const busy = m.busy === found.app;
  const fresh = found.kinds.filter((kind) => kind.new);
  // Recordings go with their transcripts, and apps with their modes: with none of those coming
  // over, there is nothing for them to go with.
  const past = ["dictations", "notes", "meetings"].some((key) => m.on[key]);
  const alone = (key) => (key === "audio" && !past) || (key === "apps" && !m.on.modes);
  const rows = [
    `<div class="fr"><span><b>${esc(found.app === "file" ? m.upload?.name || found.name : found.name)}</b><span class="s">${fresh.length ? "Choose what to bring over" : found.kinds.length ? "Everything it has is already here" : "Nothing in it that Talkies can keep"}</span></span></div>`,
  ];
  for (const kind of fresh) {
    const what = [kind.bytes ? moveSize(kind.bytes) : "", kind.note || MOVE_WHAT[kind.key] || ""].filter(Boolean).join(". ");
    const already = kind.already ? `${fmt(kind.already)} more already here` : "";
    const lines = [what, already].filter(Boolean).join(". ");
    const off = busy || alone(kind.key);
    rows.push(
      `<div class="fr move-kind"><span><b>${moveCount(kind.key, kind.new)}</b>${lines ? `<span class="s">${esc(lines)}</span>` : ""}${kind.samples.map((line) => `<span class="s eg">${esc(line)}</span>`).join("")}</span><button type="button" class="sw" role="switch" aria-checked="${Boolean(m.on[kind.key]) && !alone(kind.key)}" aria-label="Bring over ${moveCount(kind.key, kind.new)}" data-action="move-kind" data-key="${esc(kind.key)}"${off ? " disabled" : ""}><span></span></button></div>`,
    );
  }
  if (found.left.length) {
    rows.push(`<details class="move-left"${m.left ? " open" : ""}><summary data-action="move-left">What stays behind <span class="s">${fmt(found.left.length)}</span></summary><ul>${found.left.map((line) => `<li>${esc(line)}</li>`).join("")}</ul></details>`);
  }
  const some = fresh.some((kind) => !["audio", "apps"].includes(kind.key) && m.on[kind.key]);
  const go = fresh.length ? `<button type="button" class="btn pri" data-action="move-apply"${busy || !some ? " disabled" : ""}>${busy ? "Importing…" : "Import"}</button>` : "";
  rows.push(`<div class="fr"><span class="s">${fresh.length ? (found.app === "file" ? "Replacements apply across apps. Remove later covers all dictionary file imports" : "You can take it out again from here") : ""}</span><span class="acts" style="margin:0">${go}<button type="button" class="btn" data-action="move-cancel"${busy ? " disabled" : ""}>${fresh.length ? "Cancel" : "Close"}</button></span></div>`);
  return rows;
}

/* One request at a time; ``busy`` names the app (or "look") its buttons wait for. */
async function moveAsk(busy, ask, then) {
  if (S.move.busy) return;
  Object.assign(S.move, { busy, error: "", done: "" });
  if (S.page === "settings") updatePage();
  try {
    then(await ask());
  } catch (error) {
    S.move.error = error.message;
  }
  S.move.busy = "";
  if (S.page === "settings") updatePage();
}

const moveSend = (action, app, more = {}) => () => sendJson("/api/import", "POST", { action, app, ...more });

async function moveLook() {
  await moveAsk("look", () => getJson("/api/import"), (response) => Object.assign(S.move, { apps: response.apps, upload: null, found: null, undoing: "" }));
}

async function moveAction(action, target) {
  const m = S.move;
  const key = target.dataset.app;
  if (action === "move-pick") {
    nodes.page.querySelector('[data-input="move-file"]')?.click();
  } else if (action === "move-open") {
    // From the Dictionary: to the row itself, with the apps already looked for.
    showSetting("move-from");
    await moveLook();
  } else if (action === "move-look") {
    await moveLook();
  } else if (action === "move-preview") {
    await moveAsk(key, moveSend("preview", key), (response) => {
      Object.assign(m, { found: response, upload: null, undoing: "", left: false, on: Object.fromEntries(response.kinds.map((kind) => [kind.key, kind.on && kind.new > 0])) });
    });
  } else if (action === "move-kind") {
    m.on[target.dataset.key] = !m.on[target.dataset.key];
    updatePage();
  } else if (action === "move-left") {
    m.left = !m.left; // the browser opens it; this is for the next time the page is drawn
  } else if (action === "move-cancel") {
    Object.assign(m, { found: null, upload: null, undoing: "", error: "" });
    updatePage();
  } else if (action === "move-undo") {
    // What the user has worked on is counted now, for the question to say: the list doesn't.
    await moveAsk(`count ${key}`, moveSend("worked_on", key), (response) => {
      const app = m.apps.find((one) => one.key === key);
      app.worked_on = response.worked_on;
      const some = app.imported || moveWorkedOn(app.worked_on);
      Object.assign(m, { found: null, undoing: some ? key : "", done: some ? "" : `Nothing from ${response.name} that you’ve worked on is left.` });
    });
  } else if (action === "move-apply") {
    const kinds = m.found.kinds.filter((kind) => kind.new && m.on[kind.key] && (kind.key !== "apps" || m.on.modes)).map((kind) => kind.key);
    await moveAsk(m.found.app, moveSend("apply", m.found.app, { kinds, ...(m.found.app === "file" ? { upload: m.upload } : {}) }), (response) => {
      moved(response, `Imported from ${response.name}: ${moveCounts(response.added) || "nothing new"}.`);
    });
  } else if (action === "move-undo-yes") {
    const worked = Boolean(target.dataset.worked);
    await moveAsk(key, moveSend("undo", key, worked ? { worked_on: true } : {}), (response) => {
      const { settings, history } = response.removed;
      if (worked) return moved(response, `Deleted what you’d worked on from ${response.name}: ${fmt(history)} from History.`);
      const mine = moveWorkedOn(response.worked_on);
      const kept = response.kept ? ` Kept ${fmt(response.kept)} you’ve changed or use.` : "";
      moved(response, `Removed what came from ${response.name}: ${fmt(settings)} from the dictionary and settings, ${fmt(history)} from History.${kept}${mine ? ` Still in History: ${mine} you’ve worked on.` : ""}`);
    });
  }
}

/* The dictionary, History and the lists made from it are not what they were. */
function moved(response, done) {
  const m = S.move;
  if (response.settings) S.settings = response.settings;
  Object.assign(m, { found: null, upload: null, undoing: "", done });
  cannot(`What came from another app is taken out in ${pageLabel("settings")}, with Remove`);
  staleLists();
  S.meetings = null;
  refreshAfterMove();
}

async function refreshAfterMove() {
  try {
    const response = await getJson("/api/import");
    S.move.apps = response.apps;
    await loadStats();
  } catch {
    // The list as it was: looked for again with the button.
  }
  if (S.page === "settings") updatePage();
}

/* File bytes remain in this window until Apply, Cancel or leaving Settings. */
async function moveFile(input) {
  const file = input.files?.[0];
  if (!file || S.move.busy) return;
  input.value = "";
  const suffix = file.name.split(".").pop().toLowerCase();
  const limit = suffix === "hexwords" ? 8 * 1024 * 1024 : 5000000;
  if (!["csv", "json", "hexwords", "txt"].includes(suffix) || file.size > limit) {
    Object.assign(S.move, { found: null, upload: null, error: "Choose a CSV, JSON, Hex words or text file, up to 5 MB (8 MiB for Hex words)" });
    updatePage();
    return;
  }
  const request = Symbol();
  Object.assign(S.move, { fileRequest: request, found: null, upload: null });
  await moveAsk("file", async () => {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    const upload = { name: file.name, data: btoa(binary) };
    const found = await sendJson("/api/import", "POST", { action: "preview", app: "file", upload });
    return { upload, found };
  }, ({ upload, found }) => {
    if (S.page !== "settings" || S.move.fileRequest !== request) return;
    Object.assign(S.move, { upload, found, undoing: "", left: false, on: Object.fromEntries(found.kinds.map(kind => [kind.key, kind.on && kind.new > 0])) });
  });
}
