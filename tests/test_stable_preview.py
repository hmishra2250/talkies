"""Stability is a reversible display policy and cannot supply the final transcript."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from talkies.streaming import CHUNK, StablePrefix, StreamWords


def test_only_the_unchanged_prefix_is_shown_after_the_hold():
    stable = StablePrefix(0.4)
    assert stable.update("Please bring fifteen", now=0) == ""
    assert stable.update("Please bring fifty", now=0.2) == ""
    assert stable.update("Please bring fifty copies", now=0.5) == "Please bring"
    assert stable.update("Please bring fifty copies", now=0.7) == "Please bring fifty"
    assert stable.update("Please bring fifty copies", now=1) == "Please bring fifty copies"


def test_a_revised_suffix_is_retracted_at_once_without_freezing_wrong_words():
    stable = StablePrefix()
    stable.update("We should publish", now=0)
    assert stable.update("We should publish", now=1) == "We should publish"
    assert stable.update("We should not publish", now=2) == "We should"
    assert stable.update("We should not publish", now=3) == "We should not publish"
    assert stable.update("We", now=4) == "We"
    assert stable.update("", now=5) == ""
    assert stable.update("We", now=6) == ""


def test_original_spelling_and_spacing_survive_formatting_changes():
    stable = StablePrefix()
    text = "  café\t変数  on-call --force"
    assert stable.update(text, now=0) == ""
    assert stable.update(text, now=1) == text.strip()
    assert stable.update(text + ".", now=2) == text.strip() + "."
    assert stable.update(text + ".", now=3) == text.strip() + "."
    assert stable.update(text.upper(), now=4) == text.upper().strip()


def test_technical_punctuation_remains_a_meaningful_word_change():
    stable = StablePrefix()
    stable.update("run --force on-call", now=0)
    assert stable.update("run --force on-call", now=1) == "run --force on-call"
    assert stable.update("run force on-call", now=2) == "run"
    stable.reset()
    stable.update("read .env", now=0)
    assert stable.update("read .env", now=1) == "read .env"
    assert stable.update("read env", now=2) == "read"


def test_reset_cannot_reuse_age_from_a_previous_dictation():
    stable = StablePrefix()
    stable.update("private words", now=0)
    stable.reset()
    assert stable.update("private words", now=10) == ""
    assert stable.update("private words", now=11) == "private words"


@pytest.mark.parametrize("hold", [-1, float("inf"), float("-inf"), float("nan")])
def test_invalid_duration_is_rejected(hold):
    with pytest.raises(ValueError, match="finite nonnegative"):
        StablePrefix(hold)


def test_zero_hold_preserves_immediate_words():
    assert StablePrefix(0).update("A new word", now=0) == "A new word"


def test_cached_preview_stabilizes_without_refeeding_audio_or_showing_the_tail(
    tmp_path, monkeypatch
):
    from test_streaming import audio

    clock = [0.0]
    monkeypatch.setattr("talkies.streaming.time", SimpleNamespace(monotonic=lambda: clock[0]))
    path = tmp_path / "take.wav"
    utterances = iter(["Meet on Thursday", "Meet on Friday", "Meet on Friday at noon"])
    fed = []

    def add(samples):
        fed.append(len(samples))
        return next(utterances)

    session = SimpleNamespace(add=add)
    engine = SimpleNamespace(loaded=True, open_stream=lambda: session)
    shown = []
    preview = StreamWords(path, engine, shown.append, stability_seconds=0.4)
    audio(path, CHUNK)
    preview.step()
    assert shown == []
    clock[0] = 0.8
    audio(path, CHUNK * 2)
    preview.step()
    assert shown == ["Meet on"]
    clock[0] = 1.6
    audio(path, CHUNK * 3)
    preview.step()
    assert shown == ["Meet on", "Meet on Friday"]
    preview.stop()
    assert preview._stable._words == []
    clock[0] = 2.4
    preview.step()
    assert fed == [CHUNK, CHUNK, CHUNK]
    assert shown == ["Meet on", "Meet on Friday"]


def test_stopping_an_inflight_stable_preview_never_flushes_it(tmp_path):
    from test_streaming import audio

    started, release = threading.Event(), threading.Event()
    closed = []

    def add(samples):
        started.set()
        assert release.wait(2)
        return "Do not paste this preview"

    path = tmp_path / "take.wav"
    audio(path, CHUNK * 2)
    session = SimpleNamespace(add=add, close=lambda: closed.append(True))
    shown = []
    engine = SimpleNamespace(loaded=True, open_stream=lambda: session)
    preview = StreamWords(path, engine, shown.append, stability_seconds=0.4)
    preview.start()
    assert started.wait(2)
    preview.stop()
    release.set()
    preview.join(2)
    assert shown == [] and closed == [True]
    assert preview._stable._words == []


@pytest.mark.parametrize("preview_fails", [False, True])
def test_opt_in_service_inserts_and_saves_only_the_final_words(
    tmp_path, monkeypatch, preview_fails
):
    from test_service import SampleTranscriber, ToneRecorder, service
    from test_streaming import Session

    from talkies.config import load_config

    app = service(tmp_path, monkeypatch)
    app.recorder = ToneRecorder()
    engine = SampleTranscriber()
    session = Session()
    if preview_fails:
        session.add = lambda _: (_ for _ in ()).throw(RuntimeError("private preview"))
    engine.streaming_supported = True
    engine.open_stream = lambda: session
    heard = []
    final = "Do not send the private draft."
    engine.transcribe = lambda path: heard.append(path) or (final, {})
    app.transcriber = engine
    monkeypatch.setattr(app, "_transcribe_live", lambda *a, **kw: None)
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: True)
    assert app.set_option("stable_live_words", True)["ok"]
    assert load_config().behavior.stable_live_words
    app.config.behavior.streaming_dictation = True
    app.config.behavior.live_words = True
    assert app.handle({"command": "start", "mode": "dictation"})["ok"]
    preview = app.active.words
    assert isinstance(preview, StreamWords) and preview._stable.seconds == 0.4
    for _ in range(2):
        if session.sizes or not preview.healthy:
            break
        preview._stop.wait(0.15)
    result = app.handle({"command": "stop"})
    assert result["ok"] and len(heard) == 1
    assert app.injector.value == final
    assert app.store.get(result["transcript_id"])["text"] == final
    assert session.closed and preview._stable._words == []


def test_failed_rolling_preview_does_not_log_the_recognizers_private_exception(tmp_path, caplog):
    from test_live import dictation

    from talkies.live import LiveWords

    def broken(_samples):
        raise RuntimeError("private words from recognition")

    shown = []
    preview = LiveWords(dictation(tmp_path), broken, shown.append)
    assert preview.tick() is False and preview.failed
    assert shown == []
    assert "Words as you speak stopped" in caplog.text
    assert "private words from recognition" not in caplog.text
