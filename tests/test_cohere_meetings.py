"""Dictation-only models never receive meeting or voice-note audio."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from test_meeting_model import Engine, _model, _record, _service
from test_pickers import V2, V3

from talkies import daemon, nano


@pytest.mark.parametrize("model", nano.MODELS)
@pytest.mark.parametrize("mode", ["meeting", "note"])
def test_missing_meeting_model_uses_a_cached_local_model(tmp_path, monkeypatch, model, mode):
    instance, notices = _service(tmp_path, monkeypatch, V2, "small.en", dictation=model)
    instance.config.transcription.language = "en"
    dictating = instance.transcriber
    finished = _record(instance, mode)
    assert finished.get("ok") is not False, finished
    assert _model(instance, finished) == V2
    assert not dictating.heard
    assert any("Parakeet v3" in str(notice) for notice in notices)
    settings = instance.handle({"command": "speech_settings"})
    assert settings["meeting_needed"] == V3
    assert "downloaded" in settings["meeting_notice"]


@pytest.mark.parametrize("model", nano.MODELS)
@pytest.mark.parametrize("mode", ["meeting", "note"])
@pytest.mark.parametrize("dictation_loaded", [True, False])
def test_no_meeting_model_keeps_audio_without_using_cohere(
    tmp_path, monkeypatch, model, mode, dictation_loaded
):
    instance, _ = _service(tmp_path, monkeypatch, "nothing", dictation=model)
    instance.config.transcription.language = "en"
    dictating = instance.transcriber

    dictating.loaded = dictation_loaded
    monkeypatch.setattr(instance, "model_ready", lambda: dictation_loaded)

    class Missing(Engine):
        def load(self):
            raise RuntimeError("local speech weights are missing")

    made = []

    def create(config, **options):
        made.append((config, options))
        return Missing(config)

    monkeypatch.setattr(daemon, "make_transcriber", create)
    finished = _record(instance, mode)
    assert finished.get("ok") is False, finished
    assert not dictating.heard
    assert instance.store.recent(1)[0]["audio_path"]
    assert "Download" in finished["error"]
    assert made and all(config.offline for config, _ in made)
    assert all(not nano.is_nano(config.model) for config, _ in made)
    settings = instance.handle({"command": "speech_settings"})
    assert settings["meeting_needed"] == V3


def test_a_meeting_load_failure_cannot_fall_back_to_dictation(tmp_path, monkeypatch):
    instance, _ = _service(tmp_path, monkeypatch, dictation=nano.NANO_4BIT)
    instance.config.transcription.language = "en"
    dictating = instance.transcriber

    class Broken(Engine):
        def load(self):
            raise RuntimeError("broken speech runtime")

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: Broken(config))
    engine, _notice = instance._meeting_engine()
    with pytest.raises(Exception, match="Download"):
        engine.transcribe(Path("only.wav"))
    assert not dictating.heard
    assert not nano.is_nano(engine.config.model)


def test_cohere_does_not_hide_meeting_selection_errors(tmp_path, monkeypatch):
    instance, _ = _service(tmp_path, monkeypatch, dictation=nano.NANO_4BIT)
    instance.config.transcription.language = "en"
    dictating = instance.transcriber

    def broken():
        raise RuntimeError("meeting setup failed")

    monkeypatch.setattr(instance, "_meeting_engine", broken)
    result = instance.handle({"command": "start", "mode": "note"})
    assert result.get("ok") is False
    assert not dictating.heard
    assert instance.active is None


@pytest.mark.parametrize("unsupported", [None, "No MLX on this computer"])
def test_explicit_retry_discards_the_failed_meeting_engine(tmp_path, monkeypatch, unsupported):
    monkeypatch.setattr(nano, "unsupported", lambda: unsupported)
    instance, _ = _service(tmp_path, monkeypatch, dictation=nano.NANO_4BIT)
    instance.config.transcription.language = "en"

    class Broken(Engine):
        def load(self):
            raise RuntimeError("broken speech runtime")

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: Broken(config))
    engine, _notice = instance._meeting_engine()
    with pytest.raises(RuntimeError):
        engine.load()
    settings = instance.handle({"command": "speech_settings"})
    assert settings["meeting_load_failed"] is True
    assert settings["meeting_needed"] == V3
    assert "Download" in settings["meeting_notice"]
    result = instance.download_model(meetings=True)
    assert result["started"] is False
    assert instance._meeting is None
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: Engine(config))
    assert _model(instance, _record(instance, "note")) == V3
    assert instance.handle({"command": "speech_settings"})["meeting_load_failed"] is False


def test_modes_do_not_promise_dictation_only_meeting_fallback(tmp_path, monkeypatch):
    instance, _ = _service(tmp_path, monkeypatch, "small.en", dictation=nano.LARGE_4BIT)
    instance.config.transcription.language = "en"
    mode = SimpleNamespace(speech_source="meeting", local_model="")
    notice = instance.modes._not_here(mode)
    assert "download" in notice
    assert "dictation’s speech model" not in notice
