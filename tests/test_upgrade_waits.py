"""After a package upgrade (the .deb) the next command restarts the service on the new version,
and never while that would lose something: the real service answers here, and nothing is
restarted."""

from __future__ import annotations

import os
import pwd
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import FakeTranscriber, service

from talkies import cli, install
from talkies.daemon import TalkiesService

RESTARTED = [["systemctl", "--user", "try-restart", "talkies.service"], "tray", "marked"]


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TalkiesService:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    return service(tmp_path, monkeypatch)


@pytest.fixture
def calls(talkies: TalkiesService, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """What a command did about the upgrade. Its requests go to ``talkies``, never a socket."""

    made: list[object] = []
    left = {"needed": "upgraded"}

    def mark() -> None:
        left["needed"] = None
        made.append("marked")

    def run(command: list[str], **_how: object) -> SimpleNamespace:
        if command[0] == "systemctl":  # the service looks for windows with others
            made.append(command)
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "user_setup_needed", lambda: left["needed"])
    monkeypatch.setattr(cli, "mark_user_setup", mark)
    monkeypatch.setattr(cli, "install_tray", lambda: made.append("tray"))
    monkeypatch.setattr(cli, "send_request", lambda request, **_how: talkies.handle(request))
    monkeypatch.setattr(cli.subprocess, "run", run)
    return made


def test_an_idle_talkies_restarts_once_on_the_new_version(calls) -> None:
    assert cli._first_run("dashboard") is None
    assert calls == RESTARTED
    assert cli._first_run("dashboard") is None
    assert calls == RESTARTED  # done


def test_a_recording_is_finished_by_the_command_that_would_have_ended_it(
    talkies, calls, capsys
) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    # The shortcut's command, pressed again to stop: it used to restart the service first.
    assert cli.main(["toggle"]) == 0
    assert calls == []
    shown = capsys.readouterr()
    assert shown.out == "hello\nworld\n" and "The new version starts once" in shown.err
    assert [row["status"] for row in talkies.store.search()] == ["pasted"]
    assert cli._first_run("dashboard") is None  # idle now
    assert calls == RESTARTED


@pytest.mark.parametrize("command", ["toggle", "note"])
def test_a_note_that_cannot_be_written_never_keeps_a_recording_going(
    talkies, calls, monkeypatch, tmp_path, command: str
) -> None:
    told: list[str] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda summary, *_a, **_k: told.append(summary))
    monkeypatch.setattr(install.package, "info", lambda: {"version": "0.2.0"})
    monkeypatch.setattr(install, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: False, raising=False)
    mark = install.setup_mark()
    mark.write_text("0.1.0\n", encoding="utf-8")
    mark.chmod(0o400)  # as on a full disk: it can be read, not written
    talkies.handle({"command": "start", "mode": "dictation" if command == "toggle" else "note"})
    assert talkies.active
    assert cli.main([command]) == 0
    assert talkies.active is None and calls == []
    assert "Talkies was updated" in told


def test_an_update_that_cannot_be_finished_does_not_stop_the_command(
    calls, monkeypatch, capsys
) -> None:
    def full() -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli, "mark_user_setup", full)
    assert cli._first_run("toggle") is None  # go on with it
    assert calls == RESTARTED[:2]
    assert "couldn't finish the update" in capsys.readouterr().err


def test_a_transcription_is_waited_for(talkies, calls) -> None:
    begun, go = threading.Event(), threading.Event()

    class Slow(FakeTranscriber):
        def transcribe(self, path: Path):
            begun.set()
            assert go.wait(20)
            return super().transcribe(path)

    talkies.transcriber = Slow()
    talkies.handle({"command": "start", "mode": "dictation"})
    stopping = threading.Thread(target=talkies.handle, args=({"command": "stop"},))
    stopping.start()
    try:
        assert begun.wait(20)
        assert talkies.active is None  # nothing records: the words are still being made
        assert cli._first_run("dashboard") is None
        assert calls == []
    finally:
        go.set()
        stopping.join(20)
    assert cli._first_run("dashboard") is None
    assert calls == RESTARTED
    assert [row["status"] for row in talkies.store.search()] == ["pasted"]


@pytest.mark.parametrize("work", ["_writing_up", "_separating"])
def test_a_write_up_and_telling_voices_apart_are_waited_for(talkies, calls, work: str) -> None:
    getattr(talkies, work).add(7)
    assert cli._first_run("dashboard") is None
    assert calls == []
    getattr(talkies, work).clear()
    assert cli._first_run("dashboard") is None
    assert calls == RESTARTED


@pytest.mark.parametrize(
    ("answer", "restarts"),
    [
        # Running, and too busy to say so.
        ({"ok": False, "error": "did not answer within 5 s", "timeout": True}, False),
        ({"ok": False, "error": "Could not reach it", "unreachable": True}, True),  # not running
    ],
)
def test_a_talkies_that_does_not_answer_is_left_alone(
    calls, monkeypatch, answer: dict, restarts: bool
) -> None:
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: answer)
    assert cli._first_run("dashboard") is None
    assert calls == (RESTARTED if restarts else [])


def test_the_window_is_told_that_an_update_waits(tmp_path, monkeypatch) -> None:
    package = {"version": "0.1.0+400.g0a0a0a0a0"}
    monkeypatch.setattr("talkies.update_flow.package.info", lambda: dict(package))
    talkies = service(tmp_path, monkeypatch)

    def waiting() -> str:
        return talkies.status()["update"]["waiting"]

    assert waiting() == ""
    package["version"] = "0.2.0+412.g1b1b1b1b1"  # apt put another in its place
    assert waiting() == "0.2.0+412.g1b1b1b1b1"
    # What runs is still the first, whatever is on disk.
    assert talkies.handle({"command": "update_status"})["update"]["build"] == "0.1.0+400.g0a0a0a0a0"
    package.clear()  # halfway through dpkg's work, or removed
    assert waiting() == ""


def test_setup_while_talkies_is_busy_leaves_the_restart_to_be_done(
    talkies, monkeypatch, capsys
) -> None:
    """The .deb's first run from the app grid, over a Talkies installed another way: marked as
    done, that one ran on, and nobody saw the line that said so."""

    told: list[str] = []
    ran: list[str] = []

    def systemctl(command, **_how):
        if command[0] == "systemctl":
            ran.append(command[2])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("talkies.daemon.notify", lambda summary, *_a, **_k: told.append(summary))
    monkeypatch.setattr(install.package, "info", lambda: {"version": "0.2.0"})
    monkeypatch.setattr(install, "_run", systemctl)
    monkeypatch.setattr(cli.subprocess, "run", systemctl)
    monkeypatch.setattr(cli, "send_request", lambda request, **_how: talkies.handle(request))
    for name in ("install_tray", "install_desktop_entry", "install_hotkey"):
        monkeypatch.setattr(install, name, lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "install_tray", lambda: None)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)

    unit = Path(os.environ["XDG_CONFIG_HOME"]) / "systemd/user/talkies.service"
    # Not the one of whoever runs the tests (conftest.py): it was written over once.
    assert not unit.is_relative_to(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config")
    talkies.handle({"command": "start", "mode": "dictation"})
    assert cli._first_run("dashboard") is None
    assert unit.exists()
    assert "restart" not in ran and talkies.active
    assert "The new version starts once" in capsys.readouterr().err
    assert cli._first_run("dashboard") is None
    assert told.count("Talkies was updated") == 1
    talkies.handle({"command": "stop"})
    assert cli._first_run("dashboard") is None
    assert ran[-1] == "try-restart"
    ran.clear()
    assert cli._first_run("dashboard") is None
    assert ran == []  # done
