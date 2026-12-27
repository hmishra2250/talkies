"use strict";

/* A meeting's chat: questions about one meeting, live or saved, answered by the model that
   writes up notes (Claude Code or Codex keep a session of it; a private meeting only ever goes
   to the model on this computer). One chat is on screen at a time: the Meetings page's, or the
   one of the meeting open in History. */

const CHAT_EMPTY = { key: "", target: null, loaded: false, loadedAt: 0, thread: null, busy: false, model: null, consent: "", consentFor: "", history_note: "", unavailable: "", private: false, draft: "", since: 0, pendingConsent: null, confirmClear: false, error: "" };
let chatTimer = null;
// Bumped when the chat on screen is cleared or replaced: an answer to a question asked before
// then is not drawn into what is there now.
let chatGen = 0;

function chatKey(target) {
  return target?.transcript_id != null ? `id:${target.transcript_id}` : target?.started_at ? `live:${target.started_at}` : "";
}

// The chat's place on a page; what fills it is drawn by updateChat once the page is.
function chatPanel(target, heading) {
  S.chatTarget = target;
  const box = `<div class="chat" data-region="chat" aria-live="polite"></div>`;
  return heading ? `<div data-region="chat-panel"><div class="sh"><h2>${heading}</h2></div><div class="grp pad">${box}</div></div>` : `<div class="sect">Chat about it</div>${box}`;
}

// The question being typed, and whether it had the cursor, before the page is drawn again.
function chatFocus() {
  const box = document.activeElement?.dataset?.input === "chat-q" ? document.activeElement : null;
  return box ? { start: box.selectionStart, end: box.selectionEnd } : null;
}

// Nobody can answer a meeting's chat. For a private one the service says why, as only a model on
// this computer may; for any other the line and its button do (answerers.js).
const chatNeeds = () => Boolean(S.chat.unavailable) && !S.chat.private && nobodyAnswers();

const chatBlocked = () => Boolean(S.settings?.switches?.never_send && (S.chat.model?.cloud || S.chat.pendingConsent));

function chatWho() {
  const c = S.chat;
  if (c.unavailable) return chatNeeds() ? "" : c.unavailable;
  const model = c.model;
  if (!model) return "";
  if (model.cloud) return `Answered by ${model.server || model.model}. The transcript, your notes and your questions go to ${model.destination}.${c.history_note ? ` ${c.history_note}` : ""}`;
  return `Answered by ${model.model} on ${where()}${c.private ? ": this meeting is private, so it doesn’t leave" : ""}.`;
}

function chatMessage(message, index) {
  if (message.role === "you") return `<div class="msg you${message.failed ? " dim" : ""}"><span>${esc(message.text)}</span></div>`;
  if (message.role === "event") return `<p class="note msg-ev${message.error ? " err" : ""}">${esc(message.text)}</p>`;
  const meta = [message.by, message.seconds != null ? `${Math.round(message.seconds)} s` : ""].filter(Boolean).join(", ");
  return `<div class="msg bot"><div class="summary answer">${markdown(message.text)}</div><p class="note msg-meta">${esc(meta)}${meta ? " " : ""}<button type="button" class="link" data-action="chat-copy" data-index="${index}">Copy</button></p></div>`;
}

function chatWaited() {
  return `Thinking… ${Math.max(0, Math.round((Date.now() - S.chat.since) / 1000))} s`;
}

function chatHtml() {
  const c = S.chat;
  if (!c.loaded) return `<p class="note" style="margin:0">Loading the chat…</p>`;
  const blocked = chatBlocked();
  const who = blocked ? "“Never send anything” is on. Choose a model on this computer to chat about this meeting." : chatWho();
  const messages = c.thread?.messages || [];
  const log = messages.map(chatMessage).join("");
  const parts = [`<div class="chat-log" data-region="chat-log">${log}</div>`];
  if (c.busy) parts.push(`<div class="chat-wait"><span class="note" style="margin:0" data-region="chat-wait">${chatWaited()}</span><button type="button" class="btn" data-action="chat-cancel">Cancel</button></div>`);
  if (c.error) parts.push(`<p class="note err">${esc(c.error)}</p>`);
  if (!blocked && c.pendingConsent) {
    parts.push(`<div class="chat-consent"><p class="note" style="margin:0"><b>${esc(c.consent)}</b></p><div class="acts" style="margin:8px 0 0"><button type="button" class="btn pri" data-action="chat-consent">Send</button><button type="button" class="btn" data-action="chat-consent-cancel">Cancel</button></div></div>`);
  }
  if (!blocked && !c.unavailable) {
    const off = c.busy || c.pendingConsent ? " disabled" : "";
    parts.push(`<div class="ask chat-starters">${ASK.map(([preset, label]) => `<button type="button" class="chip" data-action="chat-ask" data-preset="${preset}"${off}>${label}</button>`).join("")}</div>`);
    parts.push(`<form class="askq" data-form="chat"><input class="field" name="question" data-input="chat-q" maxlength="2000" placeholder="Ask about this meeting" aria-label="Ask about this meeting" autocomplete="off" spellcheck="true"><button type="submit" class="btn pri"${off}>Send</button></form>`);
  }
  const clear = messages.length
    ? c.confirmClear
      ? `<span class="acts" style="margin:0"><span class="note" style="margin:0">Delete this chat from this computer? Talkies also tries to delete its local Claude Code or Codex sessions. It can’t recall anything already sent.</span><button type="button" class="btn" data-action="chat-clear-yes">Delete</button><button type="button" class="btn" data-action="chat-clear-no">Keep</button></span>`
      : `<button type="button" class="link" data-action="chat-clear">Clear chat</button>`
    : "";
  if (chatNeeds()) parts.push(needModel());
  if (who || clear) parts.push(`<div class="chat-foot"><span class="note" style="margin:0">${esc(who)}</span>${clear}</div>`);
  return parts.join("");
}

// Draws the chat when it changed (not on every poll: the question being typed keeps its cursor),
// and loads it when the page now shows another meeting's.
function updateChat(focus = null) {
  const box = region("chat");
  if (!box || !S.chatTarget) return;
  // A first-use prompt cannot survive a change to local-only operation. Keep its draft.
  if (S.settings?.switches?.never_send) S.chat.pendingConsent = null;
  const key = chatKey(S.chatTarget);
  if (S.chat.key !== key) {
    window.clearTimeout(chatTimer);
    chatGen += 1;
    // The meeting being recorded was saved: the same chat, so what was typed (or waits for
    // consent) stays.
    const saved = S.chat.key.startsWith("live:") && key.startsWith("id:");
    const kept = saved ? { draft: S.chat.draft, pendingConsent: S.chat.pendingConsent, consent: S.chat.consent, consentFor: S.chat.consentFor } : {};
    S.chat = { ...CHAT_EMPTY, ...kept, key, target: S.chatTarget };
    loadChat();
  } else if (S.chat.loaded && !S.chat.busy && Date.now() - S.chat.loadedAt > (S.chat.unavailable || S.chat.private ? 5000 : 15000)) {
    loadChat(); // made private (or not) elsewhere, or a local model started: who answers now
  }
  // The Meetings page says it once, where its own question would be asked.
  const panel = region("chat-panel");
  const asks = region("ask-panel");
  if (panel) panel.hidden = chatNeeds() && !S.chat.thread?.messages?.length && Boolean(asks && !asks.hidden) && askNeeds();
  const html = chatHtml();
  box.dataset.nobody = S.chat.loaded && S.chat.unavailable && !S.chat.thread?.messages?.length ? "1" : "";
  const same = box.dataset.html === html && box.dataset.key === key;
  if (same && !focus) return;
  const typing = focus || chatFocus();
  if (!same) {
    box.innerHTML = html;
    box.dataset.html = html;
    box.dataset.key = key;
  }
  const input = box.querySelector('[data-input="chat-q"]');
  if (input) {
    if (!same) input.value = S.chat.draft;
    if (typing && document.activeElement !== input) {
      input.focus();
      input.setSelectionRange(typing.start, typing.end);
    }
  }
  if (same) return;
  const log = box.querySelector('[data-region="chat-log"]');
  if (log) log.scrollTop = log.scrollHeight;
}

function chatCount() {
  window.clearTimeout(chatTimer);
  if (!S.chat.busy) return;
  const wait = region("chat-wait");
  if (wait) wait.textContent = chatWaited();
  chatTimer = window.setTimeout(chatCount, 1000);
}

async function loadChat() {
  const key = S.chat.key;
  const gen = chatGen;
  S.chat.loadedAt = Date.now();
  try {
    const shown = await getJson(`/api/meeting/chat?${new URLSearchParams(S.chat.target)}`);
    if (S.chat.key !== key || chatGen !== gen) return;
    const pending = [...(shown.thread?.messages || [])].reverse().find((message) => message.pending);
    const asking = S.chat.asking;
    Object.assign(S.chat, {
      loaded: true,
      thread: asking ? S.chat.thread : shown.thread,
      busy: asking || shown.busy,
      model: shown.model,
      consent: shown.consent || "",
      consentFor: shown.consent ? shown.provider || "" : S.chat.consentFor,
      history_note: shown.history_note || "",
      unavailable: shown.unavailable || "",
      private: Boolean(shown.private),
    });
    // Asked in another window, or before this one was opened: follow it until it is answered.
    if (shown.busy && !asking) {
      S.chat.since = pending ? new Date(pending.at).getTime() : Date.now();
      chatCount();
      window.setTimeout(() => S.chat.key === key && !S.chat.asking && loadChat(), 2000);
    }
  } catch (error) {
    if (S.chat.key !== key || chatGen !== gen) return;
    // Not reached for a moment, a chat that is there stays, with the field and what is typed in it.
    if (error.body || !S.chat.loaded) Object.assign(S.chat, { loaded: true, unavailable: error.message });
  }
  updateChat();
}

// ``consent``: the CLI the user just agreed to send it to (the service checks it is the one
// that answers).
async function askChat({ question = "", preset = "", consent = "" } = {}) {
  const c = S.chat;
  if (c.busy || !c.target || chatBlocked()) return;
  const key = c.key;
  const gen = chatGen;
  const current = () => S.chat.key === key && chatGen === gen;
  const typed = question.trim();
  if (!typed && !preset) return;
  const before = JSON.stringify(c.thread?.messages?.at(-1) || null);
  const shown = preset ? ASK.find(([id]) => id === preset)?.[1] || preset : typed;
  const messages = [...(c.thread?.messages || []), { role: "you", text: shown, pending: true }];
  Object.assign(c, { busy: true, asking: true, since: Date.now(), error: "", pendingConsent: null, confirmClear: false, thread: { ...(c.thread || {}), messages } });
  if (typed) c.draft = "";
  updateChat();
  chatCount();
  try {
    const answer = await sendJson("/api/meeting/chat/ask", "POST", { ...c.target, question: typed, ...(preset ? { preset } : {}), ...(consent ? { consent } : {}) });
    if (!current()) return;
    if (answer.needs_consent) {
      // The first chat with this CLI: what it sends, and where it keeps it, before anything goes.
      messages.pop();
      Object.assign(S.chat, { consent: answer.consent, consentFor: answer.provider || "", pendingConsent: { question: typed, preset }, draft: typed || S.chat.draft });
    } else {
      Object.assign(S.chat, { thread: answer.thread, consent: "" });
    }
  } catch (error) {
    if (!current()) return;
    S.chat.asking = false;
    S.chat.busy = false;
    await loadChat(); // the thread says what went wrong, with the question
    const last = S.chat.thread?.messages?.at(-1);
    if (!last?.error || JSON.stringify(last) === before) { // or it only says so of an earlier one
      if (last?.pending) messages.pop(); // nor could the chat be read: it isn't shown as asked
      S.chat.error = error.message;
      S.chat.draft ||= typed; // it was never asked: still in its field, to be sent again
    }
  } finally {
    if (current()) {
      S.chat.asking = false;
      S.chat.busy = false;
      chatCount();
      updateChat();
    }
  }
}

async function chatCommand(path, body = {}) {
  try {
    return await sendJson(`/api/meeting/chat/${path}`, "POST", { ...S.chat.target, ...body });
  } catch (error) {
    showToast(error.message, "error");
    return null;
  }
}

async function clearChat() {
  const key = S.chat.key;
  const done = await chatCommand("clear");
  if (!done || S.chat.key !== key) return;
  cannot("A cleared chat can’t be brought back");
  chatGen += 1; // a question stopped by the clear doesn't bring the chat back
  Object.assign(S.chat, { thread: null, confirmClear: false, busy: false, asking: false });
  showToast(done.kept?.length ? `Chat cleared. ${done.kept.join(" and ")} still has a copy` : "Chat cleared", done.kept?.length ? "error" : "ok");
  updateChat();
}

async function copyChat(index) {
  const done = await chatCommand("copy", { index });
  if (done) showToast(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
}
