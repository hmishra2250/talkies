"""The microphone helper as the recorder sees it: a program that writes 16 kHz mono PCM on stdout
and what happened on stderr. Here that program is a few lines of Python; the helper itself is
tested in test_mic_helper.py, on a Mac."""

import hashlib
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from talkies import audio, capture, mic, mic_meter, systap
from talkies.audio import AudioError
from talkies.config import AudioConfig

# argv: what to do. Samples count up from 1, so a lost, doubled or silent one shows.
HELPER = """
import os, signal, sys, threading, time
import numpy as np
say = lambda line: print("NAME: " + line, file=sys.stderr, flush=True)
stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
"""


def _program(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n" + HELPER.replace("NAME", name) + body)
    path.chmod(0o755)
    return path


def _counting(start_after: float = 0.0, late: float = 0.0, slow_stop: float = 0.0) -> str:
    """Writes sample n at n/16000 s after it began, as long as it isn't stopped. ``late``: the
    seconds it says less than now for when that was."""

    return f"""
say("opening")
time.sleep({start_after})
began = time.monotonic()
say(f"started host_ns={{int((began - {late}) * 1e9)}} rate=48000 channels=1")
n = 0
def write(upto):
    global n
    if upto > n:
        os.write(1, (np.arange(n, upto) % 32767 + 1).astype("<i2").tobytes()); n = upto
while not stop.is_set():
    write(int((time.monotonic() - began) * 16000)); time.sleep(0.01)
time.sleep({slow_stop})
write(n + 1600)  # captured, and not yet written when it was stopped
say(f"done written={{n}} silence=0 lost=0 seconds_lost=0.000 gaps=0.000 callbacks=1")
"""


@pytest.fixture
def helper(tmp_path: Path, monkeypatch):
    """Use a program of these lines as the helper; the recorder that records with it."""

    def use(body: str, **config) -> mic.NativeRecorder:
        path = _program(tmp_path, "talkies-mic", body)
        monkeypatch.setattr(mic, "ready", lambda: path)
        # It says nothing to --list, and would be waited for.
        monkeypatch.setattr(systap, "launch_once", lambda *_a: True)
        # A start waits a moment for the helper's first word. This one is Python, and slower.
        monkeypatch.setattr(capture, "OPEN_SECONDS", 30.0)
        # Python and numpy can take longer than the helper's 2 s to start on a busy machine.
        monkeypatch.setattr(mic, "FOUND_SECONDS", 30.0)
        return mic.NativeRecorder(AudioConfig(**config))

    return use


class Device:
    """A microphone read through PyAV, a tenth of a second long."""

    opened: list = []
    began = None

    def __init__(self, device: str, *, sample_rate: int, channels: int) -> None:
        self.opened.append((device, sample_rate, channels))
        self.left = [b"\1\0" * 1600]

    def read(self) -> bytes:
        return self.left.pop() if self.left else b""

    def flush(self) -> bytes:
        return b""

    def close(self) -> None: ...


def _until(true, seconds: float = 30.0) -> None:
    """Wait for it, however busy the machine is."""

    deadline = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < deadline, "it never came"
        time.sleep(0.01)


def _held(path: Path, seconds: float, channels: int = 1) -> None:
    """Wait until the file being recorded holds this much."""

    size = 44 + int(seconds * 16000) * 2 * channels
    _until(lambda: path.exists() and path.stat().st_size >= size)


def _samples(path: Path) -> np.ndarray:
    with wave.open(str(path)) as wav:
        frames = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        return frames.reshape(-1, wav.getnchannels())


def test_every_sample_the_helper_wrote_is_in_the_file(helper, tmp_path: Path) -> None:
    recorder = helper(_counting(slow_stop=0.2))
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.4)
    samples = _samples(recorder.stop())[:, 0].astype(int)
    assert len(samples) > 1600 + 4000
    # From the first to those it wrote after it was told to stop.
    assert np.array_equal(samples, np.arange(len(samples)) % 32767 + 1)
    assert recorder.lost_seconds == 0 and recorder.endings == []


def test_a_reader_that_stalls_loses_nothing_the_helper_kept(helper, tmp_path, monkeypatch) -> None:
    recorder = helper(_counting())
    write = capture.WavWriter.write
    stalled = []

    def slow(self, pcm: bytes) -> None:
        if not stalled:
            stalled.append(time.sleep(0.6))  # a disk that hangs, once
        write(self, pcm)

    monkeypatch.setattr(capture.WavWriter, "write", slow)
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.8)
    samples = _samples(recorder.stop())[:, 0].astype(int)
    assert np.array_equal(samples, np.arange(len(samples)) % 32767 + 1)


def test_two_channels_hold_the_one_microphone_twice(helper, tmp_path: Path) -> None:
    recorder = helper(_counting(), channels=2)
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.1, channels=2)
    samples = _samples(recorder.stop())
    assert samples.shape[1] == 2 and len(samples) > 1600
    assert np.array_equal(samples[:, 0], samples[:, 1])


def test_a_microphone_that_is_not_there_is_an_error_at_once(helper, tmp_path: Path) -> None:
    recorder = helper('say("error: the microphone isn\'t connected"); sys.exit(2)')
    with pytest.raises(AudioError, match="isn't connected"):
        recorder.start(tmp_path / "voice.wav")
    # The service then tries the system's own microphone with the same recorder.
    assert recorder.process is None and not (tmp_path / "voice.wav").exists()


FAILS_TO_START = (
    'say("opening"); time.sleep(0.2)\n'
    'say("error: could not start the microphone (status 35)"); sys.exit(2)'
)


def test_a_device_the_helper_cannot_start_is_recorded_through_pyav(
    helper, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(capture, "DeviceSource", Device)
    recorder = helper(FAILS_TO_START)
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.1)
    assert len(_samples(recorder.stop())) == 1600 and recorder.endings == []


def test_a_device_nothing_can_start_says_why(helper, tmp_path: Path, monkeypatch) -> None:
    def no_device(*_args, **_kwargs):
        raise AudioError("not through PyAV either")

    monkeypatch.setattr(capture, "DeviceSource", no_device)
    recorder = helper(FAILS_TO_START)
    recorder.start(tmp_path / "voice.wav")
    _until(lambda: recorder.endings)
    with pytest.raises(AudioError, match="status 35"):
        recorder.stop()


@pytest.mark.parametrize("reason", ["denied", "restricted"])
def test_a_microphone_talkies_may_not_use_is_a_failed_start(
    helper, tmp_path: Path, monkeypatch, reason: str
) -> None:
    # Neither PyAV nor the call alone: PyAV would record nothing but zeros.
    monkeypatch.setattr(capture, "DeviceSource", lambda *_a, **_k: pytest.fail("opened"))
    refuses = f'say("refused reason={reason}"); sys.exit(3)'
    recorder = _meeting(tmp_path, monkeypatch, helper, refuses, _counting())
    taps = []
    stop = systap.stop
    monkeypatch.setattr(systap, "stop", lambda tap: (taps.append(tap), stop(tap)))
    with pytest.raises(mic.MicrophoneRefused, match="Privacy & Security › Microphone"):
        recorder.start(tmp_path / "call.wav", include_system_audio=True)
    assert recorder.process is None and not (tmp_path / "call.wav").exists()
    assert taps and all(tap.poll() is not None for tap in taps)  # the call isn't captured either


@pytest.mark.parametrize("asked", ['say("asking"); ', ""])
def test_the_user_says_no_while_it_records(helper, tmp_path: Path, monkeypatch, asked) -> None:
    monkeypatch.setattr(capture, "DeviceSource", lambda *_a, **_k: pytest.fail("opened"))
    recorder = helper(asked + 'time.sleep(0.4); say("refused reason=denied"); sys.exit(3)')
    if not asked:  # the helper is slow to start, and the recording begins without its answer
        monkeypatch.setattr(capture, "OPEN_SECONDS", 0.05)
    recorder.start(tmp_path / "voice.wav")  # the question is on screen: not a failure yet
    assert recorder.refusal is None
    _until(lambda: recorder.endings)
    assert "Turn it on in System Settings" in recorder.refusal
    with pytest.raises(AudioError, match="allowed to use the microphone"):
        recorder.stop()


def test_a_microphone_that_answers_late_says_nothing_of_the_next_recording(
    helper, tmp_path: Path, monkeypatch
) -> None:
    asked = tmp_path / "asked"
    recorder = helper(
        f"""
if not os.path.exists({str(asked)!r}):
    open({str(asked)!r}, "w").close()
    time.sleep(0.8); say("opening"); say("lost seconds=5.0"); sys.exit(0)
"""
        + _counting()
    )
    monkeypatch.setattr(capture, "OPEN_SECONDS", 0.05)
    recorder.start(tmp_path / "one.wav")
    first = recorder.heard[0]
    _until(asked.exists)
    with pytest.raises(AudioError, match="empty"):  # the key was let go before it had opened
        recorder.stop()
    recorder.start(tmp_path / "two.wav")
    _until(lambda: first.lost_seconds)
    _held(tmp_path / "two.wav", 0.2)
    assert first not in recorder.heard and recorder.lost_seconds == 0
    assert len(_samples(recorder.stop())) >= 3200


def test_a_no_that_comes_late_still_ends_the_microphone_with_the_reason(
    helper, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(capture, "DeviceSource", lambda *_a, **_k: pytest.fail("opened"))
    recorder = helper('time.sleep(0.5); say("refused reason=denied"); sys.exit(3)')
    monkeypatch.setattr(mic, "FOUND_SECONDS", 0.05)
    recorder.start(tmp_path / "voice.wav")  # a Mac too busy for the helper to answer in time
    _until(lambda: recorder.endings)
    assert "Turn it on in System Settings" in recorder.refusal
    with pytest.raises(AudioError, match="allowed to use the microphone"):
        recorder.stop()


def test_a_yes_that_takes_its_time_starts_the_recording(helper, tmp_path: Path) -> None:
    recorder = helper('say("asking"); time.sleep(0.4)\n' + _counting())
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.2)
    samples = _samples(recorder.stop())[:, 0].astype(int)
    assert np.array_equal(samples, np.arange(len(samples)) % 32767 + 1)
    assert recorder.refusal is None and recorder.endings == []


def test_a_stop_while_the_microphone_is_opening_does_not_wait_for_it(helper, tmp_path) -> None:
    recorder = helper('say("opening"); stop.wait(30); say("done written=0 seconds_lost=0 gaps=0")')
    recorder.start(tmp_path / "voice.wav")
    began = time.monotonic()
    with pytest.raises(AudioError, match="empty"):
        recorder.stop()
    assert time.monotonic() - began < 1.5


def test_a_helper_that_hangs_is_ended_and_what_it_gave_is_kept(helper, tmp_path) -> None:
    recorder = helper(
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        'say("opening"); say(f"started host_ns={time.monotonic_ns()} rate=48000")\n'
        "os.write(1, bytes([1, 0]) * 8000); time.sleep(60)"
    )
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.5)
    began = time.monotonic()
    assert len(_samples(recorder.stop())) == 8000
    assert time.monotonic() - began < capture.JOIN_SECONDS + 1


def test_an_unplugged_microphone_ends_its_side_and_is_noted(helper, tmp_path: Path) -> None:
    recorder = helper(
        'say("opening"); say(f"started host_ns={time.monotonic_ns()} rate=48000")\n'
        'os.write(1, bytes([1, 0]) * 8000); say("ended reason=unplugged")\n'
        'say("done written=8000 silence=0 lost=0 seconds_lost=0.000 gaps=0.000 callbacks=9")'
    )
    recorder.start(tmp_path / "voice.wav")
    _until(lambda: recorder.endings)
    assert [ending["input"] for ending in recorder.endings] == ["microphone"]
    assert len(_samples(recorder.stop())) == 8000


def test_what_was_lost_is_known_after_the_stop_and_only_of_that_recording(helper, tmp_path) -> None:
    recorder = helper(
        'say("opening"); say(f"started host_ns={time.monotonic_ns()} rate=48000")\n'
        "os.write(1, bytes(3200)); stop.wait(30)\n"
        'say("done written=1600 silence=800 lost=2400 seconds_lost=0.050 gaps=0.000 callbacks=9")'
    )
    recorder.start(tmp_path / "one.wav")
    _held(tmp_path / "one.wav", 0.1)
    recorder.stop()
    assert recorder.lost_seconds == pytest.approx(0.05)
    helper("")  # a helper that says nothing at all
    with pytest.raises(AudioError):
        recorder.start(tmp_path / "two.wav")
    assert recorder.lost_seconds == 0


# ---- without the helper -------------------------------------------------------------------------


def _listening(recorder):
    """The microphone helper's process, once it is open."""

    source = recorder.process.sources[0]
    assert source.opened(30)
    return source._source.process


def test_a_pause_ends_the_helper_and_resuming_starts_another_on_the_same_file(
    helper, tmp_path
) -> None:
    recorder = helper(_counting())
    path = tmp_path / "voice.wav"
    recorder.start(path)
    first = _listening(recorder)
    _held(path, 0.3)
    before = recorder.pause()
    assert first.poll() is not None  # nothing listens
    size = path.stat().st_size
    time.sleep(0.2)
    assert path.stat().st_size == size
    recorder.resume()
    second = _listening(recorder)
    assert second.pid != first.pid
    _until(lambda: path.stat().st_size > size + 9600)
    samples = _samples(recorder.stop())[:, 0].astype(int)
    assert second.poll() is not None
    part = round(before * 16000)
    assert np.array_equal(samples[:part], np.arange(part) % 32767 + 1)
    assert not samples[part : part + 16000].any()  # the silence that joins them
    rest = samples[part + 16000 :]
    assert len(rest) > 4000 and np.array_equal(rest, np.arange(len(rest)) % 32767 + 1)
    assert len(recorder.heard) == 2 and recorder.lost_seconds == 0


def test_without_a_helper_pyav_records_and_one_is_built(tmp_path, monkeypatch) -> None:
    built = []
    Device.opened.clear()
    monkeypatch.setattr(mic, "ready", lambda: None)
    monkeypatch.setattr(mic, "available", lambda: built.append(1))
    monkeypatch.setattr(capture, "DeviceSource", Device)
    recorder = mic.NativeRecorder(AudioConfig(microphone="Desk Microphone"))
    recorder.start(tmp_path / "voice.wav")
    _held(tmp_path / "voice.wav", 0.1)
    assert len(_samples(recorder.stop())) == 1600
    assert Device.opened == [("Desk Microphone", 16000, 1)] and built == [1]


def test_a_helper_built_again_while_talkies_runs_records_the_next_call(tmp_path, monkeypatch):
    """An update builds it anew under a running Talkies, which then recorded a whole call through
    PyAV and lost a fifth of it. One that doesn't run here still leaves it to PyAV."""

    launched = []
    helper = tmp_path / "talkies-mic"
    monkeypatch.setattr(mic, "ready", lambda: helper)
    monkeypatch.setattr(mic, "available", lambda: None)
    monkeypatch.setattr(
        mic.systap, "launch_once", lambda path, arg: launched.append((path, arg)) or runs[0]
    )
    monkeypatch.setattr(mic, "start", lambda path, *_a, **_k: ("helper", path))
    monkeypatch.setattr(capture.PyAVRecorder, "_microphone", lambda *_a: lambda: "pyav")
    recorder = mic.NativeRecorder(AudioConfig())
    runs = [True]
    assert recorder._microphone(16000, 1)() == ("helper", helper)
    runs = [False]
    assert recorder._microphone(16000, 1)() == "pyav"
    assert launched == [(helper, "--list")] * 2


def test_only_a_helper_built_from_this_source_is_used(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(mic, "data_dir", lambda: tmp_path)
    assert mic.ready() is None  # and nothing was built to find out
    path = tmp_path / "bin" / "talkies-mic"
    path.parent.mkdir()
    path.write_text("")
    path.with_suffix(".sha256").write_text("an older one\n")
    assert mic.ready() is None
    path.with_suffix(".sha256").write_text(hashlib.sha256(mic._source()).hexdigest() + "\n")
    # Built again by an update while Talkies runs: used, though this process never launched it.
    assert mic.ready() == path
    launches = tmp_path / "launches"
    path.write_text(f'#!/bin/sh\necho "$@" >> "{launches}"\n')
    path.chmod(0o755)
    monkeypatch.setattr(systap, "supported", lambda: True)
    assert mic.available() == path and mic.ready() == path
    assert mic.available() == path and launches.read_text() == "--list\n"  # once
    newer = path.with_name("newer")
    newer.write_text(path.read_text() + "# built again\n")
    newer.chmod(0o755)
    newer.replace(path)
    assert mic.ready() == path  # another file, as current as the last
    path.write_text("#!/bin/sh\nexit 1\n")
    assert mic.available() is None  # it doesn't run here: a recording falls back to PyAV


def test_the_helper_is_not_built_where_it_cannot_run(monkeypatch) -> None:
    monkeypatch.setattr(systap, "supported", lambda: False)
    monkeypatch.setattr(systap, "build_tool", lambda *_a, **_k: pytest.fail("built"))
    assert mic.available() is None


# ---- a meeting: two helpers, one moment ---------------------------------------------------------


def _meeting(tmp_path, monkeypatch, helper, microphone: str, call: str) -> mic.NativeRecorder:
    recorder = helper(microphone)
    tap = _program(tmp_path, "talkies-systap", call)
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: tap)
    return recorder


@pytest.mark.parametrize("opening", [0.0, 0.7])
def test_both_sides_of_a_call_show_the_same_moment_at_the_same_place(
    helper, tmp_path: Path, monkeypatch, opening: float
) -> None:
    # Both count samples since their own start, so at any place in the file the difference
    # between the two sides is how far apart they started, if they are lined up.
    recorder = _meeting(tmp_path, monkeypatch, helper, _counting(opening), _counting())
    recorder.start(tmp_path / "call.wav", include_system_audio=True)
    _until(lambda: recorder.heard[0].began and systap.began(recorder.system_tap))
    apart = (recorder.heard[0].began - systap.began(recorder.system_tap)) * 16000
    _held(tmp_path / "call.wav", abs(apart) / 16000 + 0.5, channels=2)
    samples = _samples(recorder.stop()).astype(int)
    both = samples[(samples[:, 0] > 0) & (samples[:, 1] > 0)]
    assert len(both) > 4000
    differ = (both[:, 1] - both[:, 0] - round(apart) + 100) % 32767 - 100
    assert abs(differ).max() <= 2
    # Silence on the side that began later, until it did.
    later = samples[:, 0 if apart > 0 else 1]
    assert np.flatnonzero(later)[0] == pytest.approx(abs(apart), abs=2)


def test_a_paused_call_has_no_helper_running_and_its_sides_line_up_again_after(
    helper, tmp_path: Path, monkeypatch
) -> None:
    recorder = _meeting(tmp_path, monkeypatch, helper, _counting(0.3), _counting())
    path = tmp_path / "call.wav"
    recorder.start(path, include_system_audio=True)
    first = [_listening(recorder), recorder.system_tap]
    _held(path, 0.6, channels=2)
    before = round(recorder.pause() * 16000)
    assert [process.poll() is not None for process in first] == [True, True]
    recorder.resume()
    second = [_listening(recorder), recorder.system_tap]
    assert not {process.pid for process in second} & {process.pid for process in first}
    _until(lambda: recorder.heard[1].began and systap.began(recorder.system_tap))
    apart = (recorder.heard[1].began - systap.began(recorder.system_tap)) * 16000
    _held(path, before / 16000 + 1 + abs(apart) / 16000 + 0.5, channels=2)
    samples = _samples(recorder.stop()).astype(int)
    assert [process.poll() is not None for process in second] == [True, True]
    assert not samples[before : before + 16000].any()
    part = samples[before + 16000 :]
    both = part[(part[:, 0] > 0) & (part[:, 1] > 0)]
    assert len(both) > 4000
    differ = (both[:, 1] - both[:, 0] - round(apart) + 100) % 32767 - 100
    assert abs(differ).max() <= 2


def test_a_slow_reader_does_not_move_the_sides_apart(helper, tmp_path, monkeypatch) -> None:
    write, writes = capture.WavWriter.write, []

    def slow(self, pcm: bytes) -> None:
        writes.append(1)
        if len(writes) in (3, 9):
            time.sleep(0.5)
        write(self, pcm)

    monkeypatch.setattr(capture.WavWriter, "write", slow)
    recorder = _meeting(tmp_path, monkeypatch, helper, _counting(0.3), _counting())
    recorder.start(tmp_path / "call.wav", include_system_audio=True)
    _held(tmp_path / "call.wav", 6.0, channels=2)
    samples = _samples(recorder.stop()).astype(int)
    both = samples[(samples[:, 0] > 0) & (samples[:, 1] > 0)]
    apart = (both[:, 1] - both[:, 0]) % 32767
    assert len(both) > 8000 and len(set(apart.tolist())) == 1


def test_a_microphone_unplugged_mid_call_leaves_the_call_recording(
    helper, tmp_path: Path, monkeypatch
) -> None:
    gone = (
        'say("opening"); say(f"started host_ns={time.monotonic_ns()} rate=48000")\n'
        'os.write(1, bytes([1, 0]) * 1600); say("ended reason=unplugged")'
    )
    recorder = _meeting(tmp_path, monkeypatch, helper, gone, _counting())
    recorder.start(tmp_path / "call.wav", include_system_audio=True)
    _until(lambda: recorder.endings)
    _held(tmp_path / "call.wav", 0.8, channels=2)
    samples = _samples(recorder.stop())
    assert np.count_nonzero(samples[:, 0]) == 1600
    assert np.count_nonzero(samples[:, 1]) > 8000
    assert [ending["input"] for ending in recorder.endings] == ["microphone"]


# Without the ffmpeg program


@pytest.mark.parametrize(
    ("macos", "says"),
    [
        (True, "to Automatic (Settings › Advanced) or run: brew install ffmpeg"),
        (False, "Run: sudo apt install ffmpeg"),
    ],
)
def test_a_missing_ffmpeg_program_is_said_with_how_to_get_it(
    tmp_path, monkeypatch, macos, says
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(audio, "IS_MACOS", macos)
    monkeypatch.setattr(mic_meter, "recorder_kind", lambda _config: "ffmpeg")
    chosen = AudioConfig(recorder="ffmpeg")
    with pytest.raises(
        audio.FfmpegMissing, match=re.escape(says)
    ):  # a recording, and scripts/check-microphone
        audio.AudioRecorder(chosen).start(tmp_path / "note.wav")
    with pytest.raises(audio.FfmpegMissing, match=re.escape(says)) as missing:  # setup's level bar
        mic_meter.open_microphone("USB", chosen)
    assert says in str(missing.value)[:80]  # all that the menu shows
    assert not (tmp_path / "note.wav").exists()


# Setup's level bar


def test_setup_hears_the_microphone_on_a_mac_without_ffmpeg(tmp_path, monkeypatch) -> None:
    """Talkies from the disk image has no ffmpeg program: the bar listens as a recording does,
    through the helper, else through PyAV, and says so when macOS doesn't allow it."""

    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(mic_meter, "recorder_kind", lambda _config: "native")
    monkeypatch.setattr(capture, "DeviceSource", Device)
    monkeypatch.setattr(mic, "FOUND_SECONDS", 30.0)
    counting = _program(tmp_path, "talkies-mic", _counting())
    monkeypatch.setattr(mic, "ready", lambda: counting)
    source = mic_meter.open_microphone("USB", AudioConfig())
    try:
        _until(lambda: any(source.read()))
    finally:
        source.close()
    assert source.process.poll() is not None  # the microphone is let go

    Device.opened.clear()
    for helper in (None, tmp_path / "gone"):
        monkeypatch.setattr(mic, "ready", lambda helper=helper: helper)
        assert mic_meter.open_microphone("USB", AudioConfig()).read()
    assert Device.opened == [("USB", 16000, 1)] * 2

    (tmp_path / "refused").mkdir()
    refusing = _program(tmp_path / "refused", "talkies-mic", 'say("refused reason=denied")')
    monkeypatch.setattr(mic, "ready", lambda: refusing)
    with pytest.raises(mic.MicrophoneRefused, match="isn’t allowed to use the microphone"):
        mic_meter.open_microphone("USB", AudioConfig())
