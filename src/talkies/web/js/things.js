"use strict";

/* ---------- Your things: where they are, all of them out as a folder, and another Talkies' in ----------

   S.things: what the service said of them (/api/things); `out`, the form for the folder while it
   is open; `work`, the one being written; `file`, what another Talkies' file has that isn't the
   same here, and which of it is ticked; `came`, what was brought in, until the page is left. */

S.things = { all: null, out: null, work: null, problem: "", file: null, came: null };

// The parts of "Words and settings.json", as bring.PARTS has them: nothing else is sent.
const BRING_PARTS = ["words", "replacements", "snippets", "styles", "modes", "rewrites_by_app", "transforms", "settings", "write_up_templates", "dictionaries"];
const BRING_MOST = 3_500_000;
const BRING_GROUPS = [
  ["words", "Dictionary"], ["dictionaries", "Client and project dictionaries"], ["snippets", "Snippets"], ["modes", "Modes"], ["rewrites", "Rewrites by app"],
  ["transforms", "Transforms"], ["templates", "Write-up templates"], ["styles", "Style by app"], ["settings", ""],
];
// What was sent, a group at a time, each with its name: [["Dictionary", [one, ...]], ...].
const bringGroups = (items) =>
  BRING_GROUPS.map(([group, name]) => [name || pageLabel(group), items.filter((one) => one.group === group)]).filter(([, some]) => some.length);
const finder = () => (mac() ? "Finder" : "Files");

async function loadThings() {
  const response = await getJson("/api/things");
  S.things.all = response;
  S.things.work = response.work.state === "none" ? null : response.work;
  followTakeOut();
}

function mountThings() {
  nodes.page.innerHTML = '<div data-region="things-where"></div><div data-region="things-out"></div><div data-region="things-in"></div>';
}

function updateThings() {
  const where = region("things-where");
  if (!where) return;
  draw(where, thingsWhere());
  if (!S.things.all) return;
  draw(region("things-out"), thingsOut());
  draw(region("things-in"), thingsIn());
}

/* ---- where they are ---- */

function thingsWhere() {
  const { all } = S.things;
  if (!all) return '<p class="empty">Loading…</p>';
  const { words, sound, models } = all;
  const { dictation, note, meeting } = words.counts;
  const since = (value) => (value ? `, since ${dateSince(value)}` : "");
  const counted = [[dictation, "dictation"], [note, "voice note"], [meeting, "meeting"]].filter(([n]) => n).map(([n, word]) => `${fmt(n)} ${plural(n, word)}`);
  const said = counted.length > 1 ? `${counted.slice(0, -1).join(", ")} and ${counted.at(-1)}` : counted[0];
  const row = (what, name, detail, bytes) =>
    `<div class="fr"><span><b>${name}</b><span class="s">${esc(detail)}</span></span><span class="acts"><span class="v">${sizeOf(bytes)}</span>${bytes ? `<button type="button" class="btn" data-action="things-show" data-what="${what}" aria-label="Show ${name.toLowerCase()} in ${finder()}">Show in ${finder()}</button>` : ""}</span></div>`;
  return `<div class="head"><div><h2 class="big">Everything is on ${where()}</h2><p class="lead">What you said, its sound and the models that write it down. <button type="button" class="link" data-page-link="left">See what left it</button></p></div>${takeOutButton()}</div>
    <div class="grp things">${[
      row("words", "Words", said ? `${said}${since(words.since)}` : "None yet", words.bytes),
      row("sound", "Sound", sound.count ? `${fmt(sound.count)} ${plural(sound.count, "recording")}${since(sound.since)}` : "None is kept", sound.bytes),
      row("models", "Models", models.count ? "Downloaded once. They hold nothing of yours" : "None downloaded yet", models.bytes),
    ].join("")}</div>`;
}

const sizeOf = (bytes) => (bytes ? (bytes < 1e6 ? "Under 1 MB" : sizeLabel(bytes)) : "");

/* ---- all of them out ---- */

// The page's main action, at its head until it is pressed: from then on what it does is below.
function takeOutButton() {
  const { out, work, all } = S.things;
  if (out || (work && work.state !== "stopped")) return "";
  const none = !all.takeout.items && !all.takeout.private.items;
  return `<span class="acts"><button type="button" class="btn pri" data-action="things-out"${none ? " disabled" : ""}>Take everything out…</button></span>`;
}

function thingsOut() {
  const { out, work, problem } = S.things;
  const head = '<div class="sh tall"><h2>Take everything out</h2></div>';
  const about = '<p class="note">A folder anybody can read without Talkies: a page for each thing you said, by year and month, with its sound beside it. Your dictionary, snippets, modes and settings are in it too.</p>';
  if (work?.state === "working") {
    const share = work.of ? Math.round((work.done / work.of) * 100) : 0;
    return `${head}<div class="grp out"><p role="status">${work.stopping ? "Stopping, and removing what was written…" : `Writing ${fmt(work.done)} of ${fmt(work.of)}`}</p><span class="meter" role="progressbar" aria-label="Taking everything out" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${share}"><i style="width:${share}%"></i></span><div class="acts"><button type="button" class="btn" data-action="things-stop"${work.stopping ? " disabled" : ""}>Stop ${keyCap("esc")}</button><span class="s">You can go on using Talkies, or leave this page.</span></div></div>`;
  }
  if (out) return `${head}${about}${outForm(out, problem)}`;
  let last = "";
  if (work?.state === "done") {
    last = `<div class="grp out"><p role="status"><b>Saved in ${esc(work.folder)}</b></p>${work.left.length ? `<p class="s">Not in it: ${esc(work.left.join(", "))}.</p>` : ""}<div class="acts"><button type="button" class="btn pri" data-action="things-show" data-what="takeout">Show in ${finder()}</button><button type="button" class="btn" data-action="things-out">Take out again…</button></div></div>`;
  } else if (work?.state === "failed") {
    last = `<div class="grp out"><p role="alert" class="warn">${esc(work.error)}.</p><div class="acts"><button type="button" class="btn pri" data-action="things-out">Try again…</button></div></div>`;
  } else if (work?.state === "stopped") {
    last = '<p class="note" role="status">Stopped. Nothing of it was left behind.</p>';
  }
  const none = !S.things.all.takeout.items && !S.things.all.takeout.private.items;
  return `${head}${about}${last}${none ? '<p class="note">Nothing to take out yet.</p>' : ""}`;
}

function outBytes(out) {
  const { text, sound, private: own } = S.things.all.takeout;
  return text + (out.sound ? sound : 0) + (out.private ? own.text + (out.sound ? own.sound : 0) : 0);
}

function outForm(out, problem) {
  const { places, items, sound, sounds, private: own, discarded } = S.things.all.takeout;
  const place = places.find((one) => one.path === out.place);
  const n = items + (out.private ? own.items : 0);
  const size = outBytes(out);
  const tight = place && place.free < size + 2e8;
  // iCloud can have a Mac's Desktop and Documents, and whoever has it on may have forgotten that.
  const synced = mac() && ["Desktop", "Documents"].includes(place?.name) ? " If iCloud keeps your Desktop and Documents, it gets a copy: save it in Downloads if you don’t want that." : "";
  const tick = (name, label, detail) =>
    `<label class="oline"><input type="checkbox" class="check" name="${name}" data-input="things-${name}"${out[name] ? " checked" : ""}><span>${label}<span class="s">${detail}</span></span></label>`;
  return `<form class="grp out" data-form="things-out">
    <label class="where">Save in<select class="pop" name="place" data-input="things-place">${places.map((one) => `<option value="${esc(one.path)}"${one.path === out.place ? " selected" : ""}>${esc(one.name)}, ${sizeOf(one.free)} free</option>`).join("")}<option value=""${out.place ? "" : " selected"}>Another folder…</option></select></label>
    ${out.place ? "" : `<label class="where">Its path<input class="field" name="folder" data-input="things-folder" value="${esc(out.folder)}" placeholder="~/Documents/Backups" autocomplete="off" autocapitalize="off" spellcheck="false"></label>`}
    ${sounds ? tick("sound", "With the sound", `${fmt(sounds)} ${plural(sounds, "recording")}, ${sizeOf(sound)}`) : ""}
    ${own.items ? tick("private", "With private items", `${fmt(own.items)} ${plural(own.items, "item")} you marked private`) : ""}
    <p class="size" role="status">${fmt(n)} ${plural(n, "page")}, about ${sizeOf(size)}.${tight ? ' <span class="warn">There isn’t room for that there.</span>' : ""}${discarded ? ` <span class="s">${fmt(discarded)} discarded ${plural(discarded, "recording")} ${discarded === 1 ? "stays" : "stay"} out.</span>` : ""}</p>
    <p class="open"><b>The folder isn’t protected.</b> Whoever has it can read it, and hear it. No passwords, keys or voiceprints are put in it.${synced}</p>
    ${problem ? `<p class="warn" role="alert">${esc(problem)}.</p>` : ""}
    <div class="acts"><button type="submit" class="btn pri"${tight || !n ? " disabled" : ""}>Save the folder ${keyCap("↵")}</button><button type="button" class="btn" data-action="things-out-close">Cancel ${keyCap("esc")}</button></div>
  </form>`;
}

async function openTakeOut() {
  await loadThings(); // what is free, and how much there is, as it is now
  const { places } = S.things.all.takeout;
  S.things.out = { place: places[0]?.path || "", folder: "", sound: true, private: false };
  S.things.problem = "";
  updateThings();
  region("things-out")?.querySelector('[name="place"]')?.focus();
}

async function startTakeOut() {
  const { out } = S.things;
  if (!out || out.busy) return;
  out.busy = true; // Return pressed twice writes one folder
  try {
    S.things.work = await sendJson("/api/things/out", "POST", { folder: out.place || out.folder, sound: out.sound, private: out.private });
    S.things.out = null;
    S.things.problem = "";
    followTakeOut();
  } catch (error) {
    S.things.problem = error.message.replace(/\.$/, "");
  }
  out.busy = false;
  updateThings();
}

async function stopTakeOut() {
  S.things.work = await sendJson("/api/things/out/stop", "POST", {});
  updateThings();
}

// Asked again while one is being written, wherever the user is: its end is said on any page.
let takeOutTimer = null;
function followTakeOut() {
  window.clearTimeout(takeOutTimer);
  if (S.things.work?.state !== "working") return;
  takeOutTimer = window.setTimeout(async () => {
    try {
      S.things.work = await getJson("/api/things/out");
    } catch {
      /* asked again */
    }
    const { work } = S.things;
    if (S.page === "things") updateThings();
    else if (work.state === "done") showToast(`Everything is saved in ${work.folder}`);
    else if (work.state === "failed") showToast(`Not everything could be taken out. ${work.error}`, "error");
    followTakeOut();
  }, 500);
}

/* ---- another Talkies' words and settings in ---- */

function thingsIn() {
  const { file, came } = S.things;
  const head = '<div class="sh tall"><h2>Bring things in from another computer</h2></div>';
  const pick = '<input type="file" accept=".json,application/json" data-input="things-file" hidden aria-label="Words and settings from another Talkies">';
  if (file?.problem) return `${head}<p class="note warn" role="alert">${esc(file.problem)}.</p><div class="acts">${pick}<button type="button" class="btn" data-action="things-pick">Choose another file…</button></div>`;
  if (file) return `${head}${bringForm(file)}`;
  const said = came
    ? `<div class="grp out"><p role="status"><b>${came.done.length ? `${fmt(came.done.length)} ${plural(came.done.length, "thing")} came in` : "Nothing came in"}</b></p>${bringLines(came.done)}${came.refused.length ? `<p class="warn">Not brought in:</p>${bringLines(came.refused)}` : ""}</div>`
    : "";
  return `${head}<p class="note">Take everything out there, then choose “Words and settings.json” in its folder. You see what is new and what is different first, and nothing here is replaced unless you tick it.</p>${said}<div class="acts">${pick}<button type="button" class="btn" data-action="things-pick">Choose the file…</button></div>`;
}

const bringSwitch = (key) => SWITCHES.find((one) => one[0] === key);

function bringName({ group, name }) {
  if (group === "settings") return name === "cleanup_level" ? "Cleanup" : bringSwitch(name)?.[1] || OPTIONS[name]?.[0] || name.replaceAll("_", " ");
  return (group === "styles" && STYLE_KINDS.find((one) => one[0] === name)?.[1]) || name;
}

function bringValue({ group, name }, value) {
  if (group === "settings" || group === "styles") {
    const choices = name === "cleanup_level" ? CLEANUP_LEVELS : group === "styles" ? STYLE_CHOICES : OPTIONS[name]?.[2];
    const found = Array.isArray(choices) ? choices.find((one) => String(one[0]) === value) : null;
    return found ? found[1] : value || "nothing";
  }
  return value.replace(/\s+/g, " ").trim().slice(0, 160);
}

function bringLines(items) {
  const line = (one) => {
    const value = bringValue(one, one.there);
    const said = value === one.name ? "" : ` <span class="word-h">${"here" in one ? `${esc(bringValue(one, one.here))} → ` : ""}${esc(value)}</span>`;
    return `<li><b>${esc(bringName(one))}</b>${said}${one.note ? `<span class="s">${esc(one.note.replace(/^./, (c) => c.toUpperCase()))}</span>` : ""}</li>`;
  };
  const parts = bringGroups(items);
  return parts.length ? `<div class="came">${parts.map(([title, some]) => `<h3>${title}</h3><ul class="bring">${some.map(line).join("")}</ul>`).join("")}</div>` : "";
}

function bringForm(file) {
  const { items, same, left, ticked, busy } = file;
  const alike = same ? `${fmt(same)} ${plural(same, "thing")} ${same === 1 ? "is" : "are"} the same here already.` : "";
  const cancel = `<button type="button" class="btn" data-action="things-in-close">${items.length ? "Cancel" : "Close"} ${keyCap("esc")}</button>`;
  if (!items.length) return `<div class="grp out"><p role="status"><b>Nothing new in that file</b></p><p class="s">${alike}</p><div class="acts">${cancel}</div></div>`;
  const row = (one) => {
    const value = bringValue(one, one.there);
    const other = "here" in one ? `<span class="s">Here: ${esc(bringValue(one, one.here))}</span>` : "";
    return `<li><label class="oline"><input type="checkbox" class="check" data-input="things-one" data-id="${esc(one.id)}" data-focus="bring-${esc(one.id)}"${ticked.has(one.id) ? " checked" : ""}><span><b>${esc(bringName(one))}</b>${value === one.name ? "" : ` <span class="word-h">${esc(value)}</span>`}${other}</span></label></li>`;
  };
  const part = (title, note, some, kind) => {
    if (!some.length) return "";
    const all = some.every((one) => ticked.has(one.id));
    return `<section><div class="sh"><h2>${title}</h2>${some.length > 1 ? `<button type="button" class="link" data-action="things-all" data-kind="${kind}">${all ? "Choose none" : `Choose all ${fmt(some.length)}`}</button>` : ""}</div><p class="s">${note}</p>${bringGroups(some).map(([name, list]) => `<h3>${name}</h3><ul class="bring">${list.map(row).join("")}</ul>`).join("")}</section>`;
  };
  const fresh = items.filter((one) => !("here" in one));
  const other = items.filter((one) => "here" in one);
  return `<form class="grp out" data-form="things-in">
    ${part("New here", "Added to what you have.", fresh, "new")}
    ${part("Different here", "One you tick replaces what you have here.", other, "other")}
    <p class="s">${alike}${left.length ? ` Left out: ${esc(left.join(", "))}.` : ""} The microphone, models, shortcuts to talk, what may leave ${where()} and how long things are kept stay as they are here.</p>
    <div class="acts"><button type="submit" class="btn pri"${ticked.size && !busy ? "" : " disabled"}>Bring in ${fmt(ticked.size)} ${keyCap("↵")}</button>${cancel}</div>
  </form>`;
}

async function readBringFile(file) {
  const wrong = (problem) => {
    S.things.file = { problem };
    updateThings();
  };
  S.things.came = null;
  let kept = null;
  try {
    kept = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
  } catch {
    /* said below */
  }
  if (!kept || typeof kept !== "object" || Array.isArray(kept)) return wrong("Talkies can’t read that file. Choose “Words and settings.json”, in the folder the other Talkies wrote");
  // Only what can be taken in is sent: "Everything.json" has the words of every recording too.
  const given = Object.fromEntries(BRING_PARTS.filter((part) => part in kept).map((part) => [part, kept[part]]));
  if (JSON.stringify(given).length > BRING_MOST) return wrong("There is more in that file than Talkies can take in at once");
  try {
    const { items, same, left } = await sendJson("/api/things/look", "POST", { given });
    S.things.file = { given, items, same, left, ticked: new Set(items.filter((one) => !("here" in one)).map((one) => one.id)) };
  } catch (error) {
    return wrong(error.message.replace(/\.$/, ""));
  }
  updateThings();
  region("things-in")?.querySelector('[type="submit"]')?.focus({ preventScroll: true });
}

async function bringIn() {
  const { file } = S.things;
  if (!file?.ticked?.size || file.busy) return;
  file.busy = true;
  updateThings();
  try {
    S.things.came = await sendJson("/api/things/bring", "POST", { given: file.given, ids: [...file.ticked] });
    S.things.file = null;
    cannot("What was brought in from a file can’t be undone in one go");
    await loadSettings(); // the words, and the count beside Dictionary
  } catch (error) {
    file.busy = false;
    showToast(error.message, "error");
  }
  updateThings();
}

/* ---- what the page is told ---- */

async function thingsAction(action, target) {
  if (!action.startsWith("things-")) return false;
  try {
    if (action === "things-show") await sendJson("/api/things/show", "POST", { what: target.dataset.what });
    else if (action === "things-out") await openTakeOut();
    else if (action === "things-out-close") closeThings();
    else if (action === "things-stop") await stopTakeOut();
    else if (action === "things-pick") region("things-in").querySelector('[data-input="things-file"]').click();
    else if (action === "things-in-close") closeThings("file");
    else if (action === "things-all") {
      const { items, ticked } = S.things.file;
      const some = items.filter((one) => ("here" in one) === (target.dataset.kind === "other"));
      const all = some.every((one) => ticked.has(one.id));
      for (const one of some) ticked[all ? "delete" : "add"](one.id);
      updateThings();
    }
  } catch (error) {
    showToast(error.message, "error");
  }
  return true;
}

function closeThings(what = "out") {
  S.things[what] = null;
  S.things.problem = "";
  updateThings();
  nodes.page.querySelector(`[data-action="${what === "out" ? "things-out" : "things-pick"}"]`)?.focus();
}

async function thingsChange(target) {
  const kind = target.dataset.input || "";
  const { out, file } = S.things;
  if (kind === "things-file") {
    const [picked] = target.files || [];
    target.value = ""; // the same file can be chosen again
    if (picked) await readBringFile(picked);
  } else if (kind === "things-one") {
    file.ticked[target.checked ? "add" : "delete"](target.dataset.id);
    updateThings();
  } else if (kind === "things-sound" || kind === "things-private") {
    out[kind.slice(7)] = target.checked;
    updateThings();
  } else if (kind === "things-place") {
    out.place = target.value;
    S.things.problem = "";
    updateThings();
    if (!out.place) region("things-out").querySelector('[name="folder"]').focus();
  } else return false;
  return true;
}

function thingsKey(event) {
  if (S.page !== "things" || event.isComposing) return false;
  // Return in a pull-down doesn't send its form by itself, and Save says it does.
  if (event.key === "Enter" && event.target.dataset?.input === "things-place") {
    event.preventDefault();
    startTakeOut();
    return true;
  }
  if (event.key !== "Escape") return false;
  const { out, work, file } = S.things;
  if (out) closeThings();
  else if (file) closeThings("file");
  else if (work?.state === "working" && !work.stopping) stopTakeOut();
  else return false;
  event.preventDefault();
  return true;
}
