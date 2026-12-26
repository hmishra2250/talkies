"""The `talkies` command in a terminal (shell_command.py), put in place and taken away in Settings.
Only ever in a temporary home."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from talkies import shell_command, window_home

IN_APP = "Contents/Resources/python/bin/python3.12"
VERSION = re.compile(r"\d+\.\d+")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Mac account with Talkies from the disk image, whose shell has nothing of its own yet."""

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("PATH", "/nowhere")
    monkeypatch.setattr(shell_command, "USUAL", ())
    monkeypatch.setattr(shell_command, "SYSTEM_PATHS", tmp_path / "paths")
    runs_from(monkeypatch, stand_in(home / "Applications/Talkies.app"))
    return home


def stand_in(app: Path) -> Path:
    """An app with a Python in it where the real one has it, which is this one."""

    python = app / IN_APP
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    python.chmod(0o755)
    return app


def runs_from(monkeypatch: pytest.MonkeyPatch, app: Path) -> None:
    monkeypatch.setattr(shell_command, "running_bundle", lambda: app)
    monkeypatch.setattr(
        shell_command, "talkies_command", lambda: [str(app / IN_APP), "-IB", "-m", "talkies"]
    )


def typed(path: Path, *words: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(path), *words], capture_output=True, text=True, check=False)


def test_the_command_is_put_in_place_and_runs_the_app(home: Path) -> None:
    assert shell_command.status()["state"] == "off"
    shell_command.place()
    path = home / ".local/bin/talkies"
    assert "-IB -m talkies" in path.read_text()  # nothing is written into the signed app
    done = typed(path, "--version")
    assert done.returncode == 0 and VERSION.match(done.stdout), done.stderr
    # What is typed reaches Talkies as it was typed.
    assert "invalid choice: 'two words'" in typed(path, "two words").stderr


def test_a_folder_the_shell_does_not_look_in_is_said_with_the_line_to_add(home: Path) -> None:
    before = sorted(home.rglob("*"))
    now = shell_command.place()
    assert now["state"] == "unseen" and now["ours"] is True
    assert now["line"] == 'export PATH="$HOME/.local/bin:$PATH"'
    assert now["file"] == "~/.zshrc"
    new = [path for path in sorted(home.rglob("*")) if path not in before]
    assert {str(path.relative_to(home)) for path in new} == {
        ".local",
        ".local/bin",
        ".local/bin/talkies",
    }  # no shell file was written
    (home / ".zshrc").write_text("# export PATH=$HOME/.local/bin:$PATH\n")
    assert shell_command.status()["state"] == "unseen"  # a comment adds nothing
    (home / ".zshrc").write_text(now["line"] + "\n")
    assert shell_command.status()["state"] == "ready"


def test_the_line_is_one_the_shell_understands(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", "/opt/homebrew/bin/fish")
    now = shell_command.place()
    assert (now["line"], now["file"]) == ("fish_add_path ~/.local/bin", "")
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(shell_command, "IS_MACOS", True)
    assert shell_command.status()["file"] == "~/.bash_profile"
    monkeypatch.setattr(shell_command, "IS_MACOS", False)
    assert shell_command.status()["file"] == "~/.bashrc"


def test_a_command_that_is_there_already_is_left_as_it_is(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install from source has uv's, a package its own: said, with nothing to press."""

    real = home / ".local/share/uv/tools/talkies-local/bin/talkies"
    real.parent.mkdir(parents=True)
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    link = home / ".local/bin/talkies"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    monkeypatch.setenv("PATH", str(link.parent))
    assert shell_command.status() == {
        "state": "ready",
        "path": "~/.local/bin/talkies",
        "ours": False,
    }
    shell_command.place()
    assert link.is_symlink()
    with pytest.raises(ValueError, match="didn’t put"):
        shell_command.remove()
    assert link.is_symlink()


def test_a_link_left_by_a_talkies_that_is_gone_is_replaced(home: Path) -> None:
    """uv's, whose folder was thrown away by hand: there is no command to type then."""

    link = home / ".local/bin/talkies"
    link.parent.mkdir(parents=True)
    link.symlink_to(home / ".local/share/uv/tools/talkies-local/bin/talkies")
    assert shell_command.status()["state"] == "off"
    assert shell_command.place()["ours"] is True
    assert not link.is_symlink() and VERSION.match(typed(link, "--version").stdout)
    link.unlink()
    link.symlink_to(home / "work/another/talkies")  # somebody else's, on a disk that is out
    assert shell_command.status()["state"] == "taken"
    with pytest.raises(ValueError, match="another program"):
        shell_command.place()
    assert link.is_symlink()


@pytest.mark.parametrize("content", ["#!/bin/sh\necho mine\n", ""])
def test_a_file_that_is_not_talkies_is_never_touched(home: Path, content: str) -> None:
    path = home / ".local/bin/talkies"
    path.parent.mkdir(parents=True)
    path.write_text(content)
    path.chmod(0o755)
    assert shell_command.status()["state"] == "taken"
    with pytest.raises(ValueError, match="another program"):
        shell_command.place()
    with pytest.raises(ValueError):
        shell_command.remove()
    shell_command.refresh()
    assert path.read_text() == content


def test_an_app_that_was_moved_or_updated_keeps_its_command(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell_command.place()
    path = home / ".local/bin/talkies"
    app = home / "Applications/Talkies.app"
    # An update with a newer Python inside.
    (app / IN_APP).rename((app / IN_APP).with_name("python3"))
    assert VERSION.match(typed(path, "--version").stdout)
    moved = home / "Desktop/Talkies.app"
    moved.parent.mkdir()
    app.rename(moved)
    done = typed(path, "--version")
    assert done.returncode == 127 and "Open Talkies once" in done.stderr
    (moved / IN_APP).with_name("python3").rename(moved / IN_APP)
    runs_from(monkeypatch, moved)
    shell_command.refresh()  # as Talkies does whenever it starts
    assert VERSION.match(typed(path, "--version").stdout)


def test_starting_talkies_puts_no_command_in_place_by_itself(home: Path) -> None:
    shell_command.refresh()
    assert not (home / ".local").exists()


def test_an_app_opened_where_it_was_downloaded_has_to_be_moved_first(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS runs it from a folder of its own then, which is gone when Talkies quits."""

    shell_command.place()
    path = home / ".local/bin/talkies"
    before = path.read_text()
    runs_from(monkeypatch, stand_in(home / "AppTranslocation/1F/d/Talkies.app"))
    shell_command.refresh()
    assert path.read_text() == before
    with pytest.raises(ValueError, match="Applications"):
        shell_command.place()


def test_it_is_taken_away_again(home: Path) -> None:
    shell_command.place()
    assert shell_command.remove()["state"] == "off"
    assert os.listdir(home / ".local/bin") == []


def test_whether_it_is_there_is_known_at_once_after_a_change(home: Path) -> None:
    """The window asks every second or two (daemon.py, snapshot), so the answer is kept a while."""

    (home / ".zshrc").write_text("export PATH=$HOME/.local/bin:$PATH\n")
    assert shell_command.here() is False
    shell_command.place()
    assert shell_command.here() is True
    shell_command.remove()
    assert shell_command.here() is False


def test_the_window_asks_for_it_and_changes_it(home: Path) -> None:
    def ask(command: str, **fields: object) -> dict:
        return window_home.run(None, {"command": command, **fields})

    assert window_home.READS["/api/connections"] == "connections"
    assert ask("connections")["terminal"]["state"] == "off"
    assert ask("connect_terminal", on=True)["terminal"]["ours"] is True
    assert (home / ".local/bin/talkies").exists()
    assert ask("connect_terminal", on=False)["terminal"]["state"] == "off"
    (home / ".local/bin/talkies").write_text("mine")
    refused = ask("connect_terminal", on=True)
    assert refused["ok"] is False and "another program" in refused["error"]
