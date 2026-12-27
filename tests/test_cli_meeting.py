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
    assert out.out.startswith("Recording 12 can be shared")
    pages = {"said": "~/acme.html still shows it.", "do": "Delete the file."}
    answer = {"ok": True, "private": True, "pages": pages}
    code, sent, out = run(monkeypatch, capsys, ["private", "on", "12"], answer)
    assert out.out.splitlines()[1:] == ["~/acme.html still shows it. Delete the file."]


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
    assert code == 2 and "VOICE=NAME" in out.err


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


def test_calendar_status_and_the_next_meeting(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch,
        capsys,
        ["calendar"],
        {"ok": True, "state": "ok", "source": "ics", "address": "https://example.com/…",
         "events": 4, "brief": True,
         "next": {"title": "Launch sync", "start": "2026-12-07T10:00:00+00:00"}},
    )  # fmt: skip
    assert code == 0 and sent == [{"command": "calendar_status"}]
    assert "reading the address https://example.com/…, 4 events today; next: Launch" in out.out
    assert "Briefs before meetings: on" in out.out
    code, _sent, out = run(
        monkeypatch,
        capsys,
        ["calendar"],
        {"ok": True, "state": "permission", "source": "system", "system_label": "Calendar",
         "message": "Talkies needs access to your calendars", "brief": False},
    )  # fmt: skip
    assert code == 1 and "Calendar: Talkies needs access to your calendars" in out.out
    upcoming = {
        "event": {"title": "Launch sync", "start": "2026-12-07T10:00:00+00:00",
                  "attendees": [{"name": "Ana Lopez"}]},
        "brief": {"headline": "1 earlier meeting, 1 open action item",
                  "actions": [{"text": "Ana: draft the post"}],
                  "decisions": [{"text": "Ship on Friday"}],
                  "meetings": [{"id": 4, "title": "Launch sync", "why": "Same meeting"}]},
    }  # fmt: skip
    code, sent, out = run(
        monkeypatch, capsys, ["calendar", "--next"], {"ok": True, "next": upcoming}
    )
    assert code == 0 and sent == [{"command": "calendar_next"}]
    assert "Launch sync  (with Ana Lopez)" in out.out
    assert "  [ ] Ana: draft the post\n" in out.out and "  Decided: Ship on Friday\n" in out.out
    code, sent, out = run(
        monkeypatch, capsys, ["calendar", "--allow"], {"ok": True, "asking": True}
    )
    assert sent == [{"command": "calendar_allow"}] and "answer its prompt" in out.out


def test_speakers_names_the_invitees(monkeypatch, capsys) -> None:
    code, _sent, out = run(
        monkeypatch,
        capsys,
        ["speakers"],
        {"ok": True, "transcript_id": 3, "invited": ["Ben Okafor"],
         "voices": [{"voice": "them-2", "label": "Speaker 2", "seconds": 20, "lines": 2,
                     "invited": "Ben Okafor"}]},
    )  # fmt: skip
    assert code == 0
    assert "(Ben Okafor, the one person invited not named yet?)" in out.out
    assert "Invited, not named yet: Ben Okafor" in out.out


def test_speakers_says_how_far_telling_them_apart_has_got(monkeypatch, capsys) -> None:
    working = {**SPEAKERS, "status": "working", "progress": 0.4, "voices": []}
    _code, _sent, out = run(monkeypatch, capsys, ["speakers"], working)
    assert out.out.splitlines() == ["Meeting 7: telling the voices apart… 40%"]
    _code, _sent, out = run(monkeypatch, capsys, ["speakers"], {**working, "progress": None})
    assert out.out.splitlines() == ["Meeting 7: telling the voices apart…"]


CHAT_ANSWER = {
    "ok": True,
    "answer": "On March 3.",
    "thread": {"messages": [{"role": "you", "text": "When?"}, {"role": "assistant", "text": "x"}]},
}


def test_chat_asks_the_meeting_and_prints_the_answer(monkeypatch, capsys) -> None:
    code, sent, out = run(monkeypatch, capsys, ["chat", "when", "is", "launch?"], CHAT_ANSWER)
    assert code == 0 and out.out == "On March 3.\n"
    assert sent == [{"command": "chat_turn", "question": "when is launch?", "preset": None}]
    code, sent, _out = run(
        monkeypatch,
        capsys,
        ["chat", "--meeting", "12", "--preset", "catch_up", "--yes"],
        CHAT_ANSWER,
    )
    assert sent == [
        {
            "command": "chat_turn",
            "question": "",
            "preset": "catch_up",
            "transcript_id": 12,
        }
    ]


def test_chat_asks_for_consent_and_sends_nothing_without_it(monkeypatch, capsys) -> None:
    consent = "The meeting's transcript ... are sent to Anthropic (Claude) when you chat about it."
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    code, sent, out = run(
        monkeypatch, capsys, ["chat", "hi"], {"ok": True, "needs_consent": True, "consent": consent}
    )
    assert code == 1 and len(sent) == 1
    assert out.out == consent + "\n" and "--yes" in out.err


def test_chat_shows_or_clears_the_chat(monkeypatch, capsys) -> None:
    thread = {
        "messages": [
            {"role": "you", "text": "When?"},
            {"role": "assistant", "text": "March 3."},
            {"role": "event", "text": "Stopped."},
        ]
    }
    code, sent, out = run(monkeypatch, capsys, ["chat", "--show"], {"ok": True, "thread": thread})
    assert code == 0 and sent == [{"command": "chat_thread"}]
    assert out.out == "> When?\nMarch 3.\n\n(Stopped.)\n"
    code, sent, out = run(
        monkeypatch, capsys, ["chat", "--clear", "--meeting", "4"], {"ok": True, "cleared": True}
    )
    assert code == 0 and sent == [{"command": "chat_clear", "transcript_id": 4}]
    assert out.out == "Chat cleared.\n"
    code, _sent, out = run(
        monkeypatch, capsys, ["chat", "--clear"], {"ok": True, "cleared": True, "kept": ["Codex"]}
    )
    assert code == 1 and out.out == "Chat cleared. Codex still has a copy of it.\n"


def test_chat_agrees_to_the_cli_and_meeting_it_was_shown(monkeypatch, capsys) -> None:
    asked = {
        "ok": True,
        "needs_consent": True,
        "consent": "Sent to Anthropic (Claude).",
        "provider": "claude-cli",
        "started_at": "2026-12-07T10:00:00+00:00",
    }
    replies = iter([asked, CHAT_ANSWER])
    sent: list[dict] = []
    monkeypatch.setattr(
        cli, "send_request", lambda request, **_k: sent.append(request) or next(replies)
    )
    assert cli.main(["chat", "--yes", "when?"]) == 0
    assert sent[1] == {
        "command": "chat_turn",
        "question": "when?",
        "preset": None,
        "started_at": "2026-12-07T10:00:00+00:00",
        "consent": "claude-cli",
    }
    capsys.readouterr()


def test_chat_refuses_a_meeting_number_of_zero(monkeypatch, capsys) -> None:
    code, sent, out = run(monkeypatch, capsys, ["chat", "--meeting", "0", "--clear"], {})
    assert code == 2 and sent == [] and "--meeting" in out.err


def test_pause_and_resume_say_what_is_captured(monkeypatch, capsys) -> None:
    code, sent, out = run(
        monkeypatch, capsys, ["pause"], {"ok": True, "paused": True, "recorded": 754.2}
    )
    assert code == 0 and sent == [{"command": "pause"}]
    assert out.out == "Paused at 12:34. Nothing is captured until `talkies resume`.\n"
    code, sent, out = run(
        monkeypatch, capsys, ["resume"], {"ok": True, "paused": False, "recorded": 754.2}
    )
    assert code == 0 and sent == [{"command": "resume"}]
    assert out.out == "Recording again, from 12:34.\n"
    code, _sent, out = run(
        monkeypatch, capsys, ["pause"], {"ok": False, "error": "Nothing is being recorded"}
    )
    assert code == 1 and "Nothing is being recorded" in out.err
