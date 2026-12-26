"use strict";

/* Rewrite by app: an instruction a model on this computer applies to what you dictate into one
   app, before it is pasted. Apps come from History: the ones you have dictated into. */
function savedInstruction(app) {
  const key = String(app || "").toLowerCase();
  return (S.settings?.transforms || []).find((t) => t.app.toLowerCase() === key)?.instruction || "";
}

// In place of what a service would be sent, while the switch in Privacy keeps everything here.
function sendingOff(settings, name) {
  if (!settings.switches?.never_send) return "";
  return `<button type="button" class="link" data-page-link="settings" data-setting="never_send">Never send anything</button> is on: nothing leaves ${where()}, and ${esc(name)} isn’t used.`;
}

function rewriteGroup(settings) {
  if (!Array.isArray(settings.transforms)) return null; // an older service
  const saved = settings.transforms;
  const taken = new Set(saved.map((t) => t.app.toLowerCase()));
  const x = S.xform;
  const apps = (settings.apps || []).filter((app) => !taken.has(app.toLowerCase()) || app.toLowerCase() === x.editing.toLowerCase());
  if (x.editing && !apps.some((app) => app.toLowerCase() === x.editing.toLowerCase())) apps.unshift(x.editing);
  const chosen = apps.find((app) => app.toLowerCase() === x.app.toLowerCase()) || apps[0] || "";
  const rows = saved.map((t) =>
    t.app.toLowerCase() === x.editing.toLowerCase()
      ? ""
      : `<div class="fr" data-row="rewrite-${esc(t.app)}"><span><b>${esc(t.app)}</b><span class="s">${esc(t.instruction)}</span></span><span class="acts" style="margin:0"><button type="button" class="btn" data-action="xform-edit" data-app="${esc(t.app)}" aria-label="Edit the rewriting for ${esc(t.app)}">Edit</button><button type="button" class="icon-btn" data-action="xform-remove" data-app="${esc(t.app)}" aria-label="Stop rewriting for ${esc(t.app)}" title="Remove">${svg("x")}</button></span></div>`,
  );
  if (apps.length) {
    const options = apps.map((app) => `<option value="${esc(app)}"${app === chosen ? " selected" : ""}>${esc(app)}</option>`).join("");
    const picker = x.editing
      ? `<input class="field" name="app" value="${esc(x.editing)}" readonly aria-label="App">`
      : `<select class="pop" name="app" data-input="xform-app" aria-label="App">${options}</select>`;
    rows.push(`<form class="addform xform" data-row="rewrite-new" data-form="xform">
      <label>${x.editing ? "App" : "For dictations into"}${picker}</label>
      <label>Rewrite them to<textarea class="field" name="instruction" data-input="xform-text" maxlength="500" required rows="2" placeholder="Turn this into a short, friendly message" spellcheck="true">${esc(x.text)}</textarea></label>
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${x.editing ? "Save" : "Add"}</button>${x.editing ? '<button type="button" class="btn" data-action="xform-cancel">Cancel</button>' : ""}</span>
    </form>`);
  } else if (!saved.length) {
    rows.push(`<div class="fr" data-row="rewrite-new"><span><b>No apps yet</b><span class="s">Dictate into an app, and you can choose it here.</span></span><span></span></div>`);
  }
  const cloud = editor(settings);
  rows.push(...optionRows(settings.options || {}, [cloud ? "cloud_edit_timeout_seconds" : "transform_timeout_seconds"]));
  const timeout = cloud ? settings.options?.cloud_edit_timeout_seconds ?? settings.cloud_edit_timeout : settings.options?.transform_timeout_seconds ?? settings.transform_timeout;
  const seconds = Number(timeout) || (cloud ? 30 : 4);
  const who = cloud ? `${cloud.name} (${cloud.company})` : `A model on ${where()} (Ollama or LM Studio)`;
  const off = cloud && sendingOff(settings, cloud.name);
  const note = off ? `${off} Your words go in as you said them.` : `${who} rewrites what you dictate into these apps before it’s pasted. If ${cloud ? "it doesn’t answer" : "none is running, or it takes over"}${cloud ? ` within ${fmt(seconds)} seconds` : ` ${fmt(seconds)} ${plural(seconds, "second")}`}, or you press Cancel, your words go in as you said them.`;
  return ["Rewrite by app", rows, note, true];
}

async function saveRewrite(app, instruction) {
  const was = savedInstruction(app) || null;
  try {
    const response = await sendJson("/api/transforms", "POST", { app, instruction });
    S.settings = response.settings || S.settings;
    S.xform = { app: "", text: "", editing: "" };
    const said = (text) => (text ? `Dictations into ${app} are rewritten` : `Dictations into ${app} go in as said`);
    didSend(said(instruction), was && instruction ? `What rewrites dictations into ${app} is as it was` : said(was), "/api/transforms", { app, instruction: was }, { app, instruction }, takeSettings);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

// What the Settings page's last line says leaves the computer: nothing, unless a CLI was chosen.
function privacyNote(settings) {
  if (settings.switches?.never_send) return `Never send anything is on: nothing leaves ${where()}, whatever is chosen above.`;
  const sent = [];
  const cloud = editor(settings);
  if (cloud) sent.push(`the text you ask to edit goes to ${esc(cloud.company || cloud.name)}`);
  const notes = settings.notes_provider || "local";
  if (notes !== "local") {
    const company = notes === "claude-cli" ? "Anthropic" : notes === "codex-cli" ? "OpenAI" : notes;
    sent.push(`meetings you write up or ask about go to ${esc(company)}`);
  }
  const shadow = settings.shadow_provider;
  if (shadow === "claude" || shadow === "codex") {
    sent.push(`each dictation goes to ${shadow === "claude" ? "Anthropic" : "OpenAI"} for a second cleanup`);
  }
  if (!sent.length) return `Nobody is given your words now: audio and text stay on ${where()}, and the speech model runs here. A button that sends something says so, and to whom.`;
  return `Audio stays on ${where()}, and the speech model runs locally; ${sent.join(", and ")}, as chosen above. Other text stays here unless you send it somewhere.`;
}

/* Cleanup: one level for the cleanup switches (cleanup.py). None, Light and Standard are sets of
   those switches; Polished also has the model under Edit text with smooth each dictation;
   Custom shows the switches themselves. */
const CLEANUP_LEVELS = [
  ["none", "None", "Your words as transcribed. Spoken punctuation and your dictionary still apply"],
  ["light", "Light", "Leaves out “um” and “uh”, and spells your words and names your way"],
  ["standard", "Standard", "Leaves out “um”, “uh” and “you know”, keeps the words you correct to, and writes spoken lists as lists"],
  ["polished", "Polished", "As Standard, and then the model chosen in Rewriting smooths each dictation"],
  ["custom", "Custom", "Choose each part below"],
];

function cleanupSettings(settings) {
  const level = settings.cleanup_level;
  if (!level) return null; // an older service: the switches, as before
  const options = CLEANUP_LEVELS.map(([value, name]) => `<option value="${value}"${value === level ? " selected" : ""}>${name}</option>`).join("");
  const detail = CLEANUP_LEVELS.find(([value]) => value === level)?.[2] || "";
  const rows = [
    `<div class="fr" data-row="cleanup_level"><span><b>How much to clean up</b><span class="s">${esc(detail)}</span></span><select class="pop" data-input="cleanup-level" aria-label="How much to clean up">${options}</select></div>`,
  ];
  if (level === "custom") rows.push(...switchRows(settings.switches || {}, null, { only: new Set(settings.cleanup_switches || []) }));
  let note = "";
  if (level === "polished") {
    const cloud = editor(settings);
    note = cloud
      ? `Each dictation is sent to ${esc(cloud.company)} through ${esc(cloud.name)} to be edited, which takes a few seconds. If it fails, or you press Cancel, it goes in with the Standard cleanup.`
      : `A model on ${where()} (Ollama or LM Studio) edits each dictation before it’s pasted. If none is running, it goes in with the Standard cleanup.`;
  }
  return ["", rows, note];
}

/* Shadow cleanup (shadow.py): a second editor cleans up each pasted dictation in the background,
   and History shows its version under yours, to compare. What's pasted never changes. Claude
   Code and Codex send every dictation away: choosing one says so and waits for a click, as Edit
   text with does. */
const SHADOW_MODEL = {
  editor: ["Editor file", "The editor’s .gguf file, which llama-server runs on this computer", "/path/to/editor.gguf"],
  local: ["Its model", "Leave it empty for the server’s first model", "llama3.2"],
  claude: ["Its model", "Leave it empty for the usual one", "sonnet"],
  codex: ["Its model", "Leave it empty for the usual one", ""],
};

function shadowGroup(settings) {
  const choices = settings.shadow_providers;
  if (!Array.isArray(choices)) return null; // an older service
  const saved = settings.shadow_provider || "";
  const current = S.shadowPending || saved;
  const options = choices
    .map((choice) => {
      const missing = choice.installed === false ? (choice.id === "editor" ? " (needs llama-server)" : " (not installed)") : "";
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${missing}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    `<div class="fr" data-row="shadow_provider"><span><b>Try another cleanup alongside</b><span class="s">History shows its version under yours, to compare. What’s pasted never changes</span></span><select class="pop" data-input="shadow-provider" aria-label="Try another cleanup alongside">${options}</select></div>`,
  ];
  const pending = S.shadowPending && choices.find((choice) => choice.id === S.shadowPending);
  const chosen = choices.find((choice) => choice.id === saved);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="shadow-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="shadow-provider-cancel">Cancel</button></span></div>`,
    );
  } else if (saved && SHADOW_MODEL[saved]) {
    if (chosen?.consent) rows.push(`<div class="fr"><span><span class="s">${esc(chosen.consent)}</span></span></div>`);
    const [label, detail, placeholder] = SHADOW_MODEL[saved];
    const value = settings.options?.shadow_model || "";
    const typed = "shadow_model" in S.optDraft ? S.optDraft.shadow_model : value;
    rows.push(
      `<div class="fr" data-row="shadow_model"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><input class="field" data-input="option-text" data-key="shadow_model" value="${esc(typed)}" placeholder="${esc(placeholder)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off"></div>`,
    );
  }
  const counts = settings.shadow;
  if (counts && (saved || counts.compared)) {
    rows.push(`<div class="fr"><span><span class="s">This week: ${fmt(counts.compared || 0)} compared, ${fmt(counts.different || 0)} different${counts.held ? `, ${fmt(counts.held)} the check would hold back` : ""}</span></span></div>`);
  }
  const never = "Private dictations and meetings never have one.";
  const note = !saved
    ? ""
    : saved === "editor"
      ? `Experimental. Stays on ${where()}: llama-server starts with the first dictation and stops after 10 idle minutes. ${never}`
      : saved === "local"
        ? `Stays on ${where()}. ${never}`
        : `Each dictation you paste also goes to ${esc(chosen?.company || chosen?.name || saved)}. ${never}`;
  return ["A second opinion", rows, note];
}

async function chooseShadowProvider(value) {
  // Claude Code or Codex sends every dictation away: nothing changes until the user confirms.
  if (value === "claude" || value === "codex") {
    S.shadowPending = value;
    updatePage();
    return;
  }
  await saveShadowProvider(value);
}

async function saveShadowProvider(value) {
  S.shadowPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "shadow_provider", value });
    S.settings = response.settings || S.settings;
    cannot(SENDING);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setCleanupLevel(value) {
  const was = optionNow("cleanup_level");
  // A level turns its own switches: what Custom had is known only here.
  const also = was === "custom" ? Object.fromEntries((S.settings.cleanup_switches || []).map((key) => [key, optionNow(key)])) : {};
  try {
    await saveOption("cleanup_level", value);
    didOption("cleanup_level", was, value, { also });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* "Edit text with": the model that edits text (Command Mode, transforms, Rewrite by app,
   Polished): this computer's, or a subscription CLI that is installed. Choosing a CLI says
   exactly what it sends, and to whom, and waits for one click. */
function editor(settings) {
  const id = settings.edit_provider || "local";
  if (id === "local") return null;
  return (settings.edit_providers || []).find((choice) => choice.id === id) || { id, name: id, company: "" };
}

function editGroup(settings) {
  const choices = settings.edit_providers;
  if (!Array.isArray(choices)) return null; // an older service
  const current = S.editPending || settings.edit_provider || "local";
  const options = choices
    .map((choice) => {
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${choice.installed === false ? " (not installed)" : ""}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    settingRow("edit_provider", "Edit text with", "The model behind every rewrite on this page, and Polished cleanup", `<select class="pop" data-input="edit-provider" aria-label="Edit text with">${options}</select>`, {
      more: "It does four things. Command Mode: select text in any app, press its key and say what to do with it; you choose the key under Keys. Transforms: the same, for an instruction you saved. Rewrite by app: what you dictate into an app is reworded first. Polished: a cleanup level. Ollama and LM Studio are free apps that run a model on your own computer.",
    }),
  ];
  const pending = S.editPending && choices.find((choice) => choice.id === S.editPending);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="edit-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="edit-provider-cancel">Cancel</button></span></div>`,
    );
  } else {
    const chosen = choices.find((choice) => choice.id === settings.edit_provider && choice.consent);
    if (chosen) rows.push(`<div class="fr"><span><span class="s">${sendingOff(settings, chosen.name) || esc(chosen.consent)}</span></span></div>`, ...optionRows(settings.options || {}, ["edit_provider_model"]));
    rows.push(...switchRows(settings.switches || {}, "editing"));
  }
  const note =
    (settings.edit_provider || "local") === "local"
      ? `The text never leaves ${where()}. ${choices.length > 1 ? "Claude Code or Codex can edit instead, on the plan you already pay for: they send the text to Anthropic or OpenAI, and take a few seconds each time." : "Claude Code or Codex, once installed, can edit instead."}`
      : settings.switches?.never_send
        ? `For edits, choose a model on ${where()}, or turn that switch off.`
        : "Each edit takes a few seconds. The pill shows it working; press Cancel on it to stop.";
  return ["", rows, note];
}

async function chooseEditProvider(value) {
  // Anything but this computer sends text away: nothing changes until the user confirms.
  if (value !== "local") {
    S.editPending = value;
    updatePage();
    return;
  }
  await saveEditProvider(value);
}

async function saveEditProvider(value) {
  S.editPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "edit_provider", value });
    S.settings = response.settings || S.settings;
    cannot(SENDING);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* Transforms: an instruction by name, with an optional shortcut. A tap with text selected
   rewrites it; held, Talkies listens, then rewrites what you said. */
function savedTransform(name) {
  const key = String(name || "").toLowerCase();
  return key ? (S.settings?.named_transforms || []).find((t) => t.name.toLowerCase() === key) : undefined;
}

function transformsGroup(settings) {
  const saved = settings.named_transforms;
  if (!Array.isArray(saved)) return null; // an older service
  const t = S.tx;
  const editing = t.editing.toLowerCase();
  const rows = saved
    .filter((x) => x.name.toLowerCase() !== editing)
    .map(
      (x) =>
        `<div class="fr" data-row="transform-${esc(x.name)}"><span><b>${esc(x.name)}</b><span class="s">${esc(x.instruction)}</span></span><span class="acts" style="margin:0">${x.key ? `<span class="keys">${caps(x.key)}</span>` : ""}<button type="button" class="btn" data-action="tx-edit" data-name="${esc(x.name)}" aria-label="Edit ${esc(x.name)}">Edit</button><button type="button" class="icon-btn" data-action="tx-remove" data-name="${esc(x.name)}" aria-label="Remove ${esc(x.name)}" title="Remove">${svg("x")}</button></span></div>`,
    );
  rows.push(`<form class="addform xform txform" data-row="transform_new" data-form="tx">
      <label>Name<input class="field" name="name" data-input="tx-name" maxlength="40" required placeholder="Translate to Spanish" value="${esc(t.name)}" autocomplete="off"></label>
      <label>Shortcut (optional)<span class="keyrow"><input class="field" name="key" data-input="tx-key" value="${esc(t.key)}" placeholder="Control+Alt+S" autocomplete="off" spellcheck="false" aria-label="Shortcut"><button type="button" class="btn" data-action="tx-capture">Detect keys…</button></span></label>
      <label class="wide">Instruction<textarea class="field" name="instruction" data-input="tx-text" maxlength="500" required rows="2" placeholder="Translate this into Spanish" spellcheck="true">${esc(t.text)}</textarea></label>
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${t.editing ? "Save" : "Add"}</button>${t.editing ? '<button type="button" class="btn" data-action="tx-cancel">Cancel</button>' : ""}</span>
    </form><p class="form-state" data-region="tx-state" role="status">${esc(S.txState)}</p>`);
  const keys = mac()
    ? "Talkies keeps a shortcut’s keys from the app in front."
    : "On Linux the app in front also sees a shortcut’s keys: choose one it doesn’t use, such as Ctrl+Alt and a letter. Shortcuts work on X11.";
  const note = `Select text in any app and press a transform’s shortcut to rewrite it, or hold the shortcut and speak to dictate, then rewrite. ${keys} Transforms are also in the ${mac() ? "menu bar" : "top-bar menu"}, and <code>talkies transform NAME</code> runs one.`;
  return ["Transforms", rows, note, true];
}

async function saveTransform(name, instruction, key) {
  const previous = S.tx.editing;
  const was = savedTransform(previous || name);
  try {
    const body = instruction === null ? { name, instruction } : { name, instruction, key, previous, adding: !previous };
    const response = await sendJson("/api/named-transforms", "POST", body);
    S.settings = response.settings || S.settings;
    S.tx = { name: "", text: "", key: "", editing: "" };
    S.txState = "";
    const keep = (one, from) => ({ name: one.name, instruction: one.instruction, key: one.key || "", previous: from, adding: !from });
    const back = instruction === null ? keep(was, "") : previous ? keep(was, name) : { name, instruction: null };
    didSend(instruction === null ? `Removed ${name}` : previous ? `Saved ${name}` : `Added ${name}`, instruction === null ? `${name} is back` : previous ? `${was.name} is as it was` : `Removed ${name}`, "/api/named-transforms", back, body, takeSettings);
  } catch (error) {
    S.txState = error.message;
    if (instruction === null) showToast(error.message, "error");
  }
  updatePage();
}

// The keys pressed next, as a binding, or why there are none.
async function capturedKeys() {
  try {
    const response = await sendJson("/api/hotkey/capture", "POST", {});
    let capture = response.capture || response;
    for (let i = 0; i < 30 && !capture.binding && !["timeout", "error"].includes(capture.state) && !capture.error; i += 1) {
      await sleep(700);
      capture = (await getJson("/api/hotkey/capture")).capture || {};
    }
    return capture.binding ? { binding: capture.binding, error: "" } : { binding: "", error: capture.error || "No key press detected. Try again." };
  } catch (error) {
    return { binding: "", error: `Can’t detect keys: ${error.message}` };
  }
}

/* A shortcut that is a setting with a row of its own: Read aloud's, Command Mode's. */
function ownKeyButtons(name, key) {
  const button = (words, more = "") => `<button type="button" class="btn" data-own-key="${name}"${more}>${words}</button>`;
  return key ? `<span class="keys">${caps(key)}</span>${button("Change…")}${button("Turn off", " data-off")}` : button("Choose a key…");
}

// Its row has other buttons after it, and the keyboard is on the first of them: not on nothing, as
// a button is disabled while it listens, nor on the next row's, where the one pressed was the last.
async function ownKeyPressed(button) {
  const { ownKey: name, off } = button.dataset;
  const pressed = document.activeElement === button;
  if (off === undefined) await chooseOwnKey(button);
  else await setValue(name, "");
  if (off === undefined ? document.activeElement === document.body : pressed) nodes.page.querySelector(`[data-own-key="${name}"]`)?.focus({ preventScroll: true });
}

async function chooseOwnKey(button) {
  const name = button.dataset.ownKey;
  button.disabled = true;
  button.textContent = "Press the keys…";
  const { binding, error } = await capturedKeys();
  if (binding) await setValue(name, binding);
  else {
    showToast(error, "error");
    updatePage();
  }
}

document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-own-key]");
  if (button) ownKeyPressed(button);
});

function commandKeyRow(options) {
  const key = options.command_key;
  if (key === undefined) return []; // an older service has no key for it
  const [title, detail, , more] = OPTIONS.command_key;
  // Free on a Mac and in GNOME; in a terminal on Linux, which gets the keys too, it does no harm.
  const off = key ? "" : `. Off until you choose one; ${mac() ? "⌃⌘E" : "Ctrl+Super+E"} is free`;
  const here = mac() ? " Esc cancels while it listens." : " On Wayland, Talkies hears keys only once you are in the input group; until then, give the command talkies command a shortcut in GNOME’s keyboard settings.";
  return [settingRow("command_key", title, detail + off, `<span class="acts">${ownKeyButtons("command_key", key)}</span>`, { more: more + here })];
}

async function captureTransformKey(button) {
  button.disabled = true;
  S.txState = "Press the shortcut you want to use";
  paintTxState();
  const { binding, error } = await capturedKeys();
  S.txState = error;
  if (binding) {
    S.tx.key = binding;
    S.txState = `Detected ${describeBinding(binding)}. ${S.tx.editing ? "Save" : "Add"} to use it.`;
    const input = nodes.page.querySelector('[data-input="tx-key"]');
    if (input) input.value = binding;
  }
  button.disabled = false;
  paintTxState();
}

function paintTxState() {
  const state = region("tx-state");
  if (state) state.textContent = S.txState;
}

/* Style by app: one for each kind of app, then the apps that have their own. */
function styleGroup(settings) {
  const styles = settings.styles || {};
  if (!Object.keys(styles).length) return null;
  const choices = (chosen) => STYLE_CHOICES.map(([value, name]) => `<option value="${value}"${chosen === value ? " selected" : ""}>${name}</option>`).join("");
  const kinds = STYLE_KINDS.map(([kind]) => kind);
  const rows = STYLE_KINDS.map(
    ([kind, label, detail]) =>
      `<div class="fr" data-row="style-${kind}"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><select class="pop" data-input="style" data-kind="${kind}" aria-label="Style in ${esc(label)}">${choices(styles[kind])}</select></div>`,
  );
  const own = Object.keys(styles).filter((name) => !kinds.includes(name));
  rows.push(
    ...own.map(
      (app) =>
        `<div class="fr own-style" data-row="style-${esc(app)}"><span><b>${esc(app)}</b><span class="s">This app’s own style</span></span><span class="acts"><select class="pop" data-input="style" data-app="${esc(app)}" aria-label="Style in ${esc(app)}">${choices(styles[app])}</select><button type="button" class="icon-btn" data-action="style-remove" data-app="${esc(app)}" aria-label="Remove ${esc(app)}’s own style" title="Remove">${svg("x")}</button></span></div>`,
    ),
  );
  const taken = new Set(own.map((app) => app.toLowerCase()));
  const apps = (settings.apps || []).filter((app) => !taken.has(app.toLowerCase()));
  if (apps.length) {
    const chosen = apps.includes(S.ownStyle.app) ? S.ownStyle.app : apps[0];
    const options = apps.map((app) => `<option value="${esc(app)}"${app === chosen ? " selected" : ""}>${esc(app)}</option>`).join("");
    rows.push(`<form class="addform styleform" data-row="style-new" data-form="style">
      <label>For dictations into<select class="pop" name="app" data-input="style-app">${options}</select></label>
      <label>Style<select class="pop" name="style" data-input="style-new">${choices(S.ownStyle.style)}</select></label>
      <button type="submit" class="btn pri">Add</button>
    </form>`);
  }
  return ["Style by app", rows, "", true];
}

async function setStyle(select) {
  if (select.dataset.app) {
    await saveAppStyle(select.dataset.app, select.value, `${select.dataset.app}’s style is changed`);
    return;
  }
  const was = S.settings?.styles?.[select.dataset.kind];
  try {
    const response = await sendJson("/api/styles", "POST", { category: select.dataset.kind, style: select.value });
    S.settings = response.settings || S.settings;
    const kind = STYLE_KINDS.find(([key]) => key === select.dataset.kind)?.[1];
    didSend(`Style in ${kind} is changed`, `Style in ${kind} is as it was`, "/api/styles", { category: select.dataset.kind, style: was }, { category: select.dataset.kind, style: select.value }, takeSettings);
  } catch (error) {
    showToast(error.message, "error");
  }
}

// style null: the app reads like the others of its kind again.
async function saveAppStyle(app, style, said) {
  const was = S.settings?.styles?.[app] ?? null;
  try {
    const response = await sendJson("/api/styles", "POST", { app, style });
    S.settings = response.settings || S.settings;
    S.ownStyle = { app: "", style: "" };
    didSend(said, was === null ? `${app} reads like other apps of its kind` : `${app}’s style is as it was`, "/api/styles", { app, style: was }, { app, style }, takeSettings);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}
