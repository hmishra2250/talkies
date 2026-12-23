"""The last words of a dictation, transcribed at the pause before the key is let go."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header
from test_service import FakeTranscriber, service

from talkies import nano, qwen
from talkies.ahead import AheadTranscript, suits
from talkies.live import LiveTranscript


class Words:
    """A fake transcriber: one word for each stretch of sound in what it is given."""

    def __init__(self) -> None:
        self.heard: list[float] = []  # seconds of audio in each call

    def __call__(self, mono: np.ndarray) -> list[tuple[float, float, str]]:
        self.heard.append(round(len(mono) / RATE, 2))
        frames = np.abs(mono[: len(mono) // 160 * 160]).reshape(-1, 160).max(axis=1) > 0.002
        edges = np.flatnonzero(np.diff(np.concatenate(([0], frames.astype(int), [0]))))
        return [(a / 100, b / 100, "word") for a, b in zip(edges[::2], edges[1::2], strict=True)]


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "dictation.wav"
    path.write_bytes(wav_header(1))
    return path


def dictating(path, transcribe=None, **options) -> tuple[AheadTranscript, Words]:
    words = transcribe or Words()
    live = AheadTranscript(path, words, **options)
    live._rest_until = float("-inf")
    return live, words


def step(live: AheadTranscript) -> None:
    live._rest_until = float("-inf")  # no waiting between passes in a test
    live.step()


def test_nothing_is_left_to_transcribe_when_the_key_comes_up_in_a_pause(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    assert words.heard == [2.3]
    assert live.segments() == []  # not part of the transcript while the key is down
    append(recording, silence(0.4))
    assert [segment.text for segment in live.finish()] == ["word"]
    assert words.heard == [2.3]  # not transcribed again
    assert live.used == 1


def test_a_pause_is_transcribed_once_however_long_it_lasts(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    for _ in range(5):
        step(live)
        append(recording, silence(0.1))
    assert words.heard == [2.3]


def test_more_speech_after_the_pause_is_transcribed_with_what_came_before(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, tone(1))
    assert len(live.finish()) == 2  # both words, once each
    assert words.heard == [2.3, 3.3]
    assert live.used == 0


@pytest.mark.parametrize("seconds", [0.02, 0.005])
@pytest.mark.parametrize("level", [0.3, 0.01])
def test_any_sound_since_the_pause_has_the_audio_transcribed_again(
    recording, seconds, level
) -> None:
    """Even one as quiet as a whisper beside the speech, or cut off by the key."""

    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, np.concatenate((silence(0.1), tone(seconds, level))))
    live.finish()
    assert len(words.heard) == 2
    assert live.used == 0


@pytest.mark.parametrize(("level", "passes"), [(0.0, 1), (0.3, 2)])
def test_the_key_let_go_a_few_samples_after_the_pass(recording, level, passes) -> None:
    """Less than one window of loudness came after it."""

    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, np.full(100, level, dtype=np.float32))
    assert [segment.text for segment in live.finish()][0] == "word"
    assert len(words.heard) == passes
    assert live.used == (passes == 1)


def test_a_room_s_noise_is_still_a_pause(recording) -> None:
    noise = np.random.default_rng(1).normal(0, 0.002, RATE).astype(np.float32)
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), noise[:4800])))
    step(live)
    append(recording, noise[4800:9600])
    live.finish()
    assert len(words.heard) == 1
    assert live.used == 1


def test_nothing_runs_while_someone_speaks_or_before_they_do(recording) -> None:
    live, words = dictating(recording)
    append(recording, silence(1))
    step(live)
    append(recording, tone(3))
    step(live)
    append(recording, silence(0.1))  # between two words
    step(live)
    assert words.heard == []


def test_a_pass_never_waits_for_the_model_to_load(recording) -> None:
    loaded = threading.Event()
    live, words = dictating(recording, ready=loaded.is_set)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    assert words.heard == []
    loaded.set()
    step(live)
    assert words.heard == [2.3]


def test_passes_leave_the_model_most_of_the_time(recording, monkeypatch) -> None:
    now = [100.0]
    monkeypatch.setattr("talkies.ahead.time.monotonic", lambda: now[0])

    def slow(mono: np.ndarray) -> list[tuple[float, float, str]]:
        now[0] += 1.5
        return words(mono)

    words = Words()
    live = AheadTranscript(recording, slow)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.step()
    append(recording, np.concatenate((tone(1), silence(0.3))))
    now[0] += 1.0
    live.step()
    assert len(words.heard) == 1
    now[0] += 2.5
    live.step()
    assert len(words.heard) == 2


def test_a_long_dictation_is_cut_in_the_pause_already_transcribed(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(10), silence(0.3))))
    step(live)
    append(recording, tone(2))
    step(live)  # 12 s have gathered: the first 10 s are a piece, and are not transcribed again
    assert words.heard == [10.3]
    assert [(s.start, s.end) for s in live.segments()] == [(0.0, 10.0)]
    append(recording, silence(0.3))
    segments = live.finish()
    assert [round(s.start, 1) for s in segments] == [0.0, 10.3]
    assert words.heard == [10.3, 2.4]  # a tenth of a second of the pause, then the rest


def test_without_a_pause_pieces_are_cut_as_before(recording, tmp_path) -> None:
    other = tmp_path / "other.wav"
    other.write_bytes(wav_header(1))
    ahead, words = dictating(recording)
    plain_words = Words()
    plain = LiveTranscript(other, plain_words)
    for path, live in ((recording, ahead), (other, plain)):
        append(path, tone(13))
        live.step()
    assert words.heard == plain_words.heard
    assert ahead.segments() == plain.segments()


def test_every_sample_is_transcribed_exactly_once(recording) -> None:
    """Whatever the passes did, the transcript's pieces cover the whole recording in order."""

    rng = np.random.default_rng(4)
    live, _words = dictating(recording)
    said = 0
    for _ in range(30):
        append(recording, np.concatenate((tone(rng.uniform(0.3, 2)), silence(0.3))))
        said += 1
        step(live)
        if rng.random() < 0.5:
            append(recording, silence(rng.uniform(0.05, 0.6)))
            step(live)
    assert len(live.finish()) == said
    assert live.used > 0


def test_silence_is_no_words(recording) -> None:
    live, words = dictating(recording)
    append(recording, silence(3))
    step(live)
    assert live.finish() == []
    assert words.heard == []


def test_a_model_that_fails_leaves_the_file_to_be_transcribed_whole(recording) -> None:
    def broken(_mono):
        raise RuntimeError("no GPU")

    live = AheadTranscript(recording, broken, poll_seconds=0.01)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.start()
    live._thread.join(5)
    live.finish()
    assert not live.healthy


def test_the_key_let_go_as_a_pass_runs_waits_for_it_and_uses_it(recording) -> None:
    running, go_on = threading.Event(), threading.Event()
    words = Words()

    def slow(mono: np.ndarray) -> list[tuple[float, float, str]]:
        running.set()
        assert go_on.wait(5)
        return words(mono)

    live = AheadTranscript(recording, slow, poll_seconds=0.01)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.start()
    assert running.wait(5)
    threading.Timer(0.05, go_on.set).start()
    assert [segment.text for segment in live.finish()] == ["word"]
    assert len(words.heard) == 1


def engine(model: str | None):
    made = FakeTranscriber()
    made.config = SimpleNamespace(model=model)
    made.transcribe_samples = lambda _mono: []
    return made


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        *(("small.en", True), ("large-v3-turbo", True), ("parakeet-tdt-0.6b-v3", True)),
        *((nano.MODEL, False), (qwen.MODEL, False), (None, False)),
    ],
)
def test_only_models_compared_this_way_hear_ahead(model, expected) -> None:
    assert suits(engine(model)) is expected
    assert suits(FakeTranscriber()) is False  # an engine that doesn't say what it is


@pytest.mark.parametrize(
    ("mode", "model", "expected"),
    [
        ("dictation", "small.en", AheadTranscript),
        ("command", "small.en", AheadTranscript),
        ("dictation", nano.MODEL, LiveTranscript),
        ("note", "small.en", LiveTranscript),  # nobody waits for a note
        ("meeting", "small.en", LiveTranscript),
    ],
)
def test_which_recordings_hear_ahead(tmp_path, monkeypatch, mode, model, expected) -> None:
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = engine(model)
    monkeypatch.setattr(instance, "_meeting_engine", lambda: (instance.transcriber, None))
    instance.handle({"command": "start", "mode": mode})
    try:
        assert type(instance.active.live) is expected
    finally:
        instance.handle({"command": "cancel"})
