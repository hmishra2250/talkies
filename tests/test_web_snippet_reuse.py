"""Reusable snippets start from reviewed words and are saved only after confirmation."""

from pathlib import Path

from test_web_app import run_page
from test_web_dictionary import START


def test_only_reviewed_nonprivate_dictations_and_notes_can_be_saved_as_snippets(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "dictation", status: "pasted",
  text: "Thanks for your time.", metadata: {} };
return [item, { ...item, mode: "note", status: "saved" },
  { ...item, mode: "meeting" }, { ...item, mode: "command" },
  { ...item, status: "failed" }, { ...item, status: "cancelled" },
  { ...item, metadata: { private: true } }, { ...item, text: "  " },
  { ...item, metadata: { guard: "changed" } }].map(canSnippet);
""",
    )
    assert result == [True, True, False, False, False, False, False, False, False]


def test_reusing_a_note_opens_an_editable_draft_without_saving(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "note", status: "saved", text: "Thanks,\\n<Sam>", metadata: {} };
await saveAsSnippet(item);
await H.advance(0);
const field = region("snip-add").querySelector('[name="expansion"]');
const before = { page: S.page, text: field.value,
  first: nodes.page.innerHTML.indexOf('data-region="snip-add"')
    < nodes.page.innerHTML.indexOf('data-region="dict-add"'),
  trigger: region("snip-add").querySelector('[name="trigger"]').value,
  focused: document.activeElement?.name, info: region("snip-state").innerHTML, sent: [...sent] };
await wordAction("snip-cancel", { dataset: {} });
return { before, draft: S.words.snipDraft,
  empty: region("snip-add").querySelector('[name="expansion"]').value, sent };
""",
    )
    assert result["before"]["page"] == "dictionary"
    assert result["before"]["text"] == "Thanks,\n<Sam>"
    assert result["before"]["trigger"] == ""
    assert result["before"]["first"] is True
    assert "2 to 60" not in result["before"]["info"]
    assert result["before"]["focused"] == "trigger"
    assert "until you delete" in result["before"]["info"]
    assert result["before"]["sent"] == []
    assert result["draft"] is None and result["empty"] == ""
    assert result["sent"] == []


def test_reuse_takes_the_visible_shape_and_requires_a_new_valid_trigger(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "note", status: "saved", text: "Original words", metadata: {
  shapes: { message: { text: "Thanks for the update.", model: "local" } } } };
shaping.view = { id: 81, which: "message" };
await saveAsSnippet(item);
await H.advance(0);
const shown = region("snip-add").querySelector('[name="expansion"]').value;
await send("snip", { trigger: "Sign off", expansion: shown });
await send("snip", { trigger: "x", expansion: shown });
await send("snip", { trigger: "a".repeat(61), expansion: shown });
await send("snip", { trigger: "my update", expansion: "a".repeat(4001) });
const before = [...sent];
await send("snip", { trigger: "my   update", expansion: shown });
return { shown, before, sent, draft: S.words.snipDraft, snippets };
""",
    )
    assert result["shown"] == "Thanks for the update."
    assert result["before"] == []
    assert result["sent"] == [
        {"trigger": "my update", "expansion": "Thanks for the update.", "only_new": True}
    ]
    assert result["draft"] is None


def test_a_draft_survives_navigation_and_another_reuse_does_not_replace_it(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "dictation", status: "pasted", text: "First text", metadata: {} };
await saveAsSnippet(item);
await H.advance(0);
const trigger = region("snip-add").querySelector('[data-input="snip-trigger"]');
trigger.value = "my greeting";
wordInput(trigger);
const expansion = region("snip-add").querySelector('[data-input="snip-text"]');
expansion.value = "Edited greeting";
wordInput(expansion);
go("home");
await H.advance(0);
await saveAsSnippet({ ...item, id: 82, text: "Second text" });
await H.advance(0);
return { trigger: region("snip-add").querySelector('[name="trigger"]').value,
  text: region("snip-add").querySelector('[name="expansion"]').value, sent };
""",
    )
    assert result == {"trigger": "my greeting", "text": "Edited greeting", "sent": []}


def test_a_snippet_can_be_copied_without_changing_it(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
H.routes["/api/panel/snippets/copy"] = () => ({ ok: true, copied: true });
await wordAction("snip-copy", { dataset: { trigger: "sign off" } });
return { sent, copied: H.requests.filter((one) => one.path === "/api/panel/snippets/copy")
  .map((one) => one.body),
  rows: region("snips").innerHTML, message: nodes.toast.textContent };
""",
    )
    assert result["sent"] == []
    assert result["copied"] == [{"trigger": "sign off"}]
    assert 'data-action="snip-copy"' in result["rows"]
    assert "Copied" in result["message"]


def test_a_stale_snippet_save_failure_keeps_the_draft_for_another_phrase(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "dictation", status: "pasted", text: "First text", metadata: {} };
await saveAsSnippet(item);
await H.advance(0);
const field = region("snip-add").querySelector('[data-input="snip-trigger"]');
field.value = "my greeting";
wordInput(field);
H.routes["/api/snippets"] = () => ({ ok: false,
  error: "That spoken phrase is already a snippet. Choose another phrase." });
await send("snip", { trigger: "my greeting", expansion: "First text" });
return { draft: S.words.snipDraft, saving: S.words.snipSaving,
  message: nodes.toast.textContent, snippets };
""",
    )
    assert result["draft"]["trigger"] == "my greeting"
    assert result["draft"]["expansion"] == "First text"
    assert result["saving"] is False
    assert "already a snippet" in result["message"]
    assert result["snippets"] == [{"trigger": "sign off", "expansion": "Best,\nSam"}]


def test_held_shapes_and_active_rewrites_cannot_seed_a_snippet(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "note", status: "saved", text: "Original", metadata: {
  shapes: { message: { text: "Held output", held: "changed" } } } };
shaping.view = { id: 81, which: "message" };
shaping.say = { id: 81, which: "message", kind: "held" };
const held = canSnippet(item);
shaping.say = null;
shaping.busy.add("81 message");
const busy = canSnippet(item);
shaping.busy.clear();
S.editing = true;
return { held, busy, editing: canSnippet(item) };
""",
    )
    assert result == {"held": False, "busy": False, "editing": False}


def test_the_snippet_draft_supports_save_and_cancel_from_the_keyboard(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 81, mode: "dictation", status: "pasted", text: "Original", metadata: {} };
await saveAsSnippet(item);
await H.advance(0);
let submits = 0;
const form = { dataset: { form: "snip" }, requestSubmit: () => submits++ };
const field = { dataset: { input: "snip-trigger" }, closest: () => form };
const saved = wordKey({ key: "Enter", target: field, metaKey: true, preventDefault() {} });
const cancelled = wordKey({ key: "Escape", target: field, preventDefault() {} });
return { saved, submits, cancelled, draft: S.words.snipDraft, sent, original: item.text };
""",
    )
    assert result == {
        "saved": True,
        "submits": 1,
        "cancelled": True,
        "draft": None,
        "sent": [],
        "original": "Original",
    }


DELAYED_SAVE = """
const item = { id: 81, mode: "dictation", status: "pasted", text: "First text", metadata: {} };
await saveAsSnippet(item);
await H.advance(0);
const fillSnippet = (name, value) => {
  const field = region("snip-add").querySelector(`[name="${name}"]`);
  field.value = value;
  wordInput(field);
};
fillSnippet("trigger", "first greeting");
let finish;
H.routes["/api/snippets"] = ({ body }) => new Promise((resolve) => {
  finish = () => {
    snippets.push({ trigger: body.trigger, expansion: body.expansion });
    resolve({ ok: true, settings: settings() });
  };
});
const saving = send("snip", { trigger: "first greeting", expansion: "First text" });
await H.advance(0);
"""


def test_a_late_save_cannot_clear_a_new_snippet_draft(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + DELAYED_SAVE
        + """
cancelSnippetDraft();
await saveAsSnippet({ ...item, id: 82, text: "Second text" });
await H.advance(0);
fillSnippet("trigger", "second greeting");
const newer = S.words.snipDraft;
finish();
await saving;
return { same: S.words.snipDraft === newer, trigger: newer.trigger, text: newer.expansion,
  field: region("snip-add").querySelector('[name="expansion"]').value, snippets };
""",
    )
    assert result["same"] is True
    assert result["trigger"] == "second greeting"
    assert result["text"] == result["field"] == "Second text"
    assert result["snippets"][-1] == {"trigger": "first greeting", "expansion": "First text"}


def test_a_late_save_keeps_edits_made_to_the_submitted_draft(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + DELAYED_SAVE
        + """
fillSnippet("trigger", "updated greeting");
fillSnippet("expansion", "Edited while saving");
finish();
await saving;
return { draft: S.words.snipDraft,
  field: region("snip-add").querySelector('[name="expansion"]').value, snippets };
""",
    )
    assert result["draft"]["trigger"] == "updated greeting"
    assert result["draft"]["expansion"] == result["field"] == "Edited while saving"
    assert result["snippets"][-1] == {"trigger": "first greeting", "expansion": "First text"}


def test_a_late_save_cannot_reset_a_form_opened_after_navigation(tmp_path: Path):
    result = run_page(
        tmp_path,
        START
        + DELAYED_SAVE
        + """
cancelSnippetDraft();
go("home");
await H.advance(0);
go("dictionary");
await H.advance(0);
fillSnippet("trigger", "second greeting");
fillSnippet("expansion", "A new independent form");
finish();
await saving;
return { trigger: region("snip-add").querySelector('[name="trigger"]').value,
  text: region("snip-add").querySelector('[name="expansion"]').value, snippets };
""",
    )
    assert result["trigger"] == "second greeting"
    assert result["text"] == "A new independent form"
    assert result["snippets"][-1] == {"trigger": "first greeting", "expansion": "First text"}
