from talkies import cli


def run(monkeypatch, capsys, argv, response):
    sent = []

    def fake_send(request, **_kwargs):
        sent.append(request)
        return response

    monkeypatch.setattr(cli, "send_request", fake_send)
    code = cli.main(argv)
    return code, sent, capsys.readouterr()


def test_context_pastes_by_default_and_says_so(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch,
        capsys,
        ["context", "--minutes", "5", "--preset", "catch_up"],
        {"ok": True, "delivery": "paste", "segments": 3, "text": "long transcript"},
    )
    assert code == 0
    assert sent == [{"command": "paste_context", "minutes": 5.0, "preset": "catch_up"}]
    assert out.out == "Pasted 3 transcript lines\n"  # not the whole transcript


def test_context_print_writes_the_text(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch, capsys, ["context", "--print"], {"ok": True, "text": "Here it is.\n"}
    )
    assert code == 0 and sent[0]["command"] == "meeting_context"
    assert out.out == "Here it is.\n"


def test_ask_names_the_assistant(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch,
        capsys,
        ["ask", "chatgpt"],
        {"ok": True, "assistant": "chatgpt", "prefilled": False, "segments": 1},
    )
    assert code == 0
    assert sent == [{"command": "ask", "assistant": "chatgpt", "minutes": None, "preset": None}]
    assert out.out == "Opened ChatGPT with 1 transcript line (on the clipboard)\n"


def test_no_meeting_is_an_error(monkeypatch, capsys) -> None:
    code, _sent, out = run(
        monkeypatch, capsys, ["context", "--copy"], {"ok": False, "error": "No meeting to share"}
    )
    assert code == 1 and "No meeting to share" in out.err


def test_write_up_runs_on_this_computer_by_default(monkeypatch, capsys) -> None:
    model = {"server": "Ollama", "url": "http://127.0.0.1:11434/v1", "model": "llama3.2"}
    code, sent, out = run(
        monkeypatch,
        capsys,
        ["write-up", "12", "--template", "standup"],
        {"ok": True, "writing": True, "transcript_id": 12, "model": model},
    )
    assert code == 0
    assert sent == [
        {"command": "write_up", "transcript_id": 12, "template": "standup", "assistant": None}
    ]
    assert out.out.startswith("Writing up meeting 12 with llama3.2 (Ollama).")


def test_write_up_with_claude_hands_it_over(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch,
        capsys,
        ["write-up", "--with", "claude"],
        {"ok": True, "assistant": "claude", "prefilled": False, "segments": 40},
    )
    assert code == 0 and sent[0]["assistant"] == "claude" and sent[0]["transcript_id"] is None
    assert "Claude" in out.out


def test_private_marks_the_recording_or_a_saved_meeting(monkeypatch, capsys) -> None:
    code, sent, out = run(monkeypatch, capsys, ["private"], {"ok": True, "private": True})
    assert code == 0 and sent == [
        {"command": "set_private", "private": True, "transcript_id": None}
    ]
    assert out.out.startswith("This recording is private")
    code, sent, out = run(
        monkeypatch, capsys, ["private", "off", "12"], {"ok": True, "private": False}
    )
    assert sent[-1] == {"command": "set_private", "private": False, "transcript_id": 12}
    assert out.out.startswith("Meeting 12 can be shared")
