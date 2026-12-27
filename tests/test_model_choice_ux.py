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
