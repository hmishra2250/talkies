"use strict";

/* Shortcuts */

/* The keys that work in every app, by what they are for: [group, [name, what it does, keys, how]]. */
function appKeys(binding) {
  const first = binding.split("+")[0];
  const options = S.settings?.options || {};
  const command = (key) => caps(["⌃", "⌘", key.toUpperCase()], true);
  const button = { back: "back", forward: "forward" }[options.talk_button];
  const talk = [["Hold to dictate", `Speak while held; let go to paste${button ? `. The mouse’s ${button} button does the same` : ""}`, caps(binding)]];
  const after = [];
  const calls = [];
  const yours = [];
  const correct = correctCaps();
  if (correct) after.push(["Correct the last dictation", `Say the right word, and only that is changed; or what to do: “make that a list”. In ${onWayland() ? "a terminal or a Wayland app" : "a terminal"}, the corrected text is copied for you to paste`, correct]);
  // The modes with cue words (cues.py), whose list Tab goes through.
  const cued = listed((S.modes?.modes || []).filter((mode) => mode.cues?.length).map((mode) => mode.name));
  if (mac()) {
    talk.push(
      ["Hands-free", `Keeps listening until you press ${describeBinding(binding)} again`, caps([first, "space"])],
      ...(S.settings?.switches?.return_finishes ? [
        ["Finish and send", "Hands-free: ends it, pastes it and presses Return", caps(["↩"], true)],
        ["Finish and paste", "Hands-free: ends it and only pastes it", caps(["⇧", "↩"], true)],
      ] : []),
      ...(cued ? [
        ["Next cue", `Hands-free in ${cued}: goes to its next cue word. Or say “next” after a pause`, caps(["⇥"], true)],
        ["Back one cue", "What you say is added to what is there", caps(["⇧", "⇥"], true)],
      ] : []),
      ...(noteKeys() ? [["Voice note", `Kept in Voice notes, never pasted; ${describeBinding(binding)} saves it`, caps(noteKeys())]] : []),
      ...(S.hotkey?.pause_key ? [["Pause", "Hands-free, in a voice note or a meeting: the microphone is off until you press it again", command(S.hotkey.pause_key)]] : []),
      ["Cancel", "Stops without pasting; the recording stays in History", caps(["Escape"])],
    );
    after.push(
      ["Paste the last one again", "Keep ⌃ and ⌘ down and tap V again for earlier ones, ⇧V to come back, Esc to leave", command("V")],
      ["Copy the last one", "To the clipboard", command("C")],
      ...(S.service?.panel_key ? [["Find what you said", "A small panel over any app: your last dictations, search, and what is next. ↩ pastes", panelCaps()]] : []),
    );
    calls.push(
      ["Live panel", "Shows or hides the live transcript and the meeting’s chat over the call", command("L")],
      ["Paste the meeting so far", "What was said until now, into whatever app you’re in", command("M")],
      ...(S.hotkey?.agent_key ? [["Go to a waiting agent", "The coding agent that has waited longest, then the next. Say “press enter” to answer, and you are back", command(S.hotkey.agent_key)]] : []),
    );
  } else {
    talk.push(
      ["Hands-free", "Keeps listening until you press it again", caps(binding), "twice"],
      ["Voice note", "Kept in Voice notes, never pasted; press it again to save it", caps(noteKeys(), true)],
      ...(cued ? [["Next cue", `Hands-free in ${cued}: say “next” after a pause, or give the command talkies cue a shortcut in GNOME’s keyboard settings`, ""]] : []),
      ["Cancel", "Run talkies cancel in a terminal, or give that command a shortcut in GNOME’s keyboard settings; the recording stays in History", ""],
    );
  }
  if (options.read_key) after.push(["Read aloud", "The text you selected, or your last dictation; press it again to stop", caps(options.read_key)]);
  if (options.command_key !== undefined) {
    const choose = `<button type="button" class="link" data-page-link="settings" data-setting="command_key">Choose a key</button>`;
    yours.push(["Command Mode", "With text selected: press it, say what to do with the text, and press it again", commandModeCaps() || choose]);
  }
  for (const t of S.settings?.named_transforms || []) {
    if (t.key) yours.push([t.name, "With text selected: rewrites it. Held: listens, then rewrites what you said", caps(t.key)]);
  }
  for (const mode of S.modes?.modes || []) {
    if (mode.key) yours.push([mode.name, "A mode. Held: dictates in it. Tapped: picks it for the next dictation", caps(mode.key)]);
  }
  return [
    ["Talk", talk],
    ["After you’ve talked", after],
    [S.hotkey?.agent_key ? "Meetings and coding agents" : "Meetings", calls],
    ["Your own", yours],
  ].filter(([, rows]) => rows.length);
}

// The talk key with the one that makes it correct; "" when that is turned off.
function correctCaps() {
  const second = { shift: "Shift", control: "Control", alt: "Alt", super: "Super" }[S.settings?.options?.correct_key];
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  return second ? caps([second, ...binding.split("+")]) : "";
}

function keyRow([title, text, keyHtml, how]) {
  const keys = keyHtml ? `<span class="keys">${keyHtml}${how ? `<span class="how">${how}</span>` : ""}</span>` : "<span></span>";
  return `<div class="fr"><span><b>${esc(title)}</b><span class="s">${esc(text)}</span></span>${keys}</div>`;
}

function updateShortcuts() {
  const keys = region("keys");
  if (!keys) return;
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const group = (title, rows, note = "") => `<section><div class="sh"><h2>${esc(title)}</h2></div><div class="grp">${rows}</div>${note}</section>`;
  const note = mac()
    ? "The same keys as Wispr Flow. While Talkies holds fn, the emoji picker stays shut."
    : "On Wayland, hold keys need you in the <code>input</code> group (<code>sudo usermod -aG input $USER</code>, then log in again). Until then, the shortcut that runs <code>talkies toggle</code> starts and stops instead.";
  const inside = `<div class="fr"><span><b>Every key in here</b><span class="s">Each page has its own. This list opens from any of them</span></span><button type="button" class="btn" data-action="keys">Show them${caps(["?"], true)}</button></div>`;
  const groups = appKeys(binding).map(([title, rows], i) => group(title, rows.map(keyRow).join(""), i ? "" : `<p class="note">${note}</p>`)); // about the keys that record
  keys.innerHTML = groups.join("") + group("In this window", inside);
  draw(region("spoken-edits"), spokenEdits());
  const talk = region("talk-key");
  const sig = JSON.stringify([binding, S.hotkey?.presets?.length, S.hotkey?.available]);
  if (talk.dataset.sig === sig) {
    paintCapture();
    return;
  }
  talk.dataset.sig = sig;
  const presets = S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : []);
  talk.innerHTML = `<section><div class="sh"><h2>Talk key</h2></div><div class="grp">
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
      <p class="form-state" data-region="key-state" role="status"></p></section>`;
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
  const wayland = onWayland() ? " Not in Wayland apps yet: nothing is changed or typed there. Log in with Ubuntu on Xorg for it." : "";
  return `<section><div class="sh"><h2>Spoken edits</h2></div><div class="grp">${rows}</div>
    <p class="note">${state}${wayland} Say one on its own, within 2 minutes of a dictation and into the same app; “that” or “this” alike, in English. Talkies first checks that what it pasted is still just before the cursor, and never edits in a terminal; if it can’t, your words go in as you said them.</p></section>`;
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
