"use strict";

/* Modes (modes.py): ways to dictate, by name. Three come ready, and each card shows what its
   mode does to one sentence, cleaned by the service with the code that cleans a dictation. What
   a mode is and which applies are the service's to say: this page shows and changes them. */

const MODE_ABOUT = {
  Everyday: `The cleanup, styles and rewrites chosen in ${pageLabel("settings")}`,
  Exact: "For when every word counts: only “um” and “uh” are left out, code said aloud is written as code, and nothing is restyled or rewritten",
  Polished: "Standard cleanup, then a model smooths it",
};
const MODE_LEVELS = [
  ["settings", `As in ${pageLabel("settings")}`],
  ["exact", "Exact"],
  ["none", "None"],
  ["light", "Light"],
  ["standard", "Standard"],
  ["polished", "Polished"],
];
const MODE_KINDS = {
  messages: "Messages and chat apps",
  email: "Email apps",
  code: "Terminals, code editors and coding agents",
};
// Four of a mode's switches aren't switches in Settings: two are lists there, project names are
// allowed a folder at a time in Dictionary, and one is Exact's.
const MODE_SWITCH_LABELS = { snippets: "Writes your snippets", styles: "Follows Style by app", project_names: "Spells names as the project in front does", hesitations: "Leaves out “um” and “uh”" };
// In a mode with Exact's cleanup, which has that switch, this one is about the other fillers.
const EXACT_SWITCH_LABELS = { remove_fillers: "Leaves out “er” and “hmm” too" };

async function loadModes() {
  try {
    const view = await getJson("/api/modes");
    S.modes = Array.isArray(view.modes) ? view : null;
    S.modePreview = null;
  } catch {
    S.modes = null; // an older service has no modes
  }
}

function modesPage() {
  const view = S.modes;
  if (!view) return `<p class="empty">${S.offline ? "Talkies isn’t running." : "Loading…"}</p>`;
  const defaults = view.modes.map((m) => `<option value="${esc(m.name)}"${m.name === view.default ? " selected" : ""}>${esc(m.name)}</option>`).join("");
  const [label, detail] = OPTIONS.default_mode;
  return `<div class="modes">
    <div class="head"><p class="lead">A mode is how your words are written: tidied, word for word, or polished. One is enough for most people, and Everyday is it.</p><span class="acts"><button type="button" class="btn pri" data-action="mode-new">New mode</button></span></div>
    <div class="grp" style="margin-top:16px">
      <div class="fr"><span><b>${esc(label)}</b><span class="s">${esc(detail)}</span></span><select class="pop" data-input="mode-default" aria-label="${esc(label)}">${defaults}</select></div>
    </div>
    ${modeExactSuggestion(view)}
    ${modeDictionaryEditor(view)}
    <div class="grp mode"><div class="fr wide">
      <span><b>Try your words</b><span class="s" id="mode-try-note">Compare local cleanup across saved modes. Model rewrites are skipped, along with speech recognition, app and website styles, and project context.</span></span>
      <textarea class="field" data-input="mode-example" aria-label="Sample words" aria-describedby="mode-try-note" maxlength="1000" rows="2" spellcheck="false" autocorrect="off" autocomplete="off">${esc(S.modeExample ?? view.example)}</textarea>
      <span class="acts"><button type="button" class="btn" data-action="mode-try">Try sample</button><button type="button" class="btn" data-action="mode-sample-reset">Reset sample</button></span>
    </div></div>
    <div class="sh"><h2>Your modes</h2></div>
    <div class="cols-2 mode-cards">${view.modes.map((mode) => modeCard(mode, view)).join("")}</div>
    <details class="more-on"><summary>Which mode is used, and other ways to choose one</summary>
    <p class="note">${esc(view.order)} ${modeKeysNote()}</p>
    <p class="note">A mode can have cue words too: a short list to speak through. ${esc(view.with_a_transform)}</p>
    <p class="note">In a terminal, <code>talkies mode</code> lists these and <code>talkies mode Exact</code> picks one for the next dictation${commandFirst()}.</p></details></div>`;
}

// A reversible choice for writing code, kept apart from the user's default and app rules.
let exactCodeSaving = false;
let exactCodeDismissed;
const exactCodeOwner = (view) => view?.modes?.find((mode) => mode.kinds?.includes("code"));
const canOfferExactCode = (view) => Boolean(view?.modes?.some((mode) => mode.name === "Exact") && !exactCodeOwner(view));

function modeExactSuggestion(view) {
  if (view.default !== "Everyday" || !canOfferExactCode(view) || (exactCodeDismissed ??= keptChoice("exact-code-dismissed", false))) return "";
  return `<section class="grp mode exact-code" aria-labelledby="exact-code-title"><div class="fr">
    <span><b id="exact-code-title">Writing code or commands?</b><span class="s">Exact keeps more of what you say and formats spoken code. Try it in terminals, code editors and coding agents. Your app-specific modes keep priority. You can undo this choice.</span></span>
    <span class="acts"><button type="button" class="btn pri" data-action="mode-terminals"${exactCodeSaving ? " disabled" : ""}>${exactCodeSaving ? "Saving…" : "Use Exact for code"}</button><button type="button" class="link" data-action="mode-exact-dismiss"${exactCodeSaving ? " disabled" : ""}>Don’t suggest again</button></span>
  </div></section>`;
}

function dismissExactCode() {
  exactCodeDismissed = true;
  keepChoice("exact-code-dismissed", true);
  updatePage();
  tellReader("Suggestion dismissed. Exact is still available in Modes.");
}

function modeKeysNote() {
  const how = "Hold a mode’s shortcut to dictate in it, or tap it to pick the mode for your next dictation.";
  return mac() ? how : `${how} Shortcuts work on X11, where the app in front sees the keys too.`;
}

function modeCard(mode, view) {
  // Undo, dictionary changes and mode edits all replace the view. An old sample then expires.
  const preview = S.modePreview?.base === view ? S.modePreview : null;
  const after = preview?.results.get(mode.name);
  const open = S.modeOpen === mode.name;
  const next = view.next === mode.name;
  const badges = [mode.name === view.default ? "Default" : "", next ? "Next dictation" : ""].filter(Boolean);
  const said = open && !mode.built_in
    ? `<input class="field" data-input="mode-text" data-key="name" maxlength="${view.limits.name}" value="${esc(modeTyped(mode, "name"))}" aria-label="Name" autocomplete="off" spellcheck="false">${modeSaid("name")}`
    : `<b class="mode-n">${esc(mode.name)}</b>`;
  return `<section class="grp mode${open ? " open" : ""}" aria-label="${esc(mode.name)}">
    <div class="fr mode-h"><span>${said}${badges.map((b) => `<span class="mode-b">${b}</span>`).join("")}</span>
      <span class="acts">${
        mode.name === view.default && !view.next ? "" : `<button type="button" class="btn" data-action="mode-next" data-name="${esc(next ? "" : mode.name)}">${next ? "Don’t use next" : "Use next"}</button>`
      }<button type="button" class="btn" data-action="mode-open" data-name="${esc(mode.name)}" aria-expanded="${open}">${open ? "Done" : "Change"}</button></span><span class="s">${esc(modeAbout(mode))}</span></div>
    ${mode.trouble ? `<p class="mode-t" role="status">${esc(mode.trouble)}</p>` : ""}
    <dl class="mode-ex"><div><dt>You say</dt><dd>${esc(after == null ? view.example : preview.example)}</dd></div><div><dt>It writes</dt><dd>${esc(after ?? mode.after)}${modeModelNote(mode)}</dd></div></dl>
    ${open ? modeRows(mode, view) : modeWhere(mode)}
  </section>`;
}

function modeAbout(mode) {
  if (MODE_ABOUT[mode.name] && mode.built_in) return MODE_ABOUT[mode.name];
  const level = MODE_LEVELS.find(([value]) => value === mode.level)?.[1] || "";
  const how = mode.level === "settings" ? `The cleanup in ${pageLabel("settings")}` : `${mode.level === "none" ? "No" : level} cleanup`;
  return [how, mode.instruction ? `then “${modeBrief(mode.instruction)}”` : "", mode.language_name ? `in ${mode.language_name}` : "", mode.cues?.length ? `with cues for ${listed(mode.cues)}` : ""].filter(Boolean).join(", ");
}

// A long instruction by how it starts: all of it is in the card, once open.
function modeBrief(text) {
  const line = text.split("\n", 1)[0];
  if (line === text && line.length <= 80) return text;
  return `${(line.length > 80 ? line.slice(0, 80).replace(/\s+\S*$/, "") : line).replace(/[.,:;]+$/, "")}…`;
}

// Tall enough to read a long one, short enough to keep the card on the screen.
function modeRewriteRow(mode) {
  const typed = modeTyped(mode, "instruction");
  const rows = Math.min(14, Math.max(2, typed.split("\n").reduce((n, line) => n + Math.ceil((line.length + 1) / 80), 0)));
  const settings = S.settings || {};
  const seconds = Number(settings.options?.transform_timeout_seconds ?? settings.transform_timeout) || 4;
  const long = editor(settings) ? "" : ` Keep it short: a model on ${where()} may miss rules in a long one, and has ${fmt(seconds)} ${plural(seconds, "second")}.`;
  // Said for every model: the check on an edit takes what is in the instruction for the user's own.
  const examples = " Leave out examples with real names or numbers, which can end up in your text.";
  // No maxlength: the browser would cut a pasted instruction without a word.
  return `<div class="fr wide"><span><b>Rewrite</b><span class="s">What a model should do with the words. Empty for none.${long}${examples}</span>${modeSaid("instruction")}</span><textarea class="field" data-input="mode-text" data-key="instruction" rows="${rows}" placeholder="Turn this into a short, friendly email" aria-label="Rewrite" spellcheck="true">${esc(typed)}</textarea></div>`;
}

// An edit is checked against what was said; an answer or a reply has nothing to be checked
// against. Talkies guesses which from the instruction, and the user's choice comes first.
const MODE_WRITES = {
  edit: ["Edits what I say", "Checked against your words: if it seems to lose or change something, yours are pasted instead"],
  new: ["Writes something new", "For answers and replies. Only a refusal is caught, so read it before you send it"],
};
function modeWritesRow(mode) {
  // Nothing to say without a rewrite in use, or with every check turned off in Settings.
  if (mode.model !== "rewrite" || !mode.guess || S.settings?.switches?.check_edits === false) return "";
  const now = mode.writes || mode.guess;
  const options = Object.entries(MODE_WRITES).map(([value, [label]]) => `<option value="${value}"${value === now ? " selected" : ""}>${label}</option>`).join("");
  const whose = mode.writes
    ? `Chosen by you. <button type="button" class="link" data-action="mode-guess" data-name="${esc(mode.name)}">Guess again</button>`
    : "Guessed from your instruction.";
  return `<div class="fr"><span><b>What the model does</b><span class="s">${MODE_WRITES[now][1]}. ${whose}</span></span><select class="pop" data-input="mode-field" data-key="writes" aria-label="What the model does">${options}</select></div>`;
}

// The example is what the cleanup makes of it; a model's part can't be shown without asking it.
function modeModelNote(mode) {
  if (!mode.model) return "";
  const cloud = editor(S.settings || {});
  // Known only of the models on this computer, which editing and asking share.
  if (!cloud && nobodyAnswers() && (S.settings?.notes_provider || "local") === "local") {
    const what = mode.model === "rewrite" ? "The rewrite" : "The smoothing";
    return `<span class="s need-m">${what} needs a model, and none is running on ${where()}. Until then your words go in as above. <button type="button" class="link" data-action="answerers-open" data-focus="answerers-open">Set it up</button></span>`;
  }
  const who = cloud ? `${cloud.name}, which sends your words to ${cloud.company || "its maker"},` : `a model on ${where()}, if one is running,`;
  return `<span class="s">Then ${esc(who)} ${mode.model === "rewrite" ? "rewrites it" : "smooths it"}: that part isn’t shown here.</span>`;
}

function modePlaces(mode) {
  const kinds = mode.kinds.map((kind) => MODE_KINDS[kind] || kind);
  return [...kinds.map((kind) => kind.charAt(0).toLowerCase() + kind.slice(1)), ...mode.apps, ...(mode.sites || [])];
}

function modeWhere(mode) {
  const places = modePlaces(mode);
  const now = places.length ? `Used in ${listed(places)}` : mode.name === S.modes?.default ? "Used when no other mode is" : mode.key ? "Used when you hold its shortcut" : "Used when you pick it";
  if (mode.name === "Exact" && canOfferExactCode(S.modes) && !modeExactSuggestion(S.modes)) {
    return `<div class="fr"><span><span class="s">${esc(now)}</span></span><span class="acts">${mode.key ? `<span class="keys">${caps(mode.key)}</span>` : ""}<button type="button" class="btn" data-action="mode-terminals"${exactCodeSaving ? " disabled" : ""}>${exactCodeSaving ? "Saving…" : "Use in terminals and code editors"}</button></span></div>`;
  }
  return `<div class="fr"><span><span class="s">${esc(now)}</span></span>${mode.key ? `<span class="keys">${caps(mode.key)}</span>` : "<span></span>"}</div>`;
}

function listed(words) {
  return words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

const modeSaved = (mode, key) => (Array.isArray(mode[key]) ? mode[key].join(", ") : mode[key] || "");
const modeTyped = (mode, key) => (S.modeOpen === mode.name && key in S.modeDraft ? S.modeDraft[key] : modeSaved(mode, key));

function modeRows(mode, view) {
  const name = esc(mode.name);
  const chip = (field, value, label) =>
    `<span class="mode-c">${esc(label)}<button type="button" class="icon-btn" data-action="mode-app-remove" data-name="${name}" data-field="${field}" data-value="${esc(value)}" aria-label="Stop using ${name} in ${esc(label)}" title="Remove">${svg("x")}</button></span>`;
  const chips = [...mode.kinds.map((kind) => chip("kinds", kind, MODE_KINDS[kind] || kind)), ...mode.apps.map((app) => chip("apps", app, app))];
  const has = new Set(mode.apps.map((app) => app.toLowerCase()));
  const kinds = view.kinds.filter((kind) => !mode.kinds.includes(kind)).map((kind) => `<option value="kinds:${kind}">${esc(MODE_KINDS[kind] || kind)}</option>`);
  const apps = (S.settings?.apps || []).filter((app) => !has.has(app.toLowerCase())).map((app) => `<option value="apps:${esc(app)}">${esc(app)}</option>`);
  const rows = [
    `<div class="fr"><span><b>Used in</b><span class="s">${esc(modeTaken(mode))}</span>${chips.length ? `<span class="mode-cs">${chips.join("")}</span>` : ""}</span><select class="pop" data-input="mode-app" aria-label="Use ${name} in an app"><option value="">Add an app…</option>${kinds.length ? `<optgroup label="Kinds of app">${kinds.join("")}</optgroup>` : ""}${apps.length ? `<optgroup label="Apps you dictate into">${apps.join("")}</optgroup>` : ""}</select></div>`,
    `<div class="fr"><span><b>Websites</b><span class="s">Exact hostnames, separated by commas. Adding one lets Talkies read the browser’s address locally at the start of a dictation. Mac browsers that expose their document address are supported; otherwise the app’s mode applies. Addresses aren’t saved.</span>${modeSaid("sites")}</span><input class="field" data-input="mode-text" data-key="sites" value="${esc(modeTyped(mode, "sites"))}" placeholder="mail.google.com, github.com" aria-label="Websites" autocomplete="off" spellcheck="false"></div>`,
    `<div class="fr"><span><b>Shortcut</b><span class="s">Hold to dictate in this mode; tap to use it next</span>${modeSaid("key")}</span><span class="keyrow"><input class="field" data-input="mode-text" data-key="key" value="${esc(modeTyped(mode, "key"))}" placeholder="Control+Alt+E" aria-label="Shortcut" autocomplete="off" spellcheck="false"><button type="button" class="btn" data-action="mode-capture">Detect keys…</button></span></div>`,
  ];
  rows.push(modeDictionaryRows(mode, view));
  if (!mode.built_in) rows.push(...modeOwnRows(mode, view));
  rows.push(
    `<div class="fr"><span><span class="s">${mode.built_in ? "Copy it to change how it cleans, give it a rewrite of its own or a language." : ""}</span></span><span class="acts"><button type="button" class="btn" data-action="mode-copy" data-name="${name}">Copy</button>${mode.built_in ? "" : `<button type="button" class="btn del" data-action="mode-remove" data-name="${name}">Remove</button>`}</span></div>`,
  );
  return `${rows.join("")}<p class="form-state" data-region="mode-state" role="status">${S.modeWrong ? "" : esc(S.modeState)}</p>`;
}

// Under a field that is typed in: why the service refused what is in it.
const modeSaid = (key) => `<span class="s err" data-region="mode-said-${key}" role="alert">${S.modeWrong === key ? esc(S.modeState) : ""}</span>`;

// An app belongs to one mode, and a mode with no use for an app's own rewrite says so.
function modeTaken(mode) {
  const unused = (S.settings?.transforms || []).map((t) => t.app).filter((app) => mode.apps.some((a) => a.toLowerCase() === app.toLowerCase()) && !mode.rewrites.some((a) => a.toLowerCase() === app.toLowerCase()));
  if (unused.length) return `Dictations into ${listed(unused)} aren’t rewritten in this mode, though Rewrite by app has an instruction`;
  return "By itself, when one of these is in front. An app has one mode";
}

function modeOwnRows(mode, view) {
  const levels = MODE_LEVELS.map(([value, label]) => `<option value="${value}"${value === mode.level ? " selected" : ""}>${label}</option>`).join("");
  const settings = S.settings?.switches || {};
  const order = (key) => SWITCHES.findIndex((spec) => spec[0] === key) + 1 || SWITCHES.length + 1; // as in Settings
  const switches = Object.keys(mode.switches)
    .sort((a, b) => order(a) - order(b))
    // Reading the window is off in Settings: a mode can't turn it on.
    .filter((key) => key !== "look_over") // where the words go, not how they are cleaned: a row of its own
    .filter((key) => key !== "context_awareness" || settings.context_awareness !== false)
    .filter((key) => key !== "hesitations" || mode.level === "exact")
    // A file is mentioned by the project's names: without them the switch would do nothing.
    .filter((key) => key !== "file_mentions" || mode.switches.project_names)
    .map((key) => {
      const label = (mode.level === "exact" && EXACT_SWITCH_LABELS[key]) || MODE_SWITCH_LABELS[key] || SWITCHES.find((spec) => spec[0] === key)?.[1] || key;
      const changed = mode.switches[key] !== mode.base[key];
      return `<div class="fr"><span><b>${esc(label)}</b>${changed ? '<span class="s">Changed for this mode</span>' : ""}</span><button type="button" class="sw" role="switch" aria-checked="${Boolean(mode.switches[key])}" data-action="mode-switch" data-name="${esc(mode.name)}" data-key="${key}" aria-label="${esc(label)}"><span></span></button></div>`;
    });
  const rows = [
    `<div class="fr"><span><b>Cleanup</b><span class="s">Another level starts again from its own switches</span></span><select class="pop" data-input="mode-field" data-key="level" aria-label="Cleanup">${levels}</select></div>`,
    `<details class="mode-sw"${S.modeSwitches ? " open" : ""}><summary data-action="mode-switches">What it cleans up</summary>${switches.join("")}</details>`,
    modeRewriteRow(mode),
    modeWritesRow(mode),
    `<div class="fr"><span><b>Speech model</b><span class="s">Use either model chosen in ${pageLabel("settings")}. If the meeting model is unavailable, dictation’s model takes over.</span></span><select class="pop" data-input="mode-field" data-key="speech_source" aria-label="Speech model"><option value="">Dictation</option><option value="meeting"${mode.speech_source === "meeting" ? " selected" : ""}>Meetings</option></select></div>`,
    `<div class="fr"><span><b>Local writing model</b><span class="s">Optional model name for local rewrites only. Your choice of where to send text stays the same.</span>${modeSaid("local_model")}</span><input class="field" data-input="mode-text" data-key="local_model" value="${esc(modeTyped(mode, "local_model"))}" aria-label="Local writing model" maxlength="160" placeholder="As in ${pageLabel("settings")}" autocomplete="off" spellcheck="false"></div>`,
    modeCuesRow(mode, view),
    modeLookRow(mode),
  ];
  const useMeeting = mode.speech_source === "meeting" && view.meeting_languages;
  const available = useMeeting ? view.meeting_languages : view.languages;
  if (available.length) {
    const options = available.map((l) => `<option value="${esc(l.code)}"${l.code === mode.language ? " selected" : ""}>${esc(l.name)}</option>`).join("");
    rows.push(`<div class="fr"><span><b>Language</b></span><select class="pop" data-input="mode-field" data-key="language" aria-label="Language"><option value="">As in ${pageLabel("settings")}</option>${options}</select></div>`);
  } else if (mode.language) {
    rows.push(`<div class="fr"><span><b>Language</b><span class="s">${esc(useMeeting ? view.meeting_language_note : view.language_note)}</span></span><span class="v">${esc(mode.language_name)}</span></div>`);
  }
  return rows;
}

// For thinking out loud: a long one is looked over in blocks before any of it is pasted (look.js).
function modeLookRow(mode) {
  const on = mode.switches.look_over;
  if (on === undefined) return ""; // an older service
  return `<div class="fr"><span><b>Look it over before it’s pasted</b><span class="s">Hands-free, from a minute on</span></span><button type="button" class="sw" role="switch" aria-checked="${Boolean(on)}" data-action="mode-switch" data-name="${esc(mode.name)}" data-key="look_over" aria-label="Look it over before it’s pasted"><span></span></button></div>`;
}

// Cue words (cues.py): a short list to speak through, one at a time on the pill.
function modeCuesRow(mode, view) {
  if (!view.cue_lists) return ""; // an older service
  const now = modeSaved(mode, "cues");
  const lists = view.cue_lists.map((list) => {
    const words = list.cues.join(", ");
    return `<option value="${esc(words)}"${words === now ? " selected" : ""}>${esc(list.name)}</option>`;
  });
  const own = now && !view.cue_lists.some((list) => list.cues.join(", ") === now);
  const how = mac() ? "⇥ goes on, as does “next” said after a pause, and ⇧⇥ goes back" : "Say “next” after a pause to go on";
  return `<div class="fr wide"><span><b>Cue words</b><span class="s">Hands-free, the pill shows them one at a time, and what you say is pasted under each. ${how}. Any you skip are left out.</span>${modeSaid("cues")}</span>
    <span class="mode-cues"><input class="field" data-input="mode-text" data-key="cues" value="${esc(modeTyped(mode, "cues"))}" placeholder="Goal, What I see, Done when" aria-label="Cue words, between commas" autocomplete="off" spellcheck="true"><select class="pop" data-input="mode-field" data-key="cues" aria-label="A list of cue words"><option value=""${now ? "" : " selected"}>None</option>${own ? `<option value="${esc(now)}" selected>Your own</option>` : ""}${lists.join("")}</select></span></div>`;
}

const findMode = (name) => (S.modes?.modes || []).find((mode) => mode.name === name);

function openMode(name) {
  S.modeOpen = S.modeOpen === name ? "" : name;
  S.modeDraft = {};
  S.modeState = "";
  S.modeSwitches = false;
  updatePage();
}

// From another page: the mode, open to be changed.
function showMode(name) {
  S.modeOpen = "";
  openMode(name);
  go("modes");
}

// One change to one mode, saved at once; the page shows what the service then says, a refusal
// under the field it is about (``field``).
async function changeMode(body, done = "", field = "") {
  const before = S.modes;
  try {
    S.modes = await sendJson("/api/modes", "POST", body);
    S.modePreview = null;
    const made = !before?.modes?.some((mode) => mode.name === (body.previous || body.name));
    const undone = body.fields === null ? `${body.name} is back` : made ? `Removed ${body.name}` : `${body.previous || body.name} is as it was`;
    didModes(before, { said: done || `Changed ${body.name}`, undone, was: body.previous, name: body.name });
    sayInMode("");
    if (body.previous && S.modeOpen === body.previous) S.modeOpen = body.name; // renamed, and still open
    if (body.fields) for (const key of Object.keys(body.fields)) delete S.modeDraft[key];
    updatePage();
    return true;
  } catch (error) {
    if (S.modeOpen && S.page === "modes") sayInMode(error.message, field);
    else showToast(error.message, "error");
    updatePage();
    return false;
  }
}

async function setModeText(key, value) {
  const mode = findMode(S.modeOpen);
  if (!mode || value === modeSaved(mode, key)) {
    delete S.modeDraft[key];
    if (S.modeWrong === key) sayInMode("");
    return;
  }
  if (key === "sites") {
    const typed = value.split(",").map((site) => site.trim()).filter(Boolean);
    const hosts = typed.map(siteTyped);
    const cut = hosts.some((host, i) => host !== typed[i]);
    await changeMode({ name: mode.name, fields: { sites: hosts } }, cut ? "Saved for the whole website, whatever comes after its name" : "", key);
    return;
  }
  if (key !== "name") {
    await changeMode({ name: mode.name, fields: { [key]: value } }, key === "instruction" ? "Saved" : "", key);
    return;
  }
  if (!(await changeMode({ name: compact(value), previous: mode.name, fields: {} }, "", key))) return;
  delete S.modeDraft.name;
  updatePage();
}

// What is being typed in a mode, saved by ⌘Return, and when the window is closed over it.
function keepModeText() {
  const field = document.activeElement;
  if (S.page === "modes" && field?.dataset?.input === "mode-text") setModeText(field.dataset.key, field.value.trim());
}
document.addEventListener("visibilitychange", () => document.visibilityState === "hidden" && keepModeText());
window.addEventListener("pagehide", keepModeText);

// A mode of one's own, open, with its name to be typed over.
async function newMode() {
  const taken = new Set((S.modes?.modes || []).map((mode) => mode.name.toLowerCase()));
  let name = "New mode";
  for (let n = 2; taken.has(name.toLowerCase()); n += 1) name = `New mode ${n}`;
  if (await changeMode({ name, fields: { level: "settings" }, adding: true })) nameMode(name);
}

function nameMode(name) {
  S.modeOpen = "";
  openMode(name);
  const field = nodes.page.querySelector('[data-input="mode-text"][data-key="name"]');
  field?.scrollIntoView?.({ block: "center" });
  field?.focus();
  field?.select?.();
}

async function copyMode(name) {
  const mode = findMode(name);
  if (!mode) return;
  const taken = new Set(S.modes.modes.map((m) => m.name.toLowerCase()));
  const base = name.slice(0, S.modes.limits.name - 8).trim();
  let copy = `${base} copy`;
  for (let n = 2; taken.has(copy.toLowerCase()); n += 1) copy = `${base} copy ${n}`;
  // How it cleans, not where it applies: an app and a shortcut belong to one mode.
  const fields = { dictionaries: mode.dictionaries || [], personal_dictionary: mode.personal_dictionary !== false, level: mode.level, instruction: mode.instruction, language: mode.language, writes: mode.writes || null, cues: mode.cues || [], ...mode.own };
  if (mode.local_model) fields.local_model = mode.local_model;
  if (mode.speech_source) fields.speech_source = mode.speech_source;
  if (await changeMode({ name: copy, fields, adding: true }, `Made ${copy}`)) nameMode(copy);
}

async function removeMode(name) {
  if (await changeMode({ name, fields: null }, `Removed ${name}`)) S.modeOpen = "";
}

async function moveModeApp(field, value, add) {
  const mode = findMode(S.modeOpen);
  if (!mode || !value) return;
  const now = add ? [...mode[field], value] : mode[field].filter((entry) => entry !== value);
  await changeMode({ name: mode.name, fields: { [field]: now } });
}

async function useExactInTerminals() {
  if (exactCodeSaving) return;
  exactCodeSaving = true;
  updatePage();
  try {
    // Another window may have set a rule since this suggestion was shown.
    const view = await getJson("/api/modes");
    if (!Array.isArray(view.modes)) throw new Error("Couldn’t check your modes. Try again.");
    if (view.kind_changes !== true) throw new Error("Restart Talkies before changing the code rule.");
    S.modes = view;
    S.modePreview = null;
    const owner = exactCodeOwner(view);
    if (owner) {
      showToast(owner.name === "Exact" ? "Exact is already used for code" : `${owner.name} is already used for code. Change its app rules in Modes.`);
      return;
    }
    const exact = findMode("Exact");
    if (!exact) throw new Error("Exact is unavailable. Try loading Modes again.");
    const put = (action) => async () => {
      S.modes = await sendJson("/api/modes", "POST", { name: "Exact", [action]: "code" });
      S.modePreview = null;
    };
    await put("add_kind")();
    sayInMode("");
    did({
      said: "Terminals, code editors and coding agents use Exact",
      undone: "Removed Exact’s code app rule",
      back: put("remove_kind"),
      again: put("add_kind"),
    });
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    exactCodeSaving = false;
    updatePage();
  }
}

async function nextMode(name) {
  const was = S.modes?.next || "";
  const said = (mode) => (mode ? `${mode} for your next dictation` : "No mode picked");
  const put = (mode) => async () => {
    S.modes = await sendJson("/api/modes/next", "POST", { name: mode });
  };
  try {
    await put(name)();
    did({ said: said(name), undone: said(was), back: put(was), again: put(name) });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setDefaultMode(name) {
  await setValue("default_mode", name);
  await loadModes(); // which the page shows
  updatePage();
}

async function captureModeKey(button) {
  const mode = S.modeOpen;
  button.disabled = true;
  sayInMode("Press the shortcut you want to use");
  const { binding, error } = await capturedKeys();
  if (S.modeOpen !== mode) return;
  sayInMode(error);
  if (binding) await changeMode({ name: mode, fields: { key: binding } }, `${mode}: ${describeBinding(binding)}`);
  button.disabled = false;
  paintModeState();
  nodes.page.querySelector('[data-action="mode-capture"]')?.focus(); // where the keyboard was
}

function paintModeState() {
  const state = region("mode-state");
  if (state) state.textContent = S.modeWrong ? "" : S.modeState;
  for (const key of ["name", "key", "sites", "instruction", "local_model", "cues"]) {
    const said = region(`mode-said-${key}`);
    if (said) said.textContent = S.modeWrong === key ? S.modeState : "";
  }
}

// Said at once, also while the cursor is in a field and the page waits to be drawn again.
function sayInMode(text, field = "") {
  Object.assign(S, { modeState: text, modeWrong: text ? field : "" });
  paintModeState();
}

// An address pasted whole stands for its website. What isn't one is left for the service to refuse.
function siteTyped(typed) {
  if (!/[/:?#]/.test(typed)) return typed;
  try {
    const at = new URL(typed.includes("://") ? typed : `https://${typed}`);
    return /^https?:$/.test(at.protocol) && !at.username && !at.password ? at.hostname : typed;
  } catch {
    return typed;
  }
}

// History: the mode a dictation was made in, when it wasn't Everyday, and what chose it.
const MODE_WHY = { shortcut: "its shortcut was held", picked: "you picked it", app: "it is set for this app", site: "it is set for this website", default: "it was the default" };
function modeNote(item) {
  const mode = item.metadata?.dictation_mode;
  if (!mode?.name) return "";
  if (mode.why === "again") return `<p class="why">Transcribed again in ${esc(mode.name)}.</p>`;
  return `<p class="why">Dictated in ${esc(mode.name)}${MODE_WHY[mode.why] ? `: ${MODE_WHY[mode.why]}` : ""}.</p>`;
}

// History: a rewrite that went in unchecked because Talkies took its instruction to ask for
// something new. A wrong guess turns the check off, so it is said where it matters. A mode has a
// choice to change; a transform and Rewrite by app only have their instruction, in Settings.
function uncheckedNote(rewrite) {
  if (rewrite.guessed !== "new") return "";
  const unchecked = (what, link) => ` Not checked against your words: this ${what} writes something new. <button type="button" class="link" ${link}</button>`;
  if (rewrite.kind === "mode") return unchecked("mode", `data-action="mode-show" data-name="${esc(rewrite.name)}">Change that`);
  const group = rewrite.name ? "Transforms" : "Rewrite by app";
  return unchecked("rewrite", `data-page-link="settings" data-group="${group}">See its instruction in ${esc(pageLabel("settings"))} › ${group}`);
}


/* The lists of a client's or a project's words. What is typed in one stays in S.wordDrafts until it
   is saved or thrown away, whatever else is pressed and whichever list is looked at meanwhile. */
const wordLines = (entries) => Object.entries(entries).map(([heard, written]) => (heard === written ? heard : `${heard} = ${written}`)).join("\n");

function modeDictionaryEditor(view) {
  const lists = view.dictionaries || {};
  const names = Object.keys(lists);
  const draft = S.wordDrafts.get(S.wordSet);
  const name = draft || names.includes(S.wordSet) ? S.wordSet : ""; // gone, with nothing typed in it
  const entries = names.includes(name) ? lists[name] : {};
  const options = [...names, ...[...S.wordDrafts.keys()].filter((n) => n && !names.includes(n))].map((n) => `<option value="${esc(n)}"${n === name ? " selected" : ""}>${esc(n)}${names.includes(n) ? "" : " (removed)"}</option>`).join("");
  const users = wordSetModes(name).map((one) => one.mode);
  const use = !names.includes(name) ? "" : `<span class="s">${users.length ? `${esc(listed(users))} ${users.length > 1 ? "use" : "uses"} it` : "No mode uses it yet"}</span>`;
  return `<details class="more-on"${S.wordsOpen ? " open" : ""}><summary data-action="dictionary-open">Client and project dictionaries</summary>
    <p class="note">Keep words for each client or project in a named list, then choose lists on a mode. Your personal dictionary stays on the Dictionary page. Later lists override earlier lists and personal spellings for the same spoken words.</p>
    <div class="fr"><span><b>Dictionary</b>${use}</span><select class="pop" data-input="dictionary-choose" aria-label="Edit dictionary"><option value="">New dictionary…</option>${options}</select></div>
    <div class="fr"><span><b>Name</b>${users.length ? '<span class="s">Another name here renames it, in its modes too</span>' : ""}</span><input class="field" data-input="word-set" data-region="dictionary-name" value="${esc(draft ? draft.name : name)}" maxlength="40" aria-label="Dictionary name" autocomplete="off"></div>
    <div class="fr wide"><span><b>Words</b><span class="s">One per line. Write a word alone to teach its spelling, or “heard = written” or “heard -> written” to replace a mishearing. Emptying a list clears its words.</span></span><textarea class="field" data-input="word-set" data-region="dictionary-entries" data-was="${esc(JSON.stringify(entries))}" rows="6" aria-label="Dictionary words" spellcheck="false">${esc(draft ? draft.text : wordLines(entries))}</textarea></div>
    <span class="acts"><button type="button" class="btn" data-action="dictionary-save">Save dictionary</button><button type="button" class="btn" data-action="dictionary-discard" data-region="dictionary-discard"${draft ? "" : " hidden"}>Discard changes</button>${names.includes(name) ? '<button type="button" class="btn" data-action="dictionary-remove">Remove dictionary</button>' : ""}</span><p class="form-state" data-region="dictionary-state" role="status">${esc(S.wordState)}</p></details>`;
}

// The modes that use a list, and where it is among those of each.
function wordSetModes(name) {
  const all = (S.modes?.modes || []).map((mode) => ({ mode: mode.name, at: (mode.dictionaries || []).indexOf(name) }));
  return name ? all.filter((one) => one.at >= 0) : [];
}

// Typed in a list: kept, with the words it had on the page then, which another window may change.
function keepWordSet() {
  const [name, words] = [region("dictionary-name"), region("dictionary-entries")];
  const before = S.wordDrafts.get(S.wordSet);
  const was = before ? before.was : JSON.parse(words.dataset.was);
  if (name.value === S.wordSet && words.value === wordLines(was)) S.wordDrafts.delete(S.wordSet);
  else S.wordDrafts.set(S.wordSet, { name: name.value, text: words.value, was });
  region("dictionary-discard").hidden = !S.wordDrafts.has(S.wordSet);
}

function discardWordSet() {
  const [set, draft] = [S.wordSet, S.wordDrafts.get(S.wordSet)];
  if (!draft) return;
  const turn = (back) => () => {
    if (back) S.wordDrafts.set(set, draft);
    else S.wordDrafts.delete(set);
    Object.assign(S, { wordSet: set, wordsOpen: true, wordState: "" });
  };
  turn(false)();
  updatePage();
  did({ said: "Discarded what you typed", undone: "What you typed is back", back: turn(true), again: turn(false) });
}

function modeDictionaryRows(mode, view) {
  const selected = mode.dictionaries || [];
  const names = [...new Set([...Object.keys(view.dictionaries || {}), ...selected])];
  return `<div class="fr"><span><b>Personal dictionary</b><span class="s">The spellings on the Dictionary page</span></span><button type="button" class="sw" role="switch" aria-checked="${mode.personal_dictionary !== false}" data-action="mode-personal-dictionary" data-name="${esc(mode.name)}" aria-label="Personal dictionary"><span></span></button></div>
    <div class="fr wide"><span><b>Client and project dictionaries</b><span class="s">Used only in this mode. Select several to combine them.</span></span><select class="field" multiple data-input="mode-dictionaries" data-name="${esc(mode.name)}" aria-label="Client and project dictionaries">${names.map(n => `<option value="${esc(n)}"${selected.includes(n) ? " selected" : ""}>${esc(n)}${view.dictionaries?.[n] ? "" : " (missing)"}</option>`).join("")}</select></div>`;
}

// ``was``: the list as it was drawn. What is as it was drawn is what it was: "ptr->next" by itself may
// be a word spelled so, and typed anew it is a mishearing.
function wordEntries(text, was = {}) {
  const entries = {}, seen = new Set();
  const drawn = Object.entries(was).map((one) => ({ one, lines: wordLines(Object.fromEntries([one])).split("\n") }));
  const left = text.split("\n");
  while (left.length) {
    const at = drawn.findIndex(({ lines }) => lines.every((line, i) => line === left[i]));
    const [kept] = at < 0 ? [] : drawn.splice(at, 1);
    const [line] = left.splice(0, kept?.lines.length || 1);
    if (!line.trim()) continue;
    // The first sign parts them: what is written may be an arrow or an equals sign itself.
    const [, before, after] = line.match(/^(.*?)(?:->|→|=)(.*)$/) || [, line, line];
    const [heard, written] = kept?.one || [before.trim(), after.trim()];
    if (seen.has(heard.toLowerCase())) throw new Error("The same spoken words appear twice");
    seen.add(heard.toLowerCase());
    Object.defineProperty(entries, heard, { value: written, enumerable: true });
  }
  return entries;
}

async function saveWordSet() {
  if (S.wordSaving) return; // pressed twice
  S.wordSaving = true;
  const set = S.wordSet;
  const draft = S.wordDrafts.get(set);
  const listed = Object.keys(S.modes.dictionaries || {}).includes(set);
  try {
    const name = region("dictionary-name").value.trim().replace(/\s+/g, " ");
    const was = draft?.was || S.modes.dictionaries[set];
    const entries = wordEntries(region("dictionary-entries").value, was);
    const before = listed ? { name: set, entries: was } : null;
    await turnWords(before, { name, entries });
    const since = S.wordDrafts.get(set);
    S.wordDrafts.delete(set);
    const after = { name: S.wordSet, entries: S.modes.dictionaries?.[S.wordSet] || entries };
    if (since && since !== draft) S.wordDrafts.set(S.wordSet, { ...since, was: after.entries }); // typed while it was saved
    if (!before) didWordSet(before, after, { said: `Added ${name}`, undone: `Removed ${name}` });
    else if (name !== set) didWordSet(before, after, { said: `Renamed ${set} to ${name}`, undone: `${set} has its name back` });
    else if (wordLines(before.entries) === wordLines(after.entries)) showToast(`Saved ${name}`);
    else didWordSet(before, after, { said: Object.keys(entries).length ? `Saved ${name}` : `Cleared ${name}`, undone: `${name} is as it was` });
  } catch (error) {
    S.wordState = error.message;
    if (listed && error.body) await wordSetRefused(set, draft);
  }
  S.wordSaving = false;
  updatePage();
}

// Refused as another window changed the list: what to do about it is said, with what it is now at hand.
async function wordSetRefused(set, draft) {
  await loadModes();
  const now = S.modes?.dictionaries || {};
  if (!S.modes || !draft) return;
  if (!Object.keys(now).includes(set)) S.wordState += ". What you typed is still here: Save dictionary makes it a list again";
  else if (wordLines(now[set]) !== wordLines(draft.was)) S.wordState += ". What you typed is still here: copy what you need, then Discard changes shows the list as it is now";
}

async function removeWordSet() {
  const name = S.wordSet;
  const before = { name, entries: S.modes.dictionaries[name] };
  const used = wordSetModes(name);
  const draft = S.wordDrafts.get(name);
  try {
    const file = await turnWords(before, null);
    S.wordDrafts.delete(name);
    const pressed = document.activeElement?.dataset?.action === "dictionary-remove";
    updatePage();
    if (pressed) nodes.page.querySelector('[data-input="dictionary-choose"]')?.focus(); // not a button further down
    didWordSet(before, null, { said: `Removed ${name}${used.length ? `, which ${listed(used.map((one) => one.mode))} used` : ""}`, undone: `${name} is back`, used, draft, file });
  } catch (error) {
    S.wordState = error.message;
    if (error.body) await loadModes();
  }
  updatePage();
}

// A sample stays in this window and follows the same deterministic cleanup as the cards.
async function tryModeSample() {
  const modes = S.modes;
  const sample = S.modeExample ?? modes.example;
  try {
    const view = await sendJson("/api/modes/preview", "POST", { example: sample });
    if (S.page !== "modes" || S.modes !== modes || (S.modeExample ?? modes.example) !== sample) return;
    S.modePreview = {
      base: modes, example: view.example,
      results: new Map(view.modes.map(m => [m.name, m.after])),
    };
    updatePage();
  } catch (error) {
    showToast(error.message, "error");
  }
}
