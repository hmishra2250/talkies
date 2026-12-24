"use strict";

/* "Write notes on this Mac", for somebody with no model here yet. The button is the first choice
   where a meeting has no notes and nothing can write them. Its sheet says what is about to be
   fetched, how big it is, how long that takes and what to expect of it; one press on it does the
   rest (notes_here.py), and the notes that were asked for are written by themselves. */

const HERE_BUSY = ["look", "install", "start", "run", "model", "fetch", "write"];
const hereBusy = () => HERE_BUSY.includes(S.notesHere?.phase);
const hereWaits = (id) => hereBusy() && (S.notesHere.meetings || []).includes(id);
const hereLabel = () => `Write notes on ${where()}`;

// The choices under "Not written up yet": here first, then who would be given the transcript.
function hereFirst(id, select, { privateOnly = false, shut = false } = {}) {
  if (hereWaits(id)) return `<div class="writeup here">${hereProgress()}</div>`;
  const out = [["claude", "Claude", "Anthropic"], ["chatgpt", "ChatGPT", "OpenAI"]]
    .map(([key, label, company]) => `<button type="button" class="link" data-action="write-up" data-with="${key}" data-id="${id}" title="Gives ${company} the whole transcript">${label}</button>`)
    .join(" or ");
  const more = shut && !privateOnly
    ? "“Never send anything” is on, so nothing else is offered."
    : privateOnly ? "The meeting is private, and stays here." : `Or give the transcript to ${out}.`;
  return `<div class="writeup here"><button type="button" class="btn pri" data-action="notes-here" data-id="${id}" data-focus="notes-here" aria-haspopup="dialog">${hereLabel()}</button><span class="wu-in"><span class="note">as</span>${select}<span class="note">notes</span></span></div>
    <p class="note here-out">${more}</p>`;
}

const gigabytes = (bytes) => (bytes / 1e9).toFixed(1);

function minutesLeft(seconds) {
  if (!Number.isFinite(seconds)) return "";
  return seconds < 60 ? ", less than a minute left" : `, about ${Math.ceil(seconds / 60)} min left`;
}

function hereMeter({ done, total }) {
  const percent = Math.max(0, Math.min(100, Math.round((100 * done) / (total || 1))));
  return `<span class="meter" role="progressbar" aria-label="Download of the model" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span>`;
}

const hereSoFar = ({ done, total, left }) => (done >= total && total ? "Downloaded. Getting it ready…" : `${gigabytes(done)} of ${gigabytes(total)} GB${minutesLeft(left ?? NaN)}`);

// Under the meeting while its notes wait for the model, with the sheet closed.
function hereProgress() {
  const { phase, name, model } = S.notesHere;
  const say = {
    install: `Waiting for ${name} to be installed and opened`,
    start: `Starting ${name}`,
    run: `Waiting for ${name} to run`,
    model: `Waiting for a model in ${name}`,
    fetch: `Downloading ${model?.name}: ${hereSoFar(S.notesHere)}`,
  }[phase] || "Getting ready to write";
  return `<div class="here-wait"><span>${esc(say)}</span>${phase === "fetch" ? hereMeter(S.notesHere) : ""}<span class="note">The notes are written as soon as it is ready.</span></div><button type="button" class="btn" data-action="notes-here" data-focus="notes-here" aria-haspopup="dialog">Show</button>`;
}

/* ---------- the sheet ---------- */

function openNotesHere(id) {
  const item = knownItem(id);
  // Opened from the progress line without one: what is waited for.
  answering.notes = { id: id || S.notesHere?.meetings?.[0] || 0, what: item?.mode === "note" ? "voice note" : "meeting", template: S.template };
  Object.assign(answering, { found: null, error: "", html: null });
  drawNotesHere();
  answererSheet.showModal();
  return lookNotesHere();
}

async function loadNotesHere({ look = false } = {}) {
  const before = S.notesHere;
  let now;
  try {
    now = await getJson(look ? "/api/notes-here/look" : "/api/notes-here");
  } catch {
    return; // an older service, or none: said elsewhere
  }
  await gotNotesHere({ ...now, runner: now.runner || before?.runner }, before);
}

// What is new: done, and its notes are being written; or a step further, which is said aloud.
async function gotNotesHere(now, before) {
  S.notesHere = now;
  if (hereBusy()) followNotesHere();
  if (before && HERE_BUSY.includes(before.phase) && now.phase === "done") {
    if (answererSheet.open && answering.notes) closeAnswerers();
    await Promise.all([loadNotesModel({ fresh: true }), loadSettings(), loadHealth()]);
    showToast("The model is ready. The notes appear with the meeting");
    updatePage();
  } else if (before?.phase !== now.phase && now.phase === "failed" && !answererSheet.open) {
    showToast(now.error, "error");
  } else if (before?.phase !== now.phase && now.phase === "fetch") {
    tellReader(`Downloading ${now.model.name}`);
  }
}

let hereTimer = null;
function followNotesHere() {
  window.clearTimeout(hereTimer);
  hereTimer = window.setTimeout(async () => {
    await loadNotesHere();
    if (answererSheet.open && answering.notes) drawNotesHere();
    if (["meeting", "meetings", "history", "notes", "home"].includes(S.page)) updatePage();
  }, 1000);
}

// While nothing is under way: what is installed or started meanwhile shows by itself.
async function lookNotesHere() {
  window.clearTimeout(answering.timer);
  // While it is at work its own answers say how far it is; opened again after a reload, the sheet
  // still has to learn what is here.
  if (!hereBusy() || !S.notesHere.runner) await loadNotesHere({ look: true });
  if (!answering.notes || !answererSheet.open) return;
  drawNotesHere();
  answering.timer = window.setTimeout(lookNotesHere, 3000);
}

const hereRow = (step, done, title, detail, more = "") => `<li class="row"><span class="row-i"><span class="tick${done ? " done" : ""}" role="img" aria-label="${done ? "Done" : `Step ${step}`}">${done ? svg("check") : step}</span></span><span class="step"><span>${title}</span><span class="s">${detail}</span>${more}</span></li>`;

const minutesAt = (bytes, megabits) => Math.max(1, Math.ceil((bytes * 8) / (megabits * 1e6) / 60));

function hereSteps({ phase, say, run, runner, model }) {
  const name = runner.name;
  const app = {
    ready: `Running, with ${runner.model}`,
    no_model: runner.id === "ollama" ? `Running on ${where()}` : "Running, with no model in it yet",
    stopped: runner.do ? "Installed. Talkies starts it" : `Installed, not running. Start it in a terminal: ${runner.run || run || ""}`,
    absent: `A free app that runs models on ${where()}. You install it from its own page, ollama.com`,
  }[runner.state];
  const now = { install: "Install it from the page in your browser and open it. The rest goes by itself", start: say || "Starting it…", model: "Download a model in it. The rest goes by itself" }[phase];
  const writes = ["fetch", "write"].includes(phase);
  const running = writes || ["ready", "no_model"].includes(runner.state);
  const rows = [hereRow(1, running, esc(name), esc(writes ? `Running on ${where()}` : running ? app : now || app))];
  const size = `${gigabytes(model.size)} GB, downloaded once. About ${minutesAt(model.size, 100)} minutes at 100 Mbit/s, ${minutesAt(model.size, 20)} at 20 Mbit/s`;
  if (phase === "fetch") rows.push(hereRow(2, false, `${esc(model.name)}, from ${esc(model.maker)}`, hereSoFar(S.notesHere), hereMeter(S.notesHere)));
  else if (runner.id !== "ollama") rows.push(hereRow(2, false, "A model", runner.state === "stopped" ? `The one you have in ${esc(name)}` : `One you download in ${esc(name)}`));
  else if (runner.state !== "ready") rows.push(hereRow(2, false, `${esc(model.name)}, from ${esc(model.maker)}`, runner.state === "stopped" ? `${size}. Not if ${esc(name)} has a model already` : size));
  const kind = S.templates.find((one) => one.id === answering.notes.template)?.label || "General";
  rows.push(hereRow(rows.length + 1, false, "The notes", `${esc(kind)} notes of this ${answering.notes.what}, written as soon as the model is here`));
  return `<ol class="grp todo here-steps">${rows.join("")}</ol>`;
}

// Only what is known: what Talkies asks of a model (docs/meetings.md, 6), and that nobody has
// measured how well one of this size does it.
function hereExpect({ runner, model, memory }) {
  const why = runner.id !== "ollama" || runner.state === "ready"
    ? ""
    : model.id.startsWith("llama")
      ? `${model.name} is the smallest of the three Talkies suggests${memory ? `, for ${memory} GB of memory` : ""}.`
      : `${model.name} is the largest of the three Talkies suggests that leaves room for a call and your other apps in ${memory} GB of memory.`;
  return [
    why,
    "It writes a summary, what was decided and who does what. A call of more than about half an hour is read in parts, which takes longer.",
    "It can be wrong, and how good its notes are hasn’t been measured, so read them before you pass them on. Each line plays the moment it rests on, or says that none was found.",
  ].filter(Boolean).map((text) => `<p class="note">${esc(text)}</p>`).join("");
}

function herePrimary({ phase, never, runner, model }) {
  if (hereBusy()) return '<button type="button" class="btn" data-do="here-stop" data-focus="here-go">Stop</button>';
  if (never && runner.state !== "ready") return '<button type="button" class="btn" data-page-link="settings" data-setting="never_send" data-do="close" data-focus="here-go">Show the setting</button>';
  if (runner.state === "stopped" && !runner.do) return "";
  const words = phase === "failed"
    ? "Try again"
    : { ready: "Write the notes", stopped: `Start ${runner.name}`, absent: `Get ${runner.name}` }[runner.state]
      || (runner.id === "ollama" ? `Download ${model.name}` : `Get a model`);
  return `<button type="button" class="btn pri" data-do="here-go" data-focus="here-go">${esc(words)}</button>`;
}

function drawNotesHere() {
  const here = S.notesHere;
  const known = Boolean(here?.runner);
  const stays = `<p class="lead">A model on ${where()} reads the transcript and writes them. Nothing you said leaves it.</p>`;
  const never = known && here.never && here.runner.state !== "ready" && !hereBusy();
  const trouble = never
    ? `“Never send anything” is on, so Talkies opens no page, starts no other app and downloads nothing. ${here.runner.state === "absent" ? "You can install Ollama yourself, or turn that off." : `You can do it in ${here.runner.name} yourself, or turn that off.`}`
    : here?.phase === "failed" ? here.error : answering.error;
  const body = known
    ? `${hereSteps(here)}${trouble ? `<p class="note ${never ? "" : "err"}" role="alert">${esc(trouble)}</p>` : ""}${hereBusy() ? '<p class="note">You can close this. It goes on, and the notes appear with the meeting.</p>' : never ? "" : hereExpect(here)}`
    : `<p class="note">Looking at what is on ${where()}…</p>`;
  const html = `<h2>${hereLabel()}</h2>${stays}${body}<div class="acts sheet-end">${known && !hereBusy() ? '<button type="button" class="link here-other" data-do="here-other">Other ways</button>' : ""}<button type="button" class="btn" data-do="close" data-focus="here-close">Close<kbd>esc</kbd></button>${known ? herePrimary(here) : ""}</div>`;
  if (answering.html === html) return;
  answering.html = html;
  const focus = answererSheet.contains(document.activeElement) ? document.activeElement : null;
  answererSheet.setAttribute("aria-label", hereLabel());
  answererSheet.innerHTML = html;
  const first = answererSheet.querySelector('[data-focus="here-go"]') || answererSheet.querySelector('[data-do="close"]');
  // Once what is here is known the cursor is on the button that goes on, unless it was moved.
  if (focus?.dataset.do === "close" && !answering.notes.settled && known) first?.focus();
  else if (focus) (sameControl(answererSheet, focus) || first)?.focus();
  if (known) answering.notes.settled = true;
}

async function notesHereDo(what) {
  if (what === "here-other") {
    answering.notes = null;
    answererSheet.setAttribute("aria-label", "Choose what answers");
    answering.html = null;
    await lookForAnswerers();
    answererSheet.querySelector("[data-do]")?.focus();
    return;
  }
  const before = S.notesHere;
  answering.error = "";
  try {
    const body = what === "here-stop" ? { stop: true } : { transcript_id: answering.notes.id, template: answering.notes.template };
    const now = await sendJson("/api/notes-here", "POST", body);
    await gotNotesHere({ ...now, runner: before?.runner }, { ...before, phase: what === "here-stop" ? "" : "look" });
  } catch (error) {
    answering.error = error.message;
  }
  if (answererSheet.open && answering.notes) await lookNotesHere();
  updatePage();
}
