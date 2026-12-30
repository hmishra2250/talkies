"""The seven-language native beta requires explicit consent and an explicit language."""

from dataclasses import replace

import pytest

from talkies import nano, parakeet, speech_model, transcriber
from talkies.config import TranscriptionConfig


@pytest.mark.parametrize("language", ["de-DE", "fr", "es", "it", "pt_BR", "NL", "pl"])
def test_explicit_native_beta_selection_and_original_automatic_fallback(monkeypatch, language):
    config = TranscriptionConfig(model=nano.NATIVE, language=language)
    automatic = replace(config, model="auto")
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _: False)
    assert not config.native_language_beta
    assert transcriber.candidates(config) == transcriber.candidates(automatic)
    assert not speech_model.model_speaks(nano.NATIVE, language)
    enabled = replace(config, native_language_beta=True)
    assert transcriber.candidates(enabled) == [nano.NATIVE, parakeet.DEFAULT, "small"]
    assert speech_model.model_speaks(nano.NATIVE, language, native_language_beta=True)
    assert transcriber.candidates(replace(enabled, model="auto")) == transcriber.candidates(
        automatic
    )
    for model in (nano.MODEL, nano.NANO_4BIT, nano.LARGE_4BIT):
        assert not nano.speaks(language, model, native_language_beta=True)
        assert transcriber.candidates(replace(enabled, model=model)) == transcriber.candidates(
            automatic
        )


@pytest.mark.parametrize("language", ["auto", "", None, "ru", "uk", "sv", "cs", "hi", "ja"])
def test_beta_does_not_claim_unvalidated_or_automatic_language(monkeypatch, language):
    config = TranscriptionConfig(model=nano.NATIVE, language=language, native_language_beta=True)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _: False)
    assert not speech_model.model_speaks(nano.NATIVE, language, native_language_beta=True)
    assert transcriber.candidates(config) == transcriber.candidates(replace(config, model="auto"))
    with pytest.raises(transcriber.ModelUnavailableError):
        transcriber.resolve_model(config, strict=True)


def test_beta_settings_show_native_for_supported_languages_without_changing_meetings(monkeypatch):
    config = TranscriptionConfig(model=nano.NATIVE, language="de", native_language_beta=True)
    monkeypatch.setattr(speech_model, "on_disk", lambda name: name == nano.NATIVE)
    monkeypatch.setattr(speech_model, "downloaded_multilingual_whisper", lambda: None)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    from talkies import nano_native

    monkeypatch.setattr(nano_native, "unsupported", lambda: None)
    monkeypatch.setattr(nano_native, "runtime_installed", lambda: True)
    choices = {item["value"]: item for item in speech_model.language_choices(config)}
    for code in nano.NATIVE_BETA_LANGUAGES:
        assert choices[code]["ready"]
    assert not choices["ru"]["ready"]
    models = {item["value"]: item for item in speech_model.model_choices(config)}
    assert models[nano.NATIVE]["speaks"] and models[nano.NATIVE]["experimental"]
    assert nano.meetings_model(config) == parakeet.DEFAULT


@pytest.mark.parametrize(
    ("language", "spoken"),
    [("de", "Um drei Uhr kommt er."), ("pt", "Um café, por favor."), ("nl", "Er komt een trein.")],
)
def test_beta_language_reaches_cleanup_and_preserves_meaningful_short_words(language, spoken):
    from talkies.cleanup import CleanupProfile
    from talkies.config import Config
    from talkies.text import normalize_text

    config = Config(
        transcription=TranscriptionConfig(
            model=nano.NATIVE, language=language, native_language_beta=True
        )
    )
    config.behavior.remove_fillers = True
    profile = CleanupProfile.from_config(config, "dictation")
    assert profile.language == language
    assert (
        normalize_text(spoken, fillers=profile.remove_fillers, language=profile.language) == spoken
    )
