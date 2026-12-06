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


SPEAKERS = {
    "ok": True,
    "transcript_id": 7,
    "status": "done",
    "voices": [
        {"voice": "them-1", "label": "Priya", "name": "Priya", "seconds": 312.0, "lines": 40},
        {"voice": "them-2", "label": "Speaker 2", "name": None, "seconds": 65.0, "lines": 9},
    ],
}


def test_speakers_lists_the_latest_meeting(monkeypatch, capsys) -> None:
    code, sent, out = run(monkeypatch, capsys, ["speakers"], SPEAKERS)
    assert code == 0 and sent == [{"command": "voices"}]
    assert out.out.splitlines() == [
        "Meeting 7",
        "  them-1   Priya                5:12 talking, 40 lines",
        "  them-2   Speaker 2            1:05 talking, 9 lines",
    ]


def test_speakers_names_and_asks_again(monkeypatch, capsys) -> None:
    code, sent, _out = run(
        monkeypatch, capsys, ["speakers", "7", "--name", "them-1=Priya Shah"], SPEAKERS
    )
    assert code == 0
    assert sent == [
        {"command": "name_voice", "voice": "them-1", "name": "Priya Shah", "transcript_id": 7}
    ]
    code, sent, out = run(
        monkeypatch, capsys, ["speakers", "--again"], {"ok": True, "transcript_id": 7}
    )
    assert sent == [{"command": "separate_voices"}] and "apart again" in out.out
    code, _sent, out = run(monkeypatch, capsys, ["speakers", "--name", "Priya"], SPEAKERS)
    assert code == 2 and "VOICE=NAME" in out.out


def test_speakers_shows_who_was_recognised_and_the_people_known(monkeypatch, capsys) -> None:
    recognised = {
        **SPEAKERS,
        "voices": [
            {**SPEAKERS["voices"][0], "named_by": "voice"},
            {**SPEAKERS["voices"][1], "suggestion": {"name": "Raj", "match": 0.6}},
        ],
    }
    _code, _sent, out = run(monkeypatch, capsys, ["speakers"], recognised)
    assert out.out.splitlines()[1:] == [
        "  them-1   Priya                5:12 talking, 40 lines  (recognised by voice)",
        "  them-2   Speaker 2            1:05 talking, 9 lines  (sounds like Raj?)",
    ]
    people = {
        "ok": True,
        "remember": True,
        "people": [{"name": "Priya", "meetings": 3, "seconds": 900.0}],
    }
    code, sent, out = run(monkeypatch, capsys, ["speakers", "--people"], people)
    assert code == 0 and sent == [{"command": "people"}]
    assert out.out.splitlines() == ["  Priya                    3 meetings, 15:00 heard"]
    code, sent, out = run(
        monkeypatch, capsys, ["speakers", "--forget", "Priya"], {**people, "people": []}
    )
    assert code == 0 and sent == [{"command": "forget_person", "name": "Priya"}]
    assert out.out.startswith("Forgot Priya's voice")
