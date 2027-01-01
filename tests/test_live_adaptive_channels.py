"""Adaptive meeting decoding must earn the extra recognition pass from the audio."""

from collections import Counter

import numpy as np
import pytest

from talkies.live import LiveTranscript, pause_interruptions

RATE = 16000


def audio(seed=30, seconds=4):
    return np.random.default_rng(seed).normal(0, 0.08, (seconds * RATE, 2)).astype("float32")


def recorder(tmp_path, *, adaptive=True, meeting=True, by_channel=False, speech=None):
    calls = []

    def transcribe(samples):
        calls.append(samples.copy())
        return [(0.0, len(samples) / RATE, f"heard {len(calls)}")]

    live = LiveTranscript(
        tmp_path / "meeting.wav",
        transcribe,
        adaptive_channels=adaptive,
        by_channel=by_channel,
        meeting=meeting,
        speech=speech or (lambda mono, rate: [(0.0, len(mono) / rate)]),
    )
    live._format = (44, 2, RATE)
    return live, calls


def test_independent_overlap_uses_both_channels_once(tmp_path):
    live, calls = recorder(tmp_path)
    chunk = audio()
    before = chunk.copy()
    live._transcribe_chunk(chunk, 10)
    assert len(calls) == 2
    np.testing.assert_array_equal(calls[0], chunk[:, 0])
    np.testing.assert_array_equal(calls[1], chunk[:, 1])
    np.testing.assert_array_equal(chunk, before)
    assert live.adaptive_chunks == 1
    assert {line.speaker for line in live.segments()} == {"you", "them"}


@pytest.mark.parametrize("adaptive,meeting", [(False, True), (True, False)])
def test_existing_mixed_recordings_still_use_one_pass(tmp_path, adaptive, meeting):
    live, calls = recorder(tmp_path, adaptive=adaptive, meeting=meeting)
    live._transcribe_chunk(audio(), 0)
    assert len(calls) == 1
    assert live.adaptive_chunks == 0


def test_manual_separate_channels_keeps_priority(tmp_path):
    live, calls = recorder(tmp_path, by_channel=True)
    chunk = audio()
    chunk[:, 1] = chunk[:, 0]
    live._transcribe_chunk(chunk, 0)
    assert len(calls) == 2
    assert live.adaptive_chunks == 0


def test_mono_recordings_never_get_a_second_pass(tmp_path):
    live, calls = recorder(tmp_path)
    live._format = (44, 1, RATE)
    live._transcribe_chunk(audio()[:, :1], 0)
    assert len(calls) == 1


def test_taking_turns_and_brief_clicks_do_not_get_a_second_pass(tmp_path):
    live, calls = recorder(tmp_path)
    chunk = audio()
    chunk[: 2 * RATE, 1] = 0
    chunk[2 * RATE :, 0] = 0
    chunk[RATE : RATE + 320, 1] = 0.1  # a 20 ms click
    live._transcribe_chunk(chunk, 0)
    assert len(calls) == 1


def test_noise_without_speech_does_not_get_a_second_pass(tmp_path):
    live, calls = recorder(tmp_path, speech=lambda mono, rate: [])
    live._transcribe_chunk(audio(), 0)
    assert len(calls) == 1
    assert live.adaptive_chunks == 0


def test_failed_speech_check_keeps_a_usable_mixed_transcript(tmp_path):
    def broken(mono, rate):
        raise RuntimeError("detector unavailable")

    live, calls = recorder(tmp_path, speech=broken)
    live._transcribe_chunk(audio(), 0)
    assert len(calls) == 1
    assert live.segments()[0].text == "heard 1"
    assert live.adaptive_chunks == 0
    assert live.error is None


def test_silent_chunks_do_not_reach_the_recognizer(tmp_path):
    live, calls = recorder(tmp_path, speech=lambda mono, rate: [])
    live._transcribe_chunk(np.zeros((RATE, 2), dtype="float32"), 0)
    assert calls == []
    assert live.silent_chunks == 1


@pytest.mark.parametrize(
    "level,delay,reverb", [(0.3, 0.155, 0), (-0.3, 0.225, 0), (0.3, 0.155, 0.15)]
)
def test_delayed_echo_keeps_this_and_later_chunks_mixed(tmp_path, level, delay, reverb):
    live, calls = recorder(tmp_path)
    chunk = audio()
    frames = round(delay * RATE)
    chunk[:, 0] = 0
    chunk[frames:, 0] = chunk[:-frames, 1] * level
    if reverb:
        second = frames + round(0.035 * RATE)
        chunk[second:, 0] += chunk[:-second, 1] * reverb
    live._transcribe_chunk(chunk, 0)
    assert len(calls) == 1
    assert live.adaptive_echo is True
    live._transcribe_chunk(audio(seed=40), 4)
    assert len(calls) == 2
    assert live.adaptive_chunks == 0


def interrupted(tmp_path, *, pause=True, times=True, by_channel=False):
    live, _ = recorder(tmp_path, by_channel=by_channel)
    chunk = audio(seconds=6)
    if pause:
        chunk[round(2.4 * RATE) : round(2.9 * RATE), 0] = 0
    first = (0.0, 5.5, "The budget is fifteen thousand dollars")
    reply = (1.2, 3.4, "Fifty or fifteen")
    if times:
        first += ([0.1, 0.4, 0.8, 1.2, 3.5, 4.2],)
        reply += ([1.3, 1.8, 2.0],)
    results = iter([[first], [reply]])
    live._transcribe = lambda mono: next(results)
    live._transcribe_chunk(chunk, 20)
    return live.segments()


def test_an_interruption_separates_a_reply_from_the_answer_only_at_a_timed_pause(tmp_path):
    lines = interrupted(tmp_path)
    assert [line.text for line in lines] == [
        "The budget is fifteen",
        "Fifty or fifteen",
        "thousand dollars",
    ]
    assert [line.speaker for line in lines] == ["you", "them", "you"]
    assert lines[2].start == 23.5
    assert lines[2].end == 25.5
    assert lines[2].words == (23.5, 24.2)
    assert lines[0].end < lines[2].start
    assert Counter(" ".join(line.text for line in lines).split()) == Counter(
        ["The", "budget", "is", "fifteen", "thousand", "dollars", "Fifty", "or", "fifteen"]
    )


@pytest.mark.parametrize("kwargs", [{"pause": False}, {"times": False}, {"by_channel": True}])
def test_uncertain_times_and_manual_channel_mode_preserve_whole_lines(tmp_path, kwargs):
    lines = interrupted(tmp_path, **kwargs)
    assert [line.text for line in lines] == [
        "The budget is fifteen thousand dollars",
        "Fifty or fifteen",
    ]


@pytest.mark.parametrize("times", [[0.1], [0.1, 3.5, float("nan")], [0.1, 3.5, 1.0]])
def test_invalid_word_times_never_split_a_line(times):
    chunk = audio()
    chunk[2 * RATE : 3 * RATE, 0] = 0
    ours = [(0.0, 4.0, "first then last", times)]
    theirs = [(1.5, 3.5, "interrupt", [1.6])]
    result = pause_interruptions(ours, theirs, chunk, RATE)
    assert result[0] == ours
    assert result[1] == theirs
