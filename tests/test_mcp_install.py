"""talkies mcp install: only ever against files in a temporary folder."""

import json
import os
import stat
import tomllib
from pathlib import Path

import pytest

from talkies import cli, mcp_install
from talkies.mcp_install import CLIENTS, InstallError
from talkies.store import TranscriptStore

COMMAND = ["/opt/bin/talkies", "mcp"]
ENTRY = {"command": "/opt/bin/talkies", "args": ["mcp"]}


@pytest.fixture(autouse=True)
def nowhere_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every assistant's files, in a folder of the test's; and no `claude` command to ask, nor a
    `talkies` one: an entry with that name would lead to this very Talkies, and be left alone."""

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mcp_install, "_claude_cli", lambda: None)
    monkeypatch.setattr(mcp_install, "server_command", lambda: list(COMMAND))
    return home


def install(key: str) -> str:
    """What `talkies mcp install <key>` says, the user having agreed."""

    change = mcp_install.plan(CLIENTS[key], COMMAND)
    return change if isinstance(change, str) else change.make()


def remove(key: str) -> str:
    change = mcp_install.plan_removal(CLIENTS[key])
    return change if isinstance(change, str) else change.make()


def backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(path.name + ".before-talkies-*"))


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_where_each_assistant_keeps_its_servers(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def where(key: str) -> str:
        return str(mcp_install.config_path(CLIENTS[key]).relative_to(nowhere_real))

    assert where("claude-code") == ".claude.json"
    assert where("codex") == ".codex/config.toml"
    assert where("cursor") == ".cursor/mcp.json"
    monkeypatch.setattr(mcp_install, "IS_MACOS", True)
    assert where("claude-desktop") == (
        "Library/Application Support/Claude/claude_desktop_config.json"
    )
    monkeypatch.setattr(mcp_install, "IS_MACOS", False)
    assert where("claude-desktop") == ".config/Claude/claude_desktop_config.json"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(nowhere_real / "cc"))
    monkeypatch.setenv("CODEX_HOME", str(nowhere_real / "cx"))
    assert where("claude-code") == "cc/.claude.json"
    assert where("codex") == "cx/config.toml"


JSON_FILES = [
    # (before, after): every other character stays where it was.
    (
        "",
        '{\n  "mcpServers": {\n    "talkies": {\n      "command": "/opt/bin/talkies",\n'
        '      "args": [\n        "mcp"\n      ]\n    }\n  }\n}\n',
    ),
    (
        "{}",
        '{\n  "mcpServers": {\n    "talkies": {\n      "command": "/opt/bin/talkies",\n'
        '      "args": [\n        "mcp"\n      ]\n    }\n  }\n}',
    ),
    (
        '{\n    "theme":  "dark",\n    "mcpServers": {\n        "notes": { "command": "n" }\n'
        '    },\n    "big": 1e5\n}\n',
        '{\n    "theme":  "dark",\n    "mcpServers": {\n        "notes": { "command": "n" },\n'
        '        "talkies": {\n            "command": "/opt/bin/talkies",\n'
        '            "args": [\n                "mcp"\n            ]\n        }\n'
        '    },\n    "big": 1e5\n}\n',
    ),
    (
        '{"a": 1, "mcpServers": {"notes": {"command": "n"}}, "b": 2.50}',
        '{"a": 1, "mcpServers": {"notes": {"command": "n"}, "talkies": {"command": '
        '"/opt/bin/talkies", "args": ["mcp"]}}, "b": 2.50}',
    ),
    (
        '{\n  "theme": "dark"\n}\n',
        '{\n  "theme": "dark",\n  "mcpServers": {\n    "talkies": {\n'
        '      "command": "/opt/bin/talkies",\n      "args": [\n        "mcp"\n      ]\n'
        "    }\n  }\n}\n",
    ),
]


@pytest.mark.parametrize(("before", "after"), JSON_FILES)
def test_json_gains_one_entry_and_nothing_else_moves(
    nowhere_real: Path, before: str, after: str
) -> None:
    path = write(nowhere_real / ".cursor" / "mcp.json", before)
    said = install("cursor")
    assert path.read_text() == after
    assert json.loads(after)["mcpServers"]["talkies"] == ENTRY
    (backup,) = backups(path)
    assert backup.read_text() == before
    assert str(backup) in said


@pytest.mark.parametrize(
    "before",
    [
        *(before for before, _after in JSON_FILES if before),
        "{}\n",
        '{"a": 1}',
        '{\r\n\t"a": [1, 2],\r\n\t"b": {}\r\n}\r\n\r\n',
    ],
)
def test_json_installed_then_removed_is_what_it_was(nowhere_real: Path, before: str) -> None:
    path = nowhere_real / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_bytes(before.encode())
    install("cursor")
    remove("cursor")
    assert path.read_bytes().decode() == before


def test_an_earlier_list_of_servers_isnt_brought_back(nowhere_real: Path) -> None:
    """The last of two is the one that is read: without it the other would be."""

    twice = '{"mcpServers": {"old": {"command": "o"}}, "mcpServers": {"talkies": {"command": "t"}}}'
    path = write(nowhere_real / ".cursor" / "mcp.json", twice)
    remove("cursor")
    assert json.loads(path.read_text()) == {"mcpServers": {}}


def test_the_same_file_is_copied_once(nowhere_real: Path) -> None:
    path = write(nowhere_real / ".cursor" / "mcp.json", '{"a": 1}')
    for _press in range(3):
        install("cursor")
        connected = path.read_text()
        said = remove("cursor")
    assert {copy.read_text() for copy in backups(path)} == {'{"a": 1}', connected}
    assert len(backups(path)) == 2 and str(backups(path)[-1]) in said


def test_installing_twice_changes_nothing_the_second_time(nowhere_real: Path) -> None:
    for key, name in (("cursor", ".cursor/mcp.json"), ("codex", ".codex/config.toml")):
        path = write(nowhere_real / name, "")
        install(key)
        once, kept = path.read_text(), backups(path)
        assert "already connected" in install(key)
        assert path.read_text() == once
        assert backups(path) == kept


def test_an_older_entry_is_pointed_at_this_talkies_and_keeps_its_other_settings(
    nowhere_real: Path,
) -> None:
    path = write(
        nowhere_real / ".cursor" / "mcp.json",
        '{\n  "mcpServers": {\n    "talkies": {\n      "command": "talkies",\n'
        '      "env": {"A": "b"}\n    },\n    "z": {"url": "http://localhost:1"}\n  }\n}\n',
    )
    install("cursor")
    servers = json.loads(path.read_text())["mcpServers"]
    assert servers["talkies"] == {**ENTRY, "env": {"A": "b"}}
    assert path.read_text().endswith('    "z": {"url": "http://localhost:1"}\n  }\n}\n')

    toml = write(
        nowhere_real / ".codex" / "config.toml",
        '[mcp_servers.talkies]\ncommand = "talkies" # old\nargs = ["mcp"]\n'
        "tool_timeout_sec = 90\n\n# mine\n[tui]\nx = 1\n",
    )
    install("codex")
    assert toml.read_text() == (
        '[mcp_servers.talkies]\ncommand = "/opt/bin/talkies"\nargs = ["mcp"]\n'
        "tool_timeout_sec = 90\n\n# mine\n[tui]\nx = 1\n"
    )


def test_codex_keeps_its_comments_and_the_table_goes_again(nowhere_real: Path) -> None:
    before = (
        '# my settings\nmodel = "x"  # keep\n\n[mcp_servers.other]\ncommand = "foo"\n'
        'args = [\n  "[not a table]",\n]\n'
    )
    path = write(nowhere_real / ".codex" / "config.toml", before)
    install("codex")
    assert path.read_text() == (
        before + '\n[mcp_servers.talkies]\ncommand = "/opt/bin/talkies"\nargs = ["mcp"]\n'
    )
    remove("codex")
    assert path.read_text() == before


def test_codex_removal_takes_its_own_tables_only(nowhere_real: Path) -> None:
    path = write(
        nowhere_real / ".codex" / "config.toml",
        'a = 1\n\n[mcp_servers.talkies]\ncommand = "talkies"\n\n[mcp_servers.talkies.env]\n'
        'K = "v"\n\n# about the other one\n[mcp_servers.talkies2]\ncommand = "other"\n',
    )
    remove("codex")
    assert path.read_text() == (
        'a = 1\n\n# about the other one\n[mcp_servers.talkies2]\ncommand = "other"\n'
    )


@pytest.mark.parametrize(
    ("key", "name", "text"),
    [
        ("cursor", ".cursor/mcp.json", '{\n  // a comment\n  "mcpServers": {}\n}\n'),
        ("cursor", ".cursor/mcp.json", '{"mcpServers": {'),
        ("cursor", ".cursor/mcp.json", '["not", "an", "object"]'),
        ("cursor", ".cursor/mcp.json", '{"mcpServers": []}'),
        ("codex", ".codex/config.toml", "model = \n"),
        # Valid, but laid out so that a table can't be added at the end.
        ("codex", ".codex/config.toml", 'mcp_servers = { a = { command = "x" } }\n'),
        ("codex", ".codex/config.toml", '[mcp_servers]\ntalkies = { command = "old" }\n'),
        (
            "codex",
            ".codex/config.toml",
            '[mcp_servers.talkies]\ncommand = "old"\nargs = [\n  "mcp",\n]\n',
        ),
    ],
)
def test_a_file_it_cant_read_or_change_safely_is_left_alone(
    nowhere_real: Path, capsys: pytest.CaptureFixture[str], key: str, name: str, text: str
) -> None:
    path = write(nowhere_real / name, text)
    assert cli.main(["mcp", "install", key]) == 1
    error = capsys.readouterr().err
    assert "left as it is" in error
    assert "/opt/bin/talkies" in error  # and what to add by hand
    assert path.read_text() == text
    assert [item.name for item in path.parent.iterdir()] == [path.name]


@pytest.fixture
def closed(nowhere_real: Path):
    """``closed(mode)``: Codex's own folder, as `sudo codex` can leave it for its user."""

    path = write(nowhere_real / ".codex/config.toml", 'model = "x"\n')
    (nowhere_real / ".cursor").mkdir()

    def close(mode: int) -> Path:
        path.parent.chmod(mode)
        try:
            os.listdir(path.parent)
            path.with_name("new").touch()
        except PermissionError:
            return path
        pytest.skip("root may look and write anywhere")

    yield close
    path.parent.chmod(0o700)


def test_a_folder_that_cant_be_entered_hides_nothing_but_itself(closed, capsys) -> None:
    from talkies import window_home

    closed(0)
    answer = window_home.run(None, {"command": "connections"})
    states = {one["id"]: one for one in answer["assistants"]}
    assert answer["ok"] and answer["terminal"]
    assert states["cursor"]["state"] == "off" and states["claude-code"]["state"] == "absent"
    assert states["codex"]["state"] == "unreadable"
    assert "Permission denied" in states["codex"]["why"]
    assert "/opt/bin/talkies" in states["codex"]["change"]  # and the lines to add
    assert cli.main(["mcp", "install"]) == 0
    assert "talkies mcp install cursor" in capsys.readouterr().out
    assert cli.main(["mcp", "install", "codex", "--yes"]) == 1
    assert "Permission denied" in capsys.readouterr().err


def test_a_folder_that_cant_be_written_to_is_said_with_the_lines_to_add(closed, capsys) -> None:
    from talkies import window_home

    path = closed(0o500)
    assert cli.main(["mcp", "install", "codex", "--yes"]) == 1
    error = capsys.readouterr().err
    assert error.startswith(f"talkies: Couldn't change {path} (Permission denied), so it was left")
    assert "/opt/bin/talkies" in error and "Traceback" not in error
    refused = window_home.run(None, {"command": "connect_assistant", "id": "codex", "on": True})
    assert refused["error"] == (
        "Couldn't change ~/.codex/config.toml (Permission denied), so it was left as it is."
    )
    path.parent.chmod(0o700)
    install("codex")
    path.parent.chmod(0o500)
    assert cli.main(["mcp", "install", "codex", "--remove", "--yes"]) == 1
    assert "Take the talkies server out yourself" in capsys.readouterr().err
    assert path.read_text().startswith('model = "x"\n')


def test_connecting_says_what_went_wrong_and_serving_keeps_it_whole(monkeypatch, capsys) -> None:
    def broken(*_args, **_options):
        raise OSError(5, "Input/output error", "/there")

    monkeypatch.setattr(mcp_install, "offer", broken)
    assert cli.main(["mcp", "install"]) == 1
    assert capsys.readouterr().err == "talkies: /there: Input/output error\n"
    monkeypatch.setattr("talkies.mcp.serve", broken)
    with pytest.raises(OSError):  # an assistant keeps it in a log
        cli.main(["mcp"])


def test_an_assistant_that_isnt_here_gets_no_files(
    nowhere_real: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, client in CLIENTS.items():
        assert cli.main(["mcp", "install", key]) == 1
        assert f"{client.name} doesn't seem to be on this computer" in capsys.readouterr().err
        assert cli.main(["mcp", "install", key, "--remove"]) == 0
        assert "Nothing was changed" in capsys.readouterr().out
    assert list(nowhere_real.iterdir()) == []


def test_print_changes_nothing(nowhere_real: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(nowhere_real / ".cursor" / "mcp.json", "not json")
    assert cli.main(["mcp", "install", "cursor", "--print"]) == 0
    shown = capsys.readouterr()
    assert json.loads(shown.out) == {"mcpServers": {"talkies": ENTRY}}
    assert str(path) in shown.err
    assert cli.main(["mcp", "install", "codex", "--print"]) == 0
    assert tomllib.loads(capsys.readouterr().out) == {"mcp_servers": {"talkies": ENTRY}}
    assert path.read_text() == "not json"
    assert not (nowhere_real / ".codex").exists()


# Asking first -------------------------------------------------------------------------------------


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the user types, at a terminal."""

    typed: list[str] = []

    def answer(_prompt: str) -> str:
        if not typed:
            raise EOFError
        return typed.pop(0)

    monkeypatch.setattr(mcp_install, "_at_a_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", answer)
    return typed


def test_the_change_is_shown_and_made_only_after_a_yes(
    nowhere_real: Path, answers: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(nowhere_real / ".codex" / "config.toml", 'model = "x"\n')
    table = '    [mcp_servers.talkies]\n    command = "/opt/bin/talkies"\n    args = ["mcp"]\n'
    for typed in ("", "n", "yess", None):  # Return alone, no, a slip, and Ctrl-D
        answers[:] = [] if typed is None else [typed]
        assert cli.main(["mcp", "install", "codex"]) == 1
        said = capsys.readouterr().out
        assert f"This would be added to {path}:\n\n{table}" in said
        assert said.endswith("Nothing was changed.\n")
        assert path.read_text() == 'model = "x"\n'
        assert backups(path) == []
    answers[:] = ["Y"]
    assert cli.main(["mcp", "install", "codex"]) == 0
    assert "talkies" in tomllib.loads(path.read_text())["mcp_servers"]

    answers[:] = ["no"]
    assert cli.main(["mcp", "install", "codex", "--remove"]) == 1
    assert f"taken out of {path}" in capsys.readouterr().out
    assert "talkies" in tomllib.loads(path.read_text())["mcp_servers"]
    answers[:] = ["yes"]
    assert cli.main(["mcp", "install", "codex", "--remove"]) == 0
    assert path.read_text() == 'model = "x"\n'


def test_without_a_terminal_it_changes_nothing_until_told_yes(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def never(_prompt: str) -> str:
        raise AssertionError("asked, with nobody there to answer")

    monkeypatch.setattr("builtins.input", never)
    monkeypatch.setattr(mcp_install, "_at_a_terminal", lambda: False)
    path = write(nowhere_real / ".cursor" / "mcp.json", "{}")
    assert cli.main(["mcp", "install", "cursor"]) == 1
    shown = capsys.readouterr()
    assert '"command": "/opt/bin/talkies"' in shown.out
    assert "Nothing was changed" in shown.err
    assert "--yes" in shown.err
    assert path.read_text() == "{}"
    assert cli.main(["mcp", "install", "cursor", "--yes"]) == 0
    assert '"command": "/opt/bin/talkies"' in capsys.readouterr().out  # said all the same
    assert json.loads(path.read_text())["mcpServers"]["talkies"] == ENTRY


@pytest.mark.parametrize(
    "text",
    [
        '{"mcpServers": {"notes": {"command": "n", "env": {"KEY": "s3cret"}}}}',
        '{\n  "mcpServers": {\n    "notes": {"command": "n", "env": {"KEY": "s3cret"}}\n  }\n}\n',
        '{\n  "mcpServers": {\n    "talkies": {"command": "old", "args": ["mcp"], '
        '"env": {"KEY": "s3cret"}}\n  }\n}\n',
    ],
)
def test_the_change_shown_holds_nothing_of_the_other_servers(nowhere_real: Path, text: str) -> None:
    write(nowhere_real / ".cursor" / "mcp.json", text)
    change = mcp_install.plan(CLIENTS["cursor"], COMMAND)
    assert "/opt/bin/talkies" in change.shown
    assert "s3cret" not in change.shown + change.done
    assert "notes" not in change.shown
    change.make()
    assert "s3cret" not in mcp_install.plan_removal(CLIENTS["cursor"]).shown


def test_an_older_entry_is_shown_as_what_it_starts_before_and_after(nowhere_real: Path) -> None:
    write(
        nowhere_real / ".codex" / "config.toml",
        '[mcp_servers.talkies]\ncommand = "/old place/talkies"\nargs = ["mcp"]\n',
    )
    shown = mcp_install.plan(CLIENTS["codex"], COMMAND).shown
    assert "from  '/old place/talkies' mcp\n" in shown
    assert shown.endswith("to    /opt/bin/talkies mcp")


def test_nothing_to_do_asks_nothing(
    nowhere_real: Path, answers: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write(nowhere_real / ".cursor" / "mcp.json", "{}")
    install("cursor")
    assert cli.main(["mcp", "install", "cursor"]) == 0
    assert capsys.readouterr().out.startswith("Cursor is already connected")


def test_a_linked_file_stays_a_link_and_keeps_its_permissions(nowhere_real: Path) -> None:
    real = write(nowhere_real / "dotfiles" / "mcp.json", "{}")
    real.chmod(0o600)
    link = nowhere_real / ".cursor" / "mcp.json"
    link.parent.mkdir()
    link.symlink_to(real)
    install("cursor")
    assert link.is_symlink()
    assert "talkies" in json.loads(real.read_text())["mcpServers"]
    assert stat.S_IMODE(real.stat().st_mode) == 0o600
    assert stat.S_IMODE(backups(real)[0].stat().st_mode) == 0o600


def test_a_file_written_meanwhile_is_not_overwritten(nowhere_real: Path) -> None:
    path = write(nowhere_real / ".cursor" / "mcp.json", '{"new": 1}')
    with pytest.raises(InstallError, match="changed just now"):
        mcp_install._write(path, "{}", '{"mcpServers": {}}')
    assert path.read_text() == '{"new": 1}'
    assert backups(path) == []


# Claude Code, by its own command ----------------------------------------------------------------


@pytest.fixture
def claude(nowhere_real: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in `claude` that notes what it was asked, and does as FAKE_CLAUDE says."""

    asked = nowhere_real / "asked"
    script = nowhere_real / "claude"
    script.write_text(
        f'#!/bin/sh\necho "$@" >> "{asked}"\n[ -z "$FAKE_CLAUDE" ] || '
        '{ echo "$FAKE_CLAUDE" >&2; exit 1; }\n'
    )
    script.chmod(0o755)
    monkeypatch.setattr(mcp_install, "_claude_cli", lambda: str(script))
    return asked


def test_claude_code_is_asked_to_do_it_itself(nowhere_real: Path, claude: Path) -> None:
    path = write(nowhere_real / ".claude.json", '{"projects": {}}')
    shown = mcp_install.plan(CLIENTS["claude-code"], COMMAND).shown
    assert f"{claude.parent / 'claude'} mcp add --scope user talkies -- /opt/bin/talkies" in shown
    assert str(path) in shown
    assert not claude.exists()  # nothing has been run to find that out
    said = install("claude-code")
    assert claude.read_text() == "mcp add --scope user talkies -- /opt/bin/talkies mcp\n"
    assert path.read_text() == '{"projects": {}}'  # its command writes it, not Talkies
    assert backups(path)[0].read_text() == '{"projects": {}}'
    assert "company that runs its model" in said

    path.write_text(json.dumps({"mcpServers": {"talkies": ENTRY}}))
    assert "already connected" in install("claude-code")
    assert claude.read_text().count("\n") == 1  # not asked again
    remove("claude-code")
    assert claude.read_text().endswith("mcp remove --scope user talkies\n")


def test_claude_codes_refusal_is_passed_on(
    nowhere_real: Path,
    claude: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE", "MCP servers are managed by your organisation")
    assert cli.main(["mcp", "install", "claude-code", "--yes"]) == 1
    assert "managed by your organisation" in capsys.readouterr().err


@pytest.mark.parametrize("only", [[], ["--folder", "Atlas"]])
def test_where_claude_code_cant_write_the_lines_to_add_are_given(
    claude: Path,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    only: list[str],
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE", "EACCES: permission denied")
    assert cli.main(["mcp", "install", "claude-code", *only, "--yes"]) == 1
    error = capsys.readouterr().err
    assert "EACCES: permission denied. Add this" in error
    assert '"command": "/opt/bin/talkies"' in error and ("Atlas" in error) == bool(only)


def test_a_project_is_not_connected_to_an_app_that_will_be_gone(
    claude: Path, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(mcp_install, "passing", lambda: True)
    for more in ([], ["--print"]):
        command = ["mcp", "install", "claude-code", "--folder", "Atlas", *more]
        assert cli.main(command) == 1
        shown = capsys.readouterr()
        assert mcp_install.MOVE_FIRST in shown.err and not shown.out
    assert not claude.exists()


def test_claude_code_without_its_command_has_its_file_changed(nowhere_real: Path) -> None:
    path = write(nowhere_real / ".claude.json", '{\n  "numStartups": 4\n}')
    install("claude-code")
    assert json.loads(path.read_text()) == {"numStartups": 4, "mcpServers": {"talkies": ENTRY}}


def test_the_plugin_already_connects_claude_code(nowhere_real: Path, claude: Path) -> None:
    write(
        nowhere_real / ".claude" / "settings.json", '{"enabledPlugins": {"talkies@talkies": true}}'
    )
    assert "already has the Talkies plugin" in install("claude-code")
    assert not claude.exists()
    write(nowhere_real / ".claude" / "settings.json", '{"enabledPlugins": {"talkies@x": false}}')
    install("claude-code")
    assert claude.exists()


def test_the_command_is_a_full_path(nowhere_real: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(nowhere_real))
    tools = nowhere_real / "tools"
    tools.mkdir()
    real = tools / "talkies"
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    monkeypatch.setattr("talkies.install.talkies_command", lambda: [str(real)])
    monkeypatch.setenv("PATH", "/nowhere")
    assert mcp_install.server_command() == [str(real), "mcp"]
    shown = nowhere_real / "bin"
    shown.mkdir()
    (shown / "talkies").symlink_to(real)
    monkeypatch.setenv("PATH", os.pathsep.join((str(shown), "/nowhere")))
    assert mcp_install.server_command() == [str(shown / "talkies"), "mcp"]
    other = nowhere_real / "other"
    other.mkdir()
    (other / "talkies").write_text("#!/bin/sh\n")
    (other / "talkies").chmod(0o755)
    monkeypatch.setenv("PATH", str(other))  # another Talkies altogether
    assert mcp_install.server_command() == [str(real), "mcp"]
    monkeypatch.setattr(
        "talkies.install.talkies_command", lambda: ["/app/python", "-I", "-m", "talkies"]
    )
    assert mcp_install.server_command() == ["/app/python", "-I", "-m", "talkies", "mcp"]


def test_mcp_alone_still_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    served = []
    monkeypatch.setattr("talkies.mcp.serve", lambda folders: served.append(folders) or 0)
    assert cli.main(["mcp"]) == 0
    assert served == [None]  # no wall


# What to add by hand is right for the file as it is ---------------------------------------------

BY_HAND = [
    # What Codex was asked to hold already; how the lines said are put into it.
    (
        'mcp_servers = { a = { command = "x" } }\n',
        lambda text, said: text.replace(" }\n", ", " + said.strip() + " }\n"),
    ),
    (
        '[mcp_servers]\ntalkies = { command = "old" }\n',
        lambda text, said: text.replace('talkies = { command = "old" }\n', said),
    ),
    (
        '[mcp_servers.talkies]\ncommand = "old"\nargs = [\n  "mcp",\n]\n',
        lambda text, said: text.splitlines()[0] + "\n" + said,
    ),
]


@pytest.mark.parametrize(("text", "follow"), BY_HAND)
def test_the_lines_for_a_codex_file_make_it_work(
    nowhere_real: Path, capsys: pytest.CaptureFixture[str], text: str, follow
) -> None:
    path = write(nowhere_real / ".codex/config.toml", text)
    before = tomllib.loads(text)["mcp_servers"]
    for asked in (["codex"], ["codex", "--print"]):
        cli.main(["mcp", "install", *asked])
        said = capsys.readouterr()
        lines = said.out or said.err.partition(":\n\n")[2]
        after = tomllib.loads(follow(text, lines))["mcp_servers"]
        assert after == {**before, "talkies": ENTRY}, lines
    assert path.read_text() == text


# Each that is here, one after another ----------------------------------------------------------


def three_here(home: Path) -> None:
    write(home / ".claude.json", "{}")
    write(home / ".codex/config.toml", "")
    write(home / ".cursor/mcp.json", json.dumps({"mcpServers": {"talkies": ENTRY}}))


def test_alone_it_asks_about_each_assistant_that_is_here(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    three_here(nowhere_real)
    monkeypatch.setattr(mcp_install, "_at_a_terminal", lambda: True)
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda _question: next(answers))
    assert cli.main(["mcp", "install"]) == 0
    said = capsys.readouterr().out
    assert "Claude Code and Codex are on this computer" in said
    assert "goes to the company that runs its model" in said.partition("This would")[0]
    assert "talkies mcp install" in said.splitlines()[-1]  # for later
    assert (nowhere_real / ".claude.json").read_text() == "{}"
    assert "[mcp_servers.talkies]" in (nowhere_real / ".codex/config.toml").read_text()


def test_alone_without_a_terminal_it_only_says_which_and_how(
    nowhere_real: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["mcp", "install"]) == 0
    assert "None of them is on this computer" in capsys.readouterr().out
    three_here(nowhere_real)
    assert cli.main(["mcp", "install"]) == 0
    said = capsys.readouterr().out
    assert "talkies mcp install claude-code" in said and "talkies mcp install codex" in said
    assert "install cursor" not in said and backups(nowhere_real / ".claude.json") == []
    for key in ("claude-code", "codex"):
        mcp_install.connect(key)
    assert cli.main(["mcp", "install"]) == 0
    assert "Claude Code, Codex and Cursor are connected" in capsys.readouterr().out
    for flag in ("--yes", "--remove", "--print"):  # never all of them at one word
        with pytest.raises(SystemExit):
            cli.main(["mcp", "install", flag])


# How each stands, for the window ----------------------------------------------------------------


def standing() -> dict[str, str]:
    return {said["id"]: said["state"] for said in mcp_install.states()}


def test_each_assistant_says_how_it_stands(nowhere_real: Path) -> None:
    assert set(standing().values()) == {"absent"} and list(nowhere_real.iterdir()) == []
    write(nowhere_real / ".claude.json", "{}")
    write(nowhere_real / ".codex/config.toml", '[mcp_servers.talkies]\ncommand = "/old/talkies"\n')
    write(nowhere_real / ".cursor/mcp.json", "{ not json")
    assert standing() == {
        "claude-code": "off",
        "claude-desktop": "absent",
        "codex": "older",
        "cursor": "unreadable",
    }
    code, _desktop, codex, cursor = mcp_install.states()
    assert code["change"].startswith(f"This would be added to {nowhere_real}/.claude.json")
    assert codex["starts"] == "/old/talkies"
    assert "left as it is" in cursor["why"] and '"/opt/bin/talkies"' in cursor["change"]
    said = mcp_install.connect("claude-code")
    assert "can now read Talkies" in said and "The file as it was:" in said
    mcp_install.connect("codex")
    assert standing()["claude-code"] == standing()["codex"] == "on"
    mcp_install.disconnect("claude-code")
    assert standing()["claude-code"] == "off"
    assert (nowhere_real / ".cursor/mcp.json").read_text() == "{ not json"
    with pytest.raises(InstallError):
        mcp_install.connect("cursor")


def test_the_plugin_counts_as_connected(nowhere_real: Path) -> None:
    write(
        nowhere_real / ".claude" / "settings.json", '{"enabledPlugins": {"talkies@talkies": true}}'
    )
    assert standing()["claude-code"] == "plugin"


def test_the_same_talkies_by_another_name_is_no_older_place(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service and a terminal have other PATHs: one writes a link, one what it leads to."""

    real = write(nowhere_real / "tools/talkies-local/bin/talkies", "#!/bin/sh\n")
    real.chmod(0o755)
    link = nowhere_real / ".local/bin/talkies"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    monkeypatch.setattr(mcp_install, "server_command", lambda: [str(real), "mcp"])
    write(
        nowhere_real / ".cursor/mcp.json",
        json.dumps({"mcpServers": {"talkies": {"command": str(link), "args": ["mcp"]}}}),
    )
    assert standing()["cursor"] == "on"
    link.unlink()
    assert standing()["cursor"] == "older"


def runs_from(monkeypatch: pytest.MonkeyPatch, app: Path) -> list[str]:
    """Talkies from the disk image, in ``app``; how it is started there."""

    python = write(app / "Contents/Resources/python/bin/python3", "#!/bin/sh\n")
    python.chmod(0o755)
    command = [str(python), "-IB", "-m", "talkies"]
    monkeypatch.setattr("talkies.shell_command.running_bundle", lambda: app)
    monkeypatch.setattr("talkies.shell_command.talkies_command", lambda: command)
    monkeypatch.setattr("talkies.install.talkies_command", lambda: command)
    return command


def test_an_app_that_is_moved_later_stays_connected(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from talkies import shell_command

    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(nowhere_real))
    monkeypatch.setenv("PATH", "/nowhere")
    monkeypatch.setattr(shell_command, "USUAL", ())
    monkeypatch.setattr(mcp_install, "_claude_cli", lambda: None)
    path = nowhere_real / ".cursor/mcp.json"
    path.parent.mkdir()
    direct = runs_from(monkeypatch, nowhere_real / "Desktop/Talkies.app")
    mcp_install.connect("cursor")
    assert json.loads(path.read_text())["mcpServers"]["talkies"]["command"] == direct[0]
    shell_command.place()
    assert standing()["cursor"] == "on"  # the app itself is no older place than its script
    mcp_install.disconnect("cursor")
    mcp_install.connect("cursor")
    script = str(nowhere_real / ".local/bin/talkies")
    entry = {"command": script, "args": ["mcp"]}
    assert json.loads(path.read_text())["mcpServers"]["talkies"] == entry
    runs_from(monkeypatch, nowhere_real / "Applications/Talkies.app")
    shell_command.refresh()
    assert standing()["cursor"] == "on"


@pytest.mark.parametrize("place", ["AppTranslocation/1F/d", "/Volumes/Talkies"])
def test_nothing_is_connected_to_a_place_that_will_be_gone(
    nowhere_real: Path, monkeypatch: pytest.MonkeyPatch, capsys, place: str
) -> None:
    app = nowhere_real / place / "Talkies.app"
    monkeypatch.setattr("talkies.shell_command.running_bundle", lambda: app)
    (nowhere_real / ".cursor").mkdir()
    with pytest.raises(InstallError, match="Move Talkies to Applications"):
        mcp_install.connect("cursor")
    assert cli.main(["mcp", "install", "cursor", "--yes"]) == 1
    assert capsys.readouterr().err == (
        "talkies: Move Talkies to Applications and open it from there first\n"
    )
    assert list((nowhere_real / ".cursor").iterdir()) == []
    assert cli.main(["mcp", "install", "cursor", "--remove"]) == 0


def test_the_window_connects_one_and_says_what_was_written(nowhere_real: Path) -> None:
    from talkies import window_home

    path = write(nowhere_real / ".codex/config.toml", 'model = "x"\n')

    def ask(command: str, **fields: object) -> dict:
        return window_home.run(None, {"command": command, **fields})

    done = ask("connect_assistant", id="codex", on=True)
    assert "can now read Talkies (~/.codex/config.toml)" in done["said"]
    assert "The file as it was: ~/.codex/config.toml.before-talkies-" in done["said"]
    assert {one["id"]: one["state"] for one in done["assistants"]}["codex"] == "on"
    done = ask("connect_assistant", id="codex", on=False)
    assert "no longer reads Talkies" in done["said"]
    assert tomllib.loads(path.read_text()) == {"model": "x"}
    assert ask("connect_assistant", id="another", on=True)["ok"] is False
    path.write_text("not toml")
    refused = ask("connect_assistant", id="codex", on=True)
    assert refused["ok"] is False and "left as it is" in refused["error"]
    assert not refused["error"].endswith(":")  # the row shows the lines


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A client's project, the current directory, and a history with that client's folder."""

    here = tmp_path / "atlas-app"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    store = TranscriptStore(tmp_path / "state" / "talkies" / "history.sqlite3")
    store.create_folder("Atlas")
    store.create_folder("Hiring")
    return here


ATLAS = {"command": "/opt/bin/talkies", "args": ["mcp", "--folder", "Atlas"]}


def test_claude_code_is_connected_for_one_project_and_one_folder(
    nowhere_real: Path, claude: Path, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command = ["mcp", "install", "claude-code", "--folder", "Atlas"]
    assert cli.main(command) == 1  # shown, and nobody has agreed
    shown = capsys.readouterr()
    assert "--scope project talkies -- /opt/bin/talkies mcp --folder Atlas" in shown.out
    assert str(project / ".mcp.json") in shown.out and "--yes" in shown.err
    assert not claude.exists()
    assert cli.main([*command, "--folder", "hiring", "--yes"]) == 0
    assert claude.read_text() == (
        "mcp add --scope project talkies -- /opt/bin/talkies mcp --folder Atlas --folder hiring\n"
    )
    said = capsys.readouterr().out
    assert "“Atlas” and “hiring”" in said and "keep it out of a repository" in said
    assert "every folder" not in said  # nothing else connects it

    # As Claude Code writes it. Then there is nothing to do, and another isn't written over.
    ours = {"mcpServers": {"talkies": {"type": "stdio", **ATLAS, "env": {}}}}
    write(project / ".mcp.json", json.dumps(ours))
    assert cli.main([*command, "--yes"]) == 0
    assert "already connected" in capsys.readouterr().out
    assert cli.main(["mcp", "install", "claude-code", "--folder", "Hiring", "--yes"]) == 1
    refused = capsys.readouterr().err
    assert "mcp --folder Atlas" in refused and '"Hiring"' in refused
    assert claude.read_text().count("\n") == 1


def test_a_folder_before_install_counts_too(claude: Path, project: Path) -> None:
    assert cli.main(["mcp", "--folder", "Atlas", "install", "claude-code", "--yes"]) == 0
    assert claude.read_text().endswith("-- /opt/bin/talkies mcp --folder Atlas\n")


def test_a_folder_that_isnt_there_connects_nothing(
    claude: Path, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("Atlsa", "", "1"):
        assert cli.main(["mcp", "install", "claude-code", "--folder", name, "--yes"]) == 1
        said = capsys.readouterr()
        assert f"no folder called “{name}”" in said.err and "Hiring" not in said.err
    assert not claude.exists()


@pytest.mark.parametrize(
    ("also", "says"),
    [
        ({"mcpServers": {"talkies": ENTRY}}, "talkies mcp install claude-code --remove"),
        ({"projects": {"HERE": {"mcpServers": {"talkies": ENTRY}}}}, "remove --scope local"),
        ({"mcpServers": {"talkies": ATLAS}}, ""),
    ],
)
def test_it_says_when_everything_is_read_all_the_same(
    nowhere_real: Path,
    claude: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
    also: dict[str, object],
    says: str,
) -> None:
    text = json.dumps(also).replace("HERE", str(Path.cwd()))
    write(nowhere_real / ".claude.json", text)
    assert cli.main(["mcp", "install", "claude-code", "--folder", "Atlas", "--yes"]) == 0
    said = capsys.readouterr().out
    assert says in said if says else "every folder" not in said


@pytest.mark.parametrize(
    ("key", "where"),
    [
        ("codex", ".codex/config.toml"),
        ("cursor", ".cursor/mcp.json"),
        ("claude-desktop", "no settings for one project"),
    ],
)
def test_the_others_are_given_the_lines(
    project: Path, capsys: pytest.CaptureFixture[str], key: str, where: str
) -> None:
    assert cli.main(["mcp", "install", key, "--folder", "Atlas", "--yes"]) == 0
    said = capsys.readouterr()
    assert where in said.err and list(project.iterdir()) == []
    parse = tomllib.loads if key == "codex" else json.loads
    ((_servers, given),) = parse(said.out).items()
    assert given == {"talkies": ATLAS}


def test_connecting_again_doesnt_open_a_limited_one(nowhere_real: Path) -> None:
    path = write(
        nowhere_real / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"talkies": ATLAS}})
    )
    assert "for some folders only" in install("cursor")
    assert mcp_install.state(CLIENTS["cursor"], COMMAND)["state"] == "on"
    # From a Talkies that is somewhere else now: this one, and still those folders only.
    old = {**ATLAS, "command": "/old/talkies"}
    path.write_text(json.dumps({"mcpServers": {"talkies": old}}))
    install("cursor")
    assert json.loads(path.read_text())["mcpServers"]["talkies"] == ATLAS
