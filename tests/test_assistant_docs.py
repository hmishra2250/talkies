"""What assistants are told about Talkies (docs/, llms.txt) stays true to the code."""

import json
import re
import tomllib
from pathlib import Path

import pytest

from talkies import agent_waiting, mcp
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
