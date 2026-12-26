from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from talkies import modes, outbound, platform
from talkies.importers import to_modes


@pytest.mark.skipif(not hasattr(os, "nice"), reason="no priorities here")
def test_work_goes_on_when_the_system_refuses_a_lower_priority(monkeypatch) -> None:
    asked = []

    def refuse(by: int) -> int:
        asked.append(by)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "nice", refuse)
    platform.give_way(10)
    assert asked == [10]


@pytest.mark.skipif(not hasattr(os, "setpriority"), reason="no priorities here")
def test_a_process_already_at_the_lowest_priority_can_give_way() -> None:
    code = (
        "import os; from talkies.platform import give_way;"
        "os.setpriority(os.PRIO_PROCESS, 0, 20); give_way(10);"
        "print(os.getpriority(os.PRIO_PROCESS, 0) >= 19)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert (done.stdout.strip(), done.returncode) == ("True", 0), done.stderr[-500:]


@pytest.mark.parametrize(("mac", "page"), [(True, "Settings"), (False, "Preferences")])
def test_a_person_is_sent_to_the_settings_page_by_its_name_in_the_window(
    monkeypatch, mac: bool, page: str
) -> None:
    monkeypatch.setattr(platform, "IS_MACOS", mac)
    ready = to_modes.Ready("1", "Letters", {"instruction": "Make it a letter"})
    said = [
        outbound.refusal(outbound.SENT),
        to_modes.note([ready]),
        modes.trouble("Letters", {"level": "extreme"}),
    ]
    assert [re.findall(r"\b(?:Settings|Preferences)\b", text) for text in said] == [[page]] * 3
    # An assistant is told of Settings on both: it has no window to read the name in.
    assert "in Settings, Privacy" in outbound.refusal(outbound.READ)


def test_only_settings_page_names_the_settings_page() -> None:
    # It is Preferences in a GNOME window and Settings on a Mac, so what a person reads in the
    # window, on the pill or in a notification goes through platform.settings_page().
    elsewhere = {  # said in the terminal, to an assistant, in config.toml, or on a Mac alone
        "cli.py",
        "config.py",
        "mcp.py",
        "questions.py",
        "shortfall.py",
    }
    named = []
    for path in sorted(Path(platform.__file__).parent.rglob("*.py")):
        if path.name in elsewhere:
            continue
        nodes = list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        docstrings = {id(node.value) for node in nodes if isinstance(node, ast.Expr)}
        for node in nodes:
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = node.value.replace("System Settings", "")
            names = re.search(r"(\b(in|on|see|under) |\()(Settings|Preferences)\b|Settings ›", text)
            if names and id(node) not in docstrings:
                named.append((path.name, text.strip()[:40]))
    assert named == [
        ("audio.py", "Set Records with to Automatic (Settings "),  # on a Mac alone
        ("daemon.py", "Assistants can only read Talkies: turn o"),  # to an assistant
        ("daemon.py", "The calendar is off: turn on Settings › "),  # in the terminal
        ("outbound.py", "The user has turned on “Never send anyth"),  # to an assistant
        ("shell_command.py", "# Put here by Talkies (Settings, Connect"),  # what tells its script
    ]
