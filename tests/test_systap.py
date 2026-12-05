import subprocess
from pathlib import Path

import pytest

from talkies import audio, systap
from talkies.config import AudioConfig


def test_process_taps_need_macos_14_2() -> None:
    assert not systap.supported("14.1")
    assert systap.supported("14.2") and systap.supported("15") and systap.supported("26.5")
    assert not systap.supported("garbage")


@pytest.fixture
def fake_mac(monkeypatch, tmp_path):
    monkeypatch.setattr(systap, "IS_MACOS", True)
    monkeypatch.setattr(systap, "supported", lambda version=None: True)
    monkeypatch.setattr(systap, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(systap.shutil, "which", lambda name: f"/usr/bin/{name}")
    builds: list[list[str]] = []

    def fake_run(command, **_kwargs):
        builds.append(command)
        Path(command[-1]).write_text("#!/bin/sh\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(systap.subprocess, "run", fake_run)
    return builds


def test_the_helper_is_built_once_per_source_version(fake_mac, tmp_path) -> None:
    path = systap.build()
    assert path == tmp_path / "bin" / "talkies-systap" and path.exists()
    assert fake_mac[0][:2] == ["/usr/bin/swiftc", "-O"]
    assert systap.build() == path and len(fake_mac) == 1  # unchanged source: no rebuild
    path.with_suffix(".sha256").write_text("old\n")
    systap.build()
    assert len(fake_mac) == 2  # the Swift source changed with an update


def test_without_swiftc_there_is_no_helper(fake_mac, monkeypatch) -> None:
    monkeypatch.setattr(systap.shutil, "which", lambda _name: None)
    assert systap.build() is None and fake_mac == []


def test_the_meeting_command_reads_the_speakers_from_the_helper() -> None:
    command = audio.recording_command(
        Path("meeting.wav"),
        AudioConfig(),
        include_system_audio=True,
        monitor_source=audio.SYSTEM_AUDIO_PIPE,
        macos=True,
    )
    second = command.index("-i", command.index("-i") + 1)
    assert command[second - 6 : second + 2] == [
        "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0"
    ]  # fmt: skip
    assert "[mic][out]amerge=inputs=2" in command[command.index("-filter_complex") + 1]


def test_stopping_never_waits_on_a_stuck_helper() -> None:
    stuck = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; sleep 30"])
    try:
        systap.stop(stuck)  # ignores SIGTERM, like a helper blocked on a permission prompt
        assert stuck.poll() is not None
    finally:
        if stuck.poll() is None:
            stuck.kill()
