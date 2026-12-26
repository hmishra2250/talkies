from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from talkies import cli, replies, writeup
from talkies.config import BehaviorConfig


def test_draft_gives_instruction_and_reference_separately_to_local_model(monkeypatch):
    seen = []
    local = writeup.LocalModel("Ollama", "http://127.0.0.1:11434/v1", "small")
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: local)

    def chat(model, system, prompt, **kwargs):
        seen.append((model, system, json.loads(prompt)))
        return "Friday works for me, Priya."

    monkeypatch.setattr(writeup, "chat", chat)
    behavior = BehaviorConfig(notes_provider="claude-code", never_send=True)
    assert (
        replies.draft("Say Friday works", "Priya asks if Friday works.", behavior)
        == "Friday works for me, Priya."
    )
    assert seen[0][0] == local
    assert seen[0][2] == {
        "instruction": "Say Friday works",
        "reference_text": "Priya asks if Friday works.",
    }


def test_invalid_input_never_discovers_a_model(monkeypatch):
    monkeypatch.setattr(writeup, "find_model", lambda *_a, **_kw: pytest.fail("model discovery"))
    for instruction, reference in [
        ("", "x"),
        ("x", ""),
        ("x" * (replies.MAX_INSTRUCTION + 1), "y"),
        ("x", "y" * (replies.MAX_REFERENCE + 1)),
    ]:
        with pytest.raises(ValueError):
            replies.draft(instruction, reference, BehaviorConfig())


def test_no_local_model_or_truncated_output_has_no_preview(monkeypatch):
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: None)
    with pytest.raises(ValueError, match="No local"):
        replies.draft("Reply", "Thread", BehaviorConfig())
    monkeypatch.setattr(
        writeup,
        "find_model",
        lambda *a, **kw: writeup.LocalModel("Ollama", "http://127.0.0.1:1/v1", "small"),
    )

    def truncated(*args, **kwargs):
        kwargs["finish_reasons"].append("length")
        return "unfinished"

    monkeypatch.setattr(writeup, "chat", truncated)
    with pytest.raises(ValueError, match="finishing"):
        replies.draft("Reply", "Thread", BehaviorConfig())


def test_explicit_reference_is_bounded_and_unchanged(tmp_path):
    reference = tmp_path / "thread.txt"
    reference.write_text("A private conversation.", encoding="utf-8")
    assert replies.reference_text(str(reference), io.StringIO()) == "A private conversation."
    assert reference.read_text() == "A private conversation."
    with pytest.raises(ValueError, match="longer"):
        replies.reference_text("-", io.StringIO("x" * (replies.MAX_REFERENCE + 1)))
    with pytest.raises(ValueError, match="Pipe"):
        replies.reference_text("-", SimpleNamespace(isatty=lambda: True))


def test_cli_prints_draft_without_daemon_setup_or_source_changes(tmp_path, monkeypatch, capsys):
    file = tmp_path / "thread.txt"
    file.write_text("Can we meet Friday?", encoding="utf-8")
    assert "reply" in cli.NO_SETUP
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: pytest.fail("daemon"))
    monkeypatch.setattr(replies, "load_config", lambda: SimpleNamespace(behavior=BehaviorConfig()))
    monkeypatch.setattr(replies, "draft", lambda instruction, reference, behavior: "Friday works.")
    assert cli.main(["reply", "Say Friday works", "--reference", str(file)]) == 0
    out = capsys.readouterr()
    assert out.out == "Friday works.\n" and "Draft for review" in out.err
    assert file.read_text() == "Can we meet Friday?"
    assert list(tmp_path.iterdir()) == [file]


def test_cloud_or_remote_configuration_is_refused_before_transport(monkeypatch):
    monkeypatch.setattr(writeup, "_fetch_json", lambda *_a, **_kw: pytest.fail("transport"))
    for behavior in [
        BehaviorConfig(notes_model_url="https://elsewhere.invalid/v1"),
        BehaviorConfig(notes_model="large:cloud"),
    ]:
        with pytest.raises(ValueError):
            replies.draft("Reply", "Private thread", behavior)


def test_errors_do_not_print_private_reference_or_partial_model_output(monkeypatch, capsys):
    monkeypatch.setattr(replies.sys, "stdin", io.StringIO("private reference SECRET"))
    monkeypatch.setattr(replies, "load_config", lambda: SimpleNamespace(behavior=BehaviorConfig()))
    monkeypatch.setattr(
        writeup,
        "find_model",
        lambda *a, **kw: writeup.LocalModel("Local", "http://127.0.0.1:1/v1", "small"),
    )

    def broken(*args, **kwargs):
        raise ValueError("bad response containing private reference SECRET")

    monkeypatch.setattr(writeup, "chat", broken)
    assert replies.command(SimpleNamespace(reference="-", instruction=["Reply"])) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "SECRET" not in captured.err
    assert "usable draft" in captured.err


def test_a_reference_that_cannot_be_read_is_named(tmp_path, capsys):
    def reply(file):
        assert replies.command(SimpleNamespace(reference=str(file), instruction=["Reply"])) == 1
        return capsys.readouterr().err

    assert reply(tmp_path / "gone.txt") == f"talkies reply: {tmp_path / 'gone.txt'} isn’t there\n"
    assert reply(tmp_path) == f"talkies reply: {tmp_path} is a folder\n"
    latin = tmp_path / "latin.txt"
    latin.write_bytes("Café".encode("latin-1"))
    assert reply(latin) == f"talkies reply: {latin} isn’t UTF-8 text\n"
