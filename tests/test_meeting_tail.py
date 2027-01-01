"""A meeting can recover speech after an untimed recognizer stops writing early."""

import wave
from pathlib import Path

import numpy as np
import pytest

from talkies.live import LiveTranscript

RATE = 16000
FIRST = [(0.0, 5.0, "We discussed the release.")]


def meeting(
    tmp_path, first=FIRST, *, seconds=12.0, speech=None, reply=None, cancel_at=None, **options
):
    calls = []
    detected = []
    mono = np.full(round(seconds * RATE), 0.1, dtype=np.float32)

    def transcribe(samples):
        calls.append(samples.copy())
        if len(calls) == 1:
            if cancel_at == "first":
                live.cancel()
            return first
        if cancel_at == "retry":
            live.cancel()
        if isinstance(reply, Exception):
            raise reply
        if reply is not None:
            return reply
        duration = len(samples) / RATE
        offset = seconds - duration
        # The retry can include the end of the original line for context. Its new words
        # begin after that line, whatever lead-in the implementation chooses.
        return [(max(0.0, 5.0 - offset), duration, "Please wait for approval.")]

    def detector(samples, rate):
        detected.append(samples.copy())
        assert rate == RATE
        if cancel_at == "detector":
            live.cancel()
        if isinstance(speech, Exception):
            raise speech
        return [(0.0, len(samples) / rate)] if speech is None else speech

    live = LiveTranscript(
        Path(tmp_path) / "meeting.wav",
        transcribe,
        speech=detector,
        **({"meeting": True} | options),
    )
    return live, mono, calls, detected


@pytest.mark.parametrize("options", [{}, {"meeting": False, "retry_tail": True}])
def test_a_meeting_or_import_recovers_speech_after_an_untimed_line_ends_early(tmp_path, options):
    live, mono, calls, detected = meeting(tmp_path, **options)
    found = live._heard(mono)

    assert found[:1] == FIRST
    assert [str(line[2]) for line in found] == [
        "We discussed the release.",
        "Please wait for approval.",
    ]
    assert len(calls) == 2 and detected
    assert 7.0 <= len(calls[1]) / RATE <= 9.0
    assert all(0.0 <= start < end <= 12.0 for start, end, *_ in found)
    assert found[1][0] >= FIRST[-1][1]
    assert live.healthy


@pytest.mark.parametrize("speech", [[], [(0.0, 0.5)], [(0.0, 1.0)]])
def test_a_tail_without_enough_detected_speech_keeps_the_first_pass(tmp_path, speech):
    live, mono, calls, _detected = meeting(tmp_path, speech=speech)

    assert live._heard(mono) == FIRST
    assert len(calls) == 1 and live.healthy


def test_a_short_tail_is_left_alone(tmp_path):
    live, mono, calls, detected = meeting(tmp_path, seconds=7.0)

    assert live._heard(mono) == FIRST
    assert len(calls) == 1 and detected == []


def test_silence_after_the_last_line_is_left_alone(tmp_path):
    live, mono, calls, _detected = meeting(tmp_path, speech=[])
    mono[5 * RATE :] = 0

    assert live._heard(mono) == FIRST
    assert len(calls) == 1


def test_dictation_and_notes_keep_their_existing_recognition(tmp_path):
    live, mono, calls, detected = meeting(tmp_path, meeting=False)

    assert live._heard(mono) == FIRST
    assert len(calls) == 1 and detected == []


def test_word_timed_results_keep_the_existing_recovery_path(tmp_path):
    first = [(0.0, 5.0, "We discussed the release.", [0.0, 0.8, 1.4, 2.0])]
    live, mono, calls, detected = meeting(tmp_path, first=first)

    assert live._heard(mono) == first
    assert len(calls) == 1 and detected == []


def test_an_explicit_hole_filler_owns_recovery(tmp_path):
    filled = []

    def fill(samples):
        filled.append(len(samples))
        return []

    live, mono, calls, _detected = meeting(tmp_path, fill_holes=fill)

    assert live._heard(mono) == FIRST
    assert len(calls) == 1 and filled


def test_an_empty_first_pass_does_not_start_tail_recovery(tmp_path):
    live, mono, calls, detected = meeting(tmp_path, first=[])

    assert live._heard(mono) == []
    assert len(calls) == 1 and detected == []


def test_a_failed_speech_check_keeps_the_first_pass(tmp_path):
    live, mono, calls, detected = meeting(tmp_path, speech=RuntimeError("detector failed"))

    assert live._heard(mono) == FIRST
    assert len(calls) == 1 and detected and live.healthy


def test_a_failed_tail_retry_keeps_the_first_pass(tmp_path):
    live, mono, calls, _detected = meeting(tmp_path, reply=RuntimeError("recognizer failed"))

    assert live._heard(mono) == FIRST
    assert len(calls) == 2 and live.healthy


@pytest.mark.parametrize("reply", [[], [(0.0, 7.0, "Yes.")], [(0.0, 7.0, FIRST[0][2])]])
def test_empty_tiny_or_repeated_retry_text_is_not_appended(tmp_path, reply):
    live, mono, calls, _detected = meeting(tmp_path, reply=reply)

    assert live._heard(mono) == FIRST
    assert len(calls) == 2 and live.healthy


@pytest.mark.parametrize("stage", ["before", "first", "detector", "retry"])
def test_cancellation_stops_recovery_and_keeps_the_first_pass(tmp_path, stage):
    live, mono, calls, _detected = meeting(tmp_path, cancel_at=stage)
    if stage == "before":
        live.cancel()

    assert live._heard(mono) == FIRST
    assert len(calls) == (2 if stage == "retry" else 1)


def test_finish_recovers_the_last_chunk_after_stopping_the_worker(tmp_path):
    live, mono, calls, _detected = meeting(tmp_path, chunk_seconds=20)
    with wave.open(str(live.path), "wb") as handle:
        handle.setparams((1, 2, RATE, 0, "NONE", ""))
        handle.writeframes((mono * 32767).astype("<i2").tobytes())

    found = live.finish()

    assert live._stop.is_set() and live.healthy
    assert [line.text for line in found] == [FIRST[0][2], "Please wait for approval."]
    assert len(calls) == 2


def test_a_pass_requested_without_retries_stays_single_pass(tmp_path):
    live, mono, calls, detected = meeting(tmp_path)

    assert live._heard(mono, again=False) == FIRST
    assert len(calls) == 1 and detected == []


@pytest.mark.parametrize("reply", ["Thank you.", "Thank you very much.", "Uh huh.", "[Noise]"])
def test_a_retry_does_not_turn_background_noise_into_a_signoff(tmp_path, reply):
    live, mono, _, _ = meeting(tmp_path, reply=[(0.5, 3.0, reply)])
    assert live._heard(mono) == FIRST


def test_repeated_phrase_after_a_pause_is_kept(tmp_path):
    live, mono, _, _ = meeting(tmp_path, reply=[(2.0, 5.0, FIRST[0][2])])
    found = live._heard(mono)
    assert [s[2] for s in found] == [FIRST[0][2], FIRST[0][2]]
    assert found[1][0] > found[0][1]


def test_do_not_trim_a_real_repeated_prefix(tmp_path):
    first = [(0.0, 5.0, "We deploy on Friday.")]
    live, mono, _, _ = meeting(tmp_path, first=first, reply=[(0, 6, "On Friday we deploy.")])
    assert live._heard(mono)[1][2] == "On Friday we deploy."


def test_selected_meeting_engine_with_untimed_whisper_clips_padding(tmp_path):
    from talkies.daemon import MeetingEngine, _careful
    from talkies.live import speech_finder

    class Whisper:
        calls = 0

        def load(self):
            pass

        def transcribe_samples(self, audio):
            self.calls += 1
            return FIRST if self.calls == 1 else [(0, len(audio) / RATE, "Send the results.")]

        def speech(self, audio, rate):
            return [(0, len(audio) / rate)]

    model = Whisper()
    engine = MeetingEngine(model, None)
    live = LiveTranscript(
        tmp_path / "meeting.wav",
        engine.transcribe_words,
        fill_holes=_careful(engine),
        speech=speech_finder(engine),
        meeting=True,
    )
    heard = live._heard(np.ones(12 * RATE, dtype=np.float32))
    assert heard == FIRST + [(5, 12, "Send the results.")]
    assert model.calls == 2
