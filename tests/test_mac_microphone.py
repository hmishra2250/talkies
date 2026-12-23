"""The Mac's microphone through Core Audio (mac_microphone.py), with a stand-in for Core Audio."""

import threading
import time
import wave

import numpy as np
import pytest

from talkies import capture, mac_microphone
from talkies.audio import AudioError
from talkies.capture import PyAVRecorder
from talkies.config import AudioConfig
from talkies.mac_microphone import QueueSource


class FakeCore:
    """Microphones by name, each with an id and channels; ``say`` is the sound arriving."""

    def __init__(self, **microphones: tuple[str, int]) -> None:
        self.microphones = microphones
        self.opened: list[tuple[str, int, int]] = []
        self.closed = 0
        self.filled = None

    def find(self, name):
        return self.microphones.get(name)

    def connected(self, uid):
        return any(uid == found for found, _channels in self.microphones.values())

    def open(self, uid, sample_rate, channels, filled):
        self.opened.append((uid, sample_rate, channels))
        self.filled = filled

        def close():
            self.closed += 1

        return close

    def say(self, *samples: int) -> None:
        self.filled(np.array(samples, dtype="<i2").tobytes())


def _source(core, name="desk", channels=1, **options):
    return QueueSource(name, sample_rate=16000, channels=channels, core=core, **options)


def _samples(pcm: bytes) -> list[int]:
    return np.frombuffer(pcm, dtype="<i2").tolist()


def test_every_buffer_that_came_while_talkies_was_busy_is_kept() -> None:
    core = FakeCore(desk=("uid-desk", 1))
    source = _source(core)
    assert core.opened == [("uid-desk", 16000, 1)]
    assert source.read() == b""
    for number in range(60):  # more than a second of them, with nobody reading
        core.say(*[number] * 320)
    assert _samples(source.read()) == [number for number in range(60) for _ in range(320)]
    core.say(7, 8)
    assert _samples(source.flush()) == [7, 8]  # what came between the last look and the stop
    assert core.closed == 1
    source.close()
    assert core.closed == 1


def test_a_voice_on_any_channel_of_an_interface_is_recorded() -> None:
    core = FakeCore(interface=("uid", 2), desk=("uid-desk", 1))
    source = _source(core, "interface")
    core.say(0, 1000, 0, -2000)
    assert _samples(source.read()) == [500, -1000]
    both = _source(core, "desk", channels=2)
    core.say(5, 6)
    assert _samples(both.read()) == [5, 5, 6, 6]


def test_a_microphone_that_is_unplugged_has_ended() -> None:
    core, now = FakeCore(desk=("uid-desk", 1)), [0.0]
    source = _source(core, clock=lambda: now[0])
    core.say(1)
    assert source.read()
    core.microphones.clear()
    now[0] = 0.5
    assert source.read() == b""  # too soon to say
    now[0] = 1.5
    assert source.read() is None


def test_a_microphone_that_pauses_goes_on_and_one_that_stays_silent_fails() -> None:
    core, now = FakeCore(desk=("uid-desk", 1)), [0.0]
    source = _source(core, clock=lambda: now[0])
    now[0] = 4.0  # a headset changing over: still connected
    assert source.read() == b""
    core.say(3)
    assert _samples(source.read()) == [3]
    now[0] = 13.0
    assert source.read() == b""
    now[0] = 14.5
    with pytest.raises(AudioError, match="stopped sending"):
        source.read()


def test_a_microphone_that_is_not_there_is_refused() -> None:
    with pytest.raises(AudioError, match="Could not find"):
        _source(FakeCore(), "gone")


class OtherInput:
    """capture.DeviceSource's stand-in: FFmpeg's input."""

    opened: list[str] = []

    def __init__(self, device, *, sample_rate, channels):
        self.opened.append(device)

    def read(self):
        return b""

    def flush(self):
        return b"\1\0"

    def close(self):
        pass


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(capture, "IS_MACOS", True)
    monkeypatch.setattr(capture, "DeviceSource", OtherInput)
    monkeypatch.setattr(OtherInput, "opened", [])


def test_a_recording_on_a_mac_has_every_buffer(tmp_path, monkeypatch, mac) -> None:
    core = FakeCore(desk=("uid-desk", 1))
    monkeypatch.setattr(mac_microphone, "CoreAudio", lambda: core)
    recorder = PyAVRecorder(AudioConfig(microphone="desk"))
    path = tmp_path / "dictation.wav"
    recorder.start(path)
    # Buffers come in pairs, 1 ms apart: FFmpeg's input kept only the second of each.
    for number in range(50):
        core.say(*[2 * number] * 320)
        time.sleep(0.001)
        core.say(*[2 * number + 1] * 320)
        time.sleep(0.004)
    assert recorder.stop() == path
    with wave.open(str(path)) as finished:
        said = _samples(finished.readframes(finished.getnframes()))
    assert said == [number for number in range(100) for _ in range(320)]
    assert OtherInput.opened == [] and core.closed == 1


def test_ffmpegs_input_records_when_core_audio_cannot(tmp_path, monkeypatch, mac, caplog) -> None:
    monkeypatch.setattr(mac_microphone, "CoreAudio", lambda: FakeCore())
    recorder = PyAVRecorder(AudioConfig(microphone="0"))  # a number, as FFmpeg counts them
    recorder.start(tmp_path / "dictation.wav")
    recorder.stop()
    assert OtherInput.opened == ["0"]
    assert "Core Audio" in caplog.text


def test_linux_does_not_ask_core_audio(tmp_path, monkeypatch, mac) -> None:
    monkeypatch.setattr(capture, "IS_MACOS", False)
    monkeypatch.setattr(mac_microphone, "CoreAudio", lambda: pytest.fail("asked"))
    recorder = PyAVRecorder(AudioConfig(microphone="default"))
    recorder.start(tmp_path / "dictation.wav")
    recorder.stop()
    assert OtherInput.opened == ["default"]


@pytest.mark.macos
def test_core_audios_buffers_can_be_filled_from_another_thread() -> None:
    """The structures' sizes, as a 64-bit Mac lays them out. (Talkies' own check against the
    real library, with an output queue rendered offline, is not part of the suite.)"""

    import ctypes

    assert ctypes.sizeof(mac_microphone.Format) == 40
    assert ctypes.sizeof(mac_microphone.Buffer) == 56
    assert ctypes.sizeof(mac_microphone.Address) == 12
    pcm = mac_microphone.pcm_format(16000, 2)
    assert (pcm.bytes_per_frame, pcm.channels, pcm.bits, pcm.format_flags) == (4, 2, 16, 12)
    source, core = None, FakeCore(desk=("uid-desk", 1))
    source = _source(core)
    threads = [threading.Thread(target=core.say, args=(1, 2, 3)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(_samples(source.read())) == 24
