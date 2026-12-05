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
    assert "[mic][out]amerge=inputs=2" in graph  # microphone left, speakers right
    assert ",apad[out]" in graph  # the speaker side ending early never ends the recording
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
