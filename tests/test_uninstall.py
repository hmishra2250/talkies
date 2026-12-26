"""``talkies uninstall``: takes the program out of an account, keeps the user's recordings unless
they type that they want them gone, and leaves everything that isn't Talkies' alone."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from talkies import shell_command, uninstall
from talkies.config import config_dir, data_dir, state_dir

OURS = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/talkies/"
NOTE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/talkies-note/"
THEIRS = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"


class Desk:
    """systemctl and gsettings, recorded and pretended."""

    def __init__(self, shortcuts: str = f"['{OURS}', '{THEIRS}', '{NOTE}']") -> None:
        self.shortcuts = shortcuts
        self.ran: list[list[str]] = []

    def __call__(self, command, **_options):
        self.ran.append(list(command))
        out = self.shortcuts + "\n" if command[:2] == ["gsettings", "get"] else ""
        return subprocess.CompletedProcess(command, 0, out, "")

    def commands(self) -> list[str]:
        return [" ".join(command) for command in self.ran]


@pytest.fixture
def account(tmp_path, monkeypatch) -> Path:
    """A Linux account that has used Talkies from source, and another program's files."""

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(uninstall, "IS_MACOS", False)
    monkeypatch.setattr(uninstall.package, "info", lambda: {})
    cache = home / ".cache/huggingface/hub"
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_CACHE", str(cache))
    for path in (
        home / ".config/systemd/user/talkies.service",
        home / ".config/systemd/user/talkies-tray.service",
        home / ".config/systemd/user/other.service",
        home / ".local/share/applications/dev.talkies.Window.desktop",
        home / ".local/share/applications/other.desktop",
        data_dir() / "recordings/a.wav",
        data_dir() / "runtimes/qwen/python",
        data_dir() / "bin/talkies-systap",
        state_dir() / "history.sqlite3",
        state_dir() / "updates/talkies_9.deb",
        state_dir() / "package-setup",
        config_dir() / "config.toml",
        cache / "models--istupakov--parakeet-tdt-0.6b-v3-onnx/blobs/x",
        cache / "models--someone--else/blobs/y",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * 2_000_000 if path.suffix == ".wav" else "x")
    return home


def _files(*roots: Path) -> set[str]:
    return {path.name for root in roots for path in root.rglob("*") if path.is_file()}


def _go(desk: Desk, *, answer=None, quits: str = "quit", **flags) -> int:
    args = argparse.Namespace(**{"dry_run": False, "delete_data": False, **flags})
    return uninstall.command(args, run=desk, quit_app=lambda: quits, answer=answer)


def test_it_takes_the_program_out_and_leaves_the_recordings(account, capsys) -> None:
    desk = Desk()
    assert _go(desk) == 0
    assert _files(account) == {"other.service", "other.desktop", "x", "y"}
    assert _files(data_dir(), state_dir(), config_dir()) == {
        "a.wav",
        "history.sqlite3",
        "config.toml",
    }
    said = capsys.readouterr().out
    assert f"Recordings, meetings and voice notes: {data_dir()} (2 MB)" in said
    assert "Speech model:" in said and "someone" not in said
    assert "Last step: Run: uv tool uninstall talkies-local" in said
    ran = desk.commands()
    assert ran[0] == "systemctl --user disable --now talkies.service talkies-tray.service"
    # The user's own shortcut stays, in its place.
    assert any(f"custom-keybindings ['{THEIRS}']" in command for command in ran)
    assert sum("reset-recursively" in command for command in ran) == 2
    assert not any(THEIRS in command for command in ran if "reset" in command)


def test_a_dry_run_changes_nothing(account, capsys) -> None:
    desk = Desk()
    before = _files(account, data_dir(), state_dir(), config_dir())
    assert _go(desk, dry_run=True, delete_data=True) == 0
    assert _files(account, data_dir(), state_dir(), config_dir()) == before
    assert desk.ran == []
    said = capsys.readouterr().out
    assert "This would go:" in said and "talkies.service" in said


@pytest.mark.parametrize("typed", ["", "y", "yes", "DELETE MY RECORDINGS"])
def test_recordings_stay_unless_the_phrase_is_typed(account, typed, capsys) -> None:
    assert _go(Desk(), delete_data=True, answer=lambda _question: typed) == 0
    assert "a.wav" in _files(data_dir()) and "history.sqlite3" in _files(state_dir())
    assert "Your files stay." in capsys.readouterr().out


def test_typing_the_phrase_deletes_talkies_files_and_no_one_elses(account) -> None:
    asked: list[str] = []
    assert _go(Desk(), delete_data=True, answer=lambda q: asked.append(q) or uninstall.PHRASE) == 0
    assert len(asked) == 1 and uninstall.PHRASE in asked[0]
    assert not data_dir().exists() and not state_dir().exists() and not config_dir().exists()
    assert _files(account) == {"other.service", "other.desktop", "y"}


def test_deleting_recordings_needs_a_terminal(account, monkeypatch, capsys) -> None:
    monkeypatch.setattr(uninstall.sys.stdin, "isatty", lambda: False, raising=False)
    desk = Desk()
    assert _go(desk, delete_data=True) == 2
    assert "needs a terminal" in capsys.readouterr().err
    assert desk.ran == [] and "a.wav" in _files(data_dir())


@pytest.mark.parametrize("state", ["busy", "stuck"])
def test_a_talkies_that_is_recording_is_left_alone(account, state, capsys) -> None:
    desk = Desk()
    before = _files(account, data_dir(), state_dir())
    assert _go(desk, quits=state, delete_data=True, answer=lambda _q: uninstall.PHRASE) == 1
    assert _files(account, data_dir(), state_dir()) == before and desk.ran == []
    assert "talkies:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("macos", "agent", "way_out"),
    [
        (True, True, "/dev.talkies.daemon`"),  # from before the app: no menu to quit it from
        (True, False, "quit Talkies from its menu"),
        (False, False, "`systemctl --user stop talkies.service`"),
    ],
)
def test_a_talkies_that_never_answers_can_still_be_taken_out(
    account, monkeypatch, capsys, macos, agent, way_out
) -> None:
    plist = account / "agent.plist"
    if agent:
        plist.write_text("x")
    install = uninstall.install
    monkeypatch.setattr(install, "IS_MACOS", macos)
    monkeypatch.setattr(install, "launch_agent_path", lambda: plist)
    monkeypatch.setattr(install, "busy_with", lambda: install.NO_ANSWER)
    desk = Desk()
    before = _files(account, data_dir(), state_dir())
    assert _go(desk, quits="busy") == 1
    assert _files(account, data_dir(), state_dir()) == before and desk.ran == []
    said = capsys.readouterr().err
    assert "does not answer" in said and way_out in said
    assert "may be lost), then run `talkies uninstall` again" in said


def test_a_folder_that_is_a_link_is_unlinked_not_followed(account, tmp_path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "theirs.txt").write_text("x")
    target = data_dir() / "bin"
    (target / "talkies-systap").unlink()
    target.rmdir()
    target.symlink_to(elsewhere)
    assert _go(Desk()) == 0
    assert not target.is_symlink() and (elsewhere / "theirs.txt").exists()


def test_linux_asks_the_service_before_stopping_it(monkeypatch) -> None:
    monkeypatch.setattr(uninstall, "IS_MACOS", False)
    for busy, said in ((True, "busy"), (False, "quit")):
        monkeypatch.setattr(uninstall.install, "busy", lambda busy=busy: busy)
        assert uninstall._quit() == said


@pytest.mark.parametrize("listed", ["@as []", "nonsense", f"['{THEIRS}']"])
def test_shortcuts_that_arent_talkies_are_not_touched(listed) -> None:
    desk = Desk(listed)
    assert uninstall.remove_shortcuts(desk) == 0
    assert len(desk.ran) == 1  # only read


def test_the_package_says_apt_removes_the_rest(account, monkeypatch) -> None:
    monkeypatch.setattr(uninstall.package, "info", lambda: {"version": "0.1.0+1.gabc"})
    assert uninstall.plan().last_step == "Run: sudo apt purge talkies"


def test_on_a_mac_only_an_app_talkies_built_goes(account, monkeypatch) -> None:
    monkeypatch.setattr(uninstall, "IS_MACOS", True)
    monkeypatch.delenv("TALKIES_APP_PATH", raising=False)
    monkeypatch.setattr(uninstall.macos_bundle, "running_bundle", lambda: None)
    app = account / "Applications/Talkies.app"
    (app / "Contents/Resources").mkdir(parents=True)
    login = account / "Library/LaunchAgents/dev.talkies.login.plist"
    login.parent.mkdir(parents=True)
    login.write_text("x")
    made = uninstall.plan()
    assert login in made.program and app not in made.program  # someone else's, or the package's
    (app / "Contents/Resources" / uninstall.macos_bundle._FINGERPRINT_FILE).write_text("x")
    assert app in uninstall.plan().program
    packaged = Path("/Applications/Talkies.app")
    monkeypatch.setattr(uninstall.macos_bundle, "running_bundle", lambda: packaged)
    assert uninstall.plan().last_step == "Drag /Applications/Talkies.app to the Bin"


def _connected(home: Path) -> Path:
    config = home / ".codex/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('model = "x"\n\n[mcp_servers.talkies]\ncommand = "talkies"\nargs = ["mcp"]\n')
    (home / ".cursor").mkdir()  # here, and not connected
    return config


@pytest.mark.parametrize("typed", ["y", "n", ""])
def test_it_offers_to_take_talkies_out_of_the_assistants(account, typed, capsys) -> None:
    config = _connected(account)
    before = config.read_text()
    asked: list[str] = []
    assert _go(Desk(), answer=lambda question: asked.append(question) or typed) == 0
    said = capsys.readouterr().out
    assert "Codex: " in said and str(config) in said and "Cursor" not in said
    assert len(asked) == 1
    if typed == "y":
        assert config.read_text() == 'model = "x"\n'
        assert "Codex no longer reads Talkies" in said
    else:
        assert config.read_text() == before
        assert "talkies mcp install codex --remove" in said


def test_the_assistants_are_named_where_nobody_can_answer(account, capsys) -> None:
    config = _connected(account)
    before = config.read_text()
    assert _go(Desk(), dry_run=True) == 0
    assert str(config) in capsys.readouterr().out
    assert _go(Desk()) == 0
    assert "talkies mcp install codex --remove" in capsys.readouterr().out
    assert config.read_text() == before


def test_a_talkies_that_goes_on_stays_connected(account) -> None:
    config = _connected(account)
    before = config.read_text()
    assert _go(Desk(), answer=lambda _question: "y", quits="stuck") == 1
    assert config.read_text() == before


def test_the_command_that_settings_put_there_goes_too(account, capsys) -> None:
    path = account / ".local/bin/talkies"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\necho mine\n")
    assert _go(Desk()) == 0
    assert path.exists()
    path.write_text(f"#!/bin/sh\n{shell_command.MARK}\n")
    assert _go(Desk()) == 0
    assert not path.exists() and str(path) in capsys.readouterr().out
