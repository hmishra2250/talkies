"""Low recording levels in live meetings must not defeat the speech detector."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header

from talkies.daemon import _transcribe_again
from talkies.live import LiveTranscript


def _meeting(tmp_path, speech, *, channels=1, **options):
    path = tmp_path / "quiet.wav"
    path.write_bytes(wav_header(channels))
    heard = []

    def transcribe(audio):
        heard.append(audio.copy())
        return [(0, len(audio) / RATE, "Move the launch to Monday.")]

    return LiveTranscript(path, transcribe, speech=speech, **options), heard


def test_quiet_meeting_can_be_recognized_without_changing_audio_or_times(tmp_path):
    checked = []

    def speech(audio, rate):
        assert rate == RATE and audio.dtype == np.float32
        checked.append(audio.copy())
        return [(0.2, 1.4)]

    live, heard = _meeting(tmp_path, speech, meeting=True)
    append(live.path, tone(2, level=0.001) + 0.002)
    raw = live.path.read_bytes()
    result = live.finish()
    assert len(result) == len(heard) == len(checked) == 1
    assert (result[0].start, result[0].end) == (0, 2)
    assert np.array_equal(checked[0], heard[0])
    assert abs(heard[0].mean()) < 1e-5 and 0.01 < abs(heard[0]).max() <= 0.033
    assert live.path.read_bytes() == raw and live.silent_chunks == 0


@pytest.mark.parametrize("failure", [False, True])
def test_unconfirmed_quiet_audio_is_still_silent(tmp_path, failure, caplog):
    checked = []

    def speech(audio, rate):
        checked.append(len(audio))
        if failure:
            raise RuntimeError("private detector output")
        return []

    live, heard = _meeting(tmp_path, speech, meeting=True)
    append(live.path, tone(1, level=0.001))
    assert not live.finish() and checked == [RATE]
    assert live.healthy == (not failure) and not heard
    assert live.silent_chunks == int(not failure)
    assert "private detector output" not in caplog.text


def test_a_failed_check_of_quiet_sound_does_not_end_the_live_transcript(tmp_path):
    def speech(audio, rate):
        raise RuntimeError("detector unavailable")

    live, heard = _meeting(tmp_path, speech, meeting=True, chunk_seconds=3, max_chunk_seconds=5)
    append(live.path, tone(6, level=0.001))
    live.step()
    assert live.healthy and not live.segments()
    append(live.path, tone(6))
    live.step()
    assert live.healthy and live.segments()  # what is said next is still written down
    live.finish()
    assert not live.healthy  # and all of it is transcribed at the end, the quiet part too


@pytest.mark.parametrize("value", [0, 0.001, -0.003])
def test_zero_or_constant_input_never_starts_detection(tmp_path, value):
    live, heard = _meeting(tmp_path, lambda *_: pytest.fail("constant input"), meeting=True)
    append(live.path, silence(3) + value)
    assert not live.finish() and not heard


def test_notes_and_dictation_keep_their_original_silence_rule(tmp_path):
    live, heard = _meeting(tmp_path, lambda *_: pytest.fail("not a meeting"))
    append(live.path, tone(2, level=0.001))
    assert not live.finish() and not heard


def test_separate_tracks_only_decode_the_confirmed_side(tmp_path):
    checked = []

    def speech(audio, rate):
        checked.append(len(audio))
        return [(1, 2)] if abs(audio[rate:]).max() > 0.01 else []

    live, heard = _meeting(tmp_path, speech, meeting=True, channels=2, by_channel=True)
    soft = tone(1, level=0.001)
    append(live.path, np.r_[soft, silence(1)], np.r_[silence(1), soft])
    result = live.finish()
    assert len(heard) == 1 and checked == [2 * RATE, 2 * RATE]
    assert [s.speaker for s in result] == ["them"]
    assert not np.any(heard[0][:RATE]) or abs(heard[0][:RATE]).max() < 1e-5


def test_no_detector_calls_on_every_display_poll_or_loud_speech(tmp_path):
    checks = []

    def speech(audio, rate):
        checks.append(len(audio))
        return [(0, 1)]

    live, heard = _meeting(tmp_path, speech, meeting=True, preview=lambda audio: [])
    live.display_segments()
    append(live.path, tone(4, level=0.001))
    for _ in range(10):
        live.step()
    assert not checks and not heard
    append(live.path, tone(2))
    live.finish()
    assert not checks and len(heard) == 1


@pytest.mark.parametrize("failure", [False, True])
def test_retry_with_a_quiet_second_turn_preserves_both_or_falls_back(tmp_path, failure):
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(1))
    append(path, np.r_[tone(2), tone(2, level=0.001)])
    item = {
        "mode": "meeting",
        "metadata_json": json.dumps({"segments": [{}], "pauses": [{"at": 2}]}),
    }
    turns = iter(["When?", "Today."])

    def speech(audio, rate):
        if failure:
            raise RuntimeError("detector unavailable")
        return [(0, 2)]

    engine = SimpleNamespace(
        backend="test",
        speech=speech,
        transcribe_samples=lambda audio: [(0, 2, next(turns))],
        transcribe=lambda path: ("Whole file.", {}),
    )
    text, metadata = _transcribe_again(engine, path, item)
    if failure:
        assert text == "Whole file."
    else:
        assert text == "When? Today."
        assert len(metadata["segments"]) == 2
