"""A second Talkies service harms nothing, and the next one isn't kept out. No test here starts a
real one, which would listen to the keyboard: where the lock lets it through, a stand-in opens the
History, which is what harms a recording still being written."""

from __future__ import annotations

import fcntl
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli, one_service
from talkies.config import runtime_dir
from talkies.daemon import socket_path

SERVICE = """
import sys
from talkies import cli, daemon, one_service

class Daemon:
    def serve(self):
        print(len(daemon.TalkiesService().store.recent(10)), "in History", flush=True)

cli.Daemon = Daemon
one_service.RUNNING_SECONDS, one_service.SILENT_SECONDS = 0.5, float(sys.argv[1])
sys.exit(cli.main(["daemon"]))
"""
FIRST = """
import json, socket, subprocess, sys, time, wave
from talkies import one_service
from talkies.config import data_dir
from talkies.daemon import socket_path

one_service.claim(lambda: False, lambda: False)
folder = data_dir() / "recordings"
folder.mkdir(parents=True)
recording = wave.open(str(folder / "2026-12-23_10-00-00-000000-meeting.wav"), "wb")
recording.setnchannels(1), recording.setsampwidth(2), recording.setframerate(16000)
recording.writeframes(b"\\x01\\x02" * 80000)
recording._file.flush()
socket_path().parent.mkdir(parents=True, exist_ok=True)
server = socket.socket(socket.AF_UNIX)
server.bind(str(socket_path()))
server.listen()
helper = subprocess.Popen(["sleep", "120"], close_fds=False)
print(helper.pid, flush=True)
while sys.argv[1] == "answers":
    asked = server.accept()[0]
    if asked.recv(1000):
        asked.sendall(json.dumps({"ok": True}).encode() + b"\\n")
    asked.close()
time.sleep(120)  # shutting down: the socket takes connections still, and nobody reads them
"""


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """Folders of its own, the socket's with a path short enough for one."""

    run = Path(tempfile.mkdtemp(prefix="tk"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.setattr(one_service, "_held", None)
    yield tmp_path
    if one_service._held is not None:
        os.close(one_service._held)
    shutil.rmtree(run)


@pytest.fixture
def first(folders, request):
    """A service with a meeting under way, and a helper that outlives it. It answers requests,
    unless the test's parameter is "silent"."""

    process = subprocess.Popen(
        [sys.executable, "-c", FIRST, getattr(request, "param", "answers")],
        stdout=subprocess.PIPE,
        text=True,
    )
    helper = int(process.stdout.readline())
    yield process, helper
    process.kill()
    process.wait(10)
    os.kill(helper, signal.SIGKILL)


def start(silent_seconds: float = 40) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", SERVICE, str(silent_seconds)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def everything(folders: Path) -> dict[str, tuple[int, int, bytes]]:
    return {
        str(path): (path.stat().st_ino, path.stat().st_mtime_ns, content(path))
        for root in (folders, runtime_dir())
        for path in root.rglob("*")
    }


def content(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def free(monkeypatch, wait: float = 0.0) -> bool:
    monkeypatch.setattr(one_service, "SILENT_SECONDS", wait)
    listens = lambda: cli._listening(socket_path())  # noqa: E731
    return one_service.claim(listens, lambda: False) is one_service.Other.NONE


def test_a_second_one_changes_nothing_and_takes_over_once_the_first_has_ended(
    folders, first
) -> None:
    before = everything(folders)
    second = start()
    # 0: systemd (Restart=on-failure) and launchd leave it at that, and start no other.
    assert (second.returncode, second.stdout) == (0, "")
    assert second.stderr.strip().endswith("Talkies is already running.")
    assert everything(folders) == before
    first[0].kill()
    first[0].wait(10)
    os.kill(first[1], 0)  # its helper is still there
    assert start().stdout == "1 in History\n"  # recovered now, not while it was being written


@pytest.mark.parametrize("first", ["silent"], indirect=True)
def test_one_that_never_finishes_shutting_down_is_a_failure_to_try_again_after(
    folders, first
) -> None:
    before = everything(folders)
    second = start(silent_seconds=1.5)
    # 1: systemd and launchd start it again; with 0 there would be no Talkies once this one ends.
    assert (second.returncode, second.stdout) == (1, "")
    assert second.stderr.strip().endswith("Try again in a minute.")
    assert everything(folders) == before


def test_one_that_shuts_down_for_longer_than_a_running_one_is_waited_for(
    folders, monkeypatch
) -> None:
    monkeypatch.setattr(one_service, "RUNNING_SECONDS", 0.1)
    one_service.lock_path().parent.mkdir(parents=True)
    ending = one_service.lock_path().open("a")
    fcntl.flock(ending, fcntl.LOCK_EX)
    threading.Timer(0.6, ending.close).start()
    assert free(monkeypatch, wait=20)


def test_an_older_one_shutting_down_isnt_asked_until_it_seems_gone(folders, monkeypatch) -> None:
    """macOS refuses connections to a socket nobody reads from once 64 of them wait."""

    now = 0.0
    connections = 0

    def passes(seconds: float) -> None:
        nonlocal now
        now += seconds

    def connects(answer: bool, seconds: float) -> bool:
        nonlocal connections
        connections += 1
        passes(seconds)
        return answer

    clock = SimpleNamespace(monotonic=lambda: now, sleep=passes)
    monkeypatch.setattr(one_service, "time", clock)
    # Connecting takes no time; nobody answers for the 2 s that cli.py waits.
    other = one_service.claim(lambda: connects(True, 0), lambda: connects(False, 2))
    assert other is one_service.Other.SILENT
    assert now >= 60 and connections < 64


def test_a_helper_that_outlives_a_crash_doesnt_keep_the_next_one_out(first, monkeypatch) -> None:
    assert not free(monkeypatch)
    first[0].send_signal(signal.SIGKILL)
    first[0].wait(10)
    os.kill(first[1], 0)
    assert free(monkeypatch)


@pytest.mark.parametrize("first", ["silent"], indirect=True)
@pytest.mark.parametrize("ending", [signal.SIGTERM, signal.SIGKILL])
def test_window_can_distinguish_a_busy_engine_from_a_dead_one(first, ending):
    engine, helper = first
    assert one_service.held() is True
    engine.send_signal(ending)
    engine.wait(10)
    os.kill(helper, 0)
    assert one_service.lock_path().exists() and socket_path().exists()
    assert one_service.held() is False
    assert one_service.claim(lambda: False, lambda: False) is one_service.Other.NONE
    assert one_service.held() is True


def test_window_never_creates_a_lock_or_treats_probe_errors_as_exit(folders, monkeypatch):
    path = one_service.lock_path()
    assert one_service.held() is None
    assert not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir()
    assert one_service.held() is None
    path.rmdir()
    path.symlink_to(path.parent)
    assert one_service.held() is None
    path.unlink()
    path.touch()
    assert one_service.held() is False

    def refused(*args):
        raise OSError("Locks unavailable")

    monkeypatch.setattr(one_service.fcntl, "flock", refused)
    assert one_service.held() is None


def test_a_restart_waits_for_the_one_before_to_end(folders, monkeypatch) -> None:
    one_service.lock_path().parent.mkdir(parents=True)
    ending = one_service.lock_path().open("a")
    fcntl.flock(ending, fcntl.LOCK_EX)
    threading.Timer(0.4, ending.close).start()
    began = time.monotonic()
    assert free(monkeypatch, wait=10)
    assert 0.3 < time.monotonic() - began < 9


def test_one_from_before_the_lock_is_seen_by_its_socket(folders, monkeypatch) -> None:
    socket_path().parent.mkdir(parents=True, exist_ok=True)
    older = socket.socket(socket.AF_UNIX)
    older.bind(str(socket_path()))
    older.listen()
    assert not free(monkeypatch)
    older.close()  # crashed: the file is left
    assert socket_path().exists() and free(monkeypatch)


def test_a_disk_without_locks_doesnt_keep_talkies_from_starting(folders, monkeypatch) -> None:
    def refuse(*_args) -> None:
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(one_service.fcntl, "flock", refuse)
    assert free(monkeypatch)


def test_only_the_owner_can_open_the_lock(folders, monkeypatch) -> None:
    assert free(monkeypatch)
    assert one_service.lock_path().stat().st_mode & 0o777 == 0o600
    assert not os.get_inheritable(one_service._held)
