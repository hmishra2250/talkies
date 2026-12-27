"""What the terminal command does when it is typed wrong, refused, interrupted or read by a person:
a plain sentence, never a traceback, and nothing written over or sent out unasked."""

import argparse
import json
import os
import stat
import struct
import zlib
from pathlib import Path

import pytest

from talkies import cli, mcp, replies, speech_model, subtitles
from talkies.store import TranscriptStore


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A home of its own, and nothing that starts or reaches a Talkies."""

    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setattr(cli, "_first_run", lambda _command: None)
    monkeypatch.setattr(cli, "_start_daemon", lambda: pytest.fail("started Talkies"))
    return tmp_path


def at_a_terminal(monkeypatch: pytest.MonkeyPatch, there: bool = True) -> None:
    for stream in (cli.sys.stdin, cli.sys.stdout, cli.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: there, raising=False)


def save(text: str, *, audio: Path | None = None, mode: str = "dictation", **metadata) -> int:
    return TranscriptStore().save(
        mode=mode, text=text, audio_path=audio, note_path=None, metadata=metadata, raw_text=text
    )


# --- export-benchmark -----------------------------------------------------------------------------


def corrected(home: Path, name: str, **metadata) -> int:
    audio = home / f"{name}.wav"
    audio.write_bytes(b"audio")
    made = save("heard", audio=audio, **metadata)
    assert TranscriptStore().update_text(made, f"{name} words")
    return made


def test_the_benchmark_leaves_out_private_and_discarded_recordings(home, capsys) -> None:
    corrected(home, "ordinary")
    corrected(home, "private", private=True)
    discarded = corrected(home, "discarded")
    store = TranscriptStore()
    with store._connect() as connection:
        connection.execute("UPDATE transcripts SET status = 'cancelled' WHERE id = ?", (discarded,))
    out = home / "new" / "bench.json"
    assert cli.main(["export-benchmark", str(out)]) == 0
    assert [pair["reference"] for pair in json.loads(out.read_text())] == ["ordinary words"]
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    said = capsys.readouterr().out
    assert "Wrote 1 corrected pair to" in said and "Left out 2 that are private" in said


def test_the_benchmark_is_not_written_over_a_file_unasked(home, monkeypatch, capsys) -> None:
    corrected(home, "ordinary")
    out = home / "bench.json"
    out.write_text("mine")
    at_a_terminal(monkeypatch, False)
    assert cli.main(["export-benchmark", str(out)]) == 1
    assert out.read_text() == "mine" and "left alone" in capsys.readouterr().err
    at_a_terminal(monkeypatch)
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert cli.main(["export-benchmark", str(out)]) == 1 and out.read_text() == "mine"
    monkeypatch.setattr("builtins.input", lambda _question: "y")
    assert cli.main(["export-benchmark", str(out)]) == 0
    assert json.loads(out.read_text())[0]["reference"] == "ordinary words"
    assert cli.main(["export-benchmark", str(home)]) == 1  # a folder
    assert "is a folder" in capsys.readouterr().err


# --- the command alone ----------------------------------------------------------------------------


def test_talkies_alone_at_a_terminal_shows_its_help(monkeypatch, capsys) -> None:
    at_a_terminal(monkeypatch)
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: pytest.fail("asked the service"))
    assert cli.main([]) == 0
    assert "usage: talkies" in capsys.readouterr().out


@pytest.mark.parametrize("kept_in", ["pipe", "file"])
def test_an_assistant_that_runs_talkies_alone_never_opens_the_microphone(
    monkeypatch, tmp_path, kept_in
) -> None:
    at_a_terminal(monkeypatch, False)
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: pytest.fail("asked the service"))
    _reads, pipe = os.pipe()
    with (
        os.fdopen(_reads, "rb"),
        os.fdopen(pipe, "w") as piped,
        (tmp_path / "out.txt").open("w+") as file,
    ):
        monkeypatch.setattr(cli.sys, "stdout", piped if kept_in == "pipe" else file)
        assert cli.main([]) == 0


def test_a_shortcut_that_runs_talkies_alone_goes_on_dictating(monkeypatch) -> None:
    nowhere = open(os.devnull, "w")  # noqa: SIM115 - closed with the test
    monkeypatch.setattr(cli.sys, "stdout", nowhere)
    at_a_terminal(monkeypatch, False)
    sent: list[dict] = []
    monkeypatch.setattr(cli, "send_request", lambda ask, **_k: sent.append(ask) or {"ok": True})
    assert cli.main([]) == 0
    monkeypatch.setattr(cli.sys, "stdin", None)  # as a desktop may start it
    assert cli.main([]) == 0
    assert sent == [{"command": "toggle", "mode": "dictation"}] * 2


# --- failures are said in a line ------------------------------------------------------------------


def one_line(capsys) -> str:
    said = capsys.readouterr().err.strip()
    assert "Traceback" not in said and len(said.splitlines()) == 1
    return said


@pytest.mark.parametrize(
    "error",
    [
        OSError("We couldn't connect to the hub\nand more"),
        ValueError("Invalid model size"),
        RuntimeError(""),
    ],
)
def test_a_model_that_cant_be_downloaded_is_said_in_a_line(monkeypatch, capsys, error) -> None:
    def offline(*_args, **_options):
        raise error

    monkeypatch.setattr(speech_model, "local_path", lambda _name: None)
    monkeypatch.setattr(speech_model, "fetch", offline)
    assert cli.main(["download-model", "small.en"]) == 1
    assert one_line(capsys).startswith("talkies: couldn't download it: ")


def test_ctrl_c_while_waiting_ends_it_quietly(monkeypatch, capsys) -> None:
    def interrupted(*_args, **_options):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "send_request", interrupted)
    assert cli.main(["chat", "what was decided"]) == 130
    assert capsys.readouterr().err == "\n"


def test_a_folder_that_cant_be_made_is_said_in_a_line(home, capsys) -> None:
    (home / "file").write_text("not a folder")
    assert cli.main(["export-benchmark", str(home / "file" / "new" / "bench.json")]) == 1
    assert one_line(capsys).startswith(f"talkies: {home / 'file'}")


def test_settings_that_cant_be_read_dont_keep_a_command_from_running(home, capsys) -> None:
    config = home / "XDG_CONFIG_HOME" / "talkies" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("[behavior\n")
    assert cli.main(["transcribe", str(home / "a.wav")]) == 1
    assert "a.wav" in one_line(capsys)  # what it was asked for; `talkies status` names the file


def test_a_file_that_isnt_there_or_isnt_sound_is_said_in_words(home, capsys) -> None:
    gone, notes, away = home / "gone.wav", home / "notes.txt", home / "nope" / "words.csv"
    notes.write_text("not a recording")
    assert cli.main(["transcribe", str(gone)]) == 1
    assert one_line(capsys) == f"talkies: {gone} isn’t there"
    assert cli.main(["transcribe", str(notes)]) == 1
    assert one_line(capsys) == f"talkies: {notes}: Invalid data found when processing input"
    assert cli.main(["benchmark", str(home / "gone.json")]) == 1
    assert one_line(capsys) == f"talkies: benchmark failed: {home / 'gone.json'} isn’t there"
    assert cli.main(["export-dictionary", str(away)]) == 1
    assert one_line(capsys) == f"talkies: There is no folder at {away.parent}"


def test_a_report_with_no_folder_to_go_in_is_refused_before_the_checks(
    home, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "_checks", lambda: pytest.fail("checked first"))
    assert cli.main(["doctor", "--report", str(home / "nope" / "report.txt")]) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err == f"talkies: There is no folder at {home / 'nope'}\n"


def test_the_service_keeps_its_errors_whole(monkeypatch) -> None:
    def broken(**_folders):
        raise OSError("no room")

    monkeypatch.setattr(mcp, "serve", broken)
    with pytest.raises(OSError, match="no room"):
        cli.main(["mcp"])


def test_a_picture_given_to_transcribe_has_no_sound(home) -> None:
    def chunk(kind: bytes, body: bytes) -> bytes:
        whole = kind + body
        return struct.pack(">I", len(body)) + whole + struct.pack(">I", zlib.crc32(whole))

    picture = home / "picture.png"
    picture.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\0"))
        + chunk(b"IEND", b"")
    )
    with pytest.raises(ValueError, match="no sound"):
        subtitles.transcribe_file(picture, None)


def test_a_number_too_large_for_history_is_no_recording(capsys) -> None:
    save("hello")
    huge = "9" * 23
    assert cli.main(["format", huge]) == 1
    assert cli.main(["folders", "move", huge, "--out"]) == 1
    assert "Traceback" not in capsys.readouterr().err
    assert TranscriptStore().get(-int(huge)) is None


# --- other people's words -------------------------------------------------------------------------

NASTY = "Pri\x1b]52;c;aGk=\x07ya\x9b2J \u202eRaman\r"
SHOWN = "Pri]52;c;aGk=ya2J Raman"


def answers(monkeypatch: pytest.MonkeyPatch, response: dict) -> None:
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: {"ok": True, **response})


def shown(capsys) -> str:
    said = capsys.readouterr()
    assert not [c for c in said.out + said.err if c < " " and c not in "\n\t"]
    assert not set("\x1b\x07\x9b\u202e\r") & set(said.out + said.err)
    return said.out


def test_escape_codes_in_other_peoples_words_never_reach_the_terminal(
    home, monkeypatch, capsys
) -> None:
    voice = {"voice": "them-1", "label": NASTY, "lines": 3, "hint": {"name": NASTY, "why": "said"}}
    answers(monkeypatch, {"transcript_id": 1, "voices": [voice], "invited": [NASTY]})
    assert cli.main(["speakers", "1"]) == 0
    assert shown(capsys).count(SHOWN) == 3
    answers(monkeypatch, {"people": [{"name": NASTY, "meetings": 1, "seconds": 60}]})
    assert cli.main(["speakers", "--people"]) == 0 and SHOWN in shown(capsys)
    answers(monkeypatch, {"answer": NASTY, "thread": {"messages": []}})
    assert cli.main(["chat", "who?"]) == 0 and SHOWN in shown(capsys)
    answers(monkeypatch, {"text": f"Them: {NASTY}\n\tand on\n"})
    assert cli.main(["context", "--print"]) == 0
    assert shown(capsys) == f"Them: {SHOWN}\n\tand on\n"
    monkeypatch.setattr(cli, "send_request", lambda *_a, **_k: {"ok": False, "error": NASTY})
    assert cli.main(["speakers", "1"]) == 1
    shown(capsys)
    store = TranscriptStore()
    folder = store.create_folder(NASTY.replace("\r", ""), "")
    store.move_to_folder([save(NASTY, mode="meeting")], int(folder["id"]))
    assert cli.main(["folders"]) == 0 and SHOWN in shown(capsys)
    assert cli.main(["history"]) == 0 and shown(capsys).count(SHOWN) == 2


def test_a_drafted_reply_is_shown_without_escape_codes(home, monkeypatch, capsys) -> None:
    (home / "thread.txt").write_text("Friday?")
    monkeypatch.setattr(replies, "draft", lambda *_a: NASTY)
    assert cli.main(["reply", "Say yes", "--reference", str(home / "thread.txt")]) == 0
    assert SHOWN in shown(capsys)


def test_a_formatter_is_given_a_dictation_as_it_is(capsys) -> None:
    made = save("a\x1b[0m b")
    assert cli.main(["format", str(made)]) == 0
    assert capsys.readouterr().out == "a\x1b[0m b\n"


# --- history --------------------------------------------------------------------------------------


def test_history_shows_titles_and_what_is_private(capsys) -> None:
    called = save("Shall we start?", mode="meeting", title="Pilot review with Priya")
    kept = save("My price is ten.", mode="note", title="Prices", private=True)
    plain = save("Hello there.", mode="meeting")
    spoken = save("Just a dictation.")
    assert cli.main(["history"]) == 0
    rows = {int(row.split()[0]): row for row in capsys.readouterr().out.splitlines()}
    assert rows[called].endswith("Pilot review with Priya: Shall we start?")
    assert rows[kept].endswith("Prices: My price is ten.  (private)")
    assert rows[plain].endswith("meeting    Hello there.")
    assert rows[spoken].endswith("dictation  Just a dictation.")


def test_history_marks_what_was_discarded(capsys) -> None:
    gone = save("My price is ten.", mode="meeting", title="Prices", private=True)
    TranscriptStore().set_status(gone, "cancelled")
    assert cli.main(["history"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("(discarded)  (private)")


def test_the_modes_are_listed_with_their_websites(monkeypatch, capsys) -> None:
    entry = {"name": "Acme", "apps": ["Slack"], "sites": ["acme.example.com"], "key": "ctrl+1"}
    answer = {"ok": True, "modes": [entry], "default": "Acme"}
    monkeypatch.setattr(cli, "ask_running", lambda _request: answer)
    assert cli.main(["mode"]) == 0
    assert "  Acme  (default, Slack, acme.example.com, ctrl+1)\n" in capsys.readouterr().out


def test_history_says_so_when_nothing_matches(capsys) -> None:
    assert cli.main(["history"]) == 0
    assert capsys.readouterr() == ("", "Nothing yet.\n")
    save("hello")
    assert cli.main(["history", "--search", "zzz"]) == 0
    assert capsys.readouterr() == ("", "Nothing found for 'zzz'.\n")


def test_the_help_of_history_says_how_to_find_a_meeting(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["history", "--help"])
    assert "talkies history --mode meeting" in " ".join(capsys.readouterr().out.split())


def test_every_option_says_what_it_is() -> None:
    def bare(parser: argparse.ArgumentParser) -> list[str]:
        found = []
        for one in parser._actions:
            if isinstance(one, argparse._SubParsersAction):
                found += [name for below in one.choices.values() for name in bare(below)]
            elif not one.help and not one.choices:
                found.append(f"{parser.prog} {'/'.join(one.option_strings) or one.dest}")
        return found

    # Said in their own modules.
    others = ("talkies collection", "talkies shared-words", "talkies inbox")
    assert not [name for name in bare(cli.build_parser()) if not name.startswith(others)]


def test_a_voice_named_the_wrong_way_is_an_error(home, capsys) -> None:
    assert cli.main(["speakers", "--name", "garbage"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "VOICE=NAME" in said.err
