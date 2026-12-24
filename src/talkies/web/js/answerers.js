"use strict";

/* When nothing can answer a question: one line in place of the box, and a sheet that lists what
   this computer has (answerers.py), each with the one thing to do next. Choosing one comes back
   to the question, still typed. */

const answering = { notes: null, found: null, busy: "", error: "", say: "", timer: null };

// Known to be nobody. While it isn't known yet, the box is shown as ever.
const nobodyAnswers = () => S.notesModel === null;

const needLine = (why, button) => `<div class="need"><span>${esc(why)}</span>${button}</div>`;

function needModel() {
  // One chosen in Settings that is no longer installed is told apart from never having had any.
  const chosen = S.settings?.notes_provider || "local";
  const name = (S.settings?.notes_providers || []).find((one) => one.id === chosen)?.name || "What you chose";
  const why = chosen === "local" ? `Asking needs a model on ${where()}` : `${name} isn’t installed any more, so nothing answers`;
  return needLine(why, '<button type="button" class="btn" data-action="answerers-open" data-focus="answerers-open">Set it up</button>');
}

const answererSheet = document.querySelector("#answerers");
// The page under the sheet has keys of its own: there Escape would leave the meeting.
answererSheet.addEventListener("keydown", (event) => event.stopPropagation());
answererSheet.addEventListener("click", (event) => {
  if (event.target === answererSheet) closeAnswerers(); // beside the sheet
  const button = event.target.closest?.("[data-do]");
  if (button) answererDo(button.dataset.do, button.dataset.id);
});
answererSheet.addEventListener("close", () => {
  window.clearTimeout(answering.timer);
  // What opened it is another button by now, once the download shows in its place: the browser can't
  // give the focus back, and leaves it on a button of the closed sheet or on nothing.
  const lost = document.activeElement === document.body || answererSheet.contains(document.activeElement);
  if (answering.notes && lost) nodes.page.querySelector('[data-focus="notes-here"]')?.focus();
  answering.notes = null;
});

async function answererAction(action, target) {
  if (action === "notes-here") {
    await openNotesHere(Number(target.dataset.id || 0));
    return true;
  }
  if (action === "calendar-offer") {
    await calendarOffered(Boolean(target.dataset.yes));
    return true;
  }
  if (action === "home-call") {
    await seeCall(Number(target.dataset.id), target.dataset.next);
    return true;
  }
  if (action !== "answerers-open") return false;
  await openAnswerers();
  return true;
}

// ``local``: a model to write a voice note another way (shapes.js), so only those of this computer:
// who else edits text is chosen in Settings, which says what is sent.
async function openAnswerers({ local = false } = {}) {
  Object.assign(answering, { found: null, busy: "", error: "", say: "", local, notes: null });
  answererSheet.setAttribute("aria-label", local ? "A model to write with" : "Choose what answers");
  drawAnswerers();
  answererSheet.showModal();
  await lookForAnswerers();
}

function closeAnswerers() {
  window.clearTimeout(answering.timer);
  answererSheet.close();
}

// Looked at again while the sheet is open: a program just started or installed shows by itself.
async function lookForAnswerers() {
  window.clearTimeout(answering.timer);
  try {
    answering.found = (await getJson("/api/answerers")).found || [];
    if (answering.found.some((one) => one.id === answering.busy && one.state !== "stopped")) answering.busy = answering.say = "";
  } catch (error) {
    answering.error = error.message;
  }
  drawAnswerers();
  if (answererSheet.open) answering.timer = window.setTimeout(lookForAnswerers, 3000);
}

function answererState(one) {
  if (one.leaves) {
    if (one.state === "absent") return `Not installed. It would send them to ${one.to}`;
    return one.refused ? "Can’t be used while “Never send anything” is on" : `Installed. Sends them to ${one.to}`;
  }
  if (answering.busy === one.id) return answering.say || "Starting…";
  if (one.state === "ready") return `Running, with ${one.model}`;
  const what = `A free app that runs a model on ${where()}`;
  if (one.state === "no_model") return "Running, but it has no model yet";
  if (one.state === "stopped") return one.run ? `Not running. Start it in a terminal: ${one.run}` : "Installed, not running";
  return `${what}. Not installed`;
}

function answererRow(one) {
  const busy = answering.busy === one.id ? " disabled" : "";
  const named = (word) => `aria-label="${esc(`${word} ${one.name}`)}"`;
  let act = "";
  if (one.do === "use") act = `<button type="button" class="btn${one.leaves ? "" : " pri"}" data-do="use" data-id="${esc(one.id)}" ${named("Use")}${busy}>Use</button>`;
  else if (one.do === "open") act = `<button type="button" class="btn" data-do="open" data-id="${esc(one.id)}" ${named("Open")}${busy}>Open</button>`;
  else if (one.do === "get") act = `<button type="button" class="btn" data-do="get" data-id="${esc(one.id)}" ${named(one.state === "no_model" ? "Get a model for" : "Get")}${busy}>${one.state === "no_model" ? "Get a model" : "Get"}</button>`;
  return `<div class="fr"><span><b>${esc(one.name)}</b><span class="s">${esc(answererState(one))}</span></span>${act}</div>`;
}

function drawAnswerers() {
  const found = answering.found;
  const group = (leaves) => `<div class="grp">${found.filter((one) => one.leaves === leaves).map(answererRow).join("")}</div>`;
  const here = found && answering.local
    ? `${group(false)}<p class="note">Claude Code or Codex can write instead, and send the note to their makers. <button type="button" class="link" data-page-link="settings" data-setting="edit_provider" data-do="close">Choose them in ${esc(pageLabel("settings"))}</button></p>`
    : "";
  const body = here || (found
    ? `<h3>Your words stay on ${where()}</h3>${group(false)}<h3>Sends the lines a question is about</h3>${group(true)}
      <p class="note">The one you use also writes up your meetings, and for that it is given the whole transcript. Private meetings never leave ${where()}.</p>`
    : `<p class="note">${answering.error ? esc(answering.error) : `Looking at what is on ${where()}…`}</p>`);
  const focus = answererSheet.contains(document.activeElement) ? document.activeElement : null;
  const head = answering.local
    ? `<h2>A model to write with</h2><p class="lead">It turns a voice note into a message or a prompt. It runs on ${where()}, and your words stay here.</p>`
    : '<h2>Choose what answers</h2><p class="lead">A model reads the lines your question is about, and answers from them.</p>';
  const html = `${head}${body}${
    found && answering.error ? `<p class="note err" role="alert">${esc(answering.error)}</p>` : ""
  }<div class="acts sheet-end"><button type="button" class="btn" data-do="close">Close<kbd>esc</kbd></button></div>`;
  if (answering.html === html) return;
  answering.html = html;
  answererSheet.innerHTML = html;
  if (focus) (sameControl(answererSheet, focus) || answererSheet.querySelector('[data-do="close"]'))?.focus();
}

async function answererDo(what, id) {
  answering.error = "";
  if (what === "close") {
    closeAnswerers();
    return;
  }
  if (what.startsWith("here-")) return notesHereDo(what);
  const one = (answering.found || []).find((each) => each.id === id);
  if (!one) return;
  answering.busy = id;
  answering.say = what === "use" ? "Setting it up…" : "";
  drawAnswerers();
  try {
    if (what === "open" || what === "get") {
      answering.say = (await sendJson("/api/answerers", "POST", { id, ...(what === "get" ? { get: true } : {}) })).say || "";
    } else {
      await useAnswerer(one);
      if (nobodyAnswers()) throw new Error(`${one.name} didn’t answer. Try again`);
      closeAnswerers();
      if (answering.local) await loadShaper({ fresh: true });
      else backToQuestion();
      return;
    }
  } catch (error) {
    answering.error = error.message;
    answering.busy = answering.say = "";
  }
  drawAnswerers();
}

// The same choice as Settings, Meeting notes: who, and for one here at which address.
async function useAnswerer(one) {
  const set = async (key, value) => {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
  };
  if (!one.leaves) {
    const options = S.settings?.options || {};
    const first = answering.found.find((each) => !each.leaves && each.state === "ready");
    // Without an address the first that answers is used, so one is set only when that is another.
    const address = first?.id === one.id && !options.notes_model_url ? "" : one.url;
    if ((options.notes_model_url || "") !== address) await set("notes_model_url", address);
    if (options.notes_model && options.notes_model !== one.model) await set("notes_model", "");
  }
  await set("notes_provider", one.leaves ? one.id : "local");
  await loadNotesModel({ fresh: true });
}

function backToQuestion() {
  if (S.chatTarget) S.chat.loadedAt = 0; // who answers a meeting's chat has changed too
  updatePage();
  if (S.chatTarget) updateChat();
  const field = nodes.page.querySelector('[data-input="ask-meetings"]') || nodes.page.querySelector('[data-input="chat-q"]');
  if (!field) return;
  if (!field.value) field.value = (field.dataset.input === "chat-q" ? S.chat.draft : S.askMtg.question) || "";
  field.focus();
  field.setSelectionRange(field.value.length, field.value.length);
}
