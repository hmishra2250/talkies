"""What the window lists when nothing can answer: found on this computer, and nothing sent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from talkies import answerers, outbound
from talkies.writeup import ForeignServerError

HERE = SimpleNamespace(notes_model="", notes_model_url="")


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A computer with nothing on it; a test puts there what it needs."""

    has = SimpleNamespace(apps=set(), commands=set(), servers={}, asked=[], ran=[])

    def look(request, _seconds):
        has.asked.append(request.full_url)
        base = request.full_url.removesuffix("/models")
        if base not in has.servers:
            raise ConnectionRefusedError
        return {"data": []}

    def model(url, wanted="", **_how):
        found = has.servers[url]
        if isinstance(found, Exception):
            raise found
        return SimpleNamespace(model=found) if found else None

    monkeypatch.setattr(answerers.writeup, "_fetch_json", look)
    monkeypatch.setattr(answerers.writeup, "find_model", model)
    monkeypatch.setattr(
        answerers, "_application", lambda name: tmp_path / name if name in has.apps else None
    )
    monkeypatch.setattr(answerers, "_command", lambda name: name if name in has.commands else None)
    monkeypatch.setattr(answerers.subprocess, "Popen", lambda args, **_kw: has.ran.append(args))
    return has


def listed(cli=lambda _name: None, never=False) -> dict[str, dict]:
    return {row["id"]: row for row in answerers.found(HERE, cli=cli, never=never)}


def test_with_nothing_installed_each_can_be_got_and_the_local_ones_come_first(machine) -> None:
    rows = answerers.found(HERE, cli=lambda _name: None, never=False)
    assert [row["leaves"] for row in rows] == [False, False, True, True]
    assert {row["do"] for row in rows} == {"get"}
    assert all(url.startswith("http://127.0.0.1:") for url in machine.asked)  # only this computer


def test_a_running_model_can_be_used_and_an_empty_one_needs_a_model(machine) -> None:
    machine.servers = {
        "http://127.0.0.1:11434/v1": "llama3.2",
        "http://127.0.0.1:1234/v1": None,
    }
    rows = listed()
    assert rows["ollama"]["do"] == "use" and rows["ollama"]["model"] == "llama3.2"
    assert rows["lm-studio"]["state"] == "no_model" and rows["lm-studio"]["do"] == "get"


def test_another_accounts_server_is_not_offered(machine) -> None:
    machine.servers = {"http://127.0.0.1:11434/v1": ForeignServerError("another account's")}
    assert listed()["ollama"]["do"] != "use"


def test_what_is_installed_but_not_running_is_opened_or_said_how(machine) -> None:
    machine.apps = {"Ollama.app"}
    assert listed()["ollama"]["do"] == "open"
    machine.apps, machine.commands = set(), {"ollama", "lms"}
    rows = listed()
    # A bare command is its owner's to start; LM Studio's own can start its server.
    assert rows["ollama"]["do"] == "" and rows["ollama"]["run"] == "ollama serve"
    assert rows["lm-studio"]["do"] == "open"


def test_what_sends_words_out_says_to_whom_and_never_means_never(machine) -> None:
    rows = listed(cli=lambda name: f"/bin/{name}")
    assert rows["claude-cli"]["leaves"] and rows["claude-cli"]["to"] == "Anthropic"
    assert rows["codex-cli"]["to"] == "OpenAI" and rows["codex-cli"]["do"] == "use"
    refused = listed(cli=lambda name: f"/bin/{name}", never=True)
    assert refused["claude-cli"]["do"] == "" and refused["claude-cli"]["refused"]


def test_starting_one_opens_its_app_or_its_server(machine) -> None:
    machine.apps = {"Ollama.app", "LM Studio.app"}
    assert answerers.start("ollama") == ""
    assert machine.ran[0][:2] == ["/usr/bin/open", "-g"]
    assert "Developer" in answerers.start("lm-studio")
    machine.commands = {"lms"}
    assert answerers.start("lm-studio") == ""
    assert machine.ran[-1] == ["lms", "server", "start"]


def test_nothing_is_started_while_nothing_may_be_sent(machine, monkeypatch) -> None:
    """What the app does by itself once it runs, looking for updates say, isn't seen from here."""

    machine.apps = {"Ollama.app"}
    monkeypatch.setattr(answerers.outbound, "never", lambda: True)
    with pytest.raises(answerers.outbound.Blocked, match="Open Ollama yourself"):
        answerers.start("ollama")
    assert machine.ran == []


@pytest.mark.parametrize("name", ["claude-cli", "", "../../bin/sh"])
def test_only_the_two_known_programs_can_be_started(machine, name) -> None:
    with pytest.raises(ValueError):
        answerers.start(name)
    assert machine.ran == []


def test_what_get_opens_is_the_makers_own_page_and_goes_in_the_record(machine, monkeypatch) -> None:
    opened = []
    monkeypatch.setattr(outbound, "open_target", lambda page, trip: opened.append((page, trip)))
    for one in ("ollama", "claude-cli"):
        answerers.get(one)
    machine.servers["http://127.0.0.1:1234/v1"] = None  # running, with no model yet
    answerers.get("lm-studio")
    assert [page for page, _trip in opened] == [
        "https://ollama.com/download",
        "https://claude.com/claude-code",
        "https://lmstudio.ai/models",
    ]
    assert [trip.who for _page, trip in opened] == ["Ollama", "Anthropic", "LM Studio"]
    assert {trip.kind for _page, trip in opened} == {outbound.OPENED}
    with pytest.raises(ValueError):
        answerers.get("https://example.com")
