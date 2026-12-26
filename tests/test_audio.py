import os
import threading
import time
from pathlib import Path

import pytest

from talkies import audio
from talkies.audio import AudioError, AudioRecorder, recording_command
from talkies.config import AudioConfig


def test_microphone_recording_command() -> None:
    command = recording_command(Path("voice.wav"), AudioConfig(microphone="mic"))
    assert command.count("-i") == 1
    assert command[command.index("-i") + 1] == "mic"
    assert command[-1] == "voice.wav"
    assert "-filter_complex" not in command
    # Each packet is written as it arrives, so the WAV grows while it records (live
    # transcription and the silence check read it).
    assert command[command.index("-flush_packets") + 1] == "1"


def test_meeting_recording_command_mixes_monitor() -> None:
    command = recording_command(
        Path("meeting.wav"),
        AudioConfig(microphone="mic"),
        include_system_audio=True,
        monitor_source="speakers.monitor",
    )
    assert command.count("-i") == 2
    assert "speakers.monitor" in command
    assert "-filter_complex" in command
    graph = command[command.index("-filter_complex") + 1]
    # Microphone left, speakers right.
    assert "pan=stereo|c0=c0[mic]" in graph and "pan=stereo|c1=c0[out]" in graph
    # Either side ending early never ends the recording (test_capture runs it).
    assert "[mic][out]amix=inputs=2:duration=longest:normalize=0" in graph
    assert command[command.index("-ac") + 1] == "2"


def test_meeting_refuses_to_start_without_speaker_monitor(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(audio.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(audio, "default_monitor_source", lambda: None)
    recorder = AudioRecorder(AudioConfig())
    with pytest.raises(AudioError, match="monitor source"):
        recorder.start(tmp_path / "meeting.wav", include_system_audio=True)


def test_the_tap_helper_is_stopped_if_ffmpeg_cannot_start(tmp_path, monkeypatch) -> None:
    from talkies import audio, systap
    from talkies.audio import AudioRecorder

    class Helper:
        stdout = None

    stopped = []
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(audio.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(systap, "available", lambda: tmp_path / "talkies-systap")
    monkeypatch.setattr(systap, "start", lambda _path: Helper())
    monkeypatch.setattr(systap, "stop", stopped.append)

    def refuse(*_args, **_kwargs):
        raise OSError("ffmpeg vanished")

    monkeypatch.setattr(audio.subprocess, "Popen", refuse)
    recorder = AudioRecorder(AudioConfig(microphone="mic"))
    with pytest.raises(OSError):
        recorder.start(tmp_path / "m.wav", include_system_audio=True)
    assert len(stopped) == 1  # not left capturing everything the Mac plays


def test_tail_level_reads_the_microphone_at_the_end_of_a_growing_wav(tmp_path) -> None:
    import struct
    import wave

    from talkies.audio import tail_level

    path = tmp_path / "meeting.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(16000)
        loud = struct.pack("<hh", 8000, 0) * 16000  # 1 s: microphone loud, speakers silent
        quiet = struct.pack("<hh", 3, 20000) * 32000  # 2 s: microphone dead, speakers loud
        out.writeframes(loud + quiet)
    peak, written = tail_level(path, 1.5, sample_rate=16000, channels=2)
    assert peak < 0.001 and abs(written - 3.0) < 0.01
    peak, _ = tail_level(path, 2.5, sample_rate=16000, channels=2)
    assert abs(peak - 8000 / 32768) < 0.001
    assert tail_level(tmp_path / "missing.wav", 1, sample_rate=16000, channels=1) == (0.0, 0.0)


def _pactl(listings: dict[str, object], default: str = "speakers"):
    import json
    from types import SimpleNamespace

    def run(command, **_kwargs):
        if command[:2] == ["pactl", "get-default-sink"]:
            return SimpleNamespace(returncode=0, stdout=default + "\n")
        return SimpleNamespace(returncode=0, stdout=json.dumps(listings.get(command[-1], [])))

    return run


def test_linux_records_the_output_the_call_plays_through(monkeypatch) -> None:
    monkeypatch.setattr(audio, "IS_MACOS", False)
    monkeypatch.setattr(audio.meetings, "_parent_pid", lambda _pid: 1)
    zoom = {"application.process.id": "77", "application.process.binary": "zoom"}
    listings = {
        "source-outputs": [{"properties": zoom}],
        "sinks": [{"index": 1, "name": "speakers"}, {"index": 2, "name": "headset"}],
        "sink-inputs": [
            {"sink": 1, "properties": {"application.process.id": "5"}},  # music, elsewhere
            {"sink": 2, "properties": zoom},
        ],
    }
    assert audio.default_monitor_source(_pactl(listings)) == "headset.monitor"
    # No call recording from the microphone (a manual recording): the default output.
    listings["source-outputs"] = []
    assert audio.default_monitor_source(_pactl(listings)) == "speakers.monitor"
    # pactl without JSON support: the default output too.
    assert audio.call_monitor_source(_pactl({"source-outputs": "not a list"})) is None


def test_a_meeting_reports_losing_the_speaker_side(monkeypatch) -> None:
    class Process:
        pid = 4312

        def __init__(self, code):
            self.code = code

        def poll(self):
            return self.code

    recorder = AudioRecorder(AudioConfig())
    recorder.process = Process(None)
    recorder.system_tap, recorder.system_source = Process(None), "tap"
    assert recorder.speaker_problem() is None
    recorder.system_tap = Process(1)  # the tap helper died mid-call
    assert "stopped" in recorder.speaker_problem()

    # Linux: the call moved to a headset after the recording started on the speakers.
    output = ["speakers.monitor"]
    monkeypatch.setattr(audio, "call_monitor_source", lambda: output[0])
    recorder.system_tap, recorder.system_source = None, "monitor"
    recorder.monitor = "speakers.monitor"
    assert recorder.speaker_problem(every=0) is None
    output[0] = "headset.monitor"
    assert "another output" in recorder.speaker_problem(every=0)
    assert "another output" in recorder.speaker_problem(every=3600)  # kept between checks
    # The headset the call began on is unplugged: PipeWire moves the call and this recording to
    # the speakers, and the warning had people stop a recording that went on well.
    reads = [{"source": 7, "properties": {"application.process.id": "4312"}}]
    sources = [{"index": 7, "name": "headset.monitor"}, {"index": 8, "name": "speakers.monitor"}]
    listings = {"source-outputs": reads, "sources": sources}
    monkeypatch.setattr(audio, "_pactl_list", lambda kind, _run: listings[kind])
    assert recorder.speaker_problem(every=0) is None
    reads[0]["source"] = 8  # it is still at the output that the call left
    assert "another output" in recorder.speaker_problem(every=0)
    reads[0] = {"source": 7, "properties": {"application.process.id": "5"}}  # another program
    assert "another output" in recorder.speaker_problem(every=0)


def _stuck_ffmpeg(tmp_path, monkeypatch, *, records: bool) -> Path:
    """An ffmpeg that heeds no interrupt, as the real one does while it waits for a device."""

    program = tmp_path / "bin" / "ffmpeg"
    program.parent.mkdir()
    write = 'head -c 40000 /dev/zero > "$out"' if records else ":"
    program.write_text(
        f"#!/bin/sh\ntrap '' INT\nfor out; do :; done\n{write}\n"
        "n=0; while [ $n -lt 100 ]; do sleep 0.1; n=$((n+1)); done\n"
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    return tmp_path / "dictation.wav"


def test_stopping_before_the_microphone_opened_is_quick(tmp_path, monkeypatch) -> None:
    path = _stuck_ffmpeg(tmp_path, monkeypatch, records=False)
    recorder = AudioRecorder(AudioConfig())
    recorder.start(path)
    began = time.monotonic()
    with pytest.raises(AudioError, match="empty"):
        recorder.stop()  # it took 10 seconds, with the next press waiting behind it
    assert time.monotonic() - began < 2
    assert recorder.process is None


def test_a_recording_still_opening_is_abandoned_at_once(tmp_path, monkeypatch) -> None:
    path = _stuck_ffmpeg(tmp_path, monkeypatch, records=False)
    recorder = AudioRecorder(AudioConfig(microphone="headset"))
    recorder.start(path)
    process = recorder.process
    began = time.monotonic()
    recorder.abandon()
    assert time.monotonic() - began < 2
    assert process.poll() is not None and recorder.process is None
    recorder.abandon()  # nothing to do, and no error
    recorder.start(path)  # the same recorder, and the same file, on another microphone
    recorder.abandon()


def _slow_ffmpeg(tmp_path, monkeypatch, on_interrupt: str) -> Path:
    path = _stuck_ffmpeg(tmp_path, monkeypatch, records=True)
    program = tmp_path / "bin" / "ffmpeg"
    program.write_text(program.read_text().replace("trap '' INT", on_interrupt))
    return path


def _recorded(path: Path) -> None:
    end = time.monotonic() + 10
    while time.monotonic() < end and not (path.exists() and path.stat().st_size == 40000):
        time.sleep(0.01)


def test_a_stop_waits_for_ffmpeg_and_not_a_moment_longer(tmp_path, monkeypatch) -> None:
    # Popen.wait(timeout) looks again ever less often, up to 50 ms after the end each time.
    path = _slow_ffmpeg(tmp_path, monkeypatch, "trap 'exit 0' INT")
    recorder = AudioRecorder(AudioConfig())
    recorder.start(path)
    _recorded(path)
    process = recorder.process
    waits = []
    wait = process.wait
    monkeypatch.setattr(process, "wait", lambda timeout=None: waits.append(timeout) or wait())
    assert recorder.stop() == path
    assert waits == [None]
    for thread in threading.enumerate():
        if thread.name == "talkies-ffmpeg-stop":
            thread.join(2)  # told at once that ffmpeg has ended, not after its 10 seconds
            assert not thread.is_alive()


def test_an_ffmpeg_that_will_not_stop_is_ended_and_its_sound_kept(tmp_path, monkeypatch) -> None:
    path = _stuck_ffmpeg(tmp_path, monkeypatch, records=True)
    monkeypatch.setattr(audio, "STOP_SECONDS", 0.2)
    recorder = AudioRecorder(AudioConfig())
    recorder.start(path)
    _recorded(path)
    process = recorder.process
    began = time.monotonic()
    assert recorder.stop() == path and path.stat().st_size == 40000
    assert 0.2 <= time.monotonic() - began < 2
    assert process.returncode != 0


def test_a_dictation_asks_pulseaudio_for_small_pieces_and_a_meeting_does_not() -> None:
    config = AudioConfig(microphone="mic")
    dictation = recording_command(Path("voice.wav"), config, macos=False)
    at = dictation.index("-fragment_size")
    assert dictation[at : at + 6] == ["-fragment_size", "3840", "-f", "pulse", "-i", "mic"]
    meeting = recording_command(Path("call.wav"), config, True, "speakers.monitor", macos=False)
    assert "-fragment_size" not in meeting
    assert "-fragment_size" not in recording_command(Path("voice.wav"), config, macos=True)


def test_the_built_in_microphone_is_found_among_others() -> None:
    devices = [
        {"value": "AirPods Pro", "label": "AirPods Pro", "transport": "bluetooth"},
        {"value": "Desk", "label": "Desk microphone", "transport": "usb"},
        {"value": "MacBook Pro Microphone", "label": "MacBook Pro Microphone"},
    ]
    assert audio.builtin_microphone(devices)["value"] == "MacBook Pro Microphone"
    assert audio.builtin_microphone(devices[:2]) is None
