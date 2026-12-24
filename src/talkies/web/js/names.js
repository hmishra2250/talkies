"use strict";

/* The people a voice can be named after, offered as one types a name (clients.py): those a meeting
   was likely to have (its invitation, what was said in it), then everybody named in others or
   known by voice. A first name or a last one finds them; the arrows and Return choose. A name
   already known is taken in its own spelling, and a first name alone that is one person's is
   offered whole, so that one person doesn't become two. */

S.known = null; // [{ name, meetings }], those in the most meetings first

const NAME_FIELDS = '[data-input="voice-name"], [data-input="live-voice-name"]';
const NAMES_SHOWN = 6;
let knownAt = 0; // when they were last asked for
let nameList = null; // the list while it is open: { field, el, options, on }
let nameTaken = null; // the one last chosen from it, saved already: { field, name }

async function loadKnown() {
  if (Date.now() - knownAt < 60000 && S.known) return;
  knownAt = Date.now();
  try {
    S.known = (await getJson("/api/people/known")).people || [];
  } catch {
    S.known ||= []; // an older service: those of the meeting itself are still offered
  }
}

// Asked for once a card with names is on the page: what it offers may depend on them.
function wantKnown() {
  if (!S.known && !knownAt) loadKnown().then(() => updatePage());
}

/* ---------- who fits ---------- */

// Everybody to offer a voice: { name, why }, the likeliest first, each once.
function namesFor(voice, { voices = {}, calendar, voice_hints: hints } = {}) {
  const found = new Map();
  const add = (name, why) => {
    const key = foldName(name);
    if (key && !found.has(key)) found.set(key, { name, why });
  };
  const here = Object.entries(voices).filter(([key, value]) => key !== voice && value.name).map(([, value]) => value.name);
  const often = new Map((S.known || []).map(({ name, meetings }) => [foldName(name), meetings]));
  const times = (name) => (often.get(foldName(name)) ? `in ${fmt(often.get(foldName(name)))} ${plural(often.get(foldName(name)), "meeting")}` : "");
  const { invited } = invitedNames(calendar, voices);
  for (const name of hints?.[voice]?.names || []) add(name, here.includes(name) ? "already named here" : invited.includes(name) ? "invited" : times(name));
  for (const name of invited) add(name, "invited");
  for (const name of here) add(name, "already named here");
  for (const { name } of S.known || []) add(name, times(name) || "known by voice");
  return [...found.values()];
}

const beginsWord = (name, typed) => typed.split(" ").every((word) => foldName(name).split(" ").some((one) => one.startsWith(word)));

function fitting(names, typed) {
  const asked = foldName(typed);
  if (!asked) return names;
  const fits = names.filter(({ name }) => beginsWord(name, asked));
  return [...fits.filter(({ name }) => foldName(name).startsWith(asked)), ...fits.filter(({ name }) => !foldName(name).startsWith(asked))];
}

// What is offered for a voice with one click (voiceOffer), by the whole name where it is known.
function voiceGuess(voice, value, about) {
  const offer = voiceOffer(voice, value, about.voice_hints, invitedNames(about.calendar, about.voices));
  if (!offer) return wholeName(voice, value, about);
  const whole = wholeName(voice, offer, about);
  return whole ? { ...offer, name: whole.name } : offer;
}

// For a voice called by a first name that is one known person's: the whole name to offer, and why.
function wholeName(voice, value, about) {
  const called = foldName(value.name);
  if (!called || called.includes(" ")) return null;
  const same = namesFor(voice, about).filter(({ name }) => foldName(name).split(" ")[0] === called);
  if (same.length !== 1 || foldName(same[0].name) === called) return null;
  const [{ name, why }] = same;
  const reason = { "already named here": "already named here: that makes them one person", invited: "invited to this meeting", "known by voice": "a voice you named before" }[why];
  return { name, why: reason || `named so ${why}` };
}

/* ---------- the field and its list ---------- */

function nameField(input, voice, value, label, startedAt = null) {
  return `<input class="field" name="name" data-input="${input}" data-voice="${esc(voice)}"${startedAt ? ` data-started-at="${esc(startedAt)}"` : ""} value="${esc(value.name || "")}" placeholder="Name" maxlength="60" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="names" aria-label="Name for ${esc(label)}" autocomplete="off" autocapitalize="words" spellcheck="false">`;
}

const namesAbout = (field) => (field.dataset.input === "live-voice-name" ? S.live : shownItem()?.metadata) || {};

function openNames(field) {
  const typed = field.value.trim();
  const fits = fitting(namesFor(field.dataset.voice, namesAbout(field)), typed).filter(({ name }) => name !== typed);
  if (!fits.length) {
    closeNames();
    return;
  }
  const options = fits.slice(0, NAMES_SHOWN);
  // A whole first or last name that is one person's: Return takes them, and whoever is called just
  // that is one arrow away. "Ana" may still be somebody new beside the Anabel one knows.
  const only = fits.length === 1 && foldName(fits[0].name).split(" ").includes(foldName(typed));
  if (only) options.push({ name: typed, why: "", just: true });
  if (nameList?.field !== field) closeNames();
  const el = nameList?.el || document.createElement("div");
  if (!nameList) {
    Object.assign(el, { id: "names", className: "names" });
    el.setAttribute("role", "listbox");
    el.setAttribute("aria-label", "People you know");
    // Pressed, it must not take the cursor out of the field, which would save what is typed so far.
    el.addEventListener("pointerdown", (event) => event.preventDefault());
    el.addEventListener("mousedown", (event) => event.preventDefault());
    el.addEventListener("click", (event) => {
      const chosen = event.target.closest('[role="option"]');
      if (chosen) takeName(Number(chosen.dataset.n), { go: true });
    });
    document.body.append(el);
  }
  nameList = { field, el, options, on: -1 };
  el.innerHTML = options.map(({ name, why, just }, n) => `<div role="option" id="name-${n}" data-n="${n}" aria-selected="false">${just ? `<span>Just “${esc(name)}”</span>` : `<b>${esc(name)}</b>`}${why ? `<small>${esc(why)}</small>` : ""}</div>`).join("");
  const box = field.getBoundingClientRect();
  const { height } = el.getBoundingClientRect();
  const width = Math.max(box.width, 230);
  el.style.width = `${width}px`;
  el.style.left = `${Math.max(8, Math.min(box.left, window.innerWidth - width - 8))}px`;
  el.style.top = `${box.bottom + 4 + height > window.innerHeight - 8 ? Math.max(8, box.top - height - 4) : box.bottom + 4}px`;
  field.setAttribute("aria-expanded", "true");
  if (only) onName(0);
}

function onName(n) {
  nameList.on = n;
  [...nameList.el.children].forEach((one, i) => one.setAttribute("aria-selected", String(i === n)));
  if (n < 0) nameList.field.removeAttribute("aria-activedescendant");
  else nameList.field.setAttribute("aria-activedescendant", `name-${n}`);
}

function closeNames() {
  if (!nameList) return;
  nameList.el.remove();
  nameList.field.setAttribute("aria-expanded", "false");
  nameList.field.removeAttribute("aria-activedescendant");
  nameList = null;
}

// ``go``: as Return does after it, on to the next voice.
function takeName(n, { go = false } = {}) {
  const { field, options } = nameList;
  field.value = options[n].name;
  closeNames();
  field.dispatchEvent(new Event("change", { bubbles: true })); // set by itself, no browser says so
  nameTaken = { field, name: field.value };
  if (go) field.form?.requestSubmit?.();
}

document.addEventListener("focusin", (event) => {
  if (event.target.matches?.(NAME_FIELDS)) loadKnown();
});
document.addEventListener("focusout", (event) => {
  if (nameList?.field === event.target) closeNames();
});
document.addEventListener("input", (event) => {
  const field = event.target;
  if (!field.matches?.(NAME_FIELDS)) return;
  nameTaken = null;
  if (field.value.trim()) openNames(field);
  else closeNames();
  if (!S.known) loadKnown().then(() => document.activeElement === field && field.value.trim() && openNames(field));
});
window.addEventListener("resize", closeNames);
document.addEventListener("scroll", (event) => {
  if (nameList && !nameList.el.contains(event.target)) closeNames();
}, true);

// A name that is known but for its capitals is that person's; one already taken from the list is
// not saved again as the field is left.
document.addEventListener("change", (event) => {
  const field = event.target;
  if (!field.matches?.(NAME_FIELDS)) return;
  if (nameTaken?.field === field && nameTaken.name === field.value) {
    event.stopImmediatePropagation();
    return;
  }
  const typed = foldName(field.value);
  const known = typed && namesFor(field.dataset.voice, namesAbout(field)).find(({ name }) => foldName(name) === typed);
  if (known) field.value = known.name;
}, true);

document.addEventListener("keydown", (event) => {
  const field = event.target;
  if (!field.matches?.(NAME_FIELDS) || event.isComposing || event.metaKey || event.ctrlKey) return;
  if (!nameList) {
    if (event.key !== "ArrowDown") return;
    event.preventDefault();
    openNames(field);
    if (nameList && nameList.on < 0) onName(0);
    return;
  }
  const last = nameList.options.length - 1;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const { on } = nameList;
    onName(event.key === "ArrowDown" ? (on >= last ? 0 : on + 1) : on <= 0 ? last : on - 1);
  } else if (event.key === "Enter" && nameList.on >= 0) {
    takeName(nameList.on); // and the form goes on by itself, as after any Return
  } else if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation(); // the list alone, not the field or the page
    closeNames();
  }
}, true);
