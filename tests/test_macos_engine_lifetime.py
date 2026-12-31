"""Executable native probes use isolated locks, never the installed Talkies process."""

from __future__ import annotations

import fcntl
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from talkies import macos_window


@pytest.mark.parametrize(
    "observations, expected",
    [
        ([(None, 0), (True, 1), (None, 10)], [None, None, None]),
        ([(False, 0), (False, 3.99), (False, 4), (False, 9)], ["stopped", None, "close", None]),
        (
            [(False, 0), (True, 1), (False, 2), (False, 5), (False, 6)],
            ["stopped", "recovered", "stopped", None, "close"],
        ),
        ([(False, 0), (None, 20), (True, 21)], ["stopped", None, "recovered"]),
    ],
)
def test_fallback_waits_for_a_proved_exit_and_a_bounded_restart(observations, expected):
    lifetime = macos_window.EngineWindowLifetime()
    assert [lifetime.observe(held, now) for held, now in observations] == expected


@pytest.fixture(scope="module")
def native_probe(tmp_path_factory):
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        pytest.skip("needs the Mac Swift compiler")
    folder = tmp_path_factory.mktemp("mac-lifetime")
    source = macos_window._source().decode()
    definitions = source[
        source.index("enum EngineLease {") : source.index("@MainActor\nfinal class Bridge:")
    ]
    driver = folder / "probe.swift"
    driver.write_text(
        "import Foundation\nimport Darwin\n"
        + definitions
        + """
@main struct Probe {
    static func main() {
        if CommandLine.arguments[1] == "lock" {
            print(EngineLease.held(at: CommandLine.arguments[2]).map { String($0) } ?? "unknown")
        } else {
            var lifetime = EngineWindowLifetime()
            for pair in CommandLine.arguments.dropFirst(2) {
                let parts = pair.split(separator: ":")
                let held: Bool? = parts[0] == "unknown" ? nil : parts[0] == "true"
                let event = lifetime.observe(held, now: Double(parts[1])!)
                print(event.map { String(describing: $0) } ?? "-")
            }
        }
    }
}
"""
    )
    executable = folder / "probe"
    built = subprocess.run(
        ["swiftc", "-parse-as-library", "-swift-version", "5", str(driver), "-o", str(executable)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert built.returncode == 0, built.stderr
    return executable


def probe(executable: Path, *arguments: str) -> list[str]:
    return subprocess.check_output([str(executable), *arguments], text=True, timeout=5).splitlines()


def test_native_grace_and_recovery_do_not_close_on_unknown_or_a_replacement(native_probe):
    assert probe(
        native_probe,
        "events",
        "unknown:0",
        "true:1",
        "false:2",
        "unknown:20",
        "true:21",
        "false:22",
        "false:25.9",
        "false:26",
        "false:28",
        "true:30",
    ) == ["-", "-", "stopped", "-", "recovered", "stopped", "-", "close", "-", "recovered"]


def test_native_observer_never_creates_a_lock_or_accepts_a_symlink(native_probe, tmp_path):
    lock = tmp_path / "service.lock"
    assert probe(native_probe, "lock", str(lock)) == ["unknown"]
    assert not lock.exists()
    lock.write_text("")
    link = tmp_path / "link"
    link.symlink_to(lock)
    assert probe(native_probe, "lock", str(link)) == ["unknown"]
    assert probe(native_probe, "lock", str(tmp_path)) == ["unknown"]
    assert probe(native_probe, "lock", str(lock)) == ["false"]
    with lock.open() as stream:
        # The read-only probe left no ownership behind.
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert probe(native_probe, "lock", str(lock)) == ["true"]


@pytest.mark.parametrize("abrupt", [False, True], ids=["normal-exit", "sigkill"])
def test_native_lock_follows_actual_engine_exit_and_restart(native_probe, tmp_path, abrupt):
    lock = tmp_path / "service.lock"
    code = (
        "import fcntl,os,sys; "
        "fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600); "
        "fcntl.flock(fd,fcntl.LOCK_EX); print('ready',flush=True); sys.stdin.read()"
    )
    for restart in range(2):
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(lock)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert child.stdout.readline() == "ready\n"
            assert probe(native_probe, "lock", str(lock)) == ["true"]
            if abrupt and restart == 0:
                os.kill(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
            else:
                child.communicate("", timeout=5)
            assert probe(native_probe, "lock", str(lock)) == ["false"]
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
