"""Whole file Whisper can timestamp just a few words as an entire decoder window."""

from types import SimpleNamespace

import numpy as np
import pytest
from faster_whisper import vad

from talkies.config import TranscriptionConfig
from talkies.transcriber import Transcriber

RATE = 16000


def line(a, b, text):
    return SimpleNamespace(start=a, end=b, text=text, no_speech_prob=0.01, avg_logprob=-0.24)


FIRST = [line(0, 5, "First."), line(5, 30, "Our total revenue"), line(30, 40, "Next.")]
REST = "Our total revenue grew by almost twice the expected amount this year."


def check(monkeypatch, *, first=FIRST, extra=None, spans=None, seconds=40, **config):
    engine = Transcriber(TranscriptionConfig(model="small.en", **config))
    samples = np.zeros(seconds * RATE, dtype=np.float32)
    calls = []
    checks = []

    def detect(part):
        checks.append(len(part))
        return spans if spans is not None else [{"start": RATE, "end": len(part)}]

    def recognize(part, **options):
        calls.append((len(part), options))
        reply = first if len(calls) == 1 else extra
        if isinstance(reply, Exception):
            raise reply
        return iter(reply() if callable(reply) else reply or []), SimpleNamespace(
            language=options["language"]
        )

    monkeypatch.setattr(vad, "get_speech_timestamps", detect)
    engine._model = SimpleNamespace(transcribe=recognize)
    results = engine.transcribe_samples(samples)
    return results, calls, checks


def original(rows=FIRST):
    return [(r.start, r.end, r.text) for r in rows]


def test_retry_a_sparse_window_keeps_its_position_and_neighbours(monkeypatch):
    out, calls, checks = check(monkeypatch, extra=[line(0, 28, REST)])
    assert out == [(0, 5, "First."), (6, 30, REST), (30, 40, "Next.")]
    assert checks == [25 * RATE]
    assert [n for n, _ in calls] == [40 * RATE, 24 * RATE]
    assert calls[0][1]["vad_filter"]
    assert calls[1][1]["language"] == "en"


def test_keep_separate_speech_intervals_on_the_original_clock(monkeypatch):
    first = [line(8, 48, "Our total revenue")]
    spans = [{"start": 0, "end": 12 * RATE}, {"start": 30 * RATE, "end": 40 * RATE}]
    out, calls, _ = check(
        monkeypatch, first=first, extra=[line(0, 15, REST)], spans=spans, seconds=180
    )
    # A looping decoder returned the same text in two distant intervals.
    assert out == original(first)
    assert len(calls) <= 3


@pytest.mark.parametrize("config", [{"language": "ja"}, {"vad_filter": False}])
def test_other_languages_and_explicitly_disabled_voice_detection_do_not_retry(monkeypatch, config):
    out, calls, checks = check(monkeypatch, **config)
    assert out == original()
    assert len(calls) == 1 and not checks


@pytest.mark.parametrize(
    "reply",
    [
        [],
        RuntimeError("private transcript"),
        [line(0, 25, "Thank you.")],
        [line(0, 20, "Our net income grew by almost twice the expected amount this year.")],
        [line(0, 20, "Our total revenue grew.")],
    ],
)
def test_failed_or_unconvincing_retries_leave_the_first_pass_intact(monkeypatch, reply, caplog):
    out, calls, _ = check(monkeypatch, extra=reply)
    assert out == original() and len(calls) == 2
    assert "private transcript" not in caplog.text


def test_real_silence_does_not_reach_the_recognizer_a_second_time(monkeypatch):
    out, calls, checks = check(monkeypatch, spans=[{"start": 0, "end": 2 * RATE}])
    assert out == original() and len(calls) == 1 and checks


def test_no_extra_work_for_a_single_window_or_an_ordinary_sentence(monkeypatch):
    for seconds, first in [(25, [line(0, 25, "Short utterance.")]), (60, [line(10, 20, REST)])]:
        out, calls, checks = check(monkeypatch, first=first, seconds=seconds)
        assert out == original(first) and len(calls) == 1 and not checks


def test_a_runaway_retry_is_bounded(monkeypatch):
    first = [line(t, t + 20, f"We will cover {t}") for t in range(0, 100, 20)]
    out, calls, _ = check(monkeypatch, first=first, extra=[line(0, 20, REST)], seconds=100)
    assert len(calls) == 2
    assert out[1:] == original(first[1:])


def test_intervals_retain_clock_time_and_later_repetitions(monkeypatch):
    first = [line(3, 63, "We said")]
    spans = [{"start": a * RATE, "end": (a + 8) * RATE} for a in [1, 24, 46]]
    phrases = iter(["We said thank you.", "Please open the next meeting.", "We said thank you."])
    out, calls, _ = check(
        monkeypatch,
        first=first,
        extra=lambda: [line(0, 12, next(phrases))],
        spans=spans,
        seconds=300,
    )
    assert len(calls) == 4
    assert [(a, b) for a, b, _ in out] == [(4, 12), (27, 35), (49, 57)]


def test_failure_reports_phase_without_the_model_message(monkeypatch, caplog):
    out, _, _ = check(monkeypatch, extra=RuntimeError("private transcript"))
    assert out == original()
    assert "recognition (RuntimeError)" in caplog.text and "private transcript" not in caplog.text
