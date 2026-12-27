"""A meeting's chat in the window (web/js, run in node by tests/web_harness.js)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

CHAT = """
S.further = 7; // the last meeting's own part of the page, unfolded
// The page's clock follows the harness's (its timers are fake).
Date.now = ((real) => () => real() + H.now)(Date.now);
const chatBox = () => nodes.page.querySelector('[data-input="chat-q"]');
const chatText = () => nodes.page.querySelector('[data-region="chat"]').innerHTML;
const typeChat = (value) => {
  const box = chatBox();
  if (box) box.value = value;
  return onInput({ target: { dataset: { input: "chat-q" }, value } });
};
const sendChat = () => onSubmit({
  preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="chat"]' ? {} : null) },
});
const claude = { provider: "claude-cli", server: "Claude Code", model: "Claude", cloud: true,
  destination: "Anthropic" };
const consent = "The meeting's transcript, your notes and your questions are sent to Anthropic "
  + "(Claude) when you chat about it. Claude Code keeps the chat in its own history on this "
  + "computer (~/.claude/projects), until you clear the chat.";
const thread = (...messages) => ({ id: "abc", provider: "claude-cli", messages });
const msg = (role, text, extra = {}) => ({ role, text, at: new Date().toISOString(), ...extra });
const posts = (path) => H.sent(path).map((r) => r.body);
const reads = () => H.requests.filter((r) => r.path === "/api/meeting/chat");
const line = (start, text, speaker = "them") => ({ start, end: start + 3, text, speaker });
"""


def test_a_question_waits_with_a_counter_and_cancel_then_shows_the_answer(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, busy: false, model: claude,
  consent: "", history_note: "Claude Code keeps the chat in its own history on this computer." });
let answer;
H.routes["/api/meeting/chat/ask"] = () => new Promise((resolve) => { answer = resolve; });
go("meetings");
await H.advance(0);
const empty = chatText();
const read = reads().map((r) => [r.method, r.query.toString()]);
typeChat("When is the launch?");
const asking = sendChat();
await H.advance(0);
const waiting = chatText();
await H.advance(3000);
const counted = nodes.page.querySelector('[data-region="chat-wait"]').textContent;
await click({ action: "chat-cancel" });
answer({ ok: true, thread: thread(msg("you", "When is the launch?"),
  msg("assistant", "On **March 3** [00:06].", { by: "Claude Code", seconds: 3.4 })) });
await asking;
await H.advance(0);
return { empty, read, waiting, counted, done: chatText(), draft: chatBox().value,
  asked: posts("/api/meeting/chat/ask"), cancelled: posts("/api/meeting/chat/cancel") };
""",
    )
    assert result["read"] == [["GET", "transcript_id=7"]]
    assert 'data-input="chat-q"' in result["empty"] and "Catch me up" in result["empty"]
    assert "Answered by Claude Code" in result["empty"]
    assert "keeps the chat in its own history on this computer" in result["empty"]
    assert "Clear chat" not in result["empty"]  # nothing to clear yet
    assert 'class="msg you"' in result["waiting"] and "When is the launch?" in result["waiting"]
    assert "Thinking… 0 s" in result["waiting"] and 'data-action="chat-cancel"' in result["waiting"]
    assert result["counted"] == "Thinking… 3 s"
    assert result["asked"] == [{"transcript_id": 7, "question": "When is the launch?"}]
    assert result["cancelled"] == [{"transcript_id": 7}]
    assert "<b>March 3</b>" in result["done"] and "Claude Code, 3 s" in result["done"]
    assert 'data-action="chat-copy" data-index="1"' in result["done"]
    assert "Thinking" not in result["done"] and "Clear chat" in result["done"]
    assert result["draft"] == ""
    for text in (result["empty"], result["done"]):
        assert "·" not in text and "→" not in text


def test_the_first_chat_with_a_cli_asks_first_then_sends_with_consent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () =>
  ({ ok: true, thread: null, model: claude, consent, provider: "claude-cli" });
const agreed = (body) => body.consent === "claude-cli";
H.routes["/api/meeting/chat/ask"] = ({ body }) => agreed(body)
  ? { ok: true, thread: thread(msg("you", "Catch me up"), msg("assistant", "Short version.")) }
  : { ok: true, needs_consent: true, consent, model: claude, provider: "claude-cli" };
go("meetings");
await H.advance(0);
await click({ action: "chat-ask", preset: "catch_up" });
await H.advance(0);
const asked = chatText();
await click({ action: "chat-consent" });
await H.advance(0);
return { asked, done: chatText(), posts: posts("/api/meeting/chat/ask") };
""",
    )
    assert consent_text() in result["asked"]
    assert 'data-action="chat-consent"' in result["asked"]
    assert 'class="msg you"' not in result["asked"]  # nothing was sent
    assert result["posts"] == [
        {"transcript_id": 7, "question": "", "preset": "catch_up"},
        {"transcript_id": 7, "question": "", "preset": "catch_up", "consent": "claude-cli"},
    ]
    assert "Short version." in result["done"] and "chat-consent" not in result["done"]


def consent_text() -> str:
    return (
        "The meeting&#39;s transcript, your notes and your questions are sent to Anthropic "
        "(Claude) when you chat about it."
    )


def test_a_live_meetings_chat_keeps_the_question_being_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/live"] = () => live("A", { segments: [line(0, "hi")] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: claude });
go("meetings");
await H.advance(0);
typeChat("who owns the runbook");
chatBox().dataset.input = "chat-q"; // the harness's elements don't read their markup
chatBox().focus();
// The live transcript moves on: the page is updated, and the chat isn't drawn again.
H.routes["/api/live"] = () => live("A", { segments: [line(0, "hi"), line(4, "more", "you")] });
await loadLive();
updateMeetings();
const same = { value: chatBox().value, focused: document.activeElement === chatBox() };
// The page drawn afresh (it is made private elsewhere): the question and its cursor stay.
H.routes["/api/live"] = () => live("A", { private: true });
await loadLive();
updateMeetings();
await H.advance(0);
const read = reads().map((r) => r.query.toString());
return { ...same, after: { value: chatBox().value, focused: document.activeElement === chatBox() },
  read, unsaved: hasUnsavedWork() };
""",
    )
    assert result["value"] == "who owns the runbook" and result["focused"]
    assert result["after"] == {"value": "who owns the runbook", "focused": True}
    assert result["read"] == ["started_at=A"]  # one chat, loaded once
    assert result["unsaved"] is False


def test_a_private_meeting_without_a_local_model_offers_no_chat_box(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
const secret = meeting(7, { metadata: { private: true } });
H.routes["/api/history"] = () => ({ ok: true, items: [secret] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: null, private: true,
  unavailable: "This meeting is private, so Talkies won't send it to Claude Code or Codex. "
    + "Run Ollama or LM Studio to chat about it on this computer" });
go("meetings");
await H.advance(0);
const refused = chatText();
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, private: true,
  model: { provider: "local", model: "llama3.2", cloud: false } });
S.chat.key = ""; // shown again later, with a model running
updateMeetings();
await H.advance(0);
return { refused, local: chatText() };
""",
    )
    assert "This meeting is private" in result["refused"]
    assert 'data-input="chat-q"' not in result["refused"] and "chat-ask" not in result["refused"]
    assert "Answered by llama3.2 on this Mac" in result["local"]
    assert "doesn’t leave" in result["local"] and 'data-input="chat-q"' in result["local"]


@pytest.mark.parametrize(("skin", "here"), [("gnome", "computer"), ("mac", "Mac")])
def test_a_chat_nobody_can_answer_says_so_once_with_a_way_to_change_it(
    tmp_path: Path, skin: str, here: str
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
let provider = "local";
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  notes_provider: provider } });
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: null, private: false,
  unavailable: "Choose another in Settings to chat about meetings" });
go("meetings");
await H.advance(0);
const none = chatText();
provider = "codex-cli";
await loadSettings();
await loadChat();
return { none, gone: chatText() };
""",
        search=f"?skin={skin}",
    )
    assert f"Asking needs a model on this {here}<" in result["none"]
    assert "isn’t installed any more" in result["gone"]
    for shown in result.values():
        assert shown.count('data-action="answerers-open"') == 1
        assert "Choose another in Settings" not in shown  # the service's own words: a second time
        assert 'data-input="chat-q"' not in shown and "chat-ask" not in shown


def test_clear_chat_asks_then_deletes_it_and_copy_copies_an_answer(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, model: claude,
  thread: thread(msg("you", "Q"), msg("assistant", "A", { by: "Claude Code", seconds: 2 }),
    msg("event", "Claude Code no longer had this chat's session, so Talkies started a new one "
      + "and sent it the whole transcript again.")) });
H.routes["/api/meeting/chat/clear"] = () => ({ ok: true, cleared: true });
go("meetings");
await H.advance(0);
const shown = chatText();
await click({ action: "chat-copy", index: "1" });
await click({ action: "chat-clear" });
const confirm = chatText();
const early = posts("/api/meeting/chat/clear").length;
await click({ action: "chat-clear-yes" });
await H.advance(0);
return { shown, confirm, early, cleared: chatText(), toast: nodes.toast.textContent,
  copies: posts("/api/meeting/chat/copy"), clears: posts("/api/meeting/chat/clear") };
""",
    )
    assert "started a new one and sent it the whole transcript again" in result["shown"]
    assert 'class="note msg-ev"' in result["shown"]
    assert result["copies"] == [{"transcript_id": 7, "index": 1}]
    assert "Delete this chat from this computer?" in result["confirm"]
    assert "local Claude Code or Codex sessions" in result["confirm"]
    assert "can’t recall anything already sent" in result["confirm"]
    assert result["early"] == 0 and result["clears"] == [{"transcript_id": 7}]
    assert 'class="msg' not in result["cleared"] and "Clear chat" not in result["cleared"]
    assert result["toast"] == "Chat cleared"


def test_an_error_shows_in_the_chat_and_the_question_stays(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
let shown = { ok: true, thread: null, model: claude };
H.routes["/api/meeting/chat"] = () => shown;
H.routes["/api/meeting/chat/ask"] = () => {
  shown = { ok: true, model: claude, thread: thread(msg("you", "Q", { failed: true }),
    msg("event", "Couldn't answer: Claude Code didn't answer: Not logged in", { error: true })) };
  return { ok: false, error: "Claude Code didn't answer: Not logged in" };
};
go("meetings");
await H.advance(0);
typeChat("Q");
await sendChat();
await H.advance(0);
return chatText();
""",
    )
    assert "Couldn&#39;t answer: Claude Code didn&#39;t answer: Not logged in" in result
    assert 'class="note msg-ev err"' in result and 'class="msg you dim"' in result
    assert "Thinking" not in result


def test_a_meeting_opened_in_history_has_its_chat(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
const item = meeting(9, { metadata: { segments: [line(0, "hello")] } });
const dictation = { ...meeting(8), mode: "dictation" };
H.routes["/api/history"] = () => ({ ok: true, items: [item, dictation] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: thread(msg("you", "Earlier"),
  msg("assistant", "Kept.")), model: claude });
go("history");
await H.advance(0);
S.sel = 9;
updateHistory();
await H.advance(0);
const shown = region("chat").innerHTML;
updateHistory(); // drawn again: the chat isn't loaded again
await H.advance(0);
S.sel = 8;
updateHistory();
const read = reads().map((r) => r.query.toString());
return { shown, read, dictation: region("detail").innerHTML.includes('data-region="chat"') };
""",
    )
    assert "Earlier" in result["shown"] and "Kept." in result["shown"]
    assert result["read"] == ["transcript_id=9"]
    assert result["dictation"] is False  # a dictation has no chat


def test_a_chat_already_being_answered_is_followed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
const asked = new Date(Date.now() - 4000).toISOString();
let count = 0;
H.routes["/api/meeting/chat"] = () => {
  count += 1;
  return count < 2
    ? { ok: true, busy: true, model: claude,
        thread: thread({ role: "you", text: "Q", at: asked, pending: true }) }
    : { ok: true, busy: false, model: claude,
        thread: thread(msg("you", "Q"), msg("assistant", "Done.")) };
};
go("meetings");
await H.advance(0);
const waiting = chatText();
await H.advance(2000);
return { waiting, done: chatText(), reads: count };
""",
    )
    assert "Thinking… 4 s" in result["waiting"] and "chat-cancel" in result["waiting"]
    assert "Done." in result["done"] and "Thinking" not in result["done"]
    assert result["reads"] == 2


def test_an_answer_that_arrives_after_clear_does_not_bring_the_chat_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, model: claude,
  thread: thread(msg("you", "Q"), msg("assistant", "A", { by: "Claude Code", seconds: 2 })) });
let answer;
H.routes["/api/meeting/chat/ask"] = () => new Promise((resolve) => { answer = resolve; });
H.routes["/api/meeting/chat/clear"] = () => ({ ok: true, cleared: true });
go("meetings");
await H.advance(0);
typeChat("A long one");
const asking = sendChat();
await H.advance(0);
await click({ action: "chat-clear" });
await click({ action: "chat-clear-yes" });
await H.advance(0);
// The stopped question's reply comes back after the chat was cleared.
answer({ ok: true, stopped: true, thread: thread(msg("you", "Q"), msg("assistant", "A"),
  msg("you", "A long one", { failed: true }), msg("event", "Stopped.")) });
await asking;
await H.advance(0);
return { after: chatText(), busy: S.chat.busy };
""",
    )
    assert 'class="msg' not in result["after"] and "Stopped." not in result["after"]
    assert result["busy"] is False and 'data-input="chat-q"' in result["after"]


def test_the_question_being_typed_stays_when_the_live_meeting_is_saved(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/live"] = () => live("A", { segments: [line(0, "hi")] });
H.routes["/api/history"] = () => ({ ok: true, items: [] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: claude });
go("meetings");
await H.advance(0);
typeChat("who owns the runbook");
// The meeting ends and is saved: the page shows it as the last meeting, with its chat.
H.routes["/api/live"] = () => ({ ok: true, active: false });
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
await loadLive();
await loadMeetings();
updateMeetings();
await H.advance(0);
return { key: S.chat.key, value: chatBox().value };
""",
    )
    assert result == {"key": "id:7", "value": "who owns the runbook"}


def test_after_a_call_all_that_can_be_asked_is_one_line_over_the_list(tmp_path: Path) -> None:
    """The page is for finding meetings: a panel about the last one pushed them out of sight."""

    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => ({ ok: true, active: false });
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: null });
S.meetings = [meeting(7)];
S.live = { active: false };
go("meetings");
await H.advance(0);
const shown = () => [nodes.page.innerHTML.includes('data-action="mtg-ask"'),
  nodes.page.innerHTML.includes('data-region="chat"')];
const press = () => {
  const target = { dataset: { action: "further", id: "7" } };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? target : null) } });
};
const folded = shown();
await press();
const open = shown();
await press();
return { folded, open, again: shown() };
""",
    )
    assert result == {"folded": [False, False], "open": [True, True], "again": [False, False]}


def test_a_question_that_was_never_asked_is_still_in_its_field(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, busy: false, model: claude,
  consent: "", history_note: "" });
H.routes["/api/meeting/chat/ask"] = () => { throw new TypeError("Failed to fetch"); };
go("meetings");
await H.advance(0);
typeChat("What did Priya promise?");
await sendChat();
await H.advance(0);
return { field: chatBox().value, html: chatText() };
""",
    )
    assert result["field"] == "What did Priya promise?"
    assert "Talkies isn’t answering" in result["html"] and "Failed to fetch" not in result["html"]


def test_a_failure_from_before_does_not_hide_that_a_question_was_not_sent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
const failed = (at) => [msg("you", "Who owns it?", { failed: true, at }),
  msg("event", "Couldn't answer: busy", { error: true, at })];
let kept = thread(...failed("10:00"));
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: kept, busy: false, model: claude,
  consent: "", history_note: "" });
H.routes["/api/meeting/chat/ask"] = () => { throw new TypeError("Failed to fetch"); };
go("meetings");
await H.advance(0);
const ask = async () => {
  typeChat("What did Priya promise?");
  await sendChat();
  await H.advance(0);
  return { field: chatBox().value, says: S.chat.error };
};
const unsent = await ask();
// Asked and failed the same way again: the chat says so itself, and has the question.
H.routes["/api/meeting/chat/ask"] = () => {
  kept = thread(...failed("10:00"), ...failed("10:05"));
  return { ok: false, error: "busy" };
};
const answered = await ask();
// Talkies is away for a moment: the chat can't be read either, and stays as it was.
const away = () => { throw new TypeError("Failed to fetch"); };
H.routes["/api/meeting/chat/ask"] = H.routes["/api/meeting/chat"] = away;
const gone = { ...(await ask()), log: chatText().split('class="msg you').length - 1 };
return { unsent, answered, gone };
""",
    )
    typed = "What did Priya promise?"
    assert result["unsent"] == {"field": typed, "says": "Talkies isn’t answering"}
    assert result["answered"] == {"field": "", "says": ""}
    assert result["gone"] == {**result["unsent"], "log": 2}


def test_clear_explains_the_scope_even_after_switching_to_a_local_model(tmp_path: Path) -> None:
    html = run_page(
        tmp_path,
        """
S.chat = { loaded: true, confirmClear: true, model: { model: 'Local', cloud: false },
  thread: { messages: [{ role: 'you', text: 'What changed?' }] } };
return chatHtml();
""",
    )
    assert "local Claude Code or Codex sessions" in html
    assert "can’t recall anything already sent" in html
    assert 'data-action="chat-clear-no"' in html


def test_never_send_blocks_pending_cloud_chat_but_keeps_history_and_local_chat(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
S.settings = { switches: { never_send: true } };
S.chat = { ...CHAT_EMPTY, loaded: true, model: claude, target: { transcript_id: 7 },
  draft: "What changed?", consent, pendingConsent: { question: "What changed?" },
  thread: thread(msg("assistant", "Earlier answer")) };
const blocked = chatHtml();
await askChat({ question: S.chat.draft, consent: "claude-cli" });
const kept = S.chat.draft;
Object.assign(S.chat, { pendingConsent: null, model: { model: "Here", cloud: false } });
return { blocked, kept, sent: posts("/api/meeting/chat/ask"), local: chatHtml() };
""",
    )
    assert "Never send anything" in result["blocked"]
    assert 'data-action="chat-consent"' not in result["blocked"]
    assert 'data-input="chat-q"' not in result["blocked"]
    assert "Earlier answer" in result["blocked"] and "Clear chat" in result["blocked"]
    assert result["sent"] == [] and result["kept"] == "What changed?"
    assert 'data-input="chat-q"' in result["local"]


def test_cloud_consent_does_not_block_a_later_local_chat(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + CHAT
        + """
H.routes["/api/live"] = () => live("A");
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, model: claude });
go("meetings");
await H.advance(0);
typeChat("Question for later");
S.chat.pendingConsent = { question: S.chat.draft };
S.settings = { switches: { never_send: true } };
updateMeetings();
const blocked = chatText();
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null,
  model: { model: "Here", cloud: false } });
await loadChat();
return { blocked, local: chatText(), draft: chatBox()?.value, pending: S.chat.pendingConsent };
""",
    )
    assert "Never send anything" in result["blocked"]
    assert 'data-action="chat-consent"' not in result["local"]
    assert result["pending"] is None
    assert result["draft"] == "Question for later"
