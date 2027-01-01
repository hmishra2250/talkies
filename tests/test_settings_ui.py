"""Every setting in the window: the ones that were only in config.toml (meeting detection, how
long dictation audio is kept, the local notes model, how voices are told apart, the recorder,
the speech model's compute settings, ...) are changed from Settings, saved to config.toml, and
used at once, or from the next recording (never during one)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_service import FakeRecorder, FakeTranscriber, service
from test_web_app import NODE, run_page

from talkies import audio, dashboard, diarize, transcriber
from talkies import config as config_module
from talkies.config import (
    CHOICES,
    NUMBERS,
    SWITCHES,
    TEXTS,
    Config,
    load_config,
    option_values,
    section_of,
)


def _set(instance, key: str, value) -> dict:
    return instance.handle({"command": "set_option", "key": key, "value": value})


def _saved(key: str):
    return getattr(getattr(load_config(), section_of(key)), key)


def _everything_offered(monkeypatch) -> None:
    """A computer with every recorder, an NVIDIA GPU and so every compute type."""

    monkeypatch.setattr("talkies.daemon.recorder_choices", lambda: ["auto", "ffmpeg", "pyav"])
    monkeypatch.setattr("talkies.daemon.device_choices", lambda: ["auto", "cpu", "cuda"])
    monkeypatch.setattr(
        "talkies.daemon.compute_type_choices", lambda _config: list(CHOICES["compute_type"])
    )


def test_every_setting_with_a_value_is_offered_by_the_window() -> None:
    # config.py's own lists against what Settings draws (web/js OPTIONS and SWITCHES).
    script = dashboard.web_script()
    for key in (*CHOICES, *NUMBERS, *TEXTS):
        assert f"\n  {key}: [" in script, key
    for key in SWITCHES:
        assert f'["{key}", ' in script, key
    assert CHOICES["speaker_separation"] == diarize.METHODS
    assert set(CHOICES["recorder"]) == {"auto", *audio.RECORDERS}
    assert set(CHOICES["compute_type"]) == {
        *transcriber.CPU_COMPUTE_TYPES,
        *transcriber.CUDA_COMPUTE_TYPES,
    }


def test_every_setting_in_every_section_is_in_the_window() -> None:
    # Every field of every table config.toml has: nothing is left to edit by hand.
    offered = {*SWITCHES, *CHOICES, *NUMBERS, *TEXTS}
    # Changed from their own pickers or groups: talk key (Shortcuts), notes provider, the
    # language, speech model and microphone (Settings, Transcription), the model for meetings
    # (Settings, Meetings), and Settings' Calendar group (calendarGroup in web/js).
    elsewhere = {"hold_key", "notes_provider", "model", "language", "microphone"}
    # The offline-only copy is set by "Use this model" and cleared by a normal model selection.
    assert 'saveOption("reuse_model", value)' in dashboard.web_script()
    elsewhere |= {"meeting_model", "local_model"}
    # Whether Automatic may be Nano: a new install's file says so. The window has the speech
    # model picker, where a model chosen by name settles it.
    elsewhere.add("auto_nano")
    elsewhere |= {"calendar_names", "calendar_source", "calendar_ics", "meeting_brief"}
    elsewhere |= {"meeting_reminder"}
    # Settings' Cleanup level picker and AI editing's "Edit text with" (web/js), the window's
    # background (Settings, Window).
    elsewhere |= {"cleanup_level", "edit_provider", "background"}
    # Settings' Shadow cleanup picker; and where llama-server is, which only config.toml sets:
    # the window never chooses a program for the daemon to run.
    elsewhere |= {"shadow_provider", "shadow_llama_server"}
    # The Mac offset study failed its promotion checks. Only opt in from a study config.
    research_flag = "experimental_v3_log_offset"
    assert getattr(Config().transcription, research_flag) is False
    assert research_flag not in offered
    assert research_flag not in dashboard.web_script()
    elsewhere.add(research_flag)
    sections = {
        "audio": config_module.AudioConfig,
        "transcription": config_module.TranscriptionConfig,
        "behavior": config_module.BehaviorConfig,
        "window": config_module.WindowConfig,
    }
    for name, section in sections.items():
        fields = set(section.__annotations__)
        assert fields - offered - elsewhere == set(), name
        for key in fields & offered:
            assert section_of(key) == name, key  # saved where it is read from
    # The tables of entries, each with a page or group of its own: the Dictionary, Snippets,
    # Style by app, Rewrite by app, Transforms (their shortcuts with them) and Modes.
    tables = {"replacements", "snippets", "styles", "transforms", "named_transforms", "modes"}
    tables |= {"transform_keys", "dictionaries"}  # Named dictionaries use the Modes editor.
    # On the Dictionary page, both through one route (tests/test_web_project_names.py).
    tables |= {"project_folders", "project_words_off"}
    # Settings, Recordings from your phone (tests/test_recording_folders.py).
    tables |= {"recording_folders"}
    # What couldn't be read of config.toml, which is no part of it (settings_file.py).
    assert set(Config.__annotations__) - set(sections) - {"troubles"} == tables
    script = dashboard.web_script()
    for route in ("words", "snippets", "styles", "transforms", "named-transforms", "modes"):
        assert f'"/api/{route}"' in script, route


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("paste_where", "ask"),
        ("paste_where", "return"),
        ("look_over", "always"),
        ("look_over", "off"),
        ("app_aliases", "editor = Visual Studio Code, chat = Slack"),
        ("readable_terminals", True),
        ("fit_cursor", True),
        ("voice_routing", True),
        ("voice_routing_return", True),
        ("meeting_detection", "auto"),
        ("meeting_detection", "zoom_meet"),
        ("meeting_detection", "off"),
        ("meeting_detection", "calendar"),
        ("speaker_separation", "classic"),
        ("speaker_separation", "nemotron"),
        ("dictation_text", "whole"),
        ("dictation_audio_retention_days", 30),
        ("dictation_audio_retention_days", 0),
        ("dictation_text_retention_days", 7),
        ("left_retention_days", 90),
        ("left_retention_days", 0),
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
        ("pause_key", "b"),
        ("pause_key", ""),
        ("agent_key", "g"),
        ("agent_key", ""),
        ("talk_button", "back"),
        ("talk_button", "off"),
        ("correct_key", "super"),
        ("correct_key", "off"),
        ("restore_clipboard", False),
        ("keep_note_audio", False),
        ("keep_meeting_audio", False),
        ("live_transcription", False),
        ("spoken_commands", False),
        # Settings, Advanced: how it records, and how the speech model runs.
        ("recorder", "pyav"),
        ("recorder", "ffmpeg"),
        ("sample_rate", 48000),
        ("channels", 2),
        ("device", "cuda"),
        ("device", "cpu"),
        ("compute_type", "float32"),
        ("compute_type", "int8_float16"),
        ("cpu_threads", 6),
        ("cpu_threads", 0),
        ("beam_size", 5),
        ("vad_filter", False),
        ("offline", False),
        ("initial_prompt", "Glossary: Talkies, Kubernetes."),
        ("always_record", "Zoom, Google Meet"),
    ],
)
def test_a_setting_round_trips_through_config_toml(tmp_path: Path, monkeypatch, key, value) -> None:
    _everything_offered(monkeypatch)
    monkeypatch.setattr("talkies.daemon.make_transcriber", lambda *_a, **_k: FakeTranscriber())
    instance = service(tmp_path, monkeypatch)
    answer = _set(instance, key, value)
    assert {name: answer[name] for name in ("ok", "key", "value")} == {
        "ok": True,
        "key": key,
        "value": value,
    }
    assert answer.get("pending", False) is False  # nothing records: in use now
    assert _saved(key) == value  # in config.toml, for the next start
    if key in CHOICES:
        assert type(_saved(key)) is type(value)  # 48000, not 48000.0
    assert getattr(getattr(instance.config, section_of(key)), key) == value  # and in use now
    shown = dashboard._DashboardContext.from_target(instance).settings()
    assert (shown["switches"] if key in SWITCHES else shown["options"])[key] == value


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("meeting_detection", "always", "one of notify, calendar, auto, zoom_meet, off"),
        ("speaker_separation", "magic", "one of auto, nemotron, classic"),
        ("dictation_audio_retention_days", -1, "from 0 to 3650"),
        ("left_retention_days", -1, "from 0 to 3650"),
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
        ("pause_key", "!", "a letter or a digit"),
        ("pause_key", "v", "already pastes the last dictation"),
        ("pause_key", "k", "already opens the panel"),
        ("pause_key", "j", "already goes to a waiting agent"),
        ("agent_key", "!", "a letter or a digit"),
        ("agent_key", "p", "already pauses a recording"),
        ("agent_key", "c", "already copies the last dictation"),
        ("live_transcription", "yes", "true or false"),
        ("recorder", "sox", "one of auto, ffmpeg, pyav"),
        ("sample_rate", 12345, "one of 16000, 22050, 32000, 44100, 48000"),
        ("sample_rate", "48000", "one of 16000"),
        ("channels", True, "one of 1, 2"),
        ("channels", 6, "one of 1, 2"),
        ("device", "tpu", "one of auto, cpu, cuda"),
        ("compute_type", "int4", "one of auto, int8"),
        ("beam_size", 0, "from 1 to 10"),
        ("beam_size", 2.5, "whole number"),
        ("cpu_threads", 65, "from 0 to 64"),
        ("cpu_threads", -1, "from 0 to 64"),
        ("vad_filter", 1, "true or false"),
        ("offline", "no", "true or false"),
        ("initial_prompt", "Glossary:\nTalkies", "one line"),
        ("initial_prompt", "Glossary:\rTalkies", "one line"),
        ("beam_size", float("inf"), "from 1 to 10"),  # JSON 1e309
        ("cpu_threads", float("nan"), "from 0 to 64"),
        ("initial_prompt", "x" * 1001, "at most 1000"),
    ],
)
def test_a_value_out_of_range_is_refused_and_nothing_is_saved(
    tmp_path: Path, monkeypatch, key, value, error
) -> None:
    _everything_offered(monkeypatch)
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

        def set_talk_button(self, button):
            self.button = button

        def set_note_key(self, key):
            if key == "1":
                raise ValueError("1 is not a key Talkies can use for voice notes")
            self.note = key

    instance.hotkeys = Listener()
    assert _set(instance, "note_key", "M")["value"] == "m"
    assert instance.hotkeys.note == "m"
    assert _set(instance, "talk_button", "forward")["value"] == "forward"
    assert instance.hotkeys.button == "forward"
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
    notes_provider_model: "", talk_button: "off", note_key: "n" } };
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
H.routes["/api/retention"] = ({ body }) => {
  settings = { ...settings, options: { ...settings.options, [body.setting]: body.days } };
  return { ok: true, saved: true, deletes: 0 };
};
go("settings");
await H.advance(0);
const before = { heads: heads(), detection: chosen("meeting_detection"),
  retention: chosen("dictation_audio_retention_days"), idle: chosen("model_idle_timeout_seconds"),
  separation: chosen("speaker_separation"), url: page().includes('data-key="notes_model_url"') };
change("meeting_detection", "auto", false);
await H.advance(0);
const waiting = recordSheet.open && !H.sent("/api/options").length;
await confirmRecordConsent();
change("dictation_audio_retention_days", "90", true);
await H.advance(0);
return { before, waiting, sent: H.sent("/api/options").map((r) => r.body),
  days: H.sent("/api/retention").map((r) => r.body),
  detection: chosen("meeting_detection"), retention: chosen("dictation_audio_retention_days") };
""",
    )
    assert result["before"] == {
        "heads": [
            "General",
            "Speech",
            "While you speak",
            "Where your words go",
            "Cleanup",
            "How it is written",
            "Rewriting",
            "Keys",
            "Meetings",
            "Transcript",
            "Who is speaking",
            "Meeting notes",
            "Folders",
            "Connections",
            "Send to other tools",
            "Move from another app",
            "Privacy",
            "Recordings",
            "In History now",
            "Advanced",
            "Clipboard",
            "Speech model",
        ],
        "detection": "notify",
        "retention": "14",
        "idle": "1800",
        "separation": "auto",
        "url": True,
    }
    assert result["waiting"]
    assert result["sent"] == [
        {"key": "meeting_detection", "value": "auto"},
    ]
    # Its own request: one that would delete audio already saved is asked about first.
    assert result["days"] == [{"setting": "dictation_audio_retention_days", "days": 90}]
    assert result["detection"] == "auto" and result["retention"] == "90"


@needs_node
def test_a_mouse_button_that_talks_is_chosen_and_said(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await loadSettings();
S.hotkey = { binding: "Control_R", available: true, talk_button_reaches_apps: false };
go("settings");
await H.advance(0);
const before = { button: chosen("talk_button"), warned: page().includes("gets the click too") };
change("talk_button", "back", false);
await H.advance(0);
const sent = H.sent("/api/options").map((r) => r.body);
S.hotkey = { ...S.hotkey, talk_button_reaches_apps: true };  // Wayland
updatePage();
const warned = page().includes("gets the click too");
go("shortcuts");
await H.advance(0);
const keys = nodes.page.querySelector('[data-region="keys"]').innerHTML;
return { before, sent, warned, listed: keys.includes("The mouse’s back button does the same") };
""",
    )
    assert result == {
        "before": {"button": "off", "warned": False},
        "sent": [{"key": "talk_button", "value": "back"}],
        "warned": True,
        "listed": True,
    }


@needs_node
def test_recording_calendar_meetings_says_it_needs_the_calendar(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
settings.calendar = { names: false, source: "system", address: "", brief: false };
await loadSettings();
go("settings");
await H.advance(0);
const offered = select("meeting_detection").includes(
  '<option value="calendar">Record it if it’s in my calendar</option>');
const note = () => page().includes("Turn on “Names meetings from your calendar”");
const quiet = note();  // "Offer to record it" needs no calendar
change("meeting_detection", "calendar", false);
await H.advance(0);
await confirmRecordConsent();
const asked = note();
settings = { ...settings, calendar: { ...settings.calendar, names: true } };
S.calendar = { state: "ok", events: 2 };
await loadSettings();
updatePage();
const on = note();
S.calendar = { state: "denied", message: "Calendar access is off" };
updatePage();
return { offered, quiet, asked, on, unread: page().includes("can’t read your calendar now") };
""",
    )
    assert result == {"offered": True, "quiet": False, "asked": True, "on": False, "unread": True}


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


# --- Advanced: the recorder and the speech model's compute settings, applied live -------------


class Built(FakeTranscriber):
    """A transcriber as make_transcriber builds it, remembering the settings it was built with."""

    def __init__(self, config) -> None:
        self.config = config
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _built(tmp_path: Path, monkeypatch):
    _everything_offered(monkeypatch)
    builds: list = []

    def make(config, **_kwargs):
        builds.append(config)
        return Built(config)

    monkeypatch.setattr("talkies.daemon.make_transcriber", make)
    monkeypatch.setattr("talkies.daemon.resolve_model", lambda _config, **_: "small.en")
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Built(instance.config.transcription)
    instance._built_for = instance._speech_key()
    builds.clear()  # the one the service started with
    warmed: list[str] = []
    monkeypatch.setattr(instance, "warm_model_in_background", lambda: warmed.append("warm"))
    return instance, builds, warmed


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("compute_type", "float32"),
        ("device", "cuda"),
        ("cpu_threads", 4),
        ("beam_size", 5),
        ("vad_filter", False),
        ("offline", False),
        ("initial_prompt", "Glossary: Talkies."),
    ],
)
def test_a_compute_setting_reloads_the_speech_model_between_recordings(
    tmp_path: Path, monkeypatch, key, value
) -> None:
    instance, builds, warmed = _built(tmp_path, monkeypatch)
    old = instance.transcriber
    assert _set(instance, key, value)["pending"] is False
    assert instance.transcriber is not old and len(builds) == 1
    assert getattr(instance.transcriber.config, key) == value  # built with the new setting
    assert warmed == ["warm"]  # the old one was loaded: the new one loads now, not at dictation
    instance.switch_to_downloaded_model(now=0.0)
    assert old.closed  # its memory let go
    assert _set(instance, key, value)["ok"] is True  # the same again: nothing to load
    assert len(builds) == 1


def test_a_compute_setting_chosen_while_recording_waits_for_it_to_end(
    tmp_path: Path, monkeypatch
) -> None:
    instance, builds, _warmed = _built(tmp_path, monkeypatch)
    old = instance.transcriber
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"
    answer = _set(instance, "compute_type", "float32")
    assert answer["ok"] is True and answer["pending"] is True
    assert instance.transcriber is old and builds == []  # never swapped mid-recording
    assert load_config().transcription.compute_type == "float32"  # but saved already
    instance.handle({"command": "cancel"})
    instance.switch_to_downloaded_model(now=0.0)  # the service's loop, between recordings
    assert instance.transcriber is not old
    assert instance.transcriber.config.compute_type == "float32"


def test_the_window_says_a_change_waits_for_the_recording(tmp_path: Path, monkeypatch) -> None:
    instance, _builds, _warmed = _built(tmp_path, monkeypatch)
    context = dashboard._DashboardContext.from_target(instance)
    assert context.set_option("beam_size", 3)["pending"] is False
    instance.handle({"command": "start", "mode": "dictation"})
    assert context.set_option("beam_size", 5)["pending"] is True
    assert context.set_option("sample_rate", 48000)["pending"] is True
    assert context.set_option("paste", False)["pending"] is False  # used at once, as before


def test_cpu_only_compute_types_and_moving_off_the_gpu(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.transcriber.shutil.which", lambda _name: None)  # no NVIDIA
    assert transcriber.device_choices() == ["auto"]
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.make_transcriber", lambda c, **_: Built(c))
    assert instance.option_choices()["compute_type"] == ["auto", "int8", "float32"]
    refused = _set(instance, "compute_type", "float16")
    assert "float16 isn’t available on this computer" in refused["error"]
    assert "cuda isn’t available" in _set(instance, "device", "cuda")["error"]
    assert load_config().transcription.compute_type == "auto"
    # With a GPU: 16-bit on CUDA, then back to the CPU puts the compute type back to Automatic.
    monkeypatch.setattr("talkies.transcriber.shutil.which", lambda _name: "/usr/bin/nvidia-smi")
    assert transcriber.device_choices() == ["auto", "cpu", "cuda"]
    assert _set(instance, "device", "cuda")["ok"] is True
    assert _set(instance, "compute_type", "float16")["ok"] is True
    assert _set(instance, "device", "cpu")["ok"] is True
    assert instance.config.transcription.compute_type == "auto"
    assert load_config().transcription.compute_type == "auto"
    assert _set(instance, "device", "cuda")["ok"] is True
    assert _set(instance, "compute_type", "int8")["ok"] is True
    assert _set(instance, "device", "cpu")["ok"] is True
    assert instance.config.transcription.compute_type == "int8"  # int8 runs on both: kept


def test_the_recorders_offered_are_those_this_computer_has(monkeypatch) -> None:
    monkeypatch.setattr(audio, "_pyav_records", lambda kind: kind == "avfoundation")
    found = lambda _name: "/usr/bin/ffmpeg"  # noqa: E731
    none = lambda _name: None  # noqa: E731
    assert audio.recorder_choices(environ={}, which=found, macos=True) == [
        "auto",
        "ffmpeg",
        "pyav",
    ]
    # The packaged Mac app has no ffmpeg program; a Linux PyAV without PulseAudio can't record.
    assert audio.recorder_choices(environ={}, which=none, macos=True) == ["auto", "pyav"]
    assert audio.recorder_choices(environ={}, which=found, macos=False) == ["auto", "ffmpeg"]
    # TALKIES_RECORDER overrides the setting: Settings has nothing to choose.
    forced = {"TALKIES_RECORDER": "ffmpeg"}
    assert audio.recorder_choices(environ=forced, which=found, macos=True) == ["ffmpeg"]
    forced = {"TALKIES_RECORDER": "auto"}  # read before the setting too, as "auto"
    assert audio.recorder_choices(environ=forced, which=found, macos=True) == ["auto"]


def test_a_recorder_chosen_applies_at_the_next_recording_never_during_one(
    tmp_path: Path, monkeypatch
) -> None:
    _everything_offered(monkeypatch)
    made: list[str] = []

    def make(config):
        made.append(config.recorder)
        return FakeRecorder()

    monkeypatch.setattr("talkies.daemon.make_recorder", make)
    instance = service(tmp_path, monkeypatch)
    made.clear()  # the one the service started with
    first = instance.recorder
    instance.handle({"command": "start", "mode": "dictation"})
    assert _set(instance, "recorder", "pyav")["pending"] is True
    assert instance.recorder is first and made == []  # the recording keeps its recorder
    stopped = instance.handle({"command": "stop"})
    assert stopped["ok"] is True  # stopped by the recorder that started it
    assert instance.recorder is first  # nothing records: nothing to make yet
    instance.handle({"command": "start", "mode": "dictation"})
    assert made == ["pyav"] and instance.recorder is not first  # the next recording has it
    second = instance.recorder
    instance.handle({"command": "cancel"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.recorder is second and made == ["pyav"]  # made once, not each time
    instance.handle({"command": "cancel"})


def test_a_sample_rate_chosen_while_recording_leaves_that_recording_as_it_is(
    tmp_path: Path, monkeypatch
) -> None:
    _everything_offered(monkeypatch)
    instance = service(tmp_path, monkeypatch)
    read: list[tuple[int, int]] = []

    def level(_path, _seconds, *, sample_rate, channels):
        read.append((sample_rate, channels))
        return 1.0, 100.0

    monkeypatch.setattr("talkies.daemon.tail_level", level)
    instance.handle({"command": "start", "mode": "dictation"})
    active = instance.active
    assert _set(instance, "sample_rate", 48000)["pending"] is True
    assert _set(instance, "channels", 2)["pending"] is True
    instance.check_recording(now=active.started_at.timestamp() + 10)
    assert read == [(16000, 1)]  # the silence check reads it as it is recorded
    assert (instance.config.audio.sample_rate, instance.config.audio.channels) == (48000, 2)
    instance.handle({"command": "cancel"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert (instance.active.sample_rate, instance.active.channels) == (48000, 2)
    instance.handle({"command": "cancel"})
    assert _set(instance, "sample_rate", 44100.0)["value"] == 44100  # a whole number in the file
    assert type(load_config().audio.sample_rate) is int


def test_settings_lists_this_computers_choices(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.recorder_choices", lambda: ["auto", "pyav"])
    monkeypatch.setattr("talkies.daemon.device_choices", lambda: ["auto"])
    instance = service(tmp_path, monkeypatch)
    shown = dashboard._DashboardContext.from_target(instance).settings()
    assert shown["choices"]["recorder"] == ["auto", "pyav"]
    assert shown["choices"]["device"] == ["auto"]
    assert shown["options"]["sample_rate"] == 16000 and shown["options"]["beam_size"] == 1
    assert shown["switches"]["vad_filter"] is True and shown["switches"]["offline"] is True


ADVANCED = """
settings.switches = { ...settings.switches, vad_filter: true, offline: true };
settings.options = { ...settings.options, recorder: "auto", sample_rate: 16000, channels: 1,
  device: "auto", compute_type: "auto", cpu_threads: 0, beam_size: 1, initial_prompt: "" };
settings.choices = CHOICES;
await loadSettings();
go("settings");
await H.advance(0);
const options = (key) => [...select(key).matchAll(/<option value="([^"]*)"/g)].map((m) => m[1]);
const shown = (key) => page().includes(`data-key="${key}"`);
const before = { recorder: options("recorder"), device: shown("device"),
  compute: options("compute_type"), rate: options("sample_rate"), vad: shown("vad_filter"),
  offline: shown("offline"), prompt: shown("initial_prompt"), threads: shown("cpu_threads"),
  config: page().includes("config.toml"), restart: page().includes("talkies restart") };
change("sample_rate", "48000", true);
await H.advance(0);
return { before, sent: H.sent("/api/options").map((r) => r.body) };
"""


@needs_node
def test_settings_warns_of_the_ffmpeg_program_on_a_mac_only(tmp_path: Path) -> None:
    look = """
const row = (recorder) => optionRows({ recorder }, ["recorder"]).join("");
return { ffmpeg: row("ffmpeg"), auto: row("auto") };
"""
    warning = "the ffmpeg program loses about a tenth of what you say"
    mac = run_page(tmp_path, PAGE + look, search="?shell=native")
    assert warning in mac["ffmpeg"] and warning not in mac["auto"]
    linux = run_page(tmp_path, PAGE + look, search="?skin=gnome")
    assert warning not in linux["ffmpeg"] and "keeps every sample" not in linux["auto"]


@needs_node
def test_settings_says_how_to_get_the_ffmpeg_program_that_is_chosen_and_gone(
    tmp_path: Path,
) -> None:
    look = """
const row = (recorder, here) => optionRows({ recorder }, ["recorder"], { recorder: here }).join("");
return { gone: row("ffmpeg", ["auto", "pyav"]), here: row("ffmpeg", ["auto", "ffmpeg", "pyav"]),
  auto: row("auto", ["auto", "pyav"]) };
"""
    for search, command in (
        ("?shell=native", "brew install ffmpeg"),
        ("?skin=gnome", "sudo apt install ffmpeg"),
    ):
        shown = run_page(tmp_path, PAGE + look, search=search)
        assert command in shown["gone"] and "nothing can be recorded" in shown["gone"]
        assert command not in shown["here"] + shown["auto"]


@needs_node
def test_advanced_on_a_mac_shows_what_a_mac_can_change(tmp_path: Path) -> None:
    mac = run_page(
        tmp_path,
        PAGE.replace(
            "let settings",
            "const CHOICES = { recorder: ['auto', 'pyav'], "
            "device: ['auto'], compute_type: ['auto', 'int8', 'float32'] };\nlet settings",
        )
        + ADVANCED,
        search="?shell=native",
    )
    assert mac["before"] == {
        "recorder": ["auto", "pyav"],
        "device": False,  # Whisper runs on the CPU on a Mac, Parakeet on the GPU with MLX
        "compute": ["auto", "int8", "float32"],
        "rate": ["16000", "22050", "32000", "44100", "48000"],
        "vad": True,
        "offline": True,
        "prompt": True,
        "threads": True,
        "config": False,  # nothing to edit by hand
        "restart": False,
    }
    assert mac["sent"] == [{"key": "sample_rate", "value": 48000}]


@needs_node
def test_advanced_on_linux_with_an_nvidia_gpu_offers_cuda(tmp_path: Path) -> None:
    linux = run_page(
        tmp_path,
        PAGE.replace(
            "let settings",
            "const CHOICES = { recorder: ['auto', 'ffmpeg'], "
            "device: ['auto', 'cpu', 'cuda'], compute_type: ['auto', 'int8', 'int8_float16', "
            "'float16', 'float32'] };\nlet settings",
        )
        + ADVANCED,
        search="?skin=gnome",
    )
    assert linux["before"]["recorder"] == ["auto", "ffmpeg"]
    assert linux["before"]["device"] is True
    assert linux["before"]["compute"] == ["auto", "int8", "int8_float16", "float16", "float32"]


@needs_node
def test_a_change_saved_during_a_recording_says_when_it_applies(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE.replace("let settings", "const CHOICES = {};\nlet settings")
        + """
settings.options = { ...settings.options, sample_rate: 16000 };
H.routes["/api/options"] = ({ body }) => {
  settings = { ...settings, options: { ...settings.options, [body.key]: body.value } };
  return { ok: true, settings: { ...settings, pending: true } };
};
await loadSettings();
go("settings");
await H.advance(0);
change("sample_rate", "44100", true);
await H.advance(0);
return { toast: nodes.toast.textContent };
""",
    )
    assert result == {"toast": "Saved. It applies once this recording ends"}


def test_two_changes_in_a_row_leave_the_newest_model_loaded(tmp_path: Path, monkeypatch) -> None:
    # Seen live: a second change while the first one's model loaded left the newest cold.
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "model_ready", lambda: True)

    class Cold(FakeTranscriber):
        def __init__(self, then=None) -> None:
            self.loaded, self.then = False, then

        def load(self) -> None:
            if self.then is not None:
                instance.transcriber = self.then  # Settings rebuilt it meanwhile
            self.loaded = True

    newest = Cold()
    instance.transcriber = Cold(then=newest)
    instance.warm_model()
    assert newest.loaded is True


def test_a_refused_setting_is_not_reported_as_a_fault(tmp_path: Path, monkeypatch) -> None:
    notified: list = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.notify", lambda *args, **_: notified.append(args))
    assert _set(instance, "beam_size", 99)["ok"] is False
    assert notified == []  # the window says why; no "Something went wrong"


def test_a_change_waiting_for_a_recording_is_applied_only_between_requests(
    tmp_path: Path, monkeypatch
) -> None:
    # The service's loop applies it under the operation lock, as start() takes it: a recording
    # can't start with the old model while the new one is being built.
    instance, builds, _warmed = _built(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    _set(instance, "beam_size", 4)
    instance.handle({"command": "cancel"})
    with instance._operation_lock:  # a start (or any request) under way
        instance.switch_to_downloaded_model(now=0.0)
        assert builds == [] and instance._speech_pending is True
    instance.switch_to_downloaded_model(now=0.0)
    assert len(builds) == 1 and instance.transcriber.config.beam_size == 4


def test_a_warm_up_asked_for_while_one_runs_loads_the_newest_after_it(
    tmp_path: Path, monkeypatch
) -> None:
    import threading

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    started, release = threading.Event(), threading.Event()

    class Cold(FakeTranscriber):
        def __init__(self, block=False, fail=False) -> None:
            self.loaded, self.block, self.fail = False, block, fail

        def load(self) -> None:
            if self.block:
                started.set()
                release.wait(5)
            if self.fail:
                raise RuntimeError("superseded and broken")
            self.loaded = True

    instance.transcriber = Cold(block=True, fail=True)
    instance.warm_model_in_background()
    assert started.wait(5)
    newest = Cold()
    instance.transcriber = newest  # Settings rebuilt it while the old one loads
    instance.warm_model_in_background()
    release.set()
    for _ in range(100):
        if instance._warming_thread is None:
            break
        threading.Event().wait(0.02)
    assert newest.loaded is True  # the old one's failure didn't stop the new one loading


def test_a_failed_gpu_moves_16_bit_whisper_to_a_compute_type_the_cpu_has() -> None:
    from talkies.config import TranscriptionConfig

    moved = transcriber.on_cpu(TranscriptionConfig(device="cuda", compute_type="float16"))
    assert (moved.device, moved.compute_type) == ("cpu", "auto")
    kept = transcriber.on_cpu(TranscriptionConfig(device="cuda", compute_type="float32"))
    assert (kept.device, kept.compute_type) == ("cpu", "float32")


@needs_node
def test_a_choice_this_computer_lacks_still_shows_so_it_can_be_changed(tmp_path: Path) -> None:
    # A config from a computer with an NVIDIA GPU, on one without: the row stays, saying so.
    result = run_page(
        tmp_path,
        PAGE.replace(
            "let settings",
            "const CHOICES = { device: ['auto'], compute_type: ['auto', 'int8', 'float32'] };"
            "\nlet settings",
        )
        + """
settings.options = { ...settings.options, device: "cuda", compute_type: "auto" };
settings.choices = CHOICES;
await loadSettings();
go("settings");
await H.advance(0);
return { device: select("device").includes(">NVIDIA graphics card (CUDA) (not on this computer)<"),
  auto: select("device").includes('<option value="auto">Automatic<') };
""",
        search="?skin=gnome",
    )
    assert result == {"device": True, "auto": True}


def test_deleting_dictations_after_a_week_says_how_many_and_waits(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
let days = 0, asked = [];
const retention = () => ({ preset: "everything", days: 30, words: days, voices: true,
  audio: { dictation: 0, note: 0, meeting: 0 } });
H.routes["/api/settings"] = () => ({ ok: true, settings: { retention: retention(),
  switches: { keep_dictation_audio: true }, options: { dictation_text_retention_days: days } } });
H.routes["/api/retention"] = ({ body }) => {
  asked.push(body);
  const saved = !body.days || Boolean(body.confirmed);
  if (saved) days = body.days;
  return { ok: true, saved, deletes: 0, deletes_words: body.days ? 12 : 0 };
};
await loadSettings();
go("settings");
await H.advance(0);
const page = () => nodes.page.innerHTML;
const ask = () => page().match(/<div class="keep-ask"[^>]*><p><b>([^<]*)/)?.[1] || "";
const KEY = "dictation_text_retention_days";
const choose = async (value) => {
  onChange({ target: { dataset: { input: "option", key: KEY }, value } });
  await H.advance(0);
};
const press = (action) => {
  const button = { dataset: { action } };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
};
const out = {};
await choose("7");
out.asks = [ask(), days];
await press("keep-cancel");
out.kept = [ask(), days];
await choose("7");
await press("keep-confirm");
await H.advance(0);
out.gone = [ask(), days, keepSentence().slice(0, 57)];
out.asked = asked.length;
return out;
""",
    )
    assert result == {
        "asks": ["This deletes 12 dictations now, words and all.", 0],
        "kept": ["", 0],
        "gone": [
            "",
            7,
            "The words of a dictation stay on this Mac for 1 week, and",
        ],
        "asked": 3,
    }
