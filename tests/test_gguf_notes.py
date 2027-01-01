from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from test_service import service

from talkies import replies, shadow
from talkies.llm import gguf
from talkies.llm.base import ProviderError
from talkies.writeup import LocalModel, find_model


def test_discovery_does_not_load_a_model_or_expose_its_path(tmp_path, monkeypatch):
    path = tmp_path / "notes.gguf"
    path.write_bytes(b"GGUF")
    monkeypatch.setattr(shadow, "find_llama_server", lambda: "/bin/llama-server")
    monkeypatch.setattr(shadow, "EditorServer", lambda *_a, **_kw: pytest.fail("loaded model"))
    provider = gguf.file_provider("", str(path))
    assert isinstance(provider, gguf.FileProvider)
    assert provider.name == "notes.gguf"
    assert provider.summary_label == "llama.cpp · notes.gguf"
    assert str(tmp_path) not in str(provider.describe())
    assert provider.describe()["cloud"] is False
    assert find_model("", str(path), fetch=lambda *_a: pytest.fail("disclosed path")) is None


@pytest.mark.parametrize("url,model", [("", "qwen3"), ("", "notes.gguf"), ("", "")])
def test_named_and_relative_models_remain_server_models(url, model):
    assert gguf.file_provider(url, model) is None


def test_an_explicit_url_keeps_server_discovery_in_charge(tmp_path):
    assert gguf.file_provider("http://127.0.0.1:8080/v1", str(tmp_path / "notes.gguf")) is None


def test_discovery_reports_missing_file_or_executable(tmp_path, monkeypatch):
    path = tmp_path / "notes.gguf"
    with pytest.raises(ProviderError, match="file is missing"):
        gguf.file_provider("", str(path))
    path.write_bytes(b"GGUF")
    monkeypatch.setattr(shadow, "find_llama_server", lambda: None)
    with pytest.raises(ProviderError, match="llama-server isn't installed"):
        gguf.file_provider("", str(path))


class FakeServer:
    url = "http://127.0.0.1:49152"

    def __init__(self):
        self.closed = False
        self.started = False
        self.start_error = None

    def start(self, *, timeout):
        self.started = True
        assert timeout > 0
        if self.start_error:
            raise self.start_error

    def close(self):
        self.closed = True


def fake_server(monkeypatch):
    server = FakeServer()
    made = []

    def construct(*args, **kwargs):
        made.append((args, kwargs))
        return server

    monkeypatch.setattr(shadow, "EditorServer", construct)
    return server, made


def test_a_reply_keeps_history_and_releases_model_memory(monkeypatch):
    server, made = fake_server(monkeypatch)
    requests = []

    def reply(local, system, prompt, **kwargs):
        requests.append((local, system, prompt, kwargs))
        return "# Agreed next steps\n\n**Summary**\nWe will send it Friday."

    monkeypatch.setattr(gguf, "chat", reply)
    provider = gguf.FileProvider(Path("/models/notes.gguf"), "/bin/llama-server")
    history = [("user", "Who will send it?"), ("assistant", "Ana will.")]
    result = provider.converse("Write notes", "Send Friday", history=history, timeout=20)
    assert result.startswith("# Agreed next steps")
    assert made == [
        (("/models/notes.gguf", "/bin/llama-server"), {"context": 16_384, "parallel": 1})
    ]
    local, system, prompt, kwargs = requests[0]
    assert local.url == "http://127.0.0.1:49152/v1" and local.model == "notes.gguf"
    assert (system, prompt, kwargs["history"]) == ("Write notes", "Send Friday", history)
    assert 0 < kwargs["timeout"] <= 20
    assert server.started and server.closed


@pytest.mark.parametrize("when", ["start", "reply", "cut_short"])
def test_every_failure_stops_the_server_and_releases_the_queue(monkeypatch, when):
    server, _made = fake_server(monkeypatch)
    if when == "start":
        server.start_error = OSError("could not start")

    def reply(*_args, finish_reasons, **_kwargs):
        if when == "reply":
            raise TimeoutError("no answer")
        finish_reasons.append("length")
        return "incomplete notes"

    monkeypatch.setattr(gguf, "chat", reply)
    provider = gguf.FileProvider(Path("/models/notes.gguf"), "/bin/llama-server")
    with pytest.raises((OSError, ProviderError)):
        provider.complete("s", "p", timeout=20)
    assert server.closed
    assert gguf._RUN_LOCK.acquire(blocking=False)
    gguf._RUN_LOCK.release()


def test_another_request_waits_without_loading_a_second_model(monkeypatch):
    monkeypatch.setattr(shadow, "EditorServer", lambda *_a, **_kw: pytest.fail("loaded model"))
    provider = gguf.FileProvider(Path("/models/notes.gguf"), "/bin/llama-server")
    with gguf._RUN_LOCK, pytest.raises(ProviderError, match="busy"):
        provider.complete("s", "p", timeout=0.001)


def test_notes_server_uses_the_requested_context_and_slot_count(tmp_path):
    model = tmp_path / "notes.gguf"
    model.write_bytes(b"GGUF")
    argv = []

    class Process:
        stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def terminate(self):
            self.stopped = True

        def wait(self, timeout):
            return 0

    process = Process()

    def launch(args, **kwargs):
        argv.extend(args)
        assert kwargs["start_new_session"] is True
        return process

    server = shadow.EditorServer(
        str(model),
        "/bin/llama-server",
        context=16_384,
        parallel=1,
        popen=launch,
        fetch=lambda *_args: {"status": "ok"},
        port=lambda: 49152,
    )
    try:
        server.start()
        assert argv[argv.index("-c") + 1] == "16384"
        assert argv[argv.index("--parallel") + 1] == "1"
        assert argv[argv.index("--host") + 1] == "127.0.0.1"
    finally:
        server.close()
    assert process.stopped


def test_a_notes_file_leaves_edits_and_replies_to_the_running_server(tmp_path, monkeypatch):
    """A file chosen for notes made every edit say that no local model was running."""

    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "notes.gguf"
    path.write_bytes(b"GGUF")
    instance.config.behavior.notes_model = str(path)
    asked = []

    def find(url="", model="", **_options):
        asked.append(model)
        return LocalModel("Ollama", "http://127.0.0.1:11434/v1", model or "llama3.2")

    monkeypatch.setattr("talkies.daemon.find_model", find)
    monkeypatch.setattr("talkies.daemon.chat", lambda *_a, **_k: "Shorter.")
    reply, who = instance._edit_text("s", "p", label="Editing", started_at=datetime.now())
    assert reply == "Shorter." and who["model"] == "llama3.2"
    assert instance.local_editor() == "llama3.2"
    monkeypatch.setattr("talkies.replies.writeup.find_model", find)
    monkeypatch.setattr("talkies.replies.writeup.chat", lambda *_a, **_k: "Yes, Friday.")
    replies.draft("Say yes", "Is Friday fine?", instance.config.behavior)
    assert asked == ["", "", ""]


def test_a_private_chat_is_answered_by_the_notes_file(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "notes.gguf"
    instance.config.behavior.notes_model = str(path)
    provider, why = instance._chat_provider(private=True)
    assert provider is None and "file is missing" in why
    path.write_bytes(b"GGUF")
    monkeypatch.setattr(shadow, "find_llama_server", lambda: "/bin/llama-server")
    provider, why = instance._chat_provider(private=True)
    assert isinstance(provider, gguf.FileProvider) and not provider.cloud and not why
