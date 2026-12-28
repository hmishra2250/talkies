"""Temporary personalized snippet copies never alter their saved source."""

from pathlib import Path

from test_web_app import run_page
from test_web_dictionary import START

ADAPT = (
    START
    + """
H.routes["/api/panel/snippets/adapt"] = () => ({ ok: true, copied: true });
const editCopy = (text) => {
  const field = region("snip-adapt").querySelector('[data-input="snip-adapt-text"]');
  field.value = text;
  wordInput(field);
  return field;
};
const fillValue = (slot, value) => {
  const field = region("snip-adapt").querySelector(`[data-slot="${slot}"]`);
  field.value = value;
  wordInput(field);
};
const adaptRequests = () => H.requests.filter((r) => r.path === "/api/panel/snippets/adapt")
  .map((r) => r.body);
const feedback = () => region("snip-adapt-status").innerHTML;
"""
)


def test_adapt_opens_a_named_multiline_copy_without_persistence(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
const rows = region("snips").innerHTML;
await press("snip-adapt", { trigger: "sign off" });
await H.advance(0);
const field = region("snip-adapt").querySelector('[data-input="snip-adapt-text"]');
const before = { text: field.value, focus: document.activeElement === field,
  intro: region("snip-adapt").innerHTML, rows };
editCopy("Thanks,\\nSam and Priya");
return { before, sent, requests: adaptRequests(), snippets,
  stored: JSON.stringify([H.storage, H.kept]) };
""",
    )
    assert result["before"]["text"] == "Best,\nSam"
    assert result["before"]["focus"] is True
    assert "Adapt a copy" in result["before"]["rows"]
    assert "still inserts the original text" in result["before"]["intro"]
    assert "clipboard" in result["before"]["intro"]
    assert result["sent"] == result["requests"] == []
    assert result["snippets"] == [{"trigger": "sign off", "expansion": "Best,\nSam"}]
    assert "Sam and Priya" not in result["stored"]


def test_copy_uses_the_explicit_adapt_endpoint_and_preserves_exact_whitespace(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + r"""
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("  Thanks,\nSam  \n");
const text = S.words.snipAdapt.text;
await send("snip-adapt", {});
return { text, copies: adaptRequests(), draft: S.words.snipAdapt, snippets, sent,
  message: nodes.toast.textContent, focus: document.activeElement?.dataset };
""",
    )
    assert result["copies"] == [
        {"trigger": "sign off", "shown": "Best,\nSam", "text": result["text"]}
    ]
    assert result["text"] == "  Thanks,\nSam  \n"
    assert result["draft"] is None
    assert result["sent"] == []
    assert result["snippets"][0]["expansion"] == "Best,\nSam"
    assert "Copied" in result["message"]
    assert result["focus"]["action"] == "snip-adapt"


def test_named_fields_are_explicit_repeated_literal_substitutions(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + r"""
snippets = [{ trigger: "client reply",
  expansion: "Hi {{client}},\n{{message}}\nBye {{ client }}" }];
S.settings = settings();
openSnippetAdapt("client reply");
await H.advance(0);
const blocked = feedback();
const fillButton = () => region("snip-adapt").querySelector('[data-action="snip-adapt-fill"]');
const blankDisabled = fillButton().disabled;
await send("snip-adapt", {});
const blockedRequests = adaptRequests();
fillValue(0, "Priya $& <Acme>");
fillValue(1, "Thanks for today.");
const beforeFill = S.words.snipAdapt.text;
await press("snip-adapt-fill");
const filled = S.words.snipAdapt.text;
const filledDisabled = fillButton().disabled;
const locked = region("snip-adapt").querySelector('[data-slot="0"]').disabled;
editCopy(filled + "\nPersonal note.");
fillValue(0, "Another client");
await press("snip-adapt-fill");
await send("snip-adapt", {});
return { blocked, blankDisabled, filledDisabled, locked, blockedRequests, beforeFill, filled,
  sent, copies: adaptRequests(), snippets };
""",
    )
    assert "Fill the named fields" in result["blocked"]
    assert result["blankDisabled"] is result["filledDisabled"] is result["locked"] is True
    assert result["blockedRequests"] == []
    assert "{{client}}" in result["beforeFill"]
    assert result["filled"] == "Hi Priya $& <Acme>,\nThanks for today.\nBye Priya $& <Acme>"
    assert result["copies"][0]["text"] == result["filled"] + "\nPersonal note."
    assert "{{client}}" in result["snippets"][0]["expansion"]
    assert result["sent"] == []


def test_polling_keeps_fields_focus_cursor_and_values(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
const field = editCopy("My unfinished copy");
field.focus();
field.setSelectionRange(3, 8);
await loadSettings();
updateDictionary();
return { same: field === region("snip-adapt").querySelector('[data-input="snip-adapt-text"]'),
  focused: field === document.activeElement, value: field.value,
  selection: [field.selectionStart, field.selectionEnd] };
""",
    )
    assert result == {
        "same": True,
        "focused": True,
        "value": "My unfinished copy",
        "selection": [3, 8],
    }


def test_copies_survive_navigation_and_another_source_does_not_replace_them(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
snippets.push({ trigger: "my link", expansion: "https://example.com" });
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("Keep these words");
go("home");
await H.advance(0);
openSnippetAdapt("my link");
await H.advance(0);
return { page: S.page, draft: S.words.snipAdapt,
  text: region("snip-adapt").querySelector('[data-input="snip-adapt-text"]').value,
  focused: document.activeElement?.dataset.input, sent, copies: adaptRequests() };
""",
    )
    assert result["page"] == "dictionary"
    assert result["draft"]["trigger"] == "sign off"
    assert result["text"] == "Keep these words"
    assert result["focused"] == "snip-adapt-text"
    assert result["sent"] == result["copies"] == []


def test_deleted_or_changed_source_blocks_copy_without_erasing_edits(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("My edits stay");
snippets[0].expansion = "Changed elsewhere";
updateDictionary();
const changed = feedback();
await send("snip-adapt", {});
snippets = [];
S.settings = settings();
updateDictionary();
const deleted = feedback();
await send("snip-adapt", {});
return { changed, deleted, copies: adaptRequests(), text: S.words.snipAdapt.text };
""",
    )
    assert "saved snippet changed" in result["changed"]
    assert "snippet was deleted" in result["deleted"]
    assert result["copies"] == []
    assert result["text"] == "My edits stay"


def test_server_failure_preserves_the_copy_for_retry(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("Retry these exact words");
H.routes["/api/panel/snippets/adapt"] = () => ({ ok: false,
  error: "Clipboard unavailable. Try again." });
await send("snip-adapt", {});
const failed = { text: S.words.snipAdapt.text, busy: S.words.snipAdapt.saving, info: feedback() };
H.routes["/api/panel/snippets/adapt"] = () => ({ ok: true, copied: true });
await send("snip-adapt", {});
return { failed, copies: adaptRequests(), draft: S.words.snipAdapt };
""",
    )
    assert result["failed"]["text"] == "Retry these exact words"
    assert result["failed"]["busy"] is False
    assert "Clipboard unavailable" in result["failed"]["info"]
    assert len(result["copies"]) == 2
    assert result["copies"][0] == result["copies"][1]
    assert result["draft"] is None


def test_delayed_copy_does_not_destroy_newer_edits_or_duplicate_requests(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("First version");
let finish;
H.routes["/api/panel/snippets/adapt"] = () => new Promise(resolve => { finish = resolve; });
const copying = send("snip-adapt", {});
await H.advance(0);
await send("snip-adapt", {});
editCopy("Newer version");
finish({ ok: true, copied: true });
await copying;
return { copies: adaptRequests(), text: S.words.snipAdapt.text,
  busy: S.words.snipAdapt.saving, message: nodes.toast.textContent };
""",
    )
    assert len(result["copies"]) == 1
    assert result["copies"][0]["text"] == "First version"
    assert result["text"] == "Newer version"
    assert result["busy"] is False
    assert "newer edits" in result["message"]


def test_delayed_response_cannot_close_a_new_draft(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
let finish;
H.routes["/api/panel/snippets/adapt"] = () => new Promise(resolve => { finish = resolve; });
const copying = send("snip-adapt", {});
await H.advance(0);
closeSnippetAdapt();
openSnippetAdapt("sign off");
await H.advance(0);
editCopy("A fresh draft");
finish({ ok: true, copied: true });
await copying;
return { text: S.words.snipAdapt.text, busy: S.words.snipAdapt.saving, copies: adaptRequests() };
""",
    )
    assert result["text"] == "A fresh draft"
    assert result["busy"] is False
    assert len(result["copies"]) == 1


def test_keyboard_copy_and_escape_use_the_adapt_form_only(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
const field = region("snip-adapt").querySelector('[data-input="snip-adapt-text"]');
let submitted = 0;
const form = { dataset: { form: "snip-adapt" }, requestSubmit() { submitted++; } };
field.closest = sel => sel.includes('[data-form="snip-adapt"]') ? form : null;
const command = key("Enter", field, { metaKey: true });
const multiline = key("Enter", field);
const escape = key("Escape", field);
return { command, multiline, escape, submitted, draft: S.words.snipAdapt,
  focused: document.activeElement?.dataset.action, copies: adaptRequests(), sent };
""",
    )
    assert result == {
        "command": True,
        "multiline": False,
        "escape": True,
        "submitted": 1,
        "draft": None,
        "focused": "snip-adapt",
        "copies": [],
        "sent": [],
    }


def test_empty_oversize_and_unfilled_copies_cannot_reach_clipboard(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
openSnippetAdapt("sign off");
await H.advance(0);
const messages = [];
for (const value of ["   ", "x".repeat(4001), "Hi {{client}}"] ) {
  editCopy(value);
  await send("snip-adapt", {});
  messages.push(feedback());
}
return { messages, copies: adaptRequests(), snippets };
""",
    )
    assert "Add the text" in result["messages"][0]
    assert "4,000 characters" in result["messages"][1]
    assert "replace them directly" in result["messages"][2]
    assert result["copies"] == []
    assert result["snippets"][0]["expansion"] == "Best,\nSam"


def test_plain_copy_remains_literal_even_with_template_fields(tmp_path: Path):
    result = run_page(
        tmp_path,
        ADAPT
        + """
snippets[0].expansion = "Hello {{client}}";
H.routes["/api/panel/snippets/copy"] = () => ({ ok: true, copied: true });
await press("snip-copy", { trigger: "sign off" });
return { copies: adaptRequests(), literal: H.sent("/api/panel/snippets/copy").map(r => r.body),
  draft: S.words.snipAdapt, snippets, sent };
""",
    )
    assert result["literal"] == [{"trigger": "sign off"}]
    assert result["draft"] is None
    assert result["copies"] == result["sent"] == []
    assert result["snippets"][0]["expansion"] == "Hello {{client}}"
