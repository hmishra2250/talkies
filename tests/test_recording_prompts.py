"""Feedback must stay outside meeting audio, including on failed or overlapping starts."""

import subprocess
import wave
from pathlib import Path

import pytest
from test_service import service

from talkies import media
from talkies.audio import AudioError
from talkies.config import config_dir, load_config


def track_capture(instance, monkeypatch):
    heard = []
    start, stop = instance.recorder.start, instance.recorder.stop

    def begin(path, **kwargs):
        heard.append("open")
        return start(path, **kwargs)

    def end():
        result = stop()
        heard.append("closed")
        return result

    monkeypatch.setattr(instance.recorder, "start", begin)
    monkeypatch.setattr(instance.recorder, "stop", end)
    monkeypatch.setattr(instance.speakers, "play", heard.append)
    monkeypatch.setattr(instance.speakers, "meeting_prompt", heard.append)
    return heard


def test_spoken_prompts_are_opt_in_and_frame_capture_only_once(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    events = track_capture(instance, monkeypatch)
    instance.start("meeting")
    instance.stop()
    assert events == ["open", "closed"]
    events.clear()
    monkeypatch.setattr(media, "player", lambda: ["pw-play"])
    instance.set_option("meeting_prompts", True)
    assert load_config(config_dir() / "config.toml").behavior.meeting_prompts
    instance.config.behavior.sound_cues = True
    instance.start("meeting")
    with pytest.raises(RuntimeError, match="Already recording"):
        instance.start("meeting")
    assert events == ["starting", "open"]
    instance.stop()
    assert events == ["starting", "open", "closed", "stopped"]


@pytest.mark.parametrize("mode", ["dictation", "note", "command"])
def test_stop_tone_follows_recorder_shutdown_without_meeting_speech(tmp_path, monkeypatch, mode):
    instance = service(tmp_path, monkeypatch)
    events = track_capture(instance, monkeypatch)
    instance.config.behavior.meeting_prompts = True
    instance.config.behavior.sound_cues = True
    instance.start(mode)
    instance.stop(cancelled=True)
    assert events == ["open", "start", "closed", "stop"]


def test_failed_shutdown_never_says_stopped(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    events = track_capture(instance, monkeypatch)
    instance.config.behavior.meeting_prompts = True
    instance.start("meeting")
    with monkeypatch.context() as patch:

        def failed():
            raise AudioError("still open")

        patch.setattr(instance.recorder, "stop", failed)
        patch.setattr(instance.recorder, "process", object(), raising=False)
        with pytest.raises(AudioError, match="still open"):
            instance.stop()
    assert events == ["starting", "open"]
    instance.stop()
    assert events[-2:] == ["closed", "stopped"]


def test_failed_open_never_claims_success(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    events = track_capture(instance, monkeypatch)
    instance.config.behavior.meeting_prompts = True

    def fail(*args, **kwargs):
        raise RuntimeError("cannot open")

    monkeypatch.setattr(instance.recorder, "start", fail)
    with pytest.raises(RuntimeError, match="cannot open"):
        instance.start("meeting")
    assert events == ["starting"]


def test_missing_playback_does_not_break_meeting_capture(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(media, "IS_MACOS", False)
    monkeypatch.setattr(media, "player", lambda: None)
    with pytest.raises(ValueError, match="player"):
        instance.set_option("meeting_prompts", True)
    instance.config.behavior.meeting_prompts = True
    instance.start("meeting")
    assert instance.stop()["ok"]


def test_linux_plays_only_bundled_words_and_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", False)
    monkeypatch.setattr(media, "player", lambda: ["pw-play"])
    calls = []

    def play(argv, **kwargs):
        calls.append((argv, kwargs["timeout"]))
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(media.subprocess, "run", play)
    speakers = media.Speakers(tmp_path / "marker")
    for word in ("starting", "stopped"):
        speakers.meeting_prompt(word)
    assert len(calls) == 2
    for (argv, timeout), word in zip(calls, ("starting", "stopped"), strict=True):
        assert argv[0] == "pw-play" and len(argv) == 2
        assert 0 < timeout <= 2.5
        path = Path(argv[1])
        assert path.name == f"{word}.wav"
        with wave.open(str(path)) as audio:
            assert audio.getnchannels() == 1
            assert 0.4 < audio.getnframes() / audio.getframerate() < 1.5


def test_mac_waits_for_prompt_but_stops_a_stuck_player(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", True)
    events = []

    class Stuck:
        def play(self):
            events.append("playing")
            return True

        def duration(self):
            return 60.0

        def stop(self):
            events.append("stopped")

    monkeypatch.setattr(media, "_mac_sound", lambda _path: Stuck())
    monkeypatch.setattr(media.time, "sleep", events.append)
    media.Speakers(tmp_path / "marker").meeting_prompt("starting")
    assert events == ["playing", 2.0, "stopped"]
