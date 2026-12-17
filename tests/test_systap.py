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
    monkeypatch.setattr(systap, "_developer_tools", lambda: True)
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
    assert "[mic][out]amix=inputs=2" in command[command.index("-filter_complex") + 1]


def test_stopping_never_waits_on_a_stuck_helper() -> None:
    stuck = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; sleep 30"])
    try:
        systap.stop(stuck)  # ignores SIGTERM, like a helper blocked on a permission prompt
        assert stuck.poll() is not None
    finally:
        if stuck.poll() is None:
            stuck.kill()


def test_no_developer_tools_means_no_build_and_no_install_dialog(fake_mac, monkeypatch) -> None:
    monkeypatch.setattr(systap, "_developer_tools", lambda: False)
    assert systap.build() is None and fake_mac == []  # the swiftc shim was never run


def test_a_failed_build_is_not_retried_until_install(fake_mac, monkeypatch, tmp_path) -> None:
    def failing_run(command, **_kwargs):
        fake_mac.append(command)
        return subprocess.CompletedProcess(command, 1, "", "error: no SDK")

    monkeypatch.setattr(systap.subprocess, "run", failing_run)
    assert systap.build() is None and len(fake_mac) == 1
    assert systap.available() is None and len(fake_mac) == 1  # remembered
    systap.available(retry=True)
    assert len(fake_mac) == 2  # install tries again


def test_helper_health_is_drained_without_unrelated_output(caplog):
    import io
    import logging

    caplog.set_level(logging.INFO, logger=systap.__name__)
    stream = io.BytesIO(
        b"unrelated device name\n"
        b"talkies-systap: health callbacks=301 callback_gap_ms=10 received_samples=1 "
        b"nonzero_samples=0 padded_samples=90 restarts=1\n"
        b"talkies-systap: capture callbacks stalled; restarting IO (attempt 1/3)\n"
        b"talkies-systap: output format changed: private device\n"
        b"talkies-systap: error: internal error detail (status 7)\n"
    )
    systap._read_diagnostics(stream)
    assert stream.closed
    assert "callbacks=301" in caplog.text and "padded_samples=90" in caplog.text
    assert "restarting IO" in caplog.text
    assert "format changed" in caplog.text and "error" in caplog.text
    assert "device" not in caplog.text and "internal error detail" not in caplog.text
