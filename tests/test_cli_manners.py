"""What the terminal command does when it is typed wrong, refused, interrupted or read by a person:
a plain sentence, never a traceback, and nothing written over or sent out unasked."""

import json
import stat
import struct
import zlib
from pathlib import Path

import pytest

from talkies import cli, mcp, speech_model, subtitles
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


def test_a_shortcut_that_runs_talkies_alone_goes_on_dictating(monkeypatch) -> None:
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


def test_settings_that_cant_be_read_are_said_in_a_line(home, capsys) -> None:
    config = home / "XDG_CONFIG_HOME" / "talkies" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("[behavior\n")
    assert cli.main(["transcribe", str(home / "a.wav")]) == 1
    assert str(config) in one_line(capsys)


def test_the_service_keeps_its_errors_whole(monkeypatch) -> None:
    def broken():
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
