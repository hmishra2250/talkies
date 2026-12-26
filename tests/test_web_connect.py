"""Connecting in the window (js/connect.js): the talkies command and the AI assistants, in Settings
and in setup; and the window names a command only where there is one."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_setup import SETUP

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# A Mac with the app from the disk image, and three assistants, none of them connected.
HERE = (
    SETUP
    + """
service.command = false;
let terminal = { state: "off", path: "~/.local/bin/talkies", ours: false };
const one = (id, name, state, more = {}) => ({ id, name, state, path: `~/.${id}/config`, ...more });
let assistants = [
  one("claude-code", "Claude Code", "off", { change: "This would be added:\\n\\n    talkies" }),
  one("claude-desktop", "Claude Desktop", "absent"),
  one("codex", "Codex", "older", { starts: "/old/talkies mcp", change: "from /old to /new" }),
  one("cursor", "Cursor", "unreadable", { why: "Couldn't read it:", change: "mcp <lines>" }),
];
const all3 = () => ({ ok: true, terminal, assistants });
H.routes["/api/connections"] = all3;
H.routes["/api/connections/terminal"] = ({ body }) => {
  terminal = body.on
    ? { state: "unseen", path: "~/.local/bin/talkies", ours: true,
        line: 'export PATH="$HOME/.local/bin:$PATH"', file: "~/.zshrc" }
    : { state: "off", path: "~/.local/bin/talkies", ours: false };
  return all3();
};
H.routes["/api/connections/assistant"] = ({ body }) => {
  assistants = assistants.map((had) =>
    had.id === body.id ? one(had.id, had.name, body.on ? "on" : "off", { change: "x" }) : had);
  return { ...all3(), said: `Written to ~/.${body.id}/config\\nThe file as it was: ~/old` };
};
const row = (id) => settingRows().find((found) => found.id === id)?.html || "";
const buttons = (html) => [...html.matchAll(/<button[^>]*aria-label="([^"]*)"/g)].map((m) => m[1])
  .filter((name) => !name.startsWith("More"));
const settle = async () => { await H.advance(0); await H.advance(0); };
const settings = async () => {
  setup.state = "done";
  await open();
  go("settings");
  await settle();
};
"""
)


def test_each_assistant_is_listed_with_its_state_and_connected_with_one_press(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
await settings();
const before = Object.fromEntries(assistants.map(({ id }) => [id, row(`assistant-${id}`)]));
await click({ action: "set-more", id: "assistant-claude-code" });
const lines = row("assistant-claude-code");
await click({ action: "connect-assistant", id: "claude-code", on: "true" });
await settle();
const after = row("assistant-claude-code");
const sent = H.sent("/api/connections/assistant").map((r) => r.body);
await takeBack("undo");
const named = Object.entries(before).map(([id, html]) => [id, buttons(html)]);
return { before, buttons: Object.fromEntries(named), lines,
  after, afterButtons: buttons(after), sent,
  still: H.sent("/api/connections/assistant").length, note: assistantGroup([])[2] };
""",
    )
    before = result["before"]
    assert "Not connected. Connect adds Talkies to ~/.claude-code/config" in before["claude-code"]
    assert "Not on this" in before["claude-desktop"]
    assert "in another place: /old/talkies mcp" in before["codex"]
    assert "Couldn&#39;t read it." in before["cursor"] and "mcp &lt;lines&gt;" in before["cursor"]
    assert result["buttons"] == {
        "claude-code": ["Connect Claude Code"],
        "claude-desktop": [],
        "codex": ["Connect again: Codex", "Disconnect Codex"],
        "cursor": ["Copy the lines for Cursor"],
    }
    assert "This would be added:" in result["lines"]  # word for word, before it is pressed
    assert result["sent"] == [{"id": "claude-code", "on": True}]
    assert "Written to ~/.claude-code/config\nThe file as it was" in result["after"]
    assert result["afterButtons"] == ["Disconnect Claude Code"]
    assert result["still"] == 1  # who gets your words isn't changed by an Undo
    assert "never private ones" in result["note"] and "company" in result["note"]


def test_a_refusal_is_said_in_the_assistants_row(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
await settings();
H.routes["/api/connections/assistant"] = () => ({ ok: false, error: "Claude Code refused: no" });
await click({ action: "connect-assistant", id: "claude-code", on: "true" });
await settle();
return row("assistant-claude-code");
""",
    )
    assert 'role="alert">Claude Code refused: no' in result and "Connect Claude Code" in result


def test_a_list_that_cant_be_made_says_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
H.routes["/api/connections"] = () => ({ ok: false, error: "Talkies can’t look in ~/.codex" });
setup.access = [];
setup.steps = ["microphone", "key", "keep"];
await open();
await settle();
await step("assistants");
const inSetup = part("step-main");
await settings();
const failed = row("assistants-unseen");
H.routes["/api/connections"] = all3;
go("home");
await settle();
go("settings");
await settle();
return { inSetup, failed, then: row("assistants-unseen"), claude: row("assistant-claude-code") };
""",
    )
    assert "Talkies can’t look in ~/.codex" in result["inSetup"]
    assert "Talkies can’t look in ~/.codex" in result["failed"]
    assert result["then"] == "" and "Connect Claude Code" in result["claude"]


def test_the_terminal_command_is_put_in_place_and_taken_away(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
await settings();
const off = row("terminal");
await click({ action: "connect-terminal", on: "true" });
await settle();
const unseen = row("terminal");
await takeBack("undo");
await settle();
const undone = buttons(row("terminal"));
terminal = { state: "ready", path: "/usr/bin/talkies", ours: false };
await loadConnections();
const theirs = row("terminal");
terminal = { state: "taken", path: "~/.local/bin/talkies", ours: false };
await loadConnections();
return { off, unseen, undone, theirs, taken: row("terminal"),
  sent: H.sent("/api/connections/terminal").map((r) => r.body.on) };
""",
    )
    assert "Put in place the talkies command" in result["off"]
    unseen = result["unseen"]
    assert "Add this line to ~/.zshrc" in unseen and "Copy the line" in unseen
    assert "export PATH=&quot;$HOME/.local/bin:$PATH&quot;" in unseen
    assert "Remove the talkies command" in unseen
    assert result["undone"] == ["Put in place the talkies command"]
    assert result["sent"] == [True, False]
    assert "/usr/bin/talkies" in result["theirs"] and "<button" not in result["theirs"]
    assert "another program’s" in result["taken"] and "<button" not in result["taken"]


def test_setup_connects_the_assistants_that_are_here_near_its_end(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
setup.access = [];
setup.steps = ["microphone", "key"];
await open();
await settle();
const steps = setupSteps().map(([key]) => key);
await step("keep");
await click({ action: "setup-next" });
const at = S.step;
const shown = part("step-main");
const on = part("step-on");
await click({ action: "connect-assistant", id: "claude-code", on: "true" });
await settle();
const then = { done: isDone("assistants"), status: part("status-assistants"), on: part("step-on") };
await click({ action: "setup-next" });
return { steps, at, shown, on, then, after: S.step };
""",
    )
    assert result["steps"][-3:] == ["assistants", "try", "pace"]
    assert result["at"] == "assistants"
    assert "Claude Code" in result["shown"] and "Claude Desktop" not in result["shown"]
    assert "never private ones" in result["shown"] and "What else they may do" in result["shown"]
    assert "Put in place the talkies command" in result["shown"]
    assert "Do this later" in result["on"]
    assert result["then"]["done"] is True and "Claude Code" in result["then"]["status"]
    assert "Continue" in result["then"]["on"] and result["after"] == "try"


def test_setup_without_an_assistant_passes_the_step_by_and_says_where_it_is_later(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
assistants = assistants.map((had) => ({ ...had, state: "absent" }));
setup.access = [];
setup.steps = ["microphone", "key"];
await open();
await settle();
await step("keep");
await click({ action: "setup-next" });
const passed = S.step;
await step("assistants");
return { passed, shown: part("step-main"), status: part("status-assistants"),
  on: part("step-on") };
""",
    )
    assert result["passed"] == "try"
    assert "When one is, connect it in" in result["shown"] and "Connections" in result["shown"]
    assert "None on this Mac" in result["status"] and "Continue" in result["on"]


@pytest.mark.parametrize("there", [True, False])
def test_a_command_is_named_only_where_it_can_be_typed(tmp_path: Path, there: bool) -> None:
    result = run_page(
        tmp_path,
        HERE
        + f"service.command = {str(there).lower()};"
        + """
setup.state = "done";
await open();
S.compare = { id: 4 };
S.models = { installed: [] };
const compare = compareCard({ id: 4, metadata: {} });
const undo = spokenEditNote({ status: "cancelled", text: "a",
  metadata: { spoken_edit: { deleted: true, edits: ["scratch that"], original: "a" } } }, false);
S.offline = true;
renderBanner();
return { compare, undo, banner: nodes.banner.innerHTML, move: moveGroup()[2] };
""",
    )
    link = 'data-page-link="settings" data-setting="terminal"'
    assert ("talkies restart" in result["banner"]) is there
    assert "Open Talkies from Applications" in result["banner"]
    assert ("talkies undo" in result["undo"]) is there
    for place in ("compare", "move"):
        assert (link in result[place]) is not there, place


def test_assistants_that_could_not_be_looked_for_are_not_left_out_in_silence(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HERE
        + """
H.routes["/api/connections"] = () => ({ ok: false, error: "Talkies is busy" });
await settings();
const seen = [row("assistants-unseen"), row("assistant-codex")];
H.routes["/api/connections"] = all3;
await connectAction("connect-look", { dataset: {} });
return { seen, now: [row("assistants-unseen"), row("assistant-codex")] };
""",
    )
    assert "couldn’t look for them: Talkies is busy" in result["seen"][0]
    assert 'data-action="connect-look"' in result["seen"][0] and result["seen"][1] == ""
    assert result["now"][0] == "" and "Codex" in result["now"][1]
