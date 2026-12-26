"""What assistants are told about Talkies (docs/, llms.txt) stays true to the code."""

import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from talkies import agent_waiting, cli, mcp
from talkies.mcp_install import CLIENTS

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["docs/mcp.md", "docs/for-assistants.md", "docs/agent-loop.md", "llms.txt"]
HERE = "https://github.com/hmishra2250/talkies/blob/main/"


def read(page: str) -> str:
    return (ROOT / page).read_text(encoding="utf-8")


def test_every_tool_is_described() -> None:
    page = read("docs/mcp.md")
    for tool in (*mcp.TOOLS, *mcp.WRITE_TOOLS, *mcp.ASK_TOOLS):
        assert f"| `{tool['name']}`" in page
        for argument in tool["inputSchema"].get("properties", {}):
            assert re.search(rf"\| `{tool['name']}` `{{[^`]*\b{argument}\b", page), argument


@pytest.mark.parametrize("page", [*PAGES, "plugins/talkies/README.md"])
def test_links_lead_somewhere(page: str) -> None:
    text = read(page)
    for link in re.findall(r"\]\(([^)\s]+)\)", text):
        target, _, anchor = link.partition("#")
        if target.startswith(HERE):
            path = ROOT / target.removeprefix(HERE)
        elif "://" in target:
            continue
        else:
            path = (ROOT / page).parent / target if target else ROOT / page
        assert path.exists(), link
        if anchor:
            headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
            assert anchor in {
                re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings
            }, link


def commands() -> set[str]:
    """What ``talkies --help`` lists."""

    (every,) = (one for one in cli.build_parser()._actions if one.dest == "command")
    listed = {one.dest for one in every._choices_actions}
    assert set(every.choices) - listed == {"daemon"}  # the service itself, which nobody types
    return listed


def test_the_guide_lists_every_command() -> None:
    reference = read("docs/guide.md").split("## CLI reference\n\n```bash\n", 1)[1]
    reference = reference.split("```")[0]
    given = re.findall(r"^talkies ([a-z-]+)", reference, re.MULTILINE)
    assert set(given) == commands()
    for line in reference.strip().splitlines():
        assert "# " in line, f"says nothing of what it does: {line}"
    for page in re.findall(r"docs/[a-z-]+\.md", reference):
        assert (ROOT / page).exists(), page


def test_the_help_shows_no_command_that_nobody_types() -> None:
    said = cli.build_parser().format_help()
    assert "SUPPRESS" not in said and "daemon" not in said


def test_assistants_are_given_commands_there_are(monkeypatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    page = read("docs/for-assistants.md")
    rows = re.findall(r"^\|[^|]+\| (`talkies .*) \|$", page, re.MULTILINE)
    given = [line for row in rows for line in re.findall(r"`talkies ([^`]+)`", row)]
    assert {"clip", "inbox", "crm", "collection", "captions", "draft"} <= {
        line.split()[0] for line in given
    }
    for line in given:
        cli.build_parser().parse_args(shlex.split(line))  # exits with what is wrong


def test_the_install_command_is_given_for_clients_there_are() -> None:
    for page in PAGES:
        for client in re.findall(r"talkies mcp install ([a-z][a-z-]+)", read(page)):
            assert client in CLIENTS


def test_the_hooks_can_be_pasted_as_they_are() -> None:
    page = read("docs/agent-loop.md")
    claude, cursor = (json.loads(block) for block in re.findall(r"```json\n(.*?)```", page, re.S))
    (hook,) = claude["hooks"]["Notification"]
    assert hook["hooks"][0]["command"] == "talkies agent-waiting"
    assert set(hook["matcher"].split("|")) <= set(agent_waiting._NOTIFICATIONS)
    assert cursor["hooks"]["stop"][0]["command"] == "talkies agent-waiting"
    (codex,) = re.findall(r"```toml\n(.*?)```", page, re.S)
    assert tomllib.loads(codex) == {"notify": ["talkies", "agent-waiting"]}
