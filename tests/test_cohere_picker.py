"""The Mac experiments are discoverable before installation and never selected silently."""

from __future__ import annotations

import hashlib

import pytest
from test_pickers import _service, _set

from talkies import cli, nano, parakeet, qwen, speech_model, transcriber
from talkies.config import TranscriptionConfig, load_config

FOUR_BIT = (nano.NANO_4BIT, nano.LARGE_4BIT)


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(speech_model, "on_disk", lambda name: False)
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: False)
    monkeypatch.setattr(nano, "weights_here", lambda model: False)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)


def test_first_launch_shows_each_download_with_shared_runtime_once(mac, monkeypatch):
    monkeypatch.setattr(qwen, "find_uv", lambda: None)
    config = TranscriptionConfig(language="en")
    models = {c["value"]: c for c in speech_model.model_choices(config)}
    assert nano.MODEL not in models  # full-size development option stays opt-in
    for name in FOUR_BIT:
        choice = models[name]
        assert choice["experimental"] and choice["speaks"] and not choice["downloaded"]
        assert choice["label"] == nano.label(name)
        assert choice["weights_size"] == nano.weights_bytes(name)
        assert choice["runtime_size"] == nano.RUNTIME_BYTES
        assert "Install uv" in choice["runtime_note"]
        assert choice["size"] == nano.weights_bytes(name) + nano.RUNTIME_BYTES
        assert speech_model.source(name) == (nano.repo(name), nano.FILES)
        assert speech_model.revision(nano.repo(name)) == nano.revision(name)
        assert name not in transcriber.candidates(config)
    meeting = speech_model.meeting_model_choices(TranscriptionConfig(model=nano.NANO_4BIT))[0]
    assert "Parakeet v3" in meeting["label"]
    assert not meeting["downloaded"] and meeting["size"]
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    models = {c["value"]: c for c in speech_model.model_choices(config)}
    for name in FOUR_BIT:
        assert models[name]["size"] == nano.weights_bytes(name)
        assert models[name]["runtime_size"] == 0
        assert "runtime_note" not in models[name]


@pytest.mark.parametrize("name", FOUR_BIT)
def test_service_selects_and_remembers_explicit_english_dictation_only(
    tmp_path, monkeypatch, mac, name
):
    instance, _warmed = _service(tmp_path, monkeypatch, parakeet.DEFAULT, name)
    assert _set(instance, "model", name)["ok"]
    assert load_config().transcription.model == name
    response = instance.handle({"command": "speech_settings"})
    assert response["in_use"] == name
    assert all(not nano.is_nano(choice["value"]) for choice in response["meeting_models"])
    assert "Parakeet v3" in response["meeting_models"][0]["description"]
    assert _set(instance, "language", "de")["model"] == "auto"
    assert _set(instance, "model", name)["error"]
    assert _set(instance, "language", "en")["model"] == name
    assert _set(instance, "model", "auto")["ok"]


def test_unsupported_computers_and_languages(mac, monkeypatch):
    for language in ("auto", "de", ""):
        choices = speech_model.model_choices(TranscriptionConfig(language=language))
        assert {c["value"] for c in choices if not c["speaks"]} >= set(FOUR_BIT)
    monkeypatch.setattr(nano, "unsupported", lambda: "Linux")
    assert not any(
        c["value"] in (*FOUR_BIT, nano.MODEL)
        for c in speech_model.model_choices(TranscriptionConfig())
    )


@pytest.mark.parametrize("name", FOUR_BIT)
def test_only_the_requested_snapshot_is_fetched_and_verified(
    tmp_path, monkeypatch, capsys, mac, name
):
    calls = []
    installed = set()
    data = name.encode()
    monkeypatch.setitem(nano._WEIGHT_FILES, name, (len(data), hashlib.sha256(data).hexdigest()))

    def model_path(*, offline=True, model=nano.MODEL):
        calls.append((offline, model))
        if not offline:
            (tmp_path / "model.safetensors").write_bytes(data)
            installed.add(model)
        return tmp_path

    monkeypatch.setattr(nano, "model_path", model_path)
    monkeypatch.setattr(nano, "weights_here", lambda model: model in installed)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    # An install where Automatic isn't Nano already, whatever this computer could run.
    monkeypatch.setattr(nano, "automatic", lambda _config: False)
    assert cli._download_model(name) == 0
    assert (False, name) in calls and all(model == name for _, model in calls)
    assert f'model = "{name}"' in capsys.readouterr().out
    calls.clear()
    assert cli._download_model(name) == 0
    assert calls and all(offline for offline, _ in calls)
    assert name in transcriber.installed_models()
    for other in nano.MODELS:
        config = TranscriptionConfig(model=other, language="en")
        if other == name:
            assert transcriber.resolve_model(config, strict=True) == name
        else:
            with pytest.raises(transcriber.ModelUnavailableError):
                transcriber.resolve_model(config, strict=True)


def test_late_meeting_fallback_does_not_claim_cohere_heard_the_meeting(tmp_path, monkeypatch):
    from test_meeting_model import Engine, _model, _record
    from test_meeting_model import _service as meetings

    from talkies import daemon

    instance, notices = meetings(tmp_path, monkeypatch, dictation=nano.NANO_4BIT)

    class StandIn(Engine):
        def load(self):
            self.config.model = "small.en"
            self.loaded = True

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: StandIn(config))
    assert _model(instance, _record(instance, "meeting")) == "small.en"
    assert (
        "Meeting transcription switched models",
        "Parakeet v3 couldn’t load, so meetings use Whisper small.en",
    ) in notices
    assert not instance.transcriber.heard
