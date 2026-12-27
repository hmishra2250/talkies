"use strict";

/* Ask about your meetings: a question answered from past meetings by the model that writes up
   notes. What it says is checked against what it was sent (ask.py): each citation is a line of a
   transcript, shown with who said it and when, and opens the meeting there, playing from that
   moment if its recording was kept. Private meetings are never searched. */

// With a folder chosen on the page, only what is in it is searched and sent (clients.js).
const askIn = () => (folderShown() ? { folder: S.mtgIn.id } : {});
const askTitle = () => (folderShown() ? `Ask your meetings in ${folderShown().name}` : "Ask about your meetings");

let askTurn = 0; // a question whose folder isn't the one chosen any more has no answer here

function askAnew() {
  askTurn += 1;
  S.askMtg = { ...S.askMtg, phase: "", result: null, error: "" };
}

function askMeetingsPanel() {
  // Hidden until there is a past meeting to ask about (updateMeetings).
  return `<div data-region="ask-panel" hidden><div data-region="ask-need" hidden></div><div data-region="ask-have"><div class="sh"><h2 data-region="ask-title">${esc(askTitle())}</h2></div><div class="grp pad">
    <form class="askq" data-form="ask-meetings"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="What did we decide about the launch date?" aria-label="${esc(askTitle())}" autocomplete="off" spellcheck="true"><span data-region="ask-go"></span></form>
    <div data-region="ask-answer" aria-live="polite"></div><div data-region="ask-reach"></div></div></div></div>`;
}

// Who answers, as the page knows before asking: the model on this computer, or a subscription CLI
// (where the excerpts go, as Settings said when it was chosen). Nobody: needModel (answerers.js).
const searchOnly = (model) => Boolean(model?.cloud && S.settings?.switches?.never_send);

function askWho() {
  const model = S.notesModel;
  if (!model) return "";
  const never = `${folderShown() ? `Only meetings in ${folderShown().name} are searched. ` : ""}Private meetings are never searched.`;
  if (searchOnly(model)) return `“Never send anything” is on. Search shows matching lines on ${where()}. ${never}`;
  if (model.cloud) {
    return `Answered by ${model.model}. Excerpts from the matching meetings, with their titles and dates, are sent to ${model.destination} (${model.model}) when you ask. ${never}`;
  }
  return `Answered by ${model.model} on ${where()}. ${never}`;
}

// Which meetings finding by meaning hasn't read, and so finds by their words alone (meaning.py).
function askReach() {
  const state = S.service?.meaning;
  if (!state?.on || !state.ready) return "";
  const said = [];
  if (state.waiting) {
    const one = state.waiting === 1;
    said.push(`${fmt(state.waiting)} ${one ? "meeting is" : "meetings are"} still to be read for their meaning${state.on_battery ? `, once ${where()} is on mains power` : ""}. Until then ${one ? "it is found by its" : "they are found by their"} words alone.`);
  }
  if (state.older) {
    said.push(`Meetings from before the last ${fmt(state.days)} days are found by their words alone, unless you turn on “Reads older meetings too” in ${pageLabel("settings")}.`);
  }
  return said.join(" ");
}

// Meetings shown under an answer or while one is written; the rest wait behind a button.
const ASK_SHOWN = 4;

function askLine(ref) {
  const result = S.askMtg.result;
  const lines = [...(result?.citations || []), ...(result?.sources || []).flatMap((source) => source.lines || [])];
  return lines.find((line) => line.ref === ref) || null;
}

function askSource(id) {
  return (S.askMtg.result?.sources || []).find((source) => source.id === id) || null;
}

// "12:43 Priya"; a line with no time kept is known by its meeting's date.
function lineLabel(line) {
  if (line.start !== null && line.start !== undefined) return `${fmtDur(line.start)}${line.speaker ? ` ${line.speaker}` : ""}`;
  const when = shortWhen(askSource(line.id)?.created_at);
  return line.kind === "notes" ? `Notes, ${when}` : when;
}

// What a written-up line says, without its Markdown.
function lineQuote(line) {
  return line.kind === "notes" ? line.quote.replace(/^\s*(?:[-*]\s+(?:\[[ xX]\]\s*)?|#+\s+)/, "").replace(/\*\*/g, "") : line.quote;
}

function lineOpens(line) {
  if (line.start === null || line.start === undefined) return "Open the meeting at this line";
  return askSource(line.id)?.audio ? "Open the meeting and play from here" : "Open the meeting at this line";
}

// A citation in the answer: a button named by its moment, with the line itself on hover or focus.
function askCite(ref) {
  const line = askLine(ref);
  if (line) {
    const source = askSource(line.id);
    const about = [source ? sourceName(source) : "", source ? shortWhen(source.created_at) : "", line.kind === "notes" ? "from the notes" : ""].filter(Boolean).join(", ");
    return `<span class="cited"><button type="button" class="cite" data-action="cite-open" data-ref="${ref}" aria-label="${esc(`${lineLabel(line)}: ${lineQuote(line)}`)}">${esc(firstWords(lineLabel(line), 32))}</button><span class="cite-pop" aria-hidden="true"><span class="q">${esc(lineQuote(line))}</span><span class="app-n">${esc(about)}</span></span></span>`;
  }
  const source = (S.askMtg.result?.sources || []).find((one) => one.ref === ref);
  if (!source) return "";
  return `<button type="button" class="cite" data-action="open-item" data-id="${source.id}" title="Open this meeting">${esc(shortWhen(source.created_at))}</button>`;
}

function askAnswer(result) {
  return markdown(result.answer)
    .replace(/\[([LM]\d+)\]/g, (whole, ref) => askCite(ref) || whole)
    .replace(/\[no source\]/g, '<span class="nosrc" title="The model gave no line for this">no source</span>');
}

function sourceName(source) {
  return source.title || meetingTitle(source);
}

// The meetings found, each with its lines: those the answer cites, or, until there is an answer,
// those nearest the question.
function askSources(sources, citations = null) {
  const cards = sources.map((source) => {
    const lines = citations ? citations.filter((line) => line.id === source.id && line.quote) : source.lines || [];
    const about = [shortWhen(source.created_at), source.duration_seconds ? fmtSeconds(source.duration_seconds) : ""].filter(Boolean).join(", ");
    return `<div class="src"><button type="button" class="src-h" data-action="open-item" data-id="${source.id}"><b>${esc(sourceName(source))}</b><span class="app-n">${esc(about)}</span></button>${lines
      .map((line) => `<button type="button" class="src-l" data-action="cite-open" data-ref="${line.ref}" title="${lineOpens(line)}"><span class="tm">${esc(lineLabel(line))}</span><span class="q">${esc(lineQuote(line))}</span></button>`)
      .join("")}</div>`;
  });
  const rest = cards.length - ASK_SHOWN;
  const more = rest > 0 ? `<details class="more-srcs"><summary>${rest} more ${plural(rest, "meeting")}</summary>${cards.slice(ASK_SHOWN).join("")}</details>` : "";
  return `<div class="srcs">${cards.slice(0, ASK_SHOWN).join("")}${more}</div>`;
}

function byRank(sources) {
  return [...sources].sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0));
}

// The answer with what it rests on, and what it doesn't said plainly.
function askDone(result, name) {
  const count = result.sources.length;
  const loose = result.loose ? `<p class="note">These lines share few of the words you used, so check that they answer you.</p>` : "";
  if (result.answer === null || result.answer === undefined) {
    // No model to ask: the lines found are still worth having.
    return `<p class="note">${esc(result.missing || "")}${result.missing ? ". " : ""}These lines are the nearest to your question.</p>${loose}${askSources(byRank(result.sources))}`;
  }
  const cited = result.sources.filter((source) => (result.cited || []).includes(source.ref));
  const others = result.sources.filter((source) => !cited.includes(source));
  const warn = [];
  if (result.supported === false) warn.push("This answer points to no line in your meetings, so there is nothing here to check it against.");
  const invented = result.invented?.length || 0;
  if (invented) warn.push(invented === 1 ? "One of its references was to a line it was not given, and is left out." : `${invented} of its references were to lines it was not given, and are left out.`);
  const from = result.todos
    ? `These are the to-dos that your write-ups say are yours. No model was asked, and nothing was sent. Select a time to open the meeting there. <button type="button" class="link" data-page-link="todos">All to-dos</button>`
    : `Answered by ${esc(name)} from ${count} ${plural(count, "meeting")}${result.folder ? ` in ${esc(result.folder)}` : ""}. Select a time to open the meeting there.`;
  return `<div class="summary answer">${askAnswer(result)}</div>${warn.length ? `<p class="note warn">${warn.join(" ")}</p>` : ""}${loose}<p class="note">${from}</p>${cited.length ? askSources(cited, result.citations || []) : askSources(byRank(result.sources))}${cited.length && others.length ? `<details class="more-srcs"><summary>${others.length} more ${plural(others.length, "meeting")} read, not cited</summary>${askSources(byRank(others)).replace('class="srcs"', 'class="srcs in"')}</details>` : ""}`;
}

// The page is drawn again every second or two while it follows a meeting: only what changed is,
// so a citation in focus, or a list opened, stays so.
function setHtml(node, html) {
  if (node.shownHtml === html) return;
  node.innerHTML = html;
  node.shownHtml = html;
}

// Lit once there is a question to send, and somebody to answer it.
function askReady() {
  const go = region("ask-go");
  if (!go) return;
  const busy = S.askMtg.phase === "searching" || S.askMtg.phase === "asking";
  const ready = !busy && S.askMtg.question.trim();
  setHtml(go, `<button type="submit" class="btn${ready || busy ? " pri" : ""}"${ready ? "" : " disabled"}>${busy ? "Asking…" : searchOnly(S.notesModel) ? "Search" : "Ask"}</button>`);
}

// Nobody can answer, and no answer is on the page: one line says so, in place of the box.
const askNeeds = () => nobodyAnswers() && !S.askMtg.phase;

function updateAskMeetings() {
  const need = region("ask-need");
  const have = region("ask-have");
  if (need && have) {
    need.hidden = !askNeeds();
    have.hidden = askNeeds();
    draw(need, askNeeds() ? `<div class="grp need-grp">${needModel()}</div>` : "");
  }
  const title = region("ask-title");
  if (title) setHtml(title, esc(askTitle()));
  nodes.page.querySelector('[data-input="ask-meetings"]')?.setAttribute("aria-label", askTitle());
  const out = region("ask-answer");
  const { phase, result, error } = S.askMtg;
  askReady();
  if (!out) return;
  const reach = region("ask-reach"); // apart from the answer, which stays as it is while this counts
  if (reach) setHtml(reach, askReach() ? `<p class="note">${esc(askReach())}</p>` : "");
  const name = result?.model?.model || S.notesModel?.model || "the model";
  if (phase === "searching") {
    setHtml(out, `<p class="note">Searching your meetings…</p>`);
  } else if (phase === "asking") {
    const count = result.sources.length;
    setHtml(out, `<p class="note">Asking ${esc(name)} about ${count} ${plural(count, "meeting")}…${result.consent ? ` ${esc(result.consent)}` : ""}</p>${askSources(byRank(result.sources))}`);
  } else if (phase === "error") {
    setHtml(out, `<p class="note err">${esc(error)}</p>`);
  } else if (phase === "done" && result?.no_match) {
    setHtml(out, `<p class="note">${esc(result.message)}</p>`);
  } else if (phase === "done" && result) {
    setHtml(out, askDone(result, name));
  } else {
    setHtml(out, `<p class="note">${esc(askWho())}</p>`);
  }
}

// A citation: its meeting, at its line, played from there if the recording was kept.
async function openCited(ref) {
  const line = askLine(ref);
  if (!line) return;
  await openItem(line.id, { start: line.start, end: line.end, speaker: line.speaker, quote: lineQuote(line), kind: line.kind });
  const item = knownItem(line.id);
  if (item?.audio_path && line.start !== null && line.start !== undefined) await playFrom(item, line.start);
}

// Whether a question is about your own to-dos, which no model is asked for. Only the service can
// tell; a question without "I" or "my" isn't, and is not sent to it before its button is pressed.
async function askTodos() {
  const question = S.askMtg.question.trim();
  if (!/\b(I|my)\b/i.test(question)) return false;
  try {
    return Boolean((await sendJson("/api/meetings/ask", "POST", { question, ...askIn(), preview: true })).todos);
  } catch {
    return false; /* the page's own button says why */
  }
}

async function askMeetings() {
  const question = S.askMtg.question.trim();
  if (!question || S.askMtg.phase === "searching" || S.askMtg.phase === "asking") return;
  const asked = { question, ...askIn() };
  const requestedSearch = searchOnly(S.notesModel);
  askTurn += 1;
  const turn = askTurn;
  const set = (state) => {
    if (turn !== askTurn) return;
    S.askMtg = { ...S.askMtg, ...state };
    if (S.page === "meetings") updateAskMeetings();
  };
  set({ phase: "searching", result: null, error: "" });
  try {
    // First which meetings, and who they go to, shown while the model answers.
    const found = await sendJson("/api/meetings/ask", "POST", { ...asked, preview: true });
    if (turn !== askTurn) return; // nothing is sent for a folder that was left
    if (found.no_match || found.missing || found.todos) {
      set({ phase: "done", result: found });
      return;
    }
    // The local preview already contains the matching lines. Recheck after it returns in
    // case the user changed the switch or the service chose a different model.
    if (requestedSearch || searchOnly(found.model || S.notesModel)) {
      const missing = S.settings?.switches?.never_send ? "“Never send anything” is on" : "Searched on this computer";
      set({ phase: "done", result: { ...found, answer: null, missing } });
      return;
    }
    set({ phase: "asking", result: found });
    set({ phase: "done", result: await sendJson("/api/meetings/ask", "POST", asked) });
  } catch (error) {
    set({ phase: "error", error: error.message });
  }
}
