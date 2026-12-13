import json
import struct
import wave

import pytest

from talkies.recording_health import inspect_audio


def wav(path, values, channels=1, rate=16000, width=2):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((channels, width, rate, 0, "NONE", ""))
        audio.writeframes(struct.pack("<" + "h" * len(values), *values))
    return path


@pytest.mark.parametrize(
    "value,signal,peak",
    [
        (0, "silent", None),
        (1, "quiet", -90.31),
        (327, "quiet", -40.02),
        (328, "present", -39.99),
        (-32768, "present", 0.0),
    ],
)
def test_signal_levels_are_finite_and_do_not_claim_speech(tmp_path, value, signal, peak):
    path = wav(tmp_path / "recording.wav", [value] * 16000)
    before = path.read_bytes()
    result = inspect_audio(path)
    assert result["signal"] == signal
    assert result["peak_dbfs"] == peak
    assert result["rms_dbfs"] == peak
    assert result["audio_seconds"] == 1
    assert not result["truncated"]
    assert path.read_bytes() == before
    json.dumps(result, allow_nan=False)
    assert str(path) not in str(result)


def test_one_stereo_side_with_signal_does_not_cancel_the_other(tmp_path):
    result = inspect_audio(wav(tmp_path / "stereo.wav", [16000, -16000] * 16000, channels=2))
    assert result["signal"] == "present" and result["channels"] == 2
    assert result["audio_seconds"] == 1
    assert result["rms_dbfs"] == result["peak_dbfs"]


def test_unfinished_header_counts_actual_frames_and_handles_partial_last_frame(tmp_path):
    path = wav(tmp_path / "unfinished.wav", [1000, -1000] * 32000, channels=2)
    data = bytearray(path.read_bytes())
    struct.pack_into("<I", data, 4, 0xFFFFFFFF)
    struct.pack_into("<I", data, 40, 0xFFFFFFFF)
    path.write_bytes(data[:-1])
    result = inspect_audio(path)
    assert result["signal"] == "present" and result["truncated"]
    assert result["audio_seconds"] == 31999 / 16000


def test_empty_and_unreadable_are_distinct(tmp_path):
    missing = tmp_path / "missing.wav"
    assert inspect_audio(missing)["signal"] == "unknown"
    missing.write_bytes(b"")
    assert inspect_audio(missing)["signal"] == "empty"
    assert inspect_audio(wav(tmp_path / "header.wav", []))["signal"] == "empty"
    missing.write_bytes(b"broken header")
    assert inspect_audio(missing)["signal"] == "unknown"
    unsupported = wav(tmp_path / "8bit.wav", [12] * 32, width=1)
    assert inspect_audio(unsupported)["signal"] == "unknown"


def test_long_recording_is_read_in_bounded_blocks(tmp_path, monkeypatch):
    path = wav(tmp_path / "long.wav", [1000] * 200000)
    original = wave.Wave_read.readframes
    calls = []

    def readframes(self, count):
        calls.append(count)
        return original(self, count)

    monkeypatch.setattr(wave.Wave_read, "readframes", readframes)
    result = inspect_audio(path)
    assert result["audio_seconds"] == 12.5 and len(calls) > 3
    assert max(calls) <= 65536
