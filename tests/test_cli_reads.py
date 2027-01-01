"""Commands that only report say that Talkies isn't running, and never start it.

Starting it listens to the keyboard, whatever HOME it is given, so nobody should get it by asking
how things are."""

import argparse
import shutil
import socket
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from talkies import cli, updater
from talkies.importers import move

# What each asks a Talkies that runs; None for those that read History's or a settings file.
READS = {
    "status": "status",
    "inbox": "recording_inbox",
    "inbox status": "recording_inbox",
    "inbox scan .": "recording_inbox",
    "draft": "draft_snapshot",
    "todos": "todo_list",
    "todos list": "todo_list",
    "transform": "status",
    "mode": "modes",
    "speakers": "voices",
    "speakers 4": "voices",
    "speakers --people": "people",
    "chat --show": "chat_thread",
    "chat --show --meeting 4": "chat_thread",
    "context --print": "meeting_context",
    "context --print --minutes 5": "meeting_context",
    "calendar": "calendar_status",
    "calendar --next": "calendar_next",
    "shared-words": "shared_words",
    "shared-words status": "shared_words",
    "history": None,
    "history --search importer": None,
    "folders": None,
    "folders list": None,
    "templates": None,
    "templates list": None,
    "templates show general": None,
    "import": None,
    "export-dictionary": None,
    "uninstall --dry-run": None,
}
ASKS = [line for line, asked in READS.items() if asked]
# The same commands, told to do something: these may start it, as may the rest of ACTS.
CHANGES = [
    "transform Formal",
    "mode Exact",
    "mode Exact --default",
    "mode --clear",
    "speakers --name them-2=Priya",
    "speakers --again",
    "speakers --forget Priya",
    "chat --clear",
    "chat what was decided",
    "context",
    "context --copy",
    "calendar --allow",
]
# These work on files by themselves, and change or write one.
FILES = [
    "folders create Work",
    "templates delete mine",
    "shadow export",
    "import superwhisper --apply",
    "import superwhisper --undo",
    "export-dictionary words.csv",
    "uninstall",
    "update",
    "update --yes",
]
# Every other command: it records, changes something, opens the window, or is about the service.
ACTS = {
    *("toggle", "note", "command", "meeting", "start", "stop", "cancel", "undo", "ask"),
    "undo-paste",
    *("pause", "resume", "read", "next-agent", "cue"),
    *("private", "write-up", "dashboard", "shadow", "import-wispr", "export-benchmark"),
    *("benchmark", "transcribe", "download-model", "install", "setup", "restart", "doctor"),
    *(
        "compare-cloud",
        "transcribe-cloud",
        "clip",
        "visual",
        "reply",
        "captions",
        "crm",
        "collection",
        "format",
        "mcp",
        "agent-waiting",
        "receipt",
        "daemon",
        "tray",
        "app",
        "build-app",
        "update",
        "uninstall",
    ),
}


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Where the socket would be. Short: its path is limited to about 100 characters."""

    made = Path(tempfile.mkdtemp(prefix="tk", dir="/tmp"))
    monkeypatch.setattr(cli, "socket_path", lambda: made / "talkies.sock")
    yield made
    shutil.rmtree(made)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """What was started. Nothing can be, really: every way to is replaced."""

    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    calls: list[str] = []
    monkeypatch.setattr(cli, "_start_daemon", lambda: calls.append("daemon"))
    monkeypatch.setattr(cli, "_open_app", lambda *_a, **_k: calls.append("app") or 0)
    monkeypatch.setattr(cli, "setup", lambda **_k: calls.append("setup") or 1)
    monkeypatch.setattr(cli, "_launch", lambda _command: calls.append("terminal") or True)
    monkeypatch.setattr(move.superwhisper, "_chosen_folder", lambda: None)  # it asks macOS
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    # These two are every module's: a thread that an earlier test's service left isn't counted.
    here = threading.get_ident()

    def program(*_a: object, **_k: object) -> None:
        if threading.get_ident() == here:
            calls.append("program")

    monkeypatch.setattr(cli.subprocess, "run", program)
    monkeypatch.setattr(cli.subprocess, "Popen", program)
    return calls


def abandon(folder: Path) -> Path:
    """The socket a Talkies that crashed leaves: the file is there and nothing listens."""

    path = folder / "talkies.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as crashed:
        crashed.bind(str(path))
    return path


@pytest.mark.parametrize("crashed", [False, True], ids=["never started", "crashed"])
@pytest.mark.parametrize("line", READS)
def test_it_says_talkies_isnt_running_and_starts_nothing(
    line: str, crashed: bool, folder: Path, started: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = abandon(folder) if crashed else None
    status = cli.main(line.split())
    shown = capsys.readouterr()
    assert started == []
    if READS[line] is None:  # it has all it needs
        assert status == 0 and "isn't running" not in shown.out + shown.err
    else:
        assert status == 1
        answer, silent = (shown.out, shown.err) if line == "status" else (shown.err, shown.out)
        assert answer == "Talkies isn't running. `talkies dashboard` opens it.\n"
        assert silent == ""  # what is piped on is the transcript, never this
    assert path is None or path.exists()  # left for whoever does start it


@pytest.mark.parametrize("needed", ["first", "upgraded"])
@pytest.mark.parametrize("line", READS)
def test_a_package_is_neither_set_up_nor_restarted_by_it(
    line: str,
    needed: str,
    folder: Path,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "user_setup_needed", lambda: needed)
    monkeypatch.setattr(cli, "install_tray", lambda: started.append("tray"))
    monkeypatch.setattr(cli, "mark_user_setup", lambda: started.append("marked"))
    cli.main(line.split())
    assert started == []  # and it is still to do, for the next command that acts
    cli.main(["note"])
    assert started[0] == {"first": "setup", "upgraded": "program"}[needed]


@pytest.mark.parametrize("needed", ["first", "upgraded"])
def test_bare_help_leaves_package_setup_for_the_next_command(
    needed: str,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "_is_read", lambda: True)
    monkeypatch.setattr(cli, "user_setup_needed", lambda: needed)
    monkeypatch.setattr(cli, "busy", lambda: False)
    monkeypatch.setattr(cli, "_upgraded", lambda: started.append("upgraded"))
    assert cli.main([]) == 0
    assert started == []
    assert "usage: talkies" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["stop", "cancel"])
def test_ending_a_recording_starts_nothing_to_end(
    command: str,
    folder: Path,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)
    # Restarting it after an upgrade would end the recording before it could be stopped.
    monkeypatch.setattr(cli, "user_setup_needed", lambda: "upgraded")
    nothing = f"Talkies isn't running, so there is nothing to {command}.\n"
    assert cli.main([command]) == 1
    assert capsys.readouterr().err == nothing
    path = abandon(folder)
    assert cli.main([command]) == 1
    assert capsys.readouterr().err == nothing and path.exists()
    assert started == []

    sent: list[dict] = []
    monkeypatch.setattr(
        cli, "send_request", lambda request, **_how: sent.append(request) or {"ok": True}
    )
    assert cli.main([command]) == 0
    assert sent == [{"command": command}] and started == []


def test_undoing_a_paste_is_not_pasting_a_cancelled_dictation(monkeypatch, capsys) -> None:
    sent: list[dict] = []
    monkeypatch.setattr(
        cli,
        "ask_running",
        lambda request: sent.append(request) or {"ok": False, "error": "Nothing to undo"},
    )
    assert cli.main(["undo-paste"]) == 1
    assert sent == [{"command": "undo_paste"}] and "Nothing to undo" in capsys.readouterr().err


@pytest.mark.parametrize("line", ASKS)
def test_a_talkies_that_runs_is_asked(
    line: str, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, bool]] = []

    def send(request: dict, *, autostart: bool = True, **_how: object) -> dict:
        sent.append((request["command"], autostart))
        return {"ok": False, "error": "busy"}

    monkeypatch.setattr(cli, "send_request", send)
    assert cli.main(line.split()) == 1
    assert sent == [(READS[line], False)]


def test_a_talkies_too_busy_to_answer_is_not_called_stopped(
    started: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    slow = {"ok": False, "error": "Talkies daemon did not answer within 900 s", "timeout": True}
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: slow)
    assert cli.main(["status"]) == 1
    shown = capsys.readouterr()
    assert "isn't running" not in shown.out + shown.err and "did not answer" in shown.err


@pytest.mark.parametrize("line", CHANGES)
def test_the_same_command_told_to_do_something_still_starts_it(
    line: str, folder: Path, started: list[str]
) -> None:
    assert not cli.only_reads(cli.build_parser().parse_args(line.split()))
    cli.main(line.split())
    assert started == ["daemon"]


def test_looking_for_an_update_asks_github_and_starts_nothing(
    folder: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def check(*_a: object, **_k: object) -> None:
        asked.append("github")
        raise updater.UpdateError("GitHub didn't answer")

    monkeypatch.setattr(updater, "check", check)
    assert cli.only_reads(cli.build_parser().parse_args(["update", "--check"]))
    assert cli.main(["update", "--check"]) == 1
    assert asked == ["github"] and started == []


def test_every_command_is_known_to_read_or_to_act() -> None:
    """A new command belongs in READS, and in cli.only_reads, if it only reports. Otherwise it
    belongs in ACTS."""

    parser = cli.build_parser()
    (commands,) = (a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    assert set(commands.choices) == ACTS | {line.split()[0] for line in READS}
    for line in [*READS, "import superwhisper"]:
        assert cli.only_reads(parser.parse_args(line.split())), line
    for line in FILES:
        assert not cli.only_reads(parser.parse_args(line.split())), line
