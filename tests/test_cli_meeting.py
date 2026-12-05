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
