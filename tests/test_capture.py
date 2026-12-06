import os
import struct
import threading
import time
import wave

import pytest

from talkies import audio, capture, systap
from talkies.audio import AudioError, AudioRecorder, make_recorder, recorder_kind, tail_level
from talkies.capture import Mixer, PipeSource, PyAVRecorder, WavWriter
from talkies.config import AudioConfig
from talkies.live import wav_data_offset


def _pcm(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


# ---- choosing a recorder ----------------------------------------------------------------------


def test_the_ffmpeg_binary_records_where_there_is_one() -> None:
    def which(_name):
        return "/opt/homebrew/bin/ffmpeg"

    assert recorder_kind(AudioConfig(), environ={}, which=which, macos=True) == "ffmpeg"
    assert recorder_kind(AudioConfig(), environ={}, which=which, macos=False) == "ffmpeg"


def test_a_mac_without_ffmpeg_records_with_pyav() -> None:
    def which(_name):
        return None

    assert recorder_kind(AudioConfig(), environ={}, which=which, macos=True) == "pyav"
    # Linux has no avfoundation: it keeps the binary (and its "ffmpeg is required" error).
    assert recorder_kind(AudioConfig(), environ={}, which=which, macos=False) == "ffmpeg"


def test_the_recorder_can_be_chosen_for_testing() -> None:
    def which(_name):
        return "/opt/homebrew/bin/ffmpeg"

    environ = {"TALKIES_RECORDER": "pyav"}
    assert recorder_kind(AudioConfig(), environ=environ, which=which, macos=True) == "pyav"
    config = AudioConfig(recorder="ffmpeg")
    assert recorder_kind(config, environ={}, which=lambda _n: None, macos=True) == "ffmpeg"
    # The environment wins over the config file; an unknown value means automatic.
    environ = {"TALKIES_RECORDER": "PyAV"}
    assert recorder_kind(config, environ=environ, which=which, macos=True) == "pyav"
    environ = {"TALKIES_RECORDER": "sox"}
    assert recorder_kind(AudioConfig(), environ=environ, which=which, macos=True) == "ffmpeg"


def test_make_recorder_builds_the_chosen_one(monkeypatch) -> None:
    monkeypatch.setenv("TALKIES_RECORDER", "pyav")
    assert isinstance(make_recorder(AudioConfig()), PyAVRecorder)
    monkeypatch.setenv("TALKIES_RECORDER", "ffmpeg")
    recorder = make_recorder(AudioConfig())
    assert type(recorder) is AudioRecorder


def test_loopback_devices_are_listed_without_ffmpeg(monkeypatch) -> None:
    def no_ffmpeg(*_args, **_kwargs):
        raise FileNotFoundError("ffmpeg")

    listing = (
        "[AVFoundation indev] AVFoundation video devices:\n"
        "[AVFoundation indev] [0] FaceTime HD Camera\n"
        "[AVFoundation indev] AVFoundation audio devices:\n"
        "[AVFoundation indev] [0] MacBook Air Microphone\n"
        "[AVFoundation indev] [1] BlackHole 2ch\n"
    )
    monkeypatch.setattr(capture, "avfoundation_listing", lambda: listing)
    devices = audio.avfoundation_audio_devices(no_ffmpeg)
    assert devices == ["MacBook Air Microphone", "BlackHole 2ch"]


# ---- the WAV ----------------------------------------------------------------------------------


def test_the_wav_grows_readably_and_is_finished_at_close(tmp_path) -> None:
    path = tmp_path / "voice.wav"
    writer = WavWriter(path, sample_rate=16000, channels=1)
    assert path.stat().st_size == 44
    assert tail_level(path, 1.0, sample_rate=16000, channels=1) == (0.0, 0.0)

    writer.write(_pcm(*([0] * 8000)))
    writer.write(_pcm(*([16384] * 8000)))  # half scale
    # Readable while it records, as the ffmpeg WAV is: by the level meter, the silence check
    # and live transcription, with the sizes still unknown.
    header = path.read_bytes()[:44]
    assert struct.unpack_from("<I", header, 4)[0] == 0xFFFFFFFF
    assert struct.unpack_from("<I", header, 40)[0] == 0xFFFFFFFF
    assert wav_data_offset(header) == (44, 1, 16000)
    peak, written = tail_level(path, 0.25, sample_rate=16000, channels=1)
    assert peak == pytest.approx(0.5)
    assert written == pytest.approx(1.0)

    writer.close()
    writer.close()  # twice is harmless (stop after a failed device)
    with wave.open(str(path)) as finished:
        assert finished.getnchannels() == 1
        assert finished.getframerate() == 16000
        assert finished.getsampwidth() == 2
        assert finished.getnframes() == 16000
    assert struct.unpack_from("<I", path.read_bytes(), 4)[0] == 36 + 32000


def test_a_meeting_is_mixed_microphone_left_speaker_right(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    writer = WavWriter(path, sample_rate=16000, channels=2)
    mixer = Mixer(writer, 2)
    mixer.push(0, _pcm(1, 2, 3))
    assert writer.data_bytes == 0  # as amerge: a frame needs both sides
    mixer.push(1, _pcm(-1, -2))
    assert writer.data_bytes == 8
    mixer.push(1, _pcm(-3, -4))
    mixer.end(1)  # the tap helper stopped: the microphone carries on against silence
    mixer.push(0, _pcm(5))
    mixer.push(0, _pcm(6))
    mixer.finish()
    writer.close()
    with wave.open(str(path)) as finished:
        frames = finished.readframes(finished.getnframes())
    # The speaker's last sample still pairs with the microphone; then its side is silence.
    assert struct.unpack("<10h", frames) == (1, -1, 2, -2, 3, -3, 5, -4, 6, 0)


def test_the_last_microphone_audio_is_kept_at_stop(tmp_path) -> None:
    writer = WavWriter(tmp_path / "meeting.wav", sample_rate=16000, channels=2)
    mixer = Mixer(writer, 2)
    mixer.push(1, _pcm(-1))
    mixer.push(0, _pcm(1, 2, 3))  # the speaker side lags behind
    mixer.finish()
    writer.close()
    with wave.open(str(tmp_path / "meeting.wav")) as finished:
        frames = finished.readframes(finished.getnframes())
    assert struct.unpack("<6h", frames) == (1, -1, 2, 0, 3, 0)


def test_the_tap_pipe_is_read_in_whole_samples() -> None:
    read_end, write_end = os.pipe()
    with os.fdopen(read_end, "rb", buffering=0) as stream:
        source = PipeSource(stream, sample_rate=16000)
        os.write(write_end, b"\x01\x00\x02")
        assert source.read() == b"\x01\x00"
        os.write(write_end, b"\x00")
        assert source.read() == b"\x02\x00"
        os.close(write_end)
        assert source.read() is None  # the helper stopped


# ---- the recorder, with fake devices -----------------------------------------------------------


class FakeDevice:
    opened: list["FakeDevice"] = []

    def __init__(self, device, *, sample_rate, channels, macos=None):
        self.device, self.sample_rate, self.channels = device, sample_rate, channels
        self.chunks = [_pcm(*([1000] * 160 * channels)) for _ in range(5)]
        self.closed = False
        FakeDevice.opened.append(self)

    def read(self):
        return self.chunks.pop(0) if self.chunks else b""

    def flush(self):
        return _pcm(*([2000] * 16 * self.channels))  # what the resampler held back

    def close(self):
        self.closed = True


@pytest.fixture
def fake_device(monkeypatch):
    FakeDevice.opened = []
    monkeypatch.setattr(capture, "DeviceSource", FakeDevice)
    return FakeDevice


def _wait_for(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


def test_a_dictation_records_in_process_and_stops_promptly(tmp_path, fake_device) -> None:
    recorder = PyAVRecorder(AudioConfig(microphone="default"))
    path = tmp_path / "dictation.wav"
    recorder.start(path)
    with pytest.raises(AudioError, match="already"):
        recorder.start(path)
    assert fake_device.opened[0].device == "default"
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    # Growing while it records, with the level meter reading it.
    assert tail_level(path, 1.0, sample_rate=16000, channels=1)[0] == pytest.approx(1000 / 32768)

    clock = time.monotonic()
    assert recorder.stop() == path
    assert time.monotonic() - clock < 0.5
    assert recorder.process is None and recorder.destination is None
    assert fake_device.opened[0].closed
    with wave.open(str(path)) as finished:
        assert finished.getnframes() == 5 * 160 + 16  # the flushed tail included
    with pytest.raises(AudioError, match="No recording"):
        recorder.stop()


def test_an_empty_recording_is_an_error(tmp_path, monkeypatch) -> None:
    class Dead(FakeDevice):
        def read(self):
            raise OSError("Input/output error")

    monkeypatch.setattr(capture, "DeviceSource", Dead)
    recorder = PyAVRecorder(AudioConfig())
    recorder.start(tmp_path / "dictation.wav")
    _wait_for(lambda: not recorder.process.running())
    with pytest.raises(AudioError, match="Input/output error"):
        recorder.stop()
    assert recorder.process is None  # the service sees the recording as over


def test_a_meeting_mixes_the_tap_helper(tmp_path, monkeypatch, fake_device) -> None:
    read_end, write_end = os.pipe()

    class Helper:
        stdout = os.fdopen(read_end, "rb", buffering=0)
        code = None

        def poll(self):
            return self.code

    helper = Helper()

    def stop(process):
        process.code = 0
        os.close(write_end)  # the helper's output ends when it is stopped

    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: tmp_path / "talkies-systap")
    monkeypatch.setattr(systap, "start", lambda _path: helper)
    monkeypatch.setattr(systap, "stop", stop)
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    path = tmp_path / "meeting.wav"
    recorder.start(path, include_system_audio=True)
    assert recorder.system_source == "tap"
    assert fake_device.opened[0].channels == 1  # each side mono, as the ffmpeg command
    os.write(write_end, _pcm(*([-500] * 400)))
    _wait_for(lambda: path.stat().st_size > 44)
    assert recorder.speaker_problem() is None
    recorder.stop()
    assert helper.code == 0 and recorder.system_tap is None
    with wave.open(str(path)) as finished:
        assert finished.getnchannels() == 2
        assert finished.getnframes() == 5 * 160 + 16
        frames = struct.unpack(f"<{finished.getnframes() * 2}h", finished.readframes(-1))
    assert frames[:2] == (1000, -500)
    assert frames[-2:] == (2000, 0)  # past the speaker side: silence on the right


def test_the_tap_helper_is_stopped_if_the_microphone_cannot_open(tmp_path, monkeypatch) -> None:
    class Helper:
        stdout = None

    stopped = []

    def refuse(*_args, **_kwargs):
        raise AudioError("Could not open the microphone")

    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: tmp_path / "talkies-systap")
    monkeypatch.setattr(systap, "start", lambda _path: Helper())
    monkeypatch.setattr(systap, "stop", stopped.append)
    monkeypatch.setattr(capture, "DeviceSource", refuse)
    recorder = PyAVRecorder(AudioConfig())
    with pytest.raises(AudioError, match="microphone"):
        recorder.start(tmp_path / "meeting.wav", include_system_audio=True)
    assert len(stopped) == 1
    assert recorder.process is None


def test_stop_does_not_hang_on_a_stuck_device(tmp_path, monkeypatch) -> None:
    release = threading.Event()

    class Stuck(FakeDevice):
        def read(self):
            if self.chunks:
                return self.chunks.pop(0)
            release.wait(5)  # a device that stopped answering
            return None

    monkeypatch.setattr(capture, "DeviceSource", Stuck)
    monkeypatch.setattr(capture, "JOIN_SECONDS", 0.2)
    recorder = PyAVRecorder(AudioConfig())
    path = tmp_path / "dictation.wav"
    recorder.start(path)
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    clock = time.monotonic()
    recorder.stop()
    assert time.monotonic() - clock < 1.0
    release.set()
    with wave.open(str(path)) as finished:
        assert finished.getnframes() >= 5 * 160
