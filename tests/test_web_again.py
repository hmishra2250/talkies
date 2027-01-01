"""History after a recording was transcribed again (web/js): the text before is put back, and a text
the user corrected is replaced only once they say so in the page."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import run_page

HISTORY = """
const at = new Date(Date.now() - 60000).toISOString();
let item = { id: 5, mode: "dictation", status: "pasted", text: "The new text",
  raw_text: "the new text", app_name: "Slack", words: 3, created_at: at, edited: false,
  audio_path: "/r/5.wav", shown: "print",
  metadata: { before: { newer: false, corrected: true, mode: "Exact" } } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/5/put-back"] = () => {
  item = { ...item, text: "The old text", edited: true,
    metadata: { before: { newer: true, corrected: false, mode: null } } };
  return { ok: true, item };
};
H.routes["/api/transcripts/5/retry"] = () => {
  item = { ...item, text: "What the other heard", edited: false };
  return { ok: true, item };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => region("detail").innerHTML;
const sent = (end) => H.sent(`/api/transcripts/5/${end}`).map((r) => r.body);
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
"""


def test_the_note_says_of_the_text_before_what_it_was_made_in(tmp_path: Path) -> None:
    """Not of the text shown, which has a line of its own for that."""

    said = run_page(
        tmp_path,
        HISTORY
        + """
const kinds = [{}, { corrected: true }, { mode: "Exact" }, { mode: "<Mine>", corrected: true }];
const note = (before) => earlierNote({ id: 5, metadata: { before } }, false);
return kinds.map((before) => note(before).split(" <button")[0]);
""",
    )
    again = '<p class="why">The recording was transcribed again. The text before'
    assert said == [
        f"{again} is kept.",
        f"{again} is kept with your corrections.",
        f"{again}, made in Exact, is kept.",
        f"{again}, made in &lt;Mine&gt;, is kept with your corrections.",
    ]


def test_the_text_before_is_put_back_and_the_new_one_offered(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const says = "The text before, made in Exact, is kept with your corrections.";
const kept = page().includes(says);
await click({ action: "put-back" });
await H.advance(0);
const after = { text: S.hist.items[0].text, offers: page().includes(">Use the new text<") };
// The old text was the user's own: asked before it is replaced again.
await click({ action: "put-back" });
const asks = page().includes("Replace the text you corrected?");
await click({ action: "replace-cancel" });
const cancelled = !page().includes("Replace the text you corrected?");
await click({ action: "put-back" });
const before = sent("put-back").length;
await click({ action: "replace-confirm" });
return { kept, after, asks, cancelled, before, sent: sent("put-back") };
""",
    )
    assert result == {
        "kept": True,
        "after": {"text": "The old text", "offers": True},
        "asks": True,
        "cancelled": True,
        "before": 1,
        "sent": [{"shown": "print"}, {"shown": "print", "replace_corrected": True}],
    }


@pytest.mark.parametrize(
    ("mode", "says"),
    [
        ("dictation", "Yours is kept, and you can put it back."),
        ("note", "Yours is kept, and you can put it back."),
        ("meeting", "Your corrected words and speaker labels are kept so you can restore them."),
    ],
)
def test_another_models_words_replace_a_corrected_text_only_when_agreed_to(
    tmp_path: Path, mode: str, says: str
) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + f"""
item = {{ ...item, mode: "{mode}", edited: true, metadata: {{ model: "one" }} }};
S.hist.items = [item];
S.models = {{ installed: ["one", "two"], current: "one" }};
S.compare = {{ id: 5, model: "two", text: "What the other heard", seconds: 1, loaded: false }};
updateHistory();
await click({{ action: "compare-use" }});
const asked = {{ says: page().includes("{says}"), sent: sent("retry").length }};
await click({{ action: "replace-confirm" }});
await H.advance(0);
return {{ asked, sent: sent("retry"), text: S.hist.items[0].text, open: Boolean(S.compare) }};
""",
    )
    assert result == {
        "asked": {"says": True, "sent": 0},
        "sent": [{"shown": "print", "replace_corrected": True, "model": "two"}],
        "text": "What the other heard",
        "open": False,
    }


AGAIN = (
    HISTORY
    + """
const poet = { kind: "mode", name: "Poet", by: "Claude Code", to: "Anthropic", cant: "" };
let offered = true;
let sends = poet;
H.routes["/api/transcripts/5/again"] = () => ({ ok: true, offered, modes: [
  { name: "Everyday", made_in: false, rewrite: null },
  { name: "Exact", made_in: true, rewrite: null },
  { name: "Poet", made_in: false, rewrite: sends }] });
let answer = () => ({ ...item, text: "Again", metadata: {} });
H.routes["/api/transcripts/5/retry"] = () => { item = answer(); return { ok: true, item }; };
const pick = (value) => onChange({ target: { dataset: { input: "again-mode" }, value } });
const show = async (fields) => { item = { ...item, ...fields }; S.hist.items = [item];
  S.again = null; updateHistory(); await H.advance(0); };
await show({ metadata: { dictation_mode: { name: "Exact", why: "picked" } } });
"""
)


def test_the_button_starts_on_the_mode_it_was_made_in(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        AGAIN
        + """
const starts = /<option value="Exact" selected>/.test(page());
const quiet = !page().includes("Anthropic");
await click({ action: "again" });
await H.advance(0);
return { button: starts, quiet, sent: sent("retry"), text: S.hist.items[0].text };
""",
    )
    assert result == {
        "button": True,
        "quiet": True,
        "sent": [{"shown": "print", "mode": "Exact"}],
        "text": "Again",
    }


def test_who_gets_the_words_is_said_before_the_button_is_pressed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        AGAIN
        + """
pick("Poet");
const cloud = page().includes("Poet rewrites it with Claude Code: your words go to Anthropic.");
const asked = sent("retry").length;
await click({ action: "again" });
sends = { ...poet, by: "", to: "" };
await show({});
pick("Poet");
const local = page().includes("Poet rewrites it with the model on this computer.");
sends = { ...poet, to: "", cant: "Sending is off" };
await show({});
pick("Poet");
const cant = "which can’t be done now: sending is off. Nothing leaves this computer.";
const off = page().includes(cant);
await click({ action: "again" });
return { cloud, asked, local, off, sent: sent("retry") };
""",
    )
    assert result == {
        "cloud": True,
        "asked": 0,
        "local": True,
        "off": True,
        "sent": [
            {"shown": "print", "mode": "Poet", "sends_to": "Anthropic"},
            {"shown": "print", "mode": "Poet"},
        ],
    }


@pytest.mark.parametrize(
    "fields",
    [
        '{ mode: "meeting" }',
        '{ status: "failed" }',
        '{ status: "cancelled" }',
        "{ audio_path: null }",
        "{ metadata: { private: true } }",
    ],
)
def test_no_button_where_it_is_not_offered(tmp_path: Path, fields: str) -> None:
    show = f"await show({fields}); return page().includes('data-action=\"again\"');"
    assert run_page(tmp_path, AGAIN + show) is False


def test_a_corrected_text_is_asked_about_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        AGAIN
        + """
await show({ edited: true });
await click({ action: "again" });
const asks = page().includes("Replace the text you corrected?");
const before = sent("retry").length;
await click({ action: "replace-confirm" });
return { asks, before, sent: sent("retry") };
""",
    )
    assert result == {
        "asks": True,
        "before": 0,
        "sent": [{"shown": "print", "replace_corrected": True, "mode": "Exact"}],
    }


def test_the_words_as_spoken_are_offered_when_the_rewrite_does_not_come(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        AGAIN
        + """
const why = "Not rewritten: the model took too long. The text is unchanged";
answer = () => ({ ...item, as_spoken: true, unchanged: why });
pick("Poet");
await click({ action: "again" });
await H.advance(0);
const says = page().includes(why) && page().includes(">Use the words as spoken<");
answer = () => ({ ...item, as_spoken: undefined, unchanged: undefined, text: "As spoken" });
await click({ action: "as-spoken" });
await H.advance(0);
return { says, sent: sent("retry").at(-1), text: S.hist.items[0].text,
  gone: !page().includes(">Use the words as spoken<") };
""",
    )
    assert result == {
        "says": True,
        "sent": {"shown": "print", "mode": "Poet", "as_spoken": True},
        "text": "As spoken",
        "gone": True,
    }


def test_version_controls_escape_labels_and_carry_selection_through_confirmation(tmp_path):
    result = run_page(
        tmp_path,
        HISTORY
        + """
item.edited = true;
item.metadata.before.versions = [{ key: "candidate", saved_at: "2026-12-28T00:00:00Z",
  model: "<model>", mode: "<Exact>", corrected: true }];
updateHistory();
const html = page();
await click({ action: "put-back-version", version: "candidate" });
const confirmation = page().includes("Replace the text you corrected?");
await click({ action: "replace-confirm" });
return { html, confirmation, sent: sent("put-back") };
""",
    )
    assert "Earlier versions (1)" in result["html"]
    assert "&lt;model&gt;" in result["html"] and "&lt;Exact&gt;" in result["html"]
    assert result["confirmation"]
    assert result["sent"] == [{"shown": "print", "replace_corrected": True, "version": "candidate"}]


def test_meeting_versions_offer_restore_in_the_recording_details(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
item = { ...item, mode: "meeting", status: "saved" };
S.hist.items = [item];
updateHistory();
const offered = page().includes(">Put it back<");
await click({ action: "put-back" });
await H.advance(0);
return { offered, requests: sent("put-back"), restored: S.hist.items[0].text };
""",
    )
    assert result == {
        "offered": True,
        "requests": [{"shown": "print"}],
        "restored": "The old text",
    }
