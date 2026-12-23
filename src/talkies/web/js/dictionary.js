"use strict";

/* Dictionary */

function updateDictionary() {
  const list = region("dict");
  if (!list) return;
  const suggested = region("app-learned");
  if (suggested) suggested.innerHTML = appLearnedCard();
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
