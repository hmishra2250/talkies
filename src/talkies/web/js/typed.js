"use strict";

/* What the user typed during a call stands in its write-up as typed (typed.py places it): each line
   by itself, with a mark, in full ink, and what the model wrote about it indented under it, quieter.
   A line whose time is known plays what was being said from 20 seconds before it was typed. */

IC.pen = '<path d="M4 20l1-4.2L16.4 4.4a2 2 0 0 1 2.9 0l.3.3a2 2 0 0 1 0 2.9L8.2 19z"/>';
const typedPen = () => svg("pen", "", "ty-pen");

// "▸ 12:43" beside a typed line: hear what was being said. Without a recording, only the time.
function typedTime(item, n) {
  const one = item.typed[n];
  if (typeof one.at !== "number") return "";
  const time = fmtDur(one.at);
  if (!item.audio_path) return `<span class="ty-at" title="When you typed this">${time}</span>`;
  const on = isPlaying(typedKey(item.id, n));
  const name = `typed-${item.id}-${n}`;
  const what = on ? "Stop" : `Hear what was being said when you typed this, at ${time}`;
  return `<button type="button" class="pf-b ty-at" data-action="typed-hear" data-id="${item.id}" data-n="${n}" data-focus="${name}" title="${on ? "Stop" : "Hear what was being said (H)"}" aria-keyshortcuts="H" aria-label="${what}">${svg(on ? "pause" : "play")}<span>${time}</span></button>`;
}

const typedKey = (id, n) => `${id}:typed:${n}`;

function typedLine(item, n) {
  return `<div class="ty-w">${typedPen()}<span class="ty-t"><span class="sr-only">You typed: </span>${esc(item.typed[n].text)}</span>${typedTime(item, n)}</div>`;
}

/* For markdown (writeups.js): the lines of the write-up that stand under a typed one, those that fit
   nowhere, and who wrote what. null where the user typed nothing. */
function typedIn(item) {
  const mine = item.typed || [];
  if (!mine.length) return null;
  const groups = new Map();
  mine.forEach((one, n) => {
    if (one.line !== null) groups.set(one.line, (groups.get(one.line) || "") + typedLine(item, n));
  });
  const rest = mine.map((one, n) => (one.line === null ? `<li class="ty">${typedLine(item, n)}</li>` : "")).join("");
  const hear = item.audio_path && mine.some((one) => typeof one.at === "number");
  const who = item.metadata.summary_model || "a local model";
  return {
    group: (at) => groups.get(at) || "",
    says: `<p class="why ty-says">${typedPen()}<span>Your own lines, as you typed them. The rest is by ${esc(who)}${item.metadata.corrected ? ", with your corrections" : ""}.${hear ? ` ${caps(["H"], true)} plays what was being said.` : ""}</span></p>`,
    rest: rest ? `<h4>Also noted</h4><ul>${rest}</ul>` : "",
  };
}

// My notes by themselves: as typed too, each with its time where one is known.
function typedNotes(item, draw) {
  const mine = item.typed || [];
  if (!mine.some((one) => typeof one.at === "number")) return draw(item.metadata.notes, null);
  let n = 0;
  return draw(item.metadata.notes, (_at, words, inline) => {
    // An assistant's line among them isn't in ``typed``, nor is a heading asked for here.
    const found = mine.findIndex((one, i) => i >= n && one.text === words.trim());
    if (found < 0) return null;
    n = found + 1;
    return { words: `<span class="ty-t">${inline(words)}</span>${typedTime(item, found)}`, card: "" };
  });
}

async function hearTyped(id, n) {
  const item = shownItem();
  const one = item?.id === id ? item.typed?.[n] : null;
  if (!one || typeof one.at !== "number" || !item.audio_path) return;
  const key = typedKey(id, n);
  if (isPlaying(key)) stopPassage();
  else {
    S.heard = null; // another line's card
    const playing = playProof(item, { start: one.from, end: one.to }, key);
    updatePage();
    await playing;
  }
  updatePage();
}

PROOF_ACTIONS["typed-hear"] = (button) => hearTyped(Number(button.dataset.id), Number(button.dataset.n));

// H: what plays stops; else the line the focus is on plays, or the first.
document.addEventListener("keydown", (event) => {
  if (event.key.toLowerCase() !== "h" || event.defaultPrevented || event.repeat || event.metaKey || event.ctrlKey || event.altKey) return;
  if (!showsItem() || typing(event.target) || event.target.isContentEditable) return;
  const all = [...nodes.page.querySelectorAll('[data-action="typed-hear"]')];
  const button = all.find((one) => isPlaying(typedKey(one.dataset.id, one.dataset.n))) || all.find((one) => one === document.activeElement) || all[0];
  if (!button) return;
  event.preventDefault();
  button.focus();
  hearTyped(Number(button.dataset.id), Number(button.dataset.n));
});
