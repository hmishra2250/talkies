"""Local passage review has no download, persistence or long-lived model side effects."""

from dataclasses import replace

import numpy as np
import pytest

from talkies import meeting_review_model as review
from talkies import nano, parakeet
from talkies.config import TranscriptionConfig


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    monkeypatch.setattr(nano, "weights_here", lambda model: model == nano.LARGE_4BIT)


@pytest.mark.parametrize("language", ["en", "en-GB", "en_US", "EN"])
def test_only_explicit_supported_language_can_use_local_review(installed, language):
    assert review.unavailable(language) is None


@pytest.mark.parametrize("language", [None, "", "auto", "de", "hi", "ru"])
def test_unknown_or_unsupported_language_is_not_guessed(installed, language):
    assert "English" in review.unavailable(language)


@pytest.mark.parametrize("missing", ["platform", "runtime", "weights"])
def test_unavailable_without_loading_or_downloading(monkeypatch, installed, missing):
    monkeypatch.setattr(nano, "NanoTranscriber", lambda *_: pytest.fail("loaded a model"))
    if missing == "platform":
        monkeypatch.setattr(nano, "unsupported", lambda: "Private OS diagnostic")
    elif missing == "runtime":
        monkeypatch.setattr(nano, "runtime_installed", lambda: False)
    else:
        monkeypatch.setattr(nano, "weights_here", lambda model: False)
    reason = review.unavailable("en")
    assert reason and "Private" not in reason


def test_preflight_failure_has_safe_text(monkeypatch, installed):
    def broken(model):
        raise OSError("private/path and decoded output")

    monkeypatch.setattr(nano, "weights_here", broken)
    assert (
        review.unavailable("en")
        == "The local passage review model could not be checked. Try again."
    )


class Decoder:
    def __init__(self, events, text, *, failure=""):
        self.events, self.text, self.failure = events, text, failure
        self.backend = "mlx/gpu"

    def load(self):
        self.events.append("load")
        if self.failure == "load":
            raise RuntimeError("private load output")

    def _recognise(self, samples):
        self.events.append("recognise")
        if self.failure == "recognise":
            raise RuntimeError("private transcript output")
        assert samples.dtype == np.float32 and samples.flags.c_contiguous
        return self.text

    def transcribe_samples(self, samples):
        self.events.append("recover")
        if self.failure == "recover":
            raise RuntimeError("private recovery output")
        return [(0, 1, self.text)]

    def close(self):
        self.events.append("close")


@pytest.fixture
def audio():
    return np.full(16000, 0.01, dtype=np.float32)


def test_requested_engine_is_offline_and_released_without_mutating_config(
    monkeypatch, installed, audio
):
    events, configs = [], []
    engine = Decoder(events, "Plan version 2.0 and keep on-call coverage.")
    monkeypatch.setattr(nano, "NanoTranscriber", lambda c: configs.append(c) or engine)
    monkeypatch.setattr(parakeet, "available", lambda _: pytest.fail("unneeded fallback"))
    config = TranscriptionConfig(offline=False, language="en-GB", local_model="old path")
    original = replace(config)
    result = review.transcribe(audio[::2], config)
    assert result == {
        "text": engine.text,
        "requested_model": nano.LARGE_4BIT,
        "model": nano.LARGE_4BIT,
        "backend": "mlx/gpu",
        "fallback_used": False,
    }
    assert configs[0].offline and configs[0].model == nano.LARGE_4BIT
    assert configs[0].language == "en" and configs[0].local_model == ""
    assert config == original and events == ["load", "recognise", "close"]


@pytest.mark.parametrize("failure", ["load", "recognise"])
def test_decoder_failure_closes_engine_and_hides_output(monkeypatch, installed, audio, failure):
    events = []
    monkeypatch.setattr(
        nano, "NanoTranscriber", lambda _: Decoder(events, "private", failure=failure)
    )
    with pytest.raises(review.ReviewError, match="Local passage review failed") as error:
        review.transcribe(audio, TranscriptionConfig())
    assert "private" not in str(error.value) and error.value.__cause__ is None
    assert events[-1] == "close"


@pytest.mark.parametrize("failed", [False, True])
def test_loop_recovery_closes_large_before_loading_local_parakeet(
    monkeypatch, installed, audio, failed
):
    events, configs = [], []
    large = Decoder(events, "repeat " * 100)
    fallback = Decoder(events, "We can ship on Monday.", failure="recover" if failed else "")
    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: large)
    monkeypatch.setattr(parakeet, "available", lambda model: model == parakeet.DEFAULT)
    monkeypatch.setattr(parakeet, "ParakeetTranscriber", lambda c: configs.append(c) or fallback)
    if failed:
        with pytest.raises(review.ReviewError, match="Local passage review failed"):
            review.transcribe(audio, TranscriptionConfig())
    else:
        result = review.transcribe(audio, TranscriptionConfig())
        assert result["text"] == fallback.text and result["fallback_used"]
        assert result["requested_model"] == nano.LARGE_4BIT
        assert result["model"] == parakeet.DEFAULT
    assert configs[0].offline and configs[0].local_model == ""
    assert events == ["load", "recognise", "close", "load", "recover", "close"]


@pytest.mark.parametrize("text", ["", "repeat " * 100])
def test_failed_recovery_candidate_is_not_returned(monkeypatch, installed, audio, text):
    events = []
    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: Decoder(events, "repeat " * 100))
    monkeypatch.setattr(parakeet, "available", lambda _: True)
    monkeypatch.setattr(parakeet, "ParakeetTranscriber", lambda _: Decoder(events, text))
    with pytest.raises(review.ReviewError):
        review.transcribe(audio, TranscriptionConfig())
    assert events[-1] == "close"


def test_missing_local_fallback_never_starts_a_loader(monkeypatch, installed, audio):
    events = []
    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: Decoder(events, "repeat " * 100))
    monkeypatch.setattr(parakeet, "available", lambda _: False)
    monkeypatch.setattr(parakeet, "ParakeetTranscriber", lambda _: pytest.fail("fallback started"))
    with pytest.raises(review.ReviewError, match="unavailable for recovery"):
        review.transcribe(audio, TranscriptionConfig())
    assert events == ["load", "recognise", "close"]


@pytest.mark.parametrize(
    "bad",
    [
        [],
        np.zeros(1),
        np.ones((2, 2), np.float32),
        np.ones(400001, np.float32),
        np.array([np.inf], np.float32),
        np.array([np.nan], np.float32),
        np.array([1.01], np.float32),
    ],
)
def test_bad_audio_never_starts_or_checks_models(monkeypatch, bad):
    monkeypatch.setattr(review, "unavailable", lambda _: pytest.fail("checked models"))
    with pytest.raises(review.ReviewError, match="up to 25 seconds"):
        review.transcribe(bad, TranscriptionConfig())


def test_wrong_sample_rate_and_silent_input_skip_models(monkeypatch, audio):
    monkeypatch.setattr(review, "unavailable", lambda _: pytest.fail("checked models"))
    with pytest.raises(review.ReviewError, match="16 kHz"):
        review.transcribe(audio, TranscriptionConfig(), rate=48000)
    with pytest.raises(review.ReviewError, match="No words"):
        review.transcribe(np.zeros(16000, np.float32), TranscriptionConfig())


def test_unsupported_meeting_language_is_blocked_before_loading(monkeypatch, installed, audio):
    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: pytest.fail("loaded a model"))
    with pytest.raises(review.ReviewError, match="English"):
        review.transcribe(audio, TranscriptionConfig(language="de"))


def test_exact_limit_is_allowed_and_no_speaker_or_word_times_are_fabricated(monkeypatch, installed):
    events = []
    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: Decoder(events, "Monday."))
    result = review.transcribe(np.full(400000, 0.01, np.float32), TranscriptionConfig())
    assert result["text"] == "Monday." and "segments" not in result
    assert "speaker" not in result and events[-1] == "close"


def test_failed_model_release_does_not_return_a_candidate(monkeypatch, installed, audio):
    class CannotClose(Decoder):
        def close(self):
            raise RuntimeError("private worker data")

    monkeypatch.setattr(nano, "NanoTranscriber", lambda _: CannotClose([], "A proposal."))
    with pytest.raises(review.ReviewError, match="Local passage review failed"):
        review.transcribe(audio, TranscriptionConfig())
