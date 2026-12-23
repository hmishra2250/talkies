"use strict";

/* Dictionary */

function updateDictionary() {
  const list = region("dict");
  if (!list) return;
  const suggested = region("app-learned");
  if (suggested) suggested.innerHTML = projectOffer() + appLearnedCard();
  updateProjects();
  const all = S.settings?.replacements || [];
  region("dict-cap").textContent = all.length ? `${fmt(all.length)} ${plural(all.length, "word")}` : "";
  const q = S.dictQuery.trim().toLowerCase();
  const items = q
    ? all.filter((r) => `${r.phrase} ${r.replacement}`.toLowerCase().includes(q))
    : all;
  if (!items.length) {
    list.innerHTML = `<div class="grp"><p class="empty">${all.length ? "Nothing matches." : "No words yet. Add a name or term Talkies gets wrong, and it’s spelled your way from then on."}</p></div>`;
    return;
  }
  list.innerHTML = `<div class="grp dict"><div class="row hdr"><span>Write</span><span>When it hears</span><span class="u">Used</span><span></span></div>${items
    .map(
      (r) =>
        `<div class="row"><span class="w">${esc(r.replacement)}</span><span class="h">${r.phrase === r.replacement ? "Close spellings" : `“${esc(r.phrase)}”`}</span><span class="u">${fmt(r.used || 0)}×</span><button type="button" class="icon-btn" data-action="dict-remove" data-phrase="${esc(r.phrase)}" aria-label="Remove ${esc(r.replacement)}" title="Remove">${svg("x")}</button></div>`,
    )
    .join("")}</div>`;
}

function updateSnippets() {
  const list = region("snips");
  if (!list) return;
  const all = S.settings?.snippets || [];
  if (!all.length) {
    list.innerHTML = "";
    return;
  }
  list.innerHTML = `<div class="grp dict snips"><div class="row hdr"><span>When you say</span><span>Talkies writes</span><span></span></div>${all
    .map(
      (s) =>
        `<div class="row"><span class="w">“${esc(s.trigger)}”</span><span class="h x">${esc(s.expansion)}</span><button type="button" class="icon-btn" data-action="snip-remove" data-trigger="${esc(s.trigger)}" aria-label="Remove ${esc(s.trigger)}" title="Remove">${svg("x")}</button></div>`,
    )
    .join("")}</div>`;
}

async function updateSnippet(trigger, expansion) {
  const state = region("snip-state");
  try {
    const response = await sendJson("/api/snippets", "POST", { trigger, expansion });
    S.settings = response.settings || S.settings;
    if (state) state.textContent = expansion ? `Saying “${trigger}” now writes it` : "Removed";
    updateSnippets();
    return true;
  } catch (error) {
    if (state) state.textContent = error.message;
    return false;
  }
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
  try {
    S.projects = await sendJson("/api/project-names", "POST", payload);
    S.projectsRevision = S.projects.revision;
    if (done) showToast(done);
  } catch (error) {
    showToast(error.message);
  }
  if (S.page === "dictionary") updateDictionary();
  if (S.page === "history") updateHistory();
}

const PROJECT_NAMES_READ = "the names of its files, folders, branches and packages, which stay on this computer";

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
  const folders = S.projects?.folders || [];
  const off = S.projects?.off || [];
  if (!folders.length && !off.length) {
    box.innerHTML = "";
    return;
  }
  const row = ({ folder, rule }) => {
    const choice = (value, label) => `<option value="${value}"${rule === value ? " selected" : ""}>${label}</option>`;
    return `<div class="row"><span class="w">${esc(folder)}</span><span><select class="field sel" data-input="project-rule" data-folder="${esc(folder)}" aria-label="Names used from ${esc(folder)}">${choice("names", "Names of files, branches and packages")}${choice("code", "Those, and names inside the code")}${choice("never", "Not used")}</select></span><button type="button" class="icon-btn" data-action="project-folder" data-folder="${esc(folder)}" aria-label="Remove ${esc(folder)}" title="Remove">${svg("x")}</button></div>`;
  };
  const left = ({ heard, written }) =>
    `<div class="row"><span class="w">“${esc(heard)}”</span><span class="h">Left as you say it, not ${esc(written)}</span><button type="button" class="icon-btn" data-action="project-word" data-heard="${esc(heard)}" aria-label="Write ${esc(written)} again" title="Remove">${svg("x")}</button></div>`;
  const kept = S.projects.projects || 0;
  box.innerHTML = `<div class="sh"><h2>Names from your projects</h2></div>
    <div class="grp dict snips">${folders.map(row).join("")}${off.map(left).join("")}</div>
    <p class="note">When you dictate into a terminal or editor working in one of these folders, names are spelled as that project spells them. They stay on this computer. ${kept ? `Names of ${fmt(kept)} ${plural(kept, "project")} are kept. <button type="button" class="link" data-action="project-clear">Delete them</button>` : ""}</p>`;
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
