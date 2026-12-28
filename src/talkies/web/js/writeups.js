"use strict";

/* Write-ups: notes for a meeting from a local model, or handed to Claude or ChatGPT */

function writeUpRow(id, { live = false, privateOnly = false } = {}) {
  const templates = S.templates.length ? S.templates : [{ id: "general", label: "General" }];
  const option = (t) => `<option value="${esc(t.id)}"${t.id === S.template ? " selected" : ""}>${esc(t.label)}</option>`;
  const own = templates.filter((t) => t.builtin === false);
  const select = `<select class="field sel" data-input="wu-template" aria-label="Kind of meeting">${templates
    .filter((t) => t.builtin !== false)
    .map(option)
    .join("")}${own.length ? `<optgroup label="Your templates">${own.map(option).join("")}</optgroup>` : ""}</select>`;
  // Nothing here can write them yet: the way to that comes first (notes-here.js).
  if (id != null && !live && nobodyAnswers()) return hereFirst(id, select, { privateOnly, shut: Boolean(S.settings?.switches?.never_send) });
  const writing = id != null && S.writing.includes(id);
  const at = id != null ? ` data-id="${id}"` : "";
  // The model that writes them here: on this computer, or a subscription CLI (never for a
  // private or discarded meeting, which the service refuses to send anyway).
  const cloud = Boolean(S.notesModel?.cloud);
  const shut = Boolean(S.settings?.switches?.never_send);
  const named = cloud ? S.notesModel.server : mac() ? "This Mac" : "This computer";
  const title = cloud ? `${S.notesModel.model} via ${S.notesModel.server}: sends the transcript to ${S.notesModel.destination}` : `${S.notesModel?.model} via ${S.notesModel?.server}`;
  const local = S.notesModel && !live && !(cloud && (privateOnly || shut))
    ? `<button type="button" class="btn pri" data-action="write-up" data-with="local"${at}${writing ? " disabled" : ""} title="${esc(title)}">${writing ? "Writing up…" : esc(named)}</button>`
    : "";
  // Nothing may be sent: neither is offered. Else it is said that they are given the transcript.
  const handoff = privateOnly || shut ? "" : `<span class="wu-out"><span class="note">${local ? "or, sending the transcript, with" : "by sending the transcript to"}</span><span class="wu-two">${[["claude", "Claude", "Anthropic"], ["chatgpt", "ChatGPT", "OpenAI"]]
    .map(([key, label, company]) => `<button type="button" class="btn" data-action="write-up" data-with="${key}"${at} title="Gives ${company} the whole transcript">${label}</button>`)
    .join("")}</span></span>`;
  if (!local && !handoff) return shut && !privateOnly ? `<div class="writeup"><span class="note">Notes need a model on ${where()}, as “Never send anything” is on.</span><button type="button" class="btn" data-action="answerers-open" data-focus="answerers-open">Set it up</button></div>` : "";
  return `<div class="writeup"><span class="wu-in"><span class="note">Write up</span>${select}<span class="note">notes${local ? " with" : ""}</span>${local}</span>${handoff}</div>`;
}

/* Notes can be written up without the meeting leaving this computer. */
function localNotes() {
  return Boolean(S.notesModel && !S.notesModel.cloud);
}

/* A little Markdown, for write-ups: headings, bold, bullets and checklists. Escaped first.
   ``unit``: draws the words of a line in its own way (proof.js), with what goes under them.
   ``group``: the user's own lines a list item stands under (typed.js), "" for none.
   ``tick``: the box of a to-do that can be ticked where it stands; else it only says how it is.
   ``edit``: a line's field, { instead } of its words or { under } it (writeup-edit.js); each line
   then says which it is, for the pointer and the keys to come to. */
function markdown(text, unit = null, group = null, tick = null, edit = null) {
  const inline = (line) => esc(line).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const out = [];
  let list = false;
  for (const [at, raw] of String(text || "").split("\n").entries()) {
    const line = raw.trimEnd().replace(/^_(.+)_$/, "$1");
    const { instead = "", under = "" } = edit?.(at, raw) || {};
    const number = edit ? ` data-at="${at}" tabindex="-1"` : "";
    const item = line.match(/^\s*[-*] (?:\[( |x|X)\] )?(.*)$/);
    if (item) {
      if (!list) out.push("<ul>");
      list = true;
      const ticked = item[1] !== " ";
      const box = item[1] === undefined ? "" : tick ? tick(at, item[2], ticked) : `<span class="box${ticked ? " on" : ""}"></span>`;
      const own = instead ? null : unit?.(at, item[2], inline);
      const said = instead || inline(item[2]);
      const drawn = `<li${box ? ' class="todo"' : ""}${number}>${box}${own ? `<div class="pf-in">${own.words}${own.card}</div>` : box && edit ? `<div class="pf-in">${said}</div>` : said}</li>${under ? `<li class="we-new">${under}</li>` : ""}`;
      const above = group?.(at);
      out.push(above ? `<li class="ty">${above}<ul>${drawn}</ul></li>` : drawn);
      continue;
    }
    if (list) out.push("</ul>");
    list = false;
    const heading = line.match(/^#{1,6} (.*)$/);
    if (heading) out.push(`<h4${number}>${instead || inline(heading[1])}</h4>`);
    else if (line.trim()) {
      const own = instead ? null : unit?.(at, line, inline);
      out.push(own ? `<p${number}>${own.words}</p>${own.card}` : `<p${number}>${instead || inline(line)}</p>`);
    }
    if (under) out.push(`<p class="we-new">${under}</p>`);
  }
  if (list) out.push("</ul>");
  return out.join("");
}

async function setPrivate(target) {
  const body = { private: !target.dataset.on };
  if (target.dataset.id) body.transcript_id = Number(target.dataset.id);
  // The meeting being recorded, as this page knows it: the service refuses if another has
  // started since. Notes still being typed are saved first, as the page redraws below.
  else if (S.live?.started_at) body.started_at = S.live.started_at;
  await saveMeetingNotes();
  let pages;
  try {
    ({ pages } = await sendJson("/api/meeting/private", "POST", body));
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  const said = (on) => (on ? "Private: kept away from AI assistants" : "Can be shared with assistants again");
  const put = (on) => async () => {
    await sendJson("/api/meeting/private", "POST", { ...body, private: on });
    await sawPrivate(body.transcript_id, on);
  };
  await sawPrivate(body.transcript_id, body.private);
  did({ item: body.transcript_id, said: `${said(body.private)}${pages ? "." : ""}${pagesSaid(pages)}`, undone: said(!body.private), back: put(!body.private), again: put(body.private) });
}

async function sawPrivate(id, on) {
  if (id) {
    // The privacy write has succeeded. Clear previews even if its follow-up read fails.
    const item = knownItem(id) || S.recent?.find((one) => one.id === id);
    if (item) replaceItem({ ...item, metadata: { ...item.metadata, private: on } });
    else {
      forgetPin(id);
      forgetListeningPlace(id);
    }
    homeAsked++;
    S.recall = null;
    await refreshWritten([id]);
  }
  if (S.page === "meetings") {
    await Promise.all([loadLive(), loadMeetings()]);
    mountMeetings();
  }
}

async function writeUp(target) {
  if (asksToReplace(knownItem(Number(target.dataset.id)), target)) return;
  const body = { template: S.template, ...(target.dataset.sure ? { replace: true } : {}) };
  if (target.dataset.id) body.transcript_id = Number(target.dataset.id);
  if (target.dataset.with !== "local") body.assistant = target.dataset.with;
  try {
    const response = await sendJson("/api/meeting/write-up", "POST", body);
    if (response.writing) {
      S.writing = [...new Set([...S.writing, response.transcript_id])];
      if (knownItem(response.transcript_id)?.metadata?.summary) rewrote.add(response.transcript_id);
      replaceAsked = null;
      showToast(`Writing up notes with ${response.model.model}. They appear here when ready.`);
      updatePage();
    }
  } catch (error) {
    showToast(error.message, "error");
  }
}
