"use strict";

/* Setup, once something was said: what Talkies did with it, and the user's own two numbers.

   Under the first dictation stand up to three ticks, each worked out by the service from that
   dictation (did.py): what was left out, the change of mind, how fast it was said. What didn't
   happen has no line.

   The last step is optional: a sentence typed, then the same one said. How fast it was typed becomes
   the typing speed that Insights and the year count with (the typing_wpm setting). */

const TYPED_LINE = "I will be ten minutes late, so please start without me and save me a seat.";
const TYPED_WORDS = 6; // fewer say nothing about how fast someone types
const TYPED_ALIKE = 0.7; // this share of the line's words has to be there
const PASTED_AT_ONCE = 12; // characters: no key writes so many, and no correction either
const TYPED_SPEEDS = [10, 200]; // what the setting takes

const NO_PACE = { begun: 0, last: 0, length: 0, text: "", typed: 0, saved: false, why: "", spoken: 0 };

async function loadDid(id) {
  try {
    return await getJson(`/api/setup/did?id=${id}`);
  } catch {
    return null; // the words still landed: that is shown without the ticks
  }
}

/* ---------- what it did ---------- */

function didRows(did) {
  const rows = [];
  if (did?.left_out?.length) rows.push(`Left out ${listed(did.left_out.slice(0, 4).map((word) => `“${esc(word)}”`))}`);
  if (did?.change) rows.push(`Heard you change your mind: <s>${esc(did.change.from)}</s><span class="sr-only"> became</span><span class="to" aria-hidden="true">→</span><b>${esc(did.change.to)}</b>`);
  // Slower than typing is no reason to be told so at the first try.
  if (did?.spoken_wpm > did?.typing_wpm) rows.push(`${fmt(did.spoken_wpm)} words a minute. ${did.typing_wpm === TYPING_WPM ? `Typing is about ${TYPING_WPM}` : `You type ${fmt(did.typing_wpm)}`}`);
  return rows;
}

function didList(did) {
  const rows = didRows(did);
  if (!rows.length) return "";
  return `<ul class="did">${rows.map((row) => `<li>${svg("check")}<span>${row}</span></li>`).join("")}</ul>`;
}

// The line to read had a change of mind in it, and the text still has both.
function mindKept(trial) {
  const took = /\b(?:actually,? no|no,? actually|, no,)/i;
  const asked = speaksEnglish() && trial.line % LINES.length < LINES_THAT_TURN;
  return asked && Boolean(trial.did) && !trial.did.change && took.test(trial.item?.raw_text || "") && took.test(trial.item?.text || "");
}

/* ---------- your two numbers ---------- */

const paceLine = () => (speaksEnglish() ? TYPED_LINE : "");
const bareWords = (text) => compact(text).toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s]/gu, "").split(/\s+/).filter(Boolean);

function paceFrame() {
  return `<div data-region="step-lead"></div><div data-region="pace-line"></div><div data-region="pace-box"></div><div data-region="step-state"></div><div data-region="step-main"></div>`;
}

function viewPace() {
  const pace = S.pace;
  const line = paceLine();
  const said = pace.spoken > 0;
  paint("step-title", said ? "Your two numbers" : pace.typed ? "Now say it" : line ? STEP_TITLES.pace : "Type a sentence");
  const lit = Boolean(S.liveSetup?.key_down) || S.trial.phase === "listening";
  const what = line ? "this line" : "a sentence of ten words or so";
  let lead = `<p class="p">Insights counts the time that talking saves you, as if you typed ${typingNow()} words a minute. Type ${what} to count with your own speed, then say it to see the two side by side.</p>`;
  if (pace.typed) lead = `<p class="p">Hold <span class="keys${lit ? " lit" : ""}">${talkKeyCaps()}</span> and say ${line ? "the same line" : "the same sentence"}, then let go.</p>`;
  if (said) lead = "";
  paint("step-lead", lead);
  paint("pace-line", line && !said ? `<p class="pace-line" id="pace-line">${esc(line)}</p>` : "");
  const box = said ? "" : pace.typed ? "say" : "type";
  if (S.paceBox !== box || (box && !nodes.page.querySelector(".rehearse"))) {
    S.paceBox = box;
    const kind = box === "say" ? 'data-input="setup-try" aria-label="What you say lands here"' : 'data-input="setup-pace" aria-label="Type the line here"';
    paint("pace-box", box ? `<textarea class="rehearse small" ${kind}${line ? ' aria-describedby="pace-line"' : ""} rows="2" spellcheck="false" autocomplete="off" autocapitalize="off" placeholder="${box === "say" ? "Your words land here" : "Type here. The clock starts with your first letter"}"></textarea>` : "");
    if (box === "say") nodes.page.querySelector(".rehearse")?.focus();
  }
  paint("step-state", paceState(pace));
  paint("step-main", "");
}

const typingNow = () => fmt(S.settings?.options?.typing_wpm || TYPING_WPM);
const talkKeyCaps = () => caps(S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R"));

function paceState(pace) {
  const again = '<button type="button" class="btn" data-action="setup-pace-again" data-focus="again">Do it again</button>';
  if (pace.spoken) {
    say(`You type ${pace.typed} words a minute. You just spoke ${pace.spoken}.`);
    return `<p class="pace-two">You type <b>${fmt(pace.typed)}</b> words a minute.<br>You just spoke <b>${fmt(pace.spoken)}</b>.</p>${paceSaved(pace)}<div class="acts">${again}</div>`;
  }
  if (pace.typed) {
    const typed = `<p class="state ok">${svg("check")}You type ${fmt(pace.typed)} words a minute.</p>`;
    if (pace.why) return `${typed}<p class="state err">${esc(pace.why)}</p>`;
    return S.trial.phase || keyIsDeaf() || modelState(S.service || {}).state !== "ready" ? tryState(S.trial) || typed : `${typed}${paceSaved(pace)}`;
  }
  if (pace.why) return `<p class="state err">${esc(pace.why)}</p>`;
  if (!pace.begun) return "";
  return `<p class="state">${paceLine() ? "Finish the line, mistakes and all." : "When the sentence is done, press Return."}</p>`;
}

function paceSaved(pace) {
  if (!pace.saved) return "";
  return `<p class="p"><button type="button" class="link" data-page-link="insights">Insights</button> now counts with ${fmt(pace.typed)}. Change it there or in <button type="button" class="link" data-page-link="settings" data-setting="typing_wpm">${pageLabel("settings")}</button>.</p>`;
}

// Each change of the field: the clock runs from the first letter to the last.
function typePace(field) {
  const pace = S.pace;
  const value = field.value;
  const added = value.length - pace.length;
  const now = Date.now();
  grow(field);
  if (added > PASTED_AT_ONCE) {
    field.value = "";
    S.pace = { ...NO_PACE, why: "That came in all at once. This counts only what you type." };
    updateSetup();
    return null;
  }
  if (!value.trim()) {
    S.pace = { ...NO_PACE };
    updateSetup();
    return null;
  }
  Object.assign(pace, { begun: pace.begun || now, last: now, length: value.length, text: value, why: "" });
  const line = paceLine();
  const whole = line && value.trimEnd().endsWith(line.slice(-5)) && value.length > line.length * 0.8;
  if (whole || value.includes("\n")) return paceTyped();
  updateSetup();
  return null;
}

async function paceTyped() {
  const pace = S.pace;
  const words = bareWords(pace.text);
  const asked = bareWords(paceLine());
  const left = [...words];
  const same = asked.filter((word) => left.includes(word) && left.splice(left.indexOf(word), 1)).length;
  const speed = Math.round((words.length * 60000) / Math.max(1, pace.last - pace.begun));
  const off = asked.length ? same < asked.length * TYPED_ALIKE : words.length < TYPED_WORDS;
  if (off || speed < TYPED_SPEEDS[0] || speed > TYPED_SPEEDS[1]) {
    const field = nodes.page.querySelector('[data-input="setup-pace"]');
    if (field) field.value = "";
    let why = "That can’t be right. Type it once more, without a break.";
    if (off) why = asked.length ? "That wasn’t the whole line. Type it once more." : "That was too short to count. Type a longer one.";
    S.pace = { ...NO_PACE, why };
    updateSetup();
    return;
  }
  Object.assign(pace, { typed: speed, why: "" });
  S.trial = { ...NO_TRIAL, latest: S.trial.latest, line: S.trial.line, elsewhere: S.trial.elsewhere };
  updateSetup();
  await savePace(pace);
  if (S.step === "pace" && region("setup")) updateSetup();
}

async function savePace(pace) {
  try {
    const response = await sendJson("/api/options", "POST", { key: "typing_wpm", value: pace.typed });
    S.settings = response.settings || S.settings;
    S.insights.clear(); // time saved is counted again at this speed
    pace.saved = true;
    markStep("pace");
  } catch (error) {
    showToast(error.message, "error");
  }
}

// It was said: how fast, unless it was too little to tell.
function paceSpoken(trial) {
  const spoken = Number(trial.did?.spoken_wpm) || 0;
  S.pace.spoken = spoken;
  S.pace.why = spoken ? "" : "That was too short to count. Say the whole line.";
  if (!spoken) Object.assign(trial, { phase: "", item: null, did: null, text: "" });
}
