"""Speech settings keep the chosen download and the model in use understandable."""

from pathlib import Path

import pytest
from test_web_app import NODE, SPEECH, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

FALLBACK = """
speech = { ...speech, in_use: "parakeet-tdt-0.6b-v2" };
let service = { state: "idle", model_ready: true, model_loaded: true,
  model: "parakeet-tdt-0.6b-v2", model_needed: "parakeet-tdt-0.6b-v3",
  model_upgrade: "parakeet-tdt-0.6b-v3", model_size: 2508532829 };
H.routes["/api/health"] = () => ({ ok: true, service });
"""


def test_settings_offers_the_missing_preferred_model_without_reselecting_it(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + """
await loadHealth();
go("settings");
await H.advance(0);
const offered = page().includes('data-action="model-download">Download<');
const active = page().includes("Currently using Parakeet v2");
const size = page().includes("2.5 GB");
await click({ action: "model-download" });
await H.advance(0);
return { offered, active, size,
  downloads: H.sent("/api/model/download").map((r) => r.body),
  changes: H.sent("/api/options").length };
""",
    )
    assert result == {
        "offered": True,
        "active": True,
        "size": True,
        "downloads": [{}],
        "changes": 0,
    }


def test_settings_keeps_a_failed_preferred_download_visible_while_dictation_works(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + """
service = { ...service, model_download_for: "dictation",
  model_download: { state: "failed", model: "parakeet-tdt-0.6b-v3", error: "Not enough room" } };
await loadHealth();
go("settings");
await H.advance(0);
const failed = page().includes("Couldn’t download Parakeet v3");
const cause = page().includes("Not enough room");
const retry = page().includes('data-action="model-download">Try again<');
await click({ action: "model-download" });
await H.advance(0);
return { failed, cause, retry, downloads: H.sent("/api/model/download").length };
""",
    )
    assert result == {"failed": True, "cause": True, "retry": True, "downloads": 1}


@pytest.mark.parametrize("old_target", ["dictation", "meetings"])
@pytest.mark.parametrize("ready", [True, False])
def test_a_previous_failed_download_is_not_reported_as_the_current_choice(
    tmp_path: Path, old_target: str, ready: bool
):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + f'service.model_download_for = "{old_target}";'
        + f"service.model_ready = {str(ready).lower()};"
        + """
service.model_download = { state: "failed", model: "whisper:large-v3-turbo", error: "Old failure" };
await loadHealth();
go("settings");
await H.advance(0);
return { old: page().includes("Old failure"),
  offered: page().includes('data-action="model-download">Download<') };
""",
    )
    assert result == {"old": False, "offered": True}


def test_a_pending_model_choice_does_not_get_a_second_download_prompt(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + """
await loadHealth();
go("settings");
await H.advance(0);
pick("speech-model", "parakeet-tdt-0.6b-v3");
await H.advance(0);
return { confirm: page().includes('data-action="speech-confirm"'),
  extra: page().includes('data-action="model-download">Download<') };
""",
    )
    assert result == {"confirm": True, "extra": False}


def test_the_chosen_model_can_be_downloaded_before_the_first_dictation(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + """
service = { ...service, model_ready: false, model_loaded: false, model_upgrade: null };
await loadHealth();
go("settings");
await H.advance(0);
return { offered: page().includes('data-action="model-download">Download<'),
  current: page().includes("Currently using") };
""",
    )
    assert result == {"offered": True, "current": False}


@pytest.mark.parametrize("target", ["dictation", "meetings"])
def test_a_running_download_does_not_get_a_second_download_button(tmp_path: Path, target: str):
    result = run_page(
        tmp_path,
        SPEECH
        + FALLBACK
        + f'service.model_download_for = "{target}";'
        + """
service.model_download = { state: "downloading", model: "parakeet-tdt-0.6b-v3", percent: 40 };
await loadHealth();
go("settings");
await H.advance(0);
return { duplicate: page().includes('data-action="model-download">Download<') };
""",
    )
    assert result == {"duplicate": False}


@pytest.mark.parametrize("had_choices", [False, True])
def test_temporary_speech_settings_failures_offer_retry_and_preserve_known_choices(
    tmp_path: Path, had_choices: bool
):
    result = run_page(
        tmp_path,
        SPEECH
        + ("await loadSpeech();" if had_choices else "")
        + """
H.routes["/api/speech"] = () => ({ ok: false, error: "Could not list microphones" });
go("settings");
await H.advance(0);
const failed = page().includes("Couldn’t load speech settings");
const reason = page().includes("Could not list microphones");
const kept = options("speech-model").length;
H.routes["/api/speech"] = () => speech;
await click({ action: "speech-retry" });
await H.advance(0);
return { failed, reason, kept, restored: options("speech-model").length,
  cleared: !page().includes("Couldn’t load speech settings"),
  changed: H.sent("/api/options").length };
""",
    )
    assert result == {
        "failed": True,
        "reason": True,
        "kept": 3 if had_choices else 0,
        "restored": 3,
        "cleared": True,
        "changed": 0,
    }


def test_a_speech_settings_request_that_never_finishes_is_retryable(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + """
H.routes["/api/speech"] = () => new Promise(() => {});
go("settings");
await H.advance(8100);
return { failed: page().includes("Couldn’t load speech settings"),
  retry: page().includes('data-action="speech-retry"'),
  cause: page().includes("Talkies isn’t answering") };
""",
    )
    assert result == {"failed": True, "retry": True, "cause": True}


def test_a_service_without_speech_pickers_keeps_the_existing_text_fallback(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + """
H.statuses["/api/speech"] = 404;
H.routes["/api/speech"] = () => ({ ok: false, error: "Not found" });
go("settings");
await H.advance(0);
return { retry: page().includes('data-action="speech-retry"'),
  model: page().includes("<b>Speech model</b>"), pickers: options("speech-model").length };
""",
    )
    assert result == {"retry": False, "model": True, "pickers": 0}


COHERE = """
speech.models.push(
  { value: "cohere-transcribe-2.0-nano-4bit", label: "Cohere Nano 4-bit",
    description: "Small download and fast short dictation", experimental: true,
    speaks: true, downloaded: false, size: 907e6, weights_size: 367e6, runtime_size: 540e6 },
  { value: "cohere-transcribe-2.0-4bit", label: "Cohere Large 4-bit",
    description: "Lower transcription errors in our tests, more memory and storage",
    experimental: true, speaks: true, downloaded: false, size: 2164e6,
    weights_size: 1624e6, runtime_size: 540e6 }
);
"""

NATIVE_NANO = """
speech.models.push({ value: "cohere-transcribe-2.0-nano-gguf",
  label: "Cohere Nano · native 4-bit",
  description: "Experimental English dictation only. Local Metal/CPU runtime. "
    + "No vocabulary hints or word timing. Meetings and voice notes use Parakeet v3.",
  experimental: true, speaks: true, downloaded: false,
  size: 337728224, weights_size: 334728224, runtime_size: 3000000 });
"""


@pytest.mark.parametrize("runtime_size", [3000000, 23000000])
def test_native_nano_explains_its_separate_download_before_saving(
    tmp_path: Path, runtime_size: int
):
    result = run_page(
        tmp_path,
        SPEECH
        + NATIVE_NANO
        + f"speech.models.at(-1).runtime_size = {runtime_size};"
        + """
go("settings");
await H.advance(0);
pick("speech-model", "cohere-transcribe-2.0-nano-gguf");
const preview = page();
const before = { changes: H.sent("/api/options").length,
  downloads: H.sent("/api/model/download").length, chosen: speech.model };
await click({ action: "speech-cancel" });
const cancelled = { chosen: speech.model,
  confirming: page().includes('data-action="speech-confirm"') };
pick("speech-model", "cohere-transcribe-2.0-nano-gguf");
await click({ action: "speech-confirm" });
return { preview, before, cancelled,
  changes: H.sent("/api/options").map(r => r.body),
  downloads: H.sent("/api/model/download").length };
""",
    )
    assert (
        f"335 MB model files + about {runtime_size // 1000000} MB for the native runtime"
        in result["preview"]
    )
    assert "Local Metal/CPU runtime" in result["preview"]
    assert "Experimental English dictation" in result["preview"]
    assert "Meetings and voice notes use Parakeet v3" in result["preview"]
    assert "No vocabulary hints or word timing" in result["preview"]
    assert "shared Cohere runtime" not in result["preview"]
    assert result["before"] == {"changes": 0, "downloads": 0, "chosen": "auto"}
    assert result["cancelled"] == {"chosen": "auto", "confirming": False}
    assert result["changes"] == [{"key": "model", "value": "cohere-transcribe-2.0-nano-gguf"}]
    assert result["downloads"] == 1


def test_downloaded_native_nano_keeps_its_limits_and_active_fallback_visible(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + NATIVE_NANO
        + """
speech.model = "cohere-transcribe-2.0-nano-gguf";
speech.models.at(-1).downloaded = true;
H.routes["/api/health"] = () => ({ ok: true, service: {
  state: "idle", model: "parakeet-tdt-0.6b-v3", model_ready: true, model_loaded: true } });
await loadHealth();
go("settings");
await H.advance(0);
return { scope: page().includes("Experimental English dictation"),
  limits: page().includes("No vocabulary hints or word timing"),
  active: page().includes("Currently using Parakeet v3"),
  download: page().includes("for the native runtime"),
  confirmation: page().includes('data-action="speech-confirm"') };
""",
    )
    assert result == {
        "scope": True,
        "limits": True,
        "active": True,
        "download": False,
        "confirmation": False,
    }


def test_native_nano_is_an_optional_list_choice_without_a_suggestion(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + NATIVE_NANO
        + """
go("settings");
await H.advance(0);
const listed = options("speech-model").find(option => option[0].endsWith("-gguf"));
const suggested = speechModelSuggestions(speech) + speechModelSuggestions(speech, true);
speech.language = "de";
speech.models.at(-1).speaks = false;
await loadSpeech();
return { listed, suggested,
  unsupported: options("speech-model").find(option => option[0].endsWith("-gguf")),
  changes: H.sent("/api/options").length, downloads: H.sent("/api/model/download").length };
""",
    )
    assert result == {
        "listed": [
            "cohere-transcribe-2.0-nano-gguf",
            "Cohere Nano · native 4-bit (not downloaded, 338 MB)",
            False,
            False,
        ],
        "suggested": "",
        "unsupported": [
            "cohere-transcribe-2.0-nano-gguf",
            "Cohere Nano · native 4-bit (not for German)",
            False,
            True,
        ],
        "changes": 0,
        "downloads": 0,
    }


@pytest.mark.parametrize("state", ["downloading", "loading", "failed"])
def test_native_nano_progress_and_retry_use_its_readable_name(tmp_path: Path, state: str):
    result = run_page(
        tmp_path,
        SPEECH
        + NATIVE_NANO
        + f'const state = "{state}";'
        + """
speech.model = "cohere-transcribe-2.0-nano-gguf";
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle", model_ready: false,
  model_needed: speech.model, model_download_for: "dictation",
  model_download: { state, model: speech.model, error: "Runtime download interrupted",
    done: 1000000, total: 3000000, percent: 33 } } });
await loadHealth();
go("settings");
await H.advance(0);
const before = page();
if (state === "failed") await click({ action: "model-download" });
const verb = { failed: "Couldn’t download", loading: "Loading", downloading: "Downloading" }[state];
return { readable: before.includes(`${verb} Cohere Nano · native 4-bit`),
  error: before.includes("Runtime download interrupted"),
  retry: before.includes('data-action="model-download">Try again<'),
  downloads: H.sent("/api/model/download").length };
""",
    )
    assert result == {
        "readable": True,
        "error": state == "failed",
        "retry": state == "failed",
        "downloads": int(state == "failed"),
    }


@pytest.mark.parametrize("where", ["settings", "setup"])
@pytest.mark.parametrize(
    ("model", "description", "weights"),
    [
        ("cohere-transcribe-2.0-nano-4bit", "Small download and fast short dictation", "367 MB"),
        (
            "cohere-transcribe-2.0-4bit",
            "Lower transcription errors in our tests, more memory and storage",
            "1.6 GB",
        ),
    ],
)
def test_cohere_choice_explains_scope_and_runtime_before_explicit_download(
    tmp_path: Path, where: str, model: str, description: str, weights: str
):
    from test_web_setup import SETUP

    if where == "settings":
        fixture = (
            SPEECH
            + COHERE
            + """
let service = { state: "idle", model_ready: true, model: "parakeet-tdt-0.6b-v3" };
H.routes["/api/health"] = () => ({ ok: true, service });
await loadHealth();
go("settings");
await H.advance(0);
const panel = () => page();
"""
        )
    else:
        fixture = (
            SETUP
            + SPEECH.split("const click =")[0]
            + COHERE
            + """
setup.state = "started";
await open();
await step("model");
const panel = () => part("step-main");
"""
        )
    result = run_page(
        tmp_path,
        fixture
        + f'await click({{ action: "speech-preview", model: "{model}" }});'
        + """
await H.advance(0);
const preview = panel();
const before = { changes: H.sent("/api/options").length,
  downloads: H.sent("/api/model/download").length, chosen: speech.model };
await click({ action: "speech-cancel" });
const cancelled = { chosen: speech.model,
  confirming: panel().includes('data-action="speech-confirm"') };
"""
        + f'chooseSpeech("model", "{model}");'
        + """
await click({ action: "speech-confirm" });
return { preview, before, cancelled,
  changes: H.sent("/api/options").map(r => r.body),
  downloads: H.sent("/api/model/download").length };
""",
    )
    assert description in result["preview"]
    assert (
        f"{weights} model files + about 540 MB for the shared Cohere runtime" in result["preview"]
    )
    assert "Experimental English dictation" in result["preview"]
    assert "Meetings and voice notes use their own model" in result["preview"]
    assert "Currently using Parakeet v3" in result["preview"]
    assert result["before"] == {"changes": 0, "downloads": 0, "chosen": "auto"}
    assert result["cancelled"] == {"chosen": "auto", "confirming": False}
    assert result["changes"] == [{"key": "model", "value": model}]
    assert result["downloads"] == 1


def test_cohere_cached_selection_shows_its_limits_and_actual_fallback(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
speech.model = "cohere-transcribe-2.0-nano-4bit";
speech.models = speech.models.map(choice => ({ ...choice, downloaded: true }));
H.routes["/api/health"] = () => ({ ok: true, service: {
  state: "idle", model: "parakeet-tdt-0.6b-v3", model_ready: true, model_loaded: true } });
await loadHealth();
go("settings");
await H.advance(0);
return { scope: page().includes("Experimental English dictation"),
  active: page().includes("Currently using Parakeet v3"),
  runtime: page().includes("shared Cohere runtime"),
  confirm: page().includes('data-action="speech-confirm"') };
""",
    )
    assert result == {"scope": True, "active": True, "runtime": False, "confirm": False}


def test_cohere_download_labels_and_shared_installed_runtime_are_unambiguous(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
speech.models = speech.models.map(choice => ({ ...choice, runtime_size: 0 }));
go("settings");
await H.advance(0);
pick("speech-model", "cohere-transcribe-2.0-4bit");
return { labels: [modelName("cohere-transcribe-2.0-nano-4bit"),
  modelName("cohere-transcribe-2.0-4bit"), modelName("cohere-transcribe-2.0-nano")],
  weights: page().includes("1.6 GB model files"),
  runtime: page().includes("shared Cohere runtime") };
""",
    )
    assert result == {
        "labels": ["Cohere Nano 4-bit", "Cohere Large 4-bit", "Cohere Nano"],
        "weights": True,
        "runtime": False,
    }


def test_cohere_suggestions_are_visible_without_opening_picker_and_respect_language(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
go("settings");
await H.advance(0);
const shown = page().includes('data-action="speech-preview"');
speech.models = speech.models.map(choice =>
  choice.experimental ? { ...choice, speaks: false } : choice);
await loadSpeech();
return { shown, after: page().includes('data-action="speech-preview"'),
  disabled: options("speech-model").filter(o => o[0].startsWith("cohere-")).every(o => o[3]),
  changes: H.sent("/api/options").length };
""",
    )
    assert result == {"shown": True, "after": False, "disabled": True, "changes": 0}


def test_cached_cohere_is_offered_once_through_the_existing_local_model_action(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
speech.cached_models = [{ value: "cohere-transcribe-2.0-nano-4bit",
  label: "Cohere Nano 4-bit", bytes: 367e6 }];
speech.models = speech.models.map(choice => choice.value === "cohere-transcribe-2.0-nano-4bit"
  ? { ...choice, downloaded: true } : choice);
go("settings");
await H.advance(0);
const cached = page();
await click({ action: "speech-reuse", model: "cohere-transcribe-2.0-nano-4bit" });
await H.advance(0);
return { duplicate: cached.includes('aria-label="Choose Cohere Nano 4-bit"'),
  cached: cached.includes('data-action="speech-reuse"'),
  alternative: cached.includes('aria-label="Choose Cohere Large 4-bit"'),
  downloads: H.sent("/api/model/download").length };
""",
    )
    assert result == {"duplicate": False, "cached": True, "alternative": True, "downloads": 0}


@pytest.mark.parametrize("model", ["cohere-transcribe-2.0-nano-4bit", "cohere-transcribe-2.0-4bit"])
def test_cohere_default_meeting_choice_names_its_separate_engine_and_recovers_missing_model(
    tmp_path: Path, model: str
):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + f'speech.model = speech.in_use = "{model}";'
        + """
speech.meeting_model = "";
speech.meeting_models = [
  { value: "", label: "Parakeet v3",
    description: "Parakeet v3 handles meetings and voice notes by default",
    downloaded: true, speaks: true, runs: true },
  { value: "parakeet-tdt-0.6b-v3", label: "Parakeet v3",
    description: "25 European languages", downloaded: false, speaks: true, size: 2500e6 },
];
go("settings");
await H.advance(0);
const ready = { selected: options("meeting-model").find(o => o[2])[1],
  independent: page().includes("Parakeet v3 handles meetings and voice notes by default"),
  wrong: page().includes("Voice notes use the dictation model") };
speech.meeting_needed = "parakeet-tdt-0.6b-v3";
speech.meeting_notice = "Parakeet v3 isn’t downloaded. Meetings can use Whisper small.en";
await loadSpeech();
const missing = { offered: page().includes('data-action="meeting-model-download">Download<'),
  wrong: /so meetings use Cohere/.test(page()),
  notice: page().includes(speech.meeting_notice) };
await click({ action: "meeting-model-download" });
return { ready, missing, downloads: H.sent("/api/model/download").map(r => r.body) };
""",
    )
    assert result == {
        "ready": {"selected": "Parakeet v3", "independent": True, "wrong": False},
        "missing": {"offered": True, "wrong": False, "notice": True},
        "downloads": [{"for": "meetings"}],
    }


def test_both_cached_cohere_choices_remain_marked_experimental(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
speech.cached_models = speech.models.filter(c => c.experimental)
  .map(c => ({ value: c.value, label: c.label, bytes: c.weights_size }));
speech.models = speech.models.map(c => ({ ...c, downloaded: true }));
go("settings");
await H.advance(0);
const cards = cachedModelChoices(speech);
return { experimental: (cards.match(/Experimental English dictation/g) || []).length,
  downloads: H.sent("/api/model/download").length,
  duplicate: page().includes('data-action="speech-preview"') };
""",
    )
    assert result == {"experimental": 2, "downloads": 0, "duplicate": False}


def test_missing_runtime_installer_is_explained_before_confirmation_and_escaped(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
const choice = speech.models.find(c => c.value === "cohere-transcribe-2.0-nano-4bit");
choice.runtime_note = "Install uv from docs.astral.sh/uv before downloading <model>";
go("settings");
await H.advance(0);
pick("speech-model", choice.value);
const before = page();
choice.runtime_size = 0;
updatePage();
return { explained:
  before.includes("Install uv from docs.astral.sh/uv before downloading &lt;model&gt;"),
  raw: before.includes("downloading <model>"),
  noLongerNeeded: !page().includes("Install uv"),
  downloads: H.sent("/api/model/download").length };
""",
    )
    assert result == {"explained": True, "raw": False, "noLongerNeeded": True, "downloads": 0}


def test_failed_cached_meeting_model_offers_retry_without_claiming_a_download(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
speech.model = speech.in_use = "cohere-transcribe-2.0-nano-4bit";
speech.meeting_model = "";
speech.meeting_needed = "parakeet-tdt-0.6b-v3";
speech.meeting_notice = "Parakeet v3 could not load. Meetings can use Whisper small.en";
speech.meeting_load_failed = true;
speech.meeting_models = [
  { value: "", label: "Parakeet v3 (default)", description: "For meetings and voice notes",
    downloaded: true, speaks: true },
  { value: "parakeet-tdt-0.6b-v3", label: "Parakeet v3", downloaded: true, speaks: true },
];
go("settings");
await H.advance(0);
const before = page();
await click({ action: "meeting-model-download" });
return { retry: before.includes('data-action="meeting-model-download">Try again<'),
  next: before.includes("Retry when you start the next recording. No download needed."),
  wrong: before.includes("so meetings use Cohere"),
  requests: H.sent("/api/model/download").map(r => r.body) };
""",
    )
    assert result == {
        "retry": True,
        "next": True,
        "wrong": False,
        "requests": [{"for": "meetings"}],
    }


def test_changing_to_default_meetings_with_cohere_names_parakeet_in_confirmation(tmp_path: Path):
    result = run_page(
        tmp_path,
        SPEECH
        + COHERE
        + """
S.speech = { ...speech, model: "cohere-transcribe-2.0-nano-4bit", meeting_model: "",
  meeting_models: [{ value: "", label: "Parakeet v3 (default)" }] };
const cohere = modelsChanged({ model: S.speech.model, meeting_model: "whisper:small.en" });
S.speech.model = "whisper:small.en";
const other = modelsChanged({ model: S.speech.model, meeting_model: "whisper:small" });
return { cohere, other };
""",
    )
    assert result == {
        "cohere": "Meetings now use Parakeet v3 (default)",
        "other": "Meetings now use the same model as dictation",
    }
