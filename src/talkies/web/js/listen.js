"use strict";

/* Listening to a meeting or a voice note: its player, and its text lit word by word as it is said.

   When each word was said is fetched for the one recording being listened to (word_times.py). A
   word is lit by a tint laid under it, so nothing in the text is redrawn while it plays: a
   selection stays, and three hours are as light as three minutes. Where the times are missing, or
   the text was corrected since, the line is lit instead. */

/* ---------- choices that stay as they were left: the speed, silences, a meeting's tab ---------- */

const KEPT = "talkies.";
function keptChoice(name, otherwise) {
  try {
    return JSON.parse(window.localStorage.getItem(KEPT + name)) ?? otherwise;
  } catch {
    return otherwise;
  }
}

function keepChoice(name, value) {
  try {
    window.localStorage.setItem(KEPT + name, JSON.stringify(value));
  } catch {
    /* no storage: kept until the window closes, in what the page holds */
  }
}

const SPEEDS = [1, 1.25, 1.5, 2];
const listening = {
  speed: keptChoice("speed", 1),
  skip: keptChoice("skip-silences", false),
  only: null, // the one person whose words are played: a voice's key, or "you"
  item: null, // what is listened to, and its lines as placed in the text on the page:
  lines: [], // [{ start, end, holder(), from, text, steps, words, times }]
  on: -1, // the line being said,
  word: -1, // and the word in it
  follow: true, // the page goes along until the reader scrolls away from it
  scrolled: 0, // when they last did
  moving: 0, // until when it is the page itself that scrolls
};
const soundSpeed = () => (SPEEDS.includes(listening.speed) ? listening.speed : 1);

/* ---------- when each word was said ---------- */

const wordTimes = new Map(); // item id -> { segments, words }: the last few listened to
async function loadWordTimes(item) {
  const segments = item.metadata?.segments || [];
  if (!segments.length) return;
  const known = wordTimes.get(item.id);
  if (known && known.count === segments.length) return;
  const mine = { count: segments.length, words: [] };
  wordTimes.set(item.id, mine);
  if (wordTimes.size > 4) wordTimes.delete(wordTimes.keys().next().value);
  try {
    mine.words = (await getJson(`/api/transcripts/${item.id}/words`)).words || [];
  } catch {
    /* an older service: lines are lit instead */
  }
  // Told apart afresh since, its lines are others: those times are asked for with the new lines.
  if (mine.words.length !== segments.length) mine.words = [];
  if (listening.item?.id === item.id) placeLines(listening.item);
}

// "0 31 22", hundredths of a second from the line's start and then from word to word.
function lineTimes(line) {
  if (!line.times && line.steps) {
    let at = line.start * 100;
    line.times = line.steps.split(" ").map((step) => (at += Number(step)) / 100);
    line.words = [...line.text.matchAll(/\S+/g)].map((word) => [word.index, word.index + word[0].length]);
    if (line.words.length !== line.times.length) line.times = line.steps = null;
  }
  return line.times;
}

/* Where each line stands in the text on the page: in an element of its own on a meeting's page
   (data-line), else somewhere in one text (data-said: a voice note, a meeting written anew by hand).
   What was corrected isn't found there: it is lit as a whole, between the lines around it. */
function placeLines(item) {
  const segments = item.metadata?.segments || [];
  const words = wordTimes.get(item.id)?.words || [];
  const lines = segments.map((seg, i) => ({ start: Number(seg.start) || 0, end: Number(seg.end) || 0, text: String(seg.text || ""), steps: words[i] || null, from: 0, index: i }));
  if (item.mode === "meeting" && !item.text_only) {
    for (const line of lines) line.holder = () => nodes.page.querySelector(`[data-line="${line.index}"]`);
  } else {
    const holder = () => nodes.page.querySelector(`[data-said="${item.id}"]`);
    const text = String(item.text || "");
    let cursor = 0;
    for (const line of lines) {
      const at = text.indexOf(line.text, cursor);
      line.holder = holder;
      line.from = at < 0 || at > cursor + 3000 ? -1 : at;
      if (line.from >= 0) cursor = line.from + line.text.length;
    }
    lines.forEach((line, i) => {
      if (line.from >= 0) return;
      const before = lines[i - 1];
      const next = lines.slice(i + 1).find((other) => other.from >= 0);
      line.from = before ? before.from + before.text.length : 0;
      line.text = text.slice(line.from, next ? next.from : text.length);
      line.from += line.text.length - line.text.trimStart().length;
      line.text = line.text.trim();
      line.steps = null;
    });
  }
  Object.assign(listening, { item, lines: lines.filter((line) => line.text).sort((a, b) => a.start - b.start), on: -1, word: -1 });
  sound.spans = playedParts(item);
}

// Called as something starts to play: its words are lit from here on.
function listenTo(item) {
  if (listening.item !== item) {
    if (listening.item?.id !== item.id && !listenBar(item.id)) listening.only = null;
    placeLines(item);
  }
  Object.assign(listening, { follow: true, scrolled: 0 });
  loadWordTimes(item);
}

/* A passage's words shown apart from the transcript (a quote in a card) are lit there, when they are
   the same words one for one. */
let quoted = null;
function quoteLit(into, start, end) {
  quoted = into ? { into, start, end, line: null } : null;
}

function quotedLine() {
  if (!quoted || sound.until === null) return null;
  if (quoted.line || !listening.lines.some((line) => line.steps)) return quoted.line;
  const times = [];
  for (const line of listening.lines) {
    if (line.end < quoted.start || line.start > quoted.end) continue;
    for (const time of lineTimes(line) || []) if (time >= quoted.start - 0.05 && time <= quoted.end + 0.05) times.push(time);
  }
  const text = quoted.into.textContent;
  const words = [...text.matchAll(/[^\s“”"]\S*/g)].map((word) => [word.index, word.index + word[0].length]);
  if (words.length !== times.length) return null;
  const { into } = quoted;
  quoted.line = { start: quoted.start - 1, end: quoted.end + 1, text, from: 0, words, times, steps: "", holder: () => into };
  return quoted.line;
}

/* ---------- the word being said ---------- */

function lineAt(now) {
  const { lines, on } = listening;
  const current = lines[on];
  // Two people at once: the one being followed finishes.
  if (current && now >= current.start && now < current.end) return on;
  let low = 0;
  let high = lines.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (lines[middle].start <= now + 0.02) low = middle + 1;
    else high = middle;
  }
  return low && now < lines[low - 1].end + 0.3 ? low - 1 : -1;
}

function followSound(now) {
  paintPlace({ playing: true });
  const apart = quotedLine();
  const on = apart ? -2 : lineAt(now);
  const line = apart || listening.lines[on];
  const times = line ? lineTimes(line) : null;
  let word = -1;
  if (times) while (word + 1 < times.length && times[word + 1] <= now + 0.03) word += 1;
  if (on === listening.on && word === listening.word) return;
  Object.assign(listening, { on, word });
  if (!line || (times && word < 0)) {
    unlight();
    return;
  }
  const range = rangeIn(line.holder(), ...(times ? [line.from + line.words[word][0], line.from + line.words[word][1]] : [line.from, line.from + line.text.length]));
  if (!range) {
    unlight();
    return;
  }
  const rects = [...range.getClientRects()].filter((rect) => rect.width > 0.5);
  light(line.holder(), rects);
  if (rects.length && !apart) goAlong(line.holder(), times ? rects[0] : range.getBoundingClientRect());
}

// Characters ``from`` to ``to`` of an element's text, whatever marks stand in it.
function rangeIn(holder, from, to) {
  if (!holder || !document.createRange) return null;
  const range = document.createRange();
  const walk = document.createTreeWalker(holder, 4 /* text */);
  let at = 0;
  let open = false;
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const length = node.data.length;
    if (!open && from < at + length) {
      range.setStart(node, from - at);
      open = true;
    }
    if (open && to <= at + length) {
      range.setEnd(node, to - at);
      return range;
    }
    at += length;
  }
  return null;
}

// The tint lies under the text, in the nearest .lit-in around it, and is moved from word to word.
let tint = null;
function light(holder, rects) {
  const box = holder.closest(".lit-in");
  if (!box) return;
  if (!tint) {
    tint = document.createElement("span");
    tint.className = "lit";
    tint.setAttribute("aria-hidden", "true");
  }
  if (tint.parentNode !== box) box.append(tint);
  const from = box.getBoundingClientRect();
  while (tint.children.length < rects.length) tint.append(document.createElement("i"));
  [...tint.children].forEach((mark, i) => {
    const rect = rects[i];
    mark.hidden = !rect;
    if (rect) mark.style.cssText = `transform:translate(${(rect.left - from.left - 3).toFixed(1)}px,${(rect.top - from.top - 1).toFixed(1)}px);width:${(rect.width + 6).toFixed(1)}px;height:${(rect.height + 2).toFixed(1)}px`;
  });
}

function unlight() {
  tint?.remove();
}

/* ---------- the page goes along with the sound ---------- */

const still = () => typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function scrollerOf(el) {
  for (let up = el?.parentElement; up; up = up.parentElement) {
    if (up.scrollHeight > up.clientHeight + 1 && /auto|scroll/.test(window.getComputedStyle(up).overflowY)) return up;
  }
  return null;
}

function goAlong(holder, rect) {
  const view = scrollerOf(holder);
  if (!view) return;
  const around = view.getBoundingClientRect();
  const seen = rect.top >= around.top && rect.bottom <= around.bottom;
  const now = performance.now();
  if (!listening.follow && seen && now - listening.scrolled > 1500) listening.follow = true;
  offerWayBack(!listening.follow && !seen);
  if (!listening.follow || now < listening.moving) return;
  const place = (rect.top - around.top) / around.height;
  if (place < 0.08 || rect.bottom > around.bottom - around.height * 0.28) glideTo(view, view.scrollTop + rect.top - around.top - around.height * 0.3);
}

function glideTo(view, top) {
  const far = Math.abs(top - view.scrollTop) > view.clientHeight * 1.5;
  listening.moving = performance.now() + (still() || far ? 80 : 600);
  view.scrollTo({ top, behavior: still() || far ? "auto" : "smooth" });
}

function scrolledAway(event) {
  if (S.playing === null || !listenBar(S.playing)) return;
  if (event.type === "scroll" && performance.now() < listening.moving) {
    listening.moving = Math.max(listening.moving, performance.now() + 150); // still on its way
    return;
  }
  Object.assign(listening, { follow: false, scrolled: performance.now(), moving: 0, word: -2 }); // -2: looked at again with the next frame
}
for (const type of ["scroll", "wheel", "touchmove"]) document.addEventListener(type, scrolledAway, { capture: true, passive: true });

function offerWayBack(show) {
  const button = nodes.page.querySelector('[data-action="listen-back"]');
  if (!button) return;
  button.hidden = !show;
  if (show) button.textContent = `Back to ${clock(nodes.player.currentTime)}`;
}

/* ---------- pressing a word plays from it ---------- */

function pressedWord(event) {
  if (event.target.closest?.("a, button, input, select, textarea, summary, label")) return;
  const holder = event.target.closest?.("[data-line], [data-said]");
  if (!holder || !String(window.getSelection?.() || "") === false) return;
  const item = shownItem();
  if (!item?.audio_path || !item.metadata?.segments?.length) return;
  const caret = document.caretRangeFromPoint?.(event.clientX, event.clientY);
  if (!caret || !holder.contains(caret.startContainer)) return;
  const before = document.createRange();
  before.setStart(holder, 0);
  before.setEnd(caret.startContainer, caret.startOffset);
  const at = before.toString().length;
  if (listening.item !== item) placeLines(item);
  const line = listening.lines.find((one) => (holder.dataset.line === undefined ? at >= one.from && at <= one.from + one.text.length : one.index === Number(holder.dataset.line)));
  if (!line) return;
  const times = lineTimes(line);
  const word = times ? line.words.findLastIndex(([from]) => line.from + from <= at) : -1;
  if (listening.only && listening.only !== lineVoice(item, line)) hearOnly(null);
  playFrom(item, times ? times[Math.max(0, word)] : line.start);
}
nodes.page.addEventListener("click", pressedWord);

/* ---------- parts left out: silences, and everybody but one ---------- */

const SILENCE = 1.5; // seconds nobody speaks before it is worth passing over
const lineVoice = (item, line) => segmentVoice(item.metadata.segments[line.index]);
const segmentVoice = (seg) => seg?.voice || seg?.speaker || "";

// The parts of a recording with somebody speaking (or one person), a breath left around each.
function spokenParts(segments, voice = null) {
  const parts = [];
  for (const seg of segments) {
    if (voice && segmentVoice(seg) !== voice) continue;
    const start = Math.max(0, seg.start - 0.25);
    const end = seg.end + 0.35;
    const last = parts[parts.length - 1];
    if (last && start - last[1] < SILENCE - 0.6) last[1] = Math.max(last[1], end);
    else parts.push([start, end]);
  }
  return parts;
}

function playedParts(item) {
  const segments = item.metadata?.segments || [];
  if (!segments.length || (!listening.only && !listening.skip)) return null;
  const parts = spokenParts(segments, listening.only);
  return parts.length ? parts : null;
}

// Seconds that skipping the silences takes out.
function silentSeconds(item) {
  const segments = item.metadata?.segments || [];
  if (!segments.length || !item.duration_seconds) return 0;
  return Math.max(0, item.duration_seconds - spokenParts(segments).reduce((sum, [start, end]) => sum + Math.min(end, item.duration_seconds) - start, 0));
}

// Only one person's words, or (null) everybody's again.
function hearOnly(voice) {
  listening.only = voice;
  const item = shownItem();
  if (item) sound.spans = playedParts(item);
}

/* ---------- the player ---------- */

// "0:43", "1:02:09": a place in a recording that may be hours long.
function clock(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  return s < 3600 ? fmtDur(s) : `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

// A meeting or a voice note has this player; a dictation of a few seconds keeps its small waveform.
const longOne = (item) => item.mode === "note" || item.mode === "meeting";

function listenPlayer(item) {
  if (!item.audio_path) return "";
  const length = item.duration_seconds || 0;
  const step = (by, icon, label, key) => `<button type="button" class="icon-btn" data-action="listen-step" data-by="${by}" aria-label="${label}" title="${label} (${key})">${svg(icon)}</button>`;
  return `<div class="listen" data-listen="${item.id}" role="group" aria-label="Recording">
    <span class="listen-b">${step(-5, "back5", "Back 5 seconds", "←")}<button type="button" class="play" data-action="play"></button>${step(5, "on5", "Forward 5 seconds", "→")}</span>
    <span class="time" data-part="now">0:00</span>
    <span class="track" data-action="seek" role="slider" tabindex="0" aria-label="Place in the recording" aria-valuemin="0" aria-valuemax="${Math.round(length)}" aria-valuenow="0" aria-valuetext="${esc(placeInWords(0, length))}"><i></i></span>
    <span class="time" data-part="length">${clock(Math.round(length))}</span>
    <details class="more"><summary class="btn" title="Speed"><span data-part="speed"></span></summary><div class="menu-pop" role="menu" data-part="speeds"></div></details>
  </div><div class="acts listen-resume" data-listen-resume="${item.id}">${resumeListeningButton(item)}</div>`;
}

function listenBar(id) {
  return id == null ? null : nodes.page.querySelector(`[data-listen="${id}"]`);
}

const partOf = (id, part) => nodes.page.querySelector(`[data-listen="${id}"] [data-part="${part}"]`);

function speedMenu(item) {
  const saves = silentSeconds(item);
  const skip = item.metadata?.segments?.length
    ? `<button type="button" role="menuitemcheckbox" class="cut" aria-checked="${listening.skip}" data-action="listen-skip">${listening.skip ? svg("check") : ""}<span>Skip silences${saves > 30 ? `<small>saves ${saves < 60 ? `${Math.round(saves)} s` : fmtMin(saves / 60)}</small>` : ""}</span></button>`
    : "";
  return `${SPEEDS.map((speed) => `<button type="button" role="menuitemradio" aria-checked="${speed === soundSpeed()}" data-action="listen-speed" data-value="${speed}">${speed === soundSpeed() ? svg("check") : ""}<span>${speed}×</span></button>`).join("")}${skip}`;
}

// The player of the item shown, as it is now: called whenever it was drawn, or what plays changed.
function paintListening() {
  const item = shownItem();
  const bar = listenBar(item?.id);
  if (S.playing === null) {
    unlight();
    offerWayBack(false);
    Object.assign(listening, { on: -1, word: -1 });
  }
  if (!bar) return;
  paintResumeListening(item);
  paintVoicesHeard();
  const playing = S.playing === item.id && !(voiceHeard && sound.until !== null);
  const button = nodes.page.querySelector(`[data-listen="${item.id}"] [data-action="play"]`);
  setHtml(button, svg(playing ? "pause" : "play"));
  button.setAttribute("aria-label", playing ? "Pause" : "Play");
  button.title = `${playing ? "Pause" : "Play"} (space)`;
  const speed = partOf(item.id, "speed");
  if (speed) speed.textContent = `${soundSpeed()}×`;
  const speeds = partOf(item.id, "speeds");
  if (speeds) setHtml(speeds, speedMenu(item));
  paintPlace();
}

function placeOf(item) {
  if (S.playerFor === item.id && !sound.at) return nodes.player.currentTime || 0;
  return sound.at?.id === item.id ? sound.at.seconds : 0;
}

let placeShown = "";
function paintPlace({ moved = false, playing = false } = {}) {
  const item = shownItem();
  const bar = listenBar(item?.id);
  if (!bar) return;
  const loaded = S.playerFor === item.id && Number.isFinite(nodes.player.duration) ? nodes.player.duration : 0;
  const length = loaded || item.duration_seconds || 0;
  const now = placeOf(item);
  const share = length ? Math.min(1, now / length) : 0;
  const track = nodes.page.querySelector(`[data-listen="${item.id}"] [data-action="seek"]`);
  track?.style.setProperty?.("--at", share.toFixed(4));
  paintLanesPlace(share);
  const said = clock(now);
  if (playing && said === placeShown) return; // the words change once a second, the line each frame
  placeShown = said;
  const time = partOf(item.id, "now");
  if (time && time.textContent !== said) time.textContent = said;
  const end = partOf(item.id, "length");
  const whole = clock(Math.round(length));
  if (end && end.textContent !== whole) end.textContent = whole;
  if (!listening.follow) offerWayBack(!nodes.page.querySelector('[data-action="listen-back"]')?.hidden);
  if (!track || (!moved && S.playing !== null && document.activeElement === track)) return;
  track.setAttribute("aria-valuemax", String(Math.round(length)));
  track.setAttribute("aria-valuenow", String(Math.round(now)));
  track.setAttribute("aria-valuetext", placeInWords(now, length));
}

// What its buttons do; true when ``action`` was one of them.
function listenAction(action, target) {
  const item = shownItem();
  if (action === "listen-resume") {
    if (item) resumeListening(item);
  } else if (action === "listen-speed") {
    listening.speed = Number(target.dataset.value);
    keepChoice("speed", listening.speed);
    nodes.player.playbackRate = soundSpeed();
    target.closest("details")?.removeAttribute("open");
  } else if (action === "listen-skip") {
    listening.skip = !listening.skip;
    keepChoice("skip-silences", listening.skip);
    if (item) sound.spans = playedParts(item);
  } else if (action === "listen-step") {
    if (item) seekTo(item, (now) => now + Number(target.dataset.by));
  } else if (action === "listen-back") {
    Object.assign(listening, { follow: true, scrolled: 0, word: -2 });
    offerWayBack(false);
  } else return false;
  paintListening();
  return true;
}
