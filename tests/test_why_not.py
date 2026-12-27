"""When Talkies can't start, or started without some of the person's files, whoever is asked says
why: the menu, `talkies status`, and never in the system's own words."""

from __future__ import annotations

import errno
import sqlite3

import pytest
from test_service import service

from talkies import cli, macos_app, platform, why_not
from talkies.linux_tray import linux_menu_items
from talkies.store import TranscriptStore

TROUBLE = {
    "kind": "settings",
    "file": "/home/kim/.config/talkies/config.toml",
    "line": 12,
    "short": "config.toml can’t be read at line 12",
    "text": "Talkies can’t read line 12 of its settings file, config.toml.",
}
GOOD = {"ok": True, "state": "idle", "model_loaded": True}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name in ("CONFIG", "STATE", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))


def refusal(code: int, name: str = "/home/kim/config.toml.s5jwspjp") -> OSError:
    return OSError(code, "Permission denied", name)


@pytest.mark.parametrize(
    "error",
    [
        refusal(errno.EACCES),
        refusal(errno.EROFS),
        refusal(errno.ENOENT),
        refusal(errno.ENOSPC),
        refusal(errno.EIO),
    ],
)
def test_the_systems_errors_are_sentences(error) -> None:
    said = platform.in_words(error)
    assert "Errno" not in said and "s5jwspjp" not in said and said.endswith(".")


def test_other_errors_are_said_as_they_are() -> None:
    assert platform.in_words(ValueError("Not a switch: x")) == "Not a switch: x"
    assert platform.in_words(OSError("The microphone is gone")) == "The microphone is gone"


def test_a_history_in_use_is_said_so(tmp_path) -> None:
    holder = sqlite3.connect(tmp_path / "one.sqlite3", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError) as held:
        sqlite3.connect(tmp_path / "one.sqlite3", timeout=0).execute("CREATE TABLE a (b)")
    holder.close()
    assert "Another program is using" in platform.in_words(held.value)


def cant_open(folder) -> sqlite3.OperationalError:
    with pytest.raises(sqlite3.OperationalError) as refused:
        sqlite3.connect(folder / "gone" / "history.sqlite3").execute("CREATE TABLE a (b)")
    return refused.value


def test_a_full_disk_is_said_so_when_sqlite_only_cant_open_a_file(tmp_path, monkeypatch) -> None:
    """With nothing free at all there is no room for its journal, and it doesn't say why."""

    from talkies.finishing import why_unsaved

    (tmp_path / "state/talkies").mkdir(parents=True)
    error = cant_open(tmp_path)
    assert "isn’t allowed to change its history" in platform.in_words(error)  # there is room

    def full(**_how):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(platform.tempfile, "TemporaryFile", full)
    assert platform.in_words(error) == "The disk is full. Make room on it, then try again."
    assert why_unsaved(error) == "the disk is full"
    assert not platform.disk_full(sqlite3.OperationalError("database is locked"))


def test_a_damaged_history_is_said_so_in_the_terminal_with_what_to_do(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    database = tmp_path / "state/talkies/history.sqlite3"
    TranscriptStore(database)
    database.write_bytes(b"not a history" * 1000)
    assert cli.main(["export-benchmark", str(tmp_path / "out.json")]) == 1
    said = capsys.readouterr().err
    assert "history is damaged. Restart Talkies" in said and "file is not" not in said


def test_a_service_that_gives_up_leaves_the_reason_and_the_next_removes_it(monkeypatch) -> None:
    def refused():
        raise refusal(errno.EACCES)

    monkeypatch.setattr(cli.one_service, "claim", lambda *_: cli.one_service.Other.NONE)
    monkeypatch.setattr(cli.os, "umask", lambda _mask: 0)
    monkeypatch.setattr(cli, "Daemon", refused)
    with pytest.raises(OSError):
        cli.main(["daemon"])
    assert "isn’t allowed to use the files in /home/kim" in why_not.read()

    class Fine:
        def serve(self):
            assert why_not.read() == ""

    monkeypatch.setattr(cli, "Daemon", Fine)
    assert cli.main(["daemon"]) == 0


def test_status_says_why_talkies_isnt_running(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: {"ok": False, "unreachable": True})
    why_not.note(refusal(errno.EACCES))
    assert cli.main(["status"]) == 1
    said = capsys.readouterr().out
    assert "isn't running" in said and "isn’t allowed to use the files in /home/kim" in said


def test_status_says_what_couldnt_be_read(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        cli, "send_request", lambda *_a, **_k: {**GOOD, "troubles": [TROUBLE, TROUBLE]}
    )
    assert cli.main(["status"]) == 0
    out, err = capsys.readouterr()
    assert out == "idle\n"  # as scripts read it
    assert err.count(TROUBLE["text"]) == 2


@pytest.mark.parametrize("items", [macos_app.menu_items, linux_menu_items])
def test_the_menus_name_the_file_and_open_the_window(items) -> None:
    status = {**GOOD, "troubles": [TROUBLE]}
    (row,) = [one for one in items(macos_app.menu_state(status), status) if "line 12" in one.title]
    assert row.action == "openWindow:" and row.enabled and row.tooltip == TROUBLE["text"]


@pytest.mark.parametrize("items", [macos_app.menu_items, linux_menu_items])
def test_the_menus_say_why_talkies_isnt_running(items) -> None:
    stopped = {"ok": False, "unreachable": True, "why": "Another program is using it."}
    state = macos_app.menu_state(stopped)
    assert state.title == "Talkies isn't running"
    assert "Another program is using it." in [one.title for one in items(state, {})]
    begun = macos_app.menu_state(stopped, starting=True)
    assert begun.why == ""  # an old reason, while the next try is on


def test_the_menu_bar_reads_the_reason_when_nobody_answers() -> None:
    why_not.note(refusal(errno.EACCES))
    core = macos_app.AppCore.__new__(macos_app.AppCore)
    macos_app.AppCore.__init__(
        core,
        type("Never", (), {"tick": lambda self, **_: False, "alive": False})(),
        request=lambda *_a, **_k: {"ok": False, "unreachable": True},
    )
    core.poll_once()
    assert "isn’t allowed to use" in core.state().why


def test_a_folder_that_cant_be_written_to_is_said_in_words(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    told = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *text, **_: told.append(text))

    def refused(*_args, **_how):
        raise PermissionError(errno.EACCES, "Permission denied", str(tmp_path / "x" / "a.wav"))

    monkeypatch.setattr(instance.recorder, "start", refused)
    answer = instance.handle({"command": "start", "mode": "dictation"})
    assert not answer["ok"] and "Errno" not in answer["error"] + str(told)
    assert "isn’t allowed to use the files in" in answer["error"] and told
    monkeypatch.setattr("talkies.daemon.save_setting", refused)
    answer = instance.handle({"command": "set_option", "key": "paste", "value": False})
    assert not answer["ok"] and "Errno" not in answer["error"]
