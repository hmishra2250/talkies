"""`talkies agent-waiting`, run by a coding agent's hook: what it shows, and what it keeps quiet."""

import io
import json
import os
from typing import Any

import pytest

from talkies import agent_waiting, cli

CLAUDE = {
    "session_id": "abc",
    "cwd": "/Users/you/code/importer",
    "hook_event_name": "Notification",
    "message": "Claude needs your permission to run rm -rf secret-project",
    "notification_type": "permission_prompt",
}


def shown(event: Any, *, argument: bool = False) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    text = event if isinstance(event, str) else json.dumps(event)

    def show(summary: str, body: str) -> None:
        calls.append((summary, body))

    how = {"show": show, "tell": lambda _message: None}
    if argument:
        assert agent_waiting.run(text, **how) == 0
    else:
        assert agent_waiting.run(stdin=io.StringIO(text), **how) == 0
    return calls


def test_a_running_talkies_is_told_who_waits_and_nothing_the_agent_said(monkeypatch) -> None:
    told: list[dict] = []
    monkeypatch.setenv("TMUX", "/private/tmp/tmux-501/default,4242,0")
    event = {**CLAUDE, "transcript_path": "/Users/you/.claude/projects/x/abc.jsonl"}
    text = json.dumps(event)
    assert agent_waiting.run(text, show=lambda *_words: None, tell=told.append) == 0
    assert told == [
        {
            "command": "agent_waits",
            "agent": "Claude Code",
            "why": "needs your permission",
            "folder": "importer",
            "pid": os.getpid(),
            "tmux": "/private/tmp/tmux-501/default,4242,0",
            "session": "/Users/you/.claude/projects/x/abc.jsonl",
        }
    ]


def test_without_a_running_talkies_the_notification_still_comes(capsys) -> None:
    said: list[tuple[str, str]] = []

    def show(*words: str) -> None:
        said.append(words)

    assert agent_waiting.run(json.dumps(CLAUDE), show=show) == 0  # nothing listens in a test

    def broken(_message: dict) -> None:
        raise OSError("no")

    assert agent_waiting.run(json.dumps(CLAUDE), show=show, tell=broken) == 0
    assert said == [("Claude Code needs your permission", "importer")] * 2
    assert capsys.readouterr().out == ""


def test_claude_code_says_why_it_waits() -> None:
    assert shown(CLAUDE) == [("Claude Code needs your permission", "importer")]
    for kind, said in (
        ("idle_prompt", "Claude Code is waiting for you"),
        ("elicitation_dialog", "Claude Code has a question"),
        ("agent_needs_input", "Claude Code is waiting for you"),
    ):
        assert shown({**CLAUDE, "notification_type": kind}) == [(said, "importer")]
    assert shown({"hook_event_name": "Stop", "cwd": "/a/b"}) == [("Claude Code has finished", "b")]


def test_codex_through_notify_and_through_hooks() -> None:
    turn = {
        "type": "agent-turn-complete",
        "cwd": "/home/you/app",
        "last-assistant-message": "Renamed the secret project.",
    }
    assert shown(turn, argument=True) == [("Codex has finished", "app")]
    hook = {"hook_event_name": "PermissionRequest", "turn_id": "1", "cwd": "/home/you/app"}
    assert shown(hook) == [("Codex needs your permission", "app")]


def test_cursor() -> None:
    stop = {
        "hook_event_name": "stop",
        "status": "completed",
        "cursor_version": "3.0",
        "workspace_roots": ["/home/you/site"],
    }
    assert shown(stop) == [("Cursor has finished", "site")]
    assert shown({**stop, "status": "aborted"}) == []  # the user stopped it
    assert shown({**stop, "workspace_roots": []}) == [("Cursor has finished", "")]


def test_what_the_agent_said_is_not_shown() -> None:
    event = {
        **CLAUDE,
        "title": "secret",
        "last_assistant_message": "secret",
        "tool_input": "secret",
    }
    assert "secret" not in str(shown(event))


@pytest.mark.parametrize(
    "event",
    [
        {**CLAUDE, "notification_type": "auth_success"},
        {"hook_event_name": "PreToolUse", "cwd": "/a"},
        {"type": "something-new"},
        {},
        [],
        "",
        "not json",
    ],
)
def test_nothing_is_shown_for_anything_else(event: Any) -> None:
    assert shown(event) == []


def test_a_notification_that_fails_is_not_the_agents_problem(capsys) -> None:
    def broken(_summary: str, _body: str) -> None:
        raise OSError("no notifications here")

    assert agent_waiting.run(json.dumps(CLAUDE), show=broken) == 0
    printed = capsys.readouterr()
    assert printed.out == ""  # an agent may read a hook's output as an answer
    assert "no notifications here" in printed.err


def test_the_command(monkeypatch, capsys) -> None:
    calls = []
    monkeypatch.setattr(agent_waiting, "run", lambda event: calls.append(event) or 0)
    monkeypatch.setattr(cli, "_first_run", lambda _command: None)
    assert cli.main(["agent-waiting", '{"type": "agent-turn-complete"}']) == 0
    assert cli.main(["agent-waiting"]) == 0
    assert calls == ['{"type": "agent-turn-complete"}', None]
    assert capsys.readouterr().out == ""
    assert "agent-waiting" in cli.NO_SETUP  # a hook must not start the first-run setup
