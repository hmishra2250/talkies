"use strict";

/* Meetings: the live transcript, the user's notes, and Ask Claude/ChatGPT */

const ASK = [
  ["catch_up", "Catch me up"],
  ["reply", "Suggest a reply"],
  ["explain", "Explain terms"],
  ["decisions", "Decisions & actions"],
  ["follow_up", "Draft follow-up"],
];
const RECENT_MEETING_MS = 3 * 3600 * 1000;
// As MEETING_NOTES_CHARS in daemon.py, which refuses longer notes rather than cut them.
const NOTES_MAX_CHARS = 100000;

function meetingKind() {
  if (S.live?.active) return "live";
  if (S.live?.finishing) return "finishing";
  const last = S.meetings?.[0];
  if (last?.status === "failed") return "failed";
  return last && Date.now() - new Date(last.created_at).getTime() < RECENT_MEETING_MS ? "after" : "idle";
}

// A new meeting gets a new layout. Live privacy controls update in their own region so notes
// and chat fields stay in place while their privacy choices change.
function meetingShape() {
  const kind = meetingKind();
  const never = Boolean(S.settings?.switches?.never_send);
  if (kind === "live" || kind === "finishing") return `${kind} ${S.live.started_at}`;
  if (kind === "failed") return `failed ${S.meetings[0].id}`;
  if (kind !== "after") return kind;
  const last = S.meetings[0];
  return `after ${last.id} ${Boolean(last.metadata?.private)} ${never}`;
}

function privateSwitch(on, id) {
  return `<button type="button" class="chip priv" data-action="private" data-on="${on ? "1" : ""}"${id != null ? ` data-id="${id}"` : ""} aria-pressed="${on}" title="What is private is never handed to Claude, ChatGPT or other assistants">${on ? "Private" : "Make private"}</button>`;
}

function askPanel(title) {
  const live = S.live?.active;
  const last = S.meetings?.[0];
  const isPrivate = live ? S.live.private : Boolean(last?.metadata?.private);
  if (isPrivate) {
    return `<div class="sh"><h2>${title}</h2></div><div class="grp pad"><div class="panel-h"><span class="note" style="margin:0">This meeting is private, so Talkies won’t hand it to Claude, ChatGPT or other assistants.${(localNotes() || nobodyAnswers()) && !live ? " You can still write up notes on this computer." : ""}</span>${privateSwitch(true, live ? null : last?.id)}</div>
      ${!live && (localNotes() || nobodyAnswers()) ? writeUpRow(last?.id ?? null, { privateOnly: true }) : ""}</div>`;
  }
  // After the meeting, Ask and Copy name the meeting shown, not "the newest recording".
  const which = !live && last ? ` data-id="${last.id}"` : "";
  if (S.settings?.switches?.never_send) {
    return `<div class="sh"><h2>${title}</h2></div><div class="grp pad"><div class="panel-h"><span class="note" style="margin:0">“Never send anything” is on, so Talkies won’t hand this meeting to an assistant. You can still copy its transcript${!live && localNotes() ? ` or write notes on ${where()}` : ""}.</span>${privateSwitch(false, live ? null : last?.id)}</div>
      ${!live ? writeUpRow(last?.id ?? null) : ""}
      <button type="button" class="btn" data-action="mtg-copy"${which}>${svg("copy")}Copy transcript</button></div>`;
  }
  const seg = [["claude", "Claude"], ["chatgpt", "ChatGPT"]]
    .map(([key, label]) => `<button type="button" data-action="ask-with" data-with="${key}" aria-pressed="${S.askWith === key}">${label}</button>`)
    .join("");
  return `<div class="sh"><h2>${title}</h2></div><div class="grp pad"><div class="panel-h"><span class="seg flat" data-region="ask-with">${seg}</span>${privateSwitch(false, live ? null : last?.id)}</div>
    <div class="ask">${ASK.map(([preset, label]) => `<button type="button" class="btn" data-action="mtg-ask" data-preset="${preset}"${which}>${label}</button>`).join("")}</div>
    ${writeUpRow(S.live?.active ? null : S.meetings?.[0]?.id ?? null, { live: Boolean(S.live?.active) })}
    <div class="acts" style="margin-top:12px"><button type="button" class="btn" data-action="mtg-copy"${which}>${svg("copy")}Copy transcript</button><span class="note" style="margin:0">${mac() ? "or ⌃⌘M pastes it" : "or Ctrl+Super+M pastes it"}</span></div>
    <p class="note">Opens the assistant with the conversation so far. Nothing is sent until you press Return.</p></div>`;
}

/* Just after a call: all that can be asked about it, one press away. Its own page has it too, and
   the list of meetings is what this page is for. */
function afterCall(last) {
  // A chat begun while it recorded goes on here, with what is typed.
  if (S.chat.key.startsWith("live:") && (S.chat.draft || S.chat.thread?.messages?.length)) S.further = last.id;
  const open = S.further === last.id;
  const line = `<p class="further"><button type="button" class="link" data-action="further" data-id="${last.id}" data-focus="further" aria-expanded="${open}">Ask about ${esc(appName(last))}, or write it up${svg("down")}</button></p>`;
  return open ? `${line}${askPanel("Ask about it")}${chatPanel({ transcript_id: last.id }, "Chat about it")}` : line;
}

function mountMeetings() {
  S.mtgShape = meetingShape();
  S.chatTarget = null;
  const chatting = chatFocus();
  const shape = meetingKind();
  const focused = document.activeElement?.dataset?.input === "mtg-notes" ? document.activeElement : null;
  const asking = document.activeElement?.dataset?.input === "ask-meetings" ? document.activeElement : null;
  const top = `<div class="head"><p class="lead" data-region="mtg-cap"></p><span class="acts" data-region="mtg-acts"></span></div>`;
  const past = `<div data-region="mtg-analysis"></div><h2 class="sr-only">Past meetings</h2><div class="mtg-past" data-region="mtg-past"></div>`; // by day, as History is
  if (shape === "finishing") {
    nodes.page.innerHTML = `${top}<div class="mtg"><div><div class="sh"><h2 data-region="mtg-title"></h2><span class="aside" data-region="mtg-clock"></span></div><div class="grp pad">${liveTranscriptStatus("mtg")}<div class="lines" data-region="mtg-lines"></div></div></div></div>${past}`;
  } else if (shape === "live") {
    nodes.page.innerHTML = `${top}
      <div class="mtg">
        <div><div class="sh"><h2 data-region="mtg-title"></h2><span class="aside" data-region="mtg-clock"></span></div><div class="grp pad">${liveTranscriptStatus("mtg")}<div class="live-audio-warning" role="status" data-region="live-audio-warning" hidden></div><div class="lines" data-region="mtg-lines"></div></div><p class="note">${helpLink("more-captions", "Read it in two languages")}</p></div>
        <div><div data-region="mtg-brief"></div><div data-region="mtg-speakers"></div><div data-region="mtg-assist">${askPanel("Ask about this meeting")}</div>${chatPanel({ started_at: S.live.started_at }, "Chat about this meeting")}
          <div class="sh"><h2>My notes</h2></div><textarea class="field notes" data-input="mtg-notes" maxlength="${NOTES_MAX_CHARS}" placeholder="Jot points as you go. They’re saved with the meeting and included when you ask." spellcheck="true"></textarea>
        </div>
      </div>${askMeetingsPanel()}${past}`;
    const box = nodes.page.querySelector('[data-input="mtg-notes"]');
    if (box) {
      // What this page typed and the service doesn't have yet wins over the service's copy.
      box.value = notesDraft?.meeting === S.live.started_at ? notesDraft.text : S.live?.notes || "";
      if (focused) {
        box.focus();
        box.setSelectionRange(focused.selectionStart, focused.selectionEnd);
      }
    }
  } else {
    const last = S.meetings?.[0];
    nodes.page.innerHTML = `${top}<div data-region="sound-check">${soundCheckPanel()}</div>${askMeetingsPanel()}<div data-region="mtg-idle"></div><div data-region="mtg-keep"></div>${shape === "failed" ? `<div class="grp pad"><h2>The last meeting wasn’t written</h2><p>${keptSound(last)}</p><button type="button" class="btn pri" data-action="open-item" data-id="${last.id}">${last.audio_path ? "Listen or try again" : "See why"}</button></div>` : ""}${shape === "after" ? afterCall(last) : ""}${past}`;
  }
  // The question being typed survives the page being drawn again (a meeting starting, say).
  const question = nodes.page.querySelector('[data-input="ask-meetings"]');
  if (question) {
    question.value = S.askMtg.question;
    if (asking) {
      question.focus();
      question.setSelectionRange(asking.selectionStart, asking.selectionEnd);
    }
  }
  updateMeetings();
  updateChat(chatting);
}

// A backlog is an explicit snapshot. Merely opening Meetings never asks a model to read it.
function updateMeetingAnalysis() {
  const state = S.service?.meeting_analysis;
  const ui = S.meetingAnalysis;
  const preview = ui.preview;
  const error = ui.error ? `<span class="s warn" role="alert">${esc(ui.error)}</span>` : "";
  const button = (action, label, primary = false, disabled = ui.busy) => `<button type="button" class="btn${primary ? " pri" : ""}" data-action="meeting-analysis-${action}"${disabled ? " disabled" : ""}>${label}</button>`;
  let title = "Meeting analysis";
  let detail = "Summaries, decisions and action items. Open a meeting to choose a template or write it up again.";
  let actions = button("preview", ui.busy ? "Checking…" : "Analyze past meetings");
  if (state?.running) {
    title = state.stopping ? "Stopping after this meeting" : "Analyzing meetings";
    detail = `${fmt(state.done || 0)} analyzed · ${fmt(state.failed || 0)} failed · ${fmt(state.skipped || 0)} skipped · ${fmt(state.total || 0)} queued in total. Completed notes are saved.`;
    actions = button("stop", state.stopping ? "Stopping…" : "Stop remaining", false, ui.busy || state.stopping);
  } else if (preview) {
    const count = Number(preview.count || 0);
    const number = `${fmt(count)} ${plural(count, "meeting")}`;
    title = count ? `Analyze ${number}?` : "All caught up";
    if (!count) {
      detail = "Every eligible past meeting already has notes. Open any meeting to write it up again.";
      actions = button("dismiss", "Done");
    } else if (!preview.model) {
      detail = `${number} without notes. Set up a model, then check again to analyze them.`;
      actions = `<button type="button" class="btn" data-action="answerers-open">Set up a model</button>${button("preview", "Check again")}${button("dismiss", "Cancel")}`;
    } else if (preview.model.cloud && S.settings?.switches?.never_send) {
      detail = `“Never send anything” is on. Choose a local model in Meeting notes settings to analyze ${number}.`;
      actions = `<button type="button" class="btn" data-page-link="settings" data-setting="notes_provider">Meeting notes settings</button>${button("dismiss", "Cancel")}`;
    } else {
      const model = preview.model;
      detail = model.cloud
        ? `Sends the transcripts of ${number}, with any notes you typed in them, to ${model.destination || model.server} using ${model.model}. Private meetings and existing notes are skipped.`
        : `Writes notes for ${number} on ${where()} using ${model.model}. Existing notes are kept. You can stop the remaining work at any time.`;
      actions = button("start", ui.busy ? "Starting…" : `Analyze ${number}`, true) + button("dismiss", "Cancel");
    }
  } else if (state?.total) {
    title = "Meeting analysis results";
    detail = `${fmt(state.done || 0)} analyzed · ${fmt(state.failed || 0)} failed · ${fmt(state.skipped || 0)} skipped. Open a meeting to review its notes. Check again to retry meetings without notes.`;
  }
  const failure = !ui.error && state?.error ? `<span class="s warn" role="alert">${esc(state.error)}</span>` : "";
  paint("mtg-analysis", `<div class="grp meeting-analysis"><div class="fr wraps"><span><b>${esc(title)}</b><span class="s" role="status">${esc(detail)}</span>${error}${failure}</span><span class="acts">${actions}</span></div></div>`);
}

async function meetingAnalysisAction(action) {
  const ui = S.meetingAnalysis;
  if (ui.busy) return;
  if (action === "dismiss") {
    ui.preview = null;
    ui.error = "";
    updateMeetingAnalysis();
    return;
  }
  if (action === "start" && (!ui.preview?.model || !ui.preview?.count || (ui.preview.model.cloud && S.settings?.switches?.never_send))) return;
  const body = action === "start"
    ? { action, token: ui.preview.token, ...(ui.preview.model.cloud ? { consent: true } : {}) }
    : { action };
  ui.busy = true;
  ui.error = "";
  updateMeetingAnalysis();
  try {
    const response = await sendJson("/api/meetings/analyze", "POST", body);
    if (action === "preview") ui.preview = response;
    else {
      S.service = { ...S.service, meeting_analysis: response.meeting_analysis };
      ui.preview = null;
    }
  } catch (error) {
    ui.error = error.message;
    // A server may reject an expired snapshot or a provider change. A fresh preview is needed.
    if (action === "start") ui.preview = null;
  } finally {
    ui.busy = false;
    updateMeetingAnalysis();
  }
}
