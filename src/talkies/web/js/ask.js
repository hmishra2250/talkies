"use strict";

/* Ask about your meetings: a question answered from past meetings by the model that writes up
   notes, citing the meetings it used. Private meetings are never searched. */

function askMeetingsPanel() {
  // Hidden until there is a past meeting to ask about (updateMeetings).
  return `<div data-region="ask-panel" hidden><div class="sh"><h2>Ask about your meetings</h2></div><div class="grp pad">
    <form class="askq" data-form="ask-meetings"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="What did we decide about the launch date?" aria-label="Ask about your meetings" autocomplete="off" spellcheck="true"><span data-region="ask-go"></span></form>
    <div data-region="ask-answer" aria-live="polite"></div></div></div>`;
}

// Who answers, as the page knows before asking: the model on this computer, a subscription CLI
// (where the excerpts go, as Settings said when it was chosen), or nobody yet.
function askWho() {
  const model = S.notesModel;
  if (!model) {
    return `To ask about your meetings, run Ollama or LM Studio on ${where()}, or choose Claude Code or Codex for meeting notes in ${pageLabel("settings")}.`;
  }
  if (model.cloud) {
    return `Answered by ${model.model}. Excerpts from the matching meetings are sent to ${model.destination} (${model.model}) when you ask. Private meetings are never searched.`;
  }
  return `Answered by ${model.model} on ${where()}. Private meetings are never searched.`;
}

function askSources(sources) {
  return `<div class="grp srcs">${sources
    .map((source) => {
      const what = [meetingTitle(source), source.duration_seconds ? fmtSeconds(source.duration_seconds) : ""].filter(Boolean).join(", ");
      return `<button type="button" class="row" data-action="open-item" data-id="${source.id}"><span><span class="say"><b class="ref">${esc(source.ref)}</b>${esc(source.text || "No speech")}</span><span class="app-n">${esc(what)}</span></span><span class="tm">${esc(shortWhen(source.created_at))}</span></button>`;
    })
    .join("")}</div>`;
}

// The answer, with each [M1] a button that opens the meeting it names. A reference to a meeting
// it wasn't given stays as text.
function askAnswer(result) {
  const byRef = new Map((result.sources || []).map((source) => [source.ref, source]));
  return markdown(result.answer).replace(/\[(M\d+)\]/g, (whole, ref) => {
    const source = byRef.get(ref);
    if (!source) return whole;
    return `<button type="button" class="cite" data-action="open-item" data-id="${source.id}" title="Open the meeting from ${esc(shortWhen(source.created_at))}">${ref}</button>`;
  });
}

function updateAskMeetings() {
  const go = region("ask-go");
  const out = region("ask-answer");
  const { phase, result, error } = S.askMtg;
  const busy = phase === "searching" || phase === "asking";
  if (go) go.innerHTML = `<button type="submit" class="btn pri"${busy ? " disabled" : ""}>${busy ? "Asking…" : "Ask"}</button>`;
  if (!out) return;
  const name = result?.model?.model || S.notesModel?.model || "the model";
  if (phase === "searching") {
    out.innerHTML = `<p class="note">Searching your meetings…</p>`;
  } else if (phase === "asking") {
    const count = result.sources.length;
    out.innerHTML = `<p class="note">Asking ${esc(name)} about ${count} ${plural(count, "meeting")}…${result.consent ? ` ${esc(result.consent)}` : ""}</p>${askSources(result.sources)}`;
  } else if (phase === "error") {
    out.innerHTML = `<p class="note err">${esc(error)}</p>`;
  } else if (phase === "done" && result?.no_match) {
    out.innerHTML = `<p class="note">${esc(result.message)}</p>`;
  } else if (phase === "done" && result) {
    const count = result.sources.length;
    out.innerHTML = `<div class="summary answer">${askAnswer(result)}</div><p class="note">Answered by ${esc(name)} from ${count} ${plural(count, "meeting")}.</p>${askSources(result.sources)}`;
  } else {
    out.innerHTML = `<p class="note">${esc(askWho())}</p>`;
  }
}

async function askMeetings() {
  const question = S.askMtg.question.trim();
  if (!question || S.askMtg.phase === "searching" || S.askMtg.phase === "asking") return;
  const set = (state) => {
    S.askMtg = { ...S.askMtg, ...state };
    if (S.page === "meetings") updateAskMeetings();
  };
  set({ phase: "searching", result: null, error: "" });
  try {
    // First which meetings, and who they go to, shown while the model answers.
    const found = await sendJson("/api/meetings/ask", "POST", { question, preview: true });
    if (found.no_match) {
      set({ phase: "done", result: found });
      return;
    }
    set({ phase: "asking", result: found });
    set({ phase: "done", result: await sendJson("/api/meetings/ask", "POST", { question }) });
  } catch (error) {
    set({ phase: "error", error: error.message });
  }
}
