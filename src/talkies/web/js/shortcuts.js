"use strict";

/* Shortcuts */

function updateShortcuts() {
  const keys = region("keys");
  if (!keys) return;
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const first = binding.split("+")[0];
  const button = { back: "back", forward: "forward" }[S.settings?.options?.talk_button];
  const rows = [["Hold to dictate", `Speak while held; let go to paste${button ? `. The mouse’s ${button} button does the same` : ""}`, caps(binding), ""]];
  const second = { shift: "Shift", control: "Control", alt: "Alt", super: "Super" }[S.settings?.options?.correct_key];
  if (second) rows.push(["Correct the last dictation", "Say the right word, and only that is changed. Or say what to do: “make that a list”", caps([second, ...binding.split("+")]), ""]);
  const reads = S.settings?.options?.read_key;
  if (reads) rows.push(["Read aloud", "The text you selected, or your last dictation; press it again to stop", caps(reads), ""]);
  if (mac()) {
    rows.push(
      ["Hands-free", `Keeps listening until you press ${describeBinding(binding)} again`, caps([first, "space"]), ""],
      ...(S.settings?.switches?.return_finishes ? [
        ["Finish and send", "Hands-free: ends it, pastes it and presses Return", caps(["↩"], true), ""],
        ["Finish and paste", "Hands-free: ends it and only pastes it", caps(["⇧", "↩"], true), ""],
      ] : []),
      ["Cancel", "Stops without pasting; the recording stays in History", caps(["Escape"]), ""],
      ...(noteKeys() ? [["Voice note", `Kept in Voice notes, never pasted; ${describeBinding(binding)} saves it`, caps(noteKeys()), ""]] : []),
      ...(S.service?.panel_key ? [["Find what you said", "A small panel over any app: your last dictations, search, and what is next. ↩ pastes", panelCaps(), ""]] : []),
      ...(S.hotkey?.pause_key ? [["Pause", "A hands-free dictation, a voice note or a meeting: the microphone is off until you press it again", caps(["⌃", "⌘", S.hotkey.pause_key.toUpperCase()], true), ""]] : []),
      ...(S.hotkey?.agent_key ? [["Go to the agent that waits", "The coding agent’s terminal that has waited longest; again for the next, and after the last one back. Send your answer with “press enter” and you’re taken back", caps(["⌃", "⌘", S.hotkey.agent_key.toUpperCase()], true), ""]] : []),
      ["Paste last transcript", "Into whatever app you’re in. Keep ⌃ and ⌘ down and tap V again for earlier ones, ⇧V to come back, Esc to leave", caps(["⌃", "⌘", "V"], true), ""],
      ["Copy last transcript", "To the clipboard", caps(["⌃", "⌘", "C"], true), ""],
      ["Live panel", "Shows or hides the live transcript and the meeting’s chat over the call", caps(["⌃", "⌘", "L"], true), ""],
    );
  } else {
    rows.push(
      ["Hands-free", "Keeps listening until you press it again", caps(binding), "twice"],
      ["Cancel", "Run talkies cancel in a terminal, or give that command a shortcut in GNOME’s keyboard settings; the recording stays in History", "", ""],
      ["Voice note", "Kept in Voice notes, never pasted; press it again to save it", caps(noteKeys(), true), ""],
    );
  }
  for (const t of S.settings?.named_transforms || []) {
    if (t.key) rows.push([t.name, "With text selected: rewrites it. Held: listens, then rewrites what you said", caps(t.key), ""]);
  }
  for (const mode of S.modes?.modes || []) {
    if (mode.key) rows.push([mode.name, "A mode. Held: dictates in it. Tapped: picks it for the next dictation", caps(mode.key), ""]);
  }
  keys.innerHTML = `<div class="sh"><h2>Keys</h2></div>
    <div class="grp">${rows
      .map(
        ([title, text, keyHtml, how]) =>
          `<div class="fr"><span><b>${esc(title)}</b><span class="s">${esc(text)}</span></span>${
            keyHtml ? `<span class="keys">${keyHtml}${how ? `<span class="how">${how}</span>` : ""}</span>` : "<span></span>"
          }</div>`,
      )
      .join("")}</div>
    <p class="note">${
      mac()
        ? "The same keys as Wispr Flow. While Talkies holds fn, the emoji picker stays shut."
        : "On Wayland, hold keys need you in the <code>input</code> group (<code>sudo usermod -aG input $USER</code>, then log in again). Until then, the shortcut that runs <code>talkies toggle</code> starts and stops instead."
    }</p>`;
  draw(region("spoken-edits"), spokenEdits());
  const talk = region("talk-key");
  const sig = JSON.stringify([binding, S.hotkey?.presets?.length, S.hotkey?.available]);
  if (talk.dataset.sig === sig) {
    paintCapture();
    return;
  }
  talk.dataset.sig = sig;
  const presets = S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : []);
  talk.innerHTML = `<div class="sh"><h2>Talk key</h2></div><div class="grp">
      <div class="fr"><span><b>Current key</b></span><span class="keys">${caps(binding)}</span></div>
      <div class="talk-key">
        ${
          presets.length
            ? `<select class="field sel" data-input="preset" aria-label="Choose a key"><option value="">Choose a key</option>${presets
                .map((p) => (typeof p === "string" ? [p, p] : [p.binding, p.label || p.binding]))
                .map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`)
                .join("")}</select>`
            : ""
        }
        <input class="field" data-input="binding" aria-label="Key binding" value="${esc(binding)}" autocomplete="off" spellcheck="false">
        <button type="button" class="btn" data-action="capture">${DETECT_KEY}</button>
        <button type="button" class="btn pri" data-action="save-key">Save</button>
      </div></div>
      <p class="form-state" data-region="key-state" role="status"></p>`;
  paintCapture();
}

// Said as a dictation of its own, each edits the dictation just pasted (edits.py).
const SPOKEN_EDITS = [
  ["“Change Tuesday to Wednesday”", "Or “replace … with …”: those words, wherever they are in it"],
  ["“Delete that”", "Or “scratch that”: takes it out"],
  ["“Undo that”", "Takes back the last edit, or else the paste"],
  ["“Delete the last word”", "Or “the last sentence”"],
  ["“Capitalize that”", "Or “all caps that”, “lowercase that”"],
  ["“Make that a list”", "Or “a numbered list”: an item for each sentence, or each part between commas"],
];

function spokenEdits() {
  const on = S.settings?.switches?.spoken_edits;
  if (on === undefined) return ""; // an older service has no spoken edits
  const rows = SPOKEN_EDITS.map(([said, what]) => `<div class="fr"><span><b>${esc(said)}</b><span class="s">${esc(what)}</span></span><span></span></div>`).join("");
  const state = on
    ? "On."
    : `Off: turn on “Edits your last dictation when you say so” in <button type="button" class="link" data-page-link="settings" data-setting="spoken_edits">${pageLabel("settings")}</button>.`;
  return `<div class="sh"><h2>Spoken edits</h2></div><div class="grp">${rows}</div>
    <p class="note">${state} Say one on its own, within 2 minutes of a dictation and into the same app; “that” or “this” alike, in English. Talkies first checks that what it pasted is still just before the cursor, and never edits in a terminal; if it can’t, your words go in as you said them.</p>`;
}

// The button that takes a key as it is pressed, named here alone: the note below points at it.
const DETECT_KEY = "Detect key…";

function paintCapture() {
  const state = region("key-state");
  if (!state) return;
  const info = S.hotkey || {};
  state.textContent =
    S.capture ||
    (info.available === false && info.recommendation_reason
      ? info.recommendation_reason
      : info.recommendation && info.recommendation !== info.binding
        ? [`Suggested: ${info.recommendation}.`, info.recommendation_reason, `Press ${DETECT_KEY}, then the key you want to use.`].filter(Boolean).join(" ")
        : "");
}
