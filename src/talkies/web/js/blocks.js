"use strict";

/* ---------- building blocks ---------- */

function seg(action, options, current, look = "") {
  return `<span class="seg${look ? ` ${look}` : ""}" role="group">${options
    .map(
      ([value, label]) =>
        `<button type="button" data-action="${action}" data-value="${value}" aria-pressed="${value === current}">${label}</button>`,
    )
    .join("")}</span>`;
}

function spark(values, from, to) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const n = values.length;
  const points = values.map(
    (v, i) => `${((i / (n - 1)) * 100).toFixed(2)},${(36 - ((v - lo) / (hi - lo || 1)) * 32).toFixed(2)}`,
  );
  return `<div class="spk"><svg viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><path d="M${points.join(" L")}" fill="none" stroke="var(--barNow)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg></div><div class="spkl"><span>${esc(from)}</span><b>${esc(to)}</b></div>`;
}

// A meeting's name: the one the user gave it (or the file it was made from), its calendar event's, else the call app's ("Zoom call"), else "Meeting".
function meetingTitle(item, fallback = "Meeting") {
  const title = String(item?.metadata?.title || item?.metadata?.calendar?.title || item?.calendar?.title || "").trim();
  const app = item?.app_name || item?.app; // a saved meeting, or the live one
  const subject = title || (app ? `${app} call` : fallback);
  return subject && item?.started_at && item.meeting_stamp ? `${subject} · ${item.meeting_stamp}` : subject;
}

// Keep the start out of the editable subject, including while a write-up renames it.
function datedName(item) {
  const subject = appName(item);
  return item.meeting_stamp ? `${subject} · ${item.meeting_stamp}` : subject;
}

function meetingTime(item) {
  return item.meeting_stamp ? ` <span class="mt-stamp"><span class="mt-dot">· </span>${esc(item.meeting_stamp)}</span>` : "";
}

function appName(item) {
  const title = String(item.metadata?.title || item.metadata?.calendar?.title || "").trim();
  if (item.mode === "note") return title || "Voice note";
  if (item.mode === "meeting") return title || (item.app_name ? `${item.app_name} call` : "Meeting");
  if (item.mode === "command") return item.app_name ? `Command in ${appLabel(item.app_name)}` : "Command";
  return appLabel(item.app_name) || "Dictation";
}

/* Talkies' own windows report their app id (dev.talkies.Window) as the window class. */
function appLabel(name) {
  return name && name.startsWith("dev.talkies") ? "Talkies" : name;
}

function caps(binding, literal = false) {
  const parts = Array.isArray(binding) ? binding : String(binding || "").split("+").filter(Boolean);
  // ⌃ is drawn at the top of its line: in a key cap it is set in the middle.
  return parts.map((part) => `<kbd>${esc(literal ? part : keyLabel(part)).replace("⌃", '<span class="ctl">⌃</span>')}</kbd>`).join("");
}

// The keys that open the panel over any app (behavior.panel_key; panel.js), "" while it has none.
const panelCaps = () => (S.service?.panel_key ? caps(["⌃", "⌘", S.service.panel_key.toUpperCase()], true) : "");

// Command Mode's (behavior.command_key), "" until one is chosen.
const commandModeCaps = () => caps(S.settings?.options?.command_key || "");

/* Word-level diff of what was heard against what was written; highlights the changed words.
   pairs holds the replaced words (for the dictionary); changed is true for any difference,
   additions and removals alone included. With removed, left-out words show struck through. */
function wordDiff(raw, text, { removed: showRemoved = false } = {}) {
  const a = raw.split(/\s+/).filter(Boolean);
  const b = text.split(/\s+/).filter(Boolean);
  if (!a.length || !b.length || a.length * b.length > 200000) return null;
  const norm = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const n = a.length;
  const m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = norm(a[i]) === norm(b[j]) ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out = [];
  const pairs = [];
  let changed = false;
  let removed = [];
  let added = [];
  // Hindi written in Latin letters (roman.py) is the same words, not a correction.
  const indic = (words) => words.some((w) => /[\u0900-\u097f]/.test(w));
  const flush = () => {
    if (!showRemoved && added.length && indic(removed) && !indic(added)) {
      out.push(esc(added.join(" ")));
      removed = [];
      added = [];
      return;
    }
    if (added.length || removed.length) changed = true;
    if (showRemoved && removed.length) out.push(`<del class="fix">${esc(removed.join(" "))}</del>`);
    if (added.length) out.push(`<mark class="fix">${esc(added.join(" "))}</mark>`);
    if (added.length && removed.length) pairs.push([added.join(" "), removed.join(" ")]);
    removed = [];
    added = [];
  };
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && norm(a[i]) === norm(b[j])) {
      flush();
      out.push(esc(b[j]));
      i += 1;
      j += 1;
    } else if (j < m && (i >= n || dp[i][j + 1] >= dp[i + 1][j])) {
      added.push(b[j]);
      j += 1;
    } else {
      removed.push(a[i]);
      i += 1;
    }
  }
  flush();
  return { html: out.join(" "), pairs, changed };
}

/* ---------- keys ---------- */

const MAC_KEYS = {
  Fn: "fn", Control_L: "⌃ control", Control_R: "right ⌃", Alt_L: "⌥ option", Alt_R: "right ⌥",
  Super_L: "⌘ command", Super_R: "right ⌘", Shift_L: "⇧ shift", Shift_R: "right ⇧",
  Caps_Lock: "⇪ caps lock", Escape: "esc", space: "space", Hyper_L: "hyper",
  Control: "⌃", Alt: "⌥", Shift: "⇧", Super: "⌘",
};
const LINUX_KEYS = {
  Control_L: "Ctrl", Control_R: "Right Ctrl", Alt_L: "Alt", Alt_R: "Right Alt", Super_L: "Super",
  Super_R: "Right Super", Shift_L: "Shift", Shift_R: "Right Shift", Caps_Lock: "Caps Lock",
  Hyper_L: "Hyper", Escape: "Esc", space: "Space",
  Control: "Ctrl", Alt: "Alt", Shift: "Shift", Super: "Super",
};

function keyLabel(part) {
  const table = mac() ? MAC_KEYS : LINUX_KEYS;
  if (/^[a-z]$/.test(part)) return part.toUpperCase(); // as on the keycap
  return table[part] || part.replace(/^XF86/, "").replace(/_/g, " ");
}

/* The Copilot key on Linux laptops arrives as Super + Shift + a spare XF86 keysym (most
   often XF86TouchpadOff, sometimes F23); it is one key, so it is named as one. */
const COPILOT_PARTS = new Set(["XF86TouchpadOff", "F23", "XF86Copilot", "XF86Assistant"]);

function describeBinding(binding) {
  const parts = String(binding || "").split("+").filter(Boolean);
  const last = parts[parts.length - 1];
  const rest = parts.slice(0, -1).map((part) => part.replace(/_[LR]$/, ""));
  if (COPILOT_PARTS.has(last) && rest.every((part) => part === "Super" || part === "Shift")) {
    return "the Copilot key";
  }
  return parts.map(keyLabel).join(" + ");
}
