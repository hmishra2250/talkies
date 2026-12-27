"""Cached live words consume new frames once. Saved words still use normal recognition."""

from __future__ import annotations

import threading
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from talkies.streaming import CHUNK, StreamWords


class Session:
    def __init__(self):
        self.sizes = []
        self.closed = False

    def add(self, samples):
        self.sizes.append(len(samples))
        return "provisional words"

    def close(self):
        self.closed = True


def audio(path, frames):
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(np.full(frames, 1000, dtype="<i2").tobytes())


def instance(tmp_path):
    path = tmp_path / "take.wav"
    session = Session()
    engine = SimpleNamespace(loaded=True, open_stream=lambda: session)
    shown = []
    return path, session, shown, StreamWords(path, engine, shown.append)


def test_each_new_frame_fed_once_and_short_tail_waits(tmp_path):
    path, session, shown, words = instance(tmp_path)
    audio(path, CHUNK * 2 + 140)
    words.step()
    assert session.sizes == [CHUNK, CHUNK]
    assert shown == ["provisional words", "provisional words"]
    words.step()
    assert session.sizes == [CHUNK, CHUNK]
    audio(path, CHUNK * 3 + 230)
    words.step()
    assert session.sizes == [CHUNK, CHUNK, CHUNK]
    # The short tail is read in the final normal recognition, never dropped from the recording.
    assert words.join() is None


def test_cold_model_does_not_load_for_a_preview(tmp_path):
    path, session, shown, words = instance(tmp_path)
    audio(path, CHUNK)
    words.engine.loaded = False
    words.step()
    assert session.sizes == [] and shown == []


def test_slow_preview_is_abandoned(tmp_path):
    path, session, shown, words = instance(tmp_path)
    words._thread = SimpleNamespace(join=lambda timeout: None, is_alive=lambda: True)
    words.join()
    assert not words.healthy


def test_failed_preview_closes_without_exposing_exception_text(tmp_path, caplog):
    path, session, shown, words = instance(tmp_path)
    audio(path, CHUNK)

    def fail(*_):
        raise RuntimeError("private recognized words")

    session.add = fail
    words.start()
    words._thread.join(2)
    assert not words.healthy and session.closed
    assert "private recognized words" not in caplog.text


def test_stop_during_inference_cannot_show_or_process_more_audio(tmp_path):
    path, session, shown, words = instance(tmp_path)
    audio(path, CHUNK * 3)
    started, release = threading.Event(), threading.Event()

    def blocked(samples):
        session.sizes.append(len(samples))
        started.set()
        assert release.wait(2)
        return "Provisional words that must be discarded"

    session.add = blocked
    words.start()
    assert started.wait(2)
    words.stop()
    release.set()
    words.join()
    assert shown == [] and session.sizes == [CHUNK] and session.closed


def test_short_or_missing_header_stays_ready_for_a_later_poll(tmp_path):
    path, session, shown, words = instance(tmp_path)
    words.step()
    path.write_bytes(b"RIFF")
    words.step()
    audio(path, CHUNK)
    words.step()
    assert session.sizes == [CHUNK]


def test_truncated_recording_cannot_continue_with_old_cache(tmp_path):
    path, session, shown, words = instance(tmp_path)
    audio(path, CHUNK)
    words.step()
    audio(path, 500)
    with pytest.raises(ValueError, match="truncated"):
        words.step()


def test_parakeet_stream_stays_on_model_worker_and_preserves_attention(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from talkies.parakeet import _Stream

    calls = []

    class Context:
        def __enter__(self):
            calls.append(("open", threading.get_ident()))

        def __exit__(self, *_):
            calls.append(("close", threading.get_ident()))

    def create(**options):
        assert options == {"context_size": (256, 32), "keep_original_attention": True}
        return Context()

    def add(self, samples):
        calls.append((len(samples), threading.get_ident()))
        return "Draft words"

    monkeypatch.setattr(_Stream, "_add", add)
    with ThreadPoolExecutor(max_workers=1) as worker:
        engine = SimpleNamespace(_worker=worker, _model=SimpleNamespace(transcribe_stream=create))
        stream = _Stream(engine)
        assert stream.add(np.zeros(100)) == "Draft words"
        stream.close()
        # The normal pass is queued after teardown, on the same worker.
        worker.submit(lambda: calls.append(("normal", threading.get_ident()))).result()
        assert len({thread for _, thread in calls}) == 1
        assert [name for name, _ in calls] == ["open", 100, "close", "normal"]
        assert threading.get_ident() != calls[0][1]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_service_saves_and_pastes_normal_recognition_once(tmp_path, monkeypatch, fails, wrapped):
    from test_service import SampleTranscriber, ToneRecorder, service

    from talkies.config import load_config

    instance = service(tmp_path, monkeypatch)
    instance.recorder = ToneRecorder()
    session = Session()
    if fails:
        session.add = lambda _: (_ for _ in ()).throw(RuntimeError("failed preview"))
    engine = SampleTranscriber()
    engine.streaming_supported = True
    engine.open_stream = lambda: session
    calls = []
    engine.transcribe = lambda path: calls.append(path) or ("Do not publish on Tuesday.", {})
    if wrapped:
        from talkies.transcriber import ParakeetOrWhisper

        engine.config = instance.config.transcription
        engine.load = lambda: None
        instance.transcriber = ParakeetOrWhisper(engine, instance.config.transcription)
    else:
        instance.transcriber = engine
    monkeypatch.setattr(instance, "_transcribe_live", lambda *a, **kw: None)
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: True)
    assert not instance.config.behavior.streaming_dictation
    assert instance.set_option("streaming_dictation", True)["ok"]
    assert load_config().behavior.streaming_dictation
    instance.config.behavior.live_words = True
    instance.handle({"command": "start", "mode": "dictation"})
    words = instance.active.words
    assert isinstance(words, StreamWords)
    # Ensure the preview had a chance to run before stopping the recording.
    for _ in range(2):
        if session.sizes or not words.healthy:
            break
        words._stop.wait(0.15)
    result = instance.handle({"command": "stop"})
    assert result["ok"] and len(calls) == 1
    assert instance.injector.value == "Do not publish on Tuesday."
    assert instance.store.get(result["transcript_id"])["text"] == "Do not publish on Tuesday."
    assert session.closed


def test_no_streaming_work_without_visible_live_words(tmp_path, monkeypatch):
    from test_service import SampleTranscriber, ToneRecorder, service

    instance = service(tmp_path, monkeypatch)
    instance.recorder = ToneRecorder()
    instance.transcriber = SampleTranscriber()
    instance.transcriber.streaming_supported = True
    instance.transcriber.open_stream = lambda: pytest.fail("hidden preview")
    instance.config.behavior.streaming_dictation = True
    for show_words, overlay in [(False, True), (True, False)]:
        instance.config.behavior.live_words = show_words
        monkeypatch.setattr("talkies.daemon.overlay_running", lambda overlay=overlay: overlay)
        instance.handle({"command": "start", "mode": "dictation"})
        assert instance.active.words is None
        instance.handle({"command": "stop"})


def test_cached_mac_model_through_the_service(tmp_path, monkeypatch):
    """Offline opt-in check. Only capture and delivery use synthetic devices."""

    import os
    from pathlib import Path

    from talkies import parakeet

    if os.environ.get("TALKIES_TEST_MLX_STREAM") != "1" or not parakeet.use_mlx():
        pytest.skip("set TALKIES_TEST_MLX_STREAM=1 on a Mac with Parakeet v3 cached")

    from faster_whisper.audio import decode_audio
    from test_service import FakeRecorder, service

    from talkies import daemon, engine_process

    class Recording(FakeRecorder):
        def start(self, path, *, include_system_audio=False):
            path.parent.mkdir(parents=True, exist_ok=True)
            self.path = path
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes((samples * 32767).astype("<i2").tobytes())

    app = service(tmp_path, monkeypatch)
    app.config.transcription.model = parakeet.DEFAULT
    app.config.transcription.offline = True
    app.config.behavior.streaming_dictation = True
    app.config.behavior.live_words = True
    app.recorder = Recording()
    app.transcriber = engine_process.make_transcriber(app.config.transcription, fallback=True)
    shown = threading.Event()
    sent = []
    inject = app.injector.inject

    def deliver(text, **kwargs):
        sent.append(text)
        return inject(text, **kwargs)

    def show(event):
        if event.get("kind") == daemon.PARTIAL_KIND and event.get("text"):
            shown.set()

    monkeypatch.setattr(app.injector, "inject", deliver)
    monkeypatch.setattr(daemon, "overlay_running", lambda: True)
    monkeypatch.setattr(daemon, "publish", show)
    speech = Path(__file__).parent / "data" / "speech"
    try:
        app.transcriber.load()
        for name, start, end in (
            ("5764-299665-0027", "a man wishing", "road divides"),
            ("2300-131720-0040", "we were more", "commercial part"),
        ):
            samples = decode_audio(str(speech / f"{name}.flac"), sampling_rate=16000)
            shown.clear()
            sent.clear()
            assert app.handle({"command": "start", "mode": "dictation"})["ok"]
            assert isinstance(app.active.words, StreamWords)
            assert shown.wait(15)
            result = app.handle({"command": "stop"})
            assert result["ok"]
            assert sent == [app.store.get(result["transcript_id"])["text"]]
            text = sent[0].casefold().strip(" .!?")
            assert text.startswith(start) and text.endswith(end)
    finally:
        app.transcriber.close()
