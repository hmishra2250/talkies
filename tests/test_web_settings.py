"""Settings in panes (web/js/settings.js, settings-find.js): every setting is in one place, a
search shows the rows themselves, and a link lands on its row."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_web_app import NODE, run_page

from talkies import dashboard
from talkies.config import SWITCHES, Config, option_values

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def _settings() -> dict:
    """What the service answers where everything is offered and every switch is on."""

    cloud = [
        {"id": "local", "label": "A model on this computer"},
        {"id": "claude-cli", "label": "Claude Code", "name": "Claude Code", "installed": True},
    ]
    return {
        "replacements": [],
        "snippets": [],
        "switches": dict.fromkeys(SWITCHES, True),
        "options": option_values(Config()),
        "cleanup_level": "custom",
        "cleanup_switches": [
            "remove_fillers",
            "remove_verbal_tics",
            "backtrack",
            "spoken_lists",
            "spell_vocabulary",
            "context_awareness",
        ],
        "apps": ["Slack", "Mail"],
        "background": "rich",
        "styles": {"messages": "casual", "email": "as-said", "code": "as-said", "other": "as-said"},
        "transforms": [{"app": "Mail", "instruction": "Make it polite"}],
        "named_transforms": [{"name": "Fix grammar", "instruction": "Fix it", "key": ""}],
        "edit_provider": "local",
        "edit_providers": cloud,
        "notes_provider": "local",
        "notes_providers": cloud,
        "shadow_provider": "editor",
        "shadow_providers": [{"id": "", "label": "Off"}, {"id": "editor", "label": "Editor"}],
        "calendar": {
            "names": True,
            "source": "ics",
            "address": "",
            "brief": True,
            "reminder": True,
        },
        "calls": [{"text": "Zoom call at 19:31: offered, not recorded"}],
        "retention": {"preset": "custom", "days": 30, "audio": {}},
    }


PAGE = (
    f"const settings = {json.dumps(_settings())};"
    + """
H.routes["/api/settings"] = () => ({ ok: true, settings });
H.routes["/api/options"] = ({ body }) => {
  const where = body.key in settings.switches ? "switches" : "options";
  settings[where][body.key] = body.value;
  return { ok: true, settings };
};
H.routes["/api/speech"] = () => ({ ok: true, language: "en", model: "auto", microphone: "auto",
  languages: [{ value: "en", label: "English", ready: true }, { value: "hi", label: "Hindi" }],
  models: [{ value: "auto", label: "Automatic", description: "Picks", speaks: true },
    { value: "cohere-transcribe-2.0-nano-gguf", label: "Native Nano", speaks: true }],
  microphones: [{ value: "auto", label: "Automatic" }], meeting_model: "",
  meeting_models: [{ value: "", label: "Same" }] });
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle", meaning: { ready: true },
  permissions: { microphone: true, accessibility: false } } });
H.routes["/api/templates"] = () => ({ ok: true,
  templates: [{ id: "general", label: "General", builtin: true, instructions: "A summary" }] });
H.routes["/api/folders"] = () => ({ ok: true, folders: [{ id: 3, name: "Work", count: 2 }] });
H.routes["/api/people"] = () => ({ ok: true, people: [{ name: "Ana", meetings: 2, seconds: 60 }] });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count: 5, by_status: { pasted: 5 } } });
H.routes["/api/left"] = () => ({ ok: true, left: 0, since: "2026-12-01T00:00:00Z" });
H.routes["/api/update"] = () => ({ ok: true, update: { state: "idle", build: "0.2.1" } });
H.routes["/api/recording-folders"] = () => ({ ok: true, folders: [] });
H.routes["/api/coding-agents"] = () => ({ ok: true, on: false, whole: false,
  lines: ["A new mode"] });
H.routes["/api/connections"] = () => ({ ok: true,
  terminal: { state: "ready", path: "~/.local/bin/talkies", ours: false },
  assistants: ["claude-code", "claude-desktop", "codex", "cursor"]
    .map((id) => ({ id, name: id, state: "absent", path: "~/x" })) });
await loadHealth();
await loadPeople();
await loadStats();
await loadSettings();
await loadConnections();
"""
)


@pytest.mark.parametrize("shell", ["?shell=native", "?shell=gnome", ""])
def test_adaptive_idle_choice_can_be_selected_and_never_stays_explicit(tmp_path, shell):
    result = run_page(
        tmp_path,
        PAGE
        + """
const key = "model_idle_timeout_seconds";
const row = () => optionRows(S.settings.options, [key]).join("");
const original = row();
const pick = async (value) => {
  onChange({ target: { dataset: { input: "option", key, number: "true" },
    value, closest: () => null } });
  await H.advance(0);
  return { html: row(), value: S.settings.options[key] };
};
const adaptive = await pick("-1");
const never = await pick("0");
return { original, adaptive, never, sent: H.sent("/api/options").map((r) => r.body) };
""",
        search=shell,
    )
    assert '<option value="1800" selected>30 minutes</option>' in result["original"]
    assert '<option value="-1" selected>Adaptive</option>' in result["adaptive"]["html"]
    assert "30 minutes, or 5 when memory is low" in result["adaptive"]["html"]
    assert result["adaptive"]["value"] == -1
    assert '<option value="0" selected>Never</option>' in result["never"]["html"]
    assert result["never"]["value"] == 0
    assert result["sent"] == [
        {"key": "model_idle_timeout_seconds", "value": -1},
        {"key": "model_idle_timeout_seconds", "value": 0},
    ]


# Every control Settings had when it was one long page (24 December 2026), by its data attributes.
CONTROLS = set(
    """
background|calendar-ics|calendar-option calendar_names|calendar-option meeting_brief
calendar-option meeting_reminder|calendar-source|cleanup-level|dest-new|edit-provider|fold-delete 3
fold-edit 3|fold-new|forget-person Ana|keep-preset|left|meeting-model|move-look|notes-provider
option backtrack|option beam_size|option channels|option check_edits|option check_for_updates
option clipboard_restore_delay_ms|option compute_type|option context_awareness
option copy_while_talking|option cpu_threads
option device|option dictation_audio_retention_days|option dictation_text|option file_mentions
option finish_when_quiet
option fit_cursor|option hold_hotkey|option keep_dictation_audio|option keep_meeting_audio
option keep_note_audio|option learn_from_edits|option live_speakers|option live_transcription
option live_words|option look_over
option max_dictation_minutes|option mcp_allow_changes|option mcp_ask_by_voice
option meeting_audio_retention_days|option meeting_detection|option meeting_prompts
option model_idle_timeout_seconds
option never_send|option note_audio_retention_days|option note_key|option offline
option open_live_panel|option other_sound|option paste|option paste_where
option press_enter_command|option readable_terminals|option recorder|option remember_voices
option remove_fillers|option remove_verbal_tics|option restore_clipboard|option return_finishes
option sample_rate|option screen_ocr|option search_by_meaning|option search_by_meaning_older
option separate_channels|option separate_speakers|option sound_cues
option speaker_separation|option spell_vocabulary|option spoken_cues
option spoken_code|option spoken_commands|option spoken_edits|option spoken_lists
option spoken_numbers|option stop_with_call|option talk_button|option transform_timeout_seconds
option meeting_timezone
option typing_wpm|option vad_filter|option voice_routing|option voice_routing_return
option-text always_record|option-text app_aliases|option-text initial_prompt
option-text notes_model|option-text notes_model_url|option-text shadow_model|pill-reset|setup-open
shadow-provider|shortcuts|speech-language|speech-microphone|speech-model|style|style code
style email|style messages|style other|tpl-duplicate general|tpl-new|tx|tx-edit Fix grammar
tx-remove Fix grammar|update check|xform|xform-edit Mail|xform-remove Mail
""".strip()
    .replace("\n", "|")
    .split("|")
)

FOUND = """
const controls = (html) => [...html.matchAll(/<(?:button|select|input|textarea|form)\\b[^>]*>/g)]
  .map(([tag]) => {
    const at = (name) => tag.match(new RegExp(` data-${name}="([^"]*)"`))?.[1];
    return [at("action") || at("input") || at("form") || at("page-link"), at("key"), at("kind"),
      at("app"), at("step"), at("id"), at("name")].filter(Boolean).join(" ");
  });
"""


def test_no_setting_was_lost_and_each_is_in_exactly_one_pane(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + FOUND
        + """
panesShown = onePane;
go("settings");
await H.advance(0);
const panes = {};
for (const [id] of PANES) {
  openPane(id);
  panes[id] = controls(settingsBody());
}
return panes;
""",
    )
    places = [(control, pane) for pane, controls in result.items() for control in controls]
    found = [control for control, _pane in places]
    assert CONTROLS - set(found) == set()
    twice = {control for control in CONTROLS if found.count(control) > 1}
    assert twice == {"calendar-ics"}  # the form and its field share a name
    assert len({pane for control, pane in places if control == "calendar-ics"}) == 1


def test_meeting_timezone_picker_saves_a_named_zone_and_can_return_to_est(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
go("settings"); await H.advance(0);
openPane("meetings");
const before = settingsBody();
onChange({ target: { dataset: { input: "option", key: "meeting_timezone", number: "false" },
  value: "Asia/Kolkata", closest: () => null } });
await H.advance(0);
const chosen = S.settings.options.meeting_timezone;
const after = settingsBody();
onChange({ target: { dataset: { input: "option", key: "meeting_timezone", number: "false" },
  value: "", closest: () => null } });
await H.advance(0);
return { before, chosen, after, reset: S.settings.options.meeting_timezone,
  sent: H.sent("/api/options").map(r => r.body) };
""",
    )
    assert 'value="" selected>EST' in result["before"]
    assert 'value="America/New_York"' in result["before"]
    assert result["chosen"] == "Asia/Kolkata"
    assert 'value="Asia/Kolkata" selected' in result["after"]
    assert result["reset"] == ""
    assert result["sent"] == [
        {"key": "meeting_timezone", "value": "Asia/Kolkata"},
        {"key": "meeting_timezone", "value": ""},
    ]


def test_meeting_timezone_picker_offers_common_zones_in_older_webviews(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
Intl.supportedValuesOf = undefined;
return meetingTimezoneChoices();
""",
    )
    zones = dict(result)
    assert zones[""].startswith("EST")
    assert "UTC" in zones and "America/New_York" in zones and "Asia/Kolkata" in zones


def test_every_row_has_a_name_of_its_own_and_no_heading_says_it_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
go("settings");
await H.advance(0);
return { rows: settingRows().map(({ html, ...row }) => row), words: Object.keys(SETTING_WORDS),
  groups: PANES.flatMap(([id, name]) => paneGroups(id).map(([title, rows]) =>
    [name, title, settingRows().filter((row) => row.pane === id && row.group === title)
      .map((row) => row.title)])),
  keys: [...SWITCHES.map((spec) => spec[0]), ...Object.keys(OPTIONS)] };
""",
    )
    ids = [row["id"] for row in result["rows"]]
    assert all(ids) and all(row["title"] for row in result["rows"])
    assert len(ids) == len(set(ids)) > 95
    # A setting's row is named by its key; these three are drawn on other pages, or in turn
    # with one that is here (a cloud editor's wait and model).
    elsewhere = {"default_mode", "left_retention_days"}
    in_turn = {"cloud_edit_timeout_seconds", "edit_provider_model", "notes_provider_model"}
    assert set(result["keys"]) - set(ids) == elsewhere | in_turn
    # Every row other words are known for is there.
    assert set(result["words"]) <= set(ids)
    for pane, title, rows in result["groups"]:
        assert title != pane, "a group named like its pane"
        assert rows != [title], "a heading over one row of the same name"


@pytest.mark.parametrize(
    ("query", "wanted", "first"),
    [
        ("mic", "microphone", True),
        ("hindi", "latin_hindi", True),  # by its name, and then what it is spoken in
        ("hindi", "language", False),
        ("whisper", "model", False),
        ("dark", "background", True),
        ("dark mode", "background", True),
        ("delete after", "dictation_audio_retention_days", False),
        ("shadow cleanup", "shadow_provider", True),
        ("um", "remove_fillers", True),
        ("hotkey", "hold_key", False),
        ("the music", "other_sound", True),
        ("Glossary", "initial_prompt", False),
        ("diarisation", "separate_speakers", False),
        ("slack", "destination-new", False),
        ("grammar", "transform-Fix grammar", True),
        ("update", "updates", False),
        ("timezone", "meeting_timezone", True),
        ("EST", "meeting_timezone", False),
    ],
)
def test_a_search_finds_a_row_by_its_name_or_other_words_people_use(
    tmp_path: Path, query: str, wanted: str, first: bool
) -> None:
    found = run_page(
        tmp_path,
        PAGE
        + f"""
go("settings");
await H.advance(0);
return findSettings({json.dumps(query)}).map((row) => row.id);
""",
    )
    assert wanted in found
    assert len(found) < 30
    if first:
        assert found[0] == wanted


def test_a_search_shows_the_rows_working_under_their_panes_name(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
panesShown = onePane;
go("settings");
await H.advance(0);
const field = nodes.page.querySelector('[data-input="set-query"]');
field.focus();
field.value = "press enter";
onInput({ target: field });
const body = () => region("set-body").innerHTML;
const shown = { heads: [...body().matchAll(/<h2>([^<]*)<\\/h2>/g)].map((m) => m[1]),
  works: body().includes('aria-checked="true" data-action="option" data-key="press_enter_command"'),
  row: body().includes('data-row="press_enter_command"'), other: body().includes("typing_wpm"),
  kept: field === nodes.page.querySelector('[data-input="set-query"]')
    && document.activeElement === field };
// One of a list that a form belongs to brings the whole list, so Edit has its form to open.
field.value = "grammar";
onInput({ target: field });
const list = body().includes('data-form="tx"');
field.value = "zebra <b>";
onInput({ target: field });
const none = body();
await onClick({ target: { closest: (sel) =>
  (sel === "[data-action]" ? { dataset: { action: "set-clear" } } : null) } });
return { shown, list, none, back: body().includes("typing_wpm"), field: field.value };
""",
    )
    assert result["shown"] == {
        "heads": ["Cleanup", "Speech"],
        "works": True,
        "row": True,
        "other": False,
        "kept": True,
    }
    assert result["list"] is True
    assert "No setting has “zebra &lt;b&gt;”" in result["none"]
    assert 'data-action="set-clear"' in result["none"]
    assert (result["back"], result["field"]) == (True, "")


def test_settings_open_at_the_pane_they_were_left_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = run_page(
        tmp_path,
        PAGE
        + """
panesShown = onePane;
go("settings");
await H.advance(0);
const first = S.set.pane;
settingsAction("set-pane", { dataset: { pane: "privacy" } });
go("home");
await H.advance(0);
go("settings");
await H.advance(0);
return { first, again: nodes.page.innerHTML.includes('data-row="never_send"'),
  kept: Object.fromEntries(H.kept) };
""",
    )
    kept = {"talkies.pane": left["kept"]["talkies.pane"]}  # and no other of the page's own
    assert (left["first"], left["again"], kept) == ("general", True, {"talkies.pane": "privacy"})
    monkeypatch.setenv("HARNESS_KEPT", json.dumps(kept))
    assert run_page(tmp_path, "return S.set.pane;") == "privacy"
    monkeypatch.setenv("HARNESS_KEPT", '{"talkies.pane": "gone"}')
    assert run_page(tmp_path, "return S.set.pane;") == "general"


LANDING = (
    PAGE
    + """
panesShown = onePane;
const went = [];
const find = nodes.page.querySelector.bind(nodes.page);
nodes.page.querySelector = (selector) => {
  const found = find(selector);
  if (found && /data-row|group /.test(selector)) {
    found.scrollIntoView = () => went.push(["to", selector]);
    found.animate = () => went.push(["tint", selector]);
  }
  return found;
};
const seen = () => ({ page: S.page, pane: S.set.pane, went: [...new Set(went.map(String))] });
"""
)


def test_a_link_from_another_page_lands_on_its_row_and_tints_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LANDING
        + """
go("shortcuts");
await H.advance(0);
settings.switches.spoken_edits = false;
await loadSettings();
updatePage();
const link = region("spoken-edits").innerHTML
  .match(/data-page-link="settings" data-setting="([^"]*)"/)[1];
S.set.query = "left over";
const dataset = { pageLink: "settings", setting: link };
await onClick({ target: { closest: (sel) => (sel === "[data-page-link]" ? { dataset } : null) } });
await H.advance(0);
const landed = seen();
went.length = 0;
go("home");
await H.advance(0);
go("settings"); // from the sidebar: nothing is tinted
await H.advance(0);
return { landed, later: went.length, query: S.set.query };
""",
    )
    at = '[data-row="spoken_edits"]'
    assert result == {
        "landed": {"page": "settings", "pane": "cleanup", "went": [f"to,{at}", f"tint,{at}"]},
        "later": 0,
        "query": "",
    }


def test_show_setting_finds_every_row_and_the_one_a_hidden_row_belongs_to(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LANDING
        + """
go("settings");
await H.advance(0);
const missed = [];
for (const row of settingRows()) {
  went.length = 0;
  showSetting(row.id);
  await H.advance(0);
  if (S.set.pane !== row.pane || !went.some(([what]) => what === "tint")) missed.push(row.id);
}
// Its switch is off, so the row isn't there: the switch is what the link is about.
settings.switches.voice_routing = false;
settings.cleanup_level = "standard";
await loadSettings();
const instead = ["app_aliases", "remove_fillers"].map((id) => settingAt(id).id);
went.length = 0;
showSetting("no such row");
await H.advance(0);
return { missed, instead, unknown: went.length };
""",
    )
    assert result == {
        "missed": [],
        "instead": ["voice_routing", "cleanup_level"],
        "unknown": 0,
    }


def test_the_list_is_walked_with_the_arrows_and_the_search_has_keys(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
panesShown = onePane;
go("settings");
await H.advance(0);
const press = (key, target, more = {}) => {
  let stopped = false;
  settingsKey({ key, target, preventDefault: () => { stopped = true; }, ...more });
  return stopped;
};
const item = (pane) => ({ dataset: { action: "set-pane", pane }, matches: () => false });
press("ArrowDown", item("general"));
const down = [S.set.pane, document.activeElement.dataset.pane];
press("End", item("speech"));
const end = S.set.pane;
const past = press("ArrowDown", item("advanced"));
press("Home", item("advanced"));
const home = S.set.pane;
press("f", item("general"), { metaKey: true });
const field = document.activeElement.dataset.input;
searchSettings("mic");
press("Escape", { dataset: { input: "set-query" }, blur() {} });
return { down, end, past, home, field, query: S.set.query };
""",
        search="?skin=mac",
    )
    assert result == {
        "down": ["speech", "speech"],
        "end": "advanced",
        "past": False,
        "home": "general",
        "field": "set-query",
        "query": "",
    }


def test_what_is_rarely_needed_is_behind_the_rows_i(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
go("settings");
await H.advance(0);
const said = () => nodes.page.innerHTML.includes("GitHub sees this computer’s network address");
const before = said();
const press = () => settingsAction("set-more", { dataset: { id: "check_for_updates" } });
press();
const open = said() && nodes.page.innerHTML.includes('aria-expanded="true"');
press();
return { before, open, shut: said(), found: findSettings("network address").map((r) => r.id) };
""",
    )
    assert (result["before"], result["open"], result["shut"]) == (False, True, False)


def _light(colour: str) -> float:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(one: str, other: str) -> float:
    high, low = sorted((_light(one), _light(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_a_switch_that_is_on_is_plain_to_see_in_light_mode() -> None:
    css = (dashboard.WEB_ROOT / "app.css").read_text(encoding="utf-8")
    on = css.split("--on: ", 1)[1][:7]
    assert 'html[data-skin] .sw[aria-checked="true"] { background: var(--on); }' in css
    assert _contrast(on, "#ffffff") > 4.5  # its white knob, and GNOME's white rows
    assert _contrast(on, "#f0eee9") > 3  # the plain ground under a Mac's rows
    assert _contrast(on, "#d9d9db") > 3  # beside one that is off


def test_the_app_a_meetings_sound_comes_from_is_picked_from_a_list(tmp_path: Path) -> None:
    """It asked for a bundle ID, which nobody knows by heart."""

    result = run_page(
        tmp_path,
        """
let app = "";
const refuse = (value) => value && !value.includes(".");
const now = () => ({ switches: {}, options: { system_audio_app: app } });
H.routes["/api/settings"] = () => ({ ok: true, settings: now() });
H.routes["/api/options"] = ({ body }) => {
  if (refuse(body.value)) return { ok: false, error: "Use an app bundle ID, such as us.zoom.xos" };
  app = body.value;
  return { ok: true, settings: now() };
};
H.routes["/api/sound-apps"] = () => ({ ok: true, apps: [
  { id: "com.example.amp", name: "Amp <3", calls: false },
  { id: "us.zoom.xos", name: "zoom.us", calls: true }] });
const said = [];
showToast = (text) => said.push(text);
await H.advance(0);
await loadSettings();
const rows = () => soundAppRows(S.settings.options).join("");
const old = rows();
await loadSoundApps();
const list = rows();
const change = async (input, value) => {
  onChange({ target: { dataset: { input, key: "system_audio_app" }, value, closest: () => null } });
  await H.advance(0);
};
await change("sound-app", "us.zoom.xos");
const zoom = [app, rows()];
await takeBack("undo");
const undone = app;
await change("sound-app", "other");
const other = [app, rows()];
S.optDraft.system_audio_app = "zoom";
await change("option-text", "zoom");
const refused = [app, said.at(-1), rows()];
await change("option-text", " org.example.call ");
return { old, list, zoom, undone, other, refused, typed: [app, rows()] };
""",
        search="?shell=native",
    )
    field = 'data-input="option-text"'
    assert field in result["old"] and "<select" not in result["old"]  # an older service
    assert '<option value="" selected>All of the Mac’s sound</option>' in result["list"]
    calls, others = result["list"].split('label="Other apps"')
    assert 'label="Call apps"><option value="us.zoom.xos">zoom.us</option>' in calls
    assert "Amp &lt;3" in others and field not in result["list"]
    assert result["zoom"][0] == "us.zoom.xos"
    assert '<option value="us.zoom.xos" selected>' in result["zoom"][1]
    assert result["undone"] == ""
    assert result["other"][0] == "" and field in result["other"][1]
    assert '<option value="other" selected>' in result["other"][1]
    assert result["refused"][:2] == ["", "Use an app bundle ID, such as us.zoom.xos"]
    assert 'value="zoom"' in result["refused"][2]
    assert result["typed"][0] == "org.example.call"
    assert '<option value="org.example.call" selected>' in result["typed"][1]
    assert field not in result["typed"][1]


@pytest.mark.parametrize("error", [False, True])
def test_settings_can_preview_recording_tones_without_changing_preferences(tmp_path, error):
    result = run_page(
        tmp_path,
        PAGE
        + f"const refuseTone = {str(error).lower()};"
        + """
panesShown = onePane;
settings.switches.sound_cues = false;
const said = [];
showToast = (text) => said.push(text);
go("settings");
await H.advance(0);
openPane("speech");
const body = () => nodes.page.innerHTML;
const before = body();
let busy = "";
H.routes["/api/setup/tones"] = () => {
  busy = body();
  return refuseTone ? {ok:false,error:"No audio output is available"} : {ok:true};
};
const writes = H.sent("/api/options").length;
const attempts = H.sent("/api/setup/tones").length;
await setupAction("setup-tones", {dataset:{}});
return {before,busy,after:body(),said,playing:S.previewingPrompts,
  unchanged:settings.switches.sound_cues === false,
  writes:H.sent("/api/options").length-writes,
  attempts:H.sent("/api/setup/tones").length-attempts,
  recordings:H.sent("/api/meeting/start").length+H.sent("/api/setup/live").length};
""",
    )
    assert "Play tones" in result["before"]
    assert "disabled>Playing…" in result["busy"]
    assert "Play tones" in result["after"] and not result["playing"]
    assert result["unchanged"] and result["writes"] == result["recordings"] == 0
    assert result["attempts"] == 1
    assert result["said"] == (["No audio output is available"] if error else [])
