"""The Claude Code plugin in plugins/talkies, and the marketplace file that offers it."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from talkies import mcp

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "talkies"
SKILLS = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
# The only fields a skill may have outside Claude Code (agentskills.io); more fails to upload.
SKILL_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def test_the_marketplace_offers_the_plugin_under_its_own_name() -> None:
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    (offered,) = marketplace["plugins"]
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert (ROOT / offered["source"]).resolve() == PLUGIN
    assert offered["name"] == manifest["name"] == "talkies"
    assert offered["description"] == manifest["description"]
    # Without a version each commit reaches the people who installed it; with one, a change
    # that forgets to raise it reaches nobody.
    assert "version" not in manifest
    assert "version" not in offered


def test_the_server_is_started_from_inside_the_plugin() -> None:
    servers = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]
    assert set(servers) == {"talkies"}
    (script,) = servers["talkies"]["args"]
    assert (PLUGIN / script.removeprefix("${CLAUDE_PLUGIN_ROOT}/")).is_file()


@pytest.mark.parametrize("path", SKILLS, ids=lambda path: path.parent.name)
def test_skills_are_short_and_name_only_tools_there_are(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    front, body = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL).groups()  # type: ignore[union-attr]
    fields = dict(line.split(": ", 1) for line in front.splitlines())
    assert set(fields) <= SKILL_FIELDS
    assert fields["name"] == path.parent.name
    assert len(fields["description"]) < 1024
    assert len(body.splitlines()) < 80
    tools = {tool["name"] for tool in mcp.TOOLS}
    named = set(re.findall(r"`((?:get|list|search|live)_\w+)`", body))
    assert named
    assert named <= tools


def test_there_are_three_skills() -> None:
    assert [path.parent.name for path in SKILLS] == ["call-to-brief", "decision-log", "live-call"]


@pytest.mark.parametrize("place", ["bin/talkies", "home/.local/bin/talkies"])
def test_the_launcher_finds_talkies(tmp_path: Path, place: str) -> None:
    command = tmp_path / place
    command.parent.mkdir(parents=True)
    command.write_text('#!/bin/sh\necho "$@"\n')
    command.chmod(0o755)
    assert launch(tmp_path).stdout == "mcp\n"


def test_the_launcher_finds_the_mac_app(tmp_path: Path) -> None:
    folder = tmp_path / "home/Applications/Talkies.app/Contents/Resources/python/bin"
    folder.mkdir(parents=True)
    for name in ("python3.12", "python3.12-config"):
        (folder / name).write_text(f'#!/bin/sh\necho {name} "$@"\n')
        (folder / name).chmod(0o755)
    if Path("/usr/bin/talkies").exists() or Path("/Applications/Talkies.app").exists():
        pytest.skip("Talkies is installed on this computer")
    assert launch(tmp_path).stdout == "python3.12 -IB -m talkies mcp\n"


def test_the_launcher_says_when_there_is_no_talkies(tmp_path: Path) -> None:
    if Path("/usr/bin/talkies").exists() or Path("/Applications/Talkies.app").exists():
        pytest.skip("Talkies is installed on this computer")
    done = launch(tmp_path)
    assert done.returncode == 127
    assert done.stdout == ""  # stdout is the protocol's
    assert "isn't installed" in done.stderr


def launch(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", str(PLUGIN / "scripts" / "serve.sh")],
        env={"HOME": str(tmp_path / "home"), "PATH": f"{tmp_path / 'bin'}{os.pathsep}/nowhere"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
