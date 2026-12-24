import os
import struct
import threading
import time
import types
import wave

import numpy as np
import pytest

from talkies import audio, capture, systap
from talkies.audio import AudioError, AudioRecorder, make_recorder, recorder_kind, tail_level
from talkies.capture import Mixer, PipeSource, PyAVRecorder, WavWriter
from talkies.config import AudioConfig
from talkies.live import wav_data_offset


def _pcm(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


# ---- choosing a recorder ----------------------------------------------------------------------


def test_a_mac_records_with_talkies_own_helper_and_linux_with_ffmpeg() -> None:
    # An ffmpeg program on the Mac makes no difference: it loses a tenth of the sound there.
    assert recorder_kind(AudioConfig(), environ={}, macos=True) == "native"
    assert recorder_kind(AudioConfig(), environ={}, macos=False) == "ffmpeg"


def test_another_recorder_records_only_when_it_is_chosen() -> None:
    environ = {"TALKIES_RECORDER": "pyav"}
    assert recorder_kind(AudioConfig(), environ=environ, macos=True) == "pyav"
    config = AudioConfig(recorder="ffmpeg")
    assert recorder_kind(config, environ={}, macos=True) == "ffmpeg"
    # The environment wins over the config file; an unknown value means automatic.
    environ = {"TALKIES_RECORDER": "PyAV"}
    assert recorder_kind(config, environ=environ, macos=True) == "pyav"
    environ = {"TALKIES_RECORDER": "sox"}
    assert recorder_kind(AudioConfig(), environ=environ, macos=True) == "native"
    assert recorder_kind(AudioConfig(), environ=environ, macos=False) == "ffmpeg"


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


def test_sound_avfoundation_lost_is_silence_where_it_was(monkeypatch) -> None:
    """Ten buffers of 0.1 s of which it kept seven: the file is a second long all the same, and
    what follows a gap is where it was said."""

    clock = [100.0]
    monkeypatch.setattr(capture.time, "monotonic", lambda: clock[0])

    def source(loses: bool) -> capture.DeviceSource:
        one = object.__new__(capture.DeviceSource)
        one.began, one._heard, one.lost_seconds, one._loses = None, 0.0, 0.0, loses
        one._frame_bytes, one._rate = 2, 16000
        one._container = types.SimpleNamespace(close=lambda: None)
        one._resampler = types.SimpleNamespace(resample=lambda frame: [frame])
        frame = types.SimpleNamespace(
            samples=1600, sample_rate=16000, to_ndarray=lambda: np.full(1600, 1000, "<i2")
        )
        one._packets = iter([types.SimpleNamespace(decode=lambda: [frame])] * 7)
        return one

    def heard(one: capture.DeviceSource) -> np.ndarray:
        out = b""
        for at in (0, 1, 2, 5, 6, 8, 9):  # 3, 4 and 7 were replaced before they were read
            clock[0] = 100.0 + 0.1 * (at + 1)
            out += one.read()
        return np.frombuffer(out, "<i2")

    mac = source(True)
    pcm = heard(mac)
    assert len(pcm) == 16000 and mac.lost_seconds == pytest.approx(0.3)
    assert [bool(pcm[i * 1600 + 800]) for i in range(10)] == [
        True, True, True, False, False, True, True, False, True, True,
    ]  # fmt: skip
    assert len(heard(source(False))) == 7 * 1600  # PulseAudio's comes late, not never


def test_a_long_gap_a_microphone_fills_itself_is_not_filled_twice(tmp_path) -> None:
    """Stuck for 15 s the mixer goes on without it; DeviceSource then brings those 15 s as
    silence, and all that follows would come 15 s late."""

    def seconds(count: float, level: int) -> bytes:
        return np.full(round(count * 1000), level, "<i2").tobytes()

    path = tmp_path / "meeting.wav"
    mixer = Mixer(WavWriter(path, sample_rate=1000, channels=2), 2)
    for second in range(45):
        if second < 10 or second > 25:
            mixer.push(0, seconds(1, 7))
        elif second == 25:  # its own silence in two parts, then sound
            mixer.push(0, seconds(4, 0))
            mixer.push(0, seconds(11, 0) + seconds(1, 7))
        mixer.push(1, seconds(1, 5))
    mixer.finish()
    mixer.writer.close()
    with wave.open(str(path)) as said:
        frames = np.frombuffer(said.readframes(said.getnframes()), "<i2").reshape(-1, 2)
    assert len(frames) == 45_000 and (frames[:, 1] == 5).all()
    heard = np.flatnonzero(frames[:, 0])
    assert len(heard) == 30_000 and heard[10_000] == 25_000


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


@pytest.fixture
def no_thread(monkeypatch):
    """``no_thread(1)``: the thread of a recording's second input can't be started."""

    begin = threading.Thread.start

    def refuse(index: int) -> None:
        def start(thread) -> None:
            if thread.name == f"talkies-capture-{index}":
                raise RuntimeError("can't start new thread")
            begin(thread)

        monkeypatch.setattr(threading.Thread, "start", start)

    return refuse


def _reading() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if t.name.startswith("talkies-capture-")}


@pytest.mark.parametrize("index", [0, 1])
def test_the_microphone_is_let_go_when_an_input_gets_no_thread(
    tmp_path, monkeypatch, no_thread, index
) -> None:
    """The first input's thread already read the microphone as the second's couldn't start, and
    nothing held on to it: it stayed on until Talkies was quit."""

    microphone, call = _Script([_pcm(*([1000] * 160))], live=True), _Script([], live=True)
    others = _reading()
    no_thread(index)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        _meeting_with(tmp_path, monkeypatch, microphone, call)
    assert microphone.closed and call.closed and _reading() <= others
    with wave.open(str(tmp_path / "meeting.wav")) as begun:  # finished, whatever is in it
        assert begun.getnchannels() == 2


def test_the_tap_helper_is_stopped_when_the_call_gets_no_thread(
    tmp_path, monkeypatch, fake_device, no_thread
) -> None:
    read_end, write_end = os.pipe()
    helper, stopped = type("Helper", (), {"stdout": os.fdopen(read_end, "rb", buffering=0)})(), []
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: tmp_path / "talkies-systap")
    monkeypatch.setattr(systap, "start", lambda _path: helper)
    monkeypatch.setattr(systap, "stop", stopped.append)
    no_thread(1)
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    with pytest.raises(RuntimeError, match="can't start new thread"):
        recorder.start(tmp_path / "meeting.wav", include_system_audio=True)
    os.close(write_end)
    assert stopped == [helper] and helper.stdout.closed and fake_device.opened[0].closed
    assert recorder.process is None and recorder.system_tap is None


def test_a_pause_goes_on_when_the_microphone_gets_no_thread(
    tmp_path, fake_device, no_thread
) -> None:
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    path = tmp_path / "note.wav"
    recorder.start(path)
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    recorder.pause()
    with wave.open(str(path)) as said:
        before = said.readframes(-1)
    no_thread(0)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        recorder.resume()
    assert recorder.paused and recorder.process is None
    assert len(fake_device.opened) == 2 and all(device.closed for device in fake_device.opened)
    with wave.open(str(path)) as kept:  # what was said is still there, and readable
        assert before and kept.readframes(-1).startswith(before)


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


def test_a_microphone_slow_to_open_does_not_hold_up_the_start(tmp_path, monkeypatch) -> None:
    opens = threading.Event()

    class Headset(FakeDevice):
        def __init__(self, *args, **options):
            opens.wait(5)
            super().__init__(*args, **options)

    monkeypatch.setattr(capture, "DeviceSource", Headset)
    recorder = PyAVRecorder(AudioConfig())
    path = tmp_path / "dictation.wav"
    clock = time.monotonic()
    recorder.start(path)
    assert time.monotonic() - clock < 1.0
    assert path.stat().st_size == 44  # nothing is heard yet
    opens.set()
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    assert recorder.stop() == path


def test_a_microphone_still_opening_can_be_left_for_another(tmp_path, monkeypatch) -> None:
    opens = threading.Event()
    opened: list[FakeDevice] = []

    class Devices(FakeDevice):
        def __init__(self, device, **options):
            if device == "headset":
                opens.wait(5)
            super().__init__(device, **options)
            opened.append(self)

    monkeypatch.setattr(capture, "DeviceSource", Devices)
    recorder = PyAVRecorder(AudioConfig(microphone="headset"))
    path = tmp_path / "dictation.wav"
    recorder.start(path)
    clock = time.monotonic()
    recorder.abandon()
    assert time.monotonic() - clock < 1.0 and recorder.process is None
    recorder.config = AudioConfig(microphone="built-in")
    recorder.start(path)
    opens.set()  # the headset answers after all: its microphone is closed again, unheard
    _wait_for(lambda: len(opened) == 2 and opened[1].closed)
    assert [device.device for device in opened] == ["built-in", "headset"]
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    assert recorder.stop() == path
    with wave.open(str(path)) as finished:
        assert finished.getnframes() == 5 * 160 + 16


def test_the_microphone_chosen_at_the_start_is_the_one_opened(tmp_path, monkeypatch) -> None:
    # The service gives the recorder another configuration for one start, then its own back.
    opened: list[FakeDevice] = []

    class Devices(FakeDevice):
        def __init__(self, device, **options):
            super().__init__(device, **options)
            opened.append(self)

    monkeypatch.setattr(capture, "DeviceSource", Devices)
    late = threading.Event()
    opening = PyAVRecorder._microphone

    def slow(self, *args):
        opens = opening(self, *args)
        return lambda: late.wait(5) and opens()

    monkeypatch.setattr(PyAVRecorder, "_microphone", slow)
    recorder = PyAVRecorder(AudioConfig(microphone="headset"))
    recorder.start(tmp_path / "dictation.wav")
    recorder.config = AudioConfig(microphone="auto")
    late.set()
    _wait_for(lambda: opened)
    recorder.abandon()
    assert [device.device for device in opened] == ["headset"]


def test_a_microphone_that_fails_late_is_an_input_that_ended(tmp_path, monkeypatch) -> None:
    fails = threading.Event()

    def refuse(*_args, **_options):
        fails.wait(5)
        raise AudioError("Could not open the microphone")

    monkeypatch.setattr(capture, "DeviceSource", refuse)
    recorder = PyAVRecorder(AudioConfig())
    recorder.start(tmp_path / "dictation.wav")
    fails.set()
    _wait_for(lambda: recorder.endings)
    assert recorder.endings[0]["input"] == "microphone"
    with pytest.raises(AudioError, match="Could not open"):
        recorder.stop()


# ---- one input of a meeting ending before the other ----------------------------------------------


def _frames(path) -> tuple[int, ...]:
    with wave.open(str(path)) as finished:
        return struct.unpack(f"<{finished.getnframes() * 2}h", finished.readframes(-1))


def test_the_call_carries_on_when_the_microphone_ends_first(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    writer = WavWriter(path, sample_rate=16000, channels=2)
    mixer = Mixer(writer, 2)
    mixer.push(0, _pcm(1, 2))
    mixer.push(1, _pcm(-1))
    mixer.end(0)  # the microphone was unplugged
    mixer.push(1, _pcm(-2, -3))
    assert writer.data_bytes == 12  # written as it comes, not only at stop
    mixer.push(1, _pcm(-4))
    mixer.finish()
    writer.close()
    # The microphone's last sample still pairs with the call; then its side is silence.
    assert _frames(path) == (1, -1, 2, -2, 0, -3, 0, -4)


def test_both_sides_are_kept_at_stop_whichever_lags(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    writer = WavWriter(path, sample_rate=16000, channels=2)
    mixer = Mixer(writer, 2)
    mixer.push(0, _pcm(1))
    mixer.push(1, _pcm(-1, -2, -3))  # the microphone lags behind
    mixer.finish()
    writer.close()
    assert _frames(path) == (1, -1, 0, -2, 0, -3)


class _Script:
    """A recording input that delivers ``chunks`` (waiting for ``gate`` before the first),
    then ends: with None (end of stream), or by raising ``error``; ``live`` never ends."""

    def __init__(self, chunks, *, error=None, gate=None, live=False):
        self.chunks, self.error, self.gate, self.live = list(chunks), error, gate, live
        self.closed = False

    def read(self):
        if self.gate is not None and not self.gate.wait(2):
            return b""
        if self.chunks:
            return self.chunks.pop(0)
        if self.live:
            return b""
        if self.error is not None:
            raise self.error
        return None

    def flush(self):
        return b""

    def close(self):
        self.closed = True


def _meeting_with(tmp_path, monkeypatch, microphone, call):
    """A PyAV meeting recorded from scripted inputs, the call side on a loopback device."""

    inputs = iter([microphone, call])
    monkeypatch.setattr(capture, "DeviceSource", lambda *_a, **_k: next(inputs))
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: None)
    monkeypatch.setattr(audio, "default_monitor_source", lambda: "BlackHole 2ch")
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    path = tmp_path / "meeting.wav"
    recorder.start(path, include_system_audio=True)
    return recorder, path


@pytest.mark.parametrize("error", [None, OSError("Input/output error")])
def test_a_meeting_keeps_the_call_after_the_microphone_fails(tmp_path, monkeypatch, error):
    gate = threading.Event()
    microphone = _Script([_pcm(100, 101)], error=error)
    call = _Script([_pcm(-1, -2)] + [_pcm(-3)] * 7 + [_pcm(-999)], gate=gate, live=True)
    recorder, path = _meeting_with(tmp_path, monkeypatch, microphone, call)
    _wait_for(lambda: microphone.closed)  # the microphone is gone before the call goes on
    gate.set()
    _wait_for(lambda: path.stat().st_size >= 44 + 4 * 10)  # the call is still written live
    assert recorder.speaker_problem() is None  # it is the microphone that stopped
    assert recorder.stop() == path
    frames = _frames(path)
    assert frames[:4] == (100, -1, 101, -2)
    assert frames[-2:] == (0, -999)  # the last of the call is in the WAV
    assert len(frames) == 2 * 10
    # Which input ended, and when, for History and the notification.
    [ended] = recorder.endings
    assert ended["input"] == "microphone"
    assert ended["error"] == (str(error) if error else None)
    assert ended["at"]  # an ISO time


def test_a_meeting_keeps_the_microphone_after_the_call_side_ends(tmp_path, monkeypatch) -> None:
    gate = threading.Event()
    microphone = _Script([_pcm(1)] + [_pcm(2)] * 5 + [_pcm(999)], gate=gate)
    call = _Script([_pcm(-1)])
    recorder, path = _meeting_with(tmp_path, monkeypatch, microphone, call)
    _wait_for(lambda: call.closed)
    gate.set()
    _wait_for(lambda: microphone.closed)
    # BlackHole disappearing is the call lost, as the tap helper exiting is.
    assert "other side of the call" in recorder.speaker_problem()
    assert recorder.stop() == path
    frames = _frames(path)
    assert frames[:2] == (1, -1) and frames[-2:] == (999, 0)
    assert [ended["input"] for ended in recorder.endings] == ["call", "microphone"]


def test_inputs_stopped_by_stop_are_not_endings(tmp_path, fake_device) -> None:
    recorder = PyAVRecorder(AudioConfig())
    path = tmp_path / "dictation.wav"
    recorder.start(path)
    _wait_for(lambda: path.stat().st_size >= 44 + 5 * 320)
    recorder.stop()
    assert recorder.endings == []


# ---- the same with the ffmpeg binary ------------------------------------------------------------


def _tone(path, samples: list[int]) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(_pcm(*samples))


@pytest.mark.skipif(not audio.shutil.which("ffmpeg"), reason="needs the ffmpeg binary")
@pytest.mark.parametrize("first", ["microphone", "call"])
def test_ffmpeg_keeps_the_side_that_is_still_recording(tmp_path, monkeypatch, first) -> None:
    import subprocess

    # Files stand in for the two devices; the shorter one is the input that died.
    short, long = [1000] * 1600, [-2000] * 4799 + [-1234]
    if first == "call":
        short, long = [-2000] * 1600, [1000] * 4799 + [1234]
    microphone, call = tmp_path / "microphone.wav", tmp_path / "call.wav"
    _tone(microphone, short if first == "microphone" else long)
    _tone(call, long if first == "microphone" else short)
    monkeypatch.setattr(audio, "_input_args", lambda device, _macos, **_: ["-i", device])
    config = AudioConfig(microphone=str(microphone))
    out = tmp_path / "meeting.wav"
    command = audio.recording_command(out, config, True, str(call), macos=False)
    subprocess.run(command, check=True, timeout=30)
    with wave.open(str(out)) as finished:
        assert finished.getnchannels() == 2
        assert finished.getnframes() == 4800  # as long as the side still recording
        frames = struct.unpack("<9600h", finished.readframes(-1))
    if first == "microphone":
        assert frames[:2] == (1000, -2000)
        assert frames[-2:] == (0, -1234)  # the last of the call
    else:
        assert frames[:2] == (1000, -2000)
        assert frames[-2:] == (1234, 0)


@pytest.mark.skipif(not audio.shutil.which("ffmpeg"), reason="needs the ffmpeg binary")
def test_ffmpeg_says_which_input_failed(tmp_path, monkeypatch) -> None:
    import socket

    # A microphone that fails mid-recording: a stream whose connection is reset.
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve() -> None:
        connection, _ = server.accept()
        connection.recv(4096)
        connection.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n" + _pcm(*([700] * 1600))
        )
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        connection.close()

    threading.Thread(target=serve, daemon=True).start()
    microphone = f"http://127.0.0.1:{server.getsockname()[1]}/microphone"
    call = tmp_path / "call.wav"
    _tone(call, [-2000] * 15999 + [-1234])

    def inputs(device, _macos, **_):
        if device == microphone:
            return ["-f", "s16le", "-ar", "16000", "-ac", "1", "-reconnect", "0", "-i", device]
        return ["-re", "-i", device]  # as fast as it plays, as a device delivers

    monkeypatch.setattr(audio, "_input_args", inputs)
    monkeypatch.setattr(audio, "IS_MACOS", False)
    monkeypatch.setattr(audio, "default_monitor_source", lambda: str(call))
    recorder = AudioRecorder(AudioConfig(microphone=microphone))
    path = tmp_path / "meeting.wav"
    recorder.start(path, include_system_audio=True)
    process = recorder.process
    process.wait(timeout=30)  # the call "file" ends after a second
    _wait_for(lambda: recorder.endings)
    assert recorder.stop() == path
    [ended] = recorder.endings
    assert ended["input"] == "microphone"
    assert "reset" in ended["error"].lower()
    frames = _frames(path)
    assert frames[:2] == (700, -2000)
    assert frames[-2:] == (0, -1234)  # the call kept recording
    server.close()


class _Exited:
    """An ffmpeg that has exited, its error output on a pipe."""

    def __init__(self):
        read_end, self.write_end = os.pipe()
        self.stderr = os.fdopen(read_end, "rb")

    def send_signal(self, _signal):
        pass

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0


def test_ffmpeg_output_while_stopping_is_no_lost_input(tmp_path) -> None:
    process = _Exited()
    recorder = AudioRecorder(AudioConfig())
    recorder._watch_errors(process)
    recorder.process, recorder.destination = process, tmp_path / "missing.wav"
    late = threading.Timer(
        0.2,
        lambda: (
            os.write(process.write_end, b"[in#1/pulse @ 0x1] Error during demuxing: I/O error\n"),
            os.close(process.write_end),
        ),
    )
    late.start()
    # Stop waits for ffmpeg's last words, and they are not a lost input.
    with pytest.raises(AudioError, match="I/O error"):
        recorder.stop()
    assert recorder.endings == []
    late.join()


def test_ffmpeg_call_lost_is_noted_whichever_way_it_went(monkeypatch) -> None:
    class Tap:
        code = None

        def poll(self):
            return self.code

    process = _Exited()
    recorder = AudioRecorder(AudioConfig())
    recorder._watch_errors(process)
    recorder.process, recorder.system_tap, recorder.system_source = process, Tap(), "tap"
    assert recorder.speaker_problem() is None and recorder.endings == []
    recorder.system_tap.code = 1  # the tap helper exited: its pipe just ends, ffmpeg is silent
    assert "other side of the call" in recorder.speaker_problem()
    assert "other side of the call" in recorder.speaker_problem()
    [ended] = recorder.endings
    assert ended["input"] == "call" and "helper" in ended["error"]

    # A loopback or monitor device that fails: ffmpeg says so, and that is the call lost too.
    process = _Exited()
    recorder = AudioRecorder(AudioConfig())
    recorder._watch_errors(process)
    recorder.process, recorder.system_source = process, "loopback"
    os.write(process.write_end, b"[in#1/avfoundation @ 0x1] Error during demuxing: I/O error\n")
    _wait_for(lambda: recorder.endings)
    assert "other side of the call" in recorder.speaker_problem()
    os.close(process.write_end)


def test_an_end_seen_just_before_stop_is_still_an_ending(tmp_path) -> None:
    holder = {}

    class EndsThenStopped(_Script):
        def flush(self):
            holder["capture"]._stop.set()  # stop arrives while the input is being flushed
            return b""

    writer = WavWriter(tmp_path / "dictation.wav", sample_rate=16000, channels=1)
    holder["capture"] = capture.Capture(writer, [EndsThenStopped([_pcm(1, 2)])])
    holder["capture"].start()
    _wait_for(lambda: not holder["capture"].running())
    assert [ending["input"] for ending in holder["capture"].endings] == ["microphone"]
