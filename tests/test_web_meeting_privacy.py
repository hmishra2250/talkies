"""A meeting keeps its local actions when sending is disabled, and explains the missing ones."""

from pathlib import Path

import pytest
from test_web_app import MEETING, run_page
from test_web_meeting import TALK


@pytest.mark.parametrize("model", ["local", "cloud", "none"])
def test_never_send_does_not_offer_external_meeting_actions(tmp_path: Path, model: str) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + f'const provider = "{model}";'
        + """
S.settings = { switches: { never_send: true } };
S.notesModel = provider === "none" ? null : provider === "local"
  ? { model: "llama", server: "Ollama", cloud: false }
  : { model: "Claude", server: "Claude Code", cloud: true, destination: "Anthropic" };
S.meetings = [talk()];
const saved = askPanel("Ask about it");
S.live = { active: true, started_at: "A" };
const livePanel = askPanel("Ask about this meeting");
return { saved, live: livePanel };
""",
    )
    for html in result.values():
        assert "Never send anything" in html
        for action in ('data-action="mtg-ask"', 'data-action="ask-with"'):
            assert action not in html
        for assistant in ('data-with="claude"', 'data-with="chatgpt"'):
            assert assistant not in html
        assert 'data-action="mtg-copy"' in html
        assert 'data-action="private"' in html
    if model == "local":
        assert 'data-with="local"' in result["saved"]
    elif model == "none":
        assert 'data-action="notes-here"' in result["saved"]
    else:
        assert 'data-with="local"' not in result["saved"]
        assert 'data-action="answerers-open"' in result["saved"]


def test_a_cloud_write_up_is_not_offered_when_sending_is_disabled(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
S.notesModel = { model: "Claude", server: "Claude Code", cloud: true, destination: "Anthropic" };
S.settings = { switches: { never_send: true } };
const item = { ...talk({ summary: "Ship on Monday." }), summary_stale: true };
const stopped = notesTab(item);
S.settings.switches.never_send = false;
const allowed = notesTab(item);
return { stopped, allowed };
""",
    )
    assert 'data-with="local"' not in result["stopped"]
    assert ">Rewrite</button>" not in result["stopped"]
    assert "Never send anything" in result["stopped"]
    assert 'data-with="local"' in result["allowed"]
    assert ">Rewrite</button>" in result["allowed"]


def test_live_privacy_controls_update_without_losing_typed_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
H.routes["/api/live"] = () => live("A");
S.settings = { switches: { never_send: false } };
go("meetings");
await H.advance(0);
const before = region("mtg-assist").innerHTML;
type("Keep my typed notes");
S.settings.switches.never_send = true;
updateMeetings();
const stopped = region("mtg-assist").innerHTML;
const savedDraft = notesBox().value;
S.settings.switches.never_send = false;
updateMeetings();
return { before, stopped, after: region("mtg-assist").innerHTML,
  savedDraft, draft: notesBox().value };
""",
    )
    assert 'data-action="mtg-ask"' in result["before"]
    assert 'data-action="mtg-ask"' not in result["stopped"]
    assert 'data-action="mtg-ask"' in result["after"]
    assert result["savedDraft"] == result["draft"] == "Keep my typed notes"


@pytest.mark.parametrize("focus", ["notes", "chat"])
@pytest.mark.parametrize("choice", ["never_send", "private"])
def test_changing_live_privacy_keeps_saved_notes_and_the_editing_fields(
    tmp_path: Path, focus: str, choice: str
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + f'const focus = "{focus}"; const choice = "{choice}";'
        + """
H.routes["/api/live"] = () => live("A", { notes: "" });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null,
  model: { model: "llama", server: "Ollama", cloud: false } });
S.settings = { switches: { never_send: false } };
go("meetings");
await H.advance(0);
type("Latest saved note");
await saveMeetingNotes();
const notes = notesBox();
const chat = nodes.page.querySelector('[data-input="chat-q"]');
chat.value = "Who is responsible?";
onInput({ target: chat });
const field = focus === "notes" ? notes : chat;
field.focus();
field.setSelectionRange(3, 8);
// A poll begun before the save can still return the old empty notes.
await loadLive();
updateMeetings();
const before = notesBox().value;
if (choice === "never_send") S.settings.switches.never_send = true;
else S.live.private = true;
updateMeetings();
const stopped = region("mtg-assist").innerHTML;
const after = { value: notesBox().value, notesSame: notesBox() === notes,
  chatSame: nodes.page.querySelector('[data-input="chat-q"]') === chat,
  focused: document.activeElement === field,
  selection: [field.selectionStart, field.selectionEnd] };
if (choice === "never_send") S.settings.switches.never_send = false;
else S.live.private = false;
updateMeetings();
return { before, after, stopped, allowed: region("mtg-assist").innerHTML,
  saved: H.sent("/api/meeting/notes").map((one) => one.body.text),
  notesSame: notesBox() === notes,
  chatText: nodes.page.querySelector('[data-input="chat-q"]').value };
""",
    )
    assert result["before"] == "Latest saved note"
    assert result["after"] == {
        "value": "Latest saved note",
        "notesSame": True,
        "chatSame": True,
        "focused": True,
        "selection": [3, 8],
    }
    assert result["saved"] == ["Latest saved note"]
    assert result["notesSame"] and result["chatText"] == "Who is responsible?"
    assert 'data-action="mtg-ask"' not in result["stopped"]
    assert ("Never send anything" if choice == "never_send" else "meeting is private") in result[
        "stopped"
    ]
    assert 'data-action="mtg-ask"' in result["allowed"]
