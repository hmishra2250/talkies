"""Explicit app-only audio never widens to another output source."""

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import audio, pauses, systap
from talkies.config import AudioConfig, Config, load_config


@pytest.mark.parametrize("value", [None, 3, "Zoom", "us.zoom.*", "us.zoom.xos --test", "a\nb.c"])
def test_app_scope_is_an_exact_identity(value):
    with pytest.raises(ValueError, match="bundle ID"):
        systap.app_bundle(value)


def test_source_option_is_saved_in_audio_and_can_be_cleared(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    assert instance.set_option("system_audio_app", "us.zoom.xos")["ok"]
    assert load_config().audio.system_audio_app == "us.zoom.xos"
    assert instance.set_option("system_audio_app", "")["ok"]
    assert load_config().audio.system_audio_app == ""
    with pytest.raises(ValueError, match="bundle ID"):
        instance.set_option("system_audio_app", "zoom")


def test_unavailable_scoped_capture_never_uses_loopback(monkeypatch):
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: None)
    monkeypatch.setattr(audio, "default_monitor_source", lambda: pytest.fail("broadened capture"))
    recorder = audio.AudioRecorder(AudioConfig(system_audio_app="us.zoom.xos"))
    recorder._system_audio_app = "us.zoom.xos"
    with pytest.raises(audio.NoCallSound, match="App-only audio"):
        recorder._speaker_side(True)


def test_unavailable_app_never_starts_the_recording(monkeypatch):
    def unavailable(command, **kwargs):
        if "--preflight" in command:
            return subprocess.CompletedProcess(command, 0, b"app-scope-v1\n", b"")
        return subprocess.CompletedProcess(command, 2, b"", b"")

    monkeypatch.setattr(systap.subprocess, "run", unavailable)
    monkeypatch.setattr(systap.subprocess, "Popen", lambda *a, **kw: pytest.fail("started"))
    with pytest.raises(RuntimeError, match="Open its call first"):
        systap.start(Path("helper"), app="us.zoom.xos")


def test_scoped_preflight_timeout_never_opens_a_capture(monkeypatch):
    def timed_out(*args, **kwargs):
        raise subprocess.TimeoutExpired("helper", 5)

    monkeypatch.setattr(systap.subprocess, "run", timed_out)
    monkeypatch.setattr(systap.subprocess, "Popen", lambda *a, **kw: pytest.fail("started"))
    with pytest.raises(RuntimeError, match="nothing was captured"):
        systap.start(Path("helper"), app="us.zoom.xos")


def test_scoped_preflight_and_stream_receive_the_same_identity(monkeypatch):
    commands = []

    def ready(command, **kwargs):
        commands.append(command)
        response = b"app-scope-v1\n" if "--preflight" in command else b"ready\n"
        return subprocess.CompletedProcess(command, 0, response, b"")

    def started(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(stderr=None)

    monkeypatch.setattr(systap.subprocess, "run", ready)
    monkeypatch.setattr(systap.subprocess, "Popen", started)
    systap.start(Path("helper"), app="us.zoom.xos")
    assert commands == [
        ["helper", "--preflight", "--app-scope-version"],
        ["helper", "--check-app", "us.zoom.xos"],
        ["helper", "--app", "us.zoom.xos"],
    ]


def test_older_helper_never_receives_a_capturing_command(tmp_path):
    # Reproduce the old helper's real argument contract without capturing audio.
    # It exits for --preflight but treats every other unknown flag as global capture.
    captured = tmp_path / "global-capture-started"
    helper = tmp_path / "old-helper"
    helper.write_text(
        f"#!{sys.executable}\n"
        "import sys\nfrom pathlib import Path\n"
        "if '--preflight' in sys.argv:\n"
        "    print('authorized')\n    sys.exit(0)\n"
        f"Path({str(captured)!r}).touch()\n"
    )
    helper.chmod(0o700)
    with pytest.raises(RuntimeError, match="Update the system audio helper"):
        systap.start(helper, app="us.zoom.xos")
    assert not captured.exists()


def test_scoped_helper_uses_the_same_explicit_identity_after_a_config_change(tmp_path, monkeypatch):
    class Recorder(audio.AudioRecorder):
        def _begin(self, destination, sink=None):
            self.destination = destination

    recorder = Recorder(AudioConfig(system_audio_app="us.zoom.xos"))
    recorder.start(tmp_path / "meeting.wav", include_system_audio=True)
    recorder.config.system_audio_app = ""
    launches = []
    helper = SimpleNamespace(stdout=None)
    monkeypatch.setattr(audio, "IS_MACOS", True)
    monkeypatch.setattr(systap, "available", lambda: Path("helper"))
    monkeypatch.setattr(systap, "start", lambda path, **kw: launches.append(kw) or helper)
    assert recorder._speaker_side(True) == (audio.SYSTEM_AUDIO_PIPE, helper)
    assert launches == [{"app": "us.zoom.xos"}]


def test_an_invalid_meeting_source_does_not_block_dictation(tmp_path):
    class Recorder(audio.AudioRecorder):
        def _begin(self, destination, sink=None):
            self.destination = destination

    recorder = Recorder(AudioConfig(system_audio_app="invalid app name"))
    recorder.start(tmp_path / "dictation.wav")
    assert recorder.destination == tmp_path / "dictation.wav"
    assert recorder._system_audio_app == ""


def test_resume_uses_the_new_microphone_and_preserves_the_recorded_rate():
    class Recorder:
        config = AudioConfig(microphone="old", system_audio_app="us.zoom.xos")

        def resume(self):
            self.opened = self.config

    recorder = Recorder()
    service = SimpleNamespace(
        recorder=recorder,
        config=Config(audio=AudioConfig(microphone="new", sample_rate=48000)),
        _recording_microphone=lambda: "new",
    )
    active = SimpleNamespace(sample_rate=16000, channels=1)
    assert pauses._capture_again(service, active, lambda *a, **kw: None) == "new"
    assert recorder.opened.microphone == "new" and recorder.opened.sample_rate == 16000
    assert recorder.config.microphone == "old"


@pytest.mark.skipif(sys.platform != "darwin", reason="requires Apple's Swift and Core Audio")
def test_native_scope_capability_exits_before_capture(tmp_path):
    if not shutil.which("swiftc") or not systap._developer_tools():
        pytest.skip("no Swift compiler")
    source = systap._source().decode()
    preflight = 'if CommandLine.arguments.contains("--preflight") {'
    block = preflight + source.split(preflight, 1)[1].split("func address(", 1)[0]
    harness = tmp_path / "preflight.swift"
    harness.write_text(
        'import Foundation\nfunc permission() -> String { "authorized" }\n'
        + block
        + '\nfatalError("reached capture")\n'
    )
    binary = tmp_path / "preflight"
    subprocess.run(["swiftc", str(harness), "-o", str(binary)], check=True, timeout=60)
    for arguments, response in [
        (["--preflight", "--app-scope-version"], b"app-scope-v1\n"),
        (["--preflight"], b"authorized\n"),
    ]:
        result = subprocess.run(
            [str(binary), *arguments], capture_output=True, check=True, timeout=10
        )
        assert result.stdout == response


@pytest.mark.skipif(sys.platform != "darwin", reason="requires Apple's Swift and Core Audio")
def test_native_descriptions_are_include_only_and_unavailable_never_becomes_global(tmp_path):
    if not shutil.which("swiftc") or not systap._developer_tools():
        pytest.skip("no Swift compiler")
    source = systap._source().decode()
    function = source.split("func captureDescription()", 1)[1].split(
        "guard let description = captureDescription()", 1
    )[0]
    harness = tmp_path / "scope.swift"
    harness.write_text(
        "import Foundation\nimport CoreAudio\n"
        'var appBundle: String? = "us.zoom.xos"\n'
        "var objects: [AudioObjectID] = [42, 43]\n"
        "let excluded: [AudioObjectID] = [1]\n"
        "func audioProcesses() -> [AudioObjectID] { objects }\n"
        "func captureDescription()" + function + "\n"
        "let scoped = captureDescription()!\n"
        "assert(!scoped.isExclusive && scoped.processes == [42, 43])\n"
        "objects = []\nassert(captureDescription() == nil)\n"
        "appBundle = nil\nlet global = captureDescription()!\n"
        "assert(global.isExclusive && global.processes == [1])\n"
        'appBundle = "us.zoom.xos"\nobjects = [77]\n'
        "assert(captureDescription()!.processes == [77])\n"
    )
    binary = tmp_path / "scope"
    subprocess.run(["swiftc", str(harness), "-o", str(binary)], check=True, timeout=60)
    subprocess.run([str(binary)], check=True, timeout=10)
