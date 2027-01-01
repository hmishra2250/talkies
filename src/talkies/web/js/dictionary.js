"use strict";

/* Dictionary: one field that takes a word, a correction or a list of them; then every word as it
   is written, with what it is heard as; then the snippets. An entry of the dictionary is one thing
   heard and what is written for it, so a word heard five ways is five entries and one row here. */

S.words = {
  text: "", // the one field
  parts: null, // { heard, write } once it is split in two
  adding: false,
  said: "", // the last answer, under the field
  fresh: [], // the words just added, which the list marks
  open: null, // the word being changed, as it is written
  at: "", // the row the arrow keys are on
  snipOpen: null,
  snipSaid: "",
  snipDraft: null, // an explicit copy from History, kept here until added or cancelled
  snipSaving: false,
  snipVersion: 0, // an edit or a freshly mounted form makes an earlier save's response stale
  snipAdapt: null, // a temporary copy; never saved in settings or browser storage
};

const WORD_MOST = 100; // the service's own limits (update_replacement)
const WRITE_MOST = 200;
const LETTERS_FROM = 40; // rows from which the list is set out by letter
const sameWord = (a, b) => a.toLowerCase() === b.toLowerCase();
const byWord = (a, b) => a.write.localeCompare(b.write, undefined, { sensitivity: "base", numeric: true });
const cmd = () => (mac() ? "⌘" : "Ctrl");
const keyCap = (...keys) => keys.map((key) => `<kbd>${key}</kbd>`).join("");
const dictionary = () => S.settings?.replacements || [];

function mountDictionary() {
  Object.assign(S.words, { said: "", fresh: [], open: null, snipOpen: null, snipSaid: "" });
  const draftFirst = Boolean(S.words.snipDraft || S.words.snipAdapt);
  const snippetFields = `
    <div class="sh"><h2>Snippets</h2><span class="aside" data-region="snip-cap"></span></div>
    <div data-region="snip-adapt"></div>
    <div data-region="snip-add"></div>
    <div data-region="snip-state" role="status"></div>
    <div data-region="snips"></div>`;
  nodes.page.innerHTML = `
    ${mac() ? "" : `<div class="tools-row">${searchTool(toolSpec())}</div>`}
    ${draftFirst ? snippetFields : ""}
    <div data-region="dict-add"></div>
    <div data-region="dict-state"></div>
    <div data-region="app-learned"></div>
    <div data-region="misspelled"></div>
    <div data-region="dict"></div>
    <p class="note">Fixing a dictation in History, or where you dictated it, suggests words to add here. Coming from another dictation app? <button type="button" class="link" data-action="move-open">Bring its words over</button></p>
    <p class="note">Working with others? ${helpLink("more-shared-words", "Spell names the same way as your team")}</p>
    ${draftFirst ? "" : snippetFields}
    <div data-region="project-names"></div>`;
  drawWordField();
  drawSnippetField();
}

/* ---- the one field ---- */

const ARROW = /\s*(?:->|→)\s*/;

// "Priya" is a word, "use effect → useEffect" a correction. Null for nothing, or half of one.
function readWord(text) {
  const [heard, ...rest] = text.split(ARROW);
  const clean = (part) => compact(part).replace(/^[-*•]\s+/, "").replace(/^["“](.*)["”]$/, "$1");
  const write = clean(rest.length ? rest.join(" ") : heard);
  const phrase = clean(heard);
  if (!phrase || !write) return null;
  return { phrase, write, long: phrase.length > WORD_MOST || write.length > WRITE_MOST };
}

// What a field holding several of them would do: those to add, and why the others are not.
function readList(text) {
  const parts = text.split(/[,;\n]+/).filter((part) => part.trim());
  const found = { add: [], there: [], taken: [], long: [] };
  for (const word of parts.map(readWord).filter(Boolean)) {
    if (found.add.some((one) => sameWord(one.phrase, word.phrase))) continue;
    if (word.long) found.long.push(word);
    else found[wordThere(word)?.how || "add"].push(word);
  }
  return found;
}

const holdsList = (text) => text.split(/[,;\n]+/).filter((part) => part.trim()).length > 1;

// What the dictionary has already of a word about to be added: the same ("there"), or something
// else for what is heard ("taken").
function wordThere({ phrase, write }) {
  const entry = dictionary().find((one) => sameWord(one.phrase, phrase));
  if (entry) return { how: entry.replacement === write ? "there" : "taken", write: entry.replacement, entry };
  // "kubectl" on its own, where "cube control" is written kubectl already.
  const same = sameWord(phrase, write) && dictionary().find((one) => one.replacement === write);
  return same ? { how: "there", write, entry: same } : null;
}

function drawWordField(focus = "") {
  const box = region("dict-add");
  if (!box) return;
  const { text, parts } = S.words;
  const field = (name, value, label, hint) => `<input name="${name}" data-input="word-${name}" value="${esc(value)}" placeholder="${esc(hint)}" aria-label="${esc(label)}" maxlength="${name === "text" ? 20000 : WRITE_MOST}" autocomplete="off" autocapitalize="off" spellcheck="false">`;
  box.innerHTML = `<form class="wfield" data-form="dict"><span class="wfield-f${parts ? " two" : ""}">${
    parts
      ? `${field("heard", parts.heard, "When it hears", "When it hears")}<span class="arrow" aria-hidden="true">→</span>${field("write", parts.write, "It writes", "It writes")}`
      : field("text", text, "Add a word or a name", "Add a word or a name")
  }</span><button type="submit" class="btn pri">Add</button></form>`;
  if (focus) {
    const input = box.querySelector(`[name="${focus}"]`);
    input?.focus();
    input?.setSelectionRange?.(input.value.length, input.value.length);
  }
}

// Under the field: what it would do with what is in it, or else how to use it.
function updateWordState() {
  const { text, parts, adding, said } = S.words;
  if (!parts && holdsList(text)) {
    paint("dict-state", wordListPreview(readList(text), adding));
    return;
  }
  const word = parts ? parts.heard.trim() && parts.write.trim() && readWord(`${parts.heard}→${parts.write}`) : readWord(text);
  const there = word && wordThere(word);
  let line = parts
    ? `${keyCap("↵")} adds it. ${keyCap("esc")} puts it back in one field.`
    : `${keyCap("↵")} adds it. Does Talkies hear it as something else? ${keyCap(cmd(), "↵")} lets you say what. Paste a list to add it all.`;
  if (word?.long) line = "That is too long for a word: up to 100 letters heard, and 200 written.";
  else if (there?.how === "there") line = `<b>${esc(there.write)}</b> is already in your dictionary. ${wordShow(there.write)}`;
  else if (there) {
    const now = sameWord(there.entry.phrase, there.write) ? `It is there as <b>${esc(there.write)}</b>.` : `“${esc(there.entry.phrase)}” is written <b>${esc(there.write)}</b> now.`;
    line = `${now} <button type="button" class="link" data-action="word-instead">Write ${esc(word.write)} instead</button>`;
  } else if (said && !word) line = said;
  paint("dict-state", `<p class="wsay" role="status">${line}</p>`);
}

const wordShow = (write) => `<button type="button" class="link" data-action="word-open" data-write="${esc(write)}">Show it</button>`;

function wordListPreview({ add, there, taken, long }, adding) {
  const chip = ({ phrase, write }) => `<li>${phrase === write ? "" : `<span class="word-h">${esc(phrase)} →</span> `}<b>${esc(write)}</b></li>`;
  const names = (words) => words.map(({ write }) => esc(write)).join(", ");
  const n = add.length;
  const left = [
    there.length ? `Already there: ${names(there)}.` : "",
    taken.length ? `Left as you have ${taken.length === 1 ? "it" : "them"}: ${taken.map((word) => `“${esc(word.phrase)}” is written ${esc(wordThere(word).write)}`).join(", ")}.` : "",
    long.length ? `Too long to be ${long.length === 1 ? "a word" : "words"}: ${long.map(({ write }) => `“${esc(write.slice(0, 40))}…”`).join(", ")}.` : "",
  ].filter(Boolean);
  const whole = S.words.text.length <= WORD_MOST && S.words.text.split(",").length <= 3 && !/[;\n]|->|→/.test(S.words.text);
  return `<div class="grp pad wlist" role="group" aria-label="What will be added">
    ${n ? `<ul>${add.map(chip).join("")}</ul>` : `<p>Nothing in it is new.</p>`}
    ${left.length ? `<p class="note">${left.join(" ")}</p>` : ""}
    <div class="acts">${n ? `<button type="button" class="btn pri" data-action="word-list"${adding ? " disabled" : ""}>${adding ? "Adding…" : `Add ${n === 1 ? "this word" : `these ${fmt(n)} words`}`} ${keyCap("↵")}</button>` : ""}<button type="button" class="btn" data-action="word-clear">Cancel ${keyCap("esc")}</button>${
      whole ? `<button type="button" class="link" data-action="word-whole">It is one word, with ${S.words.text.split(",").length > 2 ? "commas" : "a comma"}</button>` : ""
    }</div></div>`;
}

function splitWord() {
  const [heard, ...rest] = S.words.text.split(ARROW);
  S.words.parts = { heard: heard.trim(), write: rest.join(" ").trim() };
  S.words.text = "";
  drawWordField(S.words.parts.heard ? "write" : "heard");
  updateWordState();
}

function joinWord() {
  const { heard, write } = S.words.parts;
  S.words.text = heard && write ? `${heard} ${write}` : heard || write;
  S.words.parts = null;
  drawWordField("text");
  updateWordState();
}

function clearWordField(said = "") {
  Object.assign(S.words, { text: "", parts: null, said });
  drawWordField("text");
  const field = said && region("dict-add")?.querySelector('[name="text"]');
  if (field) field.dataset.fresh = "1"; // undoesTyping
}

// Every change of the dictionary from this page: all of it is saved, or none.
async function changeWords(body) {
  await sendJson("/api/words", "POST", body);
  await loadSettings();
  renderNav();
  renderHeader();
}

async function addWords(entries, said) {
  if (S.words.adding) return;
  S.words.adding = true;
  updateWordState();
  const before = wordsNow();
  const written = [...new Set(Object.values(entries))];
  try {
    await changeWords({ set: entries });
    Object.assign(S.words, { fresh: written, open: null });
    // Said here, where the eyes are, and the field keeps the cursor: its ⌘Z is its own.
    clearWordField(`${said} ${undoLink()}`);
    const what = written.length === 1 ? written[0] : `${fmt(written.length)} words`;
    didWords(before, { said: `Added ${what} to your dictionary`, undone: `${what} ${written.length === 1 ? "is" : "are"} out of your dictionary`, write: written[0] }, { quiet: true });
  } catch (error) {
    showToast(error.message, "error");
  }
  S.words.adding = false;
  updateDictionary();
}

const undoLink = () => '<button type="button" class="link" data-action="undo">Undo</button>';

async function submitWord() {
  const { text, parts } = S.words;
  if (!parts && holdsList(text)) return submitWordList();
  if (parts && !(parts.heard.trim() && parts.write.trim())) {
    region("dict-add")?.querySelector(`[name="${parts.heard.trim() ? "write" : "heard"}"]`)?.focus();
    return;
  }
  const word = readWord(parts ? `${parts.heard}→${parts.write}` : text);
  // One that is there, or is heard as something else, is said under the field already.
  if (word && !word.long && !wordThere(word)) await addWords({ [word.phrase]: word.write }, `Added <b>${esc(word.write)}</b>.`);
}

async function submitWordList() {
  const { add } = readList(S.words.text);
  if (add.length) await addWords(Object.fromEntries(add.map((word) => [word.phrase, word.write])), `Added ${add.length === 1 ? `<b>${esc(add[0].write)}</b>` : `${fmt(add.length)} words`}.`);
}

/* ---- the words ---- */

// One row for each thing written, with all it is heard as.
function wordRows() {
  const rows = new Map();
  for (const entry of dictionary()) {
    const row = rows.get(entry.replacement) || { write: entry.replacement, own: "", heard: [], used: entry.used || 0, from: new Set() };
    if (sameWord(entry.phrase, entry.replacement)) row.own = entry.phrase;
    else row.heard.push(entry.phrase);
    row.from.add(entry.from || "");
    rows.set(entry.replacement, row);
  }
  return [...rows.values()];
}

// How many words, as the page lists them: one heard five ways is one.
const wordCount = () => new Set(dictionary().map((entry) => entry.replacement)).size;

function wordFrom({ from }) {
  if (from.size !== 1 || from.has("")) return "";
  const [one] = from;
  return { fix: "from a fix you made", found: "from your History" }[one] || `from ${one}`;
}

function wordLetter(write) {
  const first = write.normalize("NFD").match(/\p{L}|\p{N}/u)?.[0] || "";
  return /\p{L}/u.test(first) ? first.toUpperCase() : "#";
}

// Said on each row for a few of them, and once under the list for many.
const FROM_ROWS = 12;

function wordsFrom(rows) {
  const counts = new Map();
  for (const from of rows.map(wordFrom).filter(Boolean)) counts.set(from, (counts.get(from) || 0) + 1);
  return new Map([...counts].filter(([, n]) => n > FROM_ROWS));
}

function wordRow(row, manyFrom) {
  const { open, fresh, at } = S.words;
  if (open === row.write) return `<li class="word-edit">${wordForm(row)}</li>`;
  const from = manyFrom.has(wordFrom(row)) ? "" : wordFrom(row);
  const about = [row.heard.length ? `heard as ${row.heard.join(", ")}` : "", row.used ? `written ${timesOver(row.used)}` : "", from].filter(Boolean).join(", ");
  return `<li><button type="button" class="word${fresh.includes(row.write) ? " fresh" : ""}" data-action="word-open" data-write="${esc(row.write)}" tabindex="${at === row.write ? 0 : -1}" aria-label="${esc(`${row.write}${about ? `, ${about}` : ""}. Change`)}"><b>${esc(row.write)}</b><span class="word-h">${esc(row.heard.join(", "))}</span><span class="word-u">${from ? `<i>${esc(from)}</i>` : ""}${row.used ? `${fmt(row.used)}×` : ""}</span></button></li>`;
}

function wordForm(row) {
  const heard = [...row.heard, ""];
  return `<form class="edit" data-form="word" data-offered="${esc(row.write)}">
    <label>It writes<input class="field" name="write" value="${esc(row.write)}" maxlength="${WRITE_MOST}" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
    <fieldset><legend>When it hears <span class="s">close spellings are put right by themselves</span></legend>${heard
      .map((one, i) => `<input class="field" name="heard${i}" value="${esc(one)}" maxlength="${WORD_MOST}" placeholder="${row.heard.length ? "Something else" : "Something quite different, such as “cube control”"}" aria-label="When it hears" autocomplete="off" autocapitalize="off" spellcheck="false">`)
      .join("")}</fieldset>
    <div class="acts"><button type="submit" class="btn pri">Save ${keyCap("↵")}</button><button type="button" class="btn" data-action="word-close">Cancel ${keyCap("esc")}</button>${wordFrom(row) ? `<span class="s">${esc(wordFrom(row).replace(/^f/, "F"))}</span>` : ""}<button type="button" class="btn del" data-action="word-delete" data-write="${esc(row.write)}">Delete</button></div>
  </form>`;
}

const EXAMPLES = [["Priya", ""], ["Q3 roadmap", ""], ["useEffect", "use effect"]];

function updateDictionary() {
  const list = region("dict");
  if (!list) return;
  const suggested = region("app-learned");
  if (suggested) draw(suggested, projectOffer() + appLearnedCard() + appRefusedNote());
  updateMisspelled();
  updateProjects();
  updateSnippets();
  updateWordState();
  if (!S.settings) return;
  const q = S.dictQuery.trim().toLowerCase();
  const rows = wordRows();
  const shown = rows.filter((row) => !q || [row.write, ...row.heard].some((text) => text.toLowerCase().includes(q))).sort(byWord);
  if (!rows.length) {
    draw(list, `<div class="sh"><h2>Your words</h2></div><div class="grp words"><p class="empty">None yet. Add a name or a term Talkies gets wrong, and it is spelled your way from then on. For example:</p><ul class="eg">${EXAMPLES.map(([write, heard]) => `<li class="word">${heard ? `${heard} → ` : ""}${write}</li>`).join("")}</ul></div>`);
    return;
  }
  if (!shown.length) {
    draw(list, q && snippetsShown().length ? "" : `<div class="grp"><p class="empty">Nothing here has “${esc(S.dictQuery.trim())}”. <button type="button" class="link" data-action="word-from-search">Add it as a word</button></p></div>`);
    return;
  }
  if (!shown.some((row) => row.write === S.words.at)) S.words.at = shown[0].write;
  const letters = new Map();
  for (const row of shown) {
    const letter = shown.length < LETTERS_FROM ? "" : wordLetter(row.write);
    letters.set(letter, [...(letters.get(letter) || []), row]);
  }
  const manyFrom = wordsFrom(shown);
  const count = q ? `${fmt(shown.length)} of ${fmt(rows.length)}` : fmt(shown.length);
  draw(list, `<div class="sh"><h2>Your words</h2><span class="aside"><span class="word-keys">${keyCap("↵")} change ${keyCap(mac() ? "⌫" : "Delete")} delete</span>${count}</span></div><div class="grp words">${[...letters]
    .map(([letter, group]) => `<section${letter ? ` class="by" aria-label="${esc(letter)}"` : ""}>${letter ? `<h3 aria-hidden="true">${esc(letter)}</h3>` : ""}<ul>${group.map((row) => wordRow(row, manyFrom)).join("")}</ul></section>`)
    .join("")}</div>${manyFrom.size ? `<p class="note">${[...manyFrom].map(([from, n]) => `${fmt(n)} of these are ${esc(from)}.`).join(" ")}</p>` : ""}`);
}

const cssQuoted = (value) => value.replace(/["\\]/g, "\\$&");
const wordButton = (write) => region("dict")?.querySelector(`[data-write="${cssQuoted(write)}"]`);

function openWord(write) {
  Object.assign(S.words, { open: write, at: write });
  // Asked for from under the field, while the search shows other words.
  if (!wordRows().some((row) => row.write === write && [row.write, ...row.heard].some((text) => text.toLowerCase().includes(S.dictQuery.trim().toLowerCase())))) {
    S.dictQuery = "";
    renderHeader();
  }
  updateDictionary();
  const field = region("dict")?.querySelector('[data-form="word"] [name="write"]');
  field?.scrollIntoView?.({ block: "nearest" });
  field?.focus();
}

function closeWord() {
  const write = S.words.open;
  S.words.open = null;
  document.activeElement?.blur?.(); // or the row waits for its field to be left
  updateDictionary();
  if (write !== null) wordButton(write)?.focus();
}

async function saveWord(form) {
  const row = wordRows().find((one) => one.write === S.words.open);
  if (!row) return closeWord();
  const data = [...new FormData(form).entries()].map(([name, value]) => [name, compact(value)]);
  const write = data.find(([name]) => name === "write")?.[1] || "";
  const heard = data.filter(([name, value]) => name.startsWith("heard") && value).map(([, value]) => value);
  if (!write) return showToast("Type what it should write", "error");
  const other = dictionary().find((one) => one.replacement !== row.write && [...heard, write].some((text) => sameWord(text, one.phrase)));
  if (other) return showToast(`“${other.phrase}” is written ${other.replacement} already`, "error");
  // The word by itself stays an entry if it was one, or if nothing else is left of it.
  const set = Object.fromEntries(heard.filter((text) => !sameWord(text, write)).map((text) => [text, write]));
  if (row.own || !Object.keys(set).length) set[write] = write;
  const before = [...row.heard, ...(row.own ? [row.own] : [])];
  const now = Object.keys(set);
  const same = write === row.write && before.length === now.length && before.every((text) => text in set);
  if (!same) {
    const was = wordsNow();
    try {
      await changeWords({ set, remove: before.filter((text) => !now.some((one) => sameWord(one, text))) });
      didWords(was, { said: `Changed ${write}`, undone: `${row.write} is as it was`, write: row.write });
    } catch (error) {
      return showToast(error.message, "error");
    }
  }
  Object.assign(S.words, { open: write, at: write, fresh: same ? [] : [write] });
  return closeWord();
}

async function deleteWord(write) {
  const entries = Object.fromEntries(dictionary().filter((one) => one.replacement === write).map((one) => [one.phrase, one.replacement]));
  if (!Object.keys(entries).length) return;
  const before = wordsNow();
  const shown = wordRows().sort(byWord);
  const at = shown.findIndex((row) => row.write === write);
  const next = (shown[at + 1] || shown[at - 1])?.write || "";
  try {
    await changeWords({ remove: Object.keys(entries) });
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  Object.assign(S.words, { open: null, fresh: [], said: "", at: next });
  document.activeElement?.blur?.();
  updateDictionary();
  wordButton(next)?.focus({ preventScroll: true }); // the arrow keys, and ⌫ again, go on from there
  didWords(before, { said: `Deleted ${write}`, undone: `${write} is back in your dictionary`, write });
}

/* ---- snippets ---- */

function drawSnippetField() {
  const box = region("snip-add");
  if (!box) return;
  S.words.snipVersion++;
  const draft = S.words.snipDraft;
  box.innerHTML = `<form class="wfield" data-form="snip"><span class="wfield-f two"><input name="trigger" data-input="snip-trigger" minlength="2" maxlength="60" placeholder="When you say" aria-label="Spoken phrase for this snippet" autocomplete="off" autocapitalize="off" spellcheck="false" required><span class="arrow" aria-hidden="true">→</span><textarea name="expansion" data-input="snip-text" maxlength="4000" rows="1" placeholder="It writes a link, an address, a sign-off" aria-label="Text to insert when you say this phrase" spellcheck="false" required></textarea></span><button type="submit" class="btn pri">${draft ? "Save snippet" : "Add"}</button>${draft ? '<button type="button" class="btn" data-action="snip-cancel">Cancel</button>' : ""}</form>`;
  // Setting the values after drawing keeps this unsaved work visible to the shell's Quit check.
  if (draft) {
    box.querySelector('[name="trigger"]').value = draft.trigger;
    const text = box.querySelector('[name="expansion"]');
    text.value = draft.expansion;
    grow(text);
    box.querySelector('[name="trigger"]')?.focus();
  }
}

const snippets = () => S.settings?.snippets || [];
const snippetNamed = (trigger) => snippets().find((one) => sameWord(one.trigger, compact(trigger)));

function canSnippet(item) {
  return Boolean(item && ["dictation", "note"].includes(item.mode) && ["saved", "pasted"].includes(item.status)
    && item.text?.trim() && !item.metadata?.private && !item.metadata?.guard && !S.editing
    && !(shaping.say?.id === item.id && ["held", "agree"].includes(shaping.say.kind))
    && ![...shaping.busy].some((key) => key.startsWith(`${item.id} `)));
}

function saveAsSnippet(item) {
  if (!canSnippet(item)) return;
  if (S.words.snipDraft) {
    showToast("Finish or cancel your snippet draft first");
  } else {
    const which = shapeShown(item);
    const source = which ? `your voice note’s ${SHAPE_NAMES[which].toLowerCase()}` : item.mode === "note" ? "your voice note" : "your dictation";
    S.words.snipDraft = { trigger: "", expansion: shapeText(item), source };
  }
  S.dictQuery = "";
  go("dictionary");
}

function cancelSnippetDraft() {
  S.words.snipDraft = null;
  S.words.snipSaid = "";
  drawSnippetField();
  updateSnippetState();
  region("snip-add")?.querySelector('[name="trigger"]')?.focus();
}

function snippetProblem(trigger, expansion) {
  const name = compact(trigger);
  if (name.length < 2 || name.length > 60) return "Choose a spoken phrase of 2 to 60 characters.";
  if (!expansion.trim()) return "Add the text this phrase should write.";
  if (expansion.length > 4000) return `Shorten the text to 4,000 characters. It has ${fmt(expansion.length)}.`;
  return "";
}

function snippetsShown() {
  const q = S.dictQuery.trim().toLowerCase();
  return snippets().filter((one) => !q || `${one.trigger}\n${one.expansion}`.toLowerCase().includes(q));
}

function updateSnippetState() {
  const box = region("snip-add");
  const trigger = box?.querySelector('[name="trigger"]')?.value || "";
  const text = box?.querySelector('[name="expansion"]')?.value || "";
  const there = snippetNamed(trigger);
  const draft = S.words.snipDraft;
  const problem = (trigger || (!draft && text)) && snippetProblem(trigger, text);
  const line = there
    ? `“${esc(there.trigger)}” is there already. <button type="button" class="link" data-action="snip-open" data-trigger="${esc(there.trigger)}">Show it</button>`
    : problem || `${S.words.snipSaid ? `${S.words.snipSaid} ` : ""}${keyCap(cmd(), "↵")} adds it. Say the phrase to insert the saved text. Use {{name}} for a fill-in field with <b>Adapt a copy</b>. Voice and Copy insert {{name}} as written.`;
  const source = draft ? `<p class="wsay">Copied from ${esc(draft.source)}. Choose a phrase to say and review the text. Saved snippets stay in Dictionary until you delete them, even if you discard the recording.</p>` : "";
  paint("snip-state", `${source}<p class="wsay">${line}</p>`);
}

const SNIPPET_EXAMPLES = [["my calendar link", "https://cal.com/you"], ["my address", "14 Hill Road, Pune 411001"], ["sign off", "Thanks, and talk soon. Priya"]];

function snippetRow({ trigger, expansion }) {
  if (S.words.snipOpen === trigger) {
    return `<li class="word-edit"><form class="edit" data-form="snip-edit" data-offered="${esc(trigger)}">
      <label>When you say<input class="field" name="trigger" value="${esc(trigger)}" maxlength="60" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
      <label>It writes<textarea class="field" name="expansion" maxlength="4000" rows="${Math.min(12, Math.max(3, expansion.split("\n").length + 1))}" spellcheck="false">${esc(expansion)}</textarea></label>
      <div class="acts"><button type="submit" class="btn pri">Save ${keyCap(cmd(), "↵")}</button><button type="button" class="btn" data-action="snip-close">Cancel ${keyCap("esc")}</button><button type="button" class="btn del" data-action="snip-delete" data-trigger="${esc(trigger)}">Delete</button></div>
    </form></li>`;
  }
  const lines = expansion.split("\n").filter((line) => line.trim()).length;
  return `<li class="snippet-row"><button type="button" class="word" data-action="snip-open" data-trigger="${esc(trigger)}" aria-label="${esc(`${trigger}, writes ${compact(expansion).slice(0, 80)}. Change`)}"><b>${esc(trigger)}</b><span class="word-h">${esc(compact(expansion).slice(0, 200))}</span><span class="word-u">${lines > 1 ? `${fmt(lines)} lines` : ""}</span></button><span class="snippet-actions"><button type="button" class="btn" data-action="snip-adapt" data-trigger="${esc(trigger)}" aria-label="${esc(`Adapt a copy of ${trigger}`)}">Adapt a copy</button><button type="button" class="btn" data-action="snip-copy" data-trigger="${esc(trigger)}" aria-label="${esc(`Copy ${trigger}`)}">Copy</button></span></li>`;
}

// Named fields are recognized only inside this deliberate copy workflow. Voice expansion and
// ordinary Copy always use the saved literal text, including any braces it contains.
const SNIPPET_FIELD = /\{\{\s*([A-Za-z][A-Za-z0-9 _-]{0,39})\s*\}\}/g;
const snippetFieldsIn = (text) => [...text.matchAll(SNIPPET_FIELD)];
const snippetFieldName = (match) => compact(match[1]);

function snippetAdaptProblem(draft) {
  const source = snippetNamed(draft.trigger);
  if (!source) return "This snippet was deleted. Your edits are kept below. Close this copy to choose another snippet.";
  if (source.expansion !== draft.shown) return "The saved snippet changed. Your edits are kept below. Close this copy and adapt the current snippet before copying.";
  if (!draft.text.trim()) return "Add the text you want to copy.";
  if (draft.text.length > 4000) return "Shorten your copy to 4,000 characters.";
  if (snippetFieldsIn(draft.text).length) return "Fill the named fields, or replace them directly in your copy, before copying.";
  return "";
}

function openSnippetAdapt(trigger) {
  const source = snippetNamed(trigger);
  const first = !S.words.snipAdapt;
  if (!S.words.snipAdapt && !source) {
    showToast("That snippet is no longer here.", "error");
    return;
  }
  if (!S.words.snipAdapt) {
    S.words.snipAdapt = { trigger: source.trigger, shown: source.expansion, text: source.expansion,
      fields: [...new Set(snippetFieldsIn(source.expansion).map(snippetFieldName))], values: [],
      version: 0, saving: false, error: "" };
  } else if (!sameWord(S.words.snipAdapt.trigger, trigger)) {
    showToast("Finish or close your current copy first. Your edits are kept.");
  }
  if (S.page !== "dictionary") go("dictionary");
  updateSnippetAdapt();
  const draft = S.words.snipAdapt;
  // Hash navigation mounts on its next turn; focus after that mount, for palette callers too.
  window.setTimeout(() => {
    if (S.page !== "dictionary" || S.words.snipAdapt !== draft) return;
    const box = region("snip-adapt");
    ((first && box?.querySelector('[data-slot="0"]')) || box?.querySelector('[data-input="snip-adapt-text"]'))?.focus();
  }, 0);
}

function closeSnippetAdapt() {
  const trigger = S.words.snipAdapt?.trigger;
  S.words.snipAdapt = null;
  updateSnippetAdapt();
  if (S.page === "dictionary") {
    (region("snips")?.querySelector(`[data-action="snip-adapt"][data-trigger="${cssQuoted(trigger || "")}"]`)
      || region("snip-add")?.querySelector('[name="trigger"]'))?.focus();
  }
}

function updateSnippetAdapt() {
  const box = region("snip-adapt");
  if (!box) return;
  const draft = S.words.snipAdapt;
  const add = region("snip-add");
  const adding = S.words.snipDraft || add?.querySelector('[name="trigger"]')?.value || add?.querySelector('[name="expansion"]')?.value;
  for (const name of ["snip-add", "snip-state"]) {
    const area = region(name);
    if (area) area.hidden = Boolean(draft) && !adding;
  }
  if (!draft) {
    if (box.innerHTML) box.innerHTML = "";
    return;
  }
  // Polls update only feedback and buttons, never the active fields or their selection.
  if (!box.querySelector('[data-form="snip-adapt"]')) {
    box.innerHTML = `<form class="edit snip-adapt" data-form="snip-adapt" autocomplete="off" aria-label="${esc(`Adapt a copy of ${draft.trigger}`)}">
      <div class="snip-adapt-intro"><h3>Adapt “${esc(draft.trigger)}”</h3><p class="note">Saying “${esc(draft.trigger)}” still inserts the original text.</p><p class="note">This draft stays in this window until you close it or copy it to the clipboard.</p></div>
      ${draft.fields.length ? `<fieldset class="snip-adapt-fields"><legend>Fill in this copy</legend>${draft.fields.map((name, i) => `<label>${esc(name)}<input class="field" name="adapt-${i}" data-input="snip-adapt-value" data-slot="${i}" value="${esc(draft.values[i] || "")}" maxlength="4000" autocomplete="off"></label>`).join("")}<button type="button" class="btn" data-action="snip-adapt-fill">Fill fields</button><p class="note">After applying a field, edit its value in Your copy below.</p></fieldset>` : ""}
      <label class="snip-adapt-copy">Your copy<textarea class="field" name="text" data-input="snip-adapt-text" maxlength="4000" rows="${Math.min(12, Math.max(4, draft.text.split("\n").length + 1))}" spellcheck="true" aria-describedby="snip-adapt-status">${esc(draft.text)}</textarea></label>
      <div class="snip-adapt-status" id="snip-adapt-status" data-region="snip-adapt-status" role="status" aria-live="polite"></div>
      <div class="acts" data-region="snip-adapt-actions"></div></form>`;
  }
  const remaining = snippetFieldsIn(draft.text).map(snippetFieldName);
  const fill = box.querySelector('[data-action="snip-adapt-fill"]');
  if (fill) {
    draft.fields.forEach((name, i) => {
      const input = box.querySelector(`[data-slot="${i}"]`);
      if (input) input.disabled = !remaining.includes(name);
    });
    fill.disabled = !remaining.some((name) => draft.values[draft.fields.indexOf(name)]?.trim());
    // After substitution there is a single place to edit the recipient and other details.
    const fields = fill.closest("fieldset");
    if (fields) fields.hidden = !draft.fields.some((name) => remaining.includes(name));
  }
  const problem = snippetAdaptProblem(draft);
  paint("snip-adapt-status", `<p class="note">${esc(draft.error || problem || "Ready to copy exactly as shown above.")}</p>`);
  paint("snip-adapt-actions", `<button type="submit" class="btn pri"${draft.saving || problem ? " disabled" : ""}>${draft.saving ? "Copying…" : `Copy this version ${keyCap(cmd(), "↵")}`}</button><button type="button" class="btn" data-action="snip-adapt-close">Close copy ${keyCap("esc")}</button>`);
}

function fillSnippetAdapt() {
  const draft = S.words.snipAdapt;
  if (!draft) return;
  draft.version++;
  draft.text = draft.text.replace(SNIPPET_FIELD, (token, name) => {
    const at = draft.fields.indexOf(compact(name));
    return at >= 0 && draft.values[at]?.trim() ? draft.values[at] : token;
  });
  draft.error = "";
  const field = region("snip-adapt")?.querySelector('[data-input="snip-adapt-text"]');
  if (field) {
    field.value = draft.text;
    grow(field);
  }
  updateSnippetAdapt();
  field?.focus();
  field?.scrollIntoView?.({ block: "nearest" });
}

async function copySnippetAdapt() {
  const draft = S.words.snipAdapt;
  if (!draft || draft.saving) return;
  if (snippetAdaptProblem(draft)) {
    updateSnippetAdapt();
    return;
  }
  const text = draft.text;
  const version = draft.version;
  draft.saving = true;
  draft.error = "";
  updateSnippetAdapt();
  try {
    await sendJson("/api/panel/snippets/adapt", "POST", { trigger: draft.trigger, shown: draft.shown, text });
    if (S.words.snipAdapt !== draft) return;
    const unchanged = draft.version === version;
    if (unchanged) closeSnippetAdapt();
    showToast(unchanged ? `Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`
      : "Copied the version you requested. Your newer edits are still here.");
  } catch (error) {
    if (S.words.snipAdapt === draft) draft.error = error.message;
  } finally {
    draft.saving = false;
    if (S.words.snipAdapt === draft) updateSnippetAdapt();
  }
}

async function copySnippet(trigger) {
  const snippet = snippetNamed(trigger);
  if (!snippet) return;
  try {
    await sendJson("/api/panel/snippets/copy", "POST", { trigger: snippet.trigger });
    showToast(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  } catch (error) {
    showToast(error.message, "error");
  }
}

function updateSnippets() {
  const list = region("snips");
  if (!list) return;
  updateSnippetState();
  updateSnippetAdapt();
  const all = snippets();
  const cap = region("snip-cap");
  if (cap) cap.textContent = all.length ? fmt(all.length) : "";
  if (!all.length) {
    draw(list, `<div class="grp words snips"><p class="empty">None yet. For example:</p><ul class="eg">${SNIPPET_EXAMPLES.map(([trigger, text]) => `<li class="word">${trigger} → ${text}</li>`).join("")}</ul></div>`);
    return;
  }
  const shown = snippetsShown().sort((a, b) => a.trigger.localeCompare(b.trigger, undefined, { sensitivity: "base" }));
  draw(list, shown.length ? `<div class="grp words snips"><ul>${shown.map(snippetRow).join("")}</ul></div>` : "");
}

async function saveSnippet(trigger, expansion, { was = "" } = {}) {
  const name = compact(trigger);
  const text = expansion.replace(/^\n+|\s+$/g, "");
  const problem = snippetProblem(name, text);
  if (problem) {
    showToast(problem, "error");
    return false;
  }
  if (S.words.snipSaving) return false;
  S.words.snipSaving = true;
  const before = snippetsNow();
  try {
    let response = await sendJson("/api/snippets", "POST", { trigger: name, expansion: text, ...(!was || !sameWord(was, name) ? { only_new: true } : {}) });
    if (was && !sameWord(was, name)) response = await sendJson("/api/snippets", "POST", { trigger: was, expansion: null });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
    return false;
  } finally {
    S.words.snipSaving = false;
  }
  // A new one is said under its field.
  if (was) didSnippets(before, { said: `Changed “${name}”`, undone: `“${was}” is as it was` });
  else didSnippets(before, { said: `Added “${name}”`, undone: `“${name}” is gone again` }, { quiet: true });
  return true;
}

function closeSnippet() {
  const trigger = S.words.snipOpen;
  S.words.snipOpen = null;
  document.activeElement?.blur?.();
  updateSnippets();
  if (trigger) region("snips")?.querySelector(`[data-trigger="${cssQuoted(trigger)}"]`)?.focus();
}

async function deleteSnippet(trigger) {
  const gone = snippetNamed(trigger);
  if (!gone) return;
  const before = snippetsNow();
  try {
    const response = await sendJson("/api/snippets", "POST", { trigger: gone.trigger, expansion: null });
    S.settings = response.settings || S.settings;
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  Object.assign(S.words, { snipOpen: null, snipSaid: "" });
  document.activeElement?.blur?.();
  updateSnippets();
  didSnippets(before, { said: `Deleted “${gone.trigger}”`, undone: `“${gone.trigger}” is back` });
}

/* ---- what is pressed, typed and sent: each says whether it was one of the page's ---- */

async function wordAction(action, target) {
  const { write, trigger } = target.dataset;
  switch (action) {
    case "word-open":
      openWord(write);
      break;
    case "word-close":
      closeWord();
      break;
    case "word-delete":
      await deleteWord(write);
      break;
    case "undo":
      await takeBack("undo");
      break;
    case "word-list":
      await submitWordList();
      break;
    case "word-clear":
      clearWordField();
      updateWordState();
      break;
    case "word-whole": {
      const word = compact(S.words.text);
      await addWords({ [word]: word }, `Added <b>${esc(word)}</b>.`);
      break;
    }
    case "word-instead": {
      const { text, parts } = S.words;
      const word = readWord(parts ? `${parts.heard}→${parts.write}` : text);
      if (word) await addWords({ [word.phrase]: word.write }, `Now written <b>${esc(word.write)}</b>.`);
      break;
    }
    case "word-from-search":
      Object.assign(S.words, { text: S.dictQuery.trim(), parts: null });
      S.dictQuery = "";
      renderHeader();
      drawWordField("text");
      updateDictionary();
      break;
    case "snip-open":
      S.words.snipOpen = trigger;
      if (!snippetsShown().some((one) => one.trigger === trigger)) {
        S.dictQuery = "";
        renderHeader();
        updateDictionary();
      }
      updateSnippets();
      region("snips")?.querySelector('[data-form="snip-edit"] [name="expansion"]')?.focus();
      break;
    case "snip-copy":
      await copySnippet(trigger);
      break;
    case "snip-adapt":
      openSnippetAdapt(trigger);
      break;
    case "snip-adapt-close":
      closeSnippetAdapt();
      break;
    case "snip-adapt-fill":
      fillSnippetAdapt();
      break;
    case "snip-cancel":
      cancelSnippetDraft();
      break;
    case "snip-close":
      closeSnippet();
      break;
    case "snip-delete":
      await deleteSnippet(trigger);
      break;
    default:
      return false;
  }
  return true;
}

function wordInput(field) {
  const w = S.words;
  const kind = field.dataset.input;
  if (kind === "snip-adapt-text" || kind === "snip-adapt-value") {
    const draft = w.snipAdapt;
    if (!draft || field.disabled) return true;
    draft.version++;
    if (kind === "snip-adapt-text") {
      draft.text = field.value;
      grow(field);
    } else {
      const slot = Number(field.dataset.slot);
      if (Number.isInteger(slot) && slot >= 0 && slot < draft.fields.length) draft.values[slot] = field.value;
    }
    draft.error = "";
    updateSnippetAdapt();
    return true;
  } else if (kind === "word-text") {
    w.text = field.value;
    w.said = "";
    if (ARROW.test(w.text) && !holdsList(w.text) && w.text.split(ARROW)[0].trim()) splitWord();
  } else if (kind === "word-heard" || kind === "word-write") {
    w.parts[kind.slice(5)] = field.value;
  } else if (kind === "snip-trigger" || kind === "snip-text") {
    w.snipSaid = "";
    w.snipVersion++;
    if (w.snipDraft) w.snipDraft[kind === "snip-trigger" ? "trigger" : "expansion"] = field.value;
    if (kind === "snip-text") grow(field);
    updateSnippetState();
    return true;
  } else return false;
  updateWordState();
  return true;
}

// A one-line field drops the ends of pasted lines, and its words would run together.
function pasteWords(event) {
  const field = event.target;
  const text = event.clipboardData?.getData("text/plain") || "";
  if (field.dataset?.input !== "word-text" || !/\n./.test(text.trim())) return;
  event.preventDefault();
  const pairs = text.split(/\r?\n/).map((line) => line.replace(/\t+/, " → ").trim()).filter(Boolean);
  field.value = [field.value.trim(), ...pairs].filter(Boolean).join(", ").slice(0, 20000);
  wordInput(field);
}

const WORD_FORMS = '[data-form="dict"], [data-form="word"], [data-form="snip"], [data-form="snip-edit"], [data-form="snip-adapt"]';

async function wordSubmit(form) {
  const kind = form.dataset.form;
  if (kind === "dict") await submitWord();
  else if (kind === "word") await saveWord(form);
  else if (kind === "snip-adapt") await copySnippetAdapt();
  else {
    const data = new FormData(form);
    const trigger = String(data.get("trigger") || "");
    const expansion = String(data.get("expansion") || "");
    const draft = S.words.snipDraft;
    const version = S.words.snipVersion;
    const there = snippetNamed(trigger);
    const was = kind === "snip-edit" ? form.dataset.offered : "";
    if (there && !sameWord(there.trigger, was)) {
      if (was) showToast(`“${there.trigger}” is another snippet already`, "error");
      return; // said under the field already
    }
    if (!(await saveSnippet(trigger, expansion, { was }))) return;
    // A save finishes after the click. The user may have edited, navigated, or cancelled and
    // started another snippet meanwhile. A response must never replace those newer words.
    const sameFields = !form.querySelector || (form.querySelector('[name="trigger"]')?.value === trigger && form.querySelector('[name="expansion"]')?.value === expansion);
    if (S.page !== "dictionary" || form.isConnected === false || !sameFields || draft !== S.words.snipDraft || version !== S.words.snipVersion || (was && S.words.snipOpen !== was)) {
      showToast(`Saved “${compact(trigger)}”. Your current text is kept.`, "ok", "undo");
      if (S.page === "dictionary") updateSnippetState();
      return;
    }
    if (was) {
      S.words.snipOpen = compact(trigger);
      closeSnippet();
    } else {
      S.words.snipDraft = null;
      S.words.snipSaid = `Added. Say “${esc(compact(trigger))}” to write it. ${undoLink()}`;
      drawSnippetField();
      updateSnippets();
      region("snip-add")?.querySelector('[name="trigger"]')?.focus();
    }
  }
}

function wordKey(event) {
  if (S.page !== "dictionary") return false;
  const { key, target } = event;
  const command = event.metaKey || event.ctrlKey;
  const kind = target.dataset?.input || "";
  const done = (act) => {
    event.preventDefault();
    act();
    return true;
  };
  if (event.isComposing) return false;
  if (kind === "word-text") {
    if (key === "Enter" && command && S.words.text.trim() && !holdsList(S.words.text)) return done(splitWord);
    if (key === "Escape" && S.words.text) return done(() => (clearWordField(), updateWordState()));
    if (key === "Escape") return done(() => target.blur());
  } else if (kind === "word-heard" || kind === "word-write") {
    if (key === "Escape" || (key === "Backspace" && kind === "word-write" && !target.value)) return done(joinWord);
  } else if (kind === "snip-trigger" && key === "Enter" && !command) {
    return done(() => region("snip-add")?.querySelector('[name="expansion"]')?.focus());
  }
  const form = target.closest?.('[data-form="word"], [data-form="snip-edit"], [data-form="snip"], [data-form="snip-adapt"]');
  if (form) {
    if (key === "Escape" && form.dataset.form === "snip-adapt") return done(closeSnippetAdapt);
    if (key === "Escape" && form.dataset.form === "snip" && S.words.snipDraft) return done(cancelSnippetDraft);
    if (key === "Escape" && form.dataset.form !== "snip") return done(form.dataset.form === "word" ? closeWord : closeSnippet);
    if (key === "Enter" && command) return done(() => form.requestSubmit());
    return false;
  }
  if (typesText(target)) return false;
  const row = target.closest?.(".word[data-action]");
  if (!row) return false;
  if (key === "Delete" || key === "Backspace") return done(() => (row.dataset.write !== undefined ? deleteWord(row.dataset.write) : deleteSnippet(row.dataset.trigger)));
  const next = nextWord(row, key);
  if (!next) return false;
  return done(() => {
    row.tabIndex = -1;
    next.tabIndex = 0;
    if (next.dataset.write !== undefined) S.words.at = next.dataset.write;
    next.focus();
  });
}

// The row an arrow key goes to, by where the rows are: they stand in as many columns as fit.
function nextWord(row, key) {
  const rows = [...row.closest(".words").querySelectorAll(".word[data-action]")];
  const at = rows.indexOf(row);
  if (key === "ArrowRight") return rows[at + 1];
  if (key === "ArrowLeft") return rows[at - 1];
  if (key === "Home") return rows[0];
  if (key === "End") return rows[rows.length - 1];
  if (key !== "ArrowDown" && key !== "ArrowUp") return null;
  const down = key === "ArrowDown";
  const { left, top } = row.getBoundingClientRect();
  const beyond = (down ? rows.slice(at + 1) : rows.slice(0, at).reverse()).map((one) => [one, one.getBoundingClientRect()]).filter(([, box]) => (down ? box.top > top + 2 : box.top < top - 2));
  const line = beyond.filter(([, box]) => Math.abs(box.top - beyond[0][1].top) < 2);
  return line.sort(([, a], [, b]) => Math.abs(a.left - left) - Math.abs(b.left - left))[0]?.[0];
}

/* Names that Talkies keeps misspelling (dictionary_offers.py): found in History, on this computer,
   and offered as one short list. */

async function loadMisspelled() {
  if (S.misspelledLoading) return;
  S.misspelledLoading = true;
  try {
    S.misspelled = await getJson("/api/misspelled");
  } catch {
    /* busy: the next status tries again */
  } finally {
    S.misspelledLoading = false;
  }
  if (S.page === "dictionary") updateMisspelled();
  else if (S.page === "insights") updatePage();
}

async function answerMisspelled(payload, done) {
  const before = wordsNow();
  try {
    const response = await sendJson("/api/misspelled", "POST", payload);
    S.misspelled = response;
    S.settings = response.settings || S.settings;
    if (done) didWords(before, { said: done, undone: `${payload.name} is out of your dictionary`, write: payload.name });
  } catch (error) {
    showToast(error.message);
  }
  if (S.page === "dictionary") updateDictionary();
  else if (S.page === "insights") updatePage();
}

function updateMisspelled() {
  const box = region("misspelled");
  if (!box) return;
  const offers = S.misspelled?.offers || [];
  // Drawn again only when the list has changed, so that what is typed or ticked in it stays.
  paint("misspelled", offers.length
    ? `<div class="sh"><h2>Talkies keeps misspelling these</h2></div><div class="grp">${offers.map(misspelledForm).join("")}</div>
      <p class="note">Found in your History, on this computer. Correct the spelling if it is wrong, and leave ticked what should be written so from now on. Nothing changes until you say so.</p>`
    : "");
}

const FORMS_SHOWN = 8;
const alwaysWrite = (name) => `Always write ${esc(firstWords(name.trim(), 32)) || "it"}`;

function misspelledForm(offer) {
  // The rest are folded, and said to be there: the button takes the ticks among them too.
  const rest = offer.forms.slice(FORMS_SHOWN);
  const ticked = rest.filter((form) => !form.ordinary).length;
  const more = rest.length ? `<details><summary>${fmt(rest.length)} more, ${fmt(ticked)} of them ticked to begin with</summary>${misspelledTicks(rest)}</details>` : "";
  const label = offer.source === "guess" ? "Is it spelled so?" : "Write";
  return `<form class="addform missp" data-form="misspelled" data-offered="${esc(offer.name)}">
    <label>${label}<input class="field" name="name" data-input="misspelled-name" maxlength="100" required value="${esc(offer.name)}" autocomplete="off" spellcheck="false"></label>
    <fieldset><legend>When it hears</legend>${misspelledTicks(offer.forms.slice(0, FORMS_SHOWN))}${more}</fieldset>
    <div class="acts"><button type="submit" class="btn pri">${alwaysWrite(offer.name)}</button><button type="button" class="btn" data-action="misspelled-refuse" data-offered="${esc(offer.name)}">Leave it</button></div>
  </form>`;
}

function misspelledTicks(forms) {
  return forms
    .map((form) => `<label class="form-tick"><input type="checkbox" class="check" name="form" value="${esc(form.written)}"${form.ordinary ? "" : " checked"}><span>“${esc(form.written)}” <span class="s">${fmt(form.count)}×${form.ordinary ? " · ordinary words, which a tick would change everywhere" : ""}</span></span></label>`)
    .join("");
}

/* Project names (project_words.py): dictation into a terminal or editor spelled with the names of
   the project it works in. Nothing is read before its folder is allowed here. */

async function loadProjects(revision) {
  S.projectsLoading = true;
  try {
    S.projects = await getJson("/api/project-names");
    S.projectsRevision = revision;
  } catch {
    /* busy: the next status tries again */
  } finally {
    S.projectsLoading = false;
  }
  if (S.page === "dictionary") updateDictionary();
}

async function changeProjects(payload, done) {
  let changed = false;
  try {
    S.projects = await sendJson("/api/project-names", "POST", payload);
    S.projectsRevision = S.projects.revision;
    changed = true;
    if (done) showToast(done);
  } catch (error) {
    showToast(error.message);
  }
  if (S.page === "dictionary") updateDictionary();
  if (showsItem()) updateHistory();
  return changed;
}

const PROJECT_NAMES_READ = "the names of its files, folders, branches and packages, and keeps them in a private file on this computer";

function projectOffer() {
  const offer = S.projects?.offers?.[0];
  if (!offer) return "";
  const button = (folder, rule, label, look = "") =>
    `<button type="button" class="btn${look}" data-action="project-folder" data-folder="${esc(folder)}" data-rule="${rule}">${label}</button>`;
  const only = offer.project !== offer.folder ? button(offer.project, "names", `Only ${esc(offer.name)}`) : "";
  return `<div class="side-note"><p class="note"><b>Use names from ${esc(offer.folder)}?</b> When you dictate into a terminal or editor working there, Talkies spells names as your project does: “auth provider dot tsx” is AuthProvider.tsx. It reads ${PROJECT_NAMES_READ}. No names have been read yet.</p><div class="acts" style="margin:0">${button(offer.folder, "names", "Use them", " pri")}${only}${button(offer.folder, "never", "Don’t use them")}</div></div>`;
}

function updateProjects() {
  const box = region("project-names");
  if (!box) return;
  if (!S.projects) {
    box.innerHTML = "";
    return;
  }
  const folders = S.projects.folders || [];
  const off = S.projects.off || [];
  // The form is drawn once, so that what is being typed in it stays.
  if (!box.innerHTML.trim()) {
    box.innerHTML = `<div class="sh"><h2>Names from your projects</h2></div>
      <div data-region="project-list"></div>
      <form class="grp addform one" data-form="project-folder">
        <label>Add a folder<input class="field" name="folder" maxlength="1000" required placeholder="~/Documents/work" autocomplete="off" spellcheck="false"></label>
        <button type="submit" class="btn">Use its names</button>
      </form>
      <p class="note" data-region="project-note"></p>`;
  }
  const row = ({ folder, rule }) => {
    const choice = (value, label) => `<option value="${value}"${rule === value ? " selected" : ""}>${label}</option>`;
    return `<div class="row"><span class="w">${esc(folder)}</span><span><select class="field sel" data-input="project-rule" data-folder="${esc(folder)}" aria-label="Names used from ${esc(folder)}">${choice("names", "Names of files, branches and packages")}${choice("code", "Those, and names inside the code")}${choice("never", "Not used")}</select></span><button type="button" class="icon-btn" data-action="project-folder" data-folder="${esc(folder)}" aria-label="Remove ${esc(folder)}" title="Remove">${svg("x")}</button></div>`;
  };
  const left = ({ heard, written }) =>
    `<div class="row"><span class="w">“${esc(heard)}”</span><span class="h">Left as you say it, not ${esc(written)}</span><button type="button" class="icon-btn" data-action="project-word" data-heard="${esc(heard)}" aria-label="Write ${esc(written)} again" title="Remove">${svg("x")}</button></div>`;
  const list = folders.map(row).join("") + off.map(left).join("");
  draw(region("project-list"), list ? `<div class="grp dict snips">${list}</div>` : "");
  const kept = S.projects.projects || 0;
  const used = S.projects.used || {};
  draw(region("project-note"), [
    "When you dictate into a terminal or editor working in one of these folders, names are spelled as that project spells them. They stay on this computer.",
    kept ? `Names of ${fmt(kept)} ${plural(kept, "project")} are kept. <button type="button" class="link" data-action="project-clear">Delete them</button>` : "",
    used.dictations ? `They spelled ${fmt(used.names)} ${plural(used.names, "word")} in ${used.dictations === 1 ? "the one dictation" : `${fmt(used.spelled)} of the ${fmt(used.dictations)} dictations`} made there.` : "",
  ].filter(Boolean).join(" "));
}

// In History: which words were written as one of the project's names, each to be left as said.
function projectNote(item) {
  const off = new Set((S.projects?.off || []).map((pair) => pair.heard.toLowerCase()));
  const pairs = projectWords(item);
  if (!pairs.length) return "";
  const rows = pairs
    .map(([heard, written]) => {
      const left = off.has(heard.toLowerCase().split(/\s+/).join(" "));
      const act = left
        ? '<span class="s">Left as you say it from now on</span>'
        : `<button type="button" class="btn" data-action="project-word" data-heard="${esc(heard)}" data-written="${esc(written)}">Don’t do this</button>`;
      return `<div class="learn-row"><span>Wrote <b>${esc(written)}</b> for “${esc(heard)}”</span>${act}</div>`;
    })
    .join("");
  return `<div class="side-note"><p class="note">Spelled as in the project you were working in.</p>${rows}</div>`;
}

function projectWords(item) {
  const pairs = item.metadata?.project_words;
  if (!Array.isArray(pairs) || rewritten(item)) return [];
  return pairs.filter((pair) => Array.isArray(pair) && String(item.text || "").includes(pair[1]));
}
