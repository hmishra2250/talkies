"""Rewrite by app in the window (web/js): Settings adds, edits and removes an app's
instruction, and History says what the model did and puts it back."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import run_page

SETTINGS = """
const SLACK = "Turn this into a short, friendly Slack message";
let saved = [{ app: "Slack", instruction: SLACK }];
const settings = () => ({ replacements: [], snippets: [], background: "rich",
  transforms: saved, apps: ["Slack", "Mail", "Terminal"], transform_timeout: 4 });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/transforms"] = ({ body }) => {
  saved = saved.filter((t) => t.app.toLowerCase() !== body.app.toLowerCase());
  if (body.instruction) saved = [...saved, { app: body.app, instruction: body.instruction }];
  return { ok: true, settings: settings() };
};
// The form's fields as the browser's FormData would read them.
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return this.form.values[name]; } };
const submit = (values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="xform"]' ? { values } : null) } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => nodes.page.innerHTML;
const options = () => [...page().matchAll(/name="app"[^]*?<\\/select>/g)].join("")
  .match(/<option value="([^"]+)"/g)?.map((o) => o.slice(15, -1)) || [];
await loadSettings();
go("settings");
await H.advance(0);
"""


def test_settings_lists_rewrites_and_adds_one_for_an_app_from_history(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const shown = { group: page().includes("<h2>Rewrite by app</h2>"),
  slack: page().includes(SLACK), offered: options(),
  note: page().includes("over 4 seconds, or you press Cancel, your words go in as you said them") };
// A choice and the words typed survive the page being drawn again.
onChange({ target: { dataset: { input: "xform-app" }, value: "Terminal" } });
onInput({ target: { dataset: { input: "xform-text" }, value: "Make it a shell command" } });
updatePage();
const kept = page().includes(">Make it a shell command</textarea>")
  && /<option value="Terminal" selected>/.test(page());
await submit({ app: "Terminal", instruction: "  Make it a shell command " });
await H.advance(0);
return { shown, kept, sent: H.sent("/api/transforms").map((r) => r.body),
  listed: page().includes("Make it a shell command"), cleared: S.xform.text, after: options() };
""",
    )
    assert result == {
        "shown": {"group": True, "slack": True, "offered": ["Mail", "Terminal"], "note": True},
        "kept": True,
        "sent": [{"app": "Terminal", "instruction": "Make it a shell command"}],
        "listed": True,
        "cleared": "",
        "after": ["Mail"],
    }


def test_editing_and_removing_an_apps_rewrite(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
await click({ action: "xform-edit", app: "Slack" });
const editing = { filled: page().includes(`>${SLACK}</textarea>`),
  fixed: page().includes('name="app" value="Slack" readonly'), save: page().includes(">Save<"),
  unsaved: hasUnsavedWork() };
onInput({ target: { dataset: { input: "xform-text" }, value: "Shorter" } });
const changed = hasUnsavedWork();
await submit({ app: "Slack", instruction: "Shorter" });
await H.advance(0);
const edited = page().includes("Shorter") && !page().includes(SLACK);
await click({ action: "xform-remove", app: "Slack" });
await H.advance(0);
return { editing, changed, edited, sent: H.sent("/api/transforms").map((r) => r.body),
  gone: !page().includes('data-action="xform-edit"') };
""",
    )
    assert result == {
        "editing": {"filled": True, "fixed": True, "save": True, "unsaved": False},
        "changed": True,
        "edited": True,
        "sent": [
            {"app": "Slack", "instruction": "Shorter"},
            {"app": "Slack", "instruction": None},
        ],
        "gone": True,
    }


def test_without_apps_in_history_settings_says_how_to_get_one(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  transforms: [], apps: [] } });
await loadSettings();
go("settings");
await H.advance(0);
const empty = nodes.page.innerHTML;
// An older service sends no transforms: no group at all.
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
await loadSettings();
updatePage();
return { hint: empty.includes("Dictate into an app, and you can choose it here."),
  form: empty.includes('data-form="xform"'),
  older: nodes.page.innerHTML.includes("Rewrite by app") };
""",
    )
    assert result == {"hint": True, "form": False, "older": False}


HISTORY = """
const at = new Date(Date.now() - 60000).toISOString();
const record = { app: "Slack", instruction: "Shorter", original: "The build is green",
  model: "qwen3", server: "Ollama", seconds: 0.4 };
let item = { id: 5, mode: "dictation", status: "pasted", text: "build's green ✅",
  raw_text: "The build is green.", app_name: "Slack", words: 3, created_at: at,
  metadata: { transform: record } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/5/transform"] = ({ body }) => {
  item = { ...item, text: record.original,
    metadata: { transform: { ...record, undone: body.action === "undo" } } };
  return { ok: true, item };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
const page = () => region("detail").innerHTML;
"""


def test_history_says_what_was_rewritten_and_puts_it_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const says = "qwen3 rewrote this for Slack. You said “The build is green”.";
const before = { says: page().includes(says),
  dictionary: page().includes("from your dictionary"),
  undo: page().includes(">Use what you said<") };
await click({ action: "xform-undo" });
await H.advance(0);
return { before, sent: H.sent("/api/transcripts/5/transform").map((r) => r.body),
  text: S.hist.items[0].text, after: page().includes("then put back as you said it"),
  again: page().includes(">Rewrite again<") };
""",
    )
    assert result == {
        "before": {"says": True, "dictionary": False, "undo": True},
        "sent": [{"action": "undo"}],
        "text": "The build is green",
        "after": True,
        "again": True,
    }


def test_history_says_when_a_modes_guess_let_a_rewrite_in_unchecked(tmp_path: Path) -> None:
    by_mode = 'model: "qwen3", kind: "mode", name: "Ask", guessed: "new",'
    result = run_page(
        tmp_path,
        HISTORY.replace('model: "qwen3",', by_mode)
        + """
const note = "Not checked against your words: this mode writes something new.";
const before = page().includes(note) && page().includes('data-action="mode-show" data-name="Ask"');
await click({ action: "xform-undo" });
await H.advance(0);
return { before, after: page().includes(note) };
""",
    )
    assert result == {"before": True, "after": False}  # put back, it is the user's words again


@pytest.mark.parametrize(
    ("fields", "group"),
    [("", "Rewrite by app"), ('kind: "transform", name: "Reply", ', "Transforms")],
)
def test_history_says_when_another_rewrite_went_in_unchecked_by_a_guess(
    tmp_path: Path, fields: str, group: str
) -> None:
    guessed = f'model: "qwen3", {fields}guessed: "new",'
    result = run_page(
        tmp_path,
        HISTORY.replace('model: "qwen3",', guessed)
        + f"""
const note = "Not checked against your words: this rewrite writes something new.";
const place = `${{pageLabel("settings")}} › {group}`;
const link = `"settings" data-group="{group}">See its instruction in ${{place}}<`;
return {{ note: page().includes(note), link: page().includes(link),
  change: page().includes("Change that") }};
""",
    )
    assert result == {"note": True, "link": True, "change": False}  # nothing to choose there


def test_a_link_to_a_group_of_settings_opens_it_there_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const went = [];
const find = nodes.page.querySelector.bind(nodes.page);
nodes.page.querySelector = (selector) => {
  const found = find(selector);
  if (found) found.scrollIntoView = () => went.push(selector);
  return found;
};
const dataset = { pageLink: "settings", group: "Rewrite by app" };
await onClick({ target: { closest: (sel) => (sel === "[data-page-link]" ? { dataset } : null) } });
await H.advance(0);
const linked = { page: S.page, to: [...new Set(went)] };
went.length = 0;
go("home");
await H.advance(0);
go("settings"); // from the sidebar: at the top, as ever
await H.advance(0);
return { linked, later: went.length };
""",
    )
    assert result == {
        "linked": {"page": "settings", "to": ['[data-region="group Rewrite by app"]']},
        "later": 0,
    }


def test_history_says_when_a_transform_of_a_selection_went_in_unchecked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY.replace('mode: "dictation"', 'mode: "command"').replace(
            "metadata: { transform: record } };",
            """metadata: { transform_name: "Reply", instruction: "Write a reply", model: "qwen3",
    selection_chars: 20, guessed: "new" } };""",
        )
        + """
const note = "Not checked against your words: this rewrite writes something new.";
const free = page().includes(note) && page().includes("› Transforms<");
item.metadata.guard = { code: "refusal", reason: "The model declined" };
updateHistory();
return { free, held: page().includes(note) };
""",
    )
    assert result == {"free": True, "held": False}  # held back, it did not go in


def test_history_says_why_a_dictation_went_in_as_spoken(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY.replace(
            'model: "qwen3", server: "Ollama", seconds: 0.4 };',
            'seconds: 0.01, fallback: "No local model running" };',
        )
        + """
return { why: page().includes("Pasted as spoken: no local model running."),
  undo: page().includes(">Use what you said<"), again: page().includes(">Rewrite again<") };
""",
    )
    assert result == {"why": True, "undo": False, "again": True}


HELD = HISTORY.replace(
    "seconds: 0.4 };",
    """seconds: 0.4, fallback: "The edit added “14”",
  guard: { code: "number", reason: "The edit added “14”" },
  proposed: "The build is green on 14 <b>machines</b>" };""",
).replace('text: "build\'s green ✅"', 'text: "The build is green"')


def test_history_shows_the_version_that_was_held_back_and_uses_it_when_asked(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HELD
        + """
const before = { why: page().includes("<b>Kept your words</b>: the edit added “14”. qwen3 wrote:"),
  marked: page().includes('The build is green <mark class="fix">on 14 &lt;b&gt;machines'),
  raw: page().includes("<b>machines"), spoken: page().includes("Pasted as spoken"),
  use: page().includes(">Use this version<"), again: page().includes(">Rewrite again<") };
await click({ action: "xform-use" });
await H.advance(0);
return { before, sent: H.sent("/api/transcripts/5/transform").map((r) => r.body) };
""",
    )
    assert result == {
        "before": {
            "why": True,
            "marked": True,
            "raw": False,
            "spoken": False,
            "use": True,
            "again": True,
        },
        "sent": [{"action": "use"}],
    }


def test_history_says_a_command_that_was_held_back_was_not_pasted(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY.replace('mode: "dictation"', 'mode: "command"').replace(
            "metadata: { transform: record } };",
            """metadata: { instruction: "Make it formal", selection_chars: 20, model: "qwen3",
    guard: { code: "number", reason: "The edit lost “50”" } } };""",
        )
        + """
return { list: nodes.page.innerHTML.includes("Command in Slack · not pasted")
    || region("list").innerHTML.includes("Command in Slack · not pasted"),
  why: page().includes("qwen3 wrote this. It wasn’t pasted: the edit lost “50”.") };
""",
    )
    assert result == {"list": True, "why": True}
