"""Every setting in the window: the ones that were only in config.toml (meeting detection, how
long dictation audio is kept, the local notes model, how voices are told apart, ...) are
changed from Settings, saved to config.toml, and used at once."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_service import service
from test_web_app import NODE, run_page

from talkies import config as config_module
from talkies import dashboard, diarize
from talkies.config import CHOICES, NUMBERS, SWITCHES, TEXTS, Config, load_config, option_values


def _set(instance, key: str, value) -> dict:
    return instance.handle({"command": "set_option", "key": key, "value": value})


def _saved(key: str):
    loaded = load_config()
    section = NUMBERS[key][0] if key in NUMBERS else "behavior"
    return getattr(getattr(loaded, section), key)


def test_every_setting_with_a_value_is_offered_by_the_window() -> None:
    # config.py's own lists against what Settings draws (app.js OPTIONS and SWITCHES).
    script = (Path(dashboard.WEB_ROOT) / "app.js").read_text()
    for key in (*CHOICES, *NUMBERS, *TEXTS):
        assert f"\n  {key}: [" in script, key
    for key in SWITCHES:
        assert f'["{key}", ' in script, key
    assert CHOICES["speaker_separation"] == diarize.METHODS


def test_every_behaviour_setting_is_in_the_window_or_said_to_be_technical() -> None:
    offered = {*SWITCHES, *CHOICES, *NUMBERS, *TEXTS}
    # Changed from their own pickers or groups: talk key, notes provider, the speech model, and
    # Settings' Calendar group (calendarGroup in app.js).
    elsewhere = {"hold_key", "notes_provider", "model", "language"}
    elsewhere |= {"calendar_names", "calendar_source", "calendar_ics", "meeting_brief"}
    # Settings' Cleanup level picker and AI editing's "Edit text with" (app.js).
    elsewhere |= {"cleanup_level", "edit_provider"}
    behavior = set(config_module.BehaviorConfig.__annotations__)
    assert behavior - offered - elsewhere == set()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("meeting_detection", "auto"),
        ("meeting_detection", "off"),
        ("speaker_separation", "classic"),
        ("speaker_separation", "nemotron"),
        ("dictation_audio_retention_days", 30),
        ("dictation_audio_retention_days", 0),
        ("max_dictation_minutes", 30),
        ("clipboard_restore_delay_ms", 750),
        ("transform_timeout_seconds", 10),
        ("model_idle_timeout_seconds", 7200),
        ("notes_model_url", "http://127.0.0.1:11434/v1"),
        ("notes_model", "llama3.2"),
        ("notes_provider_model", "sonnet"),
        ("edit_provider_model", "haiku"),
        ("cloud_edit_timeout_seconds", 60),
        ("note_key", "m"),
        ("restore_clipboard", False),
        ("keep_note_audio", False),
        ("keep_meeting_audio", False),
        ("live_transcription", False),
        ("spoken_commands", False),
    ],
)
def test_a_setting_round_trips_through_config_toml(tmp_path: Path, monkeypatch, key, value) -> None:
    instance = service(tmp_path, monkeypatch)
    answer = _set(instance, key, value)
    assert answer == {"ok": True, "key": key, "value": value}
    assert _saved(key) == value  # in config.toml, for the next start
    section = NUMBERS[key][0] if key in NUMBERS else "behavior"
    assert getattr(getattr(instance.config, section), key) == value  # and in use now
    shown = dashboard._DashboardContext.from_target(instance).settings()
    assert (shown["switches"] if key in SWITCHES else shown["options"])[key] == value


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("meeting_detection", "always", "one of notify, auto, off"),
        ("speaker_separation", "magic", "one of auto, nemotron, classic"),
        ("dictation_audio_retention_days", -1, "from 0 to 3650"),
        ("dictation_audio_retention_days", 2.5, "whole number"),
        ("dictation_audio_retention_days", True, "is a number"),
        ("max_dictation_minutes", "10", "is a number"),
        ("notes_model_url", "https://api.example.com/v1", "must run on this computer"),
        # Loopback but HTTPS: the requests to it allow plain HTTP only, so never saved.
        ("notes_model_url", "https://127.0.0.1:11434/v1", "must run on this computer"),
        ("notes_model_url", "ftp://127.0.0.1/v1", "must run on this computer"),
        ("notes_model", "a\nb", "one line"),
        ("note_key", "nm", "at most 1"),
        ("note_key", "!", "a letter or a digit"),
        ("live_transcription", "yes", "true or false"),
    ],
)
def test_a_value_out_of_range_is_refused_and_nothing_is_saved(
    tmp_path: Path, monkeypatch, key, value, error
) -> None:
    instance = service(tmp_path, monkeypatch)
    before = _saved(key)
    answer = _set(instance, key, value)
    assert answer["ok"] is False and error in answer["error"]
    assert _saved(key) == before


def test_settings_apply_at_once(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.injector.restore_clipboard = True
    _set(instance, "restore_clipboard", False)
    _set(instance, "clipboard_restore_delay_ms", 1500)
    assert instance.injector.restore_clipboard is False
    assert instance.injector.restore_delay_ms == 1500
    instance._last_audio_prune = 0.0
    _set(instance, "dictation_audio_retention_days", 7)
    assert instance._last_audio_prune == float("-inf")  # pruned by the loop in a moment
    _set(instance, "notes_model_url", "http://localhost:1234/v1/")
    assert instance.config.behavior.notes_model_url == "http://localhost:1234/v1"
    _set(instance, "meeting_detection", "off")
    assert instance.check_meetings() is None  # the watcher thread carries on, doing nothing


def test_the_hold_key_and_note_key_change_the_running_listener(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    switched: list[bool] = []
    instance.hold_hotkey_changed = switched.append
    _set(instance, "hold_hotkey", False)
    assert switched == [False] and load_config().behavior.hold_hotkey is False

    class Listener:
        note = "n"

        def set_note_key(self, key):
            if key == "1":
                raise ValueError("1 is not a key Talkies can use for voice notes")
            self.note = key

    instance.hotkeys = Listener()
    assert _set(instance, "note_key", "M")["value"] == "m"
    assert instance.hotkeys.note == "m"
    assert _set(instance, "note_key", "")["ok"] is True and instance.hotkeys.note is None
    refused = _set(instance, "note_key", "1")
    assert "can use for voice notes" in refused["error"] and load_config().behavior.note_key == ""


def test_option_values_lists_what_the_window_shows() -> None:
    values = option_values(Config())
    assert values["meeting_detection"] == "notify"
    assert values["model_idle_timeout_seconds"] == 1800
    assert set(values) == {*CHOICES, *NUMBERS, *TEXTS}


needs_node = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# --- the page ------------------------------------------------------------------------------------

PAGE = """
let settings = { replacements: [], snippets: [], notes_provider: "local",
  notes_providers: [{ id: "local", label: "A model on this computer" }],
  switches: { paste: true, keep_dictation_audio: true, keep_note_audio: true,
    keep_meeting_audio: true, live_transcription: true, separate_speakers: true,
    remember_voices: true, restore_clipboard: true, spoken_commands: true, hold_hotkey: true },
  options: { meeting_detection: "notify", speaker_separation: "auto",
    dictation_audio_retention_days: 14, max_dictation_minutes: 10,
    clipboard_restore_delay_ms: 350, transform_timeout_seconds: 4,
    model_idle_timeout_seconds: 1800, notes_model_url: "", notes_model: "",
    notes_provider_model: "", note_key: "n" } };
H.routes["/api/settings"] = () => ({ ok: true, settings });
H.routes["/api/options"] = ({ body }) => {
  const where = body.key in settings.switches ? "switches" : "options";
  settings = { ...settings, [where]: { ...settings[where], [body.key]: body.value } };
  return { ok: true, settings };
};
const page = () => nodes.page.innerHTML;
const heads = () => [...page().matchAll(/<h2>([^<]*)<\\/h2>/g)].map((m) => m[1]);
const select = (key) =>
  (page().match(new RegExp(`<select[^>]*data-key="${key}"[^>]*>.*?</select>`)) || [""])[0];
const chosen = (key) => (select(key).match(/<option value="([^"]*)" selected>/) || [])[1];
const change = (key, value, number) =>
  onChange({ target: { dataset: { input: "option", key, number: String(number) }, value } });
"""


@needs_node
def test_settings_groups_the_new_settings_and_saves_a_choice(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await loadSettings();
go("settings");
await H.advance(0);
const before = { heads: heads(), detection: chosen("meeting_detection"),
  retention: chosen("dictation_audio_retention_days"), idle: chosen("model_idle_timeout_seconds"),
  separation: chosen("speaker_separation"), url: page().includes('data-key="notes_model_url"') };
change("meeting_detection", "auto", false);
await H.advance(0);
change("dictation_audio_retention_days", "90", true);
await H.advance(0);
return { before, sent: H.sent("/api/options").map((r) => r.body),
  detection: chosen("meeting_detection"), retention: chosen("dictation_audio_retention_days") };
""",
    )
    assert result["before"] == {
        "heads": [
            "Transcription",
            "While you dictate",
            "Keys",
            "Recordings",
            "Meetings",
            "Meeting notes",
            "Folders",
            "Send to other tools",
            "Pill",
            "Window",
            "Advanced",
            "History",
        ],
        "detection": "notify",
        "retention": "14",
        "idle": "1800",
        "separation": "auto",
        "url": True,
    }
    assert result["sent"] == [
        {"key": "meeting_detection", "value": "auto"},
        {"key": "dictation_audio_retention_days", "value": 90},
    ]
    assert result["detection"] == "auto" and result["retention"] == "90"


@needs_node
def test_a_typed_setting_survives_a_redraw_and_is_saved_when_left(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await loadSettings();
go("settings");
await H.advance(0);
const target = { dataset: { input: "option-text", key: "notes_model_url" },
  value: "http://127.0.0.1:1234/v1" };
onInput({ target });
updatePage();
const kept = page().includes('value="http://127.0.0.1:1234/v1"');
onChange({ target });
await H.advance(0);
return { kept, sent: H.sent("/api/options").map((r) => r.body), draft: S.optDraft };
""",
    )
    assert result == {
        "kept": True,
        "sent": [{"key": "notes_model_url", "value": "http://127.0.0.1:1234/v1"}],
        "draft": {},
    }


@needs_node
def test_a_value_set_by_hand_is_shown_and_keeping_no_audio_hides_its_retention(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
settings.options.dictation_audio_retention_days = 45;
await loadSettings();
go("settings");
await H.advance(0);
const custom = chosen("dictation_audio_retention_days");
const label = select("dictation_audio_retention_days").includes(">45 (set by hand)<");
const button = { dataset: { key: "keep_dictation_audio" },
  getAttribute: () => "true", setAttribute() {} };
await setOption(button);
await H.advance(0);
return { custom, label, gone: !page().includes('data-key="dictation_audio_retention_days"') };
""",
    )
    assert result == {"custom": "45", "label": True, "gone": True}


SCREEN = """
settings.switches.screen_ocr = true;
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, screen_recording: "denied" } });
await loadHealth();
await loadSettings();
go("settings");
await H.advance(0);
return { offered: page().includes('data-key="screen_ocr"'),
  needed: page().includes("Privacy_ScreenCapture") };
"""


@needs_node
def test_screen_reading_is_offered_on_a_mac_and_says_when_it_needs_permission(
    tmp_path: Path,
) -> None:
    assert run_page(tmp_path, PAGE + SCREEN, search="?shell=native") == {
        "offered": True,
        "needed": True,
    }


@needs_node
def test_linux_has_no_screen_reading_switch(tmp_path: Path) -> None:
    linux = run_page(tmp_path, PAGE + SCREEN, search="?skin=gnome")
    assert linux == {"offered": False, "needed": False}


def test_an_older_config_keeps_what_its_missing_settings_meant(tmp_path: Path) -> None:
    from talkies.config import load_config

    path = tmp_path / "config.toml"
    # Written before Automatic and learning from fixes: the system default, and no field reads
    # for someone who had turned context off.
    path.write_text("[audio]\nsample_rate = 16000\n\n[behavior]\ncontext_awareness = false\n")
    config = load_config(path)
    assert config.audio.microphone == "default"
    assert config.behavior.learn_from_edits is False
    path.write_text("[behavior]\ncontext_awareness = false\nlearn_from_edits = true\n")
    assert load_config(path).behavior.learn_from_edits is True  # a choice made is kept
    path.write_text("[behavior]\ncontext_awareness = true\n")
    assert load_config(path).behavior.learn_from_edits is True
    path.write_text('[audio]\nmicrophone = "auto"\n')
    assert load_config(path).audio.microphone == "auto"


@needs_node
def test_settings_show_a_change_made_elsewhere_when_opened_again(tmp_path: Path) -> None:
    # Changed by the menu bar, another window or the CLI while this window was open: opening
    # Settings again shows it as it is now, not as it was when the window first loaded.
    result = run_page(
        tmp_path,
        PAGE
        + """
await loadSettings();
go("settings");
await H.advance(0);
const before = chosen("meeting_detection");
settings = { ...settings, options: { ...settings.options, meeting_detection: "off" } };
go("home");
await H.advance(0);
go("settings");
await H.advance(0);
return { before, after: chosen("meeting_detection") };
""",
    )
    assert result == {"before": "notify", "after": "off"}


def test_where_a_suggestion_was_fixed_sits_on_its_own_line() -> None:
    # "write Priya" then "You fixed it in TextEdit" below it, not run together on one line.
    css = (Path(__file__).parents[1] / "src" / "talkies" / "web" / "app.css").read_text()
    assert ".learn-row .s { display: block;" in css
