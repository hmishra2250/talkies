"use strict";

/* Hear the proof: every line of a write-up, and every to-do and decision on Home and in To-dos,
   with the place in the recording it rests on (proof.py). One press plays that place and opens a
   card with the words. A line nothing was found for says so in its card, once asked. */

S.proofs = new Map(); // meeting or note id -> { basis, audio, lines: [{ line, raw, item, sure, original, places }] }
S.heard = null; // the line whose card is open: { id, n }, n its place among the lines
S.lineAt = null; // the line of a write-up that Tab comes to, once one was used: { id, n }
S.passage = null; // the passage being played: { id, key, begun }

const PROOFS_AT_ONCE = 4;
const proofsAsked = new Set();
let proofRequest = 0;

/* ---------- playing a passage ---------- */

// Which line's passage is playing: audio.js plays it and stops it at its end. Moved elsewhere
// meanwhile, on the recording's own bars or by another line's time, it plays on from there.
// When the words were said that the line rests on: what led to them, a question perhaps, is in the
// passage too, and is read there.
const saidAt = (place) => place.at ?? place.start;

async function playProof(item, place, key, { context = false } = {}) {
  const passage = { id: item.id, key, begun: false, context };
  S.passage = passage;
  // With its lines, where they are on the page: the transcript goes along.
  const open = S.page === "meeting" && S.meeting?.item?.id === item.id ? S.meeting.item : item;
  await playPassage(open, context ? place.start : saidAt(place), place.end);
  if (S.passage === passage && S.playing !== item.id) S.passage = null; // it couldn't be played
}

function stopPassage() {
  if (!S.passage) return;
  S.passage = null;
  stopAudio();
  paintPlayer();
}

// After whatever the player does: is the passage still what is playing?
function watchPassage() {
  const passage = S.passage;
  if (!passage) return;
  const on = S.playing === passage.id && sound.until !== null;
  if (on) passage.begun = true;
  if (on || !passage.begun) return;
  S.passage = null;
  updatePage();
}

function listenForPassages() {
  for (const type of ["timeupdate", "pause", "ended", "seeked"]) nodes.player.addEventListener(type, () => watchPassage());
  document.addEventListener("keydown", todoListKey);
  // With a finger there is no pointing at a line: a tap on its words does it.
  const touch = window.matchMedia?.("(hover: none)");
  nodes.page.addEventListener("click", (event) => {
    if (!touch?.matches || event.target.closest("button, a")) return;
    event.target.closest(".proofs .pf")?.querySelector(".pf-b")?.click();
  });
}

/* ---------- where the lines were said ---------- */

// Asked for a few meetings at a time, so that a month of them shows up as it is found.
async function loadProofs(ids, { again = false, basis = "" } = {}) {
  const wanted = [...new Set(ids)].filter((id) => !proofsAsked.has(id) && (again || !S.proofs.has(id)));
  for (const id of wanted) proofsAsked.add(id);
  for (let at = 0; at < wanted.length; at += PROOFS_AT_ONCE) {
    const some = wanted.slice(at, at + PROOFS_AT_ONCE);
    let meetings = [];
    try {
      ({ meetings = [] } = await getJson(`/api/proofs?ids=${some.join(",")}`));
    } catch {
      /* the lines stay as they are, without a place to hear */
    }
    for (const id of some) {
      const found = meetings.find((one) => one.id === id);
      S.proofs.set(id, { audio: false, lines: [], ...found, basis });
      proofsAsked.delete(id);
    }
    updatePage();
  }
}

// What a line's place depends on: another write-up, a corrected transcript or a new name.
function proofBasis(item) {
  return JSON.stringify([item.metadata.summary, item.text, item.metadata.segments || null,
    item.metadata.voices || null, item.audio_path]);
}

/* ---------- a line's button and its card ---------- */

// On a meeting's own page the transcript may stand beside the write-up: a passage lights up in it as
// it plays, and a card with the same words would say them twice.
const wordsBeside = (id) => S.page === "meeting" && S.meeting?.id === id && region("mt")?.dataset.wide === "1";
const isHeard = (id, n) => S.heard?.id === id && S.heard.n === n;
const passageKey = (id, n, p) => `${id}:${n}:${p}`;
const isPlaying = (key) => S.passage?.key === key;
const proofTiming = (place) => Boolean(place && Number.isFinite(place.start) && place.start >= 0 &&
  Number.isFinite(place.end) && place.end > place.start && Number.isFinite(saidAt(place)) &&
  saidAt(place) >= place.start && saidAt(place) < place.end);
const canPlay = (found, place) => Boolean(found.audio && proofTiming(place));

function proofIcon(found, place, key) {
  return canPlay(found, place) ? svg(isPlaying(key) ? "pause" : "play") : "";
}

const proofQualification = (line) => line.original ? "Source for original wording" : line.sure ? "" : "Related passage";

function proofButton(id, n, { who = false, stop = true, words = "", about = "" } = {}) {
  const found = S.proofs.get(id);
  const one = found.lines[n];
  const [place] = one.places;
  const key = passageKey(id, n, 0);
  const time = proofTiming(place) ? fmtDur(Math.floor(saidAt(place))) : "";
  const speaker = who && place ? place.speaker.replace(/^(?!Speaker \d)(\S+) .*$/, "$1") : ""; // the first name
  // A decision or a promise nobody can be heard making is told apart before it is passed on.
  const unheard = !place && Boolean(one.item) && !one.yours;
  const qualification = place ? proofQualification(one) : "";
  const location = [time, speaker].filter(Boolean).join(" ");
  const label = [qualification, location].filter(Boolean).join(" · ") || (unheard ? "No source" : one.yours ? "Yours" : "Source");
  const name = `proof-${id}-${n}`;
  const named = words ? ` aria-labelledby="${words} ${name}"` : "";
  return `<button type="button" class="pf-b${qualification ? " review" : ""}${place ? "" : unheard ? " none" : " bare"}" title="${esc(label)}" id="${name}" data-action="proof" data-id="${id}" data-n="${n}" data-focus="${name}" tabindex="${stop ? 0 : -1}"${place && wordsBeside(id) ? "" : ` aria-expanded="${isHeard(id, n)}"`}${named}>${proofIcon(found, place, key)}<span>${esc(label)}</span>${about ? `<span class="sr-only">, ${esc(about)}</span>` : ""}</button>`;
}

function proofCard(id, n) {
  if (!isHeard(id, n)) return "";
  const found = S.proofs.get(id);
  const { places, yours } = found.lines[n];
  const close = `<button type="button" class="pf-x" data-action="proof-close" data-focus="proof-close" title="Close (Esc)" aria-label="Close">${svg("x")}</button>`;
  if (!places.length) {
    const check = found.lines[n].item && !yours ? found.audio
      ? " Check the recording before using this decision or action."
      : " Audio is unavailable. Check the saved transcript before using this decision or action." : "";
    return `<div class="proof" data-proof="${id}" data-n="${n}"><p class="pf-h"><b>${yours ? "You wrote this line" : "No source found"}</b>${close}</p><p class="pf-q dim">Nothing in the transcript is close enough to this line.${check}</p></div>`;
  }
  const said = places.map((place, p) => {
    const key = passageKey(id, n, p);
    const timed = proofTiming(place);
    const time = timed ? fmtDur(place.start) : "";
    const play = canPlay(found, place)
      ? `<button type="button" class="pf-b" data-action="proof-play" data-id="${id}" data-n="${n}" data-p="${p}" data-focus="proof-play-${p}" aria-label="${isPlaying(key) ? "Pause" : "Play"} ${time}">${proofIcon(found, place, key)}<span>${time}</span></button>`
      : time ? `<span class="pf-tm">${time}</span>` : "";
    const turns = place.turns
      .map((turn, i) => `<p class="pf-h">${i ? "" : play}<b>${esc(turn.speaker)}</b>${i ? "" : p ? "" : close}</p><p class="pf-q">${esc(turn.text)}</p>`)
      .join("");
    const open = `<button type="button" class="link" data-action="proof-open" data-id="${id}" data-n="${n}" data-p="${p}" data-focus="proof-open-${p}">Open in transcript</button>${p ? "" : caps(["O"], true)}`;
    const contextOn = Boolean(isPlaying(key) && S.passage.context);
    const context = canPlay(found, place) && saidAt(place) > place.start
      ? `<button type="button" class="link" data-action="proof-context" data-id="${id}" data-n="${n}" data-p="${p}" data-focus="proof-context-${p}" aria-pressed="${contextOn}">${contextOn ? "Pause context" : "Hear context"}</button>` : "";
    const availability = !found.audio ? "Audio is unavailable. Review the saved transcript."
      : !timed ? "No reliable audio timing. Review the saved transcript."
      : `Audio ${fmtDur(place.start)}–${fmtDur(place.end)}. Playback stops at the end.`;
    return `<div class="pf-p">${turns}<p class="pf-l">${availability}</p><p class="pf-f">${open}${context}</p></div>`;
  });
  const qualification = proofQualification(found.lines[n]);
  const maybe = qualification ? `<p class="pf-l">${qualification}</p>` : "";
  return `<div class="proof" data-proof="${id}" data-n="${n}">${maybe}${said.join("")}</div>`;
}

/* ---------- a meeting's write-up ---------- */

// The write-up of a meeting or a note, its lines to be heard once their places are known.
function proofSummary(item, draw = markdown, look = "") {
  const text = item.metadata.summary;
  const basis = proofBasis(item);
  const found = S.proofs.get(item.id);
  if (found?.basis !== basis) loadProofs([item.id], { again: true, basis });
  const mine = typedIn(item); // the user's own lines, in their places
  const [says, rest] = mine ? [mine.says, mine.rest] : ["", ""];
  const kind = `${look}${mine ? " typed" : ""}`;
  if (!found?.lines.length || found.basis !== basis) return `${says}<div class="summary${kind}">${draw(text, null, mine?.group)}${rest}</div>`;
  const byLine = new Map();
  found.lines.forEach((one, n) => byLine.set(one.line, [...(byLine.get(one.line) || []), n]));
  const first = S.lineAt?.id === item.id && found.lines[S.lineAt.n] ? S.lineAt.n : 0;
  const unit = (line, words, inline) => {
    const parts = byLine.get(line);
    if (!parts) return null;
    // A line drawn otherwise than it was read (all in italics) is one part.
    const same = parts.map((n) => found.lines[n].raw).join("").trim() === words.trim();
    const said = (same ? parts : parts.slice(0, 1)).map((n) => {
      const own = same ? found.lines[n].raw : words;
      const name = `line-${item.id}-${n}`;
      return `<span class="pf"><span id="${name}">${inline(own.trimEnd())}</span>${dueInLine(found.lines[n])}${proofButton(item.id, n, { stop: n === first, words: name })}</span>`;
    });
    return { words: said.join(" "), card: parts.map((n) => proofCard(item.id, n)).join("") };
  };
  return `${says}<div class="summary proofs${kind}" role="group" aria-label="Write-up. The arrow keys go from line to line, Space plays where one was said">${draw(text, unit, mine?.group)}${rest}</div>`;
}

/* ---------- to-dos and decisions ---------- */

function proofOf(item) {
  return S.proofs.get(item.meeting_id)?.lines.findIndex((one) => one.item === item.text) ?? -1;
}

// A to-do or decision keeps its source status in the list, including an unsupported claim.
function proofParts(item) {
  const n = proofOf(item);
  if (n < 0) return { button: "", card: "" };
  return { button: proofButton(item.meeting_id, n, { who: true, about: item.text }), card: proofCard(item.meeting_id, n) };
}

/* ---------- pressing ---------- */

async function pressProof(id, n, p, { context = false } = {}) {
  if (!await currentProof(id, S.proofs.get(id))) return;
  const found = S.proofs.get(id);
  const one = found?.lines[n];
  if (!one) return;
  const key = passageKey(id, n, p);
  const place = one.places[p];
  const again = isHeard(id, n);
  S.lineAt = { id, n };
  if (canPlay(found, place) && wordsBeside(id)) {
    if (isPlaying(key) && (!context || S.passage.context)) stopPassage();
    else await playProof({ id }, place, key, { context });
    updatePage();
    return;
  }
  S.heard = { id, n };
  if (isPlaying(key) && (!context || S.passage.context)) stopPassage();
  else if (canPlay(found, place)) {
    const playing = playProof({ id }, place, key, { context });
    updatePage();
    await playing;
  } else {
    stopPassage(); // another line's
    if (again) S.heard = null; // nothing to play: the second press puts the words away
  }
  updatePage();
}

async function currentProof(id, found) {
  if (!found) return false;
  const request = ++proofRequest;
  const item = S.page === "meeting" && S.meeting?.id === id ? S.meeting.item : null;
  if (!item) {
    // A list can outlive a correction or removal elsewhere. Check the local source before
    // seeking; changed wording or timing needs another deliberate press after review.
    const page = pageRevision;
    const address = window.location.hash;
    const here = () => page === pageRevision && address === window.location.hash && request === proofRequest;
    try {
      const { meetings = [] } = await getJson(`/api/proofs?ids=${id}`);
      if (!here()) return false;
      const fresh = meetings.find((one) => one.id === id);
      if (fresh) S.proofs.set(id, { ...fresh, basis: "" });
      else S.proofs.delete(id);
      if (fresh && JSON.stringify(fresh.lines) === JSON.stringify(found.lines)) return true;
      stopPassage();
      S.heard = null;
      updatePage();
      showToast("This source changed. Check it again before using it.");
    } catch {
      if (here()) showToast("Can’t refresh this source. Try again.", "error");
    }
    return false;
  }
  if (!found.basis || found.basis === proofBasis(item)) return true;
  stopPassage();
  S.heard = null;
  loadProofs([id], { again: true, basis: proofBasis(item) });
  showToast("This meeting changed. Check its source again.");
  updatePage();
  return false;
}

function closeProof() {
  proofRequest++;
  const at = S.heard;
  if (!at) return;
  S.heard = null;
  stopPassage();
  updatePage();
  focusProof(at.id, at.n);
}

function focusProof(id, n) {
  nodes.page.querySelector(`[data-focus="proof-${id}-${n}"]`)?.focus({ preventScroll: true });
}

async function openProof(id, n, p = 0) {
  if (!await currentProof(id, S.proofs.get(id))) return;
  const found = S.proofs.get(id);
  const place = found.lines[n]?.places[p];
  if (!place) return;
  stopPassage();
  S.heard = null;
  const quote = (place.turns.find((turn) => turn.speaker === place.speaker) || place.turns[0]).text;
  await openItem(id, { start: place.from, end: place.to, speaker: place.speaker, quote, kind: proofTiming(place) ? "said" : "text" });
}

const proofAt = ({ dataset }) => [Number(dataset.id), Number(dataset.n), Number(dataset.p || 0)];

const PROOF_ACTIONS = {
  proof(button) {
    const [id, n] = proofAt(button);
    const pressed = pressProof(id, n, 0);
    focusProof(id, n); // a click doesn't take the focus everywhere, and the keys need it
    return pressed;
  },
  "proof-play": (button) => pressProof(...proofAt(button)),
  "proof-context": (button) => pressProof(...proofAt(button), { context: true }),
  "proof-open": (button) => openProof(...proofAt(button)),
  "proof-close": () => closeProof(),
  "todo-copy": () => copyTodos(),
  "todo-older": (button) => foldTodos(button.dataset.group),
};

// What the arrows go through in a write-up: the lines' places, and those of the user's own lines.
const LINE_STOPS = '[data-action="proof"], [data-action="typed-hear"]';

// On a line's button or in its card: the arrows, O and Escape. Space and Return press a button.
function proofKey(event) {
  if (event.metaKey || event.ctrlKey || event.altKey) return false;
  const row = event.target.closest?.(".mem");
  const at = event.target.closest?.('[data-action="proof"], [data-proof]');
  if (event.key === "Escape" && S.heard && (at || row)) {
    event.preventDefault();
    closeProof();
    return true;
  }
  if (at && event.key.toLowerCase() === "o" && (at.dataset.proof || S.heard)) {
    openProof(Number(at.dataset.proof || at.dataset.id), Number(at.dataset.n));
    return true;
  }
  if (row) return memKey(event, row);
  const lines = event.target.matches?.(LINE_STOPS) && event.target.closest(".proofs");
  if (!lines) return false;
  const stops = [...lines.querySelectorAll(LINE_STOPS)];
  const here = stops.indexOf(event.target);
  const next = stops[{ ArrowDown: here + 1, ArrowUp: here - 1, Home: 0, End: stops.length - 1 }[event.key]];
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return false;
  event.preventDefault();
  if (!next) return true;
  if (next.dataset.action !== "proof") {
    next.focus(); // a line the user typed: Tab comes to each of those by itself
    return true;
  }
  S.lineAt = { id: Number(next.dataset.id), n: Number(next.dataset.n) };
  for (const stop of stops) if (stop.dataset.action === "proof") stop.tabIndex = stop === next ? 0 : -1;
  next.focus();
  return true;
}

// In a list of to-dos or decisions: up and down keep to the boxes, the words or the times.
function memKey(event, row) {
  if (event.target.closest(".due-set")) return false;
  if (event.key.toLowerCase() === "p") {
    const button = row.querySelector('[data-action="proof"]');
    if (button) pressProof(Number(button.dataset.id), Number(button.dataset.n), 0);
    return Boolean(button);
  }
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step || event.target.closest(".proof")) return false;
  const rows = [...nodes.page.querySelectorAll(".mem")];
  const next = rows[rows.indexOf(row) + step];
  event.preventDefault();
  const kind = [".check", ".mem-b", ".pf-b"].find((one) => event.target.matches(one));
  // One added by hand, about no meeting, has words that lead nowhere: its box has the focus then.
  (next?.querySelector(kind === ".mem-b" ? "button.mem-b" : kind) || next?.querySelector("button.mem-b, .check"))?.focus();
  return true;
}
