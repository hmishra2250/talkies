"""What the terminal command does when it is typed wrong, refused, interrupted or read by a person:
a plain sentence, never a traceback, and nothing written over or sent out unasked."""

import json
import stat
from pathlib import Path

import pytest

from talkies import cli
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
