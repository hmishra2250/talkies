"""``talkies uninstall``: takes the program out of an account, keeps the user's recordings unless
they type that they want them gone, and leaves everything that isn't Talkies' alone."""

from __future__ import annotations

import argparse
import re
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


def _moved(folder: Path, to: Path) -> Path:
    """``folder`` moved to another disk, with a link where it was."""

    to.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(to)
    folder.symlink_to(to)
    return to


def _delete_all() -> int:
    return _go(Desk(), delete_data=True, answer=lambda _question: uninstall.PHRASE)


@pytest.mark.parametrize("name", ["talkies", "Big recordings"])
def test_recordings_on_another_disk_are_deleted_there_too(account, tmp_path, name, capsys) -> None:
    disk = _moved(data_dir(), tmp_path / "disk" / name)
    assert _go(Desk(), dry_run=True) == 0
    assert f"It is a link to {disk}\n" in capsys.readouterr().out
    assert _delete_all() == 0
    assert not data_dir().is_symlink() and _files(tmp_path / "disk") == set()
    said = capsys.readouterr().out
    assert "Talkies' models are deleted." in said


@pytest.mark.parametrize("ours", [True, False])
def test_a_folder_inside_that_is_a_link_goes_only_if_it_is_plainly_talkies(
    account, tmp_path, ours, capsys
) -> None:
    (data_dir() / "recordings/a.wav").rename(
        data_dir() / "recordings/2026-12-20_10-00-00-000001-meeting.wav"
    )
    disk = _moved(data_dir() / "recordings", tmp_path / "disk/sound")
    if not ours:
        (disk / "holiday.wav").write_text("x")
    assert _delete_all() == (0 if ours else 1)
    said = capsys.readouterr().out
    assert not data_dir().exists()
    assert len(_files(tmp_path / "disk")) == (0 if ours else 2)
    assert ("models are deleted." in said) is ours
    assert (f"was left: {disk}" in said) is not ours


def test_a_persons_own_files_in_a_folder_called_talkies_stay_and_are_named(
    account, tmp_path, capsys
) -> None:
    ours = "2026-12-20_10-00-00-000001-meeting.wav"
    (data_dir() / "recordings/a.wav").rename(data_dir() / "recordings" / ours)
    mine = _moved(data_dir() / "recordings", tmp_path / "Documents/Talkies")
    (mine / "Clients").mkdir()
    (mine / "Clients/Acme.docx").write_text("x")
    (mine / "Contract.pdf").write_text("x")
    elsewhere = tmp_path / "elsewhere/talkies"  # which a link of the person's own leads to
    (elsewhere / "recordings").mkdir(parents=True)
    (elsewhere / "recordings" / ours).write_text("x")
    (mine / "Clients/older").symlink_to(elsewhere / "recordings")
    assert _go(Desk(), dry_run=True) == 0
    said = capsys.readouterr().out
    assert "Not Talkies' own there, so it would stay: Clients, Contract.pdf\n" in said
    assert _delete_all() == 1
    said = capsys.readouterr().out
    assert _files(tmp_path / "Documents") == {"Acme.docx", "Contract.pdf"}
    assert _files(elsewhere) == {ours}
    assert f"was left: {mine / 'Contract.pdf'}" in said and "are deleted" not in said
    assert not data_dir().exists()


def test_a_folder_on_another_disk_that_cant_be_looked_into_is_left_and_named(
    account, tmp_path, capsys
) -> None:
    disk = _moved(data_dir() / "recordings", tmp_path / "disk/talkies")
    disk.chmod(0)
    try:
        assert _delete_all() == 1
    finally:
        disk.chmod(0o700)
    said = capsys.readouterr().out
    assert f"was left: {disk}\n" in said and "are deleted" not in said
    assert _files(disk) == {"a.wav"}


def test_a_link_further_down_is_named_and_followed_too(account, tmp_path, capsys) -> None:
    (data_dir() / "recordings/2025").mkdir()
    (data_dir() / "recordings/2025/2025-12-20_10-00-00-000001-meeting.wav").write_text("x")
    disk = _moved(data_dir() / "recordings/2025", tmp_path / "disk/old")
    theirs = _moved(data_dir() / "recordings/a.wav", tmp_path / "disk/theirs/a.wav")
    assert _go(Desk(), dry_run=True) == 0
    said = capsys.readouterr().out
    assert f"recordings/2025 in it is a link to {disk}\n" in said
    assert f"recordings/a.wav in it is a link to {theirs}, which would stay\n" in said
    assert _delete_all() == 1
    assert _files(tmp_path / "disk") == {"a.wav"}
    assert f"was left: {theirs}" in capsys.readouterr().out


def test_every_name_talkies_gives_in_its_folders_is_known() -> None:
    """One that isn't would be left behind where the folder is a link."""

    source = Path(uninstall.__file__).parent
    for folder, kind in (("data", "data"), ("state", "state"), ("config", "settings")):
        given = {
            name.partition(".")[0]
            for path in source.rglob("*.py")
            for name in re.findall(rf'{folder}_dir\(\) / "([^"]+)"', path.read_text())
        }
        assert len(given) > 2 and given <= uninstall.NAMES[kind]


def test_settings_kept_among_somebodys_dotfiles_are_left_and_named(
    account, tmp_path, capsys
) -> None:
    dotfiles = _moved(config_dir() / "config.toml", tmp_path / "dotfiles/talkies.toml")
    assert _go(Desk(), dry_run=True) == 0
    said = capsys.readouterr().out
    assert f"config.toml in it is a link to {dotfiles}, which would stay\n" in said
    assert _delete_all() == 1
    said = capsys.readouterr().out
    assert dotfiles.exists() and not config_dir().exists() and not data_dir().exists()
    assert f"was left: {dotfiles}" in said and "are deleted" not in said


@pytest.mark.parametrize("git", ["dotfiles/talkies/.git", "dotfiles/.git"])
def test_settings_kept_in_git_are_never_deleted_there(account, tmp_path, capsys, git) -> None:
    kept = _moved(config_dir(), tmp_path / "dotfiles/talkies")
    (tmp_path / git).mkdir()
    assert _delete_all() == 1
    assert (kept / "config.toml").exists() and not config_dir().is_symlink()
    assert f"was left: {kept}" in capsys.readouterr().out


def test_folders_that_link_to_each_other_or_to_nothing_end(account, tmp_path) -> None:
    disk = tmp_path / "disk/talkies"
    disk.mkdir(parents=True)
    (data_dir() / "loop").symlink_to(data_dir())
    (data_dir() / "there").symlink_to(disk)
    (disk / "back").symlink_to(data_dir())
    (state_dir() / "gone").symlink_to(tmp_path / "gone")
    assert _delete_all() == 0
    assert not data_dir().exists() and not state_dir().exists() and not disk.exists()


def test_what_couldnt_be_deleted_is_never_said_to_be(account, monkeypatch, capsys) -> None:
    delete = uninstall._delete

    def refuses(path: Path) -> None:
        if path == state_dir() / "history.sqlite3":
            raise PermissionError(13, "Permission denied")
        delete(path)

    monkeypatch.setattr(uninstall, "_delete", refuses)
    assert _delete_all() == 1
    said = capsys.readouterr()
    assert "are deleted" not in said.out
    assert f"couldn't delete {state_dir()}: Permission denied" in said.err


def test_every_model_talkies_downloads_is_known(account) -> None:
    from huggingface_hub import constants

    from talkies import diarize, meaning, nemotron, speech_model, transcriber

    repos = {*speech_model.SIZES, *map(transcriber.whisper_repo, ("small", "large-v3-turbo"))}
    repos |= {diarize.SEGMENTATION[0], diarize.EMBEDDING[0], nemotron.MODEL[0], meaning.REPO}
    for repo in repos:
        folder = Path(constants.HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}"
        folder.mkdir(parents=True, exist_ok=True)
    found = {folder.name for folder in uninstall.model_folders()}
    assert found == {f"models--{repo.replace('/', '--')}" for repo in repos}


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


def _on_linux(monkeypatch, tmp_path, *, holds: str) -> tuple[list, dict[str, int]]:
    """A Linux desktop with the Talkies window open: what was signalled, and who is on the bus."""

    from talkies import linux_tray

    windows = {"dev.talkies.Window": 4312, "dev.talkies.LivePanel": 4313}
    signalled = []

    def kill(pid, _signal):
        signalled.append(pid)
        if not holds:
            windows.pop(next(name for name, one in windows.items() if one == pid))

    def bus(command, **_options):
        assert command[:2] == ["busctl", "--user"]
        pid = windows.get(command[-1])
        out = f"u {pid}\n" if pid else ""
        return subprocess.CompletedProcess(command, 0 if pid else 1, out, "")

    close = linux_tray.close_windows
    monkeypatch.setattr(
        linux_tray, "close_windows", lambda owner: close(owner, kill=kill, seconds=0.0)
    )
    monkeypatch.setattr(uninstall.install, "busy", lambda: False)
    monkeypatch.setattr(uninstall.subprocess, "run", bus)
    return signalled, windows


def test_the_window_is_closed_with_the_rest_on_linux(account, monkeypatch, tmp_path) -> None:
    """It is a program of its own, which stayed open onto a Talkies that was gone."""

    signalled, windows = _on_linux(monkeypatch, tmp_path, holds="")
    desk = Desk()
    uninstall.stop(desk)
    assert signalled == [4312, 4313] and windows == {}
    assert "disable --now talkies.service" in desk.commands()[0]


def test_a_window_with_unsaved_typing_stops_the_uninstall(account, monkeypatch, tmp_path) -> None:
    _on_linux(monkeypatch, tmp_path, holds="typing")
    desk = Desk()
    with pytest.raises(uninstall.NotNow, match="isn't saved"):
        uninstall.stop(desk)
    assert desk.ran == []


def test_without_systemds_busctl_no_window_is_found(account, monkeypatch) -> None:
    def missing(*_command, **_options):
        raise FileNotFoundError("busctl")

    monkeypatch.setattr(uninstall.subprocess, "run", missing)
    assert uninstall._window_process("dev.talkies.Window") is None
