"""AI editing in the window (web/js): the cleanup level, who edits text (and what a cloud
choice sends, before anything changes), and transforms with their shortcuts."""

from __future__ import annotations

from pathlib import Path

from test_web_app import pytestmark as needs_node
from test_web_app import run_page

pytestmark = needs_node

SETTINGS = """
const CONSENT = "Text you ask Talkies to edit is sent to Anthropic through Claude Code: the "
  + "selection and your spoken instruction in Command Mode.";
let state = { level: "standard", provider: "local", transforms: [
  { name: "Fix grammar", instruction: "Fix spelling, grammar and punctuation.", key: "" },
  { name: "Make it formal", instruction: "Rewrite this in a clear, formal tone.",
    key: "Control+Alt+f" }] };
const SWITCHES_ON = { remove_fillers: true, remove_verbal_tics: true, backtrack: true,
  spoken_lists: true, spell_vocabulary: true, context_awareness: true, paste: true,
  sound_cues: false };
const settings = () => ({ replacements: [], snippets: [], background: "rich", transforms: [],
  apps: [], transform_timeout: 4, cloud_edit_timeout: 30, switches: SWITCHES_ON,
  cleanup_level: state.level, cleanup_switches: ["remove_fillers", "remove_verbal_tics",
    "backtrack", "spoken_lists", "spell_vocabulary", "context_awareness"],
  edit_provider: state.provider, edit_providers: [{ id: "local", label: "A model" },
    { id: "claude-cli", name: "Claude Code", company: "Anthropic",
      label: "Claude Code, on your Claude plan", consent: CONSENT, installed: true }],
  named_transforms: state.transforms });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/options"] = ({ body }) => {
  if (body.key === "cleanup_level") state.level = body.value;
  if (body.key === "edit_provider") state.provider = body.value;
  return { ok: true, settings: settings() };
};
H.routes["/api/named-transforms"] = ({ body }) => {
  const gone = (body.previous || body.name).toLowerCase();
  state.transforms = state.transforms.filter((t) => t.name.toLowerCase() !== gone);
  if (body.instruction !== null) state.transforms.push(
    { name: body.name, instruction: body.instruction, key: body.key ? "Control+Alt+s" : "" });
  return { ok: true, settings: settings() };
};
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return this.form.values[name]; } };
const submit = (values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="tx"]' ? { values } : null) } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const change = (input, value) => onChange({ target: { dataset: { input }, value } });
const page = () => nodes.page.innerHTML;
await loadSettings();
go("settings");
await H.advance(0);
"""


def test_with_never_send_anything_on_no_pane_says_that_text_is_sent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
state.provider = "claude-cli";
const meetings = "Meeting transcripts are sent to Anthropic (Claude).";
const more = () => ({ ...settings(), notes_provider: "claude-cli", notes_providers: [
  { id: "local", label: "A model" },
  { id: "claude-cli", name: "Claude Code", label: "Claude Code", consent: meetings }] });
H.routes["/api/settings"] = () => ({ ok: true, settings: more() });
const shown = async () => {
  await loadSettings();
  return [editGroup, notesGroup, rewriteGroup].map((group) => groupHtml(group(S.settings)));
};
const before = await shown();
SWITCHES_ON.never_send = true;
return { before, after: await shown(), consent: [CONSENT, meetings] };
""",
    )
    edit, notes, rewrite = result["before"]
    assert result["consent"][0] in edit and result["consent"][1] in notes
    assert "Claude Code (Anthropic) rewrites what you dictate" in rewrite
    for group in result["after"]:
        assert ">Never send anything</button> is on: nothing leaves" in group
        assert "Claude Code isn’t used" in group
        assert "sent to" not in group and "rewrites what you dictate" not in group


def test_cleanup_is_one_level_and_custom_shows_its_switches(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const LEVEL = /<option value="(\\w+)" selected>(None|Light|Standard|Polished|Custom)</;
const at = () => ({ selected: page().match(LEVEL)?.[1],
  fillers: page().includes('data-key="remove_fillers"'), paste: page().includes('data-key="paste"'),
  polishNote: page().includes("edits each dictation before it’s pasted") });
const standard = at();
await change("cleanup-level", "custom");
await H.advance(0);
const custom = at();
await change("cleanup-level", "polished");
await H.advance(0);
return { standard, custom, polished: at(),
  sent: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert result == {
        "standard": {"selected": "standard", "fillers": False, "paste": True, "polishNote": False},
        "custom": {"selected": "custom", "fillers": True, "paste": True, "polishNote": False},
        "polished": {"selected": "polished", "fillers": False, "paste": True, "polishNote": True},
        "sent": [
            {"key": "cleanup_level", "value": "custom"},
            {"key": "cleanup_level", "value": "polished"},
        ],
    }


def test_choosing_a_cli_says_what_it_sends_and_waits_for_a_click(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const local = page().includes("The text never leaves");
await change("edit-provider", "claude-cli");
await H.advance(0);
const asked = { consent: page().includes(CONSENT), button: page().includes(">Use Claude Code<"),
  sent: H.sent("/api/options").length };
click({ action: "edit-provider-cancel" });
const cancelled = { consent: page().includes(CONSENT), provider: state.provider };
await change("edit-provider", "claude-cli");
await click({ action: "edit-provider-confirm" });
await H.advance(0);
return { local, asked, cancelled, sent: H.sent("/api/options").map((r) => r.body),
  chosen: page().includes(CONSENT), cancel: page().includes("press Cancel on it to stop"),
  footer: page().includes("the text you ask to edit goes to Anthropic")
    && !page().includes("Nothing leaves") };
""",
    )
    assert result == {
        "local": True,
        "asked": {"consent": True, "button": True, "sent": 0},  # nothing sent before the click
        "cancelled": {"consent": False, "provider": "local"},
        "sent": [{"key": "edit_provider", "value": "claude-cli"}],
        "chosen": True,
        "cancel": True,
        "footer": True,  # the page's last line no longer says nothing leaves
    }


def test_transforms_are_listed_added_edited_and_removed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const shown = { group: page().includes("<h2>Transforms</h2>"),
  formal: page().includes("<b>Make it formal</b>"), keys: page().includes("<kbd>F</kbd>") };
onInput({ target: { dataset: { input: "tx-name" }, value: "Spanish" } });
onInput({ target: { dataset: { input: "tx-text" }, value: "Translate to Spanish" } });
updatePage();
const kept = page().includes('value="Spanish"')
  && page().includes(">Translate to Spanish</textarea>");
await submit({ name: "Spanish", instruction: "Translate to Spanish", key: "ctrl+alt+s" });
await H.advance(0);
click({ action: "tx-edit", name: "Fix grammar" });
const editing = page().includes(">Fix spelling, grammar and punctuation.</textarea>")
  && !page().includes("<b>Fix grammar</b>");
await submit({ name: "Fix it", instruction: "Fix spelling.", key: "" });
await H.advance(0);
await click({ action: "tx-remove", name: "Make it formal" });
await H.advance(0);
return { shown, kept, editing, sent: H.sent("/api/named-transforms").map((r) => r.body),
  names: state.transforms.map((t) => t.name), cleared: S.tx };
""",
    )
    assert result["shown"] == {"group": True, "formal": True, "keys": True}
    assert result["kept"] and result["editing"]
    assert result["sent"] == [
        {
            "name": "Spanish",
            "instruction": "Translate to Spanish",
            "key": "ctrl+alt+s",
            "previous": "",
            "adding": True,
        },
        {
            "name": "Fix it",
            "instruction": "Fix spelling.",
            "key": "",
            "previous": "Fix grammar",
            "adding": False,
        },
        {"name": "Make it formal", "instruction": None},
    ]
    assert result["names"] == ["Spanish", "Fix it"]
    assert result["cleared"] == {"name": "", "text": "", "key": "", "editing": ""}


def test_a_transforms_shortcut_is_detected_and_listed_with_the_keys(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
let polls = 0;
H.routes["/api/hotkey/capture"] = ({ method }) => method === "POST"
  ? { ok: true, capture: { state: "waiting" } }
  : { ok: true, capture: polls++ ? { state: "captured", binding: "Control_L+Alt_L+s" }
                                 : { state: "waiting" } };
const detecting = click({ action: "tx-capture" });
for (let i = 0; i < 4; i += 1) await H.advance(800);
await detecting;
const detected = { key: S.tx.key, said: S.txState };
go("shortcuts");
await H.advance(0);
const keys = nodes.page.querySelector('[data-region="keys"]').innerHTML;
return { detected,
  listed: keys.includes("<b>Make it formal</b>") && keys.includes("<kbd>F</kbd>") };
""",
    )
    assert result["detected"]["key"] == "Control_L+Alt_L+s"
    assert result["detected"]["said"].startswith("Detected ")
    assert result["listed"] is True
