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
one_service.claim.__defaults__ = (0.5,)  # seconds to wait
sys.exit(cli.main(["daemon"]))
"""
FIRST = """
import socket, subprocess, sys, time, wave
from talkies import one_service
from talkies.config import data_dir
from talkies.daemon import socket_path

assert one_service.claim(lambda: False)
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
time.sleep(120)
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
def first(folders):
    """A service with a meeting under way, and a helper that outlives it."""

    process = subprocess.Popen([sys.executable, "-c", FIRST], stdout=subprocess.PIPE, text=True)
    helper = int(process.stdout.readline())
    yield process, helper
    process.kill()
    process.wait(10)
    os.kill(helper, signal.SIGKILL)


def start() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", SERVICE], capture_output=True, text=True, timeout=60
    )


def everything(folders: Path) -> dict[str, tuple[int, int, bytes]]:
    return {
        str(path): (path.stat().st_ino, path.stat().st_mtime_ns, content(path))
        for root in (folders, runtime_dir())
        for path in root.rglob("*")
    }


def content(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def free(wait: float = 0.0) -> bool:
    return one_service.claim(lambda: cli._listening(socket_path()), wait)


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


def test_a_helper_that_outlives_a_crash_doesnt_keep_the_next_one_out(first) -> None:
    assert not free()
    first[0].send_signal(signal.SIGKILL)
    first[0].wait(10)
    os.kill(first[1], 0)
    assert free()


def test_a_restart_waits_for_the_one_before_to_end(folders) -> None:
    one_service.lock_path().parent.mkdir(parents=True)
    ending = one_service.lock_path().open("a")
    fcntl.flock(ending, fcntl.LOCK_EX)
    threading.Timer(0.4, ending.close).start()
    began = time.monotonic()
    assert free(wait=10)
    assert 0.3 < time.monotonic() - began < 9


def test_one_from_before_the_lock_is_seen_by_its_socket(folders) -> None:
    socket_path().parent.mkdir(parents=True, exist_ok=True)
    older = socket.socket(socket.AF_UNIX)
    older.bind(str(socket_path()))
    older.listen()
    assert not free()
    older.close()  # crashed: the file is left
    assert socket_path().exists() and free()


def test_a_disk_without_locks_doesnt_keep_talkies_from_starting(folders, monkeypatch) -> None:
    def refuse(*_args) -> None:
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(one_service.fcntl, "flock", refuse)
    assert free()


def test_only_the_owner_can_open_the_lock(folders) -> None:
    assert free()
    assert one_service.lock_path().stat().st_mode & 0o777 == 0o600
    assert not os.get_inheritable(one_service._held)
