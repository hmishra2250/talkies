"""A dictation transcribed whole at each pause, so that it is ready when the key is let go."""

from __future__ import annotations

import threading

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header
from test_whole import Loud, Speaks, _started

from talkies import whole
from talkies.live import LiveTranscript
from talkies.whole import ReadyAtPauses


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


def quick(seconds: float) -> float:
    return 0.001 * seconds


def dictating(path, transcribe=None, **options) -> tuple[ReadyAtPauses, Words]:
    words = transcribe or Words()
    live = ReadyAtPauses(path, words, options.pop("expected", quick), **options)
    live._rest_until = float("-inf")
    return live, words


def step(live: ReadyAtPauses) -> None:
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
    assert live.way == "ready"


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
    assert live.way != "ready"


@pytest.mark.parametrize("before", [0.0, 0.1, 0.5])
@pytest.mark.parametrize("after", [0.0, 0.1])  # 0: cut off by the key
@pytest.mark.parametrize(("seconds", "level"), [(0.07, 0.3), (0.07, 0.01), (0.12, 0.007)])
def test_a_short_last_word_is_never_lost(recording, before, after, seconds, level) -> None:
    """ "It" or "no" after the pause, even as soft as a whisper beside the rest."""

    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, np.concatenate((silence(before), tone(seconds, level), silence(after))))
    assert [segment.text for segment in live.finish()] == ["word", "word"]
    assert len(words.heard) == 2 and live.way != "ready"


def test_a_soft_last_word_after_a_breath_is_not_lost(recording) -> None:
    """The breath makes the pause louder; twice as loud as that would hide the word."""

    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.1), tone(0.1, 0.0085), silence(0.1))))
    step(live)
    assert len(words.heard) == 1
    append(recording, np.concatenate((silence(0.1), tone(0.15, 0.014), silence(0.1))))
    live.finish()
    assert len(words.heard) == 2


@pytest.mark.parametrize("at", [0.0, 0.2])  # seconds before the end
@pytest.mark.parametrize(("seconds", "level"), [(0.005, 0.5), (0.02, 0.3), (0.05, 0.05)])
def test_the_click_of_the_key_coming_up_does_not_cost_the_early_result(
    recording, at, seconds, level
) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, np.concatenate((silence(0.2), tone(seconds, level), silence(at))))
    assert [segment.text for segment in live.finish()] == ["word"]
    assert words.heard == [2.3] and live.way == "ready"


def test_a_click_in_a_pause_is_not_another_pause(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    step(live)
    append(recording, np.concatenate((tone(0.02), silence(0.4))))
    step(live)
    assert words.heard == [2.3]


def test_a_microphone_s_offset_is_not_a_sound(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), silence(0.3))) + 0.02)
    step(live)
    append(recording, silence(0.3) + 0.02)
    live.finish()
    assert words.heard == [2.3] and live.way == "ready"


def test_a_room_s_noise_is_still_a_pause(recording) -> None:
    noise = np.random.default_rng(1).normal(0, 0.002, RATE).astype(np.float32)
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(2), noise[:4800])))
    step(live)
    append(recording, noise[4800:9600])
    live.finish()
    assert len(words.heard) == 1
    assert live.way == "ready"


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
    monkeypatch.setattr("talkies.whole.time.monotonic", lambda: now[0])

    def slow(mono: np.ndarray) -> list[tuple[float, float, str]]:
        now[0] += 1.5
        return words(mono)

    words = Words()
    live = ReadyAtPauses(recording, slow, quick)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.step()
    append(recording, np.concatenate((tone(1), silence(0.3))))
    now[0] += 1.0
    live.step()
    assert len(words.heard) == 1
    now[0] += 2.5
    live.step()
    assert len(words.heard) == 2


def test_what_was_said_long_ago_is_fixed_in_a_pause_already_heard(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(20), silence(0.3))))
    step(live)
    assert live.segments() == []  # 12 seconds have gathered, and it is still transcribed whole
    append(recording, tone(5))
    step(live)  # 25: what came before the pause is a piece, and not transcribed again
    assert words.heard == [20.3]
    assert [(s.start, s.end) for s in live.segments()] == [(0.0, 20.0)]
    append(recording, silence(0.3))
    live._expected = lambda _seconds: None  # leave the whole recording out of it
    segments = live.finish()
    assert [round(s.start, 1) for s in segments] == [0.0, 20.3]
    assert words.heard == [20.3, 5.4]  # a tenth of a second of the pause, then the rest
    assert live.seams == [1]


def test_without_a_pause_a_piece_is_cut_where_it_is_quietest(recording) -> None:
    live, words = dictating(recording)
    append(recording, np.concatenate((tone(22), tone(0.1, 0.02), tone(4))))
    step(live)
    assert words.heard == [pytest.approx(22.05, abs=0.06)]


def test_more_said_is_transcribed_with_all_before_it_or_alone(recording, tmp_path) -> None:
    """With what came before when that fits the budget, else from the pause on."""

    def said(path, each: float) -> tuple[ReadyAtPauses, list[float]]:
        path.write_bytes(wav_header(1))
        live, words = dictating(path, expected=lambda seconds: each * seconds)
        append(path, np.concatenate((tone(10), silence(0.3))))
        step(live)
        append(path, tone(1))
        assert [round(s.start, 1) for s in live.finish()] == [0.0, 10.3]
        return live, words.heard

    live, heard = said(recording, 0.001)
    assert heard == [10.3, 11.3] and live.way == "whole" and live.seams == []
    live, heard = said(tmp_path / "slow.wav", 0.1)
    assert heard == [10.3, 1.1] and live.way == "pieces" and live.seams == [1]


def test_short_pauses_do_not_drain_the_battery(recording) -> None:
    """All the passes together stay within what was allowed them, however often someone stops."""

    live, words = dictating(recording)
    for _ in range(18):
        append(recording, np.concatenate((tone(1), silence(0.3))))
        step(live)
    in_pieces = 23.4 + 2 * whole.OVERHEAD
    spent = sum(seconds + whole.OVERHEAD for seconds in words.heard)
    assert 1 < len(words.heard) < 18
    assert spent <= whole.EXTRA * in_pieces


def test_cancelled_while_a_pass_runs(recording) -> None:
    running, go_on = threading.Event(), threading.Event()

    def slow(_mono: np.ndarray) -> list[tuple[float, float, str]]:
        running.set()
        assert go_on.wait(5)
        return [(0.0, 1.0, "word")]

    live = ReadyAtPauses(recording, slow, quick, poll_seconds=0.01)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.start()
    assert running.wait(5)
    threading.Timer(0.05, go_on.set).start()
    live.cancel()
    assert not live._thread.is_alive()
    assert live.segments() == [] and live.healthy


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
    assert live.passes > 0


def test_silence_is_no_words(recording) -> None:
    live, words = dictating(recording)
    append(recording, silence(3))
    step(live)
    assert live.finish() == []
    assert words.heard == []


def test_a_model_that_fails_leaves_the_file_to_be_transcribed_whole(recording) -> None:
    def broken(_mono):
        raise RuntimeError("no GPU")

    live = ReadyAtPauses(recording, broken, quick, poll_seconds=0.01)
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

    live = ReadyAtPauses(recording, slow, quick, poll_seconds=0.01)
    append(recording, np.concatenate((tone(2), silence(0.3))))
    live.start()
    assert running.wait(5)
    threading.Timer(0.05, go_on.set).start()
    assert [segment.text for segment in live.finish()] == ["word"]
    assert len(words.heard) == 1


# ---- through the service ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def linux(monkeypatch) -> None:
    monkeypatch.setattr(whole, "IS_MACOS", False)


def test_on_a_mac_it_is_not_offered_and_means_whole(tmp_path, monkeypatch) -> None:
    from test_service import service

    instance = service(tmp_path / "linux", monkeypatch)
    assert "pauses" in instance.option_choices("dictation_text")
    monkeypatch.setattr(whole, "IS_MACOS", True)
    assert instance.option_choices("dictation_text") == ["pieces", "whole"]
    with pytest.raises(ValueError, match="isn’t available on this computer"):
        instance.set_option("dictation_text", "pauses")
    instance = _started(tmp_path / "mac", monkeypatch, way="pauses")  # set by hand
    try:
        assert type(instance.active.live) is whole.WholeTranscript
    finally:
        instance.handle({"command": "cancel"})


def test_the_setting_starts_it_for_a_dictation_only(tmp_path, monkeypatch) -> None:
    for mode, kind in (("dictation", ReadyAtPauses), ("meeting", LiveTranscript)):
        instance = _started(tmp_path / mode, monkeypatch, mode=mode, way="pauses")
        try:
            assert type(instance.active.live) is kind
        finally:
            instance.handle({"command": "cancel"})


def test_what_was_ready_is_pasted(tmp_path, monkeypatch) -> None:
    class Pauses(Loud):
        def start(self, path, **options) -> None:
            super().start(path, **options)
            path.write_bytes(wav_header(1))
            append(path, np.concatenate((tone(16), silence(0.5))))

    given: list[float] = []

    class Counts(Speaks):
        def transcribe_samples(self, mono):
            given.append(round(len(mono) / RATE, 1))
            return super().transcribe_samples(mono)

    monkeypatch.setattr("test_whole.Loud", Pauses)
    monkeypatch.setattr("test_whole.Speaks", Counts)
    instance = _started(tmp_path, monkeypatch, way="pauses")
    instance.active.live.step()
    instance.handle({"command": "stop"})
    assert given == [16.5] and instance.injector.value.lower() == "whole"
