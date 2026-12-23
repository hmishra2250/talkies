"use strict";

/* Read aloud: its settings, and what reads an item. A button with data-read="item" and the item's
   data-id reads it from any page (data-text: only that part of it). The player is the pill. */

let readVoices = null; // asked for once: the Mac takes a second to list them

async function loadReadVoices() {
  if (readVoices) return;
  readVoices = [];
  try {
    readVoices = (await sendJson("/api/read/voices", "POST", {})).voices || [];
  } catch {
    return; // no voice on this computer, or an older service: the system's own is all there is
  }
  if (S.page === "settings" && readVoices.length) updatePage();
}

function languageName(code) {
  try {
    return new Intl.DisplayNames([navigator.language || "en"], { type: "language" }).of(code) || code;
  } catch {
    return code;
  }
}

// This computer's languages first, then the rest by name.
function voiceOptions(chosen) {
  const mine = new Set((navigator.languages || []).map((code) => code.split("-")[0]));
  const groups = new Map();
  for (const voice of readVoices || []) {
    const language = languageName(voice.language);
    if (!groups.has(language)) groups.set(language, { mine: mine.has(voice.language.split("-")[0]), voices: [] });
    groups.get(language).voices.push(voice);
  }
  const option = (voice) =>
    `<option value="${esc(voice.id)}"${voice.id === chosen ? " selected" : ""}>${esc(voice.name)}${{ premium: " (Premium)", enhanced: " (Enhanced)" }[voice.quality] || ""}</option>`;
  const missing = chosen && !(readVoices || []).some((voice) => voice.id === chosen);
  return [
    `<option value="">The system’s own</option>`,
    missing ? `<option value="${esc(chosen)}" selected>${readVoices?.length ? "Not on this computer" : "The one you chose"}</option>` : "",
    ...[...groups]
      .sort(([a, x], [b, y]) => y.mine - x.mine || a.localeCompare(b))
      .map(([language, group]) => `<optgroup label="${esc(language)}">${group.voices.map(option).join("")}</optgroup>`),
  ].join("");
}

function readAloudGroup(options) {
  if (options.read_key === undefined) return null; // an older service doesn't read
  loadReadVoices();
  const key = options.read_key;
  const row = (name, controls, more = "") => {
    const [label, detail] = OPTIONS[name];
    return settingRow(name, label, detail + more, `<span class="acts">${controls}</span>`);
  };
  return [
    "Read aloud",
    [
      row("read_key", `${key ? `<span class="keys">${caps(key)}</span>` : ""}<button type="button" class="btn" data-read="key">${key ? "Change…" : "Choose a key…"}</button>${key ? `<button type="button" class="btn" data-read="no-key">Turn off</button>` : ""}`, mac() ? ", or press esc" : ""),
      row("read_voice", `<button type="button" class="btn" data-read="sample">Play a sample</button><select class="pop" data-input="option" data-key="read_voice" data-number="false" aria-label="Voice">${voiceOptions(options.read_voice)}</select>`),
      ...optionRows(options, ["read_speed"]),
    ],
    "Never reads during a call or while you record. Starting to dictate stops it.",
  ];
}

// A meeting's notes, when it has any; else what was said.
const canRead = (item) => S.settings?.options?.read_key !== undefined && Boolean(item?.text) && !["failed", "cancelled"].includes(item.status);
const readOut = (item) => {
  const text = shapeShown(item) ? shapeText(item) : item?.metadata?.summary;
  return item && readAloud({ transcript_id: item.id, ...(text ? { text } : {}) });
};

async function readAloud(what) {
  try {
    await sendJson("/api/read", "POST", what);
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function chooseReadKey(button) {
  button.disabled = true;
  button.textContent = "Press the keys…";
  const { binding, error } = await capturedKeys();
  if (binding) await setValue("read_key", binding);
  else {
    showToast(error, "error");
    updatePage();
  }
}

document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-read]");
  if (!button) return;
  const what = button.dataset.read;
  if (what === "item") readAloud({ transcript_id: Number(button.dataset.id), ...(button.dataset.text ? { text: button.dataset.text } : {}) });
  else if (what === "sample") readAloud({ sample: S.settings?.options?.read_voice || "" });
  else if (what === "key") chooseReadKey(button);
  else if (what === "no-key") setValue("read_key", "");
});
