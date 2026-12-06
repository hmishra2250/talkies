import json
from urllib.request import Request

import pytest

from talkies.writeup import (
    TEMPLATES,
    LocalModel,
    add_to_note,
    find_model,
    instructions,
    is_loopback,
    write_up,
)


def test_only_this_computer_counts_as_local() -> None:
    assert is_loopback("http://127.0.0.1:11434/v1")
    assert is_loopback("http://localhost:1234/v1")
    assert is_loopback("http://[::1]:8080/v1")
    assert not is_loopback("http://192.168.1.5:11434/v1")
    assert not is_loopback("https://api.openai.com/v1")
    with pytest.raises(ValueError):
        find_model("https://api.openai.com/v1")
    with pytest.raises(ValueError):
        write_up(LocalModel("Custom", "https://example.com/v1", "m"), "hi")


def test_finds_the_first_server_that_answers_and_skips_embedding_models() -> None:
    asked: list[str] = []

    def fetch(request: Request, timeout: float):
        asked.append(request.full_url)
        if ":1234/" not in request.full_url:
            raise ConnectionRefusedError
        return {"data": [{"id": "nomic-embed-text"}, {"id": "qwen3-8b"}]}

    assert find_model(fetch=fetch) == LocalModel(
        "LM Studio", "http://127.0.0.1:1234/v1", "qwen3-8b"
    )
    assert asked[0].startswith("http://127.0.0.1:11434/")
    assert find_model(fetch=lambda request, timeout: {"data": []}) is None
    chosen = find_model("http://localhost:11434/v1/", "llama3.2", fetch=fetch)
    assert chosen is None  # the configured server isn't answering
    answering = find_model(
        "http://localhost:11434/v1/", "llama3.2", fetch=lambda r, t: {"data": [{"id": "x"}]}
    )
    assert answering == LocalModel("Custom", "http://localhost:11434/v1", "llama3.2")


def test_write_up_asks_the_model_and_drops_its_thinking() -> None:
    sent: list[dict] = []

    def fetch(request: Request, timeout: float):
        assert request.full_url == "http://127.0.0.1:11434/v1/chat/completions"
        sent.append(json.loads(request.data))
        return {"choices": [{"message": {"content": "<think>hmm</think>\n**Summary**: ok"}}]}

    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    assert write_up(local, "the transcript", fetch=fetch) == "**Summary**: ok"
    assert sent[0]["model"] == "llama3.2" and sent[0]["stream"] is False
    assert sent[0]["messages"][-1] == {"role": "user", "content": "the transcript"}
    with pytest.raises(ValueError):
        write_up(local, "x", fetch=lambda r, t: {"choices": []})


def test_every_template_asks_for_grounded_notes() -> None:
    for key in TEMPLATES:
        assert "Use only what is in the transcript" in instructions(key)
    with pytest.raises(ValueError):
        instructions("nope")


def test_the_write_up_goes_above_the_notes_and_replaces_an_older_one(tmp_path) -> None:
    note = tmp_path / "m.md"
    note.write_text(
        "# Meeting transcript\n\n- Recorded: x\n\n## My notes\n\nmine\n\n## Transcript\n\nhi\n"
    )
    add_to_note(note, "## Decisions\n\n- ship it")
    text = note.read_text()
    assert text.index("## Summary") < text.index("## My notes")
    assert "### Decisions" in text  # nested under ## Summary
    add_to_note(note, "newer")
    text = note.read_text()
    assert text.count("## Summary") == 1 and "newer" in text and "ship it" not in text
    assert "## My notes\n\nmine" in text and "## Transcript\n\nhi" in text


def test_requests_never_go_through_a_proxy(monkeypatch) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from talkies import writeup

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            body = b'{"data": [{"id": "m"}]}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # A proxy that would see the transcript: nothing listens there, so using it fails.
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        assert writeup.find_model(url) == LocalModel("Custom", url, "m")
    finally:
        server.shutdown()


def test_a_second_write_up_replaces_the_first_even_with_top_level_headings(tmp_path) -> None:
    note = tmp_path / "m.md"
    note.write_text("# Meeting transcript\n\n## Transcript\n\nhi\n")
    add_to_note(note, "# Meeting Notes\n\nFirst version")
    add_to_note(note, "# Meeting Notes\n\nSecond version")
    text = note.read_text()
    assert "Second version" in text and "First version" not in text
    assert "### Meeting Notes" in text and text.count("## Summary") == 1


def test_chat_sends_the_command_prompt_to_the_local_model() -> None:
    from talkies.writeup import COMMAND_SYSTEM, LocalModel, chat, command_prompt

    sent = []

    def fetch(request, _timeout):
        sent.append(json.loads(request.data))
        return {"choices": [{"message": {"content": "<think>hmm</think>Done."}}]}

    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3")
    assert chat(local, COMMAND_SYSTEM, command_prompt("shorter", "a b c"), fetch=fetch) == "Done."
    assert sent[0]["messages"][0]["content"] == COMMAND_SYSTEM
    assert sent[0]["messages"][1]["content"] == "Instruction: shorter\n\nText:\na b c"
    assert command_prompt("write a haiku", None) == "Instruction: write a haiku"
    with pytest.raises(ValueError):
        chat(LocalModel("Custom", "http://example.com/v1", "x"), "s", "p", fetch=fetch)


def test_ollama_cloud_models_never_count_as_on_this_computer() -> None:
    from talkies.writeup import chat, is_cloud_model

    assert is_cloud_model("gpt-oss:120b-cloud") and is_cloud_model("gemma4:cloud")
    assert not is_cloud_model("llama3.2") and not is_cloud_model("qwen3:8b")
    listing = {"data": [{"id": "gpt-oss:120b-cloud"}, {"id": "llama3.2"}]}
    with pytest.raises(ValueError, match="cloud"):
        find_model("", "gemma4:cloud", fetch=lambda r, t: listing)
    # Chosen for the user: the first model that runs here, never a cloud one.
    assert find_model(fetch=lambda r, t: listing).model == "llama3.2"
    only_cloud = {"data": [{"id": "gpt-oss:120b-cloud"}]}
    assert find_model(fetch=lambda r, t: only_cloud) is None
    sent: list[Request] = []
    with pytest.raises(ValueError, match="cloud"):
        chat(
            LocalModel("Ollama", "http://127.0.0.1:11434/v1", "gemma4:cloud"),
            "system",
            "a private transcript",
            fetch=lambda request, timeout: sent.append(request),
        )
    assert sent == []


def test_a_write_up_leaves_a_summary_heading_in_my_notes_alone(tmp_path) -> None:
    note = tmp_path / "m.md"
    note.write_text(
        "# Meeting transcript\n\n- Recorded: x\n\n## My notes\n\nagenda\n\n## Summary\n\n"
        "my own summary\n\n## Transcript\n\nhi\n"
    )
    add_to_note(note, "the write-up")
    add_to_note(note, "a newer write-up")
    text = note.read_text()
    assert text.index("## Summary\n\na newer write-up") < text.index("## My notes")
    assert "the write-up" not in text.replace("a newer write-up", "")
    assert "## My notes\n\nagenda\n\n## Summary\n\nmy own summary\n\n## Transcript\n\nhi" in text
