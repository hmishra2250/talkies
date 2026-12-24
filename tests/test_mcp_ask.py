"""ask_user_by_voice as an MCP client meets it (mcp.py): listed only when allowed, waiting no
longer than the client does, and withdrawn when the client no longer wants the answer."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from talkies import mcp, questions

QUESTION = "Rename the column, or keep both?"


class Daemon:
    """The daemon's side of a question: ``states`` are its answers to each look after it."""

    def __init__(self, *states: dict[str, Any]) -> None:
        self.states = list(states)
        self.requests: list[dict[str, Any]] = []
        self.now = 0.0

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(payload)
        self.now += 1  # as if a second passed between looks
        if payload["command"] == "ask_by_voice":
            return state("waiting")
        if payload.get("withdraw"):
            return state("no_answer", reason="withdrawn")
        return self.states.pop(0) if self.states else state("waiting")


def state(name: str, **fields: Any) -> dict[str, Any]:
    return {"ok": True, "id": 4, "state": name, "reason": None, "answer": None, **fields}


@pytest.fixture(autouse=True)
def quick(monkeypatch) -> None:
    monkeypatch.setattr(mcp, "ASK_POLL_SECONDS", 0)


def server(daemon, client: str = "", *, allowed: bool = True) -> mcp.Server:
    made = mcp.Server(
        request=daemon,
        allow_changes=lambda: False,
        allow_asking=lambda: allowed,
        clock=lambda: getattr(daemon, "now", 0.0),
    )
    if client:
        made.dispatch("initialize", {"clientInfo": {"name": client, "version": "1"}})
    return made


def ask(made: mcp.Server, question: Any = QUESTION) -> dict[str, Any]:
    return made.call_tool({"name": mcp.ASK, "arguments": {"question": question}})


def said(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


# ---- off until allowed -----------------------------------------------------------------------


def test_the_tool_is_not_there_until_the_user_allows_it() -> None:
    def names(made: mcp.Server) -> set[str]:
        return {tool["name"] for tool in made.dispatch("tools/list", {})["tools"]}

    daemon = Daemon()
    off, on = server(daemon, allowed=False), server(daemon)
    assert mcp.ASK not in names(off) and mcp.ASK in names(on)
    assert mcp.ASK not in off.dispatch("initialize", {})["instructions"]
    assert mcp.ASK in on.dispatch("initialize", {})["instructions"]
    refused = ask(off)
    assert refused["isError"] and "Settings" in said(refused)
    assert daemon.requests == []


def test_the_switch_is_read_afresh_and_only_a_real_true_counts(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "talkies" / "config.toml"
    path.parent.mkdir()
    for written, allowed in (("true", True), ('"true"', False), ("false", False)):
        path.write_text(f"[behavior]\nmcp_ask_by_voice = {written}\n")
        assert mcp._asking_allowed() is allowed
        assert mcp._changes_allowed() is False  # a switch of its own


def test_the_tool_says_not_to_use_it_for_approvals() -> None:
    (tool,) = mcp.ASK_TOOLS
    assert "Never use it to get approval" in tool["description"]
    assert tool["annotations"]["readOnlyHint"] is False


# ---- asking ----------------------------------------------------------------------------------


def test_the_answer_is_the_tools_result() -> None:
    daemon = Daemon(state("waiting"), state("answering"), state("answered", answer="Keep both."))
    result = ask(server(daemon, "cursor-vscode"))
    assert result["isError"] is False
    assert said(result).startswith("The user answered by voice: Keep both.")
    assert mcp.BEGIN_MARKER not in said(result)  # their own words, not a meeting's
    structured = result["structuredContent"]
    assert (structured["status"], structured["answer"]) == ("answered", "Keep both.")
    first = daemon.requests[0]
    assert first["question"] == QUESTION and first["agent"] == "Cursor"
    assert first["asker"].endswith(str(os.getpid()))
    assert all(request["id"] == 4 for request in daemon.requests[1:])


def _ask_with(made: mcp.Server, options: Any) -> dict[str, Any]:
    arguments = {"question": QUESTION, "options": options}
    return made.call_tool({"name": mcp.ASK, "arguments": arguments})


def test_options_go_with_the_question_and_the_one_chosen_comes_back() -> None:
    chosen = state("answered", answer="Keep both", option=2, pressed=True)
    daemon = Daemon(chosen)
    result = _ask_with(server(daemon, "cursor-vscode"), ["Rename it", " Keep  both "])
    assert daemon.requests[0]["options"] == ["Rename it", "Keep both"]
    assert said(result).startswith("The user chose: Keep both")
    assert "Option 2 of yours" in said(result) and "not approval" in said(result)
    assert result["structuredContent"]["option"] == 2
    spoken = Daemon(state("answered", answer="Keep both", option=2))
    text = said(_ask_with(server(spoken), ["Rename it", "Keep both"]))
    assert text.startswith("The user answered by voice: Keep both") and "misheard" in text
    own = Daemon(state("answered", answer="Neither"))
    assert "Option" not in said(_ask_with(server(own), ["Rename it", "Keep both"]))


@pytest.mark.parametrize("options", ["Keep both", ["One"], ["a"] * 2, ["a", 7], list("abcde")])
def test_options_that_make_no_choice_are_said_to_the_agent(options) -> None:
    daemon = Daemon()
    result = _ask_with(server(daemon), options)
    assert result["isError"] is True and daemon.requests == []


def test_the_tool_says_how_options_work_and_that_they_never_approve() -> None:
    (tool,) = mcp.ASK_TOOLS
    offered = tool["inputSchema"]["properties"]["options"]
    assert (offered["minItems"], offered["maxItems"]) == (2, questions.MAX_OPTIONS)
    assert "options" in tool["description"] and "digit" in tool["description"]
    assert "Not for approval" in offered["description"]
    assert tool["inputSchema"]["required"] == ["question"]


def test_a_client_given_text_alone_gets_the_answer_in_it() -> None:
    result = ask(server(Daemon(state("answered", answer="Port 8080")), "claude-code"))
    assert "Port 8080" in said(result) and "structuredContent" not in result


@pytest.mark.parametrize("reason", sorted(mcp.NO_ANSWER_TEXT))
def test_no_answer_is_a_result_not_an_error(reason) -> None:
    result = ask(server(Daemon(state("no_answer", reason=reason))))
    assert result["isError"] is False and said(result).startswith("No answer.")
    assert result["structuredContent"]["answer"] is None
    assert result["structuredContent"]["reason"] == reason


def test_every_reason_the_daemon_gives_has_words() -> None:
    names = ("DECLINED", "CANCELLED", "NOTHING_HEARD", "TIMEOUT")
    names += ("RECORDING", "NO_MODEL", "BUSY", "WITHDRAWN")
    reasons = {getattr(questions, name) for name in names}
    assert reasons == set(mcp.NO_ANSWER_TEXT)


@pytest.mark.parametrize(
    ("client", "limit"), [("claude-code", 120), ("codex-mcp-client", 60), ("another", 60)]
)
def test_it_gives_up_before_the_client_does(client, limit) -> None:
    class Unanswered(Daemon):
        def __call__(self, payload):
            reply = super().__call__(payload)
            return state("no_answer", reason="timeout") if payload.get("leaving") else reply

    daemon = Unanswered()
    result = ask(server(daemon, client))
    assert "in time" in said(result) and daemon.requests[-1]["leaving"] is True
    assert limit / 2 < daemon.now < limit


@pytest.mark.parametrize(("client", "limit"), [("claude-code", 120), ("codex-mcp-client", 60)])
def test_an_answer_still_being_spoken_can_be_fetched_by_asking_again(client, limit) -> None:
    daemon = Daemon(*[state("answering")] * 200)
    result = ask(server(daemon, client))
    assert daemon.now < limit and daemon.requests[-1]["leaving"] is True
    assert "exactly the same question" in said(result)
    assert mcp.ASK in said(result)


def test_talkies_busy_transcribing_is_asked_again() -> None:
    slow = {"ok": False, "error": "did not answer", "timeout": True}
    daemon = Daemon(state("answering"), slow, slow, state("answered", answer="Yes"))
    assert "Yes" in said(ask(server(daemon)))


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        ({"ok": False, "error": "x", "unreachable": True}, "isn't running"),
        ({"ok": False, "error": "x", "timeout": True}, "busy"),
        ({"ok": False, "error": "Unknown command: ask_by_voice"}, "too old"),
        ({"ok": False, "error": questions.ASK_OFF}, "Settings"),
    ],
)
def test_a_talkies_that_cannot_ask_is_an_error_that_says_why(reply, words) -> None:
    result = ask(server(lambda _payload: reply))
    assert result["isError"] and words in said(result)


def test_turned_off_while_it_waits_ends_it() -> None:
    daemon = Daemon(state("waiting"), {"ok": False, "error": questions.ASK_OFF})
    result = ask(server(daemon))
    assert result["isError"] and len(daemon.requests) == 3


@pytest.mark.parametrize("question", [None, "", "  ", 7, "x" * (questions.QUESTION_CHARS + 1)])
def test_a_question_that_cannot_be_shown_is_refused_here(question) -> None:
    daemon = Daemon()
    assert ask(server(daemon), question)["isError"] and daemon.requests == []


def test_the_agent_is_named_as_the_user_knows_it() -> None:
    names = {
        "claude-code": "Claude Code",
        "codex-mcp-client": "Codex",
        "cursor-vscode": "Cursor",
        "my_own-agent": "My Own Agent",
        "Visual Studio Code": "Visual Studio Code",
        "": "",
    }
    assert {name: mcp._agent_name(name) for name in names} == names


def test_the_folder_says_which_of_several_agents_asks(tmp_path, monkeypatch) -> None:
    project = tmp_path / "webshop"
    project.mkdir()
    monkeypatch.chdir(project)
    assert mcp._place() == "webshop"
    monkeypatch.setattr(Path, "home", lambda: project.resolve())
    assert mcp._place() == ""  # an app started from the desktop has no folder of its own
    monkeypatch.chdir("/")
    assert mcp._place() == ""


# ---- the connection --------------------------------------------------------------------------


class Client:
    """A client at the other end of real pipes, as the server's reading and waiting overlap."""

    def __init__(self, daemon) -> None:
        their_in, self._out = os.pipe()
        self._in, their_out = os.pipe()
        self.out = os.fdopen(self._out, "w")
        self.replies = os.fdopen(self._in)
        self.thread = threading.Thread(target=self._serve, args=(their_in, their_out, daemon))
        self.thread.start()

    @staticmethod
    def _serve(their_in: int, their_out: int, daemon) -> None:
        with os.fdopen(their_in) as stdin, os.fdopen(their_out, "w") as stdout:
            mcp.serve(
                stdin,
                stdout,
                request=daemon,
                allow_changes=lambda: False,
                allow_asking=lambda: True,
            )

    def send(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> None:
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}, **more}
        self.out.write(json.dumps(message) + "\n")
        self.out.flush()

    def ask(self, number: int) -> None:
        self.send("tools/call", {"name": mcp.ASK, "arguments": {"question": QUESTION}}, id=number)

    def reply(self) -> dict[str, Any]:
        return json.loads(self.replies.readline())

    def close(self) -> None:
        self.out.close()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()
        self.replies.close()


class Patient(Daemon):
    """A daemon whose user takes until ``answer`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.asked, self.answer, self.withdrawn = (threading.Event() for _ in range(3))

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "ask_by_voice":
            self.asked.set()
        if payload.get("withdraw"):
            self.withdrawn.set()
        time.sleep(0.005)
        if self.answer.is_set():
            return state("answered", answer="Keep both.")
        return super().__call__(payload)


@pytest.fixture
def patient() -> Patient:
    return Patient()


@pytest.fixture
def client(patient):
    made = Client(patient)
    yield made
    if not made.out.closed:
        made.close()


def test_other_requests_are_answered_while_the_user_thinks(client, patient) -> None:
    client.ask(1)
    assert patient.asked.wait(5)
    client.send("ping", id=2)
    assert client.reply() == {"jsonrpc": "2.0", "id": 2, "result": {}}
    patient.answer.set()
    answered = client.reply()
    assert answered["id"] == 1 and "Keep both." in said(answered["result"])


def test_a_cancelled_call_withdraws_the_question_and_gets_no_reply(client, patient) -> None:
    client.ask(1)
    assert patient.asked.wait(5)
    client.send("notifications/cancelled", {"requestId": 99})  # not ours
    client.send("ping", id=2)
    assert client.reply()["id"] == 2 and not patient.withdrawn.is_set()
    client.send("notifications/cancelled", {"requestId": 1})
    assert patient.withdrawn.wait(5)
    client.send("ping", id=3)
    assert client.reply()["id"] == 3  # nothing came for 1 in between


def test_a_client_that_closes_takes_its_question_with_it(client, patient) -> None:
    client.ask(1)
    assert patient.asked.wait(5)
    client.close()
    assert patient.withdrawn.is_set()


def test_a_line_that_only_mentions_the_tool_is_answered_in_turn() -> None:
    made = server(Daemon())
    mention = {
        "id": 1,
        "method": "tools/call",
        "params": {"name": "x", "arguments": {"q": mcp.ASK}},
    }
    for line in (json.dumps(mention), f'"{mcp.ASK}"', f"{mcp.ASK} {{", f'[{{"a": "{mcp.ASK}"}}]'):
        assert made.waits(line) is False
