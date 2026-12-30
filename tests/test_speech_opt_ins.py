"""Opting in to dictation experiments in Settings is reversible without a restart."""

from types import SimpleNamespace

import pytest
from test_pickers import V3, _service, _set

from talkies import daemon, nano, nano_native, streaming, transcriber
from talkies.config import load_config, switch_values


def test_native_language_choice_and_switch_persist_across_restarts(tmp_path, monkeypatch):
    monkeypatch.setattr(nano_native, "unsupported", lambda: None)
    monkeypatch.setattr(nano_native, "runtime_installed", lambda: True)
    app, _ = _service(tmp_path, monkeypatch, V3, nano.NATIVE)
    assert switch_values(app.config)["native_language_beta"] is False
    assert _set(app, "native_language_beta", True)["ok"]
    assert _set(app, "model", nano.NATIVE)["ok"]
    english = app.transcriber
    assert _set(app, "language", "fr")["model"] == nano.NATIVE
    assert app.transcriber is not english
    assert app.transcriber.config.language == "fr"
    saved = load_config().transcription
    assert saved.native_language_beta and transcriber.candidates(saved)[0] == nano.NATIVE
    assert nano.meetings_model(saved) == V3
    assert _set(app, "native_language_beta", False)["ok"]
    saved = load_config().transcription
    assert not saved.native_language_beta and saved.language == "fr"
    assert nano.NATIVE not in transcriber.candidates(saved)


@pytest.mark.parametrize("stable", [True, False])
def test_preview_is_gated_and_does_not_replace_final_engine(tmp_path, monkeypatch, stable):
    app, _ = _service(tmp_path, monkeypatch)
    preview = SimpleNamespace(streaming_supported=True, transcribe_samples=lambda _: None)
    active = SimpleNamespace(
        path=tmp_path / "test.wav",
        mode="dictation",
        correct=False,
        question=None,
        transcriber=preview,
        words=None,
    )
    waits = []

    def words(path, engine, show, *, stability_seconds):
        assert engine is preview
        return SimpleNamespace(start=lambda: waits.append(stability_seconds))

    monkeypatch.setattr(daemon, "overlay_running", lambda: True)
    monkeypatch.setattr(streaming, "StreamWords", words)
    assert not switch_values(app.config)["stable_live_words"]
    assert _set(app, "stable_live_words", stable)["ok"]
    assert load_config().behavior.stable_live_words is stable
    assert _set(app, "streaming_dictation", True)["ok"]
    app._start_words(active)
    assert not waits
    assert _set(app, "live_words", True)["ok"]
    app._start_words(active)
    assert waits == [0.4 if stable else 0.0]
    assert active.transcriber is preview


def test_comparison_reloads_after_a_language_or_beta_change(tmp_path, monkeypatch):
    app, _ = _service(tmp_path, monkeypatch)
    made = []

    def make(config, *, strict):
        assert strict
        made.append((config.language, config.native_language_beta))
        return SimpleNamespace(transcribe=lambda _: ("hello", {}), close=lambda: None)

    monkeypatch.setattr(transcriber, "installed_models", lambda: [nano.NATIVE])
    monkeypatch.setattr(daemon, "make_transcriber", make)
    for lang, enabled in [("en", False), ("en", False), ("de", True), ("de", False)]:
        app.config.transcription.language = lang
        app.config.transcription.native_language_beta = enabled
        app._transcribe_with(nano.NATIVE, tmp_path / "test.wav", {})
    assert made == [("en", False), ("de", True), ("de", False)]
