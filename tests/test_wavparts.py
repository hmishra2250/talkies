"""A recording paused and resumed: one file, nothing captured in between."""

from __future__ import annotations

import os
import struct
import time
import wave
from pathlib import Path

import pytest

from talkies import audio, capture, systap, wavparts
from talkies.audio import AudioError, AudioRecorder
from talkies.capture import PyAVRecorder
from talkies.config import AudioConfig
from talkies.live import LiveTranscript

RATE = 16000


def _samples(path: Path) -> tuple[int, ...]:
    with wave.open(str(path)) as source:
        count = source.getnframes()
        return struct.unpack(f"<{count * source.getnchannels()}h", source.readframes(count))


def _wait_for(condition, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


def _wav(path: Path, frames: int, *, channels: int = 1, value: int = 1000) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(struct.pack("<h", value) * frames * channels)


# ---- the file -----------------------------------------------------------------------------------


def test_a_part_ends_as_a_whole_wav_with_silence_after_it(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    _wav(path, RATE, channels=2)
    with path.open("ab") as handle:
        handle.write(b"\x01")  # half a sample, from a recorder that was killed
    assert wavparts.end_part(path, silence=0.5) == 1.0
    samples = _samples(path)
    assert len(samples) == 2 * (RATE + RATE // 2)
    assert set(samples[: 2 * RATE]) == {1000} and set(samples[2 * RATE :]) == {0}


def test_the_next_part_goes_on_at_the_end_and_reads_whole_after_a_crash(tmp_path) -> None:
    path = tmp_path / "note.wav"
    _wav(path, 100)
    with wavparts.next_part(path, channels=1, rate=RATE) as sink:
        sink.write(struct.pack("<h", -7) * 50)
    # Nobody finished it (the service was killed): a header of unknown length, as ffmpeg's own
    # unfinished files have, so the audio after the pause isn't left out.
    header = path.read_bytes()[:44]
    assert header[4:8] == header[40:44] == b"\xff\xff\xff\xff"
    assert audio.tail_level(path, 1.0, sample_rate=RATE, channels=1)[1] == 150 / RATE
    assert wavparts.end_part(path) == 150 / RATE
    assert _samples(path) == (1000,) * 100 + (-7,) * 50


def test_nothing_recorded_yet_starts_the_file_anew(tmp_path) -> None:
    path = tmp_path / "note.wav"
    assert wavparts.end_part(path, silence=1.0) == 0.0 and not path.exists()
    assert wavparts.next_part(path, channels=1, rate=RATE) is None
    path.write_bytes(capture.wav_header(RATE, 1))  # a header and no audio
    assert wavparts.end_part(path, silence=1.0) == 0.0
    assert wavparts.next_part(path, channels=1, rate=RATE) is None


def test_a_part_of_another_shape_is_refused(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    _wav(path, 100, channels=2)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="channels"):
        wavparts.next_part(path, channels=1, rate=RATE)
    assert path.read_bytes() == before


# ---- the ffmpeg recorder, with ffmpeg's own test tone for a microphone ---------------------------


needs_ffmpeg = pytest.mark.skipif(
    not audio.shutil.which("ffmpeg"), reason="needs the ffmpeg binary"
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


@pytest.fixture
def tone(monkeypatch):
    """Devices that play a tone in real time: the name is its frequency."""

    monkeypatch.setattr(
        audio,
        "_input_args",
        lambda device, _macos, **_: ["-re", "-f", "lavfi", "-i", f"sine=frequency={device}"],
    )
    monkeypatch.setattr(audio, "IS_MACOS", False)
    monkeypatch.setattr(audio, "default_monitor_source", lambda: "880")
    monkeypatch.setattr(audio, "call_monitor_source", lambda: "880")


@needs_ffmpeg
@pytest.mark.parametrize("meeting", [False, True])
def test_a_paused_ffmpeg_recording_captures_nothing(tmp_path, tone, meeting) -> None:
    path = tmp_path / "recording.wav"
    recorder = AudioRecorder(AudioConfig(microphone="440"))
    recorder.start(path, include_system_audio=meeting)
    _wait_for(lambda: _size(path) > 20_000)
    follower = LiveTranscript(path, lambda _samples: [])
    follower._read_new()
    pid = recorder.process.pid

    said = recorder.pause()

    assert recorder.paused and recorder.process is None
    assert not _alive(pid)  # the process that had the microphone is gone, not told to be quiet
    frozen = path.read_bytes()
    time.sleep(0.4)
    assert path.read_bytes() == frozen
    channels = 2 if meeting else 1
    paused = _samples(path)  # whole as it stands, should the service end here
    assert len(paused) == round((said + wavparts.JOIN_SECONDS) * RATE) * channels
    assert not any(paused[round(said * RATE) * channels :])
    with pytest.raises(AudioError, match="already in progress"):
        recorder.start(tmp_path / "other.wav")

    recorder.resume()
    assert not recorder.paused and recorder.speaker_problem() is None
    _wait_for(lambda: _size(path) > len(frozen) + 20_000)
    follower._read_new()
    assert recorder.stop() == path

    assert path.read_bytes()[44:].count(b"RIFF") == 0  # one file, not one inside another
    samples = _samples(path)
    assert samples[: len(paused)] == paused
    assert any(samples[len(paused) :])
    assert recorder.endings == []
    # What follows the growing file read the same audio, in one piece.
    follower._read_new()
    follower._read_new()
    assert len(follower._pending) * channels == len(samples)


@needs_ffmpeg
def test_stopping_while_paused_keeps_what_was_recorded(tmp_path, tone) -> None:
    path = tmp_path / "recording.wav"
    recorder = AudioRecorder(AudioConfig(microphone="440"))
    recorder.start(path)
    _wait_for(lambda: _size(path) > 20_000)
    recorder.pause()
    assert recorder.stop() == path
    assert not recorder.paused and any(_samples(path))
    with pytest.raises(AudioError, match="No recording"):
        recorder.stop()
    recorder.start(tmp_path / "next.wav")  # and the next recording is one of its own
    _wait_for(lambda: _size(tmp_path / "next.wav") > 4_000)
    recorder.stop()


@needs_ffmpeg
def test_a_microphone_that_does_not_come_back_leaves_it_paused(tmp_path, tone, monkeypatch) -> None:
    path = tmp_path / "recording.wav"
    recorder = AudioRecorder(AudioConfig(microphone="440"))
    recorder.start(path)
    _wait_for(lambda: _size(path) > 20_000)
    recorder.pause()
    before, kept = path.read_bytes(), _samples(path)
    working = audio._input_args
    monkeypatch.setattr(
        audio, "_input_args", lambda *_, **_how: ["-i", str(tmp_path / "unplugged")]
    )
    with monkeypatch.context() as slow:
        slow.setattr(audio, "REFUSAL_SECONDS", 30.0)  # on a busy machine ffmpeg starts slowly
        with pytest.raises(AudioError):
            recorder.resume()
    assert recorder.paused and recorder.process is None
    assert path.read_bytes() == before
    monkeypatch.setattr(audio, "_input_args", working)
    recorder.resume()
    _wait_for(lambda: _size(path) > len(before) + 4_000)
    recorder.stop()
    assert _samples(path)[: len(kept)] == kept


def test_there_is_nothing_to_pause_or_resume_without_a_recording(tmp_path) -> None:
    for recorder in (AudioRecorder(AudioConfig()), PyAVRecorder(AudioConfig())):
        with pytest.raises(AudioError, match="No recording"):
            recorder.pause()
        with pytest.raises(AudioError, match="isn't paused"):
            recorder.resume()


# ---- the in-process recorder ---------------------------------------------------------------------


class Device:
    opened: list[Device] = []

    def __init__(self, device, *, sample_rate, channels, macos=None):
        self.value = 1000 * (len(Device.opened) + 1)
        self.channels = channels
        self.reads, self.closed = 0, False
        Device.opened.append(self)

    def read(self):
        self.reads += 1
        time.sleep(0.002)
        return struct.pack("<h", self.value) * 32 * self.channels

    def flush(self):
        return b""

    def close(self):
        self.closed = True


def test_a_paused_meeting_captures_nothing_in_process(tmp_path, monkeypatch) -> None:
    Device.opened = []
    taps = []

    class Tap:
        def __init__(self):
            read_end, self.write_end = os.pipe()
            self.stdout = os.fdopen(read_end, "rb", buffering=0)
            self.code = None
            taps.append(self)
            os.write(self.write_end, struct.pack("<h", -500) * 400)

        def poll(self):
            return self.code

    def stop(tap):
        tap.code = 0
        os.close(tap.write_end)

    monkeypatch.setattr(capture, "DeviceSource", Device)
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: tmp_path / "talkies-systap")
    monkeypatch.setattr(systap, "start", lambda _path: Tap())
    monkeypatch.setattr(systap, "stop", stop)
    path = tmp_path / "meeting.wav"
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    recorder.start(path, include_system_audio=True)
    _wait_for(lambda: _size(path) >= 44 + 4 * 400)

    said = recorder.pause()

    # Both sides let go: the microphone closed, the helper that hears the call ended.
    assert Device.opened[0].closed and taps[0].code == 0
    reads, size = Device.opened[0].reads, _size(path)
    time.sleep(0.1)
    assert Device.opened[0].reads == reads and _size(path) == size
    assert len(Device.opened) == len(taps) == 1

    recorder.resume()
    assert len(Device.opened) == len(taps) == 2
    assert recorder.speaker_problem() is None
    _wait_for(lambda: _size(path) >= size + 4 * 400)
    recorder.stop()
    assert Device.opened[1].closed and taps[1].code == 0
    samples = _samples(path)
    join = round(said * RATE) * 2
    quiet = int(wavparts.JOIN_SECONDS * RATE) * 2
    assert samples[0] == 1000 and set(samples[join : join + quiet]) == {0}
    assert samples[join + quiet] == 2000  # the second opening of the microphone, still left
    assert -500 in samples[join + quiet + 1 :: 2]
    assert recorder.endings == []


def test_an_input_lost_before_a_pause_is_remembered_but_not_blamed_after_it(
    tmp_path, monkeypatch
) -> None:
    class Dying(Device):
        def read(self):
            if self.reads > 20 and len(Device.opened) == 1:
                raise OSError("unplugged")
            return super().read()

    Device.opened = []
    monkeypatch.setattr(capture, "DeviceSource", Dying)
    monkeypatch.setattr(audio, "IS_MACOS", False)
    recorder = PyAVRecorder(AudioConfig(microphone="mic"))
    path = tmp_path / "note.wav"
    recorder.start(path)
    _wait_for(lambda: recorder.endings)
    recorder.pause()
    recorder.resume()
    _wait_for(lambda: Device.opened[-1].reads > 30)
    assert [ending["input"] for ending in recorder.endings] == ["microphone"]
    recorder.stop()
    assert [ending["input"] for ending in recorder.endings] == ["microphone"]
