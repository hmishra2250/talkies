"""Shadow cleanup in the window (web/js): History shows the shadow's version under a
dictation, with its differing words marked, and Settings chooses who writes it."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

HISTORY = """
const at = new Date(Date.now() - 60000).toISOString();
const item = (id, shadow) => ({ id, mode: "dictation", status: "pasted",
  text: "Send it on Wednesday.", raw_text: "send it on tuesday no wednesday", app_name: "Notes",
  words: 4, created_at: at, metadata: shadow ? { shadow } : {} });
const items = [
  item(1, { provider: "editor", model: "editor-q4.gguf", text: "Send it on Thursday.",
    same: false, seconds: 0.4 }),
  item(2, { provider: "editor", model: "editor-q4.gguf", text: "send it on wednesday",
    same: true, seconds: 0.3 }),
  item(3, { provider: "editor", model: "editor-q4.gguf", text: null, error: "truncated" }),
  item(4, { provider: "local", model: "", error: "No local model is running (Ollama, LM Studio)" }),
  item(5, null),
];
H.routes["/api/history"] = () => ({ ok: true, items });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("history");
await H.advance(0);
const detail = (id) => { S.sel = id; updateHistory(); return region("detail").innerHTML; };
const row = (id) =>
  region("list").innerHTML.split('data-id="').find((part) => part.startsWith(`${id}"`));
"""


def test_history_shows_a_different_shadow_version_with_its_words_marked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const page = detail(1);
await click({ action: "copy-shadow" });
await H.advance(0);
return { who: page.includes("<b>Shadow (editor-q4.gguf)</b>"),
  marked: page.includes('<mark class="fix">Thursday.</mark>'),
  struck: page.includes('<del class="fix">Wednesday.</del>'),
  copy: page.includes('data-action="copy-shadow"'),
  sent: H.sent("/api/transcripts/1/paste").map((r) => r.body),
  real: page.includes("Send it on Wednesday.") };
""",
    )
    assert result == {
        "who": True,
        "marked": True,
        "struck": True,
        "copy": True,
        "sent": [{"what": "shadow"}],
        "real": True,
    }


def test_history_says_when_the_shadow_agrees_or_failed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
return { same: detail(2).includes("<b>Shadow (editor-q4.gguf)</b>: same as pasted."),
  sameCopy: detail(2).includes('data-action="copy-shadow"'),
  cut: detail(3).includes("no version, its answer ran too long, so it wasn’t kept."),
  error: detail(4).includes(
    "<b>Shadow</b>: no version, no local model is running (Ollama, LM Studio)."),
  none: detail(5).includes("Shadow") };
""",
    )
    assert result == {"same": True, "sameCopy": False, "cut": True, "error": True, "none": False}


def test_history_marks_only_dictations_whose_shadow_differs(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
return [1, 2, 3, 4, 5].map((id) => row(id).includes("shadow differs"));
""",
    )
    assert result == [True, False, False, False, False]


SETTINGS = """
let provider = "";
let model = "";
const choices = [
  { id: "", label: "Off" },
  { id: "editor", label: "Talkies cleanup editor (experimental)", installed: true },
  { id: "local", label: "A model on this computer" },
  { id: "claude", name: "Claude Code", company: "Anthropic",
    label: "Claude Code, on your Claude plan", installed: true,
    consent: "Each dictation you paste is sent to Anthropic through Claude Code." },
];
const settings = () => ({ replacements: [], snippets: [], shadow_provider: provider,
  shadow_providers: choices, options: { shadow_model: model },
  shadow: { days: 7, compared: 42, different: 7, failed: 1, held: 2 } });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/options"] = ({ body }) => {
  if (body.key === "shadow_provider") provider = body.value;
  if (body.key === "shadow_model") model = body.value;
  return { ok: true, settings: settings() };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => nodes.page.innerHTML;
await loadSettings();
go("settings");
await H.advance(0);
"""


def test_settings_turns_on_the_shadow_and_says_what_it_does(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const off = { group: page().includes("Try another cleanup alongside"),
  why: page().includes(
    "History shows its version under yours, to compare. What’s pasted never changes"),
  week: page().includes("This week: 42 compared, 7 different"),
  file: page().includes("Editor file") };
onChange({ target: { dataset: { input: "shadow-provider" }, value: "editor" } });
await H.advance(0);
const on = { file: page().includes("Editor file"), local: page().includes("Stays on"),
  experimental: page().includes("Experimental."),
  week: page().includes("This week: 42 compared, 7 different, 2 the check would hold back") };
onChange({ target: { dataset: { input: "option-text", key: "shadow_model" },
  value: " /m/editor.gguf " } });
await H.advance(0);
return { off, on, sent: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert result == {
        "off": {"group": True, "why": True, "week": True, "file": False},
        "on": {"file": True, "local": True, "experimental": True, "week": True},
        "sent": [
            {"key": "shadow_provider", "value": "editor"},
            {"key": "shadow_model", "value": "/m/editor.gguf"},
        ],
    }


def test_a_cli_for_the_shadow_waits_for_the_user_to_confirm_what_it_sends(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
onChange({ target: { dataset: { input: "shadow-provider" }, value: "claude" } });
await H.advance(0);
const asked = { consent: page().includes("Each dictation you paste is sent to Anthropic"),
  confirm: page().includes(">Use Claude Code<"), sent: H.sent("/api/options").length };
await click({ action: "shadow-provider-cancel" });
const cancelled = { gone: !page().includes(">Use Claude Code<"), provider };
onChange({ target: { dataset: { input: "shadow-provider" }, value: "claude" } });
await click({ action: "shadow-provider-confirm" });
await H.advance(0);
return { asked, cancelled, sent: H.sent("/api/options").map((r) => r.body),
  note: page().includes("Each dictation you paste also goes to Anthropic."),
  privacy: page().includes("A second cleanup sends non-private dictations to Anthropic") };
""",
    )
    assert result == {
        "asked": {"consent": True, "confirm": True, "sent": 0},
        "cancelled": {"gone": True, "provider": ""},
        "sent": [{"key": "shadow_provider", "value": "claude"}],
        "note": True,
        "privacy": True,
    }


def test_an_older_service_has_no_shadow_group(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
await loadSettings();
go("settings");
await H.advance(0);
return nodes.page.innerHTML.includes("Try another cleanup");
""",
    )
    assert result is False
